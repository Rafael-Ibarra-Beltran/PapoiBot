"""Configuración local (config.toml). Copia config.example.toml y rellénalo."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel


class TwitchConfig(BaseModel):
    client_id: str
    client_secret: str
    channel: str  # login del canal a moderar
    token_file: str = ".tokens.json"


class LLMConfig(BaseModel):
    url: str = "http://127.0.0.1:8091"
    timeout_s: float = 3.0


class BotConfig(BaseModel):
    shadow: bool = True  # arranca sin borrar ni dar timeouts: solo registra
    policy: str = "policy.yaml"
    db: str = "papoibot.db"
    false_positives_file: str = "eval/falsos_positivos.jsonl"
    max_queue_age_s: float = 3.0  # si un mensaje espera más, se deja pasar (fallo abierto)
    # Peticiones al modelo a la vez; igual a PAPOI_PARALLEL de scripts/serve.sh. Con 1 cada mensaje reutiliza
    # mejor la caché del anterior: medido, más rápido y con más capacidad que 2 (eval/run_eval.py --bench).
    workers: int = 1
    channel_context: int = 15  # líneas del chat que ve el modelo como mínimo
    channel_context_extra: int = 7  # contexto por bloques: hasta 15+7 líneas, para reutilizar la caché (0 = ventana fija)
    author_window_s: float = 30
    author_context: int = 5
    retention_days: int = 30
    discord_webhook: str = ""
    chat: bool = True  # el bot escribe en el chat: respuestas a !papoi, avisos de borrado, arranque y caídas
    chat_log_dir: str = "logs/chat"  # registro de todo el chat (un .jsonl por día), retention_days
    automod: bool = True  # revisar los mensajes que AutoMod retiene (requiere el permiso moderator:manage:automod)


class Config(BaseModel):
    twitch: TwitchConfig
    llm: LLMConfig = LLMConfig()
    bot: BotConfig = BotConfig()


SECRET_VAR = "TWITCH_CLIENT_SECRET"


def _read_secret(env_file: Path) -> str:
    """El secreto sale del entorno o de un .env junto a config.toml (KEY=valor por línea)."""
    if os.environ.get(SECRET_VAR):
        return os.environ[SECRET_VAR]
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == SECRET_VAR:
                return value.strip().strip("\"'")
    return ""


def load_config(path: str | Path) -> Config:
    path = Path(path)
    with open(path, "rb") as f:
        data = tomllib.load(f)
    if secret := _read_secret(path.parent / ".env"):
        data.setdefault("twitch", {})["client_secret"] = secret
    return Config.model_validate(data)
