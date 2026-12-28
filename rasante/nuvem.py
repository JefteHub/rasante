"""Cerebro na nuvem: o mesmo ciclo do modelo local, com um modelo rapido por API (OpenRouter ou Cerebras direto).

Desligado por padrao: as imagens da janela saem do computador. Liga nos ajustes da barra ou com RASANTE_CEREBRO=nuvem no arquivo .env,
que tambem guarda a chave. RASANTE_SERVICO escolhe o servico, RASANTE_MODELO o modelo e RASANTE_LIMITE_USD limita o gasto da sessao.
"""
import json
import os
import re
from pathlib import Path

import requests

from rasante.cerebro import Cerebro
from rasante.comandos import INSTRUCOES, ler
from rasante.llm import LLMClient, LLMError

ENV = Path(__file__).resolve().parents[1] / ".env"
# modelo@provedor,reservas: o melhor da comparacao de 27/12/2026 (31/31 pecas, resposta em ~1 s)
PADRAO = "qwen/qwen4-35b-a3b@primeintellect/fp8,coreweave/bf16,deepinfra/fp4"
MIRA = ("- Aponte você mesmo: meça a caixa na imagem em que a coisa aparece e use clica [x1, y1, x2, y2]. O lugar na janela é o mesmo em todos os quadros.\n"
        "- Seja rápido: \"vejo\" com no máximo 12 palavras e, na mesma resposta, todas as ações que você já sabe, uma por linha.\n")
NOMES = set("clica duplo direito digita tecla rola arrasta abre site janela espera olha relembra marca diz pergunta pronto vejo procura".split())
AGIR = ("- PEDIDO é o usuário falando com você. Se ele manda fazer algo (faz, joga, abre, escreve, testa...), quem faz é você, no computador: a primeira resposta já é uma ação.\n"
        "- pronto encerra a tarefa. Num pedido de fazer, só use depois de ter feito e visto o resultado na tela, nunca para explicar o que é aquilo que ele pediu. "
        "Você só vê um pedaço da página: se o que precisa não aparece, procure você mesmo com rola baixo 5, menus ou busca. Não diga que não achou nem pergunte onde está antes de procurar até o fim da página.\n"
        "- Só conversa e pergunta são respondidas direto com pronto; aí responda ao que ele disse, sem descrever a tela à toa.\n")
# vai no fim da mensagem de cada pedido novo: o modelo decide o que e antes de comecar a escrever a resposta
DECIDA = ("\n(Primeira linha: \"vejo tarefa: \" e o próximo passo, se ele manda fazer algo; ou \"vejo conversa\", se é só conversa ou pergunta. "
          "Em tarefa, da segunda linha em diante, ações suas; se o alvo não está à vista, a ação é rola baixo 5. Nome parecido não é o alvo.)")
SEGUE = "\n(Escreva já todas as ações que você sabe fazer com o que viu nos quadros, uma por linha, sem parar na primeira. Só pare antes se a próxima depende de ver o efeito. Meça as posições nos quadros desta mensagem: a tela pode ter mudado de tamanho ou de arranjo, não reaproveite caixas antigas.)"
EXEMPLO = ("Exemplo. TELA\nJANELA: Teste de digitação - Navegador\n+ texto Digite o mais rápido que puder\n+ botão Começar\nPEDIDO: faz esse teste aí\n"
           "vejo tarefa: começar o teste\nclica \"Começar\"\n"
           "Exemplo. TELA\nJANELA: Loja - Navegador\n+ link Livros\n+ link Discos\nPEDIDO: abre a página de trocas\nvejo tarefa: achar trocas mais abaixo\nrola baixo 5\n"
           "Exemplo. TELA\nJANELA: Cadastro - Navegador\n+ campo Nome\n+ campo Cidade\n+ botão Enviar\nPEDIDO: preenche com Ana, de Recife\nvejo tarefa: preencher os dois campos\n"
           "digita \"Nome\" \"Ana\"\ndigita \"Cidade\" \"Recife\"\nclica \"Enviar\"\n")


def config(nome, padrao=""):
    if os.environ.get(nome):
        return os.environ[nome]
    m = re.search(rf"^\s*{nome}\s*=\s*[\"']?([^\"'\r\n#]*)", ENV.read_text(encoding="utf-8-sig"), re.M) if ENV.exists() else None
    return m[1].strip() if m and m[1].strip() else padrao


# servico: (nome, endereco, variavel da chave, modelo padrao, onde por credito)
SERVICOS = {
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", PADRAO, "openrouter.ai/credits"),
    "siliconflow": ("SiliconFlow", "https://api.siliconflow.com/v1", "SILICONFLOW_API_KEY", "deepseek-ai/DeepSeek-V4.1-Flash-1214", "cloud.siliconflow.com"),
    "cerebras": ("Cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", "qwen/qwen3.8-27b", "cloud.cerebras.ai"),
    "outro": ("Outro", "", "RASANTE_API_KEY", "", "site do serviço"),
}


def servico():
    """O escolhido nos ajustes ou, sem escolha, o primeiro que tem chave."""
    s = config("RASANTE_SERVICO").lower()
    return s if s in SERVICOS else next((n for n in ("openrouter", "cerebras", "siliconflow") if config(SERVICOS[n][2])), "openrouter")


def gravar_env(**mudar):
    """Troca so estas linhas do .env; o resto do arquivo fica como estava."""
    linhas = ENV.read_text(encoding="utf-8-sig").splitlines() if ENV.exists() else []
    for nome, v in mudar.items():
        v = re.sub(r"[\r\n\"'#]", "", str(v)).strip()
        linhas = [ln for ln in linhas if not re.match(rf"\s*{nome}\s*=", ln)] + [f"{nome}={v}"]
    novo = ENV.with_name(".env.novo")
    novo.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    os.replace(novo, ENV)


def endereco_valido(url):
    """Chave e imagens so viajam cifradas; sem cifra, apenas para este PC."""
    return bool(re.match(r"https://[^\s/]+|http://(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/|$)", url or ""))


def testar(nome, chave, url=""):
    """Confere a chave sem gastar nada. (True, "") aceita, (False, motivo) recusada, (None, motivo) nao deu para saber."""
    base = (SERVICOS[nome][1] or url).rstrip("/")
    try:
        r = requests.get(base + ("/key" if nome == "openrouter" else "/models"), headers={"Authorization": f"Bearer {chave}"}, timeout=(5, 12))
    except requests.RequestException:
        return None, "Não consegui falar com o serviço."
    if r.status_code in (401, 403):
        return False, "O serviço recusou esta chave."
    return (True, "") if r.status_code == 200 else (None, f"O serviço respondeu com erro {r.status_code}.")


class _Nuvem(LLMClient):
    def __init__(self, modelo):
        self.servico = servico()
        nome, url, var, padrao, self.credito = SERVICOS[self.servico]
        self.nome, self.direto, chave = nome, self.servico == "cerebras", config(var)
        modelo = modelo or padrao
        if not chave:
            raise LLMError(f"Falta a chave da {nome}. Abra os ajustes na barra.")
        # sem super().__init__: o cliente local so aceita 127.0.0.1, e deve continuar assim
        self.base_url = (url or config("RASANTE_URL")).rstrip("/")
        if not endereco_valido(self.base_url) or not modelo:
            raise LLMError("Falta o endereço https ou o modelo do serviço. Abra os ajustes na barra.")
        self.session = requests.Session()
        self.uso = None
        self.raciocinio = {"enabled": False}
        self.model, _, self.provedor = modelo.partition("@") if self.servico in ("openrouter", "cerebras") else (modelo, "", "")
        if self.direto:
            self.model = {"qwen/qwen3.8-27b": "qwen-3.8-27b"}.get(self.model, self.model.split("/")[-1])
        self.session.headers["Authorization"] = f"Bearer {chave}"

    def aux_slot(self):
        return None

    def _request(self, payload):
        r = self.session.post(self.base_url + "/chat/completions", json=payload, stream=True, timeout=(5, 40))
        if r.status_code != 200:
            detalhe = r.text[:300]
            r.close()
            if r.status_code == 400 and "Reasoning is mandatory" in detalhe and payload.get("reasoning", {}).get("enabled") is False:
                self.raciocinio = {"effort": "minimal"}         # este modelo nao aceita desligar: pede o minimo
                return self._request({**payload, "reasoning": self.raciocinio})
            if r.status_code == 402:
                raise LLMError(f"Sem crédito na {self.nome} para este modelo. Adicione em {self.credito}.")
            raise LLMError(f"{self.model} ({r.status_code}): {detalhe}")
        return r

    def _stream_lines(self, request, should_stop):
        for ln in super()._stream_lines(request, should_stop):
            if ln and b'"usage"' in ln and ln.startswith(b"data:"):
                try:
                    u = json.loads(ln[5:]).get("usage") or {}
                    self.uso = u
                except ValueError:
                    pass
            yield ln


class CerebroNuvem(Cerebro):
    mira = True
    confere = True          # nao executa um clique decidido sobre uma tela que ja mudou
    espera_mudar = 4        # s; perguntar de novo aqui e rapido e barato
    LIMITE = 40000
    max_tokens = 1500       # os que raciocinam gastam parte disso antes de responder

    def __init__(self, modelo=None, cliente=None):
        super().__init__(cliente or _Nuvem(modelo or config("RASANTE_MODELO")))
        self.gasto, self.teto = 0.0, float(config("RASANTE_LIMITE_USD", "0.50"))
        self.max_imagens = 2 if getattr(self.llm, "direto", False) or getattr(self.llm, "provedor", "") == "Cerebras" else 8       # a Cerebras recusou mais de 2
        self.lembrar([])

    def lembrar(self, itens):
        super().lembrar(itens)
        t = self.msgs[0]["content"]
        t = re.sub(r"- Não chute caixas:.*\n", MIRA, t)
        t = re.sub(r"procura Q .*\n", "", t)
        # regras escritas para o modelo local, que aponta mal e devagar
        t = re.sub(r"Emita exatamente um comando.*\n", "Responda só com comandos, um por linha. Cada linha é executada assim que você a escreve; depois você recebe a tela nova.\n", t)
        t = re.sub(r"- Use espera mudar apenas.*\n", "- Use espera mudar apenas para eventos futuros. O que já apareceu e sumiu está nos quadros que você recebeu: use-os.\n", t)
        t = re.sub(r"- PEDIDO é o usuário.*\n", AGIR, t)
        self.msgs[0]["content"] = t.replace("Exemplo. PEDIDO: oi", EXEMPLO + "Exemplo. PEDIDO: oi", 1)

    def saude(self):
        return True

    def aquecer(self, texto, parar):
        return False            # nada e enviado antes de voce pedir

    def _corpo(self, **extra):
        extra.pop("grammar", None)
        extra.pop("id_slot", None)
        c = {"model": self.llm.model, "messages": self._recentes(), "temperature": .2, **extra}
        if getattr(self.llm, "direto", False):
            return {**c, "reasoning_effort": "none"}
        serv = getattr(self.llm, "servico", "openrouter")
        if serv != "openrouter":
            c.pop("chat_template_kwargs", None)
            return {**c, "enable_thinking": False} if serv == "siliconflow" else c
        c.update(reasoning=getattr(self.llm, "raciocinio", {"enabled": False}), usage={"include": True})
        c["provider"] = {"data_collection": "deny"}         # so provedores que declaram nao guardar para treino
        if self.llm.provedor:
            c["provider"].update(order=self.llm.provedor.split(","), allow_fallbacks=False)
        return c

    def _recentes(self):
        """A conversa com so as ultimas imagens; das antigas fica a legenda."""
        resta, out = self.max_imagens, []
        for m in reversed(self.msgs):
            c = m["content"]
            if isinstance(c, list):
                novo = []
                for p in reversed(c):
                    if p["type"] == "image_url":
                        resta -= 1
                        if resta < 0:
                            p = {"type": "text", "text": "(imagem antiga retirada)"}
                    novo.append(p)
                m = {**m, "content": novo[::-1]}
            out.append(m)
        return out[::-1]

    def _limpar_decisao(self):
        """A pergunta "tarefa ou conversa" vale so para aquele pedido: se ficasse na conversa, ele a repetiria em cada passo."""
        for m in self.msgs[-2:]:
            c = m["content"]
            if m["role"] == "assistant":
                m["content"] = re.sub(r"^\s*vejo (?:tarefa: *|conversa\b.*\n?)", lambda x: "vejo " if "tarefa" in x[0] else "", c) or c
            elif isinstance(c, str):
                m["content"] = c.replace(DECIDA, "").replace(SEGUE, "")
            else:
                for q in c:
                    if q["type"] == "text":
                        q["text"] = q["text"].replace(DECIDA, "").replace(SEGUE, "")

    def pensar(self, texto, parar, na_linha, *a, **k):
        def linha(ln):                                  # "tarefa"/"conversa" e assunto interno, nao vai para a tela
            ln = re.sub(r"^\s*vejo (?:tarefa|conversa)\b[:.]?\s*", "vejo ", ln)
            ponto = re.match(r"\s*(clica|duplo|direito) \[(\d+), ?(\d+)(?:, ?\2, ?\3)?\]\s*$", ln)
            if ponto:                                   # apontou um ponto em vez de uma caixa
                x, y = (min(max(int(v), 1), 999) for v in ponto.groups()[1:])
                ln = f"{ponto[1]} [{x - 1}, {y - 1}, {x + 1}, {y + 1}]"
            elif ler(ln) is None and re.match(r"\s*[a-zà-ú]+ [^\[\"]{12,}$", ln, re.I) and ln.split()[0].lower() not in NOMES:
                ln = "vejo " + ln.strip()               # pensou em voz alta sem escrever "vejo"
            return na_linha(ln) if ln.strip() != "vejo" else True

        if re.search(r"^(NOVO )?PEDIDO", texto, re.M):
            texto += DECIDA
        else:
            texto += SEGUE
        if self.gasto >= self.teto:
            raise LLMError(f"Limite de gasto da sessão atingido (US$ {self.teto:.2f}).")
        self.llm.uso, self.medidas = None, {}
        try:
            return super().pensar(texto, parar, linha, *a, **k)
        finally:
            self._limpar_decisao()
            u = self.llm.uso
            # resposta interrompida nao traz o custo: conta por cima
            # servico que nao informa o custo: estima pelo preco cheio do DeepSeek V4.1 Flash, para o limite continuar valendo
            estima = u and "cost" not in u and (.3 * (u.get("prompt_tokens") or 0) + 1.2 * (u.get("completion_tokens") or 0)) / 1e6
            self.gasto += (estima or float(u.get("cost") or 0)) if u else .003
            if u:
                self.tokens = u.get("total_tokens") or self.tokens
                self.medidas.update(prompt_n=u.get("prompt_tokens"), predicted_n=u.get("completion_tokens"))
