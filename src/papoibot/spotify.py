"""Cliente de la Web API de Spotify: autorización PKCE, búsqueda y control de la reproducción.

La app de Spotify es de nivel Personal (dueño con Premium). PKCE no usa secreto: basta el Client ID.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_URL = "https://api.spotify.com/v1"
SCOPES = "user-read-playback-state user-modify-playback-state"  # leer la cola y lo que suena; encolar y controlar
AUTH_TIMEOUT_S = 300
REFRESH_MARGIN_S = 60  # el token dura 1 h: se renueva un minuto antes
REAUTH = "ejecuta 'papoibot auth-spotify'"


class SpotifyError(Exception):
    """Spotify rechazó la petición. message y reason son los de su API (en inglés, pueden venir vacíos)."""

    def __init__(self, status: int, message: str = "", reason: str = ""):
        super().__init__(f"{status} {message or reason}".strip())
        self.status, self.message, self.reason = status, message, reason


class SpotifyAuthError(Exception):
    """Falta el token o Spotify ya no lo acepta: hay que volver a autorizar."""


@dataclass(frozen=True)
class Track:
    uri: str
    name: str
    artists: str = ""
    duration_ms: int = 0
    explicit: bool = False
    url: str = ""

    @property
    def label(self) -> str:
        return f"{self.name} — {self.artists}" if self.artists else self.name

    @classmethod
    def from_api(cls, item: dict) -> Track:
        """Canción o episodio de podcast (en la cola puede haber de los dos)."""
        artists = ", ".join(a.get("name", "") for a in item.get("artists") or [])
        return cls(uri=item.get("uri", ""), name=item.get("name") or "?",
                   artists=artists or (item.get("show") or {}).get("name", ""),
                   duration_ms=item.get("duration_ms") or 0, explicit=bool(item.get("explicit")),
                   url=(item.get("external_urls") or {}).get("spotify", ""))


def redirect_uri(port: int) -> str:
    """Spotify solo acepta http en loopback con IP explícita: 127.0.0.1, nunca localhost."""
    return f"http://127.0.0.1:{port}/callback"


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, code_challenge S256). El verifier tiene 86 caracteres (Spotify pide de 43 a 128)."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _tokens(resp: dict, old_refresh: str, now: float) -> dict:
    """Spotify no siempre manda un refresh_token nuevo; si lo manda, el anterior deja de valer."""
    return {"access_token": resp["access_token"], "refresh_token": resp.get("refresh_token") or old_refresh,
            "expires_at": now + float(resp.get("expires_in", 3600))}


def _save(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)


def authorize(client_id: str, port: int, token_path: Path, *,
              open_browser: Callable[[str], object] = webbrowser.open) -> None:
    """papoibot auth-spotify: abre el navegador, espera la redirección en 127.0.0.1 y guarda el token."""
    redirect = redirect_uri(port)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": redirect, "scope": SCOPES,
        "code_challenge_method": "S256", "code_challenge": challenge, "state": state,
    })
    try:
        server = HTTPServer(("127.0.0.1", port), _CallbackHandler)
    except OSError as e:
        raise SystemExit(f"no pude usar el puerto {port} ({e}): cambia 'puerto' en [spotify] y la URL de "
                         "redirección de la app de Spotify") from e
    print(f"Si no se abre el navegador, entra a esta dirección:\n{url}")
    open_browser(url)
    with server:
        params = _wait_for_callback(server)
    if params.get("state") != state:
        raise SystemExit("la respuesta no corresponde a esta autorización: vuelve a ejecutar 'papoibot auth-spotify'")
    if "code" not in params:
        raise SystemExit(f"Spotify no dio permiso: {params.get('error', 'sin código')}")
    r = httpx.post(TOKEN_URL, timeout=15, data={
        "grant_type": "authorization_code", "code": params["code"], "redirect_uri": redirect,
        "client_id": client_id, "code_verifier": verifier,
    })
    if r.status_code != 200:
        raise SystemExit(f"Spotify rechazó el código ({r.status_code}): {r.text}")
    _save(Path(token_path), _tokens(r.json(), "", time.time()))


class _CallbackHandler(BaseHTTPRequestHandler):
    """Recibe la redirección de Spotify (/callback?code=...&state=...) y guarda sus parámetros en el servidor."""

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path != "/callback":
            self.send_error(404)
            return
        self.server.params = {k: v[0] for k, v in parse_qs(url.query).items()}
        ok = "code" in self.server.params
        body = ("Listo: ya puedes cerrar esta pestaña y volver a la terminal." if ok
                else "Spotify no dio permiso. Vuelve a la terminal.").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:  # sin líneas de acceso en la terminal
        pass


def _wait_for_callback(server: HTTPServer, timeout: float = AUTH_TIMEOUT_S) -> dict[str, str]:
    server.params = None
    deadline = time.monotonic() + timeout
    while server.params is None:
        left = deadline - time.monotonic()
        if left <= 0:
            raise SystemExit("pasaron 5 min sin respuesta de Spotify: vuelve a ejecutar 'papoibot auth-spotify'")
        server.timeout = left
        server.handle_request()
    return server.params


class Spotify:
    """Cliente asíncrono. El token se lee del archivo en el primer uso y se renueva solo cada hora."""

    def __init__(self, client_id: str, token_path: str | Path, *, http: httpx.AsyncClient | None = None,
                 clock: Callable[[], float] = time.time):
        self.client_id = client_id
        self.token_path = Path(token_path)
        self.http = http or httpx.AsyncClient(timeout=10)
        self.clock = clock
        self._tok: dict | None = None
        self._lock = asyncio.Lock()

    def authorized(self) -> bool:
        return self.token_path.exists()

    async def close(self) -> None:
        await self.http.aclose()

    async def _access_token(self, stale: str | None = None) -> str:
        """Token vigente. stale: el que Spotify acaba de rechazar (se renueva si nadie lo hizo ya)."""
        async with self._lock:
            if self._tok is None:
                try:
                    self._tok = json.loads(self.token_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    raise SpotifyAuthError(f"falta autorizar Spotify: {REAUTH}") from e
            if self._tok.get("access_token") == stale or self.clock() >= self._tok.get("expires_at", 0) - REFRESH_MARGIN_S:
                await self._refresh()
            return self._tok["access_token"]

    async def _refresh(self) -> None:
        old = self._tok.get("refresh_token", "")
        r = await self.http.post(TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": old,
                                                  "client_id": self.client_id})
        if r.status_code in (400, 401):  # invalid_grant (caducó o se retiró el permiso) o invalid_client
            raise SpotifyAuthError(f"Spotify ya no acepta el permiso guardado ({r.text[:200]}): {REAUTH}")
        r.raise_for_status()
        self._tok = _tokens(r.json(), old, self.clock())
        _save(self.token_path, self._tok)

    async def _call(self, method: str, path: str, **kw) -> dict | None:
        token = await self._access_token()
        r = await self.http.request(method, API_URL + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        if r.status_code == 401:  # token rechazado antes de tiempo: se renueva una vez y se reintenta
            token = await self._access_token(stale=token)
            r = await self.http.request(method, API_URL + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        if r.status_code >= 400:
            try:
                err = r.json().get("error")
            except ValueError:
                err = None
            err = err if isinstance(err, dict) else {"message": str(err or "")}
            raise SpotifyError(r.status_code, err.get("message", ""), err.get("reason", ""))
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:  # algunos comandos del reproductor responden 200 con texto
            return None

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        """Canciones en el orden de Spotify. Con limit=1 su primer resultado cambia y a veces es otra canción del
        mismo artista (medido: "5 Seconds of Summer She Looks So Perfect" → Youngblood); con 10 (el máximo) no."""
        # Sin market: con token de usuario ya se usa el país de su cuenta, y market=from_token en la búsqueda
        # responde 403 "Insufficient client scope" (pediría user-read-private).
        data = await self._call("GET", "/search", params={"q": query[:250], "type": "track", "limit": limit})
        return [Track.from_api(i) for i in ((data or {}).get("tracks") or {}).get("items") or [] if i]

    async def track(self, track_id: str) -> Track | None:
        try:
            data = await self._call("GET", f"/tracks/{track_id}", params={"market": "from_token"})
        except SpotifyError as e:
            if e.status in (400, 404):  # id inválido o canción que no existe
                return None
            raise
        return Track.from_api(data) if data else None

    async def queue(self) -> tuple[Track | None, list[Track]]:
        """(lo que suena, lo que viene). Lo que viene incluye lo que sigue de la playlist o del autoplay."""
        data = await self._call("GET", "/me/player/queue") or {}
        current = data.get("currently_playing")
        return (Track.from_api(current) if current else None), [Track.from_api(i) for i in data.get("queue") or [] if i]

    async def current(self) -> Track | None:
        data = await self._call("GET", "/me/player/currently-playing",
                                params={"market": "from_token", "additional_types": "track,episode"})
        item = (data or {}).get("item")  # sin nada sonando: 204 o item null
        return Track.from_api(item) if item else None

    async def add_to_queue(self, uri: str) -> None:
        await self._call("POST", "/me/player/queue", params={"uri": uri})

    async def next(self) -> None:
        await self._call("POST", "/me/player/next")

    async def previous(self) -> None:
        await self._call("POST", "/me/player/previous")

    async def pause(self) -> None:
        await self._call("PUT", "/me/player/pause")

    async def play(self) -> None:
        await self._call("PUT", "/me/player/play")

    async def volume(self, percent: int) -> None:
        await self._call("PUT", "/me/player/volume", params={"volume_percent": percent})
