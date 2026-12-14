"""VIP automático: quien viene seguido a los directos recibe VIP y quien deja de venir pierde el que le dio el bot.

Un directo cuenta para alguien si escribió `mensajes` mensajes o más en él. Se cuenta por directos, no por
días: unas vacaciones del streamer no le cortan la racha a nadie. Un corte de menos de `pausa_max` minutos
sigue siendo el mismo directo, y uno de menos de `duracion_min` no cuenta ni a favor ni en contra.

Solo se guarda quién vino a cada uno de los últimos directos (ni textos ni número de mensajes). El bot solo
quita los VIP que dio él; los que pone el streamer a mano no los toca nunca.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from .chatcmds import render
from .config import VipConfig
from .store import Store, VipSession

log = logging.getLogger(__name__)

API_GAP_S = 1.0  # entre dos altas o bajas seguidas: Twitch permite 10 cada 10 s
AUTO, EXCLUDED = "auto", "excluido"


class VipApi(Protocol):
    async def add_vip(self, user_id: str) -> bool: ...  # False: ya era VIP o es mod
    async def remove_vip(self, user_id: str) -> bool: ...
    async def vip_ids(self) -> set[str]: ...


class VipTracker:
    def __init__(self, cfg: VipConfig, *, store: Store, api: VipApi, say: Callable[[str], None],
                 alert: Callable[[str, str], None], clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 blocked: Callable[[str], bool] = lambda name: False):
        self.cfg = cfg
        self.blocked = blocked  # nombres que nunca se repiten en el chat (nombres_prohibidos)
        self.store = store
        self.api = api
        self.say = say
        self.alert = alert
        self.clock = clock
        self.sleep = sleep
        self.ready = False  # el token del canal tiene los permisos de VIP
        self.session: VipSession | None = None  # directo en curso; None fuera de directo
        self._session_id: int | None = None  # sesión a la que corresponden los datos en memoria
        self._counts: dict[str, int] = {}  # user_id → mensajes en esta sesión, hasta llegar a cfg.mensajes
        self._present: dict[str, str] = {}  # user_id → login de quien ya cuenta como asistente en esta sesión
        self._vip_badge: set[str] = set()  # escribieron con insignia de VIP en esta sesión
        self._checked: set[str] = set()  # ya revisados en esta sesión para darles VIP
        self._no_slots = False  # Twitch no deja dar más VIP: no se insiste hasta la siguiente sesión
        self._never = {login.lower() for login in cfg.excluir}
        self.auto = store.vip_users(AUTO)  # user_id → login de los VIP que dio el bot
        self.excluded = store.vip_users(EXCLUDED)

    @property
    def real(self) -> bool:
        """Da y quita VIP de verdad; si no (modo sombra o sin permiso), solo avisa de lo que haría."""
        return self.cfg.modo == "auto" and self.ready

    def is_auto(self, user_id: str) -> bool:
        return self.cfg.enabled and user_id in self.auto

    # ---------- chat ----------

    def on_message(self, user_id: str, login: str, badges: frozenset[str], privileged: bool) -> None:
        s = self.session
        if not self.cfg.enabled or s is None or privileged or user_id in self.excluded or login.lower() in self._never:
            return
        if "vip" in badges:
            self._vip_badge.add(user_id)
        else:
            self._vip_badge.discard(user_id)
        if user_id in self._present:
            return
        n = self._counts[user_id] = self._counts.get(user_id, 0) + 1
        if n >= self.cfg.mensajes:
            del self._counts[user_id]
            self._present[user_id] = login
            self.store.vip_mark(s.id, user_id, login)

    # ---------- directos ----------

    async def tick(self, stream: tuple[str, float] | None) -> None:
        """Cada minuto, con el directo en curso (id, inicio) o None si no hay. No se llama si Twitch falló:
        un error al preguntar no es un directo terminado."""
        if not self.cfg.enabled:
            return
        now = self.clock()
        await self._close_finished(now, stream)
        if stream is None:
            self.session = None
            return
        stream_id, started = stream
        open_ = self.store.vip_open_sessions()
        if open_:  # el mismo directo, o uno que volvió tras un corte corto
            s = open_[-1]
            self.store.vip_touch(s.id, stream_id, now)
            s.stream_id, s.last_seen = stream_id, now
        else:
            s = self.store.vip_new_session(stream_id, started, now)
        if s.id != self._session_id:
            self._start(s)
        self.session = s
        if now - s.started >= self.cfg.duracion_min * 60:
            await self._grant_due(now)

    def _start(self, s: VipSession) -> None:
        self._session_id = s.id
        self._counts.clear()
        self._vip_badge.clear()
        self._checked.clear()
        self._no_slots = False
        self._present = self.store.vip_session_users(s.id)  # tras reiniciar el bot a mitad de directo

    async def _close_finished(self, now: float, stream: tuple[str, float] | None) -> None:
        """Cierra los directos que terminaron hace más de pausa_max (también los de antes de apagar el bot)."""
        c = self.cfg
        due = [s for s in self.store.vip_open_sessions()
               if now - s.last_seen > c.pausa_max * 60 and (stream is None or stream[0] != s.stream_id)]
        if not due:
            return
        counted = False
        for s in due:
            if s.id == self._session_id:
                self._session_id = None  # lo que hay en memoria era de este directo
            if s.last_seen - s.started < c.duracion_min * 60:
                self.store.vip_drop_session(s.id)
            else:
                self.store.vip_close(s.id)
                counted = True
        self.store.vip_keep_sessions(max(c.dar_de, c.quitar_de))
        if counted:
            await self._review()

    # ---------- dar VIP ----------

    async def _grant_due(self, now: float) -> None:
        c = self.cfg
        for user_id, login in list(self._present.items()):
            if user_id in self._checked:
                continue
            self._checked.add(user_id)
            if user_id in self._vip_badge or user_id in self.auto or user_id in self.excluded:
                continue
            n, _ = self.store.vip_attendance(user_id, c.dar_de)
            if n < c.dar_con:
                continue
            why = f"vino a {n} de los últimos {c.dar_de} directos"
            if self.store.strikes_since(user_id, now - c.sin_strikes_dias * 86400):
                self.alert("info", f"@{login} {why}, pero no recibe VIP: tiene strikes recientes")
                continue
            if not self.real:
                self.alert("sombra", f"(VIP en prueba) daría VIP a @{login}: {why}")
                continue
            if self._no_slots:
                continue
            try:
                added = await self.api.add_vip(user_id)
            except ValueError as e:  # 409 sin huecos de VIP, 425 sin los requisitos de comunidad
                self._no_slots = True
                self.alert("error", f"no pude dar VIP a @{login}: {e}. No lo vuelvo a intentar en este directo")
                continue
            except Exception as e:
                self.alert("error", f"no pude dar VIP a @{login}: {e!r}")
                continue
            if not added:  # ya era VIP (puesto a mano) o es mod: no es un VIP del bot
                continue
            self._set(user_id, login, AUTO)
            self.alert("info", f"VIP para @{login}: {why}")
            if c.anuncio and not self.blocked(login):  # el VIP se da igual; solo se calla el anuncio
                self.say(render(c.anuncio, user=login, n=n, de=c.dar_de))
            await self.sleep(API_GAP_S)

    # ---------- quitar VIP ----------

    async def _review(self) -> None:
        """Al cerrar un directo: quita el VIP del bot a quien dejó de venir y detecta los que se quitaron a mano."""
        if not self.auto:
            return
        current = None
        if self.real:
            try:
                current = await self.api.vip_ids()
            except Exception as e:
                self.alert("error", f"no pude leer la lista de VIP de Twitch: {e!r}. Reviso los VIP automáticos "
                                    "al cerrar el siguiente directo")
                return
        for user_id, login in list(self.auto.items()):
            if current is not None and user_id not in current:
                self._set(user_id, login, EXCLUDED)
                self.alert("aviso", f"@{login} ya no es VIP (se lo quitaron a mano): no se lo vuelvo a dar. "
                                    f"Para deshacerlo: !papoi vip incluir {login}")
                continue
            n, total = self.store.vip_attendance(user_id, self.cfg.quitar_de)
            if n > self.cfg.quitar_con:
                continue
            why = f"vino a {n} de los últimos {total} directos"
            if not self.real:
                self.alert("sombra", f"(VIP en prueba) le quitaría el VIP a @{login}: {why}")
                continue
            if await self._remove(user_id, login, why):
                self._unset(user_id)
                await self.sleep(API_GAP_S)

    async def on_strike(self, user_id: str, login: str) -> None:
        """Un strike real le quita el VIP que le dio el bot."""
        if not self.is_auto(user_id):
            return
        if not self.real:
            self.alert("sombra", f"(VIP en prueba) le quitaría el VIP a @{login}: se ganó un strike")
            return
        if await self._remove(user_id, login, "se ganó un strike"):
            self._unset(user_id)

    async def _remove(self, user_id: str, login: str, why: str) -> bool:
        try:
            await self.api.remove_vip(user_id)  # False si ya no era VIP: da igual, deja de ser del bot
        except Exception as e:
            self.alert("error", f"no pude quitarle el VIP a @{login}: {e!r}")
            return False
        self.alert("info", f"le quité el VIP a @{login}: {why}")
        return True

    # ---------- comandos de mods ----------

    async def summary(self) -> str:
        c = self.cfg
        if not c.enabled:
            return "el VIP automático está desactivado ([vip] en config.toml)"
        mode = ("de verdad" if self.real else
                "en prueba (falta permiso: ejecuta papoibot auth-canal)" if c.modo == "auto" else "en prueba")
        regulars = [(uid, login) for uid, login in self.store.vip_regulars(c.dar_con, c.dar_de)
                    if uid not in self.auto and uid not in self.excluded]
        if self.real and regulars:
            try:
                vips = await self.api.vip_ids()
                regulars = [(uid, login) for uid, login in regulars if uid not in vips]
            except Exception as e:
                log.info("lista de VIP para !papoi vip: %r", e)
        names = ", ".join(f"@{login}" for _, login in regulars[:10]) or "nadie"
        return (f"VIP automático {mode}: {len(self.auto)} dados por el bot, {self.store.vip_session_count()} "
                f"directos registrados (VIP con {c.dar_con} de {c.dar_de}). Cumplen ahora: {names}")

    def describe(self, user_id: str, login: str) -> str:
        c = self.cfg
        n, total = self.store.vip_attendance(user_id, c.dar_de)
        base = f"@{login} vino a {n} de los últimos {total} directos (VIP con {c.dar_con} de {c.dar_de})"
        status = {AUTO: "tiene VIP del bot", EXCLUDED: "excluido del VIP automático"}.get(self.store.vip_status(user_id))
        return f"{base}; {status}" if status else base

    async def exclude(self, user_id: str, login: str) -> str:
        """Nunca recibe VIP automático y no se registra su asistencia. Si tenía VIP del bot, se le quita."""
        extra = await self._drop_auto(user_id, login, "excluido por un mod")
        self.store.vip_forget_attendance(user_id)
        self._forget_now(user_id)
        self._set(user_id, login, EXCLUDED)
        return f"@{login} excluido: no recibe VIP automático ni se registra su asistencia{extra}"

    def include(self, user_id: str, login: str) -> str:
        if user_id not in self.excluded:
            return f"@{login} no estaba excluido"
        self._unset(user_id)
        return f"@{login} vuelve a poder recibir VIP automático"

    async def forget(self, user_id: str, login: str) -> str:
        """Borra todo lo que el bot guarda de esa persona para el VIP (a petición suya)."""
        extra = await self._drop_auto(user_id, login, "pidió borrar sus datos")
        self.store.vip_forget_attendance(user_id)
        self._forget_now(user_id)
        self._unset(user_id)
        return f"borré los datos de asistencia de @{login}{extra}"

    async def _drop_auto(self, user_id: str, login: str, why: str) -> str:
        if user_id not in self.auto:
            return ""
        if self.real and await self._remove(user_id, login, why):
            return " y le quité el VIP que le dio el bot"
        return "; sigue siendo VIP: quítaselo a mano si hace falta"

    def _forget_now(self, user_id: str) -> None:
        self._counts.pop(user_id, None)
        self._present.pop(user_id, None)
        self._vip_badge.discard(user_id)
        self._checked.discard(user_id)

    def _set(self, user_id: str, login: str, status: str) -> None:
        self.store.vip_set(user_id, login, status, now=self.clock())
        self.auto.pop(user_id, None)
        self.excluded.pop(user_id, None)
        (self.auto if status == AUTO else self.excluded)[user_id] = login

    def _unset(self, user_id: str) -> None:
        self.store.vip_unset(user_id)
        self.auto.pop(user_id, None)
        self.excluded.pop(user_id, None)
