"""Memoria visual: guarda os quadros que passaram enquanto o modelo pensa, para ELE olhar depois.

Aqui nada e interpretado: nenhum objeto, cor ou evento. So se separa um quadro do outro quando a imagem mudou e se
anota quando cada um apareceu e quanto tempo ficou. Quem ve, entende e escolhe e o modelo.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Cena:
    t: float                # quando apareceu
    ate: float              # ultima vez que foi vista assim
    jpg: np.ndarray
    peq: np.ndarray         # miniatura para comparar
    rect: tuple

    def imagem(self):
        return cv2.cvtColor(cv2.imdecode(self.jpg, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)


class Memoria:
    MUDOU = .002            # fracao da janela que precisa mudar para ser outra cena
    PARADA = .15            # s; menos que isso e meio de animacao

    def __init__(self, captura, guardar=80):
        self.captura = captura
        self.trava = threading.Lock()
        self.cenas = deque(maxlen=guardar)
        self._n, self._rect = -1, None
        self._fim = threading.Event()
        self._th = threading.Thread(target=self._laco, name="memoria", daemon=True)

    def iniciar(self):
        self._th.start()

    def parar(self):
        self._fim.set()
        if self._th.is_alive():
            self._th.join(2)

    def _laco(self):
        while not self._fim.is_set():
            with self.captura.novo:
                self.captura.novo.wait(.1)
            q = self.captura.ultimo
            if q is not None:
                try:
                    self.ver(q, self.captura.alvo)
                except Exception as exc:
                    self.captura.erro = f"memória: {exc}"
                    self._fim.wait(.5)

    def ver(self, q, rect):
        with self.trava:
            ult = self.cenas[-1] if self.cenas else None
            if ult and q.n == self._n and rect == self._rect:
                ult.ate = q.t
                return
        img = q.recorte(rect)
        self._n, self._rect = q.n, rect
        if img is None:
            return
        peq = cv2.resize(img, (max(1, img.shape[1] // 8), max(1, img.shape[0] // 8)), interpolation=cv2.INTER_AREA).astype(np.int16)
        nova = Cena(q.t, q.t, None, peq, rect)
        if ult and self.iguais(ult, nova):
            ult.ate = q.t
            return
        nova.jpg = cv2.imencode(".jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])[1]
        with self.trava:
            if ult and ult.ate - ult.t < self.PARADA and q.t - ult.t < self.PARADA:
                self.cenas.pop()            # ficou so um instante no meio de uma transicao
            self.cenas.append(nova)

    def iguais(self, a, b, limite=None):
        return a.rect == b.rect and a.peq.shape == b.peq.shape and (np.abs(a.peq - b.peq).max(2) > 14).mean() < (limite or self.MUDOU)

    def agora(self):
        with self.trava:
            return self.cenas[-1] if self.cenas else None

    def desde(self, t, maximo=3):
        """Amostra a trajetória inteira, em ordem, sem duplicar a cena atual."""
        with self.trava:
            cs = [c for c in self.cenas if c.ate > t and c.ate - c.t >= self.PARADA]
            atual = self.cenas[-1] if self.cenas else None
        cs = [c for c in cs if c is not atual]
        if maximo <= 1 or len(cs) <= maximo:
            return cs[-maximo:] if maximo > 0 else []
        return [cs[round(i*(len(cs)-1)/(maximo-1))] for i in range(maximo)]

    def em(self, segundos):
        """Cena que estava na tela ha `segundos`, ou None."""
        alvo = time.monotonic() - segundos
        with self.trava:
            cs = list(self.cenas)
        return next((c for c in reversed(cs) if c.t <= alvo), cs[0] if cs else None)
