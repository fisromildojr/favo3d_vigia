"""Tempo restante de uma impressão, estimado pela velocidade do progresso que o Vigia vê.

Nenhuma impressora informa o tempo restante pelo canal que usamos, e depois de reiniciar o Vigia não
se sabe quando a impressão começou. Então o ``Eta`` mede o avanço do progresso ao longo do tempo em que
a impressora esteve imprimindo (pausa não conta), a partir da primeira **mudança** de progresso que ele
viu: é o instante mais preciso (a AD5X dá % inteiro) e, no começo, deixa o aquecimento de fora.
"""
from __future__ import annotations

from app.printer import base

MIN_STEP = 1.0       # pontos percentuais de avanço antes de estimar
MIN_SECONDS = 120.0  # segundos de impressão antes de estimar
MAX_GAP = 300.0      # sem consulta por mais que isso: recomeça a medir


class Eta:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._clock = 0.0                      # segundos imprimindo, sem pausas
        self._last_t: float | None = None      # hora da última atualização
        self._printing = False                 # estado na última atualização
        self._progress: float | None = None    # último progresso visto
        self._anchor: tuple[float, float] | None = None  # (relógio, progresso) na 1ª mudança
        self._change: tuple[float, float] | None = None  # (relógio, progresso) na última mudança

    def update(self, now: float, state: str, progress: float | None) -> None:
        if state not in (base.PRINTING, base.PAUSED) or progress is None:
            self.reset()
            return
        if self._progress is not None and progress < self._progress - 0.5:
            self.reset()  # o progresso voltou: é outra impressão
        if self._last_t is not None:
            gap = now - self._last_t
            if gap > MAX_GAP:
                # Não se sabe o que houve no meio (Vigia parado, impressora fora): mede de novo.
                self._anchor = self._change = None
            elif self._printing:
                self._clock += max(0.0, gap)
        self._last_t, self._printing = now, state == base.PRINTING
        if self._progress is not None and progress > self._progress:
            point = (self._clock, progress)
            if self._anchor is None:
                self._anchor = point
            self._change = point
        self._progress = progress

    def remaining(self, now: float) -> float | None:
        """Segundos que faltam, ou ``None`` enquanto não há medida suficiente."""
        if not self._anchor or not self._change:
            return None
        spent = self._change[0] - self._anchor[0]
        advanced = self._change[1] - self._anchor[1]
        if advanced < MIN_STEP or spent < MIN_SECONDS:
            return None
        rate = advanced / spent  # pontos percentuais por segundo de impressão
        since = self._clock - self._change[0]
        if self._printing and self._last_t is not None:
            since += max(0.0, now - self._last_t)
        return max(0.0, (100.0 - self._change[1]) / rate - since)

    def snapshot(self, now: float) -> dict:
        left = self.remaining(now)
        return {
            "remaining": round(left) if left is not None else None,
            "finish_at": round(now + left) if left is not None and self._printing else None,
            "calculating": left is None and self._progress is not None,
        }
