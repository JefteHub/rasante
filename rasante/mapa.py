"""O que o modelo 've': a janela como texto numerado, e depois so o que mudou.

Nesta GPU, ler a tela como imagem custa mais de 10 s; ler um diff de texto custa ~1,5 s. Por isso cada
elemento ganha um numero ESTAVEL (o mesmo botao mantem o numero entre leituras) e a conversa so cresce.
Modulo puro: nao toca no Windows.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

EDITAVEIS = {"campo", "documento", "combo"}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^\w+×÷=/@.#%-]+", " ", s).split())


@dataclass
class Elemento:
    tipo: str
    nome: str
    x0: int
    y0: int
    x1: int
    y1: int
    valor: str = ""
    foco: bool = False
    ativo: bool = True
    senha: bool = False
    marcado: bool | None = None
    id: int = 0

    @property
    def centro(self):
        return (self.x0 + self.x1) // 2, (self.y0 + self.y1) // 2

    def linha(self):
        s = f"{self.tipo} {self.nome}".rstrip()
        if self.senha:
            s += " (senha)"
        elif self.valor and self.valor != self.nome:
            s += f' = "{self.valor}"'
        if self.marcado is not None:
            s += " [x]" if self.marcado else " [ ]"
        return s + (" (foco)" if self.foco else "") + ("" if self.ativo else " (inativo)")


@dataclass
class Mapa:
    titulo: str = ""
    hwnd: int = 0
    rect: tuple = (0, 0, 0, 0)
    elementos: list = field(default_factory=list)
    outras: list = field(default_factory=list)     # titulos das outras janelas
    quadro: object = None                          # Quadro usado como referencia (imagem + horario)
    t: float = 0.0

    def por_id(self, i):
        return next((e for e in self.elementos if e.id == i), None)

    @property
    def focado(self):
        return next((e for e in self.elementos if e.foco), None)


def ordem_leitura(els):
    """Linhas de cima para baixo; dentro da linha, da esquerda para a direita."""
    linhas = []
    for e in sorted(els, key=lambda e: (e.y0 + e.y1, e.x0)):
        cy = (e.y0 + e.y1) / 2
        if linhas and abs(linhas[-1][0] - cy) <= 10:
            linhas[-1][1].append(e)
        else:
            linhas.append((cy, [e]))
    return [e for _, ln in linhas for e in sorted(ln, key=lambda e: e.x0)]


class Numerador:
    """Da a cada elemento um numero que sobrevive entre leituras (nunca reaproveita numeros)."""

    def __init__(self):
        self.prox = 1
        self.vistos = {}     # (hwnd, tipo, nome) -> [Elemento]

    def numerar(self, mapa):
        usados, novos = set(), {}
        for e in mapa.elementos:
            chave = (mapa.hwnd, e.tipo, norm(e.nome))
            cands = [v for v in self.vistos.get(chave, []) if v.id not in usados]
            if cands:
                v = min(cands, key=lambda v: abs(v.x0 - e.x0) + abs(v.y0 - e.y0))
                if chave[2] or abs(v.x0 - e.x0) + abs(v.y0 - e.y0) < 60:     # sem nome: so se estiver no mesmo lugar
                    e.id = v.id
            if not e.id:
                e.id, self.prox = self.prox, self.prox + 1
            usados.add(e.id)
            novos.setdefault(chave, []).append(e)
        # janelas que sairam de vista guardam seus numeros; a atual e substituida
        self.vistos = {k: v for k, v in self.vistos.items() if k[0] != mapa.hwnd}
        self.vistos.update(novos)
        return mapa


def descrever(m):
    linhas = [f"JANELA: {m.titulo[:90] or '(sem título)'}"]
    if m.outras:
        linhas.append("OUTRAS JANELAS: " + " | ".join(t[:40] for t in m.outras[:8]))
    return "\n".join(linhas + [e.linha() for e in m.elementos])


def mudancas(a, b, limite=45):
    """Texto com o que mudou de `a` para `b`. Janela diferente ou mudanca grande = descricao inteira."""
    if a is None or a.hwnd != b.hwnd:
        return descrever(b)
    antes, depois = {e.id: e for e in a.elementos}, {e.id: e for e in b.elementos}
    mais = [e for e in b.elementos if e.id not in antes]
    sumiu = [i for i in antes if i not in depois]
    mudou = [e for e in b.elementos if e.id in antes and antes[e.id].linha() != e.linha()]
    if len(mais) + len(mudou) > limite or (depois and len(mais) > .7 * len(depois) and len(mais) > 12):
        return descrever(b)
    out = [f"JANELA: {b.titulo[:90]}"] if a.titulo != b.titulo else []
    out += ["+ " + e.linha() for e in mais] + ["~ " + e.linha() for e in mudou]
    if sumiu:
        out += ["- " + antes[i].linha() for i in sumiu]
    return "\n".join(out) or "(os textos não mudaram)"


def achar(m, alvo, editavel=False):
    """Elemento pelo nome dito pelo usuario. So devolve quando nao ha duvida: exato unico ou trecho unico."""
    q = norm(alvo)
    if not q:
        return None
    els = [e for e in m.elementos if e.ativo and (not editavel or e.tipo in EDITAVEIS)]
    clicaveis = [e for e in els if e.tipo != "texto"]
    for grupo in (clicaveis, els):
        for teste in (lambda n: n == q, lambda n: re.search(rf"(^|\W){re.escape(q)}(\W|$)", n)):
            c = [e for e in grupo if teste(norm(e.nome))]
            if len(c) == 1:
                return c[0]
            if c:
                return None
    return None
