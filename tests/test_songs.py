import json
import time

import httpx
import pytest
from conftest import FakeSpotify, no_device, track

from papoibot.config import SpotifyConfig
from papoibot.context import ChatMsg
from papoibot.songs import SongRequests, best_match, is_song_link, parse_request, youtube_query
from papoibot.spotify import Spotify, SpotifyAuthError, SpotifyError, pkce_pair

TRACK_ID = "4uLU6hMCjMI75M1A2tKUQC"


# ---------- links y búsquedas ----------

@pytest.mark.parametrize("text, expected", [
    ("bohemian rhapsody", ("search", "bohemian rhapsody")),
    ("  la   bachata  ", ("search", "la bachata")),
    (f"https://open.spotify.com/track/{TRACK_ID}", ("track", TRACK_ID)),
    (f"https://open.spotify.com/intl-es/track/{TRACK_ID}?si=abc123", ("track", TRACK_ID)),
    (f"spotify:track:{TRACK_ID}", ("track", TRACK_ID)),
    ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", ("invalid", "")),
    ("https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3", ("invalid", "")),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", ("youtube", "dQw4w9WgXcQ")),
    ("https://www.youtube.com/watch?list=PL1&v=dQw4w9WgXcQ&t=10", ("youtube", "dQw4w9WgXcQ")),
    ("https://youtu.be/dQw4w9WgXcQ?si=x", ("youtube", "dQw4w9WgXcQ")),
    ("https://youtube.com/shorts/dQw4w9WgXcQ", ("youtube", "dQw4w9WgXcQ")),
    ("https://music.youtube.com/watch?v=dQw4w9WgXcQ&feature=share", ("youtube", "dQw4w9WgXcQ")),
    ("https://soundcloud.com/algo/cancion", ("invalid", "")),
    ("www.pagina-rara.com", ("invalid", "")),
])
def test_parse_request(text, expected):
    assert parse_request(text) == expected


@pytest.mark.parametrize("token, expected", [
    ("https://www.youtube.com/watch?v=X2BYmmTI04I&pp=ygUUc2hlIGxvb2tzIHNvIHBlcmZlY3TSBwkJ6ggBhyohjO8%3D", True),
    ("youtu.be/dQw4w9WgXcQ", True),
    ("https://music.youtube.com/watch?v=dQw4w9WgXcQ&feature=share", True),
    (f"https://open.spotify.com/intl-es/track/{TRACK_ID}?si=abc123", True),
    (f"spotify:track:{TRACK_ID}", True),
    ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", False),
    ("https://www.youtube.com/@canal", False),
    ("idiota.https://youtu.be/dQw4w9WgXcQ", False),  # texto pegado delante: se revisa
    ("https://soundcloud.com/algo/cancion", False),
    ("bohemian", False),
])
def test_is_song_link(token, expected):
    assert is_song_link(token) is expected


@pytest.mark.parametrize("title, channel, expected", [
    ("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "Rick Astley",
     "Rick Astley Never Gonna Give You Up"),
    ("Bad Bunny - DtMF [Letra]", "Bad Bunny", "Bad Bunny DtMF"),
    ("Blinding Lights", "The Weeknd - Topic", "The Weeknd Blinding Lights"),
    ("Shape of You (Official Music Video)", "EdSheeranVEVO", "EdSheeran Shape of You"),
    ("Daft Punk - One More Time | Lyrics", "Canal X", "Daft Punk One More Time"),
    ("Queen - Bohemian Rhapsody (Live Aid 1985)", "Queen", "Queen Bohemian Rhapsody (Live Aid 1985)"),
])
def test_youtube_query(title, channel, expected):
    assert youtube_query(title, channel) == expected


def test_best_match_prefers_the_song_named_in_the_query():
    """Spotify puede poner primero otra canción del mismo artista, u otra cuyo nombre sale en la búsqueda."""
    youngblood = track("Youngblood", "5 Seconds of Summer")
    perfect = track("She Looks So Perfect", "5 Seconds of Summer")
    assert best_match("5 Seconds of Summer She Looks So Perfect", [youngblood, perfect]) is perfect
    bad = track("Bad", "Michael Jackson")
    dtmf = track("DtMF", "Bad Bunny")
    assert best_match("bad bunny dtmf", [track("Si Veo a Tu Mamá", "Bad Bunny"), bad, dtmf]) is dtmf
    remaster = track("Bohemian Rhapsody - Remastered 2011", "Queen")
    assert best_match("queen bohemian rhapsody", [track("Otra", "Queen"), remaster]) is remaster
    scared = track("I’m Scared I’ll Never Sleep Again", "5 Seconds of Summer")
    assert best_match("I'll never sleep again 5 seconds of summer", [scared, youngblood]) is scared  # sin nombre exacto
    assert best_match("algo", []) is None


def test_pkce_pair():
    import base64
    import hashlib

    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


# ---------- cliente de la API ----------

class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def client(tmp_path, handler, *, expires_at=10_000.0, clock=None):
    path = tmp_path / "tok.json"
    path.write_text(json.dumps({"access_token": "A1", "refresh_token": "R1", "expires_at": expires_at}))
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Spotify("cid", path, http=http, clock=clock or Clock()), path


def refreshed(request, *, access="A2", refresh=None):
    form = dict(httpx.QueryParams(request.content.decode()))
    assert form["grant_type"] == "refresh_token" and form["client_id"] == "cid"
    body = {"access_token": access, "expires_in": 3600}
    if refresh:
        body["refresh_token"] = refresh
    return httpx.Response(200, json=body), form["refresh_token"]


async def test_search_sends_token_and_parses_track(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"tracks": {"items": [{
            "uri": f"spotify:track:{TRACK_ID}", "name": "Canción", "artists": [{"name": "A"}, {"name": "B"}],
            "duration_ms": 1000, "explicit": True, "external_urls": {"spotify": "https://open.spotify.com/x"}}]}})

    sp, _ = client(tmp_path, handler)
    [t] = await sp.search("algo")
    assert t.label == "Canción — A, B" and t.explicit and t.duration_ms == 1000
    req = seen[0]
    assert req.headers["Authorization"] == "Bearer A1"
    assert req.url.params["type"] == "track" and req.url.params["limit"] == "10" and req.url.params["q"] == "algo"
    assert "market" not in req.url.params  # market=from_token en la búsqueda da 403 sin user-read-private


async def test_expired_token_is_refreshed_and_rotated_refresh_token_saved(tmp_path):
    used = []

    def handler(request):
        if request.url.host == "accounts.spotify.com":
            resp, old = refreshed(request, refresh="R2")
            used.append(old)
            return resp
        assert request.headers["Authorization"] == "Bearer A2"
        return httpx.Response(204)

    clock = Clock(5000.0)
    sp, path = client(tmp_path, handler, expires_at=5030.0, clock=clock)  # caduca en 30 s: se renueva antes
    await sp.next()
    assert used == ["R1"]
    saved = json.loads(path.read_text())
    assert saved == {"access_token": "A2", "refresh_token": "R2", "expires_at": 8600.0}
    assert path.stat().st_mode & 0o777 == 0o600


async def test_refresh_without_new_refresh_token_keeps_old_one(tmp_path):
    def handler(request):
        if request.url.host == "accounts.spotify.com":
            return refreshed(request)[0]
        return httpx.Response(204)

    sp, path = client(tmp_path, handler, expires_at=0)
    await sp.pause()
    assert json.loads(path.read_text())["refresh_token"] == "R1"


async def test_401_refreshes_once_and_retries(tmp_path):
    calls = []

    def handler(request):
        if request.url.host == "accounts.spotify.com":
            calls.append("refresh")
            return refreshed(request)[0]
        calls.append(request.headers["Authorization"])
        if request.headers["Authorization"] == "Bearer A1":
            return httpx.Response(401, json={"error": {"status": 401, "message": "The access token expired"}})
        return httpx.Response(204)

    sp, _ = client(tmp_path, handler)
    await sp.add_to_queue("spotify:track:x")
    assert calls == ["Bearer A1", "refresh", "Bearer A2"]


async def test_refresh_rejected_asks_to_authorize_again(tmp_path):
    def handler(request):
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Refresh token revoked"})
        return httpx.Response(204)

    sp, _ = client(tmp_path, handler, expires_at=0)
    with pytest.raises(SpotifyAuthError, match="auth-spotify"):
        await sp.next()


async def test_missing_token_file(tmp_path):
    sp = Spotify("cid", tmp_path / "no.json", http=httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(204))))
    assert not sp.authorized()
    with pytest.raises(SpotifyAuthError, match="auth-spotify"):
        await sp.next()


async def test_api_errors_carry_status_message_and_reason(tmp_path):
    def handler(request):
        return httpx.Response(404, json={"error": {"status": 404, "message": "No active device found",
                                                   "reason": "NO_ACTIVE_DEVICE"}})

    sp, _ = client(tmp_path, handler)
    with pytest.raises(SpotifyError) as e:
        await sp.play()
    assert (e.value.status, e.value.message, e.value.reason) == (404, "No active device found", "NO_ACTIVE_DEVICE")


async def test_nothing_playing(tmp_path):
    responses = [httpx.Response(204), httpx.Response(200, json={"is_playing": False, "item": None})]
    sp, _ = client(tmp_path, lambda r: responses.pop(0))
    assert await sp.current() is None
    assert await sp.current() is None


async def test_unknown_track_id_is_none(tmp_path):
    sp, _ = client(tmp_path, lambda r: httpx.Response(400, json={"error": {"status": 400, "message": "invalid id"}}))
    assert await sp.track("x") is None


async def test_queue_includes_episodes(tmp_path):
    def handler(request):
        return httpx.Response(200, json={
            "currently_playing": {"uri": "spotify:track:a", "name": "A", "artists": [{"name": "X"}]},
            "queue": [{"uri": "spotify:episode:e", "name": "Ep. 1", "show": {"name": "Podcast"}}]})

    sp, _ = client(tmp_path, handler)
    current, upcoming = await sp.queue()
    assert current.label == "A — X" and [t.label for t in upcoming] == ["Ep. 1 — Podcast"]


# ---------- !sr y controles ----------

def viewer(user="u1", login="pepe"):
    return ChatMsg(id="m", user_id=user, login=login, text="", ts=time.monotonic())


def moderator():
    return ChatMsg(id="m", user_id="m1", login="mod", text="", ts=time.monotonic(), badges=frozenset({"moderator"}))


class Songs:
    def __init__(self, *tracks, live=True, oembed=None, **cfg):
        self.chat: list[str] = []
        self.alerts: list[tuple[str, str]] = []
        self.live = live
        self.clock = Clock()
        self.spotify = FakeSpotify(*tracks)
        self.oembed_calls = []

        def youtube(request):
            self.oembed_calls.append(request.url.params["url"])
            return oembed(request) if oembed else httpx.Response(404)

        self.sr = SongRequests(SpotifyConfig(enabled=True, **cfg), self.spotify, say=self.chat.append,
                               alert=lambda level, text: self.alerts.append((level, text)),
                               is_live=lambda: self.live, clock=self.clock,
                               http=httpx.AsyncClient(transport=httpx.MockTransport(youtube)))
        self.sr.attempt_gap_s = 0  # cada prueba manda varios !sr seguidos; la espera entre intentos tiene la suya

    async def __call__(self, cmd, query="", who=None, args=None):
        before = len(self.chat)
        await self.sr.handle(cmd, who or viewer(), args if args is not None else query.split(), query)
        return self.chat[before:]


async def test_request_by_search_is_queued_and_announced():
    s = Songs(track("Bohemian Rhapsody", "Queen"))
    assert await s("sr", "bohemian rhapsody") == ["🎵 @pepe añadió Bohemian Rhapsody — Queen"]
    assert s.spotify.calls == ["queue spotify:track:bohemianrhapsody"]


async def test_request_not_found_does_not_repeat_the_text():
    s = Songs()
    assert await s("sr", "algo feo") == ["@pepe no encontré esa canción en Spotify"]


async def test_request_by_spotify_link():
    t = track("Canción", uri=f"spotify:track:{TRACK_ID}")
    s = Songs(t)
    assert await s("sr", f"https://open.spotify.com/intl-es/track/{TRACK_ID}?si=1") == ["🎵 @pepe añadió Canción — Artista"]
    assert s.spotify.searches == []


async def test_request_by_youtube_link_searches_its_title():
    s = Songs(track("Rick Astley Never Gonna Give You Up", "Rick Astley"),
              oembed=lambda r: httpx.Response(200, json={
                  "title": "Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)",
                  "author_name": "Rick Astley"}))
    reply = await s("sr", "https://youtu.be/dQw4w9WgXcQ")
    assert reply == ["🎵 @pepe añadió Rick Astley Never Gonna Give You Up — Rick Astley"]
    assert s.oembed_calls == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]
    assert s.spotify.searches == ["Rick Astley Never Gonna Give You Up"]


async def test_youtube_video_that_does_not_exist():
    s = Songs()
    assert await s("sr", "https://youtu.be/dQw4w9WgXcQ") == ["@pepe no encontré esa canción en Spotify"]
    assert s.spotify.searches == []


async def test_other_links_are_rejected():
    s = Songs()
    assert "solo acepto canciones" in (await s("sr", "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"))[0]
    assert s.spotify.calls == []


async def test_usage_without_text():
    s = Songs()
    assert "uso: !sr" in (await s("sr", ""))[0]


async def test_per_user_cooldown():
    s = Songs(track("Uno"), track("Dos"), track("Tres"), cooldown_s=60)
    assert "añadió Uno" in (await s("sr", "uno"))[0]
    assert await s("sr", "dos") == ["@pepe espera 1 min para pedir otra canción"]
    assert "añadió Dos" in (await s("sr", "dos", who=viewer("u2", "ana")))[0]  # otra persona no espera
    s.clock.t += 61
    assert "añadió Tres" in (await s("sr", "tres"))[0]


async def test_wait_message_once_per_cooldown():
    s = Songs(track("Uno"), track("Dos"), cooldown_s=60)
    await s("sr", "uno")
    assert await s("sr", "dos") == ["@pepe espera 1 min para pedir otra canción"]
    assert await s("sr", "dos") == []  # sin repetir el aviso
    s.clock.t += 61
    assert "añadió Dos" in (await s("sr", "dos"))[0]


async def test_rapid_attempts_from_one_viewer_are_ignored():
    """Spam de !sr: un intento cada attempt_gap_s llega a Spotify y tiene respuesta; el resto se ignora."""
    s = Songs(track("Uno"), cooldown_s=60)
    s.sr.attempt_gap_s = 5
    for _ in range(5):
        await s("sr", "no existe")
    assert s.spotify.searches == ["no existe"] and s.chat == ["@pepe no encontré esa canción en Spotify"]
    assert await s("sr", "") == []  # tampoco el mensaje de uso
    s.clock.t += 5
    assert "añadió Uno" in (await s("sr", "uno"))[0]  # un intento fallido no empieza la espera larga


async def test_failed_request_does_not_start_the_cooldown():
    s = Songs(track("Uno"), cooldown_s=60)
    await s("sr", "no existe")
    assert "añadió Uno" in (await s("sr", "uno"))[0]


async def test_max_pending_per_user_frees_up_when_they_play():
    s = Songs(track("Uno"), track("Dos"), track("Tres"), cooldown_s=0, max_por_usuario=2)
    await s("sr", "uno")
    await s("sr", "dos")
    assert await s("sr", "tres") == ["@pepe ya tienes 2 canciones en la cola: espera a que suenen"]
    s.spotify.playing = s.spotify.upcoming.pop(0)  # suena "Uno": ya no cuenta
    assert "añadió Tres" in (await s("sr", "tres"))[0]


async def test_mods_skip_limits_and_filters():
    s = Songs(track("Larga", duration_ms=900_000), track("Explícita", explicit=True), max_por_usuario=1)
    assert "dura más de 10 min" in (await s("sr", "larga"))[0]
    assert "es explícita" in (await s("sr", "explícita"))[0]
    assert "añadió Larga" in (await s("sr", "larga", who=moderator()))[0]
    assert "añadió Explícita" in (await s("sr", "explícita", who=moderator()))[0]
    assert len(s.spotify.calls) == 2


async def test_explicit_allowed_by_config():
    s = Songs(track("Explícita", explicit=True), explicitas=True)
    assert "añadió" in (await s("sr", "explícita"))[0]


async def test_duplicates_are_not_queued():
    s = Songs(track("Uno"), track("Dos"), cooldown_s=0)
    await s("sr", "uno")
    assert await s("sr", "uno", who=viewer("u2", "ana")) == ["@ana Uno — Artista ya está en la cola"]
    s.spotify.playing = track("Dos")
    assert await s("sr", "dos") == ["@pepe Dos — Artista está sonando ahora mismo"]
    assert len(s.spotify.calls) == 1


async def test_just_added_counts_as_queued_while_spotify_catches_up():
    """Medido con Spotify real: la cola que devuelve no incluye al momento lo que se acaba de añadir."""
    s = Songs(track("Uno"), track("Dos"), cooldown_s=0, max_por_usuario=1)
    s.spotify.lag = True
    await s("sr", "uno")
    assert await s("sr", "uno", who=viewer("u2", "ana")) == ["@ana Uno — Artista ya está en la cola"]
    assert "ya tienes 1 canción" in (await s("sr", "dos"))[0]
    s.clock.t += 31  # pasado el margen sin aparecer en la cola: ya sonó o se saltó
    assert "añadió Dos" in (await s("sr", "dos"))[0]
    assert len(s.spotify.calls) == 2


async def test_closed_and_offline():
    s = Songs(track("Uno"), live=False)
    assert await s("sr", "uno") == ["Las peticiones de canciones solo funcionan en directo"]
    assert "añadió" in (await s("sr", "uno", who=moderator()))[0]  # los mods sí
    s.live = True
    assert "cerradas" in (await s("sr", "off", who=moderator()))[0]
    assert await s("sr", "uno") == ["Las peticiones de canciones están cerradas"]
    assert "abiertas" in (await s("sr", "on", who=moderator()))[0]
    assert await s("sr", "off") == ["@pepe no encontré esa canción en Spotify"]  # un viewer no las cierra


async def test_offline_requests_allowed_by_config():
    s = Songs(track("Uno"), live=False, solo_en_directo=False)
    assert "añadió" in (await s("sr", "uno"))[0]


async def test_now_playing_and_queue_show_who_asked():
    s = Songs(track("Uno"), track("Dos"), cooldown_s=0)
    assert await s("song") == ["No suena nada en Spotify"]
    assert await s("queue") == ["La cola está vacía"]
    await s("sr", "uno")
    s.spotify.upcoming.append(track("De la playlist"))
    assert await s("queue") == ["Siguen: 1. Uno — Artista (pepe) | 2. De la playlist — Artista"]
    s.spotify.playing = s.spotify.upcoming.pop(0)
    assert await s("song") == ["🎵 Suena: Uno — Artista (pedida por pepe) https://open.spotify.com/track/Uno"]


async def test_controls():
    s = Songs()
    assert await s("skip") == ["⏭️ Siguiente canción"]
    assert await s("pause") == ["⏸️ Música en pausa"]
    assert await s("play") == ["▶️ Música reanudada"]
    assert await s("prev") == ["⏮️ Canción anterior"]
    assert await s("volume", "35") == ["🔊 Volumen de Spotify: 35 %"]
    assert await s("volume", "150") == ["uso: !volumen 0-100"]
    assert await s("volume", "") == ["uso: !volumen 0-100"]
    assert s.spotify.calls == ["next", "pause", "play", "previous", "volume 35"]


async def test_spotify_errors_are_explained():
    s = Songs(track("Uno"))
    s.spotify.error = no_device()
    assert await s("skip") == ["Spotify no tiene ningún dispositivo activo: hay que abrirlo y darle play"]
    s.spotify.error = SpotifyError(403, "Player command failed: Restriction violated")
    assert await s("pause") == ["Spotify no pudo hacerlo (Player command failed: Restriction violated)"]
    assert await s("sr", "uno") == ["Spotify no respondió, inténtalo en un rato"]
    s.spotify.error = SpotifyAuthError("falta autorizar Spotify: ejecuta 'papoibot auth-spotify'")
    assert await s("song") == ["Spotify no está conectado ahora mismo"]
    assert s.alerts[-1] == ("error", "falta autorizar Spotify: ejecuta 'papoibot auth-spotify'")
    s.spotify.error = httpx.ConnectError("caído")
    assert await s("queue") == ["Spotify no responde, inténtalo en un rato"]


async def test_spotify_error_does_not_start_the_cooldown():
    s = Songs(track("Uno"), cooldown_s=60)
    s.spotify.error = no_device()
    await s("sr", "uno")
    s.spotify.error = None
    assert "añadió" in (await s("sr", "uno"))[0]


async def test_close_closes_spotify():
    s = Songs()
    await s.sr.close()
    assert s.spotify.closed


def test_authorize_flow_saves_token(tmp_path, monkeypatch):
    """papoibot auth-spotify de punta a punta en local: navegador falso que vuelve a /callback con el código."""
    import socket
    import threading
    from urllib.parse import parse_qs, urlsplit

    import papoibot.spotify as spotify_mod

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    posted = {}

    def fake_post(url, data, timeout):
        posted.update(data)
        return httpx.Response(200, json={"access_token": "A", "refresh_token": "R", "expires_in": 3600})

    def browser(url):
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert q["redirect_uri"] == f"http://127.0.0.1:{port}/callback" and q["code_challenge_method"] == "S256"

        def visit():
            httpx.get(f"http://127.0.0.1:{port}/favicon.ico")  # lo que no es /callback no cuenta
            r = httpx.get(f"http://127.0.0.1:{port}/callback", params={"code": "C", "state": q["state"]})
            assert "Listo" in r.text

        threading.Thread(target=visit).start()

    monkeypatch.setattr(spotify_mod.httpx, "post", fake_post)
    path = tmp_path / "tok.json"
    spotify_mod.authorize("cid", port, path, open_browser=browser)
    assert posted["code"] == "C" and posted["client_id"] == "cid" and len(posted["code_verifier"]) >= 43
    assert json.loads(path.read_text())["refresh_token"] == "R"


def test_authorize_rejects_wrong_state(tmp_path):
    import socket
    import threading

    from papoibot.spotify import authorize

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    def browser(url):
        threading.Thread(target=lambda: httpx.get(f"http://127.0.0.1:{port}/callback",
                                                  params={"code": "C", "state": "otro"})).start()

    with pytest.raises(SystemExit, match="no corresponde"):
        authorize("cid", port, tmp_path / "tok.json", open_browser=browser)
    assert not (tmp_path / "tok.json").exists()
