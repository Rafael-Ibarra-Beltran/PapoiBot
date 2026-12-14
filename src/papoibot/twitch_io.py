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
from twitchAPI.object.eventsub import (
    ChannelChatMessageEvent,
    ChannelChatNotificationEvent,
    ChannelFollowEvent,
    ChannelUpdateEvent,
)
from twitchAPI.twitch import Twitch
from twitchAPI.type import AuthScope, AutoModAction, VideoType

from .category import Category
from .classifier import ChatLine
from .config import TwitchConfig
from .context import ChatMsg
from .events import ChatEvent

log = logging.getLogger(__name__)

# Se piden a la cuenta del bot (debe ser moderadora del canal).
SCOPES = [
    AuthScope.USER_READ_CHAT,  # EventSub channel.chat.message
    AuthScope.MODERATOR_MANAGE_CHAT_MESSAGES,  # DELETE /moderation/chat
    AuthScope.MODERATOR_MANAGE_BANNED_USERS,  # timeouts y quitar timeouts
    AuthScope.USER_WRITE_CHAT,  # POST /chat/messages: respuestas y avisos en el chat
    AuthScope.MODERATOR_MANAGE_AUTOMOD,  # EventSub automod.message.hold y aprobar/rechazar lo retenido
    AuthScope.MODERATOR_READ_FOLLOWERS,  # EventSub channel.follow y !followage
    AuthScope.MODERATOR_MANAGE_SHOUTOUTS,  # shoutout al recibir una raid y !so
]

# Se piden a la cuenta del CANAL (papoibot auth-canal): categoría, título y, con [vip] activado, VIP.
CHANNEL_SCOPES = [AuthScope.CHANNEL_MANAGE_BROADCAST]  # PATCH /channels: categoría y título
# Aparte: un token sin ellos sigue valiendo para la categoría y el título. twitchAPI comprueba READ en
# GET /channels/vips aunque Twitch acepte MANAGE, por eso van los dos.
VIP_SCOPES = [AuthScope.CHANNEL_READ_VIPS, AuthScope.CHANNEL_MANAGE_VIPS]


async def _no_browser(twitch, scopes):
    raise RuntimeError("falta autorizar la cuenta del canal o su token caducó: ejecuta 'papoibot auth-canal'")


async def authorize_channel(cfg: TwitchConfig, token_path: Path, *, vips: bool = False) -> str:
    """papoibot auth-canal: abre el navegador para la cuenta del canal y guarda su token aparte."""
    twitch = await Twitch(cfg.client_id, cfg.client_secret)
    scopes = CHANNEL_SCOPES + VIP_SCOPES if vips else CHANNEL_SCOPES
    try:
        # Si el token guardado no tiene todos los permisos, bind() abre el navegador para pedirlos.
        await UserAuthenticationStorageHelper(twitch, scopes, storage_path=PurePath(token_path)).bind()
        me = await first(twitch.get_users())
        if me is None or me.login.lower() != cfg.channel.lower():
            Path(token_path).unlink(missing_ok=True)
            raise SystemExit(
                f"autorizaste con {me.login if me else '?'}, no con el canal {cfg.channel}. Cierra sesión en "
                "Twitch en el navegador (o usa otro perfil) y vuelve a ejecutar 'papoibot auth-canal'."
            )
        return me.login
    finally:
        await twitch.close()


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
        bits=e.cheer.bits if e.cheer else 0,
    )


def to_chat_event(event: ChannelChatNotificationEvent) -> ChatEvent | None:
    """Aviso de channel.chat.notification → ChatEvent, o None si no se agradece.

    Los avisos de otros canales en un chat compartido llegan como shared_chat_*: se ignoran.
    De un regalo masivo llegan un community_sub_gift y un sub_gift por cada sub: solo cuenta el primero.
    """
    e = event.event
    user = "Anónimo" if e.chatter_is_anonymous else e.chatter_user_name
    who = {"user": user, "user_id": e.chatter_user_id, "login": e.chatter_user_login}
    t = e.notice_type
    if t in ("sub", "prime_paid_upgrade", "gift_paid_upgrade"):
        return ChatEvent("sub", **who)
    if t == "resub" and e.resub:
        return ChatEvent("resub", months=e.resub.cumulative_months, **who)
    if t == "sub_gift" and e.sub_gift and not e.sub_gift.community_gift_id:
        return ChatEvent("regalo", recipient=e.sub_gift.recipient_user_name, **who)
    if t == "community_sub_gift" and e.community_sub_gift:
        return ChatEvent("regalo_masivo", count=e.community_sub_gift.total, **who)
    if t == "raid" and e.raid:
        r = e.raid
        return ChatEvent("raid", user=r.user_name, user_id=r.user_id, login=r.user_login, viewers=r.viewer_count)
    return None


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
        self.channel_twitch: Twitch | None = None  # cuenta del canal: categoría, título y VIP
        self.vip_ready = False  # el token del canal tiene los permisos de VIP
        self.eventsub: EventSubWebsocket | None = None
        self.bot_id = ""
        self.bot_login = ""
        self.broadcaster_id = ""
        self.channel_name = cfg.channel  # nombre del canal para mostrar (con mayúsculas)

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
        self.channel_name = channel.display_name or channel.login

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

    async def listen_notifications(self, on_event: Callable[[ChatEvent], Awaitable[None]]) -> None:
        """channel.chat.notification (user:read:chat, como el chat): subs, regalos y raids con el token del bot."""
        main_loop = asyncio.get_running_loop()

        async def notice(event: ChannelChatNotificationEvent) -> None:  # hilo de EventSub
            if (ev := to_chat_event(event)) is not None:
                submit(on_event(ev), main_loop)

        await self.eventsub.listen_channel_chat_notification(self.broadcaster_id, self.bot_id, notice)

    async def listen_follows(self, on_follow: Callable[[str, str, str], Awaitable[None]]) -> None:
        """channel.follow v2 (moderator:read:followers; el bot tiene que ser mod del canal)."""
        main_loop = asyncio.get_running_loop()

        async def follow(event: ChannelFollowEvent) -> None:  # hilo de EventSub
            e = event.event
            submit(on_follow(e.user_id, e.user_login, e.user_name), main_loop)

        await self.eventsub.listen_channel_follow_v2(self.broadcaster_id, self.bot_id, follow)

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

    async def channel_info_of(self, user_id: str) -> tuple[str, str]:
        """(nombre para mostrar, última categoría) de otro canal, para !so."""
        info = await self.twitch.get_channel_information(user_id)
        return (info[0].broadcaster_name, info[0].game_name) if info else ("", "")

    async def follow_since(self, user_id: str) -> datetime | None:
        """Desde cuándo sigue ese usuario al canal (None si no lo sigue)."""
        r = await self.twitch.get_channel_followers(self.broadcaster_id, user_id=user_id)
        return r.data[0].followed_at if r.data else None

    async def stream(self) -> tuple[str, float] | None:
        """(id, inicio en epoch) del directo en curso, o None si no hay directo."""
        s = await first(self.twitch.get_streams(user_id=[self.broadcaster_id]))
        return (s.id, s.started_at.timestamp()) if s else None

    async def stream_started(self) -> datetime | None:
        """Inicio del directo en curso (None si no hay directo)."""
        stream = await first(self.twitch.get_streams(user_id=[self.broadcaster_id]))
        return stream.started_at if stream else None

    async def shoutout(self, to_id: str) -> None:
        await self.twitch.send_a_shoutout(self.broadcaster_id, to_id, self.bot_id)

    # ---------- categoría ----------

    async def connect_channel(self, token_path: Path, *, vips: bool = False) -> None:
        """Carga el token de la cuenta del canal. Nunca abre el navegador: si falta o no sirve, lanza error.

        Con vips, primero lo intenta con los permisos de VIP; si el token no los tiene, sigue sin ellos
        (vip_ready = False) para que la categoría y el título no dejen de funcionar.
        """
        if not Path(token_path).exists():
            await _no_browser(None, None)
        attempts = [CHANNEL_SCOPES + VIP_SCOPES, CHANNEL_SCOPES] if vips else [CHANNEL_SCOPES]
        for i, scopes in enumerate(attempts):
            twitch = await Twitch(self.cfg.client_id, self.cfg.client_secret)
            try:
                await UserAuthenticationStorageHelper(twitch, scopes, storage_path=PurePath(token_path),
                                                      auth_generator_func=_no_browser).bind()
                me = await first(twitch.get_users())
                if me is None or me.id != self.broadcaster_id:
                    raise RuntimeError(f"{Path(token_path).name} es de {me.login if me else '?'}, no del canal "
                                       f"{self.cfg.channel}: bórralo y ejecuta 'papoibot auth-canal'")
            except BaseException:
                await twitch.close()
                if i == len(attempts) - 1:
                    raise
                continue
            self.channel_twitch = twitch
            self.vip_ready = scopes is not CHANNEL_SCOPES
            return

    # ---------- VIP (token del canal) ----------

    async def add_vip(self, user_id: str) -> bool:
        """False si ya era VIP o es mod. ValueError si no quedan huecos de VIP (409) o faltan requisitos (425)."""
        return await self.channel_twitch.add_channel_vip(self.broadcaster_id, user_id)

    async def remove_vip(self, user_id: str) -> bool:
        return await self.channel_twitch.remove_channel_vip(self.broadcaster_id, user_id)

    async def vip_ids(self) -> set[str]:
        return {v.user_id async for v in self.channel_twitch.get_vips(self.broadcaster_id, first=100)}

    async def set_category(self, game_id: str) -> None:
        if not await self.channel_twitch.modify_channel_information(self.broadcaster_id, game_id=game_id):
            raise RuntimeError("Twitch no aceptó el cambio de categoría")

    async def set_title(self, title: str) -> None:
        if not await self.channel_twitch.modify_channel_information(self.broadcaster_id, title=title):
            raise RuntimeError("Twitch no aceptó el cambio de título")

    async def past_titles(self, n: int) -> list[tuple[str, float]]:
        """Títulos de los directos pasados (VODs), del más reciente al más antiguo, con su fecha."""
        out: list[tuple[str, float]] = []
        async for v in self.twitch.get_videos(user_id=self.broadcaster_id, video_type=VideoType.ARCHIVE, first=n):
            if v.title:
                out.append((v.title, v.created_at.timestamp()))
            if len(out) >= n:
                break
        return out

    async def find_category(self, name: str) -> Category | None:
        """Categoría de Twitch con ese nombre exacto o, si no hay, la primera de la búsqueda."""
        game = await first(self.twitch.get_games(names=[name]))
        if game is None:
            game = await first(self.twitch.search_categories(name, first=1))
        return Category(game.id, game.name) if game else None

    async def channel_category(self) -> Category:
        info = await self.twitch.get_channel_information(self.broadcaster_id)
        return Category(info[0].game_id, info[0].game_name) if info else Category("", "")

    async def is_live(self) -> bool:
        return await first(self.twitch.get_streams(user_id=[self.broadcaster_id])) is not None

    async def listen_channel_update(self, on_update: Callable[[Category], Awaitable[None]]) -> None:
        """channel.update v2 (no requiere permisos): aviso al momento de los cambios de categoría a mano."""
        main_loop = asyncio.get_running_loop()

        async def handler(event: ChannelUpdateEvent) -> None:  # hilo de EventSub
            submit(on_update(Category(event.event.category_id, event.event.category_name)), main_loop)

        await self.eventsub.listen_channel_update_v2(self.broadcaster_id, handler)

    async def close(self) -> None:
        if self.eventsub:
            await self.eventsub.stop()
        if self.twitch:
            await self.twitch.close()
        if self.channel_twitch:
            await self.channel_twitch.close()
