"""Capa anti-evasión: normaliza el texto antes de pasarlo al modelo.

No decide nada por sí misma: produce una versión "limpia" del mensaje que el
modelo recibe junto al original, para que trucos como leetspeak, letras de
otros alfabetos, separadores o caracteres invisibles no oculten la intención.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Caracteres invisibles o de formato usados para partir palabras sin que se note.
_INVISIBLES = re.compile(
    "[­͏؜ᅟᅠ឴឵᠋-᠏​-‏"
    "‪-‮⁠-⁯ㅤ︀-️﻿ﾠ\U000e0000-\U000e007f]"
)

# Letras cirílicas/griegas (ya en minúscula) que se ven como latinas.
_CONFUSABLES = str.maketrans({
    "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o",
    "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "і": "i", "ї": "i", "ј": "j",
    "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w", "һ": "h", "ӏ": "l", "ɡ": "g", "ո": "n",
    "α": "a", "β": "b", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "η": "n", "ω": "w", "ѵ": "v", "ʀ": "r", "ʏ": "y",
})

# Sustituciones de leetspeak; solo se aplican dentro de palabras que tienen letras.
_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g",
    "@": "a", "$": "s", "€": "e",
})
_LEET_BETWEEN_LETTERS = re.compile(r"(?<=[a-zñ])[!|](?=[a-zñ])")

# Letras sueltas separadas por espacios o símbolos: "p.e.n.d.e.j.o", "i d i o t a".
_SPACED_LETTERS = re.compile(r"(?<![\w])(?:[a-zñ0-9@$](?:[\s._\-*·•|/\\,+~]+)){2,}[a-zñ0-9@$](?![\w])")
_SEPARATORS = re.compile(r"[\s._\-*·•|/\\,+~]+")

_REPEATS = re.compile(r"(.)\1{2,}")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Normalized:
    original: str
    normalized: str

    @property
    def changed(self) -> bool:
        """True si la normalización revela algo distinto a minúsculas y espacios."""
        return self.normalized != _SPACES.sub(" ", self.original.lower()).strip()


def _strip_marks(text: str) -> str:
    """Quita acentos y marcas combinadas (incluido texto "zalgo"), conservando la ñ."""
    out: list[str] = []
    for ch in unicodedata.normalize("NFD", text):
        if unicodedata.category(ch) == "Mn":
            if ch == "̃" and out and out[-1] == "n":
                out.append(ch)
            continue
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def _deleet_word(word: str) -> str:
    if not any(c.isalpha() for c in word):
        return word  # "100", "1v1" se queda... salvo si tiene letras
    return word.translate(_LEET)


def normalize(text: str) -> Normalized:
    t = _INVISIBLES.sub("", text)
    t = unicodedata.normalize("NFKC", t)  # 𝐩𝐞𝐧, ｐｅｎ → pen
    t = t.lower().translate(_CONFUSABLES)
    t = _strip_marks(t)
    t = _SPACED_LETTERS.sub(lambda m: _SEPARATORS.sub("", m.group(0)), t)
    t = _LEET_BETWEEN_LETTERS.sub("i", t)
    t = " ".join(_deleet_word(w) for w in t.split())
    t = _REPEATS.sub(r"\1", t)
    t = _SPACES.sub(" ", t).strip()
    return Normalized(original=text, normalized=t)
