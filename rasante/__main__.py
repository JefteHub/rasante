"""Processo do Rasante. Conversa com o servidor web por linhas JSON (stdin/stdout); se o servidor
morrer, o stdin fecha e o Rasante solta tudo e encerra. Tambem roda sozinho (Rasante.bat): pythonw -m rasante --solto
"""
import base64
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from rasante import win
from rasante.barra import Barra, ler_config
from rasante.cerebro import Cerebro
from rasante.local import Servidor, instalados
from rasante.maos import Maos, Vigia
from rasante.memoria import Memoria
from rasante.nuvem import CerebroNuvem, config
from rasante.olhos import Captura, Leitor
from rasante.sessao import Sessao
from rasante.llm import LLMError

RAIZ = Path(__file__).resolve().parents[1]


def _unico():
    """Uma barra por vez. Ao reiniciar, espera a anterior terminar de fechar."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype, k.CreateMutexW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    for _ in range(50 if "--de-novo" in sys.argv else 1):
        h = k.CreateMutexW(None, 0, "Local\\Rasante-barra")
        if h and ctypes.get_last_error() != 183:
            return h
        k.CloseHandle(h)
        time.sleep(.2)
    return None


def main():
    solto = "--solto" in sys.argv
    if solto:
        unico = _unico()
        if not unico:
            return
        os.environ["RASANTE_SOLTO"] = "1"
        (RAIZ / "runtime").mkdir(exist_ok=True)
    if sys.stderr is None:                      # aberto por pythonw: nao ha terminal
        sys.stderr = open(RAIZ / "runtime" / "rasante.log", "w", encoding="utf-8", buffering=1)
    sys.setswitchinterval(.001)                 # o gancho do mouse nao espera as outras threads
    trava, saida = threading.Lock(), sys.stdout
    if saida:
        saida.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout = sys.stderr                     # nenhum print de biblioteca suja o protocolo

    def emitir(ev):
        if saida is None:
            if ev.get("tipo") == "erro":
                print(ev.get("texto"), file=sys.stderr)
            return
        try:
            with trava:
                saida.write(json.dumps({"t": round(time.time(), 2), **ev}, ensure_ascii=False) + "\n")
                saida.flush()
        except (OSError, ValueError):
            pass

    servidor = Servidor()

    def garantir_modelo(parar):
        if solto or not (RAIZ / "Iniciar_Modelo.ps1").exists():
            servidor.garantir(parar)
            cerebro.saude()
            return
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RAIZ / "Iniciar_Modelo.ps1"), "-Rasante"], cwd=RAIZ,
                         creationflags=0x08000000, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        fim = time.time() + 240
        while time.time() < fim and not parar():
            if cerebro.saude():
                return
            time.sleep(1)
        if not parar():
            raise RuntimeError("O modelo local não carregou. Veja runtime/server.err.log.")

    captura, maos, falta = Captura(), Maos(), ""
    if config("RASANTE_CEREBRO") == "nuvem":
        try:
            cerebro = CerebroNuvem()
            Sessao.VISTA = Sessao.FOCO = 600_000
            Sessao.ASSENTA = .05
        except LLMError as exc:
            if not solto:
                raise
            cerebro, falta = Cerebro(), str(exc)
    else:
        cerebro = Cerebro()
        if solto and not instalados():
            falta = "Escolha como o Rasante vai pensar."
    s, de_novo = None, []

    def pedir(t):
        """Sem modelo nem chave, o pedido leva aos ajustes, nunca a outro cerebro que nao o escolhido."""
        barra.abrir_ajustes() if falta else s.instruir(t)

    ajustes = {"reiniciar": lambda: (de_novo.append(1), s.encerrar()), "velocidade": lambda v: setattr(maos, "velocidade", v)} if solto else None
    barra = Barra(pedir, lambda: s.pausar(), lambda: s.continuar(), lambda: s.encerrar(), lambda v: s.responder(v), ajustes)
    s = Sessao(captura, lambda: Leitor(captura), cerebro, maos, barra, emitir, garantir_modelo, Memoria)
    s.sob_demanda = solto
    s.vigia = Vigia(s.usuario_mexeu, lambda: threading.Thread(target=s.pausar, daemon=True).start(), barra)
    maos.velocidade = float(ler_config().get("velocidade", 4 if getattr(cerebro, "mira", False) else 1))
    cerebro.lembrar(ler_config().get("lembrar", []))
    captura.iniciar()
    from rasante.ocr import warmup
    threading.Thread(target=warmup, daemon=True).start()
    s.vigia.iniciar()

    def miniatura():
        import cv2
        q = captura.ultimo
        if q is None:
            return
        h, w = q.img.shape[:2]
        ok, j = cv2.imencode(".jpg", cv2.cvtColor(cv2.resize(q.img, (480, 480 * h // w), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2BGR), [1, 60])
        emitir({"tipo": "quadro", "jpg": base64.b64encode(j.tobytes()).decode(), "idade_ms": round((time.monotonic() - q.t) * 1000)})

    acoes = {"pedir": lambda m: s.instruir(str(m.get("texto", ""))), "pausar": lambda m: s.pausar(), "continuar": lambda m: s.continuar(),
             "encerrar": lambda m: s.encerrar(), "responder": lambda m: s.responder(m.get("sim")), "quadro": lambda m: miniatura()}

    def ler_stdin():
        sys.stdin.reconfigure(encoding="utf-8")
        for ln in sys.stdin:
            try:
                m = json.loads(ln)
                acoes[m["cmd"]](m)
            except Exception as exc:
                emitir({"tipo": "aviso", "texto": f"comando recusado: {exc}"})
        if not solto:
            s.encerrar()

    def trabalhar():
        try:
            s.rodar()
        finally:
            maos.soltar_tudo()
            s.vigia.parar()
            captura.parar()
            barra.fechar()

    if sys.stdin and not (solto and saida is None):
        threading.Thread(target=ler_stdin, daemon=True).start()
    th = threading.Thread(target=trabalhar, name="sessao", daemon=True)
    th.start()
    emitir({"tipo": "aberto", "fora_da_captura": barra.invisivel, "vigia": getattr(s.vigia, "ok", False), "pid": win.MEU_PID})
    if falta:
        barra.abrir_ajustes()
    barra.laco()
    s.encerrar()
    th.join(4)
    maos.soltar_tudo()
    servidor.fechar()
    if de_novo:
        subprocess.Popen([sys.executable, "-m", "rasante", "--solto", "--de-novo"], cwd=RAIZ, creationflags=0x08000000)


if __name__ == "__main__":
    main()

