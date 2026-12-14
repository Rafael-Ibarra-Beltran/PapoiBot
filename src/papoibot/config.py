"""Configuración local (config.toml). Copia config.example.toml y rellénalo."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from typing import Literal

from pydantic import BaseModel


class TwitchConfig(BaseModel):
    client_id: str
    client_secret: str
    channel: str  # login del canal a moderar
    token_file: str = ".tokens.json"


class LLMConfig(BaseModel):
    url: str = "http://127.0.0.1:8091"
    timeout_s: float = 3.0


class BotConfig(BaseModel):
    shadow: bool = True  # arranca sin borrar ni dar timeouts: solo registra
    policy: str = "policy.yaml"
    db: str = "papoibot.db"
    false_positives_file: str = "eval/falsos_positivos.jsonl"
    max_queue_age_s: float = 3.0  # si un mensaje espera más, se deja pasar (fallo abierto)
    # Peticiones al modelo a la vez; igual a PAPOI_PARALLEL de scripts/serve.sh. Con 1 cada mensaje reutiliza
    # mejor la caché del anterior: medido, más rápido y con más capacidad que 2 (eval/run_eval.py --bench).
    workers: int = 1
    channel_context: int = 15  # líneas del chat que ve el modelo como mínimo
    channel_context_extra: int = 7  # contexto por bloques: hasta 15+7 líneas, para reutilizar la caché (0 = ventana fija)
    author_window_s: float = 30
    author_context: int = 5
    retention_days: int = 30
    discord_webhook: str = ""
    chat: bool = True  # el bot escribe en el chat: respuestas a !papoi, avisos de borrado, arranque y caídas
    chat_log_dir: str = "logs/chat"  # registro de todo el chat (un .jsonl por día), retention_days
    automod: bool = True  # revisar los mensajes que AutoMod retiene (requiere el permiso moderator:manage:automod)


class CategoryConfig(BaseModel):
    """Categoría automática según el juego abierto y la escena de OBS. Requiere `papoibot auth-canal`."""

    enabled: bool = False
    token_file: str = ".tokens-canal.json"  # token de la cuenta del canal (categoría y título)
    default: str = "Just Chatting"  # sin juego abierto ni escena de la lista
    poll_s: float = 20  # cada cuánto se miran los procesos
    enter_s: float = 40  # un juego cuenta tras estar abierto este tiempo seguido
    exit_s: float = 120  # al cerrar el juego, espera antes de volver a la categoría por defecto
    chat_template: str = "🎮 Categoría: {categoria}"  # aviso en el chat (solo en directo); "" = sin aviso
    juegos: dict[str, str] = {}  # texto en la línea de comandos del proceso → categoría de Twitch
    renombrar: dict[str, str] = {}  # nombre en Steam → categoría de Twitch, cuando no coinciden
    escenas: dict[str, str] = {}  # escena de OBS → categoría (manda sobre los procesos)
    ignorar: list[str] = []  # AppIDs de Steam o texto de procesos que no son juegos
    obs_url: str = "ws://127.0.0.1:4455"
    obs_password: str = ""  # mejor en .env: OBS_WEBSOCKET_PASSWORD=...


class TitleConfig(BaseModel):
    """!papoi titulo generar: el modelo imita estos títulos además de los últimos que tuvo el canal."""

    ejemplos: list[str] = []


class EventsConfig(BaseModel):
    """Agradecimientos en el chat. Una plantilla vacía desactiva ese evento."""

    enabled: bool = True
    solo_en_directo: bool = True  # fuera de directo no se agradece nada
    follow: str = "¡Gracias por el follow, {users}! 💜"
    follow_ventana_s: float = 15  # los follows de esta ventana se agradecen en un solo mensaje
    follow_max_nombres: int = 5  # más nombres que estos: "A, B, C, D, E y 3 más"
    follow_oleada: int = 10  # más follows que estos en una ventana: no se agradecen y se avisa a los mods
    raid: str = "¡{user} llegó con una raid de {viewers}! Bienvenidos 🎉 Síganle en twitch.tv/{login}"
    raid_shoutout: bool = True  # además, shoutout oficial de Twitch al canal que hizo la raid
    sub: str = "¡Gracias por la sub, {user}! 💜"
    resub: str = "¡Gracias por los {months} meses de sub, {user}! 💜"
    regalo: str = "¡Gracias {user} por regalarle una sub a {recipient}! 🎁"
    regalo_masivo: str = "¡Gracias {user} por regalar {subs}! 🎁"
    bits: str = "¡Gracias por los {bits} bits, {user}! 💎"
    bits_minimo: int = 1
    nombres_prohibidos: list[str] = []  # nombres que contengan esto no se repiten en el chat


class CommandsConfig(BaseModel):
    """Comandos públicos (!discord, !followage...): los de este archivo más los creados con !papoi cmd."""

    archivo: str = "comandos.yaml"
    cooldown_s: float = 10  # un comando no se repite antes de esto (los mods no tienen espera)
    so: str = "¡Vayan a seguir a {user}! twitch.tv/{login} — la última vez estaba con {game} 💜"


class SpotifyConfig(BaseModel):
    """Peticiones de canciones (!sr) y controles de Spotify para mods. Requiere `papoibot auth-spotify`."""

    enabled: bool = False
    client_id: str = ""  # app de https://developer.spotify.com/dashboard (PKCE: sin secreto)
    puerto: int = 8888  # URL de redirección de la app: http://127.0.0.1:8888/callback
    token_file: str = ".tokens-spotify.json"
    solo_en_directo: bool = True  # fuera de directo solo los mods pueden pedir canciones
    cooldown_s: float = 60  # espera de cada persona entre peticiones (los mods no esperan)
    max_por_usuario: int = 2  # canciones suyas esperando en la cola a la vez (0 = sin límite)
    duracion_max_s: int = 600  # las canciones más largas no se aceptan (0 = sin límite)
    explicitas: bool = False  # true: se aceptan canciones marcadas como explícitas


class RepliesConfig(BaseModel):
    """El bot contesta con el modelo local cuando lo etiquetan (@bot) o responden a un mensaje suyo."""

    enabled: bool = False
    solo_en_directo: bool = True  # fuera de directo solo contesta a los mods y al broadcaster
    personalidad: str = "bromista y amable"  # tono de las respuestas: entra tal cual en el prompt
    ejemplos: list[str] = []  # mensajes de muestra con el estilo que quieres: fijan el tono mejor que describirlo
    cooldown_s: float = 5  # espera entre dos respuestas cualesquiera (los mods no esperan)
    cooldown_usuario_s: float = 30  # espera de cada persona entre respuestas (los mods no esperan)
    max_tokens: int = 80  # tope de cada respuesta (~1 s de modelo; la moderación espera mientras tanto)


class VipConfig(BaseModel):
    """VIP automático para quien viene seguido a los directos. Para darlo y quitarlo de verdad hace falta
    `papoibot auth-canal` con [vip] activado; el modo sombra no lo necesita."""

    enabled: bool = False
    modo: Literal["sombra", "auto"] = "sombra"  # sombra: solo avisa a quién daría VIP, sin tocar Twitch
    mensajes: int = 3  # mensajes en un directo para que cuente como asistencia
    dar_con: int = 5  # recibe VIP quien vino a dar_con de los últimos dar_de directos
    dar_de: int = 6
    quitar_con: int = 1  # pierde el VIP que dio el bot quien vino a quitar_con o menos de los últimos quitar_de
    quitar_de: int = 8
    duracion_min: float = 45  # minutos; un directo más corto no cuenta ni a favor ni en contra
    pausa_max: float = 30  # minutos; si el directo vuelve antes, sigue siendo el mismo
    sin_strikes_dias: float = 30  # quien tenga strikes de estos últimos días no recibe VIP
    anuncio: str = "💎 ¡@{user} ahora es VIP por acompañarnos en {n} de los últimos {de} directos!"  # "" = sin anuncio
    excluir: list[str] = []  # logins que nunca reciben VIP automático (otros bots, por ejemplo)


class Config(BaseModel):
    twitch: TwitchConfig
    llm: LLMConfig = LLMConfig()
    bot: BotConfig = BotConfig()
    categoria: CategoryConfig = CategoryConfig()
    titulo: TitleConfig = TitleConfig()
    eventos: EventsConfig = EventsConfig()
    comandos: CommandsConfig = CommandsConfig()
    spotify: SpotifyConfig = SpotifyConfig()
    respuestas: RepliesConfig = RepliesConfig()
    vip: VipConfig = VipConfig()


SECRET_VAR = "TWITCH_CLIENT_SECRET"
OBS_VAR = "OBS_WEBSOCKET_PASSWORD"


def _read_secret(env_file: Path, var: str = SECRET_VAR) -> str:
    """El secreto sale del entorno o de un .env junto a config.toml (KEY=valor por línea)."""
    if os.environ.get(var):
        return os.environ[var]
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == var:
                return value.strip().strip("\"'")
    return ""


def load_config(path: str | Path) -> Config:
    path = Path(path)
    with open(path, "rb") as f:
        data = tomllib.load(f)
    if secret := _read_secret(path.parent / ".env"):
        data.setdefault("twitch", {})["client_secret"] = secret
    if obs := _read_secret(path.parent / ".env", OBS_VAR):
        data.setdefault("categoria", {})["obs_password"] = obs
    return Config.model_validate(data)
