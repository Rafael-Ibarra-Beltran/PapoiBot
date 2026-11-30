"""Categoría automática: decide qué categoría poner en Twitch según la escena de OBS y el juego abierto.

Máquina de estados pura (sin red): App le pasa lo que detecta y lo que ve en Twitch, y ella dice
cuándo cambiar. Reglas:
- Una escena de OBS de la lista manda; si no, el juego abierto; si no, la categoría por defecto.
- Un juego cuenta tras enter_s seguidos abierto; al cerrarlo, se vuelve a la de defecto tras exit_s.
  Las escenas cambian al momento.
- Un cambio manual (desde Twitch o !papoi categoria) bloquea el automático hasta que cambie lo detectado.
  Lo mismo con la categoría que hay al arrancar si no hay juego ni escena de la lista: la puso alguien.
  Con un juego o una escena al arrancar, se pone la suya (la que había suele quedar del último stream).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    id: str
    name: str


# Juego detectado que no tiene categoría en Twitch: no se toca la categoría.
HOLD = Category("", "(sin categoría en Twitch)")

_NOTHING = object()


class AutoCategory:
    def __init__(self, default: Category, enter_s: float, exit_s: float, echo_s: float = 90,
                 clock: Callable[[], float] = time.monotonic):
        self.default = default
        self.enter_s, self.exit_s = enter_s, exit_s
        self.echo_s = echo_s  # tras escribir, la lectura periódica de Twitch puede devolver aún la anterior
        self.clock = clock
        self.current: Category | None = None  # lo que hay en Twitch, según lo último que sabemos
        self.game: Category | None = None  # juego ya confirmado (tras la espera)
        self.scene: Category | None = None
        self.locked: Category | None = None  # objetivo detectado cuando se cambió a mano
        self._started = False
        self._pending: object = _NOTHING
        self._since = 0.0
        self._written: tuple[str, float] | None = None

    def target(self) -> Category:
        return self.scene or self.game or self.default

    def observe(self, game: Category | None, scene: Category | None) -> Category | None:
        """Lectura nueva de procesos y escena. Devuelve la categoría que hay que poner ahora, o None."""
        now = self.clock()
        self.scene = scene
        if not self._started:
            self.game = game  # al arrancar el juego ya estaba abierto: sin espera
        elif game == self.game:
            self._pending = _NOTHING
        else:
            if self._pending != game:
                self._pending, self._since = game, now
            if now - self._since >= (self.exit_s if game is None else self.enter_s):
                self.game, self._pending = game, _NOTHING
        target = self.target()
        if not self._started and self.current is not None:
            self._started = True
            idle = self.scene is None and self.game is None
            if idle and self.current.id and self.current.id != target.id:
                self.locked = target  # sin juego, la que había al arrancar la puso alguien: se respeta
        if self.locked is not None:
            if target == self.locked:
                return None
            self.locked = None
        if target is HOLD or self.current is None or self.current.id == target.id:
            return None
        return target

    def twitch(self, cat: Category, *, event: bool = False) -> bool:
        """Categoría vista en Twitch (evento channel.update o lectura periódica). True si es un cambio manual."""
        prev = self.current
        if prev is None:
            self.current = cat
            return False
        if self._written:
            wid, at = self._written
            if cat.id == wid:
                self.current = cat
                return False  # nuestro propio cambio
            if not event and prev.id == wid and self.clock() - at < self.echo_s:
                return False  # lectura atrasada: Twitch aún devuelve la de antes de escribir
        self.current = cat
        if cat.id == prev.id:
            return False
        self._written = None
        if self._started and cat.id != self.target().id:
            self.locked = self.target()
            return True
        self.locked = None  # alguien puso a mano justo lo que tocaba
        return False

    def applied(self, cat: Category) -> None:
        self.current = cat
        self._written = (cat.id, self.clock())

    def manual(self, cat: Category) -> None:
        """!papoi categoria <nombre>: ya aplicada; bloquea hasta que cambie lo detectado."""
        self.applied(cat)
        self.locked = self.target()

    def release(self) -> None:
        """!papoi categoria auto."""
        self.locked = None
