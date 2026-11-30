import asyncio
import math

import httpx

from papoibot.policy import NINGUNA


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
