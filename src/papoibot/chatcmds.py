"""Comandos públicos del chat: los de comandos.yaml, los creados con !papoi cmd y utilidades para responderlos."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel

log = logging.getLogger(__name__)

# Comandos que resuelve el propio bot: no se pueden redefinir en comandos.yaml ni con !papoi cmd.
BUILTINS = {
    "comandos": "comandos",
    "followage": "followage", "follow": "followage",
    "uptime": "uptime",
    "title": "title", "titulo": "title", "título": "title",
    "category": "category", "categoria": "category", "categoría": "category", "game": "category", "juego": "category",
    "nickname": "nickname", "nick": "nickname",
    "so": "so",
    # Spotify ([spotify] en config.toml)
    "sr": "sr", "songrequest": "sr",
    "cancion": "song", "canción": "song", "song": "song",
    "cola": "queue", "queue": "queue",
    "skip": "skip", "prev": "prev", "pause": "pause", "pausa": "pause", "play": "play",
    "volumen": "volume", "vol": "volume",
}
MODS_ONLY = {"so", "skip", "prev", "pause", "play", "volume"}
VALID_NAME = re.compile(r"^[\wáéíóúüñ]{1,30}$")
USER_TEXT = re.compile(r"\{(?:touser|args)\b")  # variables que copian lo que escribió quien usa el comando


def repeats_user_text(template: str) -> bool:
    """True si la respuesta copia lo que el usuario escribió después del comando ({touser} o {args})."""
    return bool(USER_TEXT.search(template))


def cmd_name(text: str) -> str:
    """Ej.: "!Discord" → "discord"."""
    return text.strip().lstrip("!").lower()


@dataclass(frozen=True)
class TextCommand:
    name: str  # nombre principal, sin "!"
    response: str
    mods_only: bool = False
    cooldown_s: float | None = None  # None: el de [comandos] en config.toml


@dataclass(frozen=True)
class Nickname:
    game: str  # nombre de la categoría en Twitch
    nick: str
    aliases: tuple[str, ...] = ()

    def matches(self, query: str) -> bool:
        q = query.strip().lower()
        return q == self.game.lower() or q in self.aliases


@dataclass
class CommandFile:
    commands: dict[str, TextCommand] = field(default_factory=dict)  # nombre o alias → comando
    nicknames: list[Nickname] = field(default_factory=list)

    def names(self, *, mods: bool = False) -> list[str]:
        """Nombres principales, sin alias (los de solo mods, solo si mods=True)."""
        return list(dict.fromkeys(c.name for c in self.commands.values() if mods or not c.mods_only))

    def nickname(self, query: str) -> Nickname | None:
        return next((n for n in self.nicknames if n.nick and n.matches(query)), None)


class _Cmd(BaseModel):
    respuesta: str
    alias: list[str] = []
    solo_mods: bool = False
    cooldown_s: float | None = None


class _Nick(BaseModel):
    juego: str
    nick: str = ""
    alias: list[str] = []


class _File(BaseModel):
    comandos: dict[str, _Cmd] = {}
    nicknames: list[_Nick] = []


def load_commands(path: str | Path) -> CommandFile:
    """Lee comandos.yaml. Sin archivo no hay comandos; un archivo con errores lanza ValueError."""
    path = Path(path)
    if not path.exists():
        return CommandFile()
    data = _File.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    commands: dict[str, TextCommand] = {}
    for raw, c in data.comandos.items():
        name = cmd_name(raw)
        cmd = TextCommand(name, c.respuesta, c.solo_mods, c.cooldown_s)
        for key in [name, *(cmd_name(a) for a in c.alias)]:
            if not VALID_NAME.match(key):
                raise ValueError(f"nombre de comando no válido: {key!r}")
            if key in BUILTINS:
                raise ValueError(f"!{key} es un comando integrado del bot: usa otro nombre")
            if key in commands:
                raise ValueError(f"!{key} está repetido")
            commands[key] = cmd
    nicks = [Nickname(n.juego, n.nick.strip(), tuple(a.lower() for a in n.alias)) for n in data.nicknames]
    return CommandFile(commands, nicks)


class _Keep(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(template: str, **values) -> str:
    """Rellena {variables}; las desconocidas se quedan tal cual y una plantilla rota sale sin rellenar."""
    try:
        return template.format_map(_Keep(values))
    except (ValueError, IndexError, AttributeError, KeyError) as e:
        log.warning("plantilla no válida %r: %s", template, e)
        return template


def join_names(names: list[str], max_names: int) -> str:
    """["A", "B", "C"] → "A, B y C"; con más de max_names: "A, B y 3 más"."""
    shown, rest = names[:max(1, max_names)], len(names) - max(1, max_names)
    if rest > 0:
        return f"{', '.join(shown)} y {rest} más"
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} y {shown[-1]}"


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def hace(seconds: float) -> str:
    """Duración legible: "1 año y 3 meses", "5 días", "2 h 13 min", "40 s"."""
    s = max(0, int(seconds))
    days = s // 86400
    if days:
        years, rest = divmod(days, 365)
        months, d = divmod(rest, 30)
        parts = [plural(n, one, many) for n, one, many in
                 ((years, "año", "años"), (months, "mes", "meses"), (d, "día", "días")) if n]
        return " y ".join(parts[:2])
    h, m = s // 3600, s % 3600 // 60
    if h:
        return f"{h} h {m} min" if m else f"{h} h"
    return f"{m} min" if m else f"{s} s"


class Cooldowns:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._last: dict[str, float] = {}

    def ready(self, key: str, seconds: float) -> bool:
        """True (y empieza la espera) si el comando se puede usar ya."""
        now = self.clock()
        if now - self._last.get(key, float("-inf")) < seconds:
            return False
        self._last[key] = now
        return True
