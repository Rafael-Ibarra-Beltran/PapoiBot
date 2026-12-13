"""Peticiones de canciones (!sr) a la cola de Spotify y controles de la reproducción para mods."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from .chatcmds import hace, plural
from .config import SpotifyConfig
from .context import ChatMsg
from .spotify import Spotify, SpotifyAuthError, SpotifyError, Track

log = logging.getLogger(__name__)

SONG_CMDS = {"sr", "song", "queue", "skip", "prev", "pause", "play", "volume"}
CONTROLS = {"skip", "prev", "pause", "play", "volume"}
QUEUE_SHOWN = 5  # canciones que enseña !cola
ATTEMPT_GAP_S = 5  # intentos de !sr de una persona más seguidos que esto se ignoran sin consultar a Spotify
QUEUE_LAG_S = 30  # la cola que devuelve Spotify tarda unos segundos en incluir lo recién añadido
OEMBED_URL = "https://www.youtube.com/oembed"

SPOTIFY_TRACK = re.compile(r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?track/|spotify:track:)([A-Za-z0-9]{22})")
SPOTIFY_OTHER = re.compile(r"open\.spotify\.com/|spotify:|spotify\.link/", re.I)  # álbum, playlist, artista...
YOUTUBE = re.compile(r"(?:youtube\.com/(?:watch\?(?:\S*?&)?v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{11})")
URL = re.compile(r"https?://|www\.", re.I)
# El mensaje entero es el enlace: nada de texto pegado delante que se colaría sin revisar.
SONG_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|spotify\.com)/\S+|spotify:track:\w+", re.I)
# Lo que sobra en el título de un video para buscarlo en Spotify: "(Official Video)", "[Letra]", "(4K Remaster)"...
TITLE_NOISE = re.compile(
    r"[(\[][^)\]]*\b(?:official|oficial|video|vídeo|videoclip|clip|lyrics?|letra|audio|visuali[sz]er|hd|4k|mv)\b[^)\]]*[)\]]",
    re.I)
CHANNEL_NOISE = re.compile(r"\s*-\s*topic$|vevo$|\s+official$", re.I)
VERSION = re.compile(r"\s+-\s+.*$|\s*[(\[].*?[)\]]")  # "- Remastered 2011", "(feat. X)", "[Live]"


def parse_request(text: str) -> tuple[str, str]:
    """("track", id de Spotify) | ("youtube", id del video) | ("search", texto) | ("invalid", "")."""
    if m := SPOTIFY_TRACK.search(text):
        return "track", m.group(1)
    if SPOTIFY_OTHER.search(text):
        return "invalid", ""
    if m := YOUTUBE.search(text):
        return "youtube", m.group(1)
    if URL.search(text):
        return "invalid", ""
    return "search", " ".join(text.split())


def is_song_link(token: str) -> bool:
    """Un solo enlace a una canción de Spotify o a un video de YouTube, sin más texto."""
    return SONG_LINK.fullmatch(token) is not None and parse_request(token)[0] in ("track", "youtube")


def youtube_query(title: str, channel: str) -> str:
    """Título de un video → búsqueda para Spotify. Sin "Artista - Canción", el canal suele ser el artista."""
    q = TITLE_NOISE.sub(" ", title).split("|")[0]
    q = " ".join(q.split()).strip(" -")
    if " - " not in q:
        q = f"{CHANNEL_NOISE.sub('', channel).strip()} {q}"
    return " ".join(q.replace(" - ", " ").split())


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^\w']+", " ", text.lower().replace("’", "'")).split())


def best_match(query: str, tracks: list[Track]) -> Track | None:
    """La primera cuyo nombre y algún artista aparecen en la búsqueda; si ninguna, la primera de Spotify."""
    q = f" {_words(query)} "
    for t in tracks:
        name = _words(VERSION.sub("", t.name)) or _words(t.name)
        if f" {name} " in q and any(f" {_words(a)} " in q for a in t.artists.split(", ") if a):
            return t
    return tracks[0] if tracks else None


@dataclass(frozen=True)
class Request:
    uri: str
    user_id: str
    login: str
    at: float = 0.0  # cuándo se añadió (reloj de SongRequests)


class SongRequests:
    """!sr, !cancion y !cola para todo el chat; !skip, !prev, !pause, !play y !volumen para mods."""

    def __init__(self, cfg: SpotifyConfig, spotify: Spotify, *, say: Callable[[str], None],
                 alert: Callable[[str, str], None], is_live: Callable[[], bool],
                 http: httpx.AsyncClient | None = None, clock: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self.spotify = spotify
        self.say = say
        self.alert = alert
        self.is_live = is_live
        self.http = http or httpx.AsyncClient(timeout=5)
        self.clock = clock
        self.open = True  # !sr off las cierra hasta !sr on o hasta reiniciar el bot
        self.requests: list[Request] = []  # pedidas por el chat que siguen en la cola o sonando
        self.attempt_gap_s = ATTEMPT_GAP_S
        self._last: dict[str, float] = {}  # user_id → última petición aceptada
        self._tried: dict[str, float] = {}  # user_id → último intento, aceptado o no
        self._warned: dict[str, float] = {}  # user_id → la petición aceptada de la que ya se le dijo "espera…"

    async def close(self) -> None:
        await self.http.aclose()
        await self.spotify.close()

    async def handle(self, cmd: str, msg: ChatMsg, args: list[str], query: str) -> None:
        try:
            if cmd == "sr":
                await self.request(msg, query)
            elif cmd == "song":
                await self.now_playing()
            elif cmd == "queue":
                await self.show_queue()
            elif cmd in CONTROLS:
                await self.control(cmd, args)
        except SpotifyAuthError as e:
            self.alert("error", str(e))
            self.say("Spotify no está conectado ahora mismo")
        except SpotifyError as e:
            self.alert("aviso", f"Spotify rechazó !{cmd}: {e}")
            if e.status == 404:  # sin dispositivo activo
                self.say("Spotify no tiene ningún dispositivo activo: hay que abrirlo y darle play")
            else:
                self.say(f"Spotify no pudo hacerlo ({e.message or e.status})" if cmd in CONTROLS
                         else "Spotify no respondió, inténtalo en un rato")
        except httpx.HTTPError as e:
            self.alert("aviso", f"Spotify no responde (!{cmd}): {e!r}")
            self.say("Spotify no responde, inténtalo en un rato")

    async def request(self, msg: ChatMsg, query: str) -> None:
        mod, at = msg.privileged, f"@{msg.login}"
        if mod and query.lower() in ("on", "off"):
            self.open = query.lower() == "on"
            self.say("🎵 Peticiones de canciones abiertas: !sr canción" if self.open
                     else "🎵 Peticiones de canciones cerradas")
            return
        if not mod:  # quien repite !sr sin parar no gasta la cuota de Spotify ni llena el chat de respuestas
            now = self.clock()
            if now - self._tried.get(msg.user_id, float("-inf")) < self.attempt_gap_s:
                return
            self._tried[msg.user_id] = now
        if not query:
            self.say("uso: !sr canción o artista, o un link de una canción de Spotify o YouTube")
            return
        if not mod:
            if not self.open:
                self.say("Las peticiones de canciones están cerradas")
                return
            if self.cfg.solo_en_directo and not self.is_live():
                self.say("Las peticiones de canciones solo funcionan en directo")
                return
            last = self._last.get(msg.user_id, float("-inf"))
            wait = self.cfg.cooldown_s - (self.clock() - last)
            if wait > 0:
                if self._warned.get(msg.user_id) != last:  # un aviso por espera
                    self._warned[msg.user_id] = last
                    self.say(f"{at} espera {hace(wait + 1)} para pedir otra canción")
                return
        kind, value = parse_request(query)
        if kind == "invalid":
            self.say(f"{at} solo acepto canciones: busca por nombre o pega el link de una canción de Spotify o YouTube")
            return
        track = await self._find(kind, value)
        if track is None:
            self.say(f"{at} no encontré esa canción en Spotify")
            return
        if not mod:
            if track.explicit and not self.cfg.explicitas:
                self.say(f"{at} {track.label} es explícita y aquí no se aceptan")
                return
            if self.cfg.duracion_max_s and track.duration_ms > self.cfg.duracion_max_s * 1000:
                self.say(f"{at} {track.label} dura más de {hace(self.cfg.duracion_max_s)}")
                return
        current, upcoming = await self.spotify.queue()
        now = self.clock()
        # Lo recién añadido cuenta como en la cola aunque Spotify todavía no lo enseñe (medido: no sale al momento).
        waiting = {t.uri for t in upcoming} | {r.uri for r in self.requests if now - r.at < QUEUE_LAG_S}
        waiting.discard(current.uri if current else None)  # la que suena ya no espera
        # Lo que ya sonó sale de la lista; lo que suena se queda para "pedida por" en !cancion.
        self.requests = [r for r in self.requests if r.uri in waiting or (current and r.uri == current.uri)]
        if current and current.uri == track.uri:
            self.say(f"{at} {track.label} está sonando ahora mismo")
            return
        if track.uri in waiting:
            self.say(f"{at} {track.label} ya está en la cola")
            return
        mine = sum(r.user_id == msg.user_id and r.uri in waiting for r in self.requests)
        if not mod and self.cfg.max_por_usuario and mine >= self.cfg.max_por_usuario:
            self.say(f"{at} ya tienes {plural(mine, 'canción', 'canciones')} en la cola: espera a que suene"
                     + ("n" if mine > 1 else ""))
            return
        await self.spotify.add_to_queue(track.uri)
        self.requests.append(Request(track.uri, msg.user_id, msg.login, self.clock()))
        self._last[msg.user_id] = self.clock()
        self.say(f"🎵 {at} añadió {track.label}")

    async def _find(self, kind: str, value: str) -> Track | None:
        if kind == "track":
            return await self.spotify.track(value)
        if kind == "youtube":
            info = await self._youtube(value)
            if info is None:
                return None
            value = youtube_query(*info)
        return best_match(value, await self.spotify.search(value)) if value else None

    async def _youtube(self, video_id: str) -> tuple[str, str] | None:
        """(título, canal) del video por oEmbed de YouTube: sin clave de API. None si no existe o no responde."""
        try:
            r = await self.http.get(OEMBED_URL, params={"url": f"https://www.youtube.com/watch?v={video_id}",
                                                        "format": "json"})
            if r.status_code != 200:
                return None
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            log.info("oEmbed de YouTube falló para %s: %r", video_id, e)
            return None
        return data.get("title", ""), data.get("author_name", "")

    def _requester(self, uri: str) -> str | None:
        return next((r.login for r in reversed(self.requests) if r.uri == uri), None)

    async def now_playing(self) -> None:
        track = await self.spotify.current()
        if track is None:
            self.say("No suena nada en Spotify")
            return
        who = self._requester(track.uri)
        self.say(f"🎵 Suena: {track.label}" + (f" (pedida por {who})" if who else "")
                 + (f" {track.url}" if track.url else ""))

    async def show_queue(self) -> None:
        _, upcoming = await self.spotify.queue()
        if not upcoming:
            self.say("La cola está vacía")
            return
        items = []
        for i, track in enumerate(upcoming[:QUEUE_SHOWN], 1):
            who = self._requester(track.uri)
            items.append(f"{i}. {track.label}" + (f" ({who})" if who else ""))
        self.say("Siguen: " + " | ".join(items))

    async def control(self, cmd: str, args: list[str]) -> None:
        if cmd == "volume":
            if not args or not args[0].isdigit() or int(args[0]) > 100:
                self.say("uso: !volumen 0-100")
                return
            await self.spotify.volume(int(args[0]))
            self.say(f"🔊 Volumen de Spotify: {int(args[0])} %")
            return
        action, text = {
            "skip": (self.spotify.next, "⏭️ Siguiente canción"),
            "prev": (self.spotify.previous, "⏮️ Canción anterior"),
            "pause": (self.spotify.pause, "⏸️ Música en pausa"),
            "play": (self.spotify.play, "▶️ Música reanudada"),
        }[cmd]
        await action()
        self.say(text)
