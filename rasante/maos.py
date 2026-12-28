"""Maos: mouse e teclado por SendInput, uma acao por vez, sempre soltando o que apertou.

Todo evento nosso leva uma assinatura; um gancho do Windows ve os eventos SEM ela: e o usuario
assumindo. O usuario tem prioridade: a acao em curso para na hora e teclas/botoes sao soltos.
"""
import ctypes
import ctypes.wintypes as wt
import threading
import time
import unicodedata

from rasante.win import em_nossa, k32, minha_na_frente, u32, virtual

ASSINATURA = 0x52415341


class Interrompido(Exception):
    pass


class _MI(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KI(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("mi", _MI), ("ki", _KI)]


class _IN(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _U)]


u32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(_IN), ctypes.c_int]

VK = {"enter": 13, "esc": 27, "tab": 9, "espaco": 32, "space": 32, "backspace": 8, "delete": 46, "del": 46, "insert": 45, "home": 36, "end": 35,
      "pageup": 33, "pagedown": 34, "pgup": 33, "pgdn": 34, "cima": 38, "up": 38, "baixo": 40, "down": 40, "esquerda": 37, "left": 37,
      "direita": 39, "right": 39, "ctrl": 17, "control": 17, "shift": 16, "alt": 18, "win": 91, "windows": 91, "printscreen": 44, "menu": 93,
      **{f"f{i}": 111 + i for i in range(1, 13)}}
_ESTENDIDAS = {33, 34, 35, 36, 37, 38, 39, 40, 44, 45, 46, 91, 93}
_BOTAO = {"left": (0x2, 0x4), "right": (0x8, 0x10)}


def codigo(tecla):
    if tecla in VK:
        return VK[tecla]
    if len(tecla) == 1:
        v = u32.VkKeyScanW(ctypes.c_wchar(tecla)) & 0xFFFF
        if v != 0xFFFF:
            return v & 0xFF
    raise ValueError(f"tecla desconhecida: {tecla}")


class Maos:
    def __init__(self):
        self.apertados = []             # soltadores pendentes
        self.trava = threading.RLock()
        self.cancelado = threading.Event()
        self.velocidade = 1.0

    # ── base ──
    def _enviar(self, *ins):
        arr = (_IN * len(ins))(*ins)
        if u32.SendInput(len(ins), arr, ctypes.sizeof(_IN)) != len(ins):
            raise OSError("O Windows bloqueou a entrada (janela de administrador ou tela segura).")

    def _checar(self):
        if self.cancelado.is_set():
            raise Interrompido()

    def _dormir(self, s):
        if self.cancelado.wait(s):
            raise Interrompido()

    @staticmethod
    def _mouse(flags, dx=0, dy=0, dado=0):
        i = _IN(); i.type = 0; i.mi = _MI(dx, dy, dado & 0xFFFFFFFF, flags, 0, ASSINATURA); return i

    @staticmethod
    def _tecla(vk, solta=False, uni=0):
        f = (0x4 if uni else 0) | (0x2 if solta else 0) | (0x1 if vk in _ESTENDIDAS else 0)
        i = _IN(); i.type = 1; i.ki = _KI(vk, uni or u32.MapVirtualKeyW(vk, 0), f, 0, ASSINATURA); return i

    def _apertar(self, desce, sobe):
        with self.trava:                 # registrar e apertar juntos: nada escapa do soltar_tudo
            self._checar()
            self.apertados.append(sobe)
            self._enviar(desce)

    def _soltar(self, sobe):
        with self.trava:
            if sobe in self.apertados:
                self.apertados.remove(sobe)
                self._enviar(sobe)

    def soltar_tudo(self):
        with self.trava:
            while self.apertados:
                try:
                    self._enviar(self.apertados.pop())
                except OSError:
                    pass

    def interromper(self):
        """Chamavel de qualquer thread (inclusive do gancho)."""
        self.cancelado.set()
        self.soltar_tudo()

    def liberar(self):
        self.cancelado.clear()

    # ── gestos ──
    def posicao(self):
        p = wt.POINT(); u32.GetCursorPos(ctypes.byref(p)); return p.x, p.y

    def _ir(self, x, y):
        vx, vy, w, h = virtual()
        self._enviar(self._mouse(0x1 | 0x8000 | 0x4000, round((x - vx) * 65536 / w + 32768 / w), round((y - vy) * 65536 / h + 32768 / h)))

    def mover(self, x, y, dur=None):
        x0, y0 = self.posicao()
        dist = ((x - x0) ** 2 + (y - y0) ** 2) ** .5
        dur = (dur if dur is not None else min(.34, .09 + dist / 5000)) / self.velocidade
        arco = min(26, dist * .05) * (1 if x >= x0 else -1)      # leve curva, como um gesto de mao
        n = max(1, int(dur / .008))
        for i in range(1, n + 1):
            self._checar()
            k = 1 - (1 - i / n) ** 3
            a = arco * 4 * k * (1 - k) / (dist or 1)
            self._ir(round(x0 + (x - x0) * k + (y - y0) * a), round(y0 + (y - y0) * k - (x - x0) * a))
            self._dormir(dur / n)
        self._dormir(max(.01, .04 / self.velocidade))    # a interface registra o mouse em cima antes do clique

    def clicar(self, x, y, vezes=1, botao="left"):
        self.mover(x, y)
        d, s = _BOTAO[botao]
        for i in range(vezes):
            sobe = self._mouse(s)
            self._apertar(self._mouse(d), sobe)
            try:
                self._dormir(max(.015, .035 / self.velocidade))
            finally:
                self._soltar(sobe)
            if i + 1 < vezes:
                self._dormir(.05)

    def arrastar(self, a, b):
        self.mover(*a)
        sobe = self._mouse(0x4)
        self._apertar(self._mouse(0x2), sobe)
        try:
            self._dormir(.12)
            self.mover(b[0], b[1], .45 * max(1, self.velocidade / 1.8))      # arrastar depressa demais solta no meio
            self._dormir(.12)
        finally:
            self._soltar(sobe)

    def tecla(self, combo, vezes=1):
        vks = [codigo(p) for p in combo.lower().split("+") if p]
        for _ in range(max(1, min(vezes, 40))):
            sobem = []
            try:
                for v in vks:
                    s = self._tecla(v, True)
                    self._apertar(self._tecla(v), s)
                    sobem.append(s)
                self._dormir(.02)
            finally:
                for s in reversed(sobem):
                    self._soltar(s)
            self._dormir(.02)

    def digitar(self, texto):
        for ch in texto:
            self._checar()
            b = ch.encode("utf-16-le")
            us = [int.from_bytes(b[k:k + 2], "little") for k in range(0, len(b), 2)]
            self._enviar(*[self._tecla(0, s, u) for u in us for s in (False, True)])
            self._dormir(.006)

    def rolar(self, x, y, cliques):
        self.mover(x, y)
        for _ in range(abs(cliques)):
            self._checar()
            self._enviar(self._mouse(0x800, dado=120 if cliques > 0 else -120))
            self._dormir(.03)


# ───────────── vigia: percebe o usuario ─────────────

class _MS(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KB(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
u32.SetWindowsHookExW.restype, u32.SetWindowsHookExW.argtypes = wt.HHOOK, [ctypes.c_int, _PROC, wt.HINSTANCE, wt.DWORD]
u32.CallNextHookEx.restype, u32.CallNextHookEx.argtypes = ctypes.c_ssize_t, [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
u32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]


u32.GetKeyboardLayout.restype, u32.GetKeyboardLayout.argtypes = wt.HKL, [wt.DWORD]
u32.ToUnicodeEx.argtypes = [wt.UINT, wt.UINT, ctypes.c_char_p, wt.LPWSTR, ctypes.c_int, wt.UINT, wt.HKL]
_MODS = {0xA0: "shift", 0xA1: "shift", 16: "shift", 0xA2: "ctrl", 0xA3: "ctrl", 17: "ctrl", 0xA4: "alt", 18: "alt", 0xA5: "altgr", 0x5B: "win", 0x5C: "win"}
_EDICAO = {13: "\r", 8: "\b", 46: "del", 37: "esq", 39: "dir", 36: "home", 35: "end"}
_ACENTO = {"´": "\u0301", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "¨": "\u0308", '"': "\u0308"}


class Vigia:
    """Percebe o usuario no mesmo instante, em qualquer programa.

    `ao_assumir()`: mexeu no mouse, clicou, rolou ou digitou em um programa.
    `ao_parar()`: Esc duas vezes em 1 s.
    Enquanto `barra.escrevendo`, as teclas vao para a barra mesmo com outro programa na frente, entao da para
    escrever enquanto o agente digita. Nada do que e digitado e guardado.
    """

    LIMIAR = 4      # px acumulados em 250 ms; tremor do sensor nao conta

    def __init__(self, ao_assumir, ao_parar, barra):
        self.ao_assumir, self.ao_parar, self.barra = ao_assumir, ao_parar, barra
        self.humano_t = 0.0
        self._esc, self._pos, self._soma, self._soma_t = 0.0, None, 0, 0.0
        self._mods, self._engolidas, self._morta = set(), set(), ""
        self._tid = None
        self.ok = False
        self.pronto = threading.Event()
        self._th = threading.Thread(target=self._laco, name="vigia", daemon=True)

    def iniciar(self):
        self._th.start()
        self.pronto.wait(3)

    def parar(self):
        if self._tid:
            u32.PostThreadMessageW(self._tid, 0x12, 0, 0)

    def _gesto(self):
        self.humano_t = time.monotonic()
        self.ao_assumir()

    def _no_mouse(self, n, w, l):
        if n == 0:
            e = _MS.from_address(l)
            if e.dwExtraInfo != ASSINATURA:
                if w == 0x200:
                    # distancia ate a ultima posicao conhecida (nossa ou dele): funciona ate no meio de um gesto do agente
                    agora = time.monotonic()
                    if agora - self._soma_t > .25:
                        self._soma, self._soma_t = 0, agora
                    if self._pos:
                        self._soma += abs(e.pt.x - self._pos[0]) + abs(e.pt.y - self._pos[1])
                    if self._soma >= self.LIMIAR:
                        self._gesto()
                elif not em_nossa(e.pt.x, e.pt.y):
                    if w in (0x201, 0x204, 0x207):
                        self.barra.soltar_foco()
                    self._gesto()
            self._pos = (e.pt.x, e.pt.y)
        return u32.CallNextHookEx(None, n, w, l)

    def _caractere(self, vk, scan):
        est = bytearray(256)
        for nome, vks in (("shift", (16, 0xA0)), ("ctrl", (17, 0xA2)), ("altgr", (17, 18, 0xA2, 0xA5))):
            if nome in self._mods:
                for v in vks:
                    est[v] = 0x80
        est[20] = u32.GetKeyState(20) & 1
        b = ctypes.create_unicode_buffer(8)
        hkl = u32.GetKeyboardLayout(u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), None))
        r = u32.ToUnicodeEx(vk, scan, bytes(est), b, 8, 4, hkl)         # 4 = nao mexe no estado de acentos do sistema
        if r < 0:
            self._morta = b.value[:1]
            return ""
        t = b.value[:r] if r > 0 else ""
        if t and self._morta:
            m, self._morta = self._morta, ""
            junto = unicodedata.normalize("NFC", t[0] + _ACENTO.get(m, ""))
            return m if t == " " else junto if len(junto) == 1 and junto != t[0] else m + t
        return t

    def _para_barra(self, vk, scan):
        """True se a tecla foi para a barra (e nao deve chegar ao programa)."""
        if "ctrl" in self._mods and "altgr" not in self._mods:
            if chr(vk) in "ACVXZ":
                self.barra.tecla_do_usuario("^" + chr(vk).lower())
            return True
        t = _EDICAO.get(vk) or self._caractere(vk, scan)
        if t:
            self.barra.tecla_do_usuario(t)
        return True

    def _no_teclado(self, n, w, l):
        if n == 0:
            e = _KB.from_address(l)
            if e.dwExtraInfo != ASSINATURA:
                desce, vk = w in (0x100, 0x104), e.vkCode
                mod = _MODS.get(vk)
                if mod:
                    self._mods.add(mod) if desce else self._mods.discard(mod)
                if not desce:
                    if vk in self._engolidas:
                        self._engolidas.discard(vk)
                        return 1
                    return u32.CallNextHookEx(None, n, w, l)
                if vk == 32 and "ctrl" in self._mods and "alt" in self._mods:
                    self._engolidas.add(vk)
                    self.barra.focar()
                    return 1
                if vk == 27:
                    agora = time.monotonic()
                    duplo, self._esc = agora - self._esc < 1, agora
                    if duplo:
                        self._esc = 0
                        self.ao_parar()
                    if self.barra.com_foco():
                        self.barra.soltar_foco()
                        return u32.CallNextHookEx(None, n, w, l)
                if self.barra.com_foco():
                    if mod in ("alt", "win") or "alt" in self._mods and "altgr" not in self._mods or "win" in self._mods:
                        self.barra.soltar_foco()                         # Alt+Tab, Win: voce esta trocando de programa
                    else:
                        if not minha_na_frente():
                            self._engolidas.add(vk)
                            if not mod:
                                self._para_barra(vk, e.scanCode)
                            return 1
                        return u32.CallNextHookEx(None, n, w, l)
                self._gesto()
        return u32.CallNextHookEx(None, n, w, l)

    def _laco(self):
        self._tid = k32.GetCurrentThreadId()
        self._pos = Maos.posicao(None)
        self._p = _PROC(self._no_mouse), _PROC(self._no_teclado)
        hs = [u32.SetWindowsHookExW(14, self._p[0], None, 0), u32.SetWindowsHookExW(13, self._p[1], None, 0)]
        self.ok = all(hs)
        self.pronto.set()
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in hs:
            if h:
                u32.UnhookWindowsHookEx(h)
