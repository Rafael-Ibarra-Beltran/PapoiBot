"""Comandos de chat para mods y broadcaster (nadie más puede usarlos): !papoi <comando>."""

from __future__ import annotations

PREFIX = "!papoi"
HELP = (
    "comandos: !papoi status | stats | shadow on|off | undo <usuario> | perdonar <usuario> | "
    "strikes <usuario> | confiar <usuario> | desconfiar <usuario> | categoria [nombre|auto] | titulo [texto|generar [idea]|ok] | "
    "cmd add|edit|del|list !nombre [texto] | vip [usuario|excluir|incluir|olvidar usuario] | reload"
)


def parse_command(text: str) -> tuple[str, list[str]] | None:
    parts = text.strip().split()
    if not parts or parts[0].lower() != PREFIX:
        return None
    if len(parts) == 1:
        return "status", []
    return parts[1].lower(), [p.lstrip("@") for p in parts[2:]]
