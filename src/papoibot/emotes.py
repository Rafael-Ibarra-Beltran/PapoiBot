"""Emotes que llegan como texto: 7TV, BTTV, FFZ y emotes de otros canales de Twitch.

Twitch solo marca como emote lo que el usuario puede usar. "sinsonyaPOTTY" de alguien que no está
suscrito a sinsonya, o un emote de 7TV, llega como texto y confunde al modelo.

- Los nombres exactos de las listas públicas de 7TV, BTTV y FFZ (globales y del canal) se quitan.
- Un mensaje formado solo por palabras con forma de emote NO se salta: "eresPENDEJO" tiene la misma
  forma. Se marca para juzgarlo sin el contexto del autor.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

# Prefijo en minúsculas (el del canal) + un sufijo en MAYÚSCULAS o una sola Palabra: sinsonyaPOTTY, bobicrWow.
_SHAPE = re.compile(r"^([a-z][a-z0-9]{3,11})([A-Z][A-Z0-9]+|[A-Z][a-z0-9]+)$")
_LAUGH = re.compile(r"X+D+|(?:JA)+J?|(?:JE)+J?|(?:JS)+J?|LO+L|LMAO+|KEK|OMG|WTF")


def looks_like_emote(token: str) -> bool:
    m = _SHAPE.match(token)
    return bool(m) and not _LAUGH.fullmatch(m.group(2).upper())


@dataclass(frozen=True)
class Stripped:
    text: str
    removed: int  # emotes conocidos quitados
    emote_shaped: bool  # lo que queda son solo palabras con forma de emote


def _names(items, key: str) -> list[str]:
    return [e[key] for e in items or [] if isinstance(e, dict) and e.get(key)]


def _seventv_global(d) -> list[str]:
    return _names(d.get("emotes"), "name")


def _seventv_user(d) -> list[str]:
    return _names((d.get("emote_set") or {}).get("emotes"), "name")


def _bttv_global(d) -> list[str]:
    return _names(d, "code")


def _bttv_user(d) -> list[str]:
    return _names(d.get("channelEmotes"), "code") + _names(d.get("sharedEmotes"), "code")


def _ffz_global(d) -> list[str]:
    sets = d.get("sets") or {}
    return [n for sid in d.get("default_sets") or [] for n in _names((sets.get(str(sid)) or {}).get("emoticons"), "name")]


def _ffz_room(d) -> list[str]:
    return [n for s in (d.get("sets") or {}).values() for n in _names(s.get("emoticons"), "name")]


def sources(channel_id: str) -> list[tuple[str, str, Callable]]:
    return [
        ("7tv", "https://7tv.io/v3/emote-sets/global", _seventv_global),
        ("7tv canal", f"https://7tv.io/v3/users/twitch/{channel_id}", _seventv_user),
        ("bttv", "https://api.betterttv.net/3/cached/emotes/global", _bttv_global),
        ("bttv canal", f"https://api.betterttv.net/3/cached/users/twitch/{channel_id}", _bttv_user),
        ("ffz", "https://api.frankerfacez.com/v1/set/global", _ffz_global),
        ("ffz canal", f"https://api.frankerfacez.com/v1/room/id/{channel_id}", _ffz_room),
    ]


class Emotes:
    def __init__(self, names: set[str] | None = None, http: httpx.AsyncClient | None = None):
        self.names: set[str] = set(names or ())
        self._http = http

    async def load(self, channel_id: str) -> tuple[dict[str, int], list[str]]:
        """Descarga las listas. Si un proveedor falla se sigue con los demás. Devuelve (cuántos por fuente, fallidos)."""
        http = self._http or httpx.AsyncClient(timeout=5, headers={"User-Agent": "PapoiBot"})
        try:
            results = await asyncio.gather(*(self._fetch(http, url, parse) for _, url, parse in sources(channel_id)),
                                           return_exceptions=True)
        finally:
            if http is not self._http:
                await http.aclose()
        names: set[str] = set()
        counts: dict[str, int] = {}
        failed: list[str] = []
        for (name, _, _), r in zip(sources(channel_id), results):
            if isinstance(r, Exception):
                failed.append(name)
                log.warning("no se pudo cargar la lista de emotes %s: %r", name, r)
            else:
                counts[name] = len(r)
                names.update(r)
        if names or not failed:
            self.names = names
        return counts, failed

    @staticmethod
    async def _fetch(http: httpx.AsyncClient, url: str, parse: Callable) -> list[str]:
        r = await http.get(url)
        if r.status_code == 404:  # el canal no usa ese proveedor
            return []
        r.raise_for_status()
        return parse(r.json())

    def strip(self, text: str) -> Stripped:
        tokens = text.split()
        kept = [t for t in tokens if t not in self.names]
        return Stripped(
            text=" ".join(kept),
            removed=len(tokens) - len(kept),
            emote_shaped=bool(kept) and all(looks_like_emote(t) for t in kept),
        )
