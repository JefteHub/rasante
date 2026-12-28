"""Modelos que rodam neste PC: o que existe, o que ja foi baixado, o download e o servidor llama.cpp.

Os arquivos vem de uma revisao fixa e so passam a valer depois de conferidos por sha256. Um download interrompido continua
de onde parou. O servidor que nos abrimos morre junto com o Rasante; um que ja estava aberto nao e tocado.
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parents[1]
MODELOS, LLAMA, INI = RAIZ / "models", RAIZ / "runtime" / "llama", RAIZ / "runtime" / "modelos-ativos.ini"
SERVIDOR = "http://127.0.0.1:8088"
_HF = "https://huggingface.co/{}/resolve/{}/{}"

# chave: (nome, detalhe, secao em modelos.ini, pasta, repositorio, revisao, ((arquivo, bytes, sha256), ...))
CATALOGO = {
    "2b": ("GUI-Owl 2B", "O mais leve", "rasante-2b", "gui-owl-2b", "mradermacher/GUI-Owl-1.5-2B-Instruct-GGUF", "a0592aa615540e507a918bc6281fdbfc1b441361", (
        ("GUI-Owl-1.5-2B-Instruct.Q4_K_M.gguf", 1107410432, "5fd2c77781a14a91128928b5bd313252aab076b44682396af4bb2c99667f5ef5"),
        ("GUI-Owl-1.5-2B-Instruct.mmproj-f16.gguf", 819394848, "e3e3816edb92e62a51f8754b21f1369d8c0224f5488a878a4ef8284903bcf64a"))),
    "4b": ("GUI-Owl 4B", "Mais preciso", "rasante-4b", "gui-owl-4b", "mradermacher/GUI-Owl-1.5-4B-Instruct-GGUF", "f77e8a457158e773d9f3135ff0cac5811878d3b7", (
        ("GUI-Owl-1.5-4B-Instruct.Q4_K_M.gguf", 2497282208, "8e1793b69bb4064671ab6529b43f5b943850f73a9244ad139c16e93a44709232"),
        ("GUI-Owl-1.5-4B-Instruct.mmproj-f16.gguf", 836180288, "eabdc0291d460f2e68874f51044030a7da8fe956c2a6b86abd69fd701227c105"))),
    "9b": ("Qwen3.5 9B", "Lento em placas de 8 GB", "local-agent", "qwen3.5-9b", "unsloth/Qwen3.5-9B-GGUF", "3885219b6810b007914f3a7950a8d1b469d598a5", (
        ("Qwen3.5-9B-Q4_K_M.gguf", 5680522464, "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8"),
        ("mmproj-F16.gguf", 918166080, "f70dc3509053962b0d0d3ee8a7eacebf5d60aa560cad78254ae8698516ae029f"))),
}
_LLAMA_ZIP = ("https://github.com/ggml-org/llama.cpp/releases/download/b11429/llama-b11429-bin-win-vulkan-x64.zip", 33337769,
              "1bfe78ad9168b79fa02bf67f6af9f5e17a966d824d77238517f7bef12ac73b36")


class Cancelado(Exception):
    pass


def tamanho(chave):
    return sum(a[1] for a in CATALOGO[chave][6])


def instalado(chave):
    *_, pasta, _, _, arquivos = CATALOGO[chave]
    return all((f := MODELOS / pasta / nome).is_file() and f.stat().st_size == n for nome, n, _ in arquivos)


def instalados():
    return [c for c in CATALOGO if instalado(c)]


def escolhido():
    """O modelo pedido nos ajustes; se ele nao esta aqui, o melhor que estiver."""
    from rasante.nuvem import config
    quer, tem = config("RASANTE_LOCAL", "4b").lower(), instalados()
    return quer if quer in tem else next((c for c in ("4b", "2b", "9b") if c in tem), None)


# ── download ──
def _arquivo(url, destino, total, sha, parar, andou):
    """Baixa para .part (continuando o que houver), confere e so entao da o nome final."""
    if destino.is_file() and destino.stat().st_size == total:
        return andou(total)
    destino.parent.mkdir(parents=True, exist_ok=True)
    parte = destino.with_name(destino.name + ".part")
    ja = parte.stat().st_size if parte.exists() else 0
    if ja > total:
        parte.unlink(); ja = 0
    soma = hashlib.sha256()
    if ja:
        with parte.open("rb") as f:
            while b := f.read(1 << 22):
                if parar():
                    raise Cancelado
                soma.update(b)
    if ja < total:
        with requests.get(url, headers={"Range": f"bytes={ja}-"} if ja else {}, stream=True, timeout=(10, 30)) as r:
            r.raise_for_status()
            if ja and r.status_code != 206:             # o servidor recomecou do zero
                ja, soma = 0, hashlib.sha256()
            andou(ja)
            with parte.open("ab" if ja else "wb") as f:
                for b in r.iter_content(1 << 20):
                    if parar():
                        raise Cancelado
                    f.write(b); soma.update(b); ja += len(b); andou(ja)
    if ja != total:
        raise RuntimeError("O download parou antes do fim. Clique em Baixar para continuar.")
    if soma.hexdigest() != sha:
        parte.unlink()
        raise RuntimeError("O arquivo chegou com defeito e foi descartado. Baixe de novo.")
    parte.replace(destino)


def servidor_exe():
    return next(LLAMA.rglob("llama-server.exe"), None) if LLAMA.is_dir() else None


def baixar(chave, parar=lambda: False, andou=lambda feito, total: None):
    """Baixa o modelo e, se faltar, o programa que o executa. Levanta Cancelado ou um erro com texto para o usuario."""
    _, _, _, pasta, repo, rev, arquivos = CATALOGO[chave]
    itens = [(_HF.format(repo, rev, nome), MODELOS / pasta / nome, n, sha) for nome, n, sha in arquivos]
    zip_ = None if servidor_exe() else RAIZ / "runtime" / "baixados" / _LLAMA_ZIP[0].rsplit("/", 1)[1]
    if zip_:
        itens.insert(0, (_LLAMA_ZIP[0], zip_, *_LLAMA_ZIP[1:]))
    total, base, falta = sum(i[2] for i in itens), 0, 0
    for _, d, n, _ in itens:
        p = d.with_name(d.name + ".part")
        falta += 0 if d.is_file() else n - (p.stat().st_size if p.exists() else 0)
    livre = shutil.disk_usage(RAIZ).free
    if falta + (1 << 30) > livre:
        raise RuntimeError(f"Falta espaço: precisa de {(falta + (1 << 30)) / 1e9:.1f} GB e há {livre / 1e9:.1f} GB livres.")
    try:
        for url, d, n, sha in itens:
            _arquivo(url, d, n, sha, parar, lambda v, b=base: andou(b + v, total))
            base += n
            if d == zip_:
                novo = LLAMA.with_name("llama.novo")
                shutil.rmtree(novo, ignore_errors=True)
                with zipfile.ZipFile(zip_) as z:
                    z.extractall(novo)
                if not LLAMA.exists():
                    novo.replace(LLAMA)
                else:
                    shutil.copytree(novo, LLAMA, dirs_exist_ok=True); shutil.rmtree(novo)
                zip_.unlink()
    except requests.RequestException as exc:
        raise RuntimeError("A conexão caiu. Clique em Baixar para continuar de onde parou.") from exc


# ── servidor ──
def _ini():
    """modelos.ini so com o que esta baixado, em caminhos completos."""
    partes = re.split(r"(?m)^(?=\[)", (RAIZ / "rasante" / "modelos.ini").read_text(encoding="utf-8"))
    quero = {CATALOGO[c][2] for c in instalados()}
    fica = [p for p in partes if not p.startswith("[") or p.startswith("[*]") or p[1:p.index("]")] in quero]
    texto = re.sub(r"(?m)^((?:model|mmproj)\s*=\s*)(.+?)\s*$", lambda m: m[1] + (RAIZ / m[2]).as_posix(), "".join(fica))
    INI.parent.mkdir(exist_ok=True)
    INI.write_text(texto, encoding="utf-8")
    return INI


class _LIMITE(ctypes.Structure):
    _fields_ = [("a", ctypes.c_int64 * 2), ("LimitFlags", wt.DWORD), ("b", ctypes.c_size_t * 2), ("c", wt.DWORD), ("d", ctypes.c_size_t),
                ("e", wt.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("f", ctypes.c_size_t * 4)]


def _junto(proc):
    """Prende o servidor e os filhos dele a este processo: se o Rasante fechar ou cair, o Windows fecha todos."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = wt.HANDLE, [ctypes.c_void_p, wt.LPCWSTR]
    k.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    j, li = k.CreateJobObjectW(None, None), _LIMITE()
    li.LimitFlags = 0x2000                      # KILL_ON_JOB_CLOSE
    ok = k.SetInformationJobObject(j, 9, ctypes.byref(li), ctypes.sizeof(li)) and k.AssignProcessToJobObject(j, int(proc._handle))
    return j if ok else None


class Servidor:
    """O llama.cpp deste PC. `garantir` usa o que ja estiver aberto ou abre um."""

    def __init__(self):
        self.proc = self._job = None
        self._trava = threading.Lock()

    @staticmethod
    def vivo():
        try:
            return requests.get(SERVIDOR + "/health", timeout=1).status_code == 200
        except requests.RequestException:
            return False

    def garantir(self, parar=lambda: False):
        with self._trava:
            if self.vivo():
                return
            exe = servidor_exe()
            if not exe or not instalados():
                raise RuntimeError("Nenhum modelo neste PC. Passe o mouse na barra e abra os ajustes.")
            if self.proc is None or self.proc.poll() is not None:
                with (RAIZ / "runtime" / "server.err.log").open("wb") as log:
                    self.proc = subprocess.Popen([str(exe), "--host", "127.0.0.1", "--port", SERVIDOR.rsplit(":", 1)[1], "--models-preset", str(_ini()), "--models-max", "1"],
                                                 cwd=RAIZ, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                                 creationflags=0x08000000 | 0x4000)          # sem janela, prioridade abaixo do normal
                self._job = _junto(self.proc)
            fim = time.time() + 60
            while time.time() < fim and not parar():
                if self.vivo():
                    return
                if self.proc.poll() is not None:
                    break
                time.sleep(.2)
            if not parar():
                raise RuntimeError("O modelo local não abriu. Detalhes em runtime/server.err.log.")

    def fechar(self):
        """So fecha o que nos abrimos."""
        if self._job:
            k = ctypes.WinDLL("kernel32"); k.CloseHandle.argtypes = [wt.HANDLE]
            k.CloseHandle(self._job); self._job = None
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        if self.proc:
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
        self.proc = None
