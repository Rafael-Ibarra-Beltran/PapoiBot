"""Memoria corta del chat: lo que el modelo ve como contexto de cada mensaje."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace

from .classifier import ChatLine

PRIVILEGED_BADGES = frozenset({"broadcaster", "moderator", "lead_moderator"})


@dataclass(frozen=True)
class ChatMsg:
    id: str
    user_id: str
    login: str
    text: str  # sin emotes: es lo que ve el modelo
    ts: float  # time.monotonic() al recibirlo
    badges: frozenset[str] = frozenset()
    reply_to: ChatLine | None = None
    raw: str = ""  # texto tal cual llegó, con emotes (para el registro del chat)
    sent_at: float | None = None  # epoch en que Twitch envió el aviso de EventSub
    recv_wall: float = 0.0  # epoch al recibirlo
    queued: float = 0.0  # time.monotonic() al entrar al bucle principal
    seq: int = 0  # orden de llegada; lo asigna ChatContext.add
    emote_shaped: bool = False  # todo el texto tiene forma de emote: se juzga sin el contexto del autor
    held: bool = False  # retenido por AutoMod: todavía no se ve en el chat
    bits: int = 0  # bits del cheer que lleva el mensaje (0 si no es un cheer)

    @property
    def privileged(self) -> bool:
        """Broadcaster o moderador: Twitch no permite borrarles mensajes."""
        return bool(self.badges & PRIVILEGED_BADGES)


@dataclass
class Snapshot:
    channel: list[ChatLine]
    author_recent: list[ChatMsg] = field(default_factory=list)  # más antiguo primero


# Mientras un mensaje espera en la cola llegan otros. Los búferes guardan de más para que,
# al tomar el contexto en el momento de procesarlo, sigan estando los mensajes anteriores a él.
CHANNEL_SLACK = 200
AUTHOR_SLACK = 4


class ChatContext:
    def __init__(self, channel_n: int = 15, author_n: int = 5, author_window_s: float = 30, channel_extra: int = 0):
        """channel_extra > 0: contexto del canal por bloques. El inicio se queda fijo mientras el contexto
        crece de channel_n a channel_n + channel_extra líneas; así mensajes seguidos comparten el principio
        del prompt y llama-server reutiliza su caché (unas 3 veces menos tokens que evaluar por mensaje).
        El modelo siempre ve al menos las channel_n líneas más recientes."""
        self._channel: deque[ChatMsg] = deque(maxlen=channel_n + channel_extra + CHANNEL_SLACK)
        self._extra = channel_extra
        self._block_start = 0  # seq del primer mensaje del bloque actual
        self._by_user: dict[str, deque[ChatMsg]] = {}
        self._own: deque[ChatMsg] = deque(maxlen=channel_n)  # mensajes del bot: solo los ven sus respuestas
        self._channel_n = channel_n
        self._author_n = author_n
        self._author_buf = author_n * AUTHOR_SLACK
        self._window = author_window_s
        self._seq = 0

    def snapshot(self, msg: ChatMsg) -> Snapshot:
        """Contexto previo a msg como lo ven los viewers: sin msg, sin lo que llegó después y sin lo borrado.

        Se toma al procesar el mensaje, no al recibirlo: así un insulto anterior del mismo autor ya
        está decidido y, si se borró, no contagia a este. Un mensaje sin seq (retenido por AutoMod)
        ve todo lo que hay ahora.
        """
        before = (lambda m: m.seq < msg.seq) if msg.seq else (lambda m: True)
        lines = [m for m in self._channel if before(m)]
        channel = [m for m in lines if m.seq >= self._block_start] if self._extra else []
        if not self._extra or not self._channel_n <= len(channel) <= self._channel_n + self._extra:
            channel = lines[-self._channel_n:]  # bloque nuevo: las channel_n más recientes
            if self._extra and channel:
                self._block_start = channel[0].seq
        recent = [
            m for m in self._by_user.get(msg.user_id, ())
            if before(m) and msg.ts - m.ts <= self._window
        ]
        return Snapshot(
            channel=[ChatLine(m.login, m.text) for m in channel],
            author_recent=recent[-self._author_n:],
        )

    def recent(self, msg: ChatMsg, n: int) -> list[ChatLine]:
        """Las n líneas anteriores a msg, sin lo borrado y con los mensajes del propio bot (para que siga el
        hilo de lo que contestó). Solo lee: no mueve el bloque de snapshot."""
        lines = sorted((m for m in (*self._channel, *self._own) if m.seq < msg.seq), key=lambda m: m.seq)
        return [ChatLine(m.login, m.text) for m in lines[-n:]]

    def add_own(self, msg: ChatMsg) -> None:
        """Mensaje del propio bot. La moderación no lo ve (snapshot no lo incluye); las respuestas sí."""
        self._seq += 1
        self._own.append(replace(msg, seq=self._seq))

    def remove(self, message_ids: list[str]) -> None:
        """Quita mensajes borrados: el modelo ve el chat como lo ven los viewers.

        Así un insulto ya castigado no contagia los mensajes siguientes del mismo autor.
        """
        ids = set(message_ids)
        keep = [m for m in self._channel if m.id not in ids]
        self._channel.clear()
        self._channel.extend(keep)
        for user, msgs in self._by_user.items():
            if any(m.id in ids for m in msgs):
                self._by_user[user] = deque((m for m in msgs if m.id not in ids), maxlen=self._author_buf)

    def add(self, msg: ChatMsg) -> ChatMsg:
        """Guarda msg y lo devuelve con su número de orden."""
        self._seq += 1
        msg = replace(msg, seq=self._seq)
        self._channel.append(msg)
        self._by_user.setdefault(msg.user_id, deque(maxlen=self._author_buf)).append(msg)
        if len(self._by_user) > 5000:  # evita crecer sin límite en streams largos
            oldest = min(self._by_user, key=lambda u: self._by_user[u][-1].ts)
            del self._by_user[oldest]
        return msg
