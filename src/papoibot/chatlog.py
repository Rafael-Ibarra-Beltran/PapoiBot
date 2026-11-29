"""Registro local del chat: una línea JSON por mensaje y por veredicto, un archivo por día.

Sirve para etiquetar casos reales (scripts/etiquetar.py) y encontrar lo que el bot deja pasar.
Se queda en logs/ (fuera de git) y se borra a los retention_days.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)


class ChatLog:
    def __init__(self, directory: Path, retention_days: int, clock: Callable[[], float] = time.time):
        self.dir = Path(directory)
        self.retention_days = retention_days
        self.clock = clock
        self._day = ""
        self._f = None
        self._failed = False

    def write(self, record: dict) -> None:
        now = self.clock()
        try:
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            if day != self._day:
                self.close()
                self.dir.mkdir(parents=True, exist_ok=True)
                self._f = (self.dir / f"{day}.jsonl").open("a", encoding="utf-8", buffering=1)
                self._day = day
            self._f.write(json.dumps({"ts": round(now, 3), **record}, ensure_ascii=False) + "\n")
            self._failed = False
        except OSError as e:  # el registro nunca debe tumbar la moderación
            if not self._failed:
                log.warning("no se pudo escribir el registro del chat: %s", e)
            self._failed = True

    def purge(self) -> int:
        """Borra los días más viejos que retention_days."""
        if not self.dir.exists():
            return 0
        cutoff = time.strftime("%Y-%m-%d", time.localtime(self.clock() - self.retention_days * 86400))
        removed = 0
        for f in self.dir.glob("????-??-??.jsonl"):
            if f.stem < cutoff:
                f.unlink(missing_ok=True)
                removed += 1
        return removed

    def close(self) -> None:
        if self._f:
            self._f.close()
            self._f = None
            self._day = ""
