"""Avisos para los mods: terminal siempre, Discord si hay webhook."""

from __future__ import annotations

import asyncio
import logging

import httpx
from rich.console import Console
from rich.markup import escape

log = logging.getLogger(__name__)

STYLES = {"info": "cyan", "aviso": "yellow", "borrar": "red", "error": "bold red", "sombra": "magenta"}


class Alerts:
    def __init__(self, discord_webhook: str = "", console: Console | None = None):
        self.console = console or Console()
        self.webhook = discord_webhook
        self._http = httpx.AsyncClient(timeout=5) if discord_webhook else None
        self._tasks: set[asyncio.Task] = set()

    def send(self, level: str, text: str, *, discord: bool | None = None) -> None:
        """discord=None: se envía todo menos "info"."""
        if discord is None:
            discord = level != "info"
        # escape(): el texto trae mensajes del chat; "[/]" u otros tags romperían rich
        self.console.print(f"[{STYLES.get(level, 'white')}]\\[{level}][/] {escape(text)}", highlight=False)
        if self._http and discord:
            task = asyncio.create_task(self._discord(f"**[{level}]** {text}"))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _discord(self, content: str) -> None:
        try:
            r = await self._http.post(
                self.webhook,
                # sin menciones: un mensaje con @everyone no debe notificar a nadie
                json={"content": content[:1900], "allowed_mentions": {"parse": []}},
            )
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("no se pudo enviar a Discord: %s", e)

    async def close(self) -> None:
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._http:
            await self._http.aclose()
