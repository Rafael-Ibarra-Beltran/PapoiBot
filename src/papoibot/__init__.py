"""PapoiBot: moderación del chat de Twitch con un modelo local."""

import argparse
import asyncio
import logging
from pathlib import Path


def main() -> None:
    from .app import App
    from .config import load_config

    p = argparse.ArgumentParser(prog="papoibot", description=__doc__)
    p.add_argument("--config", default="config.toml", help="ruta a config.toml")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    path = Path(args.config).resolve()
    if not path.exists():
        raise SystemExit(f"no existe {path}. Copia config.example.toml a config.toml y rellénalo.")
    cfg = load_config(path)
    if not cfg.twitch.client_secret:
        raise SystemExit(f"falta el Client Secret: ponlo en {path.parent / '.env'} como TWITCH_CLIENT_SECRET=...")
    try:
        asyncio.run(App(cfg, path.parent).run())
    except KeyboardInterrupt:
        pass
