import cv2
import numpy as np

from rasante.cerebro import Cerebro
from rasante.referencias import referencias


def exemplo():
    img = np.zeros((360,640,3), np.uint8)
    for x,y in [(130,100),(260,160),(470,270)]:
        cv2.circle(img,(x,y),40,(130,190,250),-1)
    return img


def test_letras_nao_modificam_a_imagem_e_preservam_coordenadas():
    rgb = exemplo()
    antes = rgb.copy()
    _, caixas = referencias(rgb)
    assert np.array_equal(antes,rgb)
    assert list(caixas) == ["A","B","C"]
    x,y,u,v = caixas["C"]
    assert abs((x+u)*.32 - 470) < 2
    assert abs((y+v)*.18 - 270) < 2


def test_modelo_seleciona_mesmo_quando_aparencia_e_identica(monkeypatch):
    modelo = Cerebro()
    img = exemplo()
    _, caixas = referencias(img)
    monkeypatch.setattr(modelo,"_consultar",lambda *args:"C A C")
    assert modelo.localizar(img,"extremos",lambda:False) == [caixas["C"],caixas["A"]]
    monkeypatch.setattr(modelo,"_consultar",lambda *args:"-")
    assert modelo.localizar(img,"ausente",lambda:False) == []


def test_imagem_original_quando_referencias_nao_bastam(monkeypatch):
    modelo = Cerebro()
    img = exemplo()
    chamadas = []
    def responder(imagem,*args):
        chamadas.append(imagem)
        return "?" if len(chamadas)==1 else '[{"bbox_2d": [2, 3, 10, 11]}]'
    monkeypatch.setattr(modelo,"_consultar",responder)
    assert modelo.localizar(img,"detalhe",lambda:False) == [(2,3,10,11)]
    assert chamadas[-1] is img
    assert referencias(np.zeros_like(img)) is None


def test_cancelamento_sem_segunda_inferencia(monkeypatch):
    modelo = Cerebro()
    chamadas = []
    monkeypatch.setattr(modelo,"_consultar",lambda *args: chamadas.append(1))
    assert modelo.localizar(exemplo(),"x",lambda:True) is None
    assert chamadas == []
    assert modelo.localizar(exemplo(),"x",lambda:False) is None
    assert chamadas == [1]

def test_gramatica_so_autoriza_alvos_medidos():
    from rasante.comandos import gramatica_acao
    sem = gramatica_acao([])
    assert "alvo ::=" not in sem
    assert '"olha " caixa' in sem
    assert '"clica " caixa' not in sem
    com = gramatica_acao([(4, 8, 40, 60)] * 2)
    assert com.count('"[4, 8, 40, 60]"') == 1
    assert 'alvo ::= "[4, 8, 40, 60]"' in com

def test_sem_nomes_nao_inventa_botoes():
    from rasante.comandos import gramatica_acao
    sem = gramatica_acao([], False)
    assert '"clica "' not in sem
    assert '"procura "' in sem and '"pronto "' in sem
    com = gramatica_acao([(10, 20, 40, 60)], False)
    assert '"clica "' in com and '"[10, 20, 40, 60]"' in com


def test_comando_direto_preserva_observacao_em_tarefas_visuais():
    from rasante.comandos import gramatica_acao
    assert "root ::= (acao | final)" in gramatica_acao([], True)
    assert '"vejo "' in gramatica_acao([], False)
    assert '"vejo "' in gramatica_acao([(1,2,3,4)], True)


def test_rolagem_preserva_cena_anterior_e_imagem_final():
    from types import SimpleNamespace
    from rasante.sessao import Sessao
    def cena(t):
        return SimpleNamespace(t=t, ate=t+.2, rect=(0,0,20,20), imagem=lambda:t)
    memoria = SimpleNamespace(desde=lambda t:[cena(2),cena(4)], agora=lambda:cena(5),
                              iguais=lambda *args:False)
    s = SimpleNamespace(_contado=1, memoria=memoria, vistos=[(1,cena(0))],
                        _ult_acao="rola", _ult_t=3, nquadro=1, VISTA=1, _reduzir=lambda i,a:i)
    imagens, _ = Sessao._quadros(s)
    assert [i for _,i in imagens] == [2,5]


def test_quadro_sob_demanda_so_decodifica_ao_pedir():
    from types import SimpleNamespace
    from rasante.sessao import Sessao
    from rasante.comandos import ler
    leituras = []
    def imagem():
        leituras.append(1)
        return exemplo()
    cena = SimpleNamespace(t=2, ate=3, rect=(0,0,640,360), imagem=imagem)
    memoria = SimpleNamespace(desde=lambda _:[], agora=lambda:cena)
    s = SimpleNamespace(_contado=1, memoria=memoria, vistos=[], _ult_acao="",
                        nquadro=100, VISTA=1, _reduzir=lambda i,a:i, _extra=[], _marcar_t=lambda:None, _consultas=set())
    imagens, dados = Sessao._quadros(s,True)
    assert not imagens and not leituras and "Quadro 101" in dados
    Sessao._olha(s,ler("olha 101"),1)
    assert leituras == [1] and s._extra[0][0] == "Quadro 101:"
    import pytest
    from rasante.sessao import Falha
    with pytest.raises(Falha):
        Sessao._olha(s,ler("olha 101"),1)
    assert leituras == [1]
    assert ler("olha 0") is None


def test_pilula_fixa_mesmo_quando_cobre_o_alvo(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from rasante.barra import QApplication, Pilula, Barra, win
    app = QApplication.instance() or QApplication([])
    estilos = [0x80000]
    u32 = SimpleNamespace(SetWindowDisplayAffinity=lambda *_:1, GetWindowLongPtrW=lambda *_:estilos[-1],
                          SetWindowLongPtrW=lambda h,k,v:estilos.append(v))
    monkeypatch.setattr(win,"u32",u32)
    b = SimpleNamespace(_enviar=lambda:None, _ui=lambda f:f(), msg=None, marcas=[], h=1, _passando=False)
    p = b.pil = Pilula(1,b)
    p.move(41,90)
    antes = p.geometry()
    try:
        for estado in ("pronto","pensando","agindo","pausado"):
            p.estado(estado,"mensagem longa " * 12)
            p.campo.setText("a"*200)
            app.processEvents()
            assert p.geometry() == antes
        Barra.abrir_caminho(b,antes.center().x(),antes.center().y())
        assert estilos[-1] == 0x80020 and p.geometry() == antes
        Barra.restaurar_cliques(b)
        assert estilos[-1] == 0x80000 and p.geometry() == antes
    finally:
        p.close()
