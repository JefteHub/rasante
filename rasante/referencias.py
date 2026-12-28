"""Letras sobre regiões da imagem. A seleção semântica cabe ao modelo."""
import string

import cv2
import numpy as np


def atributos(rgb, caixas):
    """Metadados visuais de áreas uniformes, sem consultar a tarefa ou filtrar alvos."""
    h, w = rgb.shape[:2]
    grupos = {}
    for letra, (x,y,u,v) in caixas.items():
        a, b = (u-x)//4, (v-y)//4
        centro = rgb[(y+b)*h//1000:(v-b)*h//1000, (x+a)*w//1000:(u-a)*w//1000]
        if not centro.size or centro.std(axis=(0,1)).max() > 5:
            continue
        cor = tuple(int(round(c)) for c in centro.mean(axis=(0,1)))
        grupos.setdefault(cor, []).append(letra)
    if not 2 <= len(grupos) <= 8 or sum(map(len, grupos.values())) != len(caixas) or len(caixas) < 5:
        return {}
    return {str(i): (cor, letras) for i,(cor,letras) in enumerate(grupos.items(),1)}


def referencias(rgb, area=210000):
    h, w = rgb.shape[:2]
    bordas = np.zeros((h, w), np.uint8)
    for canal in cv2.split(rgb):
        bordas |= cv2.Canny(canal, 30, 75)
    contornos, _ = cv2.findContours(bordas, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regioes = []
    for c in contornos:
        x, y, a, b = cv2.boundingRect(c)
        if min(a, b) >= 20 and a*b < w*h*.4 and cv2.contourArea(c) > .35*a*b:
            regioes.append((x, y, a, b))
    if not 3 <= len(regioes) <= 26:
        return None
    regioes.sort(key=lambda r: (r[1], r[0]))
    l = max(0, min(x for x,y,a,b in regioes)-10)
    t = max(0, min(y for x,y,a,b in regioes)-10)
    r = min(w, max(x+a for x,y,a,b in regioes)+10)
    d = min(h, max(y+b for x,y,a,b in regioes)+10)
    k = min(4, (area/((r-l)*(d-t)))**.5)
    if min(min(a,b) for x,y,a,b in regioes)*k < 38:
        return None
    img = cv2.resize(rgb[t:d,l:r], None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR)
    caixas = {}
    for letra, (x,y,a,b) in zip(string.ascii_uppercase, regioes):
        caixas[letra] = (round(x*1000/w), round(y*1000/h), round((x+a)*1000/w), round((y+b)*1000/h))
        fonte = cv2.FONT_HERSHEY_SIMPLEX
        (tw,th), _ = cv2.getTextSize(letra, fonte, .85, 2)
        pos = (round((x+a/2-l)*k-tw/2), round((y+b/2-t)*k+th/2))
        # Preserve o conteúdo de ícones e botões com texto.
        if bordas[y+b//5:y+4*b//5, x+a//5:x+4*a//5].any():
            pos = (round((x-l)*k)+3, round((y-t)*k)+th+3)
        for cor, esp in [((255,255,255),5), ((0,0,0),2)]:
            cv2.putText(img, letra, pos, fonte, .85, cor, esp, cv2.LINE_AA)
    return img, caixas


