"""
Worker de OCR - roda em processo separado para isolar o COM do winsdk da
uiautomation. Le requisicoes JSON por linha ({"image":..., "lang":...}) e
responde {"status":"success","words":[...]}.

Uso: AGENT_OCR_WORKER=1 python -m rasante.ocr_worker
Nao importe uiautomation aqui.
"""
import json
import os
import sys

os.environ["AGENT_OCR_WORKER"] = "1"


def main():
    from rasante.ocr import _recognize_local

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except Exception:
            continue
        if request.get("cmd") == "quit":
            break
        try:
            words = _recognize_local(request.get("image", ""), request.get("lang"))
            response = {"status": "success", "words": words}
        except Exception as exc:
            response = {"status": "error", "message": str(exc)}
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
