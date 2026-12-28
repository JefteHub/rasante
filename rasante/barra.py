"""Interface flutuante (Qt, thread principal): barra de conversa, cartoes com X e marcas na tela.

Tudo daqui fica FORA da captura de tela, entao o agente nao se ve e nenhum aplicativo e alterado.
Os aneis deixam o clique passar; os cartoes tem X. Metodos publicos podem ser chamados de qualquer thread.
"""
import ctypes
import json
import math
import threading
import time
from pathlib import Path

from rasante import win          # antes do Qt: fixa o modo de DPI
from rasante.cursor import COR, Cursor

import os
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")      # 1 unidade = 1 pixel fisico, como no resto do Rasante
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFocusEvent, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPalette
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

ACENTO = QColor(*COR)
ROTULO = {"iniciando": "Preparando…", "pronto": "O que vamos fazer?", "pensando": "Pensando…", "agindo": "Fazendo…", "confirmando": "Posso continuar?",
          "assumiu": "Você no controle", "pausado": "Parado. Diga como seguir", "erro": "Algo deu errado", "encerrado": "Até logo"}
CORES = {"preto": "#1f2023", "branco": "#ffffff", "azul": "#2563eb", "vermelho": "#dc2626", "verde": "#15803d", "amarelo": "#fde68a", "laranja": "#ff7a45",
         "roxo": "#7c3aed", "rosa": "#f9a8d4", "cinza": "#4b5563", "bege": "#f5e9d6", "ciano": "#a5f3fc"}
CONFIG = Path(__file__).resolve().parents[1] / "runtime" / "rasante.json"


def ler_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def gravar_config(**mudar):
    c = {**ler_config(), **mudar}
    CONFIG.parent.mkdir(exist_ok=True)
    CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    return c


class _Ponte(QObject):
    chamar = Signal(object)


class _Flutuante(QWidget):
    """Janela sem moldura, translucida, sempre visivel, que nao rouba foco nem aparece na captura."""

    def __init__(self, k, passa_clique=False):
        f = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint | Qt.WindowDoesNotAcceptFocus
        super().__init__(None, f | (Qt.WindowTransparentForInput if passa_clique else Qt.Widget))
        self.k = k
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.invisivel = bool(win.u32.SetWindowDisplayAffinity(int(self.winId()), 0x11))

    def p(self, v):
        return round(v * self.k)

    def fonte(self, px, peso=QFont.Normal):
        f = QFont("Segoe UI Variable Text"); f.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
        f.setPixelSize(self.p(px)); f.setWeight(peso); f.setHintingPreference(QFont.PreferNoHinting)
        return f

    def caixa(self, q, r, raio, fundo, borda):
        """Cartao com sombra suave em volta."""
        q.setRenderHint(QPainter.Antialiasing)
        q.setPen(Qt.NoPen)
        for i in range(12, 0, -1):
            q.setBrush(QColor(0, 0, 0, 3))
            s = i * 1.05 * self.k
            q.drawRoundedRect(r.adjusted(-s, -s + self.p(3), s, s + self.p(3)), raio + s, raio + s)
        q.setBrush(fundo); q.setPen(QPen(borda, max(1, self.k)))
        q.drawRoundedRect(r, raio, raio)

    def xis(self, q, c, r, cor):
        q.setPen(QPen(cor, 1.5 * self.k, Qt.SolidLine, Qt.RoundCap))
        q.drawLine(c.x() - r, c.y() - r, c.x() + r, c.y() + r)
        q.drawLine(c.x() - r, c.y() + r, c.x() + r, c.y() - r)


class Cartao(_Flutuante):
    """Texto com X. Com `botoes`, pede uma escolha."""

    def __init__(self, k, texto, fundo, letra, ao_fechar=None, botoes=None, largura=340):
        super().__init__(k)
        self.fundo, self.letra, self.ao_fechar, self.botoes, self.largura = QColor(fundo), QColor(letra), ao_fechar, botoes or [], largura
        self.m = self.p(14)
        self.setMouseTracking(True)
        self.sobre = None
        self.f, self.fb = self.fonte(14), self.fonte(13, QFont.DemiBold)
        self.trocar(texto)

    def trocar(self, texto, minimo=0):
        """(Re)mede o cartao para o texto; `minimo` evita que a largura encolha enquanto a resposta chega."""
        self.texto = texto
        p, largura = self.p, self.largura
        fm = QFontMetrics(self.f)
        r = fm.boundingRect(0, 0, p(largura) - p(50), 9999, Qt.TextWordWrap, texto)
        lb = [QFontMetrics(self.fb).horizontalAdvance(t) + p(28) for t, _ in self.botoes]
        w = max(minimo, r.width() + p(50), sum(lb) + p(8) * len(lb) + p(28))
        h = r.height() + p(24) + (p(44) if self.botoes else 0)
        self.corpo = QRectF(self.m, self.m, w, h)
        self.rt = QRectF(self.m + p(14), self.m + p(12), w - p(48), r.height() + p(2))
        self.rx = QRectF(self.m + w - p(32), self.m + p(8), p(24), p(24))
        x, self.rb = self.m + p(14), []
        for l in lb:
            self.rb.append(QRectF(x, self.m + h - p(44), l, p(32))); x += l + p(8)
        self.resize(round(w + 2 * self.m), round(h + 2 * self.m))
        self.update()

    def paintEvent(self, _):
        q = QPainter(self)
        fraco = QColor(self.letra); fraco.setAlpha(36)
        self.caixa(q, self.corpo, self.p(12), self.fundo, fraco)
        q.setFont(self.f); q.setPen(self.letra)
        q.drawText(self.rt, Qt.TextWordWrap, self.texto)
        if self.sobre == "x":
            q.setPen(Qt.NoPen); q.setBrush(fraco); q.drawEllipse(self.rx)
        cx = QColor(self.letra); cx.setAlpha(255 if self.sobre == "x" else 140)
        self.xis(q, self.rx.center(), self.p(4), cx)
        q.setFont(self.fb)
        for i, (r, (t, _)) in enumerate(zip(self.rb, self.botoes)):
            q.setPen(Qt.NoPen)
            f = QColor(ACENTO) if i == 0 else QColor(fraco)
            q.setBrush(f.lighter(112) if self.sobre == i and i == 0 else f)
            q.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            q.setPen(QColor("#1c0f08") if i == 0 else self.letra)
            q.drawText(r, Qt.AlignCenter, t)

    def _onde(self, pt):
        return "x" if self.rx.contains(pt) else next((i for i, r in enumerate(self.rb) if r.contains(pt)), None)

    def mouseMoveEvent(self, e):
        s = self._onde(e.position())
        if s != self.sobre:
            self.sobre = s
            self.setCursor(Qt.PointingHandCursor if s is not None else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, _):
        self.sobre = None; self.update()

    def mouseReleaseEvent(self, e):
        s = self._onde(e.position())
        if s == "x":
            self.fechar()
        elif s is not None:
            self.botoes[s][1]()

    def fechar(self):
        cb, self.ao_fechar = self.ao_fechar, None
        self.hide(); self.deleteLater()
        if cb:
            cb()


class Anel(_Flutuante):
    """Elipse que se desenha em volta do alvo, ou a onda curta de um clique."""

    def __init__(self, k, r, onda=False):
        super().__init__(k, passa_clique=True)
        g = self.p(12)
        self.setGeometry(r[0] - g, r[1] - g, r[2] - r[0] + 2 * g, r[3] - r[1] + 2 * g)
        self.onda, self.v = onda, 0.0
        a = self.an = QVariantAnimation(self)
        a.setStartValue(0.0); a.setEndValue(1.0); a.setDuration(380 if onda else 520)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.valueChanged.connect(self._anda)
        if onda:
            a.finished.connect(self.close); a.finished.connect(self.deleteLater)
        a.start()

    def _anda(self, v):
        self.v = v; self.update()

    def paintEvent(self, _):
        q = QPainter(self); q.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(self.p(4), self.p(4), -self.p(4), -self.p(4))
        c = QColor(ACENTO)
        if self.onda:
            c.setAlphaF(1 - self.v)
            q.setPen(QPen(c, 2.5 * self.k))
            l = r.width() * (.25 + .75 * self.v)
            q.drawEllipse(r.center(), l / 2, l / 2)
            return
        for cor, larg in ((QColor(255, 255, 255, 150), 5.5), (c, 3)):
            q.setPen(QPen(cor, larg * self.k, Qt.SolidLine, Qt.RoundCap))
            q.drawArc(r, 110 * 16, round(-372 * 16 * self.v))


class _Campo(QLineEdit):
    def __init__(self, dono):
        super().__init__(dono)
        self.dono = dono

    def mousePressEvent(self, e):
        self.dono.b._focar()
        super().mousePressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.dono.b._perdeu_foco()


class Pilula(_Flutuante):
    """A barra. Parada e curta e so tem o convite; cresce para escrever ou trabalhar. O mouse em cima revela ajustes e fechar.

    A janela tem sempre o tamanho maximo (o que esta vazio deixa o clique passar), entao nada treme enquanto ela cresce.
    """
    ALT, CURTA, LONGA, LADO = 44, 236, 440, 84

    def __init__(self, k, b):
        super().__init__(k)
        self.b, self.m = b, self.p(18)
        self.larg, self.fase, self.est, self.sobre, self._pega = float(self.p(self.CURTA)), 0.0, "iniciando", None, None
        self.ctl, self._dentro = 0.0, False
        self.setMouseTracking(True)
        self.campo = c = _Campo(self)
        c.setFrame(False); c.setFont(self.fonte(14.5)); c.setMaxLength(2000)
        c.setStyleSheet("QLineEdit{background:transparent;color:#f4f4f5;placeholder-text-color:#b4b6bd;selection-background-color:#ff7a45;selection-color:#1c0f08}")
        pal = c.palette(); pal.setColor(QPalette.PlaceholderText, QColor("#b4b6bd")); c.setPalette(pal)
        c.setPlaceholderText(ROTULO["iniciando"])
        c.returnPressed.connect(b._enviar)
        c.textChanged.connect(self._mudou)
        self.resize(self.p(self.LONGA + 2 * self.LADO) + 2 * self.m, self.p(self.ALT) + 2 * self.m)
        self._medir()
        self.rel = QTimer(self); self.rel.timeout.connect(self._pulsa)
        self.an_larg, self.an_ctl = self._anima(260, self._largura), self._anima(140, self._controles)
        self.adeus = QTimer(self); self.adeus.setSingleShot(True); self.adeus.setInterval(500)
        self.adeus.timeout.connect(lambda: self._dentro or self._vai(self.an_ctl, self.ctl, 0.0))

    def _anima(self, ms, fn):
        a = QVariantAnimation(self); a.setDuration(ms); a.setEasingCurve(QEasingCurve.OutCubic); a.valueChanged.connect(fn)
        return a

    @staticmethod
    def _vai(a, de, ate):
        if a.state() == a.State.Running and a.endValue() == ate:
            return
        a.stop(); a.setStartValue(de); a.setEndValue(ate); a.start()

    def _largura(self, v):
        self.larg = v; self._medir(); self.update()

    def _controles(self, v):
        self.ctl = v; self.update()

    def _medir(self):
        p, m = self.p, self.m
        x, h = (self.width() - self.larg) / 2, p(self.ALT)
        self.corpo = QRectF(x, m, self.larg, h)
        self.rb = QRectF(x + self.larg - p(38), m + p(6), p(32), p(32))
        fim = p(48) if self.modo_botao() else p(18)
        self.campo.setGeometry(round(x) + p(18), m + p(4), round(self.larg) - p(18) - fim, h - p(8))
        a, d = x + self.larg + p(10), p(32)
        self.rg, self.rx = QRectF(a, m + p(6), d, d), QRectF(a + d + p(6), m + p(6), d, d)

    def ajustar(self):
        """Curta quando nao ha nada acontecendo, comprida para escrever ou acompanhar."""
        longa = self.est != "pronto" or getattr(self.b, "escrevendo", False) or bool(self.campo.text())
        alvo = float(self.p(self.LONGA if longa else self.CURTA))
        if alvo != self.larg:
            self._vai(self.an_larg, self.larg, alvo)
        self._medir(); self.update()

    def _mudou(self, _):
        self.ajustar()

    def _pulsa(self):
        if hasattr(self, "_inicio_etapa"):
            segundos = int(time.monotonic() - self._inicio_etapa)
            if segundos != self._segundos:
                self._segundos = segundos
                self.campo.setPlaceholderText(f"{self._etapa}  {segundos} s" if segundos > 2 else self._etapa)
        self.fase = (self.fase + .035) % 1; self.update(self.rb.toRect().adjusted(-8, -8, 8, 8))

    def estado(self, e, texto):
        self.est = e
        rot = ROTULO.get(e, e)
        if texto and e in ("agindo", "pensando", "iniciando"):
            rot = texto[0].upper() + texto[1:]
        self.campo.setPlaceholderText(rot if len(rot) < 52 else rot[:51] + "…")
        if e in ("pensando", "agindo", "iniciando"):
            self._inicio_etapa, self._segundos = time.monotonic(), -1
            self._etapa = self.campo.placeholderText()
            self.rel.isActive() or self.rel.start(33)
        else:
            self.rel.stop(); self.fase = 0
        self.ajustar()

    def modo_botao(self):
        """O que o botao faz agora; vazio = nao ha botao."""
        if self.campo.text().strip():
            return "enviar"
        return {"pausado": "seguir", "pensando": "parar", "agindo": "parar", "assumiu": "parar", "confirmando": "parar"}.get(self.est, "")

    def paintEvent(self, _):
        q, p = QPainter(self), self.p
        foco = getattr(self.b, "escrevendo", False)
        self.caixa(q, self.corpo, p(self.ALT) / 2, QColor(32, 33, 36, 250), QColor(255, 255, 255, 84 if foco else 26))
        modo = self.modo_botao()
        if modo:
            q.setPen(Qt.NoPen); q.setBrush(QColor("#ffffff" if self.sobre == "b" else "#ececee")); q.drawEllipse(self.rb)
        if self.rel.isActive():         # traco girando em volta do botao = trabalhando
            q.setBrush(Qt.NoBrush); q.setPen(QPen(ACENTO, 2 * self.k, Qt.SolidLine, Qt.RoundCap))
            g = 3 * self.k if modo else -8 * self.k
            q.drawArc(self.rb.adjusted(-g, -g, g, g), round(-self.fase * 5760), 90 * 16)
        i, o = QColor("#1b1c1f"), self.rb.center()
        if modo == "parar":
            q.setPen(Qt.NoPen); q.setBrush(i); q.drawRoundedRect(QRectF(o.x() - p(5), o.y() - p(5), p(10), p(10)), p(2), p(2))
        elif modo == "seguir":
            t = QPainterPath(); t.moveTo(o.x() - p(3), o.y() - p(6)); t.lineTo(o.x() + p(6), o.y()); t.lineTo(o.x() - p(3), o.y() + p(6)); t.closeSubpath()
            q.fillPath(t, i)
        elif modo:
            q.setPen(QPen(i, 1.9 * self.k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); q.setBrush(Qt.NoBrush)
            t = QPainterPath(); t.moveTo(o.x(), o.y() + p(6)); t.lineTo(o.x(), o.y() - p(6))
            t.moveTo(o.x() - p(5), o.y() - p(1)); t.lineTo(o.x(), o.y() - p(6)); t.lineTo(o.x() + p(5), o.y() - p(1))
            q.drawPath(t)
        if self.ctl > .01:
            q.setOpacity(self.ctl)
            for nome, r in self._extras():
                q.setPen(QPen(QColor(255, 255, 255, 26), max(1, self.k)))
                q.setBrush(QColor(62, 63, 68, 250) if self.sobre == nome else QColor(32, 33, 36, 250)); q.drawEllipse(r)
                cor = QColor("#ffffff" if self.sobre == nome else "#c9cbd1")
                self.xis(q, r.center(), p(4), cor) if nome == "x" else self._engrenagem(q, r.center(), cor)

    def _extras(self):
        """Sem ajustes (Rasante aberto por outro programa), o X ocupa o primeiro lugar."""
        return [("g", self.rg), ("x", self.rx)] if getattr(self.b, "tem_ajustes", False) else [("x", self.rg)]

    def _engrenagem(self, q, c, cor):
        k = self.k
        t = QPainterPath()
        for i in range(32):                     # oito dentes: raio alto e baixo, dois pontos cada
            r = (7.6 if i % 4 < 2 else 5.7) * k
            a = 2 * math.pi * (i + .5) / 32 - math.pi / 16
            pt = QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a))
            t.lineTo(pt) if i else t.moveTo(pt)
        t.closeSubpath()
        q.setPen(QPen(cor, 1.4 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); q.setBrush(Qt.NoBrush)
        q.drawPath(t); q.drawEllipse(c, 2.4 * k, 2.4 * k)

    def _onde(self, pt):
        if self.modo_botao() and self.rb.contains(pt):
            return "b"
        return next((n for n, r in self._extras() if r.contains(pt)), None) if self.ctl > .3 else None

    def enterEvent(self, _):
        self._dentro = True; self.adeus.stop(); self._vai(self.an_ctl, self.ctl, 1.0)

    def leaveEvent(self, _):
        self._dentro, self.sobre = False, None
        self.adeus.start(); self.update()

    def mousePressEvent(self, e):
        if self._onde(e.position()) is None:
            self._pega = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._pega is not None and e.buttons():
            self.move(e.globalPosition().toPoint() - self._pega); self.b._posicionar()
            return
        s = self._onde(e.position())
        if s != self.sobre:
            self.sobre = s; self.setCursor(Qt.PointingHandCursor if s else Qt.ArrowCursor); self.update()

    def mouseReleaseEvent(self, e):
        s = None if self._pega is not None else self._onde(e.position())
        self._pega = None
        if s == "x":
            self.b.cb["fechar"]()
        elif s == "g":
            self.b._abrir_ajustes()
        elif s == "b":
            m = self.modo_botao()
            if m == "parar":                    # responde ao clique antes de qualquer outra coisa
                self.b.cursor.desligar(); self.estado("pausado", ""); self.b.cb["pausar"]()
            else:
                self.b._enviar() if m == "enviar" else self.b.cb["continuar"]()


class Barra:
    def __init__(self, ao_pedir, ao_pausar, ao_continuar, ao_fechar, ao_responder, ajustes=None):
        """`ajustes`: {"reiniciar": fn, "velocidade": fn(v)}; sem isso a engrenagem nao aparece."""
        self.ajustes, self.tem_ajustes, self.painel = ajustes, bool(ajustes), None
        self.cb = dict(pedir=ao_pedir, pausar=ao_pausar, continuar=ao_continuar, fechar=ao_fechar, responder=ao_responder)
        self.app = QApplication.instance() or QApplication(["rasante"])
        self.app.setQuitOnLastWindowClosed(False)
        self.ponte = _Ponte()
        self.ponte.chamar.connect(lambda fn: fn(), Qt.QueuedConnection)
        self.escrevendo = False             # o teclado do usuario pertence a barra, mesmo com outro app na frente
        self.k = max(1.0, self.app.primaryScreen().logicalDotsPerInch() / 96)
        c = ler_config()
        self.fundo, self.letra = c.get("fundo", "#26272a"), c.get("letra", "#f2f2f4")
        self.cursor = Cursor(self.k)
        self.msg, self.conf, self.marcas = None, None, []
        self.pil = Pilula(self.k, self)
        g = self.app.primaryScreen().availableGeometry()
        self.pil.move(g.x() + (g.width() - self.pil.width()) // 2, g.y() + self.pil.p(4))
        self.pil.show()
        self.invisivel = self.pil.invisivel
        self.h = int(self.pil.winId())
        self._passando = False

    def _ui(self, fn):
        self.ponte.chamar.emit(fn)

    # ── escrever ──
    def com_foco(self):
        return self.escrevendo

    def focar(self):
        self._ui(self._focar)

    def _focar(self):
        self.escrevendo = True
        ex = win.u32.GetWindowLongPtrW(self.h, -20)
        win.u32.SetWindowLongPtrW(self.h, -20, ex & ~0x08000000)
        win.trazer(self.h)
        self.pil.activateWindow(); self.pil.campo.setFocus()
        self.pil.ajustar()

    def _perdeu_foco(self):
        """O agente trouxe outro programa para a frente: a barra continua recebendo o que voce digita."""
        if self.escrevendo:
            QTimer.singleShot(0, lambda: self.escrevendo and QApplication.sendEvent(self.pil.campo, QFocusEvent(QEvent.FocusIn, Qt.OtherFocusReason)))

    def soltar_foco(self):
        """Voce clicou em outro lugar (ou Alt/Win/Esc): o teclado volta a ser do programa."""
        if self.escrevendo:
            self.escrevendo = False
            self._ui(lambda: (self.pil.campo.clearFocus(), self.pil.ajustar()))

    def tecla_do_usuario(self, t):
        self._ui(lambda: self._tecla(t))

    def _tecla(self, t):
        c = self.pil.campo
        acao = {"\r": self._enviar, "\b": c.backspace, "del": c.del_, "esq": lambda: c.cursorBackward(False), "dir": lambda: c.cursorForward(False),
                "home": lambda: c.home(False), "end": lambda: c.end(False), "^a": c.selectAll, "^c": c.copy, "^v": c.paste, "^x": c.cut, "^z": c.undo}.get(t)
        acao() if acao else c.insert(t) if t.isprintable() else None

    def _enviar(self):
        t = self.pil.campo.text().strip()
        if t:
            self.pil.campo.clear()
            self.cb["pedir"](t)

    # ── ajustes ──
    def abrir_ajustes(self):
        self._ui(self._abrir_ajustes)

    def _abrir_ajustes(self):
        if not self.tem_ajustes:
            return
        if self.painel:
            return self.painel.fechar()
        if self.pil.est in ("agindo", "pensando"):
            self.cb["pausar"]()
        self.escrevendo = False                 # as teclas agora sao do painel
        self.pil.campo.clearFocus(); self.pil.ajustar()
        from rasante.ajustes import Painel
        self.painel = Painel(self.k, self.ajustes, lambda: setattr(self, "painel", None))
        p, g = self.pil, (self.app.screenAt(self.pil.geometry().center()) or self.app.primaryScreen()).availableGeometry()
        y = p.y() + p.height() - p.p(26)
        if y + self.painel.height() > g.bottom():
            y = max(g.top(), p.y() - self.painel.height() + p.p(26))
        self.painel.move(max(g.left(), min(g.right() - self.painel.width(), p.x() + (p.width() - self.painel.width()) // 2)), y)
        self.painel.show(); win.trazer(int(self.painel.winId())); self.painel.activateWindow()

    # ── estados e cartoes ──
    def estado(self, e, texto=""):
        self._ui(lambda: self._estado(e, texto))

    def _estado(self, e, texto):
        self.cursor.ligar() if e == "agindo" else self.cursor.desligar() if e != "pensando" else None
        self.pil.estado(e, texto)
        if self.conf:
            self.conf.ao_fechar = None; self.conf.fechar(); self.conf = None
        if e == "confirmando":
            r = self.cb["responder"]
            self.conf = Cartao(self.k, texto, "#26272a", "#f2f2f4", lambda: r(False), [("Confirmar", lambda: r(True)), ("Não", lambda: r(False))])
            self._posicionar(); self.conf.show()
        elif e == "erro" and texto:
            self._mensagem(texto)

    def tomou(self, avisar=True):
        """Chamado no instante em que voce mexe: o cursor volta a ser o seu."""
        if avisar or self.cursor.ligado:
            self._ui(lambda: (self.cursor.desligar(), avisar and self.pil.est in ("agindo", "pensando") and self.pil.estado("assumiu", "")))

    def mensagem(self, texto):
        self._ui(lambda: self._mensagem(texto))

    def escrevendo_resposta(self, texto):
        """Resposta chegando: o mesmo cartao cresce, sem piscar."""
        self._ui(lambda: self._mensagem(texto))

    def _mensagem(self, texto):
        if self.msg and texto[:8] == self.msg.texto[:8]:
            self.msg.trocar(texto, self.msg.corpo.width())
            return self._posicionar()
        if self.msg:
            self.msg.ao_fechar = None; self.msg.fechar()
        self.msg = Cartao(self.k, texto, self.fundo, self.letra, lambda: setattr(self, "msg", None), largura=420)
        self._posicionar(); self.msg.show()

    def _posicionar(self):
        """Cartoes acompanham a barra: embaixo dela, ou em cima se nao couber."""
        p = self.pil
        y = p.y() + p.height() - p.p(22)
        for c in (self.conf, self.msg):
            if c:
                g = (self.app.screenAt(p.geometry().center()) or self.app.primaryScreen()).availableGeometry()
                acima = y + c.height() > g.bottom()
                c.move(max(g.left(), min(g.right() - c.width(), p.x() + (p.width() - c.width()) // 2)), p.y() - c.height() + p.p(22) if acima else y)
                y += c.height() - p.p(20)

    def cores(self, fundo=None, letra=None):
        def f():
            self.fundo, self.letra = CORES.get(fundo, self.fundo), CORES.get(letra, self.letra)
            if fundo and not letra:         # sem pedir letra, garante leitura
                self.letra = "#1f2023" if QColor(self.fundo).lightnessF() > .55 else "#f2f2f4"
            gravar_config(fundo=self.fundo, letra=self.letra)
            for c in [self.msg] + [m[1] for m in self.marcas]:
                if c:
                    c.fundo, c.letra = QColor(self.fundo), QColor(self.letra); c.update()
        self._ui(f)

    # ── marcas ──
    def alvo(self, x, y):
        r = round(22 * self.k)
        self._ui(lambda: self._onda(x, y, r))

    def _onda(self, x, y, r):
        self._ult_onda = a = Anel(self.k, (x - r, y - r, x + r, y + r), onda=True)
        a.show()

    def anotar(self, r, texto):
        self._ui(lambda: self._anotar(r, texto))

    def _anotar(self, r, texto):
        p = self.pil.p
        anel = Anel(self.k, r)
        cart = Cartao(self.k, texto or "Aqui", self.fundo, self.letra)
        marca = (anel, cart)
        def sair():
            anel.close(); anel.deleteLater()
            if marca in self.marcas:
                self.marcas.remove(marca)
        cart.ao_fechar = sair
        g = (self.app.screenAt(QPoint((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)) or self.app.primaryScreen()).availableGeometry()
        cabe = r[3] + cart.height() + p(8) < g.bottom()
        x, y = r[0] - cart.m, r[3] + p(4) if cabe else r[1] - cart.height() - p(4)
        ocupado = [c.geometry() for _, c in self.marcas] + [self.pil.geometry()]
        cart.move(max(g.left(), min(g.right() - cart.width(), x)), max(g.top(), y))
        for o in ocupado:                   # duas marcas vizinhas: o cartao novo desce
            if cart.geometry().intersects(o):
                cart.move(cart.x(), min(g.bottom() - cart.height(), o.bottom() - p(16)))
        self.marcas.append(marca)
        anel.show(); cart.show()

    def limpar(self):
        self._ui(self._limpar)

    def _limpar(self):
        for _, c in list(self.marcas):
            c.fechar()
        if self.msg:
            self.msg.fechar()

    def abrir_caminho(self, x, y):
        """Se algo nosso esta em cima do ponto a clicar, sai da frente antes do clique."""
        ok = threading.Event()
        def f():
            pt, p = QPoint(int(x), int(y)), self.pil
            if p.geometry().contains(pt) and not self._passando:
                # WS_EX_TRANSPARENT na janela em camadas, só durante a ação.
                ex = win.u32.GetWindowLongPtrW(self.h, -20)
                if not ex & 0x20:
                    win.u32.SetWindowLongPtrW(self.h, -20, ex | 0x20)
                    self._passando = True
            for c in [self.msg] + [m[1] for m in self.marcas]:
                if c and c.geometry().contains(pt):
                    c.fechar()
            ok.set()
        self._ui(f)
        ok.wait(.5)

    def restaurar_cliques(self):
        def restaurar():
            if self._passando:
                ex = win.u32.GetWindowLongPtrW(self.h, -20)
                win.u32.SetWindowLongPtrW(self.h, -20, ex & ~0x20)
                self._passando = False
        self._ui(restaurar)

    def fechar(self):
        self._ui(self.app.quit)

    def laco(self):
        try:
            self.app.exec()
        finally:
            self.cursor.desligar()
