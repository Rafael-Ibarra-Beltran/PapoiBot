"""Tiempos por etapa de cada mensaje, para saber dónde se va la latencia."""

from __future__ import annotations

import math
import statistics
from collections import deque

# twitch: Twitch envía el aviso → el bot lo recibe (depende del reloj del PC, sincronízalo con NTP)
# bucle: hilo de EventSub → bucle principal · cola: espera hasta que un worker lo toma
# modelo: clasificación · decision: recepción → decisión · borrado: DELETE en Twitch
# total: Twitch envía el aviso → mensaje borrado (lo que tarda en desaparecer del chat)
STAGES = ("twitch", "bucle", "cola", "modelo", "decision", "borrado", "total")


def p95(xs) -> float:
    """Percentil 95 por rango más cercano: con pocas muestras da la mayor, nunca la menor."""
    xs = sorted(xs)
    return xs[max(0, math.ceil(0.95 * len(xs)) - 1)] if xs else 0.0


def p50(xs) -> float:
    return statistics.median(xs) if xs else 0.0


class Metrics:
    def __init__(self, maxlen: int = 1000):
        self._d: dict[str, deque[float]] = {s: deque(maxlen=maxlen) for s in STAGES}

    def add(self, stage: str, ms: float | None) -> None:
        if ms is not None:
            self._d[stage].append(ms)

    def p50(self, stage: str) -> float:
        return p50(self._d[stage])

    def p95(self, stage: str) -> float:
        return p95(self._d[stage])

    def count(self, stage: str) -> int:
        return len(self._d[stage])

    def line(self) -> str:
        """p50/p95 de cada etapa con datos, para la terminal y Discord."""
        parts = [f"{s} {self.p50(s):.0f}/{self.p95(s):.0f}" for s in STAGES if self._d[s]]
        return "tiempos p50/p95 (ms): " + (" · ".join(parts) if parts else "sin datos todavía")
