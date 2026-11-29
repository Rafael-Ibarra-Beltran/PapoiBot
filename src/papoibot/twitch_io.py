"""Conexión con Twitch: leer el chat por EventSub y moderar por Helix."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
import re
from datetime import UTC, datetime
from pathlib import Path, PurePath

from twitchAPI.eventsub.websocket import EventSubWebsocket
from twitchAPI.helper import first
from twitchAPI.oauth import UserAuthenticationStorageHelper
from twitchAPI.object.eventsub import ChannelChatMessageEvent
from twitchAPI.twitch import Twitch
from twitchAPI.type import AuthScope, AutoModAction

from .classifier import ChatLine
from .config import TwitchConfig
from .context import ChatMsg

log = logging.getLogger(__name__)

# Se piden a la cuenta del bot (debe ser moderadora del canal).
SCOPES = [
    AuthScope.USER_READ_CHAT,  # EventSub channel.chat.message
    AuthScope.MODERATOR_MANAGE_CHAT_MESSAGES,  # DELETE /moderation/chat
    AuthScope.MODERATOR_MANAGE_BANNED_USERS,  # timeouts y quitar timeouts
    AuthScope.USER_WRITE_CHAT,  # POST /chat/messages: respuestas y avisos en el chat
    AuthScope.MODERATOR_MANAGE_AUTOMOD,  # EventSub automod.message.hold y aprobar/rechazar lo retenido
]


def text_without_emotes(message) -> str:
    """Texto del mensaje sin los emotes de Twitch: su código (p. ej. "sinsonyaEVIL") confunde al modelo.
    Los emotes de 7TV, BTTV o FFZ no los marca Twitch y llegan como texto normal."""
    if not message.fragments:
        return message.text
    return " ".join("".join(f.text for f in message.fragments if f.type != "emote").split())


def sent_at(event) -> float | None:
    """Epoch en que Twitch envió el aviso (metadata.message_timestamp, en UTC)."""
    meta = getattr(event, "metadata", None)
    ts = getattr(meta, "message_timestamp", None)
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.timestamp()


def to_chat_msg(event: ChannelChatMessageEvent) -> ChatMsg:
    e = event.event
    reply = ChatLine(e.reply.parent_user_login, e.reply.parent_message_body) if e.reply else None
    return ChatMsg(
        id=e.message_id,
        user_id=e.chatter_user_id,
        login=e.chatter_user_login,
        text=text_without_emotes(e.message),
        ts=time.monotonic(),
        badges=frozenset(b.set_id for b in (e.badges or [])),
        reply_to=reply,
        raw=e.message.text,
        sent_at=sent_at(event),
        recv_wall=time.time(),
    )


def _iso(s: str | None) -> float | None:
    """'2026-11-29T08:00:00.123456789Z' → epoch. Twitch manda nanosegundos; Python acepta hasta microsegundos."""
    if not s:
        return None
    s = re.sub(r"(\.\d{6})\d+", r"\1", s).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def held_to_chat_msg(payload: dict) -> ChatMsg | None:
    """Evento automod.message.hold v2 → ChatMsg, o None si no es para PapoiBot.

    Solo se revisa lo que retuvo AutoMod por su cuenta (reason "automod"). Lo retenido por un
    término bloqueado del canal lo eligió el streamer a propósito: lo decide un mod.
    """
    e = payload.get("event") or {}
    if e.get("reason") != "automod":
        return None
    m = e.get("message") or {}
    frags = m.get("fragments") or []
    text = " ".join("".join(f.get("text", "") for f in frags if f.get("type") != "emote").split()) if frags else m.get("text", "")
    return ChatMsg(
        id=e["message_id"], user_id=e["user_id"], login=e["user_login"], text=text, ts=time.monotonic(),
        raw=m.get("text", ""), sent_at=_iso((payload.get("metadata") or {}).get("message_timestamp")),
        recv_wall=time.time(), held=True,
    )


def _raw_event(**payload) -> dict:
    """twitchAPI construye el evento con event_class(**payload); para v2 basta con el dict."""
    return payload


def submit(coro: Coroutine, loop: asyncio.AbstractEventLoop) -> concurrent.futures.Future:
    """Pasa una corrutina del hilo de EventSub al bucle principal, despertándolo.

    twitchAPI con callback_loop llama a loop.create_task() desde su hilo. Eso no despierta al bucle
    principal: con el chat tranquilo, un mensaje esperaba al siguiente temporizador (hasta 60 s).
    """
    fut = asyncio.run_coroutine_threadsafe(coro, loop)
    fut.add_done_callback(_log_failure)
    return fut


def _log_failure(fut: concurrent.futures.Future) -> None:
    if not fut.cancelled() and fut.exception() is not None:
        log.error("error al procesar un evento de Twitch", exc_info=fut.exception())


class TwitchIO:
    def __init__(self, cfg: TwitchConfig, base_dir: Path):
        self.cfg = cfg
        self.token_path = PurePath(base_dir / cfg.token_file)
        self.twitch: Twitch | None = None
        self.eventsub: EventSubWebsocket | None = None
        self.bot_id = ""
        self.bot_login = ""
        self.broadcaster_id = ""

    async def connect(self, on_message: Callable[[ChatMsg], Awaitable[None]]) -> None:
        self.twitch = await Twitch(self.cfg.client_id, self.cfg.client_secret)
        # La primera vez abre el navegador: inicia sesión con la CUENTA DEL BOT, no la tuya.
        await UserAuthenticationStorageHelper(self.twitch, SCOPES, storage_path=self.token_path).bind()
        bot = await first(self.twitch.get_users())
        channel = await first(self.twitch.get_users(logins=[self.cfg.channel]))
        if channel is None:
            raise SystemExit(f"no existe el canal {self.cfg.channel!r}")
        if bot.id == channel.id:
            raise SystemExit(
                f"el token es de {bot.login}, no de la cuenta del bot. Borra {self.token_path} "
                "y vuelve a arrancar autorizando con la cuenta del bot."
            )
        self.bot_id, self.bot_login, self.broadcaster_id = bot.id, bot.login, channel.id

        main_loop = asyncio.get_running_loop()

        async def handler(event: ChannelChatMessageEvent) -> None:  # corre en el hilo de EventSub
            src = event.event.source_broadcaster_user_id
            if src and src != self.broadcaster_id:
                return  # chat compartido: mensajes de otro canal, no los podemos moderar
            submit(on_message(to_chat_msg(event)), main_loop)

        # Sin callback_loop: el handler corre en el hilo del socket y submit() despierta al bucle principal.
        self.eventsub = EventSubWebsocket(self.twitch)
        self.eventsub.start()
        await self.eventsub.listen_channel_chat_message(self.broadcaster_id, self.bot_id, handler)

    async def listen_automod(self, on_held: Callable[[ChatMsg], Awaitable[None]]) -> None:
        """Suscribe automod.message.hold v2. twitchAPI 4.5 solo trae la v1, que no distingue los términos
        bloqueados del canal; por eso se usa su _subscribe con la versión 2 (sobrevive a reconexiones)."""
        main_loop = asyncio.get_running_loop()

        async def handler(payload: dict) -> None:  # hilo de EventSub
            if (msg := held_to_chat_msg(payload)) is not None:
                submit(on_held(msg), main_loop)

        cond = {"broadcaster_user_id": self.broadcaster_id, "moderator_user_id": self.bot_id}
        await self.eventsub._subscribe("automod.message.hold", "2", cond, handler, _raw_event)

    async def resolve_held(self, message_id: str, *, allow: bool) -> None:
        action = AutoModAction.ALLOW if allow else AutoModAction.DENY
        await self.twitch.manage_held_automod_message(self.bot_id, message_id, action)

    async def say(self, text: str) -> None:
        r = await self.twitch.send_chat_message(self.broadcaster_id, self.bot_id, text[:500])
        if not r.is_sent:  # Twitch puede aceptar la petición y descartar el mensaje
            reason = r.drop_reason.message if r.drop_reason else "sin motivo"
            raise RuntimeError(f"Twitch descartó el mensaje del bot: {reason}")

    async def delete(self, message_id: str) -> None:
        await self.twitch.delete_chat_message(self.broadcaster_id, self.bot_id, message_id)

    async def timeout(self, user_id: str, seconds: int, reason: str) -> None:
        await self.twitch.ban_user(self.broadcaster_id, self.bot_id, user_id, reason[:500], duration=seconds)

    async def untimeout(self, user_id: str) -> None:
        await self.twitch.unban_user(self.broadcaster_id, self.bot_id, user_id)

    async def user_id(self, login: str) -> str | None:
        user = await first(self.twitch.get_users(logins=[login]))
        return user.id if user else None

    async def channel_info(self) -> tuple[str, str]:
        info = await self.twitch.get_channel_information(self.broadcaster_id)
        return (info[0].game_name, info[0].title) if info else ("", "")

    async def close(self) -> None:
        if self.eventsub:
            await self.eventsub.stop()
        if self.twitch:
            await self.twitch.close()
