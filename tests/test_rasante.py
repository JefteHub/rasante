"""Rasante sem tocar no computador: olhos, maos, barra e modelo falsos."""
import threading
import time

import numpy as np
import pytest

from rasante import sessao as mod
from rasante.comandos import Comando, ler, motivo_sensivel
from rasante.maos import Interrompido, Maos
from rasante.mapa import Elemento, Mapa, Numerador, achar, mudancas
from rasante.olhos import Quadro, diferenca, juntar


def el(tipo, nome, x=0, y=0, **k):
    return Elemento(tipo, nome, x, y, x + 60, y + 20, **k)


def test_numeros_sobrevivem_e_diff_so_traz_o_que_mudou():
    n = Numerador()
    a = n.numerar(Mapa("App", 1, elementos=[el("botão", "Salvar", 10, 10), el("botão", "OK", 10, 50), el("botão", "OK", 200, 50), el("campo", "Nome", 10, 90)]))
    assert [e.id for e in a.elementos] == [1, 2, 3, 4]
    b = n.numerar(Mapa("App", 1, elementos=[el("botão", "OK", 205, 50), el("campo", "Nome", 10, 90, valor="Ana"), el("botão", "Fechar", 300, 10)]))
    assert [e.id for e in b.elementos] == [3, 4, 5]
    assert mudancas(a, b).splitlines() == ["+ botão Fechar", '~ campo Nome = "Ana"', "- botão Salvar", "- botão OK"]
    assert "não mudaram" in mudancas(b, b)
    assert mudancas(a, Mapa("Outra", 2)).startswith("JANELA: Outra")


def test_senha_nunca_aparece_no_texto():
    assert "segredo" not in el("campo", "Senha", senha=True, valor="segredo").linha()


def test_achar_so_quando_nao_ha_duvida():
    m = Mapa(elementos=[el("botão", "Salvar como"), el("botão", "Salvar"), el("botão", "Abrir"), el("link", "Abrir"), el("texto", "Total")])
    assert achar(m, "salvar").nome == "Salvar"
    assert achar(m, "abrir") is None and achar(m, "como").nome == "Salvar como" and achar(m, "xyz") is None


@pytest.mark.parametrize("linha,ok", [("clica 12", False), ('clica "Salvar"', True), ("clica [7, 7, 7, 7]", False), ('digita "Nome" "a \\"b\\" ç"', True), ("tecla ctrl+s", True), ("clica [1, 2, 30, 40]", True), ("clica [1, 2, 3000, 40]", False), ("clica Salvar", False),
                                      ("formata c:", False), ('marca "x"', False), ('pronto "ok"', True)])
def test_ler(linha, ok):
    assert (ler(linha) is not None) == ok


def test_acoes_sensiveis_pedem_confirmacao():
    assert motivo_sensivel(Comando("clica"), el("botão", "Enviar"))
    assert motivo_sensivel(Comando("clica"), el("botão", "Excluir conta"))
    assert not motivo_sensivel(Comando("clica"), el("botão", "Salvar"))
    assert motivo_sensivel(Comando("tecla", texto="enter"), foco=el("campo", "Mensagem"))
    assert motivo_sensivel(Comando("tecla", texto="enter"), exe="WindowsTerminal.exe")
    assert not motivo_sensivel(Comando("tecla", texto="enter"), foco=el("campo", "Pesquisar"), titulo="Loja")


def test_ocr_separa_colunas():
    p = lambda t, x: {"text": t, "x": x, "y": 10, "w": 40, "h": 14, "cx": x + 20, "cy": 17}
    assert [g[0] for g in juntar([p("Bruno", 10), p("Lima", 55), p("Detalhes", 400)])] == ["Bruno Lima", "Detalhes"]


def test_maos_soltam_tudo_quando_interrompidas(monkeypatch):
    m, env = Maos(), []
    monkeypatch.setattr(m, "_enviar", lambda *i: env.extend(i))
    monkeypatch.setattr(m, "mover", lambda *a, **k: None)
    monkeypatch.setattr(m, "_dormir", lambda s: (_ for _ in ()).throw(Interrompido()))
    with pytest.raises(Interrompido):
        m.clicar(5, 5)
    with pytest.raises(Interrompido):
        m.tecla("ctrl+shift+s")
    assert not m.apertados
    teclas = [i.ki for i in env if i.type == 1]
    assert sum(not k.dwFlags & 2 for k in teclas) == sum(bool(k.dwFlags & 2) for k in teclas) == 3
    assert [i.mi.dwFlags for i in env if i.type == 0] == [0x2, 0x4]


# ───────────── sessao com mundo falso ─────────────

class Mundo:
    """Uma janela com botoes; clicar chama uma reacao."""

    def __init__(self, els):
        self.els, self.img, self.n = els, np.zeros((400, 600, 3), np.uint8), 0
        self.t = time.monotonic()
        self.alvo = (0, 0, 600, 400)
        self.mudou_em, self.cliques, self.digitado, self.teclas = 0.0, [], "", []
        self.reacao = lambda e: None
        self.apertados, self.cancelado = [], threading.Event()
        self.anot, self.falas, self.estados, self.antes = [], [], [], lambda: None

    # captura
    @property
    def ultimo(self):
        return Quadro(self.n, time.monotonic(), self.img, (0, 0))

    def depois_de(self, t, limite=1):
        return self.ultimo

    def assentar(self, desde, **k):
        return self.mudou_em >= desde

    def mudar(self, area=None):
        self.img = self.img.copy()
        if area:
            self.img[area[1]:area[3], area[0]:area[2]] = 255 - self.img[area[1]:area[3], area[0]:area[2]]
        self.mudou_em, self.n = time.monotonic(), self.n + 1

    # leitor
    def ler(self, h, forcar=False):
        import copy
        return Mapa("App", 1, (0, 0, 600, 400), copy.deepcopy(self.els), quadro=self.ultimo)

    def foco(self):
        return next((e for e in self.els if e.foco), None)

    # maos
    def liberar(self): self.cancelado.clear()
    def soltar_tudo(self): self.apertados.clear()
    def posicao(self): return 1, 1

    def clicar(self, x, y, vezes=1, botao="left"):
        self.antes()
        if self.cancelado.is_set():
            raise Interrompido()
        e = next(e for e in self.els if e.x0 <= x <= e.x1 and e.y0 <= y <= e.y1)
        self.cliques.append(e.nome)
        self.reacao(e)

    def digitar(self, t): self.digitado += t; self.mudar()
    def tecla(self, k, v=1): self.teclas.append(k)

    # barra
    def com_foco(self): return False
    def estado(self, e, t=""): self.estados.append(e)
    def mensagem(self, t): self.falas.append(t)
    def anotar(self, r, t): self.anot.append((r, t))
    def limpar(self): pass
    def tomou(self, avisar=True): self.estados.append("assumiu")
    def escrevendo_resposta(self, t): pass
    def recomecar(self): pass
    def alvo_(self, *a): pass
    def abrir_caminho(self, *a): pass


class Barra:
    def __init__(self, m): self.m = m
    def alvo(self, *a): pass
    def __getattr__(self, n): return getattr(self.m, n)


class CerebroFalso:
    def __init__(self, respostas):
        self.respostas, self.textos, self.medidas, self.antes = list(respostas), [], {}, lambda: None

    def saude(self): return True
    def cheia(self): return False
    def aquecer(self, *a): return True

    def pensar(self, texto, parar, na_linha, imagens=(), na_parcial=None):
        self.textos.append(texto)
        self.antes()
        for ln in self.respostas.pop(0).splitlines():
            if parar():
                return False
            if na_linha(ln) is False:
                break
        return True


@pytest.fixture
def montar(monkeypatch):
    w = mod.win
    monkeypatch.setattr(w, "rect", lambda h: (0, 0, 600, 400))
    monkeypatch.setattr(w, "em_ponto", lambda x, y: 1)
    monkeypatch.setattr(w, "pid", lambda h: 1)
    monkeypatch.setattr(w, "titulo", lambda h: "App")
    monkeypatch.setattr(w, "classe", lambda h: "X")
    monkeypatch.setattr(w, "exe", lambda h: "app.exe")
    monkeypatch.setattr(w, "trazer", lambda h: True)
    monkeypatch.setattr(w, "u32", type("U", (), {"GetForegroundWindow": staticmethod(lambda: 1), "IsWindowVisible": staticmethod(lambda h: 1)}))
    vivos = []

    def f(els, respostas):
        m, c, evs = Mundo(els), CerebroFalso(respostas), []
        s = mod.Sessao(m, lambda: m, c, m, Barra(m), evs.append)
        s.evs = evs
        t = threading.Thread(target=s.rodar, daemon=True); t.start()
        vivos.append((s, t))
        return s, m, c
    yield f
    for s, t in vivos:
        s.encerrar(); t.join(3)
        assert not t.is_alive()


def ate(cond, s=4):
    fim = time.time() + s
    while time.time() < fim:
        if cond():
            return True
        time.sleep(.01)
    return False


def concluiu(s, n=1):
    return ate(lambda: sum(e["tipo"] == "concluido" for e in s.evs) >= n)


def test_ordem_direta_tambem_passa_pelo_modelo(montar):
    s, m, c = montar([el("botão", "Salvar", 10, 10)], ['pronto "Sem clique"'])
    s.instruir("clique em Salvar")
    assert concluiu(s) and not m.cliques and c.textos and m.falas == ["Sem clique"]

def test_tarefa_com_modelo_ve_so_a_mudanca(montar):
    s, m, c = montar([el("botão", "Abrir", 10, 10), el("campo", "Nome", 10, 60)], ['clica "Abrir"', 'digita "Nome" "Ana"\npronto "Feito"'])
    m.reacao = lambda e: (m.els.append(el("botão", "Novo", 200, 200)), m.mudar()) if e.nome == "Abrir" else m.mudar()
    s.instruir("cadastre a Ana")
    assert concluiu(s) and m.digitado == "Ana" and m.falas == ["Feito"]
    assert "PEDIDO: cadastre a Ana" in c.textos[0] and "+ botão Novo" in c.textos[1] and "Abrir" not in c.textos[1]


def test_nao_clica_em_elemento_que_sumiu(montar):
    s, m, c = montar([el("botão", "Abrir", 10, 10), el("botão", "Outro", 10, 60)], ['clica "Abrir"', 'pronto "ok"'])
    def some():
        if len(c.textos) == 1:
            m.els = [e for e in m.els if e.nome != "Abrir"]; m.mudar((10, 10, 70, 30))
    c.antes = some
    s.instruir("faça a tarefa")
    assert concluiu(s) and m.cliques == [] and "não está mais na tela" in c.textos[1]


def test_segue_elemento_que_andou(montar):
    s, m, c = montar([el("botão", "Abrir", 10, 10), el("botão", "Apagar tudo", 300, 60)], ['clica "Abrir"\npronto "ok"'])
    def troca():
        m.els = [el("botão", "Apagar tudo", 10, 10), el("botão", "Abrir", 300, 60)]; m.mudar((10, 10, 70, 30))
    c.antes = troca
    s.instruir("faça a tarefa")
    assert concluiu(s) and m.cliques == ["Abrir"]


@pytest.mark.parametrize("sim", [True, False])
def test_confirmacao(montar, sim):
    s, m, c = montar([el("botão", "Enviar", 10, 10)], ['clica "Enviar"\npronto "ok"', 'pronto "não enviei"'])
    s.instruir("mande isso para o João")
    assert ate(lambda: s.estado == "confirmando") and m.cliques == []
    s.responder(sim)
    assert concluiu(s) and m.cliques == (["Enviar"] if sim else [])


def test_novo_pedido_interrompe_e_mantem_o_objetivo(montar):
    s, m, c = montar([el("botão", "A", 10, 10), el("botão", "B", 10, 60)], ['clica "A"\nclica "B"', 'pronto "ok"'])
    preso = threading.Event()
    def antes():
        preso.set(); ate(m.cancelado.is_set)
    m.antes = antes
    s.instruir("faça a tarefa")
    assert preso.wait(3)
    m.antes = lambda: None
    s.instruir("na verdade não clique no B")
    assert concluiu(s) and m.cliques == []
    assert "NOVO PEDIDO" in c.textos[1] and s.objetivo == "faça a tarefa; depois: na verdade não clique no B"


def test_usuario_assume_e_depois_o_agente_continua(montar):
    s, m, c = montar([el("botão", "A", 10, 10)], ['clica "A"', 'clica "A"\npronto "ok"'])
    s.vigia, s.CALMA = type("V", (), {"humano_t": 0.0})(), .2
    def assume():
        m.antes = lambda: None
        s.vigia.humano_t = time.monotonic(); s.usuario_mexeu()
    m.antes = assume
    s.instruir("faça a tarefa")
    assert concluiu(s) and m.cliques == ["A"] and "assumiu" in m.estados and "usuário mexeu" in c.textos[1]


def test_responde_mesmo_com_o_mouse_em_movimento(montar):
    s, m, c = montar([el("botão", "A", 10, 10)], ['pronto "Sim, vejo a janela App"'])
    s.vigia = type("V", (), {"humano_t": property(lambda self: time.monotonic())})()
    c.antes = s.usuario_mexeu
    s.instruir("o que aparece na tela?")
    assert concluiu(s) and m.falas == ["Sim, vejo a janela App"]
    assert c.textos


@pytest.mark.parametrize("texto", ["consegue ver?", "Você consegue ver a minha tela?",
                                   "Consegue ver a pagina que estamos?", "Tá vendo a janela agora?"])
def test_pergunta_sobre_tela_exige_resposta_do_modelo(montar, texto):
    s, m, c = montar([], ['pronto "Resposta do modelo"'])
    s.instruir(texto)
    assert concluiu(s) and m.falas == ["Resposta do modelo"]
    assert texto in c.textos[0] and not m.cliques and not m.digitado


def test_pergunta_nao_autoriza_clique_mesmo_se_modelo_mandar(montar):
    s, m, c = montar([el("botão", "Pesquisar", 10, 10)], ['clica "Pesquisar"', 'pronto "Janela"'])
    s.instruir("consegue ver minha tela?")
    assert concluiu(s) and not m.cliques and m.falas == ["Janela"]
    assert "modo de leitura" in c.textos[1]


def test_medida_de_acao_so_depois_do_clique(montar):
    s, m, c = montar([el("botão", "A", 10, 10)], ['clica "A"', 'pronto "ok"'])
    ordem = []
    def registrar(ev):
        if ev.get("primeira_acao_s") is not None:
            ordem.append((list(m.cliques), ev["primeira_acao_s"]))
        s.evs.append(ev)
    s.emitir = registrar
    m.antes = lambda: ordem.append(([], time.monotonic() - s._entrada))
    s.instruir("clique em A")
    assert concluiu(s) and m.cliques == ["A"]
    assert ordem[0][0] == [] and ordem[1][0] == ["A"]
    assert ordem[1][1] >= round(ordem[0][1], 3)

def test_parar_nao_e_desfeito_e_pedido_seguinte_e_tarefa_nova(montar):
    s, m, c = montar([el("botão", "A", 10, 10)], ['clica "A"', 'pronto "ok"'])
    m.antes = lambda: (s.pausar(), s.usuario_mexeu(), s._estado("agindo", "atrasado"))
    s.instruir("faça a tarefa")
    assert ate(lambda: s.estado == "pausado"); time.sleep(.2)
    s.usuario_mexeu()
    assert s.estado == "pausado" and m.cliques == [] and m.estados[-1] == "pausado"
    s.instruir("que dia é hoje?")
    assert concluiu(s) and s.objetivo == "que dia é hoje?" and "mandou parar" in c.textos[1] and "PEDIDO: que dia" in c.textos[1]


def test_clique_interrompido_nao_perde_o_pedido(montar):
    s, m, c = montar([el("botão", "A", 10, 10), el("botão", "Salvar", 10, 60)], ['clica "A"', 'clica "A"', 'pronto "ok"'])
    s.vigia, s.CALMA = type("V", (), {"humano_t": 0.0})(), .1
    def assume():
        m.antes = lambda: None
        s.vigia.humano_t = time.monotonic(); s.usuario_mexeu()
    m.antes = assume
    s.instruir("clique em A")
    assert concluiu(s) and "PEDIDO: clique em A" in c.textos[0]
    assert "PEDIDO em andamento: clique em A" in c.textos[1] and m.cliques == ["A"]


def test_caixa_nao_recebe_texto(montar):
    s, m, c = montar([el("caixa", "Ativo", 10, 10, marcado=False)], ['digita "Ativo" "Sim"', 'clica "Ativo"\npronto "ok"'])
    s.instruir("ative")
    assert concluiu(s) and m.digitado == "" and "use clica" in c.textos[1]


def test_pausar_e_continuar(montar):
    s, m, c = montar([el("botão", "A", 10, 10)], ['clica "A"', 'clica "A"\npronto "ok"'])
    m.antes = lambda: s.pausar()
    s.instruir("faça a tarefa")
    assert ate(lambda: s.estado == "pausado")
    time.sleep(.3)
    assert m.cliques == [] and len(c.textos) == 1 and s.ativa
    m.antes = lambda: None
    s.continuar()
    assert concluiu(s) and m.cliques == ["A"]


def test_senha_nao_e_digitada(montar):
    s, m, c = montar([el("campo", "Senha", 10, 10, senha=True)], ['digita "Senha" "123"', 'pronto "ok"'])
    s.instruir("entre na conta")
    assert concluiu(s) and m.digitado == "" and "próprio usuário" in c.textos[1]


def test_diferenca():
    a = np.zeros((40, 40, 3), np.uint8); b = a.copy(); b[:20] = 200
    assert diferenca(a, a) == 0 and .4 < diferenca(a, b) < .6 and diferenca(a, None) == 1


class _BarraVigia:
    def __init__(self): self.foco, self.teclas = False, []
    def com_foco(self): return self.foco
    def soltar_foco(self): self.foco = False
    def focar(self): self.foco = True
    def tecla_do_usuario(self, t): self.teclas.append(t)


@pytest.fixture
def vigia(monkeypatch):
    """Vigia recebendo eventos fabricados: nada chega ao Windows."""
    import ctypes
    from rasante import maos as mm
    monkeypatch.setattr(mm, "em_nossa", lambda x, y: x < 0)
    monkeypatch.setattr(mm, "minha_na_frente", lambda: False)
    b, gestos, paradas = _BarraVigia(), [], []
    v = mm.Vigia(lambda: gestos.append(1), lambda: paradas.append(1), b)

    def mouse(x, y, nosso=False, tipo=0x200):
        e = mm._MS(); e.pt.x, e.pt.y, e.dwExtraInfo = x, y, mm.ASSINATURA if nosso else 0
        return v._no_mouse(0, tipo, ctypes.addressof(e))

    def tecla(vk, desce=True, nosso=False):
        e = mm._KB(); e.vkCode, e.scanCode, e.dwExtraInfo = vk, mm.u32.MapVirtualKeyW(vk, 0), mm.ASSINATURA if nosso else 0
        return v._no_teclado(0, 0x100 if desce else 0x101, ctypes.addressof(e))
    v.b, v.gestos, v.paradas, v.mouse, v.tecla = b, gestos, paradas, mouse, tecla
    return v


def test_percebe_o_mouse_do_usuario_no_meio_do_gesto_do_agente(vigia):
    for x in range(100, 200, 10):
        vigia.mouse(x, 50, nosso=True)
    assert not vigia.gestos
    vigia.mouse(191, 50)                        # tremor de 1 px nao conta
    assert not vigia.gestos
    vigia.mouse(200, 50, nosso=True); vigia.mouse(203, 52)
    assert vigia.gestos
    n = len(vigia.gestos)
    vigia.mouse(-5, 0, tipo=0x201)              # clique na propria barra (o X, por exemplo)
    assert len(vigia.gestos) <= n + 1


def test_teclado_vai_para_a_barra_enquanto_voce_escreve(vigia):
    vigia.b.foco = True
    assert [vigia.tecla(ord("A")), vigia.tecla(ord("A"), False), vigia.tecla(8), vigia.tecla(13)] == [1] * 4
    assert [t.lower() for t in vigia.b.teclas] == ["a", "\b", "\r"] and not vigia.gestos
    vigia.tecla(ord("Z"), nosso=True)           # tecla do agente segue para o programa
    assert len(vigia.b.teclas) == 3
    vigia.mouse(500, 500, tipo=0x201)           # clicou em outro programa: o teclado volta para ele
    assert not vigia.b.foco and vigia.gestos
    n = len(vigia.gestos); vigia.tecla(ord("B"))
    assert len(vigia.b.teclas) == 3 and len(vigia.gestos) == n + 1


def test_alt_tab_devolve_o_teclado(vigia):
    vigia.b.foco = True
    vigia.tecla(0xA4)
    assert not vigia.b.foco


def test_esc_duas_vezes_para(vigia):
    vigia.tecla(27)
    assert not vigia.paradas
    vigia.tecla(27)
    assert vigia.paradas == [1]


def test_ajustes_por_pedido(montar, monkeypatch):
    from rasante import barra
    cfg = {}
    monkeypatch.setattr(barra, "ler_config", lambda: cfg)
    monkeypatch.setattr(barra, "gravar_config", lambda **k: cfg.update(k))
    s, m, c = montar([el("botão", "A", 10, 10)], [])
    pedidos = []
    m.cores = lambda f, l: pedidos.append((f, l))
    c.lembrar = c.recomecar = lambda *a: None
    s.instruir("mude o fundo para azul e o texto para branco")
    assert concluiu(s) and pedidos == [("azul", "branco")]
    s.instruir("lembre que meu navegador é o Chrome")
    assert concluiu(s, 2) and cfg["lembrar"] == ["meu navegador é o Chrome"] and not c.textos


def test_cerebro_na_nuvem_age_linha_a_linha_e_respeita_o_limite(monkeypatch):
    import json as js
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from rasante import nuvem
    pedidos = []

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def pedaco(self, b):
            self.wfile.write(b"%x\r\n%s\r\n" % (len(b), b)); self.wfile.flush()

        def log_message(self, *a): pass

        def do_POST(self):
            pedidos.append(js.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
            for t in ("vejo três peças\n", "clica [10, 10, 30, 30]\n", "clica [50, 50, 70, 70]\n"):
                self.pedaco(b"data: " + js.dumps({"choices": [{"delta": {"content": t}}]}).encode() + b"\n\n")
                time.sleep(.15)
            self.pedaco(b'data: {"choices": [], "usage": {"cost": 0.3, "total_tokens": 900, "prompt_tokens": 880}}\n\ndata: [DONE]\n\n'); self.pedaco(b"")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENROUTER_API_KEY", "teste")
    monkeypatch.setenv("RASANTE_LIMITE_USD", "0.5")
    c = nuvem.CerebroNuvem("m/x@Cerebras")
    c.llm.base_url = f"http://127.0.0.1:{srv.server_port}"
    img, vindo, t0 = np.zeros((40, 60, 3), np.uint8), [], time.monotonic()
    for _ in range(2):
        assert c.pensar("TELA", lambda: False, lambda ln: vindo.append((ln, time.monotonic() - t0)), [("Quadro", img)] * 6)
    assert vindo[1][0].startswith("clica") and vindo[2][1] - vindo[1][1] > .08       # age antes de a resposta acabar
    assert pedidos[0]["provider"] == {"data_collection": "deny", "order": ["Cerebras"], "allow_fallbacks": False} and "grammar" not in pedidos[0]
    assert sum(p["type"] == "image_url" for m in pedidos[1]["messages"] if isinstance(m["content"], list) for p in m["content"]) == 2       # limite da Cerebras
    with pytest.raises(Exception, match="Limite"):
        c.pensar("TELA", lambda: False, lambda ln: None)
    srv.shutdown()


def test_nuvem_decide_tarefa_ou_conversa_so_em_pedido_novo():
    import json
    from rasante.nuvem import CerebroNuvem

    class Falso:
        model, provedor, uso, corpos = "m", "", None, []

        def _stream_lines(self, req, parar):
            self.corpos.append(json.loads(json.dumps(req["payload"])))
            txt = "vejo tarefa: achar o jogo\nrola baixo 5\n" if len(self.corpos) == 1 else "vejo conversa\npronto \"Oi!\"\n"
            yield b"data:" + json.dumps({"choices": [{"delta": {"content": txt}}]}).encode()
    llm = Falso()
    c, linhas = CerebroNuvem(cliente=llm), []
    c.tem_nomes = True
    c.pensar("TELA\nPEDIDO: joga isso", lambda: False, linhas.append)
    c.pensar("TELA\n(os textos não mudaram)", lambda: False, linhas.append)
    assert linhas == ["vejo achar o jogo", "rola baixo 5", 'pronto "Oi!"']
    fim = [corpo["messages"][-1]["content"] for corpo in llm.corpos]
    fim = [f if isinstance(f, str) else f[-1]["text"] for f in fim]
    assert "vejo tarefa" in fim[0] and "vejo tarefa" not in fim[1]
    assert "vejo tarefa" not in json.dumps(c.msgs[1:]) and "vejo achar o jogo" in c.msgs[2]["content"] and "PEDIDO: joga isso" in json.dumps(c.msgs[1])


def test_nuvem_aceita_ponto_e_pensamento_solto():
    import json
    from rasante.nuvem import CerebroNuvem

    class Falso:
        model, provedor, uso = "m", "", None

        def _stream_lines(self, req, parar):
            txt = "o jogo começou, vou clicar\nclica [400, 270]\nclica [500, 500, 500, 500]\nclica errado\n"
            yield b"data:" + json.dumps({"choices": [{"delta": {"content": txt}}]}).encode()
    c, linhas = CerebroNuvem(cliente=Falso()), []
    c.pensar("TELA", lambda: False, linhas.append)
    assert linhas == ["vejo o jogo começou, vou clicar", "clica [399, 269, 401, 271]", "clica [499, 499, 501, 501]", "clica errado"]


def test_tela_nova_so_quando_ele_nao_viu(montar):
    import numpy as np
    from types import SimpleNamespace
    from rasante.memoria import Cena, Memoria
    from rasante.sessao import Sessao
    cena = lambda cor, t, ate: Cena(t, ate, None, np.full((10, 10, 3), cor, np.int16), (0, 0, 80, 80))
    mem = Memoria(None)
    s = SimpleNamespace(memoria=mem, _contado=10.0, vistos=[(1, cena(0, 1, 10))])
    mem.cenas.extend([cena(0, 1, 10.5)])
    assert not Sessao._tela_nova(s)
    mem.cenas.extend([cena(200, 11, 11.9), cena(0, 11.9, 13)])      # piscou e voltou enquanto ele pensava
    assert Sessao._tela_nova(s)
    s.vistos.append((2, cena(200, 11, 11.9)))
    assert not Sessao._tela_nova(s)
