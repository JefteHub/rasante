"""Painel da engrenagem: onde o Rasante pensa (modelo neste PC ou servico por API) e a velocidade do mouse."""
import threading

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from rasante import local, win
from rasante.barra import ACENTO, _Flutuante, gravar_config, ler_config
from rasante.nuvem import SERVICOS, config, endereco_valido, gravar_env, servico, testar

VELOCIDADES = ((.45, "Calmo"), (1, "Normal"), (4, "Rápido"))

# um download continua se o painel fechar: {chave: {"feito", "total", "parar", "erro"}}
_baixando = {}


class _Sinais(QObject):
    baixou = Signal(str)
    testou = Signal(object, str)


_sinais = None


def _gb(n):
    return f"{n / 1e9:.1f} GB".replace(".", ",")


def _baixar(chave):
    d = _baixando[chave] = {"feito": 0, "total": local.tamanho(chave), "parar": False, "erro": "", "vivo": True}
    ultimo = [-1]

    def andou(feito, total):
        d.update(feito=feito, total=total)
        if (pc := feito * 200 // total) != ultimo[0]:
            ultimo[0] = pc; _sinais.baixou.emit(chave)

    def f():
        try:
            local.baixar(chave, lambda: d["parar"], andou)
        except local.Cancelado:
            pass
        except Exception as exc:
            d["erro"] = str(exc) if isinstance(exc, RuntimeError) else f"Não foi possível baixar ({type(exc).__name__})."
        d["vivo"] = False
        _sinais.baixou.emit(chave)
    threading.Thread(target=f, daemon=True, name="baixar").start()


class _Escolha(QWidget):
    """Opcoes lado a lado, uma marcada."""

    def __init__(self, dono, opcoes, atual, ao_mudar=lambda v: None):
        super().__init__()
        self.valor, self.ao_mudar = atual, ao_mudar
        l = QHBoxLayout(self); m = dono.p(3); l.setContentsMargins(m, m, m, m); l.setSpacing(m)
        self.setObjectName("trilho"); self.setAttribute(Qt.WA_StyledBackground)
        self.bs = {}
        for v, t in opcoes:
            b = self.bs[v] = QPushButton(t); b.setCheckable(True); b.setChecked(v == atual); b.setObjectName("opcao"); b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, v=v: self.marcar(v)); l.addWidget(b, 1)

    def marcar(self, v):
        self.valor = v
        for x, b in self.bs.items():
            b.setChecked(x == v)
        self.ao_mudar(v)


class _Modelo(QWidget):
    """Uma linha: escolhe se ja esta no PC, baixa se nao esta. O progresso corre na propria linha."""

    def __init__(self, dono, chave):
        super().__init__()
        self.dono, self.chave = dono, chave
        self.nome, self.detalhe = local.CATALOGO[chave][:2]
        self.setFixedHeight(dono.p(54))
        l = QHBoxLayout(self); l.setContentsMargins(0, 0, dono.p(10), 0); l.addStretch(1)
        self.b = QPushButton(); self.b.setObjectName("leve"); self.b.setCursor(Qt.PointingHandCursor); self.b.clicked.connect(self._botao); l.addWidget(self.b)
        self.atualizar()

    def atualizar(self):
        self.tem, self.d = local.instalado(self.chave), _baixando.get(self.chave)
        self.anda = bool(self.d and self.d["vivo"])
        self.b.setVisible(not self.tem)
        parte = any((local.MODELOS / local.CATALOGO[self.chave][3] / (a[0] + ".part")).exists() for a in local.CATALOGO[self.chave][6])
        self.b.setText("Parar" if self.anda else "Continuar" if parte else "Baixar")
        self.setCursor(Qt.PointingHandCursor if self.tem else Qt.ArrowCursor)
        self.update()

    def _botao(self):
        if self.anda:
            self.d["parar"] = True
        else:
            self.dono.avisar(""); _baixar(self.chave); self.atualizar()

    def mouseReleaseEvent(self, _):
        if self.tem:
            self.dono.escolher(self.chave)

    def paintEvent(self, _):
        q, p, k = QPainter(self), self.dono.p, self.dono.k
        q.setRenderHint(QPainter.Antialiasing)
        sel = self.dono.modelo == self.chave and self.tem
        r = QRectF(self.rect())
        q.setPen(Qt.NoPen)
        if sel:
            q.setBrush(QColor(255, 255, 255, 16)); q.drawRoundedRect(r, p(10), p(10))
        o = QRectF(p(14), r.center().y() - p(8), p(16), p(16))
        q.setBrush(Qt.NoBrush); q.setPen(QPen(ACENTO if sel else QColor(255, 255, 255, 110 if self.tem else 45), 1.6 * k)); q.drawEllipse(o)
        if sel:
            q.setPen(Qt.NoPen); q.setBrush(ACENTO); q.drawEllipse(o.adjusted(p(4), p(4), -p(4), -p(4)))
        x = p(42)
        q.setFont(self.dono.fonte(14)); q.setPen(QColor("#f4f4f5" if self.tem or self.anda else "#c9cbd1"))
        q.drawText(QRectF(x, p(8), r.width() - x, p(20)), Qt.AlignVCenter, self.nome)
        sub = self.detalhe + ", " + _gb(local.tamanho(self.chave))
        if self.anda:
            sub = f"{_gb(self.d['feito'])} de {_gb(self.d['total'])}"
        elif self.tem:
            sub = self.detalhe + ", já neste PC"
        q.setFont(self.dono.fonte(12.5)); q.setPen(QColor("#a2a5ae"))
        q.drawText(QRectF(x, p(27), r.width() - x, p(18)), Qt.AlignVCenter, sub)
        if self.anda:
            t = QRectF(x, r.bottom() - p(5), r.width() - x - p(10), p(2)); q.setPen(Qt.NoPen)
            q.setBrush(QColor(255, 255, 255, 30)); q.drawRect(t)
            t.setWidth(t.width() * self.d["feito"] / max(1, self.d["total"])); q.setBrush(ACENTO); q.drawRect(t)


class Painel(_Flutuante):
    def __init__(self, k, acoes, ao_fechar):
        global _sinais
        super().__init__(k)
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus, False)          # aqui se digita
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.invisivel = bool(win.u32.SetWindowDisplayAffinity(int(self.winId()), 0x11))        # trocar a flag recria a janela
        self.setWindowTitle("Ajustes do Rasante")
        self.acoes, self.ao_fechar, self.m, self._pega = acoes, ao_fechar, self.p(18), None
        _sinais = _sinais or _Sinais()
        self.sinais = _sinais
        self.sinais.baixou.connect(self._baixou); self.sinais.testou.connect(self._testou)
        self.modelo = local.escolhido()
        self.setStyleSheet(self._estilo())
        self._montar()

    def _estilo(self):
        p = self.p
        return f"""
        * {{ font-family:'Segoe UI Variable Text','Segoe UI'; font-size:{p(13.5)}px; color:#f4f4f5; }}
        QLabel#titulo {{ font-size:{p(17)}px; font-weight:600; }}
        QLabel#nota, QLabel#rotulo {{ color:#a2a5ae; font-size:{p(12.5)}px; }}
        QLabel#aviso {{ color:#ffb08d; font-size:{p(12.5)}px; }}
        #trilho {{ background:rgba(0,0,0,70); border-radius:{p(10)}px; }}
        QPushButton {{ border:none; background:transparent; }}
        QPushButton#opcao {{ padding:{p(7)}px {p(4)}px; border-radius:{p(8)}px; color:#b4b6bd; }}
        QPushButton#opcao:hover {{ color:#ffffff; }}
        QPushButton#opcao:checked {{ background:#46474d; color:#ffffff; }}
        QPushButton#leve {{ background:rgba(255,255,255,24); padding:{p(6)}px {p(13)}px; border-radius:{p(8)}px; }}
        QPushButton#leve:hover {{ background:rgba(255,255,255,42); }}
        QPushButton#forte {{ background:#ff7a45; color:#1c0f08; font-weight:600; padding:{p(9)}px {p(20)}px; border-radius:{p(10)}px; }}
        QPushButton#forte:hover {{ background:#ff8d5f; }}
        QPushButton#forte:disabled {{ background:rgba(255,255,255,24); color:#8b8d96; }}
        QPushButton#sair {{ font-size:{p(17)}px; color:#b4b6bd; border-radius:{p(14)}px; }}
        QPushButton#sair:hover {{ background:rgba(255,255,255,24); color:#ffffff; }}
        QPushButton:focus {{ outline:none; }}
        QPushButton#opcao:focus, QPushButton#leve:focus, QPushButton#sair:focus {{ border:1px solid #8b8d96; }}
        QLineEdit {{ placeholder-text-color:#a2a5ae; background:rgba(0,0,0,70); border:1px solid rgba(255,255,255,28); border-radius:{p(9)}px; padding:{p(8)}px {p(11)}px;
                     selection-background-color:#ff7a45; selection-color:#1c0f08; }}
        QLineEdit:focus {{ border-color:#ff7a45; }}"""

    def _rotulo(self, t, nome="rotulo"):
        r = QLabel(t); r.setObjectName(nome); r.setWordWrap(True)
        return r

    def _montar(self):
        p, m = self.p, self.m
        raiz = QVBoxLayout(self); raiz.setContentsMargins(m + p(20), m + p(16), m + p(20), m + p(20)); raiz.setSpacing(p(8))
        raiz.setSizeConstraint(QVBoxLayout.SetFixedSize)
        topo = QHBoxLayout(); topo.addWidget(self._rotulo("Ajustes", "titulo"), 1)
        x = QPushButton("×"); x.setObjectName("sair"); x.setFixedSize(p(28), p(28)); x.setToolTip("Fechar"); x.clicked.connect(self.fechar); topo.addWidget(x)
        raiz.addLayout(topo)

        nuvem = config("RASANTE_CEREBRO") == "nuvem"
        self.onde = _Escolha(self, (("local", "Neste PC"), ("nuvem", "Por API")), "nuvem" if nuvem else "local", self._trocar)
        self.onde.setFixedWidth(p(380)); raiz.addWidget(self.onde)

        self.pag_local = QWidget(); l = QVBoxLayout(self.pag_local); l.setContentsMargins(0, 0, 0, 0); l.setSpacing(p(2))
        self.linhas = {c: _Modelo(self, c) for c in local.CATALOGO}
        for w in self.linhas.values():
            l.addWidget(w)
        l.addSpacing(p(4)); l.addWidget(self._rotulo("Grátis, e as imagens da tela não saem do computador.", "nota"))
        raiz.addWidget(self.pag_local)

        self.pag_api = QWidget(); l = QVBoxLayout(self.pag_api); l.setContentsMargins(0, 0, 0, 0); l.setSpacing(p(6))
        nomes = [(c, s[0]) for c, s in SERVICOS.items() if c != "cerebras" or servico() == "cerebras"]
        self.serv = _Escolha(self, nomes, servico(), self._servico); l.addWidget(self.serv)
        self.url, self.mod, self.chave = QLineEdit(config("RASANTE_URL")), QLineEdit(), QLineEdit()
        self.url.setPlaceholderText("https://…/v1"); self.chave.setEchoMode(QLineEdit.Password)
        self.r_url = self._rotulo("Endereço, compatível com OpenAI")
        for r, c in ((self.r_url, self.url), (self._rotulo("Chave"), self.chave), (self._rotulo("Modelo (precisa enxergar imagens)"), self.mod)):
            l.addWidget(r); l.addWidget(c); c.returnPressed.connect(self._salvar)
        l.addSpacing(p(2)); l.addWidget(self._rotulo("As imagens da janela em uso vão para o serviço, que cobra por pedido.", "nota"))
        raiz.addWidget(self.pag_api)

        raiz.addSpacing(p(6)); raiz.addWidget(self._rotulo("Velocidade do mouse"))
        v = float(ler_config().get("velocidade", 4 if nuvem else 1))
        self.vel = _Escolha(self, VELOCIDADES, min((x[0] for x in VELOCIDADES), key=lambda x: abs(x - v)), self._velocidade); raiz.addWidget(self.vel)
        raiz.addSpacing(p(6))
        pe = QHBoxLayout(); self.aviso = self._rotulo("", "aviso"); pe.addWidget(self.aviso, 1)
        self.ok = QPushButton("Salvar"); self.ok.setObjectName("forte"); self.ok.setCursor(Qt.PointingHandCursor); self.ok.clicked.connect(self._salvar); pe.addWidget(self.ok)
        raiz.addLayout(pe)
        self._servico(self.serv.valor); self._trocar(self.onde.valor)

    # ── interacao ──
    def avisar(self, t):
        self.aviso.setText(t)

    def _encaixar(self):
        self.layout().activate(); self.adjustSize(); self.update()

    def _trocar(self, v):
        self.pag_local.setVisible(v == "local"); self.pag_api.setVisible(v == "nuvem")
        self.avisar(""); self._pode(); self._encaixar()

    def _pode(self):
        self.ok.setEnabled(self.onde.valor == "nuvem" or bool(self.modelo))

    def _servico(self, s):
        mesmo = s == servico()
        self.mod.setText((mesmo and config("RASANTE_MODELO")) or SERVICOS[s][3]); self.mod.setCursorPosition(0)
        self.chave.clear(); self.chave.setPlaceholderText("Já salva. Cole outra para trocar" if config(SERVICOS[s][2]) else "Cole a chave aqui")
        for w in (self.url, self.r_url):
            w.setVisible(s == "outro")
        self._encaixar()

    def _velocidade(self, v):
        gravar_config(velocidade=v); self.acoes["velocidade"](v)

    def escolher(self, chave):
        self.modelo = chave; self._pode()
        for w in self.linhas.values():
            w.update()

    def _baixou(self, chave):
        w = self.linhas[chave]; w.atualizar()
        if w.d and not w.d["vivo"]:
            self.avisar(w.d["erro"]); self._encaixar()
            if w.tem and not self.modelo:
                self.escolher(chave)

    def _salvar(self):
        if self.onde.valor == "local":
            if self.modelo:
                gravar_env(RASANTE_CEREBRO="local", RASANTE_LOCAL=self.modelo); self._aplicar()
            return
        s = self.serv.valor
        chave, url = self.chave.text().strip() or config(SERVICOS[s][2]), self.url.text().strip()
        if not chave:
            return self._falta("Falta a chave.", self.chave)
        if s == "outro" and not endereco_valido(url):
            return self._falta("O endereço precisa começar com https://", self.url)
        if s == "outro" and url != config("RASANTE_URL") and not self.chave.text().strip():
            return self._falta("Endereço novo: cole a chave dele.", self.chave)      # a chave antiga nao vai para outro lugar
        if not self.mod.text().strip():
            return self._falta("Falta o nome do modelo.", self.mod)
        self.ok.setEnabled(False); self.avisar("Conferindo a chave…")
        threading.Thread(target=lambda: self.sinais.testou.emit(*testar(s, chave, url)), daemon=True).start()

    def _falta(self, t, campo):
        self.avisar(t); campo.setFocus(); self._encaixar()

    def _testou(self, ok, motivo):
        self.ok.setEnabled(True)
        if ok is not True:
            return self._falta(motivo, self.chave)
        s = self.serv.valor
        novo = {"RASANTE_CEREBRO": "nuvem", "RASANTE_SERVICO": s, "RASANTE_MODELO": self.mod.text().strip()}
        if s == "outro":
            novo["RASANTE_URL"] = self.url.text().strip()
        if self.chave.text().strip():
            novo[SERVICOS[s][2]] = self.chave.text().strip()
        gravar_env(**novo); self._aplicar()

    def _aplicar(self):
        if any(d["vivo"] for d in _baixando.values()):
            return self.avisar("Salvo. Vale depois que o download terminar e você salvar de novo.")
        self.fechar(); self.acoes["reiniciar"]()

    # ── janela ──
    def paintEvent(self, _):
        self.caixa(QPainter(self), QRectF(self.rect()).adjusted(self.m, self.m, -self.m, -self.m), self.p(18), QColor(32, 33, 36, 252), QColor(255, 255, 255, 26))

    def keyPressEvent(self, e):
        self.fechar() if e.key() == Qt.Key_Escape else super().keyPressEvent(e)

    def mousePressEvent(self, e):
        self._pega = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._pega is not None and e.buttons():
            self.move(e.globalPosition().toPoint() - self._pega)

    def mouseReleaseEvent(self, _):
        self._pega = None

    def fechar(self):
        cb, self.ao_fechar = self.ao_fechar, lambda: None
        self.sinais.baixou.disconnect(self._baixou); self.sinais.testou.disconnect(self._testou)
        self.close(); cb()
