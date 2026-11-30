"""Escena activa de OBS por obs-websocket v5. Si OBS no está, el resto sigue sin escena y reintenta."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import simpleobsws

log = logging.getLogger(__name__)

RETRY_S = (5, 10, 30, 60)


class ObsScene:
    def __init__(self, url: str, password: str, on_change: Callable[[], None],
                 notify: Callable[[str, str], None]):
        self.url, self.password = url, password
        self.on_change = on_change  # se llama al cambiar la escena (o al perder OBS)
        self.notify = notify  # (nivel, texto) para alertas
        self.scene: str | None = None

    def _set(self, scene: str | None) -> None:
        if scene != self.scene:
            self.scene = scene
            self.on_change()

    async def run(self) -> None:
        failures = 0
        while True:
            ws = simpleobsws.WebSocketClient(url=self.url, password=self.password)
            try:
                await ws.connect()
                if not await ws.wait_until_identified(timeout=5):
                    raise ConnectionError("OBS no aceptó la conexión (¿contraseña de OBS_WEBSOCKET_PASSWORD?)")

                async def changed(data):
                    self._set((data or {}).get("sceneName"))

                ws.register_event_callback(changed, "CurrentProgramSceneChanged")
                r = await ws.call(simpleobsws.Request("GetCurrentProgramScene"))
                if not r.ok():
                    raise ConnectionError(f"GetCurrentProgramScene falló: {r.requestStatus.comment}")
                self._set(r.responseData.get("sceneName") or r.responseData.get("currentProgramSceneName"))
                self.notify("info", f"conectado a OBS: escena {self.scene!r}")
                failures = 0
                while ws.ws_open:
                    await asyncio.sleep(2)
                self.notify("error", "se perdió la conexión con OBS: sigo solo con los procesos")
                failures = 1  # ya avisado: los reintentos no vuelven a avisar
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if failures == 0:
                    self.notify("error", f"no pude conectar con OBS en {self.url}: {e!r}. "
                                         "Sigo solo con los procesos y reintento en segundo plano")
                failures += 1
            finally:
                self._set(None)
                try:
                    await ws.disconnect()
                except Exception:
                    pass
            await asyncio.sleep(RETRY_S[min(failures, len(RETRY_S) - 1)])
