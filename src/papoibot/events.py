"""Agradecimientos en el chat: follows, raids, subs, regalos y bits."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass

from .chatcmds import join_names, plural, render
from .config import EventsConfig
from .normalize import normalize
from .store import Store

log = logging.getLogger(__name__)

WAVE_ALERT_S = 300  # durante un ataque de follow-bots se avisa a los mods como mucho una vez cada 5 min


@dataclass(frozen=True)
class ChatEvent:
    """Aviso de Twitch en el chat (channel.chat.notification) que el bot agradece."""

    kind: str  # sub | resub | regalo | regalo_masivo | raid
    user: str  # nombre de quien lo hizo ("Anónimo" si no se sabe)
    user_id: str = ""
    login: str = ""
    months: int = 0  # resub: meses acumulados
    count: int = 0  # regalo_masivo: subs regaladas
    recipient: str = ""  # regalo: quién la recibe
    viewers: int = 0  # raid: espectadores que llegan


def _squash(text: str) -> str:
    return normalize(text).normalized.replace(" ", "")


class Thanks:
    def __init__(self, cfg: EventsConfig, *, store: Store, say: Callable[[str], None], is_live: Callable[[], bool],
                 alert: Callable[[str], None], shoutout: Callable[[str], Awaitable[None]],
                 spawn: Callable[[Coroutine], None], clock: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self.store = store
        self.say = say
        self.is_live = is_live
        self.alert = alert
        self.shoutout = shoutout
        self.spawn = spawn
        self.clock = clock
        self._last_wave_alert = float("-inf")
        self._follows: list[tuple[str, str, str]] = []  # (user_id, login, nombre) de la ventana en curso

    def _active(self) -> bool:
        return self.cfg.enabled and (self.is_live() or not self.cfg.solo_en_directo)

    def blocked(self, name: str) -> bool:
        """El nombre contiene algo de nombres_prohibidos (sin acentos, leet ni separadores)."""
        n = _squash(name)
        return any(w and w in n for w in map(_squash, self.cfg.nombres_prohibidos))

    # ---------- follows ----------

    def on_follow(self, user_id: str, login: str, name: str) -> None:
        if not self._active() or not self.cfg.follow:
            return
        if self.store.follow_thanked(user_id) or any(f[0] == user_id for f in self._follows):
            return  # dejar de seguir y volver a seguir no se agradece otra vez
        first = not self._follows
        self._follows.append((user_id, login, name))
        if first:
            self.spawn(self._flush_later())

    async def _flush_later(self) -> None:
        await asyncio.sleep(self.cfg.follow_ventana_s)
        self.flush_follows()

    def flush_follows(self) -> None:
        batch, self._follows = self._follows, []
        if not batch:
            return
        if len(batch) > self.cfg.follow_oleada:
            if self.clock() - self._last_wave_alert < WAVE_ALERT_S:
                return
            self._last_wave_alert = self.clock()
            self.alert(f"posible oleada de follow-bots: {len(batch)} follows en {self.cfg.follow_ventana_s:g} s "
                       f"(p. ej. {', '.join(login for _, login, _ in batch[:5])}); no los agradezco")
            return
        for user_id, login, _ in batch:
            self.store.mark_follow_thanked(user_id, login)
        names = [name for _, _, name in batch if not self.blocked(name)]
        if names:
            self.say(render(self.cfg.follow, users=join_names(names, self.cfg.follow_max_nombres)))

    # ---------- subs, regalos y raids ----------

    async def on_event(self, ev: ChatEvent) -> None:
        if not self._active():
            return
        c = self.cfg
        template = {"sub": c.sub, "resub": c.resub, "regalo": c.regalo, "regalo_masivo": c.regalo_masivo,
                    "raid": c.raid}.get(ev.kind, "")
        if template and not self.blocked(ev.user) and not (ev.recipient and self.blocked(ev.recipient)):
            self.say(render(template, user=ev.user, login=ev.login, months=ev.months, count=ev.count,
                            subs=plural(ev.count, "sub", "subs"), recipient=ev.recipient, viewers=ev.viewers))
        if ev.kind == "raid" and c.raid_shoutout and ev.user_id:
            try:
                await self.shoutout(ev.user_id)
            except Exception as e:  # Twitch exige directo y limita: 1 cada 2 min, el mismo canal 1 por hora
                log.warning("no se pudo dar shoutout a %s: %r", ev.login, e)

    # ---------- bits ----------

    def on_bits(self, name: str, bits: int) -> None:
        if self._active() and self.cfg.bits and bits >= self.cfg.bits_minimo and not self.blocked(name):
            self.say(render(self.cfg.bits, user=name, bits=bits))
