from types import SimpleNamespace

import pytest

from papoibot.config import VipConfig
from papoibot.store import Store
from papoibot.vip import VipTracker


class FakeApi:
    def __init__(self):
        self.vips: set[str] = set()
        self.added: list[str] = []
        self.removed: list[str] = []
        self.fail_add: Exception | None = None
        self.fail_list = False

    async def add_vip(self, uid):
        if self.fail_add:
            raise self.fail_add
        if uid in self.vips:
            return False
        self.vips.add(uid)
        self.added.append(uid)
        return True

    async def remove_vip(self, uid):
        self.removed.append(uid)
        was = uid in self.vips
        self.vips.discard(uid)
        return was

    async def vip_ids(self):
        if self.fail_list:
            raise RuntimeError("Twitch caído")
        return set(self.vips)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


async def nosleep(_):
    pass


def make(tmp_path, modo="auto", ready=True, blocked=lambda name: False, **cfg):
    store = Store(tmp_path / "t.db")
    env = SimpleNamespace(store=store, clock=Clock(), chat=[], alerts=[], api=FakeApi())
    env.t = VipTracker(VipConfig(enabled=True, modo=modo, **cfg), store=store, api=env.api, say=env.chat.append,
                       alert=lambda lvl, text: env.alerts.append((lvl, text)), clock=env.clock, sleep=nosleep,
                       blocked=blocked)
    env.t.ready = ready
    return env


_sid = 0


def write(env, uid, n=3, badges=()):
    for _ in range(n):
        env.t.on_message(uid, f"viewer{uid[1:]}", frozenset(badges), False)


async def stream(env, users=(), minutes=60, badges=()):
    """Un directo entero: empieza, cada usuario manda 3 mensajes, dura `minutes` y termina (se cierra al pasar la pausa)."""
    global _sid
    _sid += 1
    sid, start = f"s{_sid}", env.clock.t
    await env.t.tick((sid, start))
    for uid in users:
        write(env, uid, badges=badges)
    env.clock.t = start + minutes * 60
    await env.t.tick((sid, start))
    env.clock.t += 60
    await env.t.tick(None)
    env.clock.t += 31 * 60
    await env.t.tick(None)
    env.clock.t += 86400


def sombra(env):
    return [text for lvl, text in env.alerts if lvl == "sombra"]


async def test_grants_vip_with_5_of_last_6_streams(tmp_path):
    env = make(tmp_path)
    for _ in range(4):
        await stream(env, ["u1", "u2"])
    assert env.api.added == []
    await stream(env, ["u1"])
    assert env.api.added == ["u1"]  # u2 solo vino a 4
    assert env.t.is_auto("u1")
    assert env.chat == ["💎 ¡@viewer1 ahora es VIP por acompañarnos en 5 de los últimos 6 directos!"]


async def test_blocked_name_gets_vip_without_announcement(tmp_path):
    env = make(tmp_path, blocked=lambda name: "viewer1" in name)
    for _ in range(5):
        await stream(env, ["u1"])
    assert env.api.added == ["u1"] and env.chat == []


async def test_missing_one_stream_does_not_reset(tmp_path):
    env = make(tmp_path)
    for users in (["u1"], ["u1"], [], ["u1"], ["u1"]):
        await stream(env, users)
    assert env.api.added == []
    await stream(env, ["u1"])  # 5 de los últimos 6
    assert env.api.added == ["u1"]


async def test_two_messages_do_not_count(tmp_path):
    env = make(tmp_path)
    await env.t.tick(("s1", env.clock.t))
    write(env, "u1", n=2)
    assert env.store.vip_session_users(env.t.session.id) == {}
    write(env, "u1", n=1)
    assert env.store.vip_session_users(env.t.session.id) == {"u1": "viewer1"}


async def test_shadow_mode_only_alerts_once_per_stream(tmp_path):
    env = make(tmp_path, modo="sombra")
    for _ in range(5):
        await stream(env, ["u1"])
    assert env.api.added == [] and env.chat == []
    assert sombra(env) == ["(VIP en prueba) daría VIP a @viewer1: vino a 5 de los últimos 6 directos"]


async def test_auto_without_permission_behaves_like_shadow(tmp_path):
    env = make(tmp_path, ready=False)
    for _ in range(5):
        await stream(env, ["u1"])
    assert env.api.added == [] and len(sombra(env)) == 1


async def test_short_stream_does_not_count(tmp_path):
    env = make(tmp_path)
    for _ in range(4):
        await stream(env, ["u1"])
    await stream(env, ["u1"], minutes=30)  # muy corto: ni lo cuenta ni da VIP durante él
    assert env.api.added == [] and env.store.vip_session_count() == 4
    await stream(env, ["u1"])
    assert env.api.added == ["u1"]


async def test_vip_not_given_before_min_duration(tmp_path):
    env = make(tmp_path)
    for _ in range(4):
        await stream(env, ["u1"])
    start = env.clock.t
    await env.t.tick(("sX", start))
    write(env, "u1")
    env.clock.t = start + 20 * 60
    await env.t.tick(("sX", start))
    assert env.api.added == []
    env.clock.t = start + 46 * 60
    await env.t.tick(("sX", start))
    assert env.api.added == ["u1"]


async def test_short_break_is_the_same_stream(tmp_path):
    env = make(tmp_path)
    start = env.clock.t
    await env.t.tick(("a", start))
    write(env, "u1", n=2)
    env.clock.t += 600
    await env.t.tick(None)  # se cayó OBS
    env.clock.t += 600
    await env.t.tick(("b", env.clock.t))  # vuelve con otro id de Twitch
    write(env, "u1", n=1)  # sus mensajes de antes del corte cuentan
    assert env.store.vip_session_count() == 1
    assert env.store.vip_session_users(env.t.session.id) == {"u1": "viewer1"}


async def test_bot_restart_mid_stream_resumes_session(tmp_path):
    env = make(tmp_path)
    start = env.clock.t
    await env.t.tick(("a", start))
    write(env, "u1")
    env.clock.t += 2 * 3600  # el bot estuvo apagado 2 h, pero es el mismo directo
    env.t = VipTracker(env.t.cfg, store=env.store, api=env.api, say=env.chat.append,
                       alert=lambda lvl, text: env.alerts.append((lvl, text)), clock=env.clock, sleep=nosleep)
    await env.t.tick(("a", start))
    assert env.store.vip_session_count() == 1 and env.t._present == {"u1": "viewer1"}


async def test_stream_left_open_is_closed_and_reviewed_on_next_start(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1"])
    for _ in range(6):
        await stream(env)
    # El streamer apaga el bot nada más terminar: el directo queda abierto.
    start = env.clock.t
    await env.t.tick(("y", start))
    env.clock.t += 3600
    await env.t.tick(("y", start))
    env.clock.t += 86400
    await env.t.tick(("z", env.clock.t))  # siguiente directo: se cierra el anterior y se revisa
    assert env.api.removed == ["u1"]
    assert len(env.store.vip_open_sessions()) == 1


async def test_removes_bot_vip_after_absence(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1"])
    for _ in range(6):
        await stream(env)
    assert env.api.removed == []  # 2 de los últimos 8
    await stream(env)
    assert env.api.removed == ["u1"]  # 1 de los últimos 8
    assert not env.t.is_auto("u1") and env.store.vip_status("u1") is None
    assert ("info", "le quité el VIP a @viewer1: vino a 1 de los últimos 8 directos") in env.alerts


async def test_manual_vips_are_never_touched(tmp_path):
    env = make(tmp_path)
    env.api.vips.add("u1")  # VIP puesto a mano, sin insignia en sus mensajes (p. ej. se lo dieron hoy)
    for _ in range(5):
        await stream(env, ["u1"])
    assert not env.t.is_auto("u1")  # Twitch dijo que ya era VIP: no es del bot
    for _ in range(8):
        await stream(env)
    assert env.api.removed == []


async def test_vip_badge_skips_api_call(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1"], badges=("vip",))
    assert env.api.added == []


async def test_manual_removal_excludes_user(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1"])
    env.api.vips.discard("u1")  # el streamer se lo quitó a mano
    await stream(env, ["u1"])
    assert env.store.vip_status("u1") == "excluido"
    for _ in range(3):
        await stream(env, ["u1"])
    assert env.api.added == ["u1"]  # no se lo vuelve a dar
    assert "!papoi vip incluir viewer1" in env.alerts[-1][1] or any("incluir" in t for _, t in env.alerts)


async def test_review_skipped_if_vip_list_fails(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1"])
    env.api.fail_list = True
    for _ in range(8):
        await stream(env)
    assert env.api.removed == [] and env.t.is_auto("u1")


async def test_recent_strike_blocks_vip(tmp_path):
    env = make(tmp_path)
    for _ in range(4):
        await stream(env, ["u1"])
    env.store.add_strike("u1", "viewer1", 1, shadow=True, now=env.clock.t)
    await stream(env, ["u1"])
    assert env.api.added == []
    assert any("strikes recientes" in t for _, t in env.alerts)


async def test_strike_removes_bot_vip(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1"])
    await env.t.on_strike("u1", "viewer1")
    assert env.api.removed == ["u1"] and not env.t.is_auto("u1")


async def test_no_slots_stops_trying_this_stream(tmp_path):
    env = make(tmp_path)
    for _ in range(4):
        await stream(env, ["u1", "u2"])
    env.api.fail_add = ValueError("Broadcaster does not have available VIP slots")
    await stream(env, ["u1", "u2"])
    errors = [t for lvl, t in env.alerts if lvl == "error"]
    assert len(errors) == 1 and "No lo vuelvo a intentar" in errors[0]


async def test_excluded_users_are_not_tracked(tmp_path):
    env = make(tmp_path, excluir=["ViewerBot"])
    await env.t.tick(("s1", env.clock.t))
    env.t.on_message("b1", "viewerbot", frozenset(), False)
    for _ in range(3):
        env.t.on_message("b1", "viewerbot", frozenset(), False)
        env.t.on_message("m1", "unmod", frozenset({"moderator"}), True)
    assert env.store.vip_session_users(env.t.session.id) == {}


async def test_exclude_forget_and_include(tmp_path):
    env = make(tmp_path)
    for _ in range(5):
        await stream(env, ["u1", "u2"])
    assert env.api.added == ["u1", "u2"]
    msg = await env.t.exclude("u1", "viewer1")
    assert "le quité el VIP" in msg and env.api.removed == ["u1"]
    assert env.store.vip_attendance("u1", 6) == (0, 5)
    await stream(env, ["u1"])
    assert env.store.vip_attendance("u1", 6) == (0, 6)  # excluido: no se registra
    assert env.t.include("u1", "viewer1") == "@viewer1 vuelve a poder recibir VIP automático"
    msg = await env.t.forget("u2", "viewer2")
    assert "borré" in msg and env.api.removed == ["u1", "u2"]
    assert env.store.vip_find("viewer2") is None


async def test_keeps_only_recent_streams(tmp_path):
    env = make(tmp_path)
    for _ in range(11):
        await stream(env, ["u1"])
    assert env.store.vip_session_count() == 8


async def test_summary_and_describe(tmp_path):
    env = make(tmp_path, modo="sombra")
    for _ in range(5):
        await stream(env, ["u1", "u2"])
    await stream(env, ["u2"])
    s = await env.t.summary()
    assert "en prueba" in s and "6 directos registrados" in s and "@viewer2" in s and "@viewer1" in s
    assert env.t.describe("u1", "viewer1") == "@viewer1 vino a 5 de los últimos 6 directos (VIP con 5 de 6)"


async def test_disabled_does_nothing(tmp_path):
    env = make(tmp_path)
    env.t.cfg = VipConfig(enabled=False)
    await env.t.tick(("s1", env.clock.t))
    write(env, "u1")
    assert env.store.vip_session_count() == 0 and not env.t.is_auto("u1")
