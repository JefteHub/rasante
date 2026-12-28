"""O cursor do Rasante: enquanto o agente dirige, a propria seta do Windows muda de cara (sem atraso nenhum).

`desligar` manda o Windows recarregar os cursores do usuario; e chamado ao parar, ao sair e, se o processo
cair, pelo servidor web.
"""
import ctypes
import ctypes.wintypes as wt
import math
import threading

u32 = ctypes.WinDLL("user32")
g32 = ctypes.WinDLL("gdi32")
TROCADOS = (32512, 32513, 32649, 32650, 32514)      # seta, texto, mao, ocupado
COR = (255, 122, 69)


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wt.BOOL), ("x", wt.DWORD), ("y", wt.DWORD), ("mask", wt.HBITMAP), ("cor", wt.HBITMAP)]


u32.CreateIconIndirect.restype, u32.CreateIconIndirect.argtypes = wt.HICON, [ctypes.POINTER(_ICONINFO)]
u32.CopyImage.restype, u32.CopyImage.argtypes = wt.HANDLE, [wt.HANDLE, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
u32.SetSystemCursor.argtypes = [wt.HANDLE, wt.DWORD]
g32.CreateBitmap.restype, g32.CreateBitmap.argtypes = wt.HBITMAP, [ctypes.c_int, ctypes.c_int, wt.UINT, wt.UINT, ctypes.c_void_p]
g32.DeleteObject.argtypes = [wt.HGDIOBJ]


def desenho(lado=48):
    """Seta arredondada com contorno branco e sombra leve. Ponta em (lado*.17, lado*.13)."""
    from PIL import Image, ImageDraw, ImageFilter
    e = 8
    n = lado * e
    pts = [(.17, .13), (.80, .42), (.50, .53), (.37, .82)]
    # cantos arredondados: cada vertice vira uma curva curta
    curva = []
    for i, b in enumerate(pts):
        a, c = pts[i - 1], pts[(i + 1) % 4]
        r = .035 if i == 0 else .06
        def perto(p):
            d = math.dist(p, b)
            return b[0] + (p[0] - b[0]) * r / d, b[1] + (p[1] - b[1]) * r / d
        p, q = perto(a), perto(c)
        curva += [((1 - t) ** 2 * p[0] + 2 * t * (1 - t) * b[0] + t * t * q[0], (1 - t) ** 2 * p[1] + 2 * t * (1 - t) * b[1] + t * t * q[1]) for t in (i / 8 for i in range(9))]
    curva = [(x * n, y * n) for x, y in curva]
    corpo = Image.new("L", (n, n)); ImageDraw.Draw(corpo).polygon(curva, fill=255)
    borda = Image.new("L", (n, n)); d = ImageDraw.Draw(borda)
    d.polygon(curva, fill=255); d.line(curva + curva[:2], fill=255, width=round(n * .062), joint="curve")
    img = Image.new("RGBA", (n, n))
    sombra = borda.filter(ImageFilter.GaussianBlur(n * .03)).point(lambda v: v * 90 // 255)
    img.paste((0, 0, 0, 255), (0, round(n * .025)), sombra)
    base = Image.new("RGBA", (n, n)); base.paste((255, 255, 255, 255), mask=borda); base.paste((*COR, 255), mask=corpo)
    img.alpha_composite(base)
    return img.resize((lado, lado), Image.LANCZOS)


def _criar(lado):
    img = desenho(lado)
    r, g, b, a = img.split()
    from PIL import Image
    dados = Image.merge("RGBA", (b, g, r, a)).tobytes()
    cor = g32.CreateBitmap(lado, lado, 1, 32, dados)
    mask = g32.CreateBitmap(lado, lado, 1, 1, bytes(((lado + 15) // 16) * 2 * lado))
    h = u32.CreateIconIndirect(ctypes.byref(_ICONINFO(False, round(lado * .175), round(lado * .135), mask, cor)))
    g32.DeleteObject(cor); g32.DeleteObject(mask)
    return h


def desligar_sistema():
    u32.SystemParametersInfoW(0x57, 0, None, 0)     # SPI_SETCURSORS


class Cursor:
    def __init__(self, escala=1.0):
        self.ligado = False
        self.trava = threading.Lock()
        self.h = _criar(round(44 * escala))

    def ligar(self):
        with self.trava:
            if not self.ligado:
                self.ligado = True
                for i in TROCADOS:
                    u32.SetSystemCursor(u32.CopyImage(self.h, 2, 0, 0, 0), i)

    def desligar(self):
        with self.trava:
            if self.ligado:
                self.ligado = False
                desligar_sistema()
