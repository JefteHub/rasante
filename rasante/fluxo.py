"""Percepção incremental local. Não classifica objetos nem seleciona ações."""
from collections import OrderedDict

import cv2
import numpy as np


def regiao_mudou(antes, atual):
    """Subdivide áreas esparsas. Retorna a união das folhas ativas em 0..1000."""
    if antes.rect != atual.rect or antes.peq.shape != atual.peq.shape:
        return None
    mask = np.max(cv2.absdiff(antes.peq, atual.peq), axis=2) > 14
    h, w = mask.shape
    if not mask.any() or mask.mean() > .32:
        return None
    integral = cv2.integral(mask.astype(np.uint8))
    folhas = []

    def visitar(x, y, u, v, nivel):
        n = integral[v,u] - integral[y,u] - integral[v,x] + integral[y,x]
        if not n:
            return
        if nivel == 4 or min(u-x, v-y) < 6 or n > .8*(u-x)*(v-y):
            folhas.append((x, y, u, v))
            return
        a, b = (x+u)//2, (y+v)//2
        for l, r in ((x,a), (a,u)):
            for t, d in ((y,b), (b,v)):
                visitar(l,t,r,d,nivel+1)

    visitar(0,0,w,h,0)
    # Conservar vizinhança para interpretar menus, texto e ícones.
    x = max(0, min(f[0] for f in folhas)*1000//w-40)
    y = max(0, min(f[1] for f in folhas)*1000//h-50)
    u = min(1000, (max(f[2] for f in folhas)*1000+w-1)//w+40)
    v = min(1000, (max(f[3] for f in folhas)*1000+h-1)//h+50)
    return (x,y,u,v) if (u-x)*(v-y) < 420000 else None


class Fluxo:
    """Cache limitado de vistas e resultados do modelo para quadros imutáveis."""
    def __init__(self):
        self.limpar()

    def limpar(self):
        self.vistas = OrderedDict()
        self.localizacoes = OrderedDict()
        self.base = None
        self.parciais = 0

    @staticmethod
    def guardar(cache, chave, valor, limite=12):
        cache[chave] = valor
        cache.move_to_end(chave)
        while len(cache) > limite:
            cache.popitem(last=False)
        return valor

    def vista(self, numero, cena, area, reduzir):
        chave = (numero, area)
        if chave not in self.vistas:
            self.guardar(self.vistas, chave, reduzir(cena.imagem(), area))
        return self.vistas[chave]

    def observar(self, numero, cena, legenda, atual, reduzir, area):
        # Referência absoluta à última imagem completa realmente enviada.
        if not atual:
            return legenda + ":", self.vista(numero,cena,min(area,80000),reduzir)
        if self.base and self.parciais < 3:
            n, anterior = self.base
            r = regiao_mudou(anterior, cena)
            if r:
                img = cena.imagem()
                h, w = img.shape[:2]
                x,y,u,v = r
                recorte = img[y*h//1000:(v*h+999)//1000,x*w//1000:(u*w+999)//1000]
                self.parciais += 1
                return (f"{legenda}, mudança desde {n} na área {list(r)} da janela. "
                        f"Recorte, quadro completo via olha {numero}:",
                        reduzir(recorte, min(area, 74000)))
        self.base = numero, cena
        self.parciais = 0
        return legenda + ":", self.vista(numero,cena,area,reduzir)
