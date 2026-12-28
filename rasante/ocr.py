"""
OCR Tool - leitura de texto na tela usando o OCR nativo do Windows
(Windows.Media.Ocr via WinRT / winsdk). Nao requer Tesseract nem VRAM.

Ponto importante: `uiautomation` e `winsdk` no MESMO processo travam o
apartamento COM. Por isso o reconhecimento roda num PROCESSO worker separado
(`rasante.ocr_worker`), persistente. Aqui capturamos a tela e conversamos
com o worker por stdin/stdout.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

_ROOT = str(Path(__file__).resolve().parents[1])

_worker: Optional[subprocess.Popen] = None
_worker_lock = threading.Lock()


def available() -> bool:
    """Verifica se o winsdk esta disponivel (import leve, sem executar OCR)."""
    try:
        import importlib.util
        return importlib.util.find_spec("winsdk") is not None
    except Exception:
        return False


def _get_worker() -> subprocess.Popen:
    global _worker
    if _worker is not None and _worker.poll() is None:
        return _worker
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"      # senao um caractere fora da pagina de codigo derruba o worker
    env["PYTHONPATH"] = _ROOT + os.pathsep + env.get("PYTHONPATH", "")
    _worker = subprocess.Popen(
        [sys.executable, "-u", "-m", "rasante.ocr_worker"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", cwd=_ROOT, env=env,
    )
    return _worker


def _ocr_via_worker(image_path: str, lang: Optional[str]) -> List[Dict]:
    with _worker_lock:
        worker = _get_worker()
        try:
            worker.stdin.write(json.dumps({"image": image_path, "lang": lang}) + "\n")
            worker.stdin.flush()
        except Exception as exc:
            _restart_worker()
            raise RuntimeError(f"OCR worker indisponivel: {exc}") from exc
        line = worker.stdout.readline()
        if not line:
            _restart_worker()
            raise RuntimeError("OCR worker nao respondeu.")
        response = json.loads(line)
        if response.get("status") != "success":
            raise RuntimeError(response.get("message", "falha no OCR"))
        return response["words"]


def _restart_worker():
    global _worker
    try:
        if _worker:
            _worker.kill()
    except Exception:
        pass
    _worker = None


def warmup() -> bool:
    """Inicia o worker e faz uma leitura minima, para tirar o cold-start do
    caminho critico (a primeira chamada real fica rapida)."""
    try:
        import pyautogui
        directory = Path(os.path.join(tempfile.gettempdir(), "agente_local_shots"))
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "warmup.png"
        pyautogui.screenshot(region=(0, 0, 12, 12)).save(str(path))
        try:
            _ocr_via_worker(str(path), "en")
        finally:
            try:
                path.unlink()
            except Exception:
                pass
        return True
    except Exception:
        return False


def read_image(image_path: str, lang: Optional[str] = None) -> List[Dict]:
    """Reconhece o texto de uma imagem. (Usado pelo worker; tambem chama o worker.)"""
    if _worker is None and _is_worker_process():
        return _recognize_local(image_path, lang)
    return _ocr_via_worker(image_path, lang)


def _is_worker_process() -> bool:
    return os.environ.get("AGENT_OCR_WORKER") == "1"


def _recognize_local(image_path: str, lang: Optional[str]) -> List[Dict]:
    """Reconhecimento local via winsdk (somente no processo worker)."""
    import asyncio
    from winsdk.windows.storage import StorageFile, FileAccessMode
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.globalization import Language

    async def run():
        file = await StorageFile.get_file_from_path_async(image_path)
        stream = await file.open_async(FileAccessMode.READ)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()

        tags = ([lang] if lang else []) + ["pt-BR", "pt", "en-US", "en"]
        engine = None
        for tag in tags:
            if not tag:
                continue
            try:
                candidate = OcrEngine.try_create_from_language(Language(tag))
                if candidate:
                    engine = candidate
                    break
            except Exception:
                continue
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()

        result = await engine.recognize_async(bitmap)
        words = []
        for line in result.lines:
            for word in line.words:
                r = word.bounding_rect
                words.append({
                    "text": word.text,
                    "x": int(r.x), "y": int(r.y),
                    "w": int(r.width), "h": int(r.height),
                    "cx": int(r.x + r.width / 2), "cy": int(r.y + r.height / 2),
                })
        return words

    return asyncio.run(run())


def read_screen(region=None, lang: Optional[str] = None, save_dir: Optional[str] = None) -> Dict:
    """Captura a tela (ou regiao) e devolve o texto reconhecido."""
    if not available():
        return {"status": "error", "message": "winsdk nao instalado (OCR indisponivel)."}
    try:
        import pyautogui
        shot = pyautogui.screenshot(region=tuple(region) if region and len(region) == 4 else None)
    except Exception as exc:
        return {"status": "error", "message": f"Falha ao capturar tela: {exc}"}

    directory = Path(save_dir or os.path.join(tempfile.gettempdir(), "agente_local_shots"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"ocr_{int(time.time() * 1000)}.png"
    try:
        shot.save(str(path))
        words = _ocr_via_worker(str(path), lang)
    except Exception as exc:
        return {"status": "error", "message": f"Falha no OCR: {exc}"}
    finally:
        try:
            path.unlink()
        except Exception:
            pass

    return {"status": "success", "data": {"count": len(words), "words": words}}


def words_to_lines(words: List[Dict], tolerance: int = 8) -> List[Dict]:
    """Agrupa palavras em linhas legiveis (por proximidade vertical)."""
    lines: List[Dict] = []
    for w in sorted(words, key=lambda w: (w["y"], w["x"])):
        placed = False
        for line in lines:
            if abs(line["y"] - w["y"]) <= max(tolerance, w["h"] * 0.6):
                line["words"].append(w)
                line["y"] = min(line["y"], w["y"])
                placed = True
                break
        if not placed:
            lines.append({"y": w["y"], "words": [w]})
    out = []
    for line in lines:
        ws = sorted(line["words"], key=lambda w: w["x"])
        text = " ".join(w["text"] for w in ws).strip()
        if not text:
            continue
        out.append({
            "text": text,
            "x": min(w["x"] for w in ws),
            "y": min(w["y"] for w in ws),
            "cx": min(w["cx"] for w in ws),
            "cy": min(w["cy"] for w in ws),
        })
    return out
