"""Ajustes da barra: download que continua, chave no .env, servico escolhido e o servidor que fecha junto. Nada sai deste PC."""
import hashlib
import http.server
import re
import socket
import threading
import time

import pytest

from rasante import local, nuvem

DADOS = bytes(range(256)) * 20000


@pytest.fixture
def servidor():
    pedidos = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            r = re.match(r"bytes=(\d+)-", self.headers.get("Range", ""))
            pedidos.append(r and int(r[1]))
            self.send_response(206 if r else 200); self.end_headers()
            try:
                self.wfile.write(DADOS[int(r[1]) if r else 0:])
            except OSError:
                pass

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/m", pedidos
    s.shutdown()


def test_download_para_continua_e_confere(servidor, tmp_path):
    url, pedidos = servidor
    d, sha, visto = tmp_path / "a" / "m.gguf", hashlib.sha256(DADOS).hexdigest(), []
    with pytest.raises(local.Cancelado):
        local._arquivo(url, d, len(DADOS), sha, lambda: bool(visto and visto[-1]), visto.append)
    parte = d.with_name("m.gguf.part")
    ja = parte.stat().st_size
    assert 0 < ja < len(DADOS) and not d.exists()
    local._arquivo(url, d, len(DADOS), sha, lambda: False, visto.append)
    assert pedidos == [None, ja] and d.read_bytes() == DADOS and not parte.exists()


def test_arquivo_com_defeito_nunca_vale(servidor, tmp_path):
    d = tmp_path / "m.gguf"
    with pytest.raises(RuntimeError, match="defeito"):
        local._arquivo(servidor[0], d, len(DADOS), "0" * 64, lambda: False, lambda v: None)
    assert not list(tmp_path.iterdir())


def test_gravar_env_preserva_o_resto(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("# minhas chaves\nA=1\nRASANTE_LOCAL=4b\nB=dois", encoding="utf-8")
    monkeypatch.setattr(nuvem, "ENV", env)
    nuvem.gravar_env(RASANTE_LOCAL="2b", NOVA="x\nMALDADE=1")
    assert env.read_text(encoding="utf-8") == "# minhas chaves\nA=1\nB=dois\nRASANTE_LOCAL=2b\nNOVA=xMALDADE=1\n"
    assert nuvem.config("B") == "dois" and [p.name for p in tmp_path.iterdir()] == [".env"]


@pytest.mark.parametrize("url,vale", [("https://api.x.com/v1", True), ("http://api.x.com/v1", False), ("http://localhost:1234/v1", True),
                                      ("http://localhost.mau.com/v1", False), ("http://127.0.0.1@mau.test/", False), ("", False)])
def test_chave_so_viaja_cifrada(url, vale):
    assert nuvem.endereco_valido(url) is vale


def test_servico_escolhido_e_corpo(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("OPENROUTER_API_KEY=a\nSILICONFLOW_API_KEY=b\n", encoding="utf-8")
    monkeypatch.setattr(nuvem, "ENV", env)
    for v in ("RASANTE_SERVICO", "RASANTE_MODELO", "OPENROUTER_API_KEY", "SILICONFLOW_API_KEY", "CEREBRAS_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    c = nuvem.CerebroNuvem()
    assert "openrouter.ai" in c.llm.base_url and c._corpo()["provider"]["data_collection"] == "deny"
    nuvem.gravar_env(RASANTE_SERVICO="siliconflow")
    c = nuvem.CerebroNuvem()
    corpo = c._corpo(stream=True)
    assert c.llm.base_url == "https://api.siliconflow.com/v1" and c.llm.session.headers["Authorization"] == "Bearer b"
    assert corpo["enable_thinking"] is False and not {"provider", "usage", "reasoning"} & set(corpo)


def test_ini_so_lista_o_que_foi_baixado(monkeypatch, tmp_path):
    monkeypatch.setattr(local, "INI", tmp_path / "m.ini")
    monkeypatch.setattr(local, "instalados", lambda: ["2b"])
    t = local._ini().read_text(encoding="utf-8")
    assert "[*]" in t and "[rasante-2b]" in t and "[rasante-4b]" not in t and "[local-agent]" not in t
    assert (local.RAIZ / "models/gui-owl-2b").as_posix() in t


@pytest.mark.skipif(not local.servidor_exe() or not local.instalados(), reason="sem llama.cpp ou modelo neste PC")
def test_servidor_abre_sem_carregar_modelo_e_fecha_junto(monkeypatch, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); porta = s.getsockname()[1]
    monkeypatch.setattr(local, "SERVIDOR", f"http://127.0.0.1:{porta}")
    monkeypatch.setattr(local, "INI", tmp_path / "m.ini")
    s = local.Servidor()
    try:
        s.garantir()
        assert s.vivo() and s._job
        ids = {m["id"]: m["status"]["value"] for m in local.requests.get(local.SERVIDOR + "/v1/models", timeout=3).json()["data"]}
        assert {local.CATALOGO[c][2] for c in local.instalados()} <= set(ids) and "loaded" not in ids.values()
    finally:
        s.fechar()
    fim = time.time() + 5
    while s.vivo() and time.time() < fim:
        time.sleep(.1)
    assert not s.vivo()
