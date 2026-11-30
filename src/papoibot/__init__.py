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
    p.add_argument("comando", nargs="?", choices=["auth-canal"],
                   help="auth-canal: autoriza la cuenta del canal para que el bot cambie la categoría (una vez)")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    path = Path(args.config).resolve()
    if not path.exists():
        raise SystemExit(f"no existe {path}. Copia config.example.toml a config.toml y rellénalo.")
    cfg = load_config(path)
    if not cfg.twitch.client_secret:
        raise SystemExit(f"falta el Client Secret: ponlo en {path.parent / '.env'} como TWITCH_CLIENT_SECRET=...")
    if args.comando == "auth-canal":
        from .twitch_io import authorize_channel

        token = path.parent / cfg.categoria.token_file
        print("Se abre el navegador: inicia sesión con la CUENTA DEL CANAL, no con la del bot.")
        login = asyncio.run(authorize_channel(cfg.twitch, token))
        print(f"Listo: token de {login} guardado en {token}. Pon enabled = true en [categoria] de config.toml.")
        return
    try:
        asyncio.run(App(cfg, path.parent).run())
    except KeyboardInterrupt:
        pass
