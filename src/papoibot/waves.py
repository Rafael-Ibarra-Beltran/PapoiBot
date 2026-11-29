"""Oleadas: el mismo mensaje desde muchas cuentas en poco tiempo (raids, copypasta).

A partir de la 3.ª cuenta se reutiliza el veredicto del modelo, sin volver a llamarlo.
Así una raid no llena la cola y los mensajes normales siguen revisándose a tiempo.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field

from .classifier import Verdict
from .normalize import normalize


@dataclass
class Wave:
    users: dict[str, float] = field(default_factory=dict)  # user_id → último mensaje (monotonic)
    verdict: Verdict | None = None
    alerted: bool = False


class Waves:
    def __init__(self, window_s: float = 30, min_accounts: int = 3, clock=time.monotonic):
        self.window_s = window_s
        self.min_accounts = min_accounts
        self.clock = clock
        self._w: OrderedDict[str, Wave] = OrderedDict()

    @staticmethod
    def key(text: str) -> str:
        """El texto normalizado: "p3nd3j0" y "pendejo" son la misma oleada."""
        return normalize(text).normalized

    def observe(self, user_id: str, text: str) -> str:
        now = self.clock()
        key = self.key(text)
        w = self._w.get(key) or Wave()
        w.users[user_id] = now
        self._w[key] = w
        self._w.move_to_end(key)
        self._prune(now)
        return key

    def _prune(self, now: float) -> None:
        while self._w:
            key, w = next(iter(self._w.items()))
            if max(w.users.values()) >= now - self.window_s:
                break
            del self._w[key]

    def size(self, key: str) -> int:
        w = self._w.get(key)
        if not w:
            return 0
        since = self.clock() - self.window_s
        return sum(ts >= since for ts in w.users.values())

    def reusable(self, key: str) -> Verdict | None:
        """Veredicto ya calculado para este texto, si es una oleada en curso."""
        w = self._w.get(key)
        if w and w.verdict and self.size(key) >= self.min_accounts:
            return w.verdict
        return None

    def remember(self, key: str, verdict: Verdict) -> None:
        if key in self._w:
            self._w[key].verdict = verdict

    def first_alert(self, key: str) -> bool:
        """True solo la primera vez que se pregunta por una oleada: un aviso por oleada."""
        w = self._w.get(key)
        if not w or w.alerted:
            return False
        w.alerted = True
        return True

    def clear(self) -> None:
        self._w.clear()
