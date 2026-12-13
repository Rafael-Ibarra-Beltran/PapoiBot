import asyncio
import math

import httpx

from papoibot.policy import NINGUNA
from papoibot.spotify import SpotifyError, Track


class FakeLLM:
    """LLM falso: tokeniza por los 4 primeros caracteres; ids estables por string.

    Por defecto responde según palabras clave en lo que hay a partir de "MENSAJE OBJETIVO".
    contagious=True mira todo el prompt de usuario (contexto incluido), como un modelo al que
    un insulto anterior en el contexto le hace marcar también el mensaje inocente.
    """

    def __init__(self, logprobs_by_label: dict[str, float] | None = None, keywords: dict[str, str] | None = None):
        self.vocab: dict[str, int] = {}
        self.logprobs_by_label = logprobs_by_label
        self.keywords = keywords or {"idiota": "insulto", "pack": "sexual"}
        self.fail = False
        self.status: int | None = None  # responde con este código HTTP
        self.status_only_with_context = False  # ...solo si el prompt lleva chat reciente (contexto que no cabe)
        self.delay = 0.0
        self.contagious = False
        self.prompts: list[str] = []
        self.generated: list[str] = []  # respuestas de generate(), en orden
        self.gen_prompts: list[str] = []

    def _id(self, tok: str) -> int:
        return self.vocab.setdefault(tok, len(self.vocab) + 1)

    async def health(self) -> bool:
        return True

    async def close(self) -> None:
        pass

    async def tokenize(self, text: str) -> list[int]:
        return [self._id(text.strip().lower()[:4])]

    async def generate(self, prompt, max_tokens=80, temperature=0.9):
        if self.fail:
            raise httpx.ConnectError("caído")
        self.gen_prompts.append(prompt)
        return self.generated.pop(0) if self.generated else "Título de prueba"

    async def apply_template(self, messages):
        return messages[0]["content"] + "\n<<USUARIO>>\n" + messages[1]["content"]

    async def first_token_logprobs(self, prompt, n_probs):
        if self.fail:
            raise httpx.ConnectError("caído")
        if self.status and (not self.status_only_with_context or "Chat reciente" in prompt):
            req = httpx.Request("POST", "http://llm/completion")
            raise httpx.HTTPStatusError("rechazado", request=req, response=httpx.Response(self.status, request=req))
        if self.delay:
            await asyncio.sleep(self.delay)
        self.prompts.append(prompt)
        if self.logprobs_by_label is not None:
            dist = self.logprobs_by_label
        else:
            user = prompt.split("<<USUARIO>>", 1)[-1]
            target = user if self.contagious else prompt.rsplit("MENSAJE OBJETIVO", 1)[1]
            label = next((lab for kw, lab in self.keywords.items() if kw in target), NINGUNA)
            dist = {label: math.log(0.99), NINGUNA if label != NINGUNA else "insulto": math.log(0.01)}
        return {self._id(lab[:4]): lp for lab, lp in dist.items()}, {"prompt_n": 10, "cache_n": 90}


def track(name, artists="Artista", uri=None, duration_ms=200_000, explicit=False):
    return Track(uri=uri or f"spotify:track:{name.lower().replace(' ', '')}", name=name, artists=artists,
                 duration_ms=duration_ms, explicit=explicit, url=f"https://open.spotify.com/track/{name}")


class FakeSpotify:
    """Spotify falso: search busca por texto exacto en minúsculas; la cola crece con add_to_queue."""

    def __init__(self, *tracks: Track):
        self.by_query = {t.name.lower(): t for t in tracks}
        self.by_uri = {t.uri: t for t in tracks}
        self.playing: Track | None = None
        self.upcoming: list[Track] = []
        self.calls: list[str] = []
        self.searches: list[str] = []
        self.error: Exception | None = None  # lo lanza cualquier llamada
        self.closed = False
        self.lag = False  # True: lo añadido no aparece en queue(), como Spotify justo después de añadirlo

    def _check(self):
        if self.error:
            raise self.error

    def authorized(self):
        return True

    async def close(self):
        self.closed = True

    async def search(self, query, limit=10):
        self._check()
        self.searches.append(query)
        found = self.by_query.get(query.lower())
        return [found] if found else []

    async def track(self, track_id):
        self._check()
        return self.by_uri.get(f"spotify:track:{track_id}")

    async def queue(self):
        self._check()
        return self.playing, list(self.upcoming)

    async def current(self):
        self._check()
        return self.playing

    async def add_to_queue(self, uri):
        self._check()
        if not self.lag:
            self.upcoming.append(self.by_uri[uri])
        self.calls.append(f"queue {uri}")

    async def _control(self, name):
        self._check()
        self.calls.append(name)

    async def next(self):
        await self._control("next")

    async def previous(self):
        await self._control("previous")

    async def pause(self):
        await self._control("pause")

    async def play(self):
        await self._control("play")

    async def volume(self, percent):
        await self._control(f"volume {percent}")


def no_device():
    return SpotifyError(404, "Player command failed: No active device found", "NO_ACTIVE_DEVICE")
