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
    p.add_argument("comando", nargs="?", choices=["auth-canal", "auth-spotify"],
                   help="auth-canal: autoriza la cuenta del canal para que el bot cambie la categoría y el título, "
                        "y dé y quite VIP si [vip] está activado (una vez); "
                        "auth-spotify: conecta tu cuenta de Spotify para las peticiones de canciones (una vez)")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    path = Path(args.config).resolve()
    if not path.exists():
        raise SystemExit(f"no existe {path}. Copia config.example.toml a config.toml y rellénalo.")
    cfg = load_config(path)
    if args.comando == "auth-spotify":
        from .spotify import authorize, redirect_uri

        s = cfg.spotify
        if not s.client_id:
            raise SystemExit("falta client_id en [spotify] de config.toml: crea la app en https://developer.spotify.com/dashboard")
        token = path.parent / s.token_file
        print(f"Se abre el navegador: inicia sesión con tu cuenta de Spotify (Premium). La app de Spotify debe "
              f"tener exactamente esta URL de redirección: {redirect_uri(s.puerto)}")
        authorize(s.client_id, s.puerto, token)
        print(f"Listo: token guardado en {token}. Pon enabled = true en [spotify] de config.toml.")
        return
    if not cfg.twitch.client_secret:
        raise SystemExit(f"falta el Client Secret: ponlo en {path.parent / '.env'} como TWITCH_CLIENT_SECRET=...")
    if args.comando == "auth-canal":
        from .twitch_io import authorize_channel

        token = path.parent / cfg.categoria.token_file
        print("Se abre el navegador: inicia sesión con la CUENTA DEL CANAL, no con la del bot.")
        login = asyncio.run(authorize_channel(cfg.twitch, token, vips=cfg.vip.enabled))
        extra = " con permiso para dar y quitar VIP" if cfg.vip.enabled else ""
        print(f"Listo: token de {login}{extra} guardado en {token}. Pon enabled = true en [categoria] de config.toml "
              "si quieres la categoría automática.")
        return
    try:
        asyncio.run(App(cfg, path.parent).run())
    except KeyboardInterrupt:
        pass
