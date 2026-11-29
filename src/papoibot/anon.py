"""Anonimiza ejemplos del chat antes de guardarlos en eval/ (que sí va a git)."""

from __future__ import annotations

import re

_MENTION = re.compile(r"@(\w+)")
MIN_BARE_LEN = 5  # nombres más cortos solo se cambian con @: "luna" o "pepe" pueden ser palabras normales


class Anonymizer:
    """Cambia cada login por un nombre genérico estable dentro de un mismo ejemplo (viewer1, viewer2...)."""

    def __init__(self, streamer: str | None = None):
        self._map: dict[str, str] = {}
        self._n = 0
        if streamer:
            self._map[streamer.lower()] = "streamer"

    def name(self, login: str) -> str:
        key = login.lower().lstrip("@")
        if key not in self._map:
            self._n += 1
            self._map[key] = f"viewer{self._n}"
        return self._map[key]

    def text(self, s: str) -> str:
        s = _MENTION.sub(lambda m: "@" + self.name(m.group(1)), s)
        for login, alias in list(self._map.items()):
            if len(login) >= MIN_BARE_LEN:
                s = re.sub(rf"(?<!\w){re.escape(login)}(?!\w)", alias, s, flags=re.IGNORECASE)
        return s


def anonymize_example(ex: dict, streamer: str | None = None) -> dict:
    """Ejemplo en formato de eval/dataset.jsonl con autor, contexto, respuesta y menciones anonimizados."""
    a = Anonymizer(streamer)
    out = dict(ex)
    # Primero todos los nombres, para que luego el texto reconozca también los que van sin @.
    if ex.get("autor"):
        out["autor"] = a.name(ex["autor"])
    users = [a.name(u) for u, _ in ex.get("contexto") or []]
    reply = ex.get("responde_a")
    reply_user = a.name(reply[0]) if reply else None
    out["texto"] = a.text(ex["texto"])
    if "contexto" in ex:
        out["contexto"] = [[u, a.text(t)] for u, (_, t) in zip(users, ex["contexto"] or [])]
    if "previos" in ex:
        out["previos"] = [a.text(t) for t in ex["previos"] or []]
    if reply:
        out["responde_a"] = [reply_user, a.text(reply[1])]
    return out
