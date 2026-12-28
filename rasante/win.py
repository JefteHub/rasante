"""Pedacos da API do Windows usados pelo Rasante. Coordenadas sempre em pixels fisicos da area de trabalho virtual."""
import ctypes
import ctypes.wintypes as wt
import os

try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):     # por monitor, v2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwm = ctypes.WinDLL("dwmapi")
for nome, res, args in (
    ("GetForegroundWindow", wt.HWND, []), ("GetWindow", wt.HWND, [wt.HWND, wt.UINT]), ("GetTopWindow", wt.HWND, [wt.HWND]),
    ("GetAncestor", wt.HWND, [wt.HWND, wt.UINT]), ("WindowFromPoint", wt.HWND, [wt.POINT]), ("IsWindowVisible", wt.BOOL, [wt.HWND]),
    ("IsIconic", wt.BOOL, [wt.HWND]), ("IsWindow", wt.BOOL, [wt.HWND]), ("GetWindowRect", wt.BOOL, [wt.HWND, ctypes.POINTER(wt.RECT)]),
    ("GetWindowTextW", ctypes.c_int, [wt.HWND, wt.LPWSTR, ctypes.c_int]), ("GetClassNameW", ctypes.c_int, [wt.HWND, wt.LPWSTR, ctypes.c_int]),
    ("GetWindowThreadProcessId", wt.DWORD, [wt.HWND, ctypes.POINTER(wt.DWORD)]), ("SetForegroundWindow", wt.BOOL, [wt.HWND]),
    ("ShowWindow", wt.BOOL, [wt.HWND, ctypes.c_int]), ("MonitorFromPoint", wt.HMONITOR, [wt.POINT, wt.DWORD]),
    ("GetWindowLongPtrW", ctypes.c_ssize_t, [wt.HWND, ctypes.c_int]), ("SetWindowLongPtrW", ctypes.c_ssize_t, [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]),
    ("SetWindowDisplayAffinity", wt.BOOL, [wt.HWND, wt.DWORD]), ("MonitorFromWindow", wt.HMONITOR, [wt.HWND, wt.DWORD]),
    ("AttachThreadInput", wt.BOOL, [wt.DWORD, wt.DWORD, wt.BOOL]), ("GetDpiForWindow", wt.UINT, [wt.HWND]),
):
    f = getattr(u32, nome); f.restype, f.argtypes = res, args
dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
k32.OpenProcess.restype, k32.OpenProcess.argtypes = wt.HANDLE, [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]

MEU_PID = os.getpid()
_SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow"}


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def titulo(h):
    b = ctypes.create_unicode_buffer(300); u32.GetWindowTextW(h, b, 300); return b.value


def classe(h):
    b = ctypes.create_unicode_buffer(120); u32.GetClassNameW(h, b, 120); return b.value


def pid(h):
    p = wt.DWORD(); u32.GetWindowThreadProcessId(h, ctypes.byref(p)); return p.value


def exe(h):
    p = k32.OpenProcess(0x1000, False, pid(h))
    if not p:
        return ""
    try:
        b, n = ctypes.create_unicode_buffer(600), wt.DWORD(600)
        return os.path.basename(b.value) if k32.QueryFullProcessImageNameW(p, 0, b, ctypes.byref(n)) else ""
    finally:
        k32.CloseHandle(p)


def rect(h):
    """Area visivel (sem a sombra invisivel que o GetWindowRect inclui)."""
    r = wt.RECT()
    if dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        u32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _oculta(h):
    c = wt.DWORD(); dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(c), 4); return bool(c.value)


def janelas():
    """Janelas visiveis de outros programas, da frente para o fundo."""
    out, h = [], u32.GetTopWindow(None)
    while h:
        if u32.IsWindowVisible(h) and pid(h) != MEU_PID and not _oculta(h):
            l, t, r, b = rect(h)
            if r - l > 8 and b - t > 8:
                out.append(h)
        h = u32.GetWindow(h, 2)
    return out


def principais():
    return [h for h in janelas() if titulo(h) and classe(h) not in _SHELL]


def raiz(h):
    return u32.GetAncestor(h, 2) or h


def em_ponto(x, y):
    h = u32.WindowFromPoint(wt.POINT(int(x), int(y)))
    return raiz(h) if h else 0


def em_nossa(x, y):
    h = em_ponto(x, y)
    return bool(h) and pid(h) == MEU_PID


def minha_na_frente():
    h = u32.GetForegroundWindow()
    return bool(h) and pid(h) == MEU_PID


def dono(h):
    return u32.GetWindow(h, 4) or 0


def trazer(h):
    if u32.IsIconic(h):
        u32.ShowWindow(h, 9)
    if u32.GetForegroundWindow() == h:
        return True
    # o Windows so deixa trocar a janela da frente a quem ja tem a entrada: pega carona na thread atual
    eu, outra = k32.GetCurrentThreadId(), u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), None)
    u32.AttachThreadInput(eu, outra, True)
    u32.SetForegroundWindow(h)
    u32.AttachThreadInput(eu, outra, False)
    return u32.GetForegroundWindow() == h


def monitor(h=None, ponto=None):
    m = u32.MonitorFromWindow(h, 2) if h else u32.MonitorFromPoint(wt.POINT(*map(int, ponto)), 2)
    i = MONITORINFO(); i.cbSize = ctypes.sizeof(i)
    u32.GetMonitorInfoW(wt.HMONITOR(m), ctypes.byref(i))
    r = i.rcMonitor
    return (r.left, r.top, r.right, r.bottom), bool(i.dwFlags & 1)


def virtual():
    g = u32.GetSystemMetrics
    return g(76), g(77), g(78), g(79)       # x, y, largura, altura
