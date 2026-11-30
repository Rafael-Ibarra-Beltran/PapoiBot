"""Títulos del stream generados por el modelo local: prompt con tu estilo y limpieza de la respuesta."""

from __future__ import annotations

import re

MAX_TITLE = 140  # límite de Twitch

_PREFIX = re.compile(r"^(t[ií]tulo|title|propuesta)\s*[:：]\s*\**\s*", re.I)
_QUOTES = "\"'“”«»‘’`"


def messages(game: str, idea: str, examples: list[str]) -> list[dict]:
    system = (
        "Escribes el título del próximo directo de un streamer de Twitch, en español y como lo escribiría él: "
        "natural y cercano, no como un anuncio. Imita el estilo de sus títulos anteriores (longitud, tono, "
        "emojis, mayúsculas y separadores). Si hay pocos, usa mayúsculas normales (nunca todo en mayúsculas), "
        "como mucho 2 emojis y menos de 80 caracteres. No hace falta nombrar el juego: Twitch ya lo muestra. "
        f"Máximo {MAX_TITLE} caracteres. No inventes datos concretos (fechas, números de día, invitados) "
        "que no estén en la idea. Responde solo con el título, en una línea, sin comillas ni explicación."
    )
    lines = [f"Juego: {game or 'Just Chatting'}"]
    if idea:
        lines.append(f"Idea: {idea}")
    if examples:
        lines += ["Títulos anteriores del canal:", *(f"- {e}" for e in examples)]
    else:
        lines.append("No hay títulos anteriores: usa un estilo corto y llamativo.")
    lines.append("Escribe un título nuevo, distinto de los anteriores.")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]


def clean(text: str) -> str | None:
    """Primera línea no vacía, sin viñetas, prefijos tipo "Título:" ni comillas. None si no sirve."""
    line = next((" ".join(ln.split()) for ln in text.splitlines() if ln.strip()), "")
    line = _PREFIX.sub("", line.strip(" *•-"))
    line = line.strip(_QUOTES + " *").strip()
    return line if 0 < len(line) <= MAX_TITLE else None
