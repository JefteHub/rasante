"""Sessao: junta olhos, cerebro e maos. Uma unica thread percebe, decide e age (acoes em serie);
captura, vigia do usuario, barra e modelo rodam fora dela e so mandam sinais.
"""
import difflib
import json
import re
import subprocess
import threading
import time
import webbrowser

from dataclasses import replace

from rasante import win
from rasante.comandos import Comando, ler, motivo_sensivel, somente_leitura
from rasante.maos import Interrompido
from rasante.fluxo import Fluxo
from rasante.mapa import EDITAVEIS, Mapa, Numerador, achar, descrever, mudancas, norm
from rasante.olhos import diferenca

FALA = {"diz", "pergunta", "pronto", "marca", "espera", "olha", "relembra", "procura"}      # nao disputam o mouse: nao esperam a vez
MUDA_JANELA = {"abre", "site", "janela", "clica", "duplo", "tecla"}


class Falha(Exception):
    """A acao nao foi feita; o texto volta para o modelo."""


class Sessao:
    MAX_PASSOS = 150
    CALMA = 1.3             # s sem o usuario mexer antes de voltar a agir

    def __init__(self, captura, leitor_fn, cerebro, maos, barra, emitir=lambda ev: None, garantir_modelo=None, memoria=None):
        self.captura, self.leitor_fn, self.cerebro, self.maos, self.barra = captura, leitor_fn, cerebro, maos, barra
        self.emitir, self.garantir_modelo = emitir, garantir_modelo
        self.usado = False
        self.sob_demanda = False            # True: o modelo local so ocupa a placa de video depois do primeiro pedido
        self.vigia = None
        self.cv = threading.Condition()
        self.fila, self.epoca, self.pausada, self.fim = [], 0, False, False
        self.estado, self.objetivo, self.feitos = "iniciando", "", []
        self.ativa = False                      # ha tarefa em andamento
        self.retomada = False                   # a tarefa parou por ordem do usuario
        self._tr = threading.Lock()             # trocas de estado
        self.assumiu = False
        self.alvo = 0
        self.mapa = self.mostrado = None        # ultima leitura / ultima que o modelo recebeu
        self.num = Numerador()
        self.memoria = memoria(captura) if memoria else None
        self._contado = time.monotonic()        # ate quando o modelo ja viu a tela
        self.medidas = []                       # caixas que o modelo mediu com procura
        self._consultas = set()
        self.fluxo = Fluxo() if getattr(cerebro, "local", False) else None
        self._revisar = False
        self._aquecendo = False
        if self.fluxo:
            self.ASSENTA = .075
        self.vistos, self.nquadro = [], 0       # quadros que estao na conversa: (numero, miniatura, area)
        self._resposta, self._tem_resposta = False, threading.Event()
        self._extra = []                        # ampliacoes e lembrancas pedidas pelo modelo
        self._ult_acao, self._ult_t, self._aquecido_t = "", 0.0, 0.0
        self._apps = None
        self._entrada = None
        self._primeira_acao = None
        self.somente_leitura = False

    # ───────── chamadas de fora (qualquer thread) ─────────
    def instruir(self, texto):
        texto = texto.strip()
        if not texto:
            return
        k = norm(texto)
        if k in ("pare", "para", "parar", "pausa", "pausar", "espera", "espere", "stop"):
            return self.pausar()
        if k in ("continue", "continua", "continuar", "segue", "pode continuar", "retomar"):
            if self.pausada:
                return self.continuar()
        with self.cv:
            self._entrada = time.monotonic()
            self._primeira_acao = None
            self.fila.append(texto)
            self.retomada = self.pausada and self.ativa
            self.pausada = False
            self._cortar()
        if self.estado in ("pronto", "pausado", "erro"):
            self._estado("pensando", "Sistema · Pedido na fila")
        self.emitir({"tipo": "pedido", "texto": texto})

    def _cortar(self):
        self.epoca += 1
        self._resposta = False
        self._tem_resposta.set()                # solta uma confirmacao pendente (como "nao")
        self.maos.cancelado.set()               # a thread que age solta tudo no `finally`
        self.cv.notify_all()

    def pausar(self):
        with self.cv:
            self.pausada = True
            self._cortar()
        self.maos.soltar_tudo()
        self._estado("pausado")

    def continuar(self):
        with self.cv:
            self.pausada = False
            self.cv.notify_all()

    def encerrar(self):
        with self.cv:
            self.fim = True
            self._cortar()
        self.maos.soltar_tudo()

    def responder(self, sim):
        self._resposta = bool(sim)
        self._tem_resposta.set()

    def usuario_mexeu(self):
        """Chamado pelo gancho do Windows: tem de ser instantaneo."""
        with self._tr:
            if self.pausada or self.estado not in ("agindo", "pensando"):
                return
            if self.estado == "pensando":       # so pensando ou respondendo: nada a interromper
                return self.barra.tomou(False)
            self.assumiu = True
            self.maos.cancelado.set()
            self.estado = "assumiu"
        self.barra.tomou()

    # ───────── util ─────────
    def _estado(self, e, texto=""):
        with self._tr:
            if self.pausada and e not in ("pausado", "erro", "encerrado"):
                return                          # parado e parado: nada atrasado desfaz o seu "parar"
            if e == self.estado and not texto:
                return
            self.estado = e
            self.barra.estado(e, texto)
        self.emitir({"tipo": "estado", "estado": e, "texto": texto})

    def _vivo(self, ep):
        return ep == self.epoca and not self.fim and not self.pausada

    def _checar(self, ep):
        if not self._vivo(ep):
            raise Interrompido()

    def _esperar_vez(self, ep):
        """O usuario tem prioridade: so age depois de ele parar de mexer."""
        while self.vigia and time.monotonic() - self.vigia.humano_t < self.CALMA:
            self._checar(ep)
            self._estado("assumiu")
            time.sleep(.05)
        self._checar(ep)

    def _achar_alvo(self):
        anterior = self.alvo
        f = win.u32.GetForegroundWindow()
        if f and win.pid(f) != win.MEU_PID and win.u32.IsWindowVisible(f) and win.titulo(f):
            self.alvo = f
        elif not (self.alvo and win.u32.IsWindow(self.alvo) and win.u32.IsWindowVisible(self.alvo) and not win.u32.IsIconic(self.alvo)):
            self.alvo = next((h for h in win.principais() if not win.u32.IsIconic(h)), win.u32.GetTopWindow(None))
        r = win.rect(self.alvo)
        if anterior != self.alvo or r != self.captura.alvo:
            if self.fluxo:
                self.fluxo.limpar()
            self.medidas.clear()
            self.vistos.clear()
            self._extra.clear()
            self.captura.alvo = r
        return self.alvo

    def perceber(self, forcar_ocr=False):
        h = self._achar_alvo()
        if self.fluxo and self.somente_leitura and self.ativa and self.memoria and not forcar_ocr:
            # A pergunta usa pixels. Não espere a árvore de acessibilidade ou o OCR.
            r = self.captura.alvo
            q = self.captura.depois_de(time.monotonic() - .10, .45)
            if not h or not r or q is None or time.monotonic() - q.t > .5 or q.recorte(r) is None:
                raise Falha("Sistema · Sem captura recente da janela.")
            self.mapa = Mapa(win.titulo(h), h, r, quadro=q)
            return self.mapa
        self.captura.depois_de(time.monotonic(), .6)
        self.mapa = self.num.numerar(self.leitor.ler(h, forcar_ocr))
        return self.mapa

    ASSENTA = .18           # s de tela parada entre dois comandos da mesma resposta
    VISTA, FOCO = 165_000, 260_000      # pixels da imagem na conversa / do olhar focado (28 ms por token nesta placa)

    def _reduzir(self, img, area):
        import cv2
        h, w = img.shape[:2]
        k = min((area / (w * h)) ** .5, 2)
        return cv2.resize(img, (max(32, int(w * k)), max(32, int(h * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)

    def _quadros(self, sob_demanda=False):
        """Imagens que o modelo ainda nao viu: o que passou enquanto ele pensava e a tela de agora.

        Uma cena igual a outra que ja esta na conversa nao e mandada de novo: so se diz qual era."""
        desde, agora = self._contado, time.monotonic()
        if not self.memoria:
            return [], ""
        anteriores = self.memoria.desde(desde if self.vistos else agora)
        if self._ult_acao == "rola" and desde <= self._ult_t:
            # A animação permanece disponível em relembra. Preserve cenas anteriores ao gesto.
            anteriores = [c for c in anteriores if c.t < self._ult_t]
        video = getattr(self, "video", None)
        cenas = ([] if video else anteriores) + [self.memoria.agora()]
        self._contado = agora
        out, igual, disponiveis = video.desde(desde) if video and self.vistos else [], "", []
        for c in cenas:
            if c is None:
                continue
            atual = c is cenas[-1]
            velho = next((n for n, v in reversed(self.vistos) if v.rect == c.rect and self.memoria.iguais(v, c, None if atual else .008)), None)
            if velho and not (atual and getattr(self, "_quadro_inicial", False)):
                igual = f"Agora a tela está como no quadro {velho}." if atual else igual
                continue
            self.nquadro += 1
            self.vistos.append((self.nquadro, c))
            if len(self.vistos) > 80:
                self.vistos.pop(0)
            s = lambda v: f"{v:.1f}".replace(".", ",")
            legenda = f"Quadro {self.nquadro} " + ("(agora)" if atual else f"(há {s(agora - c.t)} s, ficou {s(c.ate - c.t)} s)")
            if sob_demanda:
                disponiveis.append(legenda)
            elif getattr(self, "fluxo", None):
                out.append(self.fluxo.observar(self.nquadro, c, legenda, atual, self._reduzir, self.VISTA))
            else:
                out.append((legenda + ":", self._reduzir(c.imagem(), self.VISTA)))
        if disponiveis:
            disponiveis.insert(0, "Memória visual:")
        return out, "\n".join(disponiveis + ([igual] if igual else []))

    def _tela_nova(self):
        """Apareceu, enquanto o modelo pensava, alguma cena parada que ele ainda nao viu?"""
        if not self.memoria:
            return False
        agora = self.memoria.agora()
        cenas = self.memoria.desde(self._contado) + ([agora] if agora and agora.ate - agora.t >= self.memoria.PARADA else [])
        return any(not any(self.memoria.iguais(v, c, .01) for _, v in self.vistos) for c in cenas)

    # ───────── laco ─────────
    def rodar(self):
        try:
            if self.memoria:
                self.memoria.iniciar()
            self.leitor = self.leitor_fn()
            if self.garantir_modelo and not self.sob_demanda and not self.cerebro.saude():
                self._estado("iniciando", "carregando o modelo…")
                self.garantir_modelo(lambda: self.fim)
            self.captura.depois_de(0, 3)
            if self.fluxo and self.garantir_modelo and not self.sob_demanda and not self.fila and not self.pausada:
                ep = self.epoca
                self._estado("iniciando", "Sistema · Carregando modelo local")
                self._aquecendo = True
                try:
                    self.cerebro.aquecer("Sessão iniciada.", lambda: not self._vivo(ep) or bool(self.fila))
                finally:
                    self._aquecendo = False
            self._estado("pensando" if self.fila else "pronto")
        except Exception as exc:
            self.emitir({"tipo": "erro", "texto": str(exc)})
            self._estado("erro", str(exc)[:120])
        while not self.fim:
            with self.cv:
                if not self.fila and (self.pausada or not self.ativa):
                    self.cv.wait(.4)
                pedidos, self.fila = self.fila, []
                ep, pausada = self.epoca, self.pausada
                if pedidos or (self.ativa and not pausada):
                    self.maos.liberar()
            if self.fim:
                break
            try:
                if pausada and not pedidos:
                    continue
                if pedidos:
                    if self.sob_demanda and self.garantir_modelo and not self.cerebro.saude():
                        self._estado("iniciando", "carregando o modelo…")
                        self.garantir_modelo(lambda: self.fim)
                    self.usado = True
                    self._novo_pedido(" ".join(pedidos), ep)
                elif self.ativa:
                    self._passo(ep)
                else:
                    self._ocioso(ep)
            except Interrompido:
                self._apos_interrupcao(ep)
            except Exception as exc:
                self.ativa = False
                self.maos.soltar_tudo()
                self.emitir({"tipo": "erro", "texto": f"{type(exc).__name__}: {exc}"})
                self._estado("erro", str(exc)[:120])
        self.maos.soltar_tudo()
        if self.memoria:
            self.memoria.parar()
        self._estado("encerrado")

    def _apos_interrupcao(self, ep):
        self.maos.soltar_tudo()
        if self.assumiu:
            self.assumiu = False
            self.maos.liberar()
            onde = win.titulo(self.alvo)
            self._nota(f"o usuário mexeu no computador e a ação em curso parou no meio; você estava em “{onde[:50]}”. Confira a tela antes de seguir")
            self._nota("PEDIDO em andamento: " + self.objetivo)
            self.emitir({"tipo": "aviso", "texto": "Sistema · Controle manual. Retomada após a pausa."})
            self.emitir({"tipo": "estado", "estado": "assumiu", "texto": ""})

    def _nota(self, t):
        self.notas = getattr(self, "notas", []) + [t]

    def _mudancas(self, m):
        dif = mudancas(self.mostrado, m)
        if not self.fluxo or len(dif) <= 1100:
            return dif
        # Limita o custo de páginas extensas. O mapa de execução permanece completo.
        return dif[:760].rsplit("\n", 1)[0] + "\n[mapa parcial, consulte a imagem]\n" + dif[-290:].split("\n", 1)[-1]

    def _ocioso(self, ep):
        if self.sob_demanda and not self.usado:
            return
        """Acompanha a tela: enquanto voce escreve na barra, o modelo ja vai lendo o que esta aberto."""
        self._estado("pronto") if self.estado in ("assumiu", "pensando", "agindo") else None
        self._achar_alvo()
        agora = time.monotonic()
        if not (self.barra.com_foco() or not self._aquecido_t) or agora - self.captura.mudou_em < .4 or agora - self._aquecido_t < 2 or self.estado != "pronto":
            return
        if self.mostrado and self.captura.mudou_em < self._aquecido_t and self.mostrado.hwnd == self.alvo:
            return
        self._aquecido_t = agora
        self._renovar_se_cheia()
        m = self.perceber()
        dif = self._mudancas(m)
        if not dif.startswith("(os textos") and self._vivo(ep):
            self._aquecendo = True
            try:
                if self.cerebro.aquecer("TELA\n" + dif, lambda: not self._vivo(ep)):
                    self.mostrado = m
            finally:
                self._aquecendo = False

    def _novo_pedido(self, texto, ep):
        if self.retomada:                       # voce mandou parar e pediu outra coisa: tarefa nova
            self._nota(f"(o usuário mandou parar a tarefa anterior: {self.objetivo[:160]})")
            self.ativa = self.retomada = False
        continua = self.ativa
        self.somente_leitura = somente_leitura(texto)
        self.cerebro.pedido_atual = texto
        if not continua:
            self.medidas.clear()
        self.objetivo = f"{self.objetivo}; depois: {texto}" if continua else texto
        self.ativa, self.passos, self.repetidas = True, 0, {}
        self._velha, self._sem_conferir, self._a_toa, self._nulas = "", 0, 0, {}
        self._conferir = None                   # acao cujo efeito ainda nao foi conferido
        self._consultas.clear()
        self._revisar = False
        self.barra.limpar()
        self._nota(("NOVO PEDIDO (vale mais que o anterior, sem esquecer o objetivo): " if continua else "PEDIDO: ") + texto)
        if not continua and not self.somente_leitura and self._ajuste(texto):
            self.notas = []
            return self._concluir("")
        self._passo(ep)

    def _ajuste(self, texto):
        """Pedidos sobre o proprio Rasante: cores do texto, velocidade do mouse e o que lembrar."""
        from rasante.barra import CORES, gravar_config, ler_config
        k = norm(texto)
        cor = r"(" + "|".join(CORES) + r"|branca|preta|vermelha|amarela|roxa)"
        masc = {"branca": "branco", "preta": "preto", "vermelha": "vermelho", "amarela": "amarelo", "roxa": "roxo"}
        fundo = re.search(rf"\bfundo\b(?: d\w+ \w+)?(?: (?:para|pra|em|de|ser|fique|e))* {cor}\b", k)
        letra = re.search(rf"\b(?:texto|letra|letras|fonte)\b(?: (?:para|pra|em|de|ser|fique|e))* {cor}\b", k)
        if (fundo or letra) and re.match(r"(mud|troc|coloq|deix|us|quero|faz|fac)", k) and len(k.split()) < 14 and not re.search(r"documento|planilha|celula|slide|word|excel|imagem|site", k):
            self.barra.cores(*(masc.get(m[1], m[1]) if m else None for m in (fundo, letra)))
            self.barra.mensagem("Sistema · Cores da barra atualizadas.")
            return True
        m = re.fullmatch(r"(?:deixe |mova |mexa |quero )?(?:o )?(?:mouse|cursor) (?:mais )?(devagar|lento|rapido|normal)", k)
        if m:
            self.maos.velocidade = {"rapido": 1.8, "normal": 1.0}.get(m[1], .45)
            gravar_config(velocidade=self.maos.velocidade)
            return True
        m = re.match(r"\s*(?:se )?lembre?(?:-se)?(?: sempre)?(?: de)? que (.{4,300})", texto, re.I)
        if m or k in ("esqueca tudo", "apague sua memoria", "limpe sua memoria"):
            itens = (ler_config().get("lembrar", []) + [m[1].strip()])[-20:] if m else []
            gravar_config(lembrar=itens)
            self.cerebro.recomecar()
            self.cerebro.lembrar(itens)
            self.mostrado, self.vistos = None, []
            self.barra.mensagem("Sistema · Preferência salva." if m else "Sistema · Preferências apagadas.")
            return True
        return False

    def _renovar_se_cheia(self):
        if self.cerebro.cheia():
            self.cerebro.recomecar()
            self.mostrado = None
            if self.fluxo:
                self.fluxo.limpar()
                self._consultas.clear()
                # Os pixels continuam recuperáveis por número. O novo contexto
                # recebe o índice recente em vez de reproduzir o histórico visual.
                if self.vistos:
                    self._nota("Memória visual disponível: " + ", ".join(str(i) for i,_ in self.vistos[-8:]))
            else:
                self.vistos = []
            if self.ativa:
                self._nota(f"PEDIDO: {self.objetivo}\nVocê já fez: {'; '.join(self.feitos[-14:]) or 'nada'}")

    def _alvo_mudou(self, mapa, caixa):
        antes, agora = mapa.quadro, self.captura.ultimo
        if antes is None or agora is None or antes is agora:
            return False
        a, b = antes.recorte(mapa.rect), agora.recorte(mapa.rect)
        if a is None or b is None or a.shape != b.shape:
            return True
        h, w = a.shape[:2]
        x, y, u, v = caixa
        area = (slice(y*h//1000, (v*h+999)//1000), slice(x*w//1000, (u*w+999)//1000))
        return diferenca(a[area], b[area]) > .20

    def _passo(self, ep):
        inicio = time.monotonic()
        self.passos += 1
        if self.passos > self.MAX_PASSOS:
            self.ativa = False
            return self._falar("Sistema · Limite de passos atingido.", "aviso")
        self._checar(ep)
        self._estado("pensando")
        self._renovar_se_cheia()
        m = self.perceber()
        notas, self.notas = getattr(self, "notas", []), []
        dif = self._mudancas(m)
        if self.passos == 1 and m.titulo and not dif.startswith("JANELA:"):
            dif = f"JANELA: {m.titulo[:90]}\n" + dif
        # Quando o mapa explica a mudança, o modelo pode agir diretamente
        # ou consultar os pixels originais de qualquer quadro, inclusive os passados.
        nomeados = any(e.nome for e in m.elementos)
        sob_demanda = not getattr(self.cerebro, "mira", False) and not self.medidas and (self.passos == 1 or not dif.startswith("(os textos"))
        self._quadro_inicial = bool(self.fluxo and self.passos == 1)
        if self._quadro_inicial or (self.fluxo and (not nomeados or "[mapa parcial" in dif) and not self._extra):
            sob_demanda = False
            if self.passos == 1:
                self.fluxo.base = None
        if self._quadro_inicial and self.somente_leitura and m.quadro is not None:
            # Usa a captura validada diretamente, sem depender da atualização da memória.
            imagens = [("Janela atual", self._reduzir(m.quadro.recorte(m.rect), self.VISTA))]
            igual = ""
            self._contado = time.monotonic()
        else:
            imagens, igual = self._quadros(sob_demanda)
        if imagens and not igual and self.passos > 1:
            igual = f"A imagem mudou: compare o quadro {self.nquadro} com os anteriores."
        texto = "TELA\n" + dif + ("\n" + igual if igual else "") + ("\n" + "\n".join(notas) if notas else "")
        if (self.fluxo and self.passos > 1 and self.objetivo and
                self._ult_acao in ("olha", "procura", "relembra", "espera")):
            texto += "\nObjetivo em andamento: " + self.objetivo[:300]
        self.mostrado = m
        imagens += self._extra
        self._extra = []
        res = {"parou": False, "final": False, "agiu": 0, "velha": False}

        def na_linha(linha):
            self._checar(ep)
            c = linha if isinstance(linha, Comando) else ler(linha)
            if c is None:
                self._nota(f"não entendi o comando: {linha[:60]} (formato: um comando da lista; para apontar, clica [x1, y1, x2, y2] ou clica \"nome\")")
                res["parou"] = True
                return False
            if c.nome == "vejo":
                self._estado("pensando", "IA · " + c.texto)
                return True
            chave = str(c)
            if self._sem_efeito(chave):
                return False
            res.setdefault("decisao", time.monotonic() - inicio)
            if res["agiu"] == 0 and c.nome in ("clica", "duplo", "direito", "arrasta") and getattr(self.cerebro, "confere", False):
                # decidiu olhando uma tela que ja passou: mostra a nova e pergunta de novo, uma vez so
                if self._velha:
                    # tres vezes seguidas a novidade nao mudou a decisao (um anuncio, um video): para de conferir um pouco
                    self._a_toa = self._a_toa + 1 if self._velha == chave else 0
                    if self._a_toa >= 3:
                        self._sem_conferir, self._a_toa = self.passos + 8, 0
                    self._velha = ""
                elif self.passos > self._sem_conferir and self._tela_nova():
                    self._velha = chave
                    res["velha"] = True
                    return False
            res["agiu"] += 1
            try:
                visual = self.fluxo and c.caixa and c.nome in ("clica", "duplo", "direito")
                if visual and self._alvo_mudou(m, c.caixa):
                    self.medidas = [a for a in self.medidas if a != c.caixa]
                    raise Falha("o alvo mudou durante a decisão, confira a nova imagem")
                r = self._agir(c, ep)
                if (self._entrada is not None and self._primeira_acao is None and self._vivo(ep)
                        and c.nome in ("clica", "duplo", "direito", "arrasta", "digita", "tecla", "rola", "abre", "site", "janela")):
                    self._primeira_acao = round(time.monotonic() - self._entrada, 3)
                    self.emitir({"tipo": "medida", "primeira_acao_s": self._primeira_acao})
                self.feitos.append(chave)
                if r == "final":
                    res["final"] = True
                    return False
                if getattr(self.cerebro, "mira", False):
                    # ele ve o video: segue logo para a proxima, e o efeito desta e conferido na acao seguinte
                    if c.nome not in ("diz", "marca", "espera", "olha", "relembra", "procura"):
                        self.captura.reagir()
                        self._conferir = (chave, self._ult_t)
                    self._checar(ep)
                    self._estado("pensando")
                    return True
                mudou = self.captura.assentar(self._ult_t, minimo=min(.12, self.ASSENTA), calmo=self.ASSENTA, limite=1.5, vivo=lambda: self._vivo(ep)) if c.nome not in ("diz", "marca", "espera", "olha", "relembra", "procura") else True
                self._checar(ep)
                if visual and self._alvo_mudou(m, c.caixa):
                    self.medidas = [a for a in self.medidas if a != c.caixa]
                    outras = " ".join(str(list(a)) for a in self.medidas[-12:])
                    self._nota(f"Clique em {list(c.caixa)} mudou o alvo. Outras caixas medidas: {outras or 'nenhuma'}.")
                # a mesma acao sem efeito, de novo e de novo: avisa e devolve a decisao
                n = self.repetidas[chave] = 0 if mudou else self.repetidas.get(chave, 0) + 1
                self._nulas = {} if mudou else {**self._nulas, chave: 1}
                self._revisar = not mudou
                if n >= 2:
                    self._nota("Nesta tela, isto já foi feito e não muda nada: " + "; ".join(list(self._nulas)[-8:]) +
                               ". Não repita nenhum deles. Olhe a imagem atual de novo e escolha outra coisa.")
                    if getattr(self.cerebro, "mira", False) and self.memoria and self.memoria.agora():
                        self._extra = [("A tela agora, de novo:", self._reduzir(self.memoria.agora().imagem(), self.VISTA))]
                    return False
                self._estado("pensando")
                return True
            except Falha as f:
                self._revisar = True
                self._nota(f"não fiz “{chave}”: {f}")
                self.emitir({"tipo": "aviso", "texto": f"Não deu: {f}"})
                n = self.repetidas["falha " + chave] = self.repetidas.get("falha " + chave, 0) + 1
                if n >= 3:                       # insistir no mesmo erro nao ajuda ninguem
                    self.ativa = False
                    self._falar(f"Sistema · Falha repetida ao executar a ação. {f}", "aviso")
                    res["final"] = True
                return False

        self._estado("pensando", "Sistema · Inferência com imagem" if imagens else "Sistema · Inferência com texto")
        self.cerebro.tem_nomes = nomeados
        self.cerebro.somente_leitura = self.somente_leitura
        self.cerebro.quadros = tuple(n for n, _ in self.vistos)
        self.cerebro.caixas = tuple(self.medidas)
        self.cerebro.revisar = self._revisar
        preparacao = time.monotonic() - inicio
        ok = self.cerebro.pensar(texto, lambda: not self._vivo(ep) or self.assumiu, na_linha, imagens, self.barra.escrevendo_resposta)
        modelo = getattr(getattr(self.cerebro, "llm", None), "model", "")
        self.emitir({"tipo": "medida", "modelo": {"rasante-2b":"Owl 2B","rasante-4b":"Owl 4B","local-agent":"Local"}.get(modelo, ""),
                     "primeira_acao_s": self._primeira_acao,
                     "pedido_s": round(time.monotonic()-self._entrada,3) if self._entrada is not None else None,
                     "preparacao_s": round(preparacao,3),
                     "decisao_s": round(res.get("decisao",0),3), "ciclo_s": round(time.monotonic()-inicio,3),
                     "imagens": len(imagens), "revisao": self.cerebro.revisar,
                     **{k: self.cerebro.medidas.get(k) for k in ("primeira_linha_s", "prompt_n", "cache_n", "predicted_n")}})
        if res["velha"]:
            # na conversa fica como se ele tivesse esperado; assim ele so ve os quadros novos e decide de novo
            self.cerebro.msgs[-1]["content"] = "espera mudar"
            if self.passos == 1:
                self._nota(f"PEDIDO: {self.objetivo}")
        if not ok or self.assumiu or not self._vivo(ep):
            raise Interrompido()
        if res["final"]:
            return

    def _sem_efeito(self, chave):
        """Confere a acao anterior. True se `chave` ja foi feita duas vezes e nada mudou: devolve a decisao."""
        if self._conferir:
            ant, t = self._conferir
            mudou = self.captura.mudou_em > t
            self.repetidas[ant] = 0 if mudou else self.repetidas.get(ant, 0) + 1
            self._nulas = {} if mudou else {**self._nulas, ant: 1}
            self._conferir = None
        if not getattr(self.cerebro, "mira", False) or chave not in self._nulas or self.repetidas.get(chave, 0) < 2:
            return False
        self.repetidas[chave] = 0               # avisa uma vez; se ele insistir, faz
        self._nota("Nesta tela, isto já foi feito e não muda nada: " + "; ".join(list(self._nulas)[-8:]) +
                   ". Não repita nenhum deles. Olhe a imagem atual de novo e escolha outra coisa.")
        if self.memoria and self.memoria.agora():
            self._extra = [("A tela agora, de novo:", self._reduzir(self.memoria.agora().imagem(), self.VISTA))]
        return True

    # ───────── agir ─────────
    def _frase(self, c):
        # Mostra o comando, sem narrar intenções nem revelar o conteúdo digitado.
        return "Comando · " + (c.nome if c.nome in ("digita", "marca") else str(c)[:90])

    def _elemento(self, n, ep):
        """Elemento n conferido contra o quadro ATUAL: se a tela mudou desde a leitura, le de novo."""
        if self.mapa is None:
            self.perceber()
        for tentativa in range(2):
            e = self.mapa.por_id(n)
            q = self.captura.depois_de(time.monotonic() - .25, .6)
            r = (e.x0, e.y0, e.x1, e.y1) if e else None
            fresco = (e and q and self.mapa.quadro and self._achar_alvo() == self.mapa.hwnd and win.rect(self.mapa.hwnd) == self.mapa.rect
                      and diferenca(self.mapa.quadro.recorte(r, 3), q.recorte(r, 3)) < .3)
            if fresco:
                break
            if tentativa:
                raise Falha(f"isso não está mais na tela" if e is None else f"isso está mudando; espere")
            self._checar(ep)
            self.captura.assentar(time.monotonic() - .2, limite=1, vivo=lambda: self._vivo(ep))
            self.perceber()
        if not e.ativo:
            raise Falha(f"isso está inativo")
        return e

    def _ponto_livre(self, x, y):
        """Nada de outro programa por cima do ponto."""
        self.barra.abrir_caminho(x, y)
        h = win.em_ponto(x, y)
        if h and h != self.alvo and win.pid(h) != win.pid(self.alvo):
            if win.trazer(self.alvo):
                time.sleep(.12)
                h = win.em_ponto(x, y)
            if h != self.alvo and win.pid(h) != win.pid(self.alvo):
                raise Falha(f"o ponto está coberto por “{win.titulo(h)[:40] or win.classe(h)}”")

    def _confirmar(self, motivo, ep):
        self._tem_resposta.clear()
        self._resposta = False
        self._estado("confirmando", motivo)
        while not self._tem_resposta.wait(.1):
            self._checar(ep)
        self._checar(ep)
        if not self._resposta:
            raise Falha("o usuário não autorizou")
        self.emitir({"tipo": "aviso", "texto": f"Autorizado: {motivo}"})

    def _focar(self, ep):
        if win.u32.GetForegroundWindow() != self.alvo:
            win.trazer(self.alvo)
            time.sleep(.08)
        f = win.u32.GetForegroundWindow()
        if f != self.alvo and win.pid(f) != win.pid(self.alvo):
            raise Falha(f"“{win.titulo(self.alvo)[:40]}” não veio para a frente")

    def _agir(self, c, ep):
        if self.somente_leitura and c.nome not in FALA:
            raise Falha("pergunta em modo de leitura, responda sem controlar o computador")
        if c.nome in FALA:
            self._checar(ep)
        else:
            self._esperar_vez(ep)
        antes = self.alvo
        self._achar_alvo()
        if c.alvo:
            c = replace(c, n=self._pelo_nome(c.alvo, c.nome == "digita"), m=self._pelo_nome(c.alvo2) if c.alvo2 else c.m, alvo="", alvo2="")
        if antes and self.alvo != antes and (c.nome in ("tecla", "rola") or (c.nome == "digita" and c.n is None)) and self._ult_acao not in MUDA_JANELA:
            raise Falha("outra janela veio para a frente")
        if c.nome not in ("diz", "pergunta", "pronto"):
            f = self._frase(c)
            self._estado("agindo", f)
            self.emitir({"tipo": "acao", "texto": f})
        try:
            r = getattr(self, "_" + c.nome)(c, ep)
        finally:
            restaurar = getattr(self.barra, "restaurar_cliques", None)
            if restaurar:
                restaurar()
        self._ult_acao, self._ult_t = c.nome, getattr(self, "_t_acao", time.monotonic())
        return r

    def _pelo_nome(self, nome, editavel=False):
        for ler in (lambda: self.mapa or self.perceber(), self.perceber):
            m = ler()
            e = achar(m, nome, editavel) or achar(m, nome)
            if e:
                return e.id
        n = sum(norm(e.nome) == norm(nome) for e in self.mapa.elementos)
        raise Falha(f"há {n} com o nome “{nome}”; aponte a caixa na imagem" if n > 1 else f"não há “{nome}” na janela; aponte a caixa na imagem")

    def _marcar_t(self):
        self._t_acao = time.monotonic()

    def _lugar(self, c, ep, caixa=None):
        """(x, y, area) do que o comando aponta: elemento da lista ou caixa medida na imagem."""
        caixa = caixa or c.caixa
        if not caixa:
            e = self._elemento(c.n, ep)
            x, y = e.centro
            return x, min(y, e.y0 + 60) if e.tipo == "documento" else y, (e.x0, e.y0, e.x1, e.y1), e
        cx, cy = (caixa[0] + caixa[2]) / 2, (caixa[1] + caixa[3]) / 2
        if c.nome != "olha" and not getattr(self.cerebro, "mira", False) and not any(m[0] <= cx <= m[2] and m[1] <= cy <= m[3] for m in self.medidas):
            raise Falha("essa posição foi chutada; meça antes com procura")
        r = self.vistos[-1][1].rect if self.vistos else None
        if r is None or r != win.rect(self.alvo):
            raise Falha("a janela mudou de lugar ou é outra desde a imagem; olhe de novo")
        o = self.captura.ultimo.origem           # a imagem so cobre a parte da janela que esta no monitor
        x0, y0 = max(r[0], o[0]), max(r[1], o[1])
        h, w = self.captura.ultimo.recorte(r).shape[:2]
        p = lambda i, t: round(caixa[i] * t / 1000)
        a = (x0 + min(p(0, w), p(2, w)), y0 + min(p(1, h), p(3, h)), x0 + max(p(0, w), p(2, w)), y0 + max(p(1, h), p(3, h)))
        x, y = min((a[0] + a[2]) // 2, x0 + w - 1), min((a[1] + a[3]) // 2, y0 + h - 1)
        # o nome do que esta escrito ali decide se precisa confirmar
        e = min((e for e in (self.mapa.elementos if self.mapa else []) if e.x0 - 4 <= x <= e.x1 + 4 and e.y0 - 4 <= y <= e.y1 + 4),
                key=lambda e: (e.x1 - e.x0) * (e.y1 - e.y0), default=None)
        return x, y, a, e

    def _clicar_em(self, c, ep, vezes=1, botao="left"):
        x, y, _, e = self._lugar(c, ep)
        motivo = motivo_sensivel(c, e)
        if motivo:
            self._confirmar(motivo, ep)
            x, y, _, e = self._lugar(c, ep)      # a tela pode ter mudado enquanto voce decidia
            self._estado("agindo", self._frase(c))
        self._ponto_livre(x, y)
        self._focar(ep)
        self.barra.alvo(x, y)
        self._marcar_t()
        self.maos.clicar(x, y, vezes, botao)
        return e

    def _clica(self, c, ep): self._clicar_em(c, ep)
    def _duplo(self, c, ep): self._clicar_em(c, ep, 2)
    def _direito(self, c, ep): self._clicar_em(c, ep, 1, "right")

    def _digita(self, c, ep):
        if c.caixa:
            self._clicar_em(Comando("clica", caixa=c.caixa), ep)
            time.sleep(.1)
        elif c.n is not None:
            e = self._elemento(c.n, ep)
            if e.tipo not in EDITAVEIS and e.tipo not in ("texto", "número", "item", "linha"):
                raise Falha(f"“{e.nome}” é {e.tipo}, não aceita texto" + ("; use clica para marcar ou desmarcar" if e.marcado is not None else ""))
            e = self._clicar_em(Comando("clica", c.n), ep)
            if e.senha:
                raise Falha("campo de senha: o próprio usuário deve digitar")
            time.sleep(.1)
        self._focar(ep)
        f = self.leitor.foco()
        if f is not None and f.senha:
            raise Falha("campo de senha: o próprio usuário deve digitar")
        self._marcar_t()
        self.maos.digitar(c.texto)

    def _tecla(self, c, ep):
        self._focar(ep)
        cls = win.classe(self.alvo)
        motivo = motivo_sensivel(c, None, self.leitor.foco(), win.titulo(self.alvo), win.exe(self.alvo),
                                 cls == "#32770" and norm(win.titulo(self.alvo)) in ("executar", "run"))
        if motivo:
            self._confirmar(motivo, ep)
            self._estado("agindo", self._frase(c))
            self._focar(ep)
        self._marcar_t()
        try:
            self.maos.tecla(c.texto, c.n or 1)
        except ValueError as exc:
            raise Falha(str(exc))

    def _rola(self, c, ep):
        l, t, r, b = win.rect(self.alvo)
        x, y = self.maos.posicao()
        if not (l < x < r and t < y < b):
            x, y = (l + r) // 2, (t + b) // 2
        self._ponto_livre(x, y)
        self._marcar_t()
        self.maos.rolar(x, y, (c.n or 5) * (1 if c.texto == "cima" else -1))
        self.medidas.clear()

    def _arrasta(self, c, ep):
        a = self._lugar(c, ep)
        b = self._lugar(Comando("clica", c.m), ep) if not c.caixa2 else self._lugar(c, ep, c.caixa2)
        motivo = motivo_sensivel(c, b[3])
        if motivo:
            self._confirmar(motivo, ep)
            self._estado("agindo", self._frase(c))
        self._ponto_livre(*a[:2])
        self._ponto_livre(*b[:2])
        self._focar(ep)
        self._marcar_t()
        self.maos.arrastar(a[:2], b[:2])

    def _espera(self, c, ep):
        self._marcar_t()
        if c.texto:                             # espera mudar: vale tambem o que mudou enquanto o modelo pensava
            fim = time.monotonic() + getattr(self.cerebro, "espera_mudar", 12)
            while time.monotonic() < fim:
                self._checar(ep)
                nova = self.memoria.agora() if self.memoria else None
                if (nova.t if nova else self.captura.mudou_em) > self._contado and time.monotonic() - (nova.t if nova else self.captura.mudou_em) > .12:
                    break
                if self.memoria and self.memoria.desde(self._contado, 1):
                    break
                if hasattr(self.captura, "novo"):
                    with self.captura.novo:
                        self.captura.novo.wait(.05)
                else:
                    time.sleep(.03)
            else:
                self._nota('A espera terminou sem mudança na tela.')
            return
        fim = time.monotonic() + (c.n or 1)
        while time.monotonic() < fim:
            self._checar(ep)
            time.sleep(.05)

    def _nova_janela(self, antes, ep, limite=10):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            self._checar(ep)
            f = win.u32.GetForegroundWindow()
            if f and f != antes and win.pid(f) != win.MEU_PID and win.titulo(f) and win.classe(f) not in win._SHELL:
                self.alvo = f
                self._achar_alvo()
                self.captura.assentar(time.monotonic(), minimo=.3, calmo=.35, limite=2.5, vivo=lambda: self._vivo(ep))
                return True
            time.sleep(.06)
        return False

    def _abre(self, c, ep):
        if self._apps is None:
            self._apps = listar_apps()
        app = escolher_app(self._apps, c.texto)
        if not app:
            raise Falha(f"não achei o programa “{c.texto}”")
        antes = win.u32.GetForegroundWindow()
        if win.pid(antes) == win.MEU_PID:
            antes = self.alvo
        self._marcar_t()
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app["AppID"]])
        if not self._nova_janela(antes, ep):
            raise Falha(f"“{app['Name']}” não abriu uma janela em 10 s")

    def _site(self, c, ep):
        url = c.texto if re.match(r"https?://", c.texto) else "https://" + c.texto
        if not re.fullmatch(r"https?://[^\s\"<>]+", url):
            raise Falha("endereço inválido")
        antes = win.u32.GetForegroundWindow()
        self._marcar_t()
        webbrowser.open(url)
        if not self._nova_janela(antes, ep, 4):       # navegador ja estava na frente: nova aba
            self.captura.assentar(self._t_acao, calmo=.5, limite=4, vivo=lambda: self._vivo(ep))

    def _janela(self, c, ep):
        q = norm(c.texto)
        hs = [h for h in win.principais() if q and q in norm(win.titulo(h))]
        if not hs:
            raise Falha(f"nenhuma janela aberta com “{c.texto}”")
        self._marcar_t()
        win.trazer(hs[0])
        self.alvo = hs[0]
        self._focar(ep)

    def _olha(self, c, ep):
        if c.n is not None:
            cena = next((v for n, v in self.vistos if n == c.n), None)
            if cena is None:
                raise Falha(f"não há quadro {c.n}")
            if c.n in self._consultas:
                raise Falha("esse quadro já foi exibido. Use a imagem anterior ou peça um recorte.")
            self._consultas.add(c.n)
            img = self.fluxo.vista(c.n, cena, self.VISTA, self._reduzir) if getattr(self, "fluxo", None) else self._reduzir(cena.imagem(), self.VISTA)
            self._extra.append((f"Quadro {c.n}:", img))
            self._marcar_t()
            return
        _, _, r, _ = self._lugar(c, ep)
        img = self.captura.depois_de(time.monotonic(), .6).recorte(r, 12)
        if img is None:
            raise Falha("não consegui capturar essa área")
        self._extra.append((f"Parte {list(c.caixa)} ampliada (as coordenadas continuam as da janela inteira):", self._reduzir(img, self.FOCO)))
        self._marcar_t()

    def _procura(self, c, ep):
        cena = next((v for n, v in self.vistos if n == c.n), None)
        if cena is None:
            raise Falha(f"não há quadro {c.n}")
        if cena.rect != win.rect(self.alvo):
            raise Falha("a janela mudou desde esse quadro")
        chave = (c.n, c.texto.strip())
        if self.fluxo and chave in self.fluxo.localizacoes:
            cxs = self.fluxo.localizacoes[chave]
        else:
            img = self.fluxo.vista(c.n, cena, self.FOCO, self._reduzir) if self.fluxo else self._reduzir(cena.imagem(), self.FOCO)
            cxs = self.cerebro.localizar(img, c.texto, lambda: not self._vivo(ep))
            if self.fluxo and cxs is not None:
                self.fluxo.guardar(self.fluxo.localizacoes, chave, cxs)
        self._checar(ep)
        if cxs is None:
            raise Interrompido()
        self.medidas = (self.medidas + cxs)[-200:]
        self._nota(f"No quadro {c.n}, {c.texto}: " + (" ".join(str(list(x)) for x in cxs) if cxs else "nada encontrado"))
        self._marcar_t()

    def _relembra(self, c, ep):
        cena = self.memoria.em(c.n) if self.memoria else None
        if cena is None:
            raise Falha("não guardei imagem desse momento")
        self._extra.append((f"Como a janela estava há {c.n} s:", self._reduzir(cena.imagem(), self.VISTA)))
        self._marcar_t()

    def _marca(self, c, ep):
        self.barra.anotar(self._lugar(c, ep)[2], c.texto)
        self._marcar_t()

    def _diz(self, c, ep):
        self.barra.mensagem(c.texto)
        self.emitir({"tipo": "fala", "texto": c.texto})
        self._marcar_t()

    def _pergunta(self, c, ep):
        self.ativa = False                       # a resposta chega como novo pedido, com a conversa intacta
        self._falar(c.texto, "pergunta")
        return "final"

    def _pronto(self, c, ep):
        self._concluir(c.texto)
        return "final"

    def _falar(self, texto, tipo="fala"):
        self.barra.mensagem(texto)              # texto fica na tela ate voce fechar ou pedir outra coisa
        self.emitir({"tipo": tipo, "texto": texto})
        self._estado("pronto")

    def _concluir(self, texto):
        self.ativa = False
        self.emitir({"tipo": "concluido", "texto": texto})
        if texto:
            self.barra.mensagem(texto)
        self._estado("pronto")


def listar_apps():
    p = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                       capture_output=True, timeout=30, creationflags=0x08000000)
    d = json.loads(p.stdout.decode("utf-8", "replace") or "[]")
    return d if isinstance(d, list) else [d]


_APELIDOS = {"navegador": "google chrome", "chrome": "google chrome", "explorador": "explorador de arquivos", "explorer": "explorador de arquivos",
             "arquivos": "explorador de arquivos", "notepad": "bloco de notas", "calc": "calculadora", "vscode": "visual studio code", "vs code": "visual studio code",
             "edge": "microsoft edge", "terminal": "terminal", "configuracao": "configuracoes"}


def escolher_app(apps, nome):
    q = norm(nome)
    q = _APELIDOS.get(q, q)
    if not q:
        return None
    nomes = [(norm(a["Name"]), a) for a in apps if not re.search(r"desinstalar|uninstall", norm(a["Name"]))]
    for teste in (lambda n: n == q, lambda n: n.startswith(q + " "), lambda n: all(p in n.split() for p in q.split())):
        c = [x for x in nomes if teste(x[0])]
        if c:
            return min(c, key=lambda x: len(x[0]))[1]
    p = difflib.get_close_matches(q, [n for n, _ in nomes], 1, .78)
    return next(a for n, a in nomes if n == p[0]) if p else None
