"""Olhos: captura continua (so o ultimo quadro fica) e leitura da janela como texto.

`Captura` roda na propria thread e nunca espera pelo modelo: cada quadro novo substitui o anterior.
`Leitor` transforma a janela ativa em Mapa (acessibilidade em lote + OCR quando ela nao basta).
"""
import ctypes
import functools
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np

from rasante import win
from rasante.mapa import Elemento, Mapa, norm, ordem_leitura


@dataclass
class Quadro:
    n: int
    t: float
    img: np.ndarray         # RGB
    origem: tuple           # canto superior esquerdo do monitor

    def recorte(self, r, folga=0):
        ox, oy = self.origem
        h, w = self.img.shape[:2]
        x0, y0 = max(0, int(r[0]) - ox - folga), max(0, int(r[1]) - oy - folga)
        x1, y1 = min(w, int(r[2]) - ox + folga), min(h, int(r[3]) - oy + folga)
        return self.img[y0:y1, x0:x1] if x1 > x0 and y1 > y0 else None


def diferenca(a, b):
    """Quanto dois recortes diferem: fracao de pixels (reduzidos) que mudou de verdade."""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    passo = max(1, min(a.shape[:2]) // 120)
    d = np.abs(a[::passo, ::passo].astype(np.int16) - b[::passo, ::passo].astype(np.int16)).max(axis=2)
    return float((d > 24).mean())


class Captura:
    FPS = 30

    def __init__(self):
        self.ultimo = None                  # a "variavel unica": quadro velho e descartado
        self.novo = threading.Condition()
        self.alvo = (0, 0, 1, 1)            # janela acompanhada: decide o monitor e a area do "mudou?"
        self.mudou_em = time.monotonic()    # ultima mudanca visivel dentro do alvo
        self.erro = ""
        self._n = 0
        self._cam = None
        self._fim = threading.Event()
        self._th = threading.Thread(target=self._laco, name="captura", daemon=True)

    def iniciar(self):
        self._th.start()

    def parar(self):
        self._fim.set()
        self._th.join(2)

    def _pegar(self, mon, principal):
        if principal:                       # Desktop Duplication: ~12 ms aqui, None se nada mudou
            try:
                if self._cam is None:
                    import dxcam
                    self._cam = dxcam.create(output_color="RGB")
                f = self._cam.grab()
                if f is None or f.shape[:2] == (mon[3] - mon[1], mon[2] - mon[0]):
                    return f
            except Exception as exc:
                self.erro = str(exc)
                self._cam = False
        self._fim.wait(.04)
        from PIL import ImageGrab            # outros monitores / DXGI indisponivel: ~45 ms
        return np.asarray(ImageGrab.grab(bbox=mon, all_screens=True).convert("RGB"))

    def _laco(self):
        ant_mon, falhas = None, 0
        ctypes.windll.winmm.timeBeginPeriod(1)      # sem isto o Windows arredonda cada espera para ~16 ms e caem para 22 quadros/s
        prox = time.perf_counter()
        while not self._fim.is_set():
            t0 = time.monotonic()
            try:
                cx, cy = (self.alvo[0] + self.alvo[2]) // 2, (self.alvo[1] + self.alvo[3]) // 2
                mon, principal = win.monitor(ponto=(cx, cy))
                img = self._pegar(mon, principal and self._cam is not False)
                falhas = 0
            except Exception as exc:         # tela bloqueada, UAC, troca de resolucao: tenta de novo
                self.erro, falhas = str(exc), falhas + 1
                self._cam = None if falhas % 5 == 0 else self._cam
                self._fim.wait(.5)
                continue
            ant = self.ultimo
            if img is None and ant is not None and ant_mon == mon:
                q = Quadro(ant.n, t0, ant.img, ant.origem)      # nada mudou: a imagem continua valendo agora
            elif img is None:
                self._fim.wait(.03)
                continue
            else:
                self._n += 1
                q = Quadro(self._n, t0, img, mon[:2])
                if ant is None or ant_mon != mon or diferenca(ant.recorte(self.alvo), q.recorte(self.alvo)) > .002:
                    self.mudou_em = t0
            ant_mon = mon
            with self.novo:
                self.ultimo = q
                self.novo.notify_all()
            # hora marcada, e nao 'espere 33 ms': o atraso de um quadro nao empurra os seguintes
            prox = max(prox + 1 / self.FPS, time.perf_counter() + .002)
            self._fim.wait(max(0, prox - time.perf_counter()))

    def depois_de(self, t, limite=1.0):
        """Primeiro quadro capturado depois do instante t."""
        with self.novo:
            self.novo.wait_for(lambda: self.ultimo is not None and self.ultimo.t > t, limite)
            return self.ultimo

    def reagir(self, minimo=.03, limite=.12):
        """Espera so a tela responder, e nao parar: com um anuncio ou video ela nunca para."""
        t0 = time.monotonic()
        while (agora := time.monotonic()) < t0 + limite:
            if agora - t0 >= minimo and self.mudou_em > t0:
                return
            with self.novo:
                self.novo.wait(.01)

    def assentar(self, desde, minimo=.12, calmo=.28, limite=2.5, vivo=lambda: True):
        """Espera a janela reagir ao que foi feito em `desde` e parar de mudar. True se algo mudou."""
        fim = desde + limite
        while time.monotonic() < fim and vivo():
            agora = time.monotonic()
            mudou = self.mudou_em > desde
            if agora - desde > minimo and ((mudou and agora - self.mudou_em > calmo) or (not mudou and agora - desde > .7)):
                break
            with self.novo:
                self.novo.wait(.04)
        return self.mudou_em > desde


_TIPOS = {50000: "botão", 50002: "caixa", 50003: "combo", 50004: "campo", 50005: "link", 50007: "item", 50011: "menu", 50013: "opção",
          50015: "controle", 50016: "número", 50019: "aba", 50020: "texto", 50024: "item", 50029: "linha", 50030: "documento", 50031: "botão"}
_CLASSES_SOLTAS = {"#32768", "Xaml_WindowedPopupClass", "ComboLBox", "DropDown"}


def limpar(s, n=54):
    s = re.sub(r"\s+", " ", re.sub(r"[\u200b-\u200f\ue000-\uf8ff\ufffc]", "", s or "")).strip()
    return s[:n - 1] + "…" if len(s) > n else s


class Leitor:
    """Use sempre na mesma thread (COM)."""

    MAX, MAX_TEXTO = 60, 18

    def __init__(self, captura, ocr=None):
        self.captura = captura
        self._ocr_fn = ocr
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(0)
        except OSError:
            pass
        core = comtypes.client.GetModule("UIAutomationCore.dll")
        self.uia = comtypes.client.CreateObject(core.CUIAutomation8, interface=core.IUIAutomation2)
        self.uia.TransactionTimeout = 2500      # programa travado nao trava o Rasante
        u = self.uia
        tipos = functools.reduce(u.CreateOrCondition, [u.CreatePropertyCondition(30003, t) for t in _TIPOS])
        self.cond = u.CreateAndCondition(tipos, u.CreatePropertyCondition(30022, False))
        self.cache = u.CreateCacheRequest()
        for p in (30001, 30003, 30005, 30008, 30010, 30019, 30045, 30079, 30086):
            self.cache.AddProperty(p)
        self._cache_ocr = None

    # ── acessibilidade ──
    def _uia(self, h, limites):
        els = []
        try:
            arr = self.uia.ElementFromHandle(h).FindAllBuildCache(4, self.cond, self.cache)
            total = arr.Length
        except Exception:
            return els
        for i in range(min(total, 700)):
            try:
                e = arr.GetElement(i)
                r, ct = e.CachedBoundingRectangle, e.CachedControlType
                x0, y0, x1, y1 = max(r.left, limites[0]), max(r.top, limites[1]), min(r.right, limites[2]), min(r.bottom, limites[3])
                if x1 - x0 < 5 or y1 - y0 < 5:
                    continue
                senha = bool(e.CachedIsPassword)
                valor = "" if senha or ct not in (50003, 50004, 50016, 50030) else limpar(str(e.GetCachedPropertyValue(30045) or ""), 90)
                marca = e.GetCachedPropertyValue(30086) if ct in (50002, 50013) else None
                els.append(Elemento(_TIPOS[ct], limpar(e.CachedName), x0, y0, x1, y1, valor, bool(e.CachedHasKeyboardFocus),
                                    bool(e.CachedIsEnabled), senha, None if marca not in (0, 1) else bool(marca)))
            except Exception:
                continue
        return els

    @staticmethod
    def _filtrar(els):
        """Tira repeticao: texto dentro de botao de mesmo nome, moldura sem nome, item igual ao vizinho."""
        out, vistos = [], set()
        for e in els:
            if not e.nome and e.tipo not in ("campo", "documento", "combo", "caixa"):
                continue
            k = (norm(e.nome), e.x0 // 6, e.y0 // 6)
            if k in vistos:
                continue
            vistos.add(k)
            out.append(e)
        acoes = [e for e in out if e.tipo not in ("texto", "documento", "linha")]
        def dentro(t):
            cx, cy = t.centro
            return any(a.x0 <= cx <= a.x1 and a.y0 <= cy <= a.y1 and norm(t.nome) in norm(a.nome) for a in acoes)
        return [e for e in out if e.tipo not in ("texto", "linha") or ((len(e.nome) > 1 or e.nome.isalnum()) and not dentro(e))]

    # ── OCR ──
    def _ocr(self, q, r):
        img = q.recorte(r)
        if img is None or min(img.shape[:2]) < 12:
            return []
        if self._cache_ocr and self._cache_ocr[0] == r and diferenca(self._cache_ocr[1], img) < .0005:
            return self._cache_ocr[2]
        x, y = max(r[0], q.origem[0]), max(r[1], q.origem[1])
        els = self.ler_imagem(img, x, y)
        if els is None:
            return []
        self._cache_ocr = (r, img.copy(), els)
        return els

    def ler_imagem(self, img, x=0, y=0):
        """Textos de uma imagem qualquer (tambem de um quadro que ja passou); None se o OCR falhou."""
        try:
            fn = self._ocr_fn
            if fn is None:
                from rasante.ocr import _ocr_via_worker as fn
            esc = min(2, 2590 / max(img.shape[:2]))        # o OCR do Windows recusa imagens acima de 2600 px
            arq = os.path.join(tempfile.gettempdir(), f"rasante_{os.getpid()}.bmp")
            cv2.imwrite(arq, cv2.cvtColor(cv2.resize(img, None, fx=esc, fy=esc, interpolation=cv2.INTER_CUBIC), cv2.COLOR_RGB2BGR))
            try:
                palavras = fn(arq, "pt-BR")
            finally:
                os.remove(arq)
        except Exception as exc:
            self.captura.erro = f"OCR: {exc}"
            return None
        return [Elemento("texto", limpar(t), int(x + a / esc), int(y + b / esc), int(x + c / esc), int(y + d / esc)) for t, a, b, c, d in juntar(palavras)]

    def foco(self):
        """Elemento com o foco do teclado agora (ou None)."""
        try:
            e = self.uia.GetFocusedElementBuildCache(self.cache)
            r = e.CachedBoundingRectangle
            return Elemento(_TIPOS.get(e.CachedControlType, "outro"), limpar(e.CachedName), r.left, r.top, r.right, r.bottom, foco=True, senha=bool(e.CachedIsPassword))
        except Exception:
            return None

    # ── leitura ──
    def ler(self, h, forcar_ocr=False):
        q = self.captura.ultimo
        r = win.rect(h)
        m = Mapa(win.titulo(h), h, r, quadro=q, t=q.t if q else time.monotonic())
        els, p = self._uia(h, r), win.pid(h)
        tela = win.monitor(h)[0]
        for s in win.janelas():              # menus e listas abertos sao janelas proprias, na frente
            if s == h:
                break
            if win.pid(s) == p and (win.classe(s) in _CLASSES_SOLTAS or win.dono(s) == h or not win.titulo(s)):
                els = self._uia(s, tela) + els
        els = self._filtrar(els)
        moldura = sum(e.y0 < r[1] + 45 for e in els if e.tipo == "botão")
        poucos = min(12, max(3, (r[2] - r[0]) * (r[3] - r[1]) // 60_000))      # janela pequena tem poucos controles mesmo
        if q and (forcar_ocr or len(els) - moldura < poucos):
            for e in [replace_foco(e) for e in self._ocr(q, r)]:
                cx, cy = e.centro
                if not any(norm(e.nome) and norm(e.nome) in norm(o.nome + " " + o.valor) and o.x0 <= cx <= o.x1 and o.y0 <= cy <= o.y1 for o in els):
                    els.append(e)
        textos = [e for e in els if e.tipo in ("texto", "linha")]
        acoes = [e for e in els if e.tipo not in ("texto", "linha")]
        # focado e campos nunca ficam de fora; sobrou espaco, entram textos de contexto
        acoes.sort(key=lambda e: (not e.foco, e.tipo not in ("campo", "combo", "documento"), not e.ativo))
        acoes = acoes[:self.MAX]
        m.elementos = ordem_leitura(acoes + textos[:max(self.MAX_TEXTO, self.MAX - len(acoes))])
        m.outras = [win.titulo(o) for o in win.principais() if o != h]
        return m


def replace_foco(e):
    return Elemento(e.tipo, e.nome, e.x0, e.y0, e.x1, e.y1)      # copia: numeros nao vazam para o cache


def juntar(palavras):
    """Palavras do OCR -> trechos: mesma linha e perto; um vao grande separa (colunas, botoes vizinhos)."""
    out = []
    for w in sorted(palavras, key=lambda w: (round(w["cy"] / max(6, w["h"] * .7)), w["x"])):
        x0, y0, x1, y1 = w["x"], w["y"], w["x"] + w["w"], w["y"] + w["h"]
        for g in reversed(out[-12:]):
            alt = max(g[4] - g[2], y1 - y0)
            if abs((g[2] + g[4]) / 2 - (y0 + y1) / 2) < alt * .45 and -2 <= x0 - g[3] < alt * .9:
                g[0] += " " + w["text"]; g[2] = min(g[2], y0); g[3] = x1; g[4] = max(g[4], y1)
                break
        else:
            out.append([w["text"], x0, y0, x1, y1])
    return [g for g in out if len(re.sub(r"\W", "", g[0])) > 1]
