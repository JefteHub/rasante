from types import SimpleNamespace

import numpy as np
import pytest

from rasante.cerebro import Cerebro
from rasante.fluxo import Fluxo, regiao_mudou
from rasante.memoria import Memoria
from rasante.sessao import Sessao
from rasante.comandos import Comando
from rasante.llm import LLMClient


def test_leitura_visual_nao_executa_texto_gerado():
    import json
    resposta = 'clica "Pesquisar"\ntecla enter'
    def gerar(req, parar):
        payload = req["payload"]
        assert "grammar" not in payload
        assert payload["messages"][-1]["content"][0]["type"] == "image_url"
        assert "título artificial" not in str(payload["messages"])
        yield b"data: " + json.dumps({"choices":[{"delta":{"content":resposta}}]}).encode()
    c = Cerebro(SimpleNamespace(aux_slot=lambda:1, model="local", _stream_lines=gerar))
    c.somente_leitura = True
    saida = []
    c.pensar("JANELA: título artificial\nPEDIDO: consegue ver?",lambda:False,saida.append,
             [("Quadro 1", np.zeros((64,64,3),np.uint8))])
    assert saida == [Comando("pronto", texto=resposta)]


def test_valida_mudancas_apenas_na_area_do_clique():
    from rasante.olhos import Quadro
    a = np.zeros((100, 200, 3), np.uint8)
    b = a.copy()
    b[:, :100] = 245
    mapa = SimpleNamespace(rect=(0, 0, 200, 100), quadro=Quadro(1, 0, a, (0, 0)))
    cap = SimpleNamespace(ultimo=Quadro(2, 1, b, (0, 0)))
    s = Sessao(cap, None, None, None, None)
    assert s._alvo_mudou(mapa, (50, 200, 300, 800))
    assert not s._alvo_mudou(mapa, (600, 200, 850, 800))


def test_grupos_preservam_todas_as_cores_e_rejeitam_textura():
    from rasante.referencias import atributos
    img = np.zeros((100, 100, 3), np.uint8)
    img[:, 40:] = (10, 45, 255)
    caixas = {l: (200*i, 0, 200*i+200, 1000) for i,l in enumerate("ABCDE")}
    assert atributos(img, caixas) == {"1": ((0,0,0), ["A","B"]),
                                      "2": ((10,45,255), ["C","D","E"])}
    img[::2] = 255
    assert atributos(img, caixas) == {}


def cena(i, cor=0):
    peq = np.full((100, 150, 3), cor, dtype=np.int16)
    return SimpleNamespace(t=i, ate=i+.4, rect=(0, 0, 1200, 800), peq=peq,
                           imagem=lambda: np.repeat(np.repeat(peq, 8, 0), 8, 1).astype(np.uint8))


def test_recorte_inclui_todas_as_mudancas_e_recupera_contexto():
    a, b = cena(1), cena(2)
    b.peq[31:40, 48:55] = 230
    x,y,u,v = regiao_mudou(a,b)
    assert x <= 320 and y <= 310 and u >= 367 and v >= 400
    f = Fluxo()
    reduzir = lambda img, area: img
    f.observar(1,a,"original",True,reduzir,165000)
    for i in range(2,5):
        legenda, recorte = f.observar(i,b,"atual",True,reduzir,165000)
        assert "Recorte" in legenda and recorte.size < a.imagem().size
    assert f.observar(5,b,"atual",True,reduzir,165000)[1].shape == a.imagem().shape
    assert regiao_mudou(a,cena(3,210)) is None
    b.rect = (8,8,1208,808)
    assert regiao_mudou(a,b) is None


def test_caches_limitados_sem_vazar_para_outra_janela():
    f = Fluxo()
    for i in range(100):
        f.guardar(f.localizacoes, (i,"item"), [i])
    assert len(f.localizacoes) == 12 and (0,"item") not in f.localizacoes
    f.limpar()
    assert not f.localizacoes and not f.vistas and not f.base


def test_trajetoria_temporal_nao_perde_o_inicio():
    m = Memoria(None)
    m.cenas.extend(cena(i) for i in range(10))
    assert [c.t for c in m.desde(0)] == [0,4,8]
    assert m.desde(0,1)[0].t == 8
    assert m.desde(0,0) == []


def test_procura_cache_por_quadro_e_pedido(monkeypatch):
    from rasante import win
    a = cena(1)
    monkeypatch.setattr(win, "rect", lambda h:a.rect)
    chamadas = []
    def localizar(img, pedido, parar):
        chamadas.append(pedido)
        return [(3,4,7,9)]
    s = Sessao(None,None,SimpleNamespace(local=True,localizar=localizar),None,None)
    s.vistos = [(1,a),(2,cena(2))]
    for numero,pedido in [(1,"X"),(1,"X"),(1,"Y"),(2,"X")]:
        s._procura(Comando("procura",numero,texto=pedido),s.epoca)
    assert chamadas == ["X","Y","X"]


def test_roteador_preserva_o_chat_e_seleciona_modelo(monkeypatch):
    def get(url, **kw):
        if url.endswith("/props"):
            return SimpleNamespace(json=lambda:{"role":"router"})
        modelos = [{"id":"local-agent", "status":{"preset":"[local-agent]\nparallel=2\nctx-size=12288\nmmproj=v.gguf"}},
                   {"id":"rasante-2b"},{"id":"rasante-4b"}]
        return SimpleNamespace(status_code=200,json=lambda:{"data":modelos})
    chat = LLMClient(model="local-agent")
    monkeypatch.setattr(chat.session,"get",get)
    assert chat.context_size() == 12288 and chat.supports_vision() and chat.aux_slot()==1
    for perfil, nome in [("2b","rasante-2b"),("4b","rasante-4b"),("9b","local-agent")]:
        monkeypatch.setenv("RASANTE_LOCAL",perfil)
        c = Cerebro()
        monkeypatch.setattr(c.llm.session,"get",get)
        assert c.saude() and c.llm.model==nome
    assert chat.model == "local-agent"


@pytest.mark.parametrize("revisar",[True,False])
def test_revisao_so_quando_solicitada(revisar):
    corpo = {}
    def gerar(req, parar):
        corpo.update(req["payload"])
        yield b'data: {"choices":[{"delta":{"content":"espera 1"}}]}'
    c = Cerebro(SimpleNamespace(model="local",aux_slot=lambda:1,_stream_lines=gerar))
    c.revisar = revisar
    c.pensar("TELA",lambda:False,lambda _:None)
    assert ('"vejo "' in corpo["grammar"]) == revisar
    assert ("Revise o efeito" in c.msgs[-2]["content"]) == revisar


def test_anuncio_que_nunca_para_nao_segura_o_proximo_clique():
    """`reagir` volta com a primeira resposta da tela; sem resposta, desiste logo."""
    import threading
    import time
    from rasante.olhos import Captura
    cap, fim = Captura(), threading.Event()

    def anuncio():
        while not fim.wait(.033):
            cap.mudou_em = time.monotonic()
            with cap.novo:
                cap.novo.notify_all()
    th = threading.Thread(target=anuncio, daemon=True)
    th.start()
    t = time.monotonic()
    cap.reagir()
    com = time.monotonic() - t
    fim.set()
    th.join()
    t = time.monotonic()
    cap.reagir()
    assert com < .11 and .1 < time.monotonic() - t < .25
