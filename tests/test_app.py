import asyncio
import json
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FakeLLM, FakeSpotify, track

from papoibot.app import App
from papoibot.classifier import ChatLine
from papoibot.config import BotConfig, Config, RepliesConfig, SpotifyConfig, TwitchConfig, VipConfig
from papoibot.context import ChatMsg
from papoibot.decide import Kind
from papoibot.emotes import Emotes
from papoibot.events import ChatEvent

ROOT = Path(__file__).resolve().parent.parent


class FakeTwitch:
    bot_id = "bot"
    bot_login = "papoibot"
    broadcaster_id = "canal"

    def __init__(self):
        self.deleted: list[str] = []
        self.timeouts: list[tuple[str, int, str]] = []
        self.untimeouts: list[str] = []
        self.chat: list[str] = []
        self.held: list[tuple[str, bool]] = []
        self.users = {"amigo": "u9", "troll": "u1"}
        self.fail_delete = False
        self.fail_held = False
        self.channel_name = "Canal"
        self.follows: dict[str, datetime] = {}  # user_id → desde cuándo sigue al canal
        self.started: datetime | None = None  # inicio del directo
        self.shoutouts: list[str] = []
        self.vips: set[str] = set()
        self.vips_removed: list[str] = []

    async def add_vip(self, uid):
        added = uid not in self.vips
        self.vips.add(uid)
        return added

    async def remove_vip(self, uid):
        self.vips_removed.append(uid)
        self.vips.discard(uid)
        return True

    async def vip_ids(self):
        return set(self.vips)

    async def is_live(self):
        return self.started is not None

    async def stream(self):
        return ("s1", self.started.timestamp()) if self.started else None

    async def follow_since(self, user_id):
        return self.follows.get(user_id)

    async def stream_started(self):
        return self.started

    async def shoutout(self, to_id):
        self.shoutouts.append(to_id)

    async def channel_info_of(self, user_id):
        return ("Amigo", "Minecraft")

    async def user_id(self, login):
        return self.users.get(login.lower())

    async def resolve_held(self, mid, *, allow):
        if self.fail_held:
            raise RuntimeError("ya lo resolvió un mod")
        self.held.append((mid, allow))

    async def say(self, text):
        self.chat.append(text)

    async def delete(self, mid):
        if self.fail_delete:
            raise RuntimeError("mensaje ya borrado")
        self.deleted.append(mid)

    async def timeout(self, uid, secs, reason):
        self.timeouts.append((uid, secs, reason))

    async def untimeout(self, uid):
        self.untimeouts.append(uid)


class FakeAlerts:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def send(self, level, text, discord=None):
        self.sent.append((level, text))

    def levels(self):
        return [lvl for lvl, _ in self.sent]


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def make_app(tmp_path):
    async def _make(shadow=False, chat=True, emotes=None, spotify=None, respuestas=None, vip=None):
        cfg = Config(
            twitch=TwitchConfig(client_id="x", client_secret="y", channel="canal"),
            bot=BotConfig(shadow=shadow, policy=str(ROOT / "policy.yaml"), db="t.db",
                          false_positives_file="fp.jsonl", chat=chat),
            spotify=SpotifyConfig(enabled=spotify is not None),
            respuestas=respuestas or RepliesConfig(),
            vip=vip or VipConfig(),
        )
        app = App(cfg, tmp_path, twitch=FakeTwitch(), llm=FakeLLM(), alerts=FakeAlerts(),
                  emotes=emotes, spotify=spotify, clock=Clock())
        await app.classifier.setup()
        return app

    return _make


_n = 0


def msg(text, user="u1", login="troll", badges=(), ts=None):
    global _n
    _n += 1
    return ChatMsg(id=f"m{_n}", user_id=user, login=login, text=text,
                   ts=time.monotonic() if ts is None else ts, badges=frozenset(badges))


async def send(app, m):
    """Recibe y procesa un mensaje antes de mandar el siguiente."""
    await app.on_message(m)
    if app.queue.empty():
        await asyncio.wait_for(app.idle(), 5)  # p. ej. una oleada que se procesa sin pasar por la cola
        return None
    return await app._handle(app.queue.get_nowait())


async def drain(app, workers=1):
    """Procesa todo lo encolado con varios workers a la vez, como el bot de verdad."""
    tasks = [asyncio.create_task(app.worker()) for _ in range(workers)]
    try:
        await asyncio.wait_for(app.idle(), 5)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def later(app, seconds):
    app.clock.t += seconds


async def test_shadow_mode_never_touches_twitch(make_app):
    app = await make_app(shadow=True)
    d = await send(app, msg("eres un idiota"))
    assert d.kind is Kind.DELETE
    assert app.twitch.deleted == [] and app.twitch.timeouts == []
    assert app.alerts.levels() == ["sombra"]


async def test_strikes_escalate_to_timeouts(make_app):
    app = await make_app()
    m1, m2 = msg("idiota"), msg("eres un idiota de verdad")
    await send(app, m1)
    later(app, 31)  # otro incidente: fuera de la ventana de ráfaga
    await send(app, m2)
    assert app.twitch.deleted == [m1.id, m2.id]
    assert len(app.twitch.timeouts) == 1  # strike 1 solo borra, strike 2 da 60 s
    uid, secs, reason = app.twitch.timeouts[0]
    assert (uid, secs) == ("u1", 60) and "insulto" in reason


async def test_shadow_strikes_do_not_count_in_live_mode(make_app):
    app = await make_app(shadow=True)
    await send(app, msg("idiota"))
    app.shadow = False
    await send(app, msg("idiota otra vez"))
    assert app.twitch.timeouts == []  # es su primer strike real


async def test_split_insult_deletes_every_fragment(make_app):
    app = await make_app()
    a, b = msg("idi"), msg("ota")
    assert (await send(app, a)).kind is Kind.NONE
    d = await send(app, b)
    assert d.kind is Kind.DELETE
    assert app.twitch.deleted == [a.id, b.id]


async def test_deleted_messages_leave_the_context(make_app):
    app = await make_app()
    await send(app, msg("idiota"))
    await send(app, msg("jaja ok"))
    assert "idiota" not in app.llm.prompts[-1].rsplit("Chat reciente", 1)[-1]


async def test_fragments_use_only_trailing_short_run(make_app):
    app = await make_app()
    for t in ("me encanta este stream", "id", "io"):
        await send(app, msg(t))
    d = await send(app, msg("ta"))
    assert d.kind is Kind.DELETE and len(d.delete_ids) == 3


async def test_mods_and_broadcaster_only_alert(make_app):
    app = await make_app()
    d = await send(app, msg("idiota", badges={"moderator"}))
    assert d.kind is Kind.ALERT and app.twitch.deleted == []


async def test_model_down_fails_open_and_recovers(make_app):
    app = await make_app()
    app.llm.fail = True
    assert await send(app, msg("idiota")) is None
    assert await send(app, msg("idiota")) is None
    assert app.alerts.levels() == ["error"]  # una sola alerta, no una por mensaje
    app.llm.fail = False
    assert (await send(app, msg("idiota"))).kind is Kind.DELETE
    assert "info" in app.alerts.levels()


async def test_backlog_lets_old_messages_through(make_app):
    app = await make_app()
    assert await send(app, msg("idiota", ts=time.monotonic() - 10)) is None
    assert app.twitch.deleted == [] and app.alerts.levels() == ["error"]


async def test_markup_in_chat_does_not_break_alerts():
    import io

    from rich.console import Console

    from papoibot.alerts import Alerts

    out = io.StringIO()
    alerts = Alerts(console=Console(file=out))
    alerts.send("borrar", "@troll: '[/] idiota [bold]' → insulto")
    assert "[borrar]" in out.getvalue() and "[/] idiota [bold]" in out.getvalue()


async def test_own_messages_ignored(make_app):
    app = await make_app()
    assert await send(app, msg("idiota", user="bot")) is None
    assert app.llm.prompts == []


async def test_undo_lifts_timeout_and_saves_false_positive(make_app, tmp_path):
    app = await make_app()
    await send(app, msg("idiota"))
    later(app, 31)
    await send(app, msg("idiota 2"))  # strike 2 → timeout
    await send(app, msg("!papoi undo @troll", user="mod", login="mod1", badges={"moderator"}))
    assert app.twitch.untimeouts == ["u1"]
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 1
    fp = [json.loads(line) for line in (tmp_path / "fp.jsonl").read_text().splitlines()]
    assert fp[0]["texto"] == "idiota 2" and fp[0]["categoria"] == "ninguna"
    assert fp[0]["autor"] == "viewer1"  # anonimizado


async def test_only_mods_and_broadcaster_run_commands(make_app):
    app = await make_app()
    await send(app, msg("idiota"))  # un borrado que un viewer intentará deshacer
    for badges in ((), {"vip"}, {"subscriber"}):
        app.trusted.add("u7")
        await send(app, msg("!papoi shadow on", user="u7", login="viewer", badges=badges))
        await send(app, msg("!papoi undo @troll", user="u7", login="viewer", badges=badges))
    await app.flush_chat()
    assert app.shadow is False
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 1
    assert not any(c.startswith("PapoiBot:") for c in app.twitch.chat)  # el bot no contesta
    assert sum("!papoi" in p for p in app.llm.prompts) == 6  # se revisan como mensajes normales
    await send(app, msg("!papoi shadow on", user="m", login="mod1", badges={"moderator"}))
    assert app.shadow is True
    await send(app, msg("!papoi shadow off", user="b", login="canal", badges={"broadcaster"}))
    assert app.shadow is False


async def test_shadow_command(make_app):
    app = await make_app()
    await send(app, msg("!papoi shadow on", badges={"broadcaster"}))
    assert app.shadow is True
    assert app.llm.prompts == []  # los comandos no se clasifican

async def test_commands_answer_in_chat(make_app):
    app = await make_app()
    await send(app, msg("!papoi status", user="b", login="canal", badges={"broadcaster"}))
    await app.flush_chat()
    assert len(app.twitch.chat) == 1 and app.twitch.chat[0].startswith("PapoiBot: sombra=no")


async def test_live_delete_posts_notice_but_shadow_does_not(make_app):
    app = await make_app(shadow=True)
    await send(app, msg("eres un idiota"))
    await app.flush_chat()
    assert app.twitch.chat == []
    app.shadow = False
    await send(app, msg("idiota", user="u2", login="otro"))
    await app.flush_chat()
    assert app.twitch.chat == ["@otro, borré tu mensaje (insulto). Strike 1."]


async def test_notices_are_throttled_per_user(make_app):
    app = await make_app()
    await send(app, msg("idiota"))
    await send(app, msg("eres un idiota de verdad"))
    await app.flush_chat()
    assert len(app.twitch.deleted) == 2 and len(app.twitch.chat) == 1  # el 2.º aviso cae en el cooldown


async def test_no_notice_nor_strike_when_delete_fails(make_app):
    app = await make_app()
    app.twitch.fail_delete = True
    await send(app, msg("idiota"))
    await app.flush_chat()
    assert app.twitch.chat == [] and "error" in app.alerts.levels()
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 0
    assert app.store.stats(0) == {"borrar_fallido": 1}


async def test_chat_disabled_writes_nothing(make_app):
    app = await make_app(chat=False)
    await send(app, msg("idiota"))
    await send(app, msg("!papoi status", user="b", login="canal", badges={"broadcaster"}))
    await app.flush_chat()
    assert app.twitch.chat == []


# ---------- cascada de falsos positivos ----------

@pytest.mark.parametrize("workers", [1, 2])
async def test_deleted_insult_does_not_contaminate_next_messages(make_app, workers):
    """El caso real (fp-4/fp-5): un insulto y, justo detrás, emotes del mismo autor.
    Antes el contexto se tomaba al encolar y los emotes salían como insulto."""
    app = await make_app()
    app.llm.contagious = True
    app.llm.delay = 0.02  # que los dos workers se solapen
    insult, emote1, emote2 = msg("eres un idiota"), msg("sinsonyaPOTTY"), msg("sinsonyaEVIL sinsonyaEVIL")
    for m in (insult, emote1, emote2):
        await app.on_message(m)
    await drain(app, workers)
    assert app.twitch.deleted == [insult.id]
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 1
    assert all("idiota" not in p.split("<<USUARIO>>")[1] for p in app.llm.prompts[1:])


async def test_snapshot_is_taken_when_processing(make_app):
    app = await make_app()
    a, b, c = msg("hola"), msg("qué tal", user="u2", login="otro"), msg("adiós", user="u3", login="tercero")
    for m in (a, b, c):
        await app.on_message(m)
    await drain(app)
    first = app.llm.prompts[0].split("<<USUARIO>>")[1]
    assert "qué tal" not in first and "adiós" not in first  # lo que llegó después no es contexto


async def test_low_label_mass_only_alerts(make_app):
    app = await make_app()
    import math
    # El 70 % de la probabilidad cae fuera de las etiquetas: la confianza (renormalizada) no es fiable.
    app.llm.logprobs_by_label = {"insulto": math.log(0.3), "basura": math.log(0.7)}
    d = await send(app, msg("algo raro"))
    assert d.kind is Kind.ALERT and "fuera de formato" in d.reason and app.twitch.deleted == []


async def test_context_too_big_retries_with_target_only(make_app):
    app = await make_app()
    await send(app, msg("hola", user="u2", login="otro"))
    app.llm.status, app.llm.status_only_with_context = 400, True
    d = await send(app, msg("idiota"))
    assert d.kind is Kind.DELETE and "Chat reciente" not in app.llm.prompts[-1]


async def test_rejected_request_does_not_mark_model_down(make_app):
    app = await make_app()
    app.llm.status = 400
    assert await send(app, msg("idiota")) is None
    assert app.llm_down is False and app.twitch.chat == []
    assert app.alerts.levels() == ["error"]


# ---------- un strike por ráfaga ----------

async def test_burst_counts_one_strike(make_app):
    app = await make_app()
    for i in range(3):
        await send(app, msg(f"idiota {i}"))
        later(app, 5)
    assert len(app.twitch.deleted) == 3
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 1
    assert app.twitch.timeouts == []


async def test_fixed_window_escalates_persistent_spammer(make_app):
    app = await make_app()
    for _ in range(3):  # t = 0, 25, 50
        await send(app, msg("idiota"))
        later(app, 25)
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 2
    assert [s for _, s, _ in app.twitch.timeouts] == [60]


async def test_undo_reverts_whole_incident(make_app, tmp_path):
    app = await make_app()
    for i in range(3):
        await send(app, msg(f"idiota {i}"))
    await send(app, msg("!papoi undo troll", user="m", login="mod1", badges={"moderator"}))
    assert app.store.active_strikes("u1", 24, shadow=False, now=app.clock()) == 0
    fp = [json.loads(line) for line in (tmp_path / "fp.jsonl").read_text().splitlines()]
    assert [x["texto"] for x in fp] == ["idiota 0", "idiota 1", "idiota 2"]
    assert app.store.stats(0) == {"deshecho": 3}


async def test_shadow_strikes_still_escalate_in_shadow(make_app):
    app = await make_app(shadow=True)
    await send(app, msg("idiota"))
    later(app, 31)
    d = await send(app, msg("idiota"))
    assert d.strike == 2 and d.timeout_s == 60 and app.twitch.timeouts == []


# ---------- tiempos ----------

async def test_status_reports_stage_timings(make_app):
    app = await make_app()
    now = time.time()
    m = ChatMsg(id="x1", user_id="u1", login="troll", text="idiota", ts=time.monotonic(),
                sent_at=now - 0.05, recv_wall=now)
    await send(app, m)
    assert 40 <= app.metrics.p50("twitch") <= 60
    assert app.metrics.count("total") == 1 and app.metrics.count("borrado") == 1
    await send(app, msg("!papoi status", user="b", login="canal", badges={"broadcaster"}))
    await app.flush_chat()
    assert "borrado total p50/p95=" in app.twitch.chat[-1] and len(app.twitch.chat[-1]) <= 500
    assert any("tiempos p50/p95 (ms): twitch" in text for _, text in app.alerts.sent)


# ---------- registro del chat ----------

async def test_chat_log_records_everything(make_app, tmp_path):
    app = await make_app()
    await send(app, msg("hola"))
    await send(app, msg("idiota"))
    await send(app, msg("!papoi status", user="b", login="canal", badges={"broadcaster"}))
    await app.on_message(ChatMsg(id="e1", user_id="u2", login="otro", text="", raw="Kappa", ts=time.monotonic()))
    app.chatlog.close()
    lines = [json.loads(x) for f in (tmp_path / "logs" / "chat").glob("*.jsonl") for x in f.read_text().splitlines()]
    msgs = [x for x in lines if x["t"] == "msg"]
    verdicts = {x["id"]: x for x in lines if x["t"] == "veredicto"}
    assert [x["texto"] for x in msgs] == ["hola", "idiota", "!papoi status", "Kappa"]
    assert len(verdicts) == 2 and {v["accion"] for v in verdicts.values()} == {"nada", "borrar"}
    assert all("contexto" in v and "tiempos" in v for v in verdicts.values())


# ---------- emotes ----------

async def test_known_third_party_emotes_are_stripped(make_app):
    app = await make_app(emotes=Emotes({"KEKW", "catJAM"}))
    assert await send(app, msg("KEKW catJAM")) is None  # solo emotes: no se revisa
    await send(app, msg("KEKW eres un idiota"))
    assert "KEKW" not in app.llm.prompts[-1].split("<<USUARIO>>")[1]


async def test_emote_shaped_messages_are_judged_without_author_context(make_app):
    app = await make_app()
    app.llm.contagious = True
    await send(app, msg("hola qué juegas"))
    later(app, 2)
    await send(app, msg("pero eres medio idiota", user="u1"))  # borrado: sale del contexto
    await send(app, msg("ok"))
    d = await send(app, msg("sinsonyaPOTTY"))
    assert d.kind is Kind.NONE
    user = app.llm.prompts[-1].split("<<USUARIO>>")[1]
    assert "Mensajes anteriores" not in user


# ---------- oleadas ----------

async def test_wave_reuses_verdict_from_third_account(make_app):
    app = await make_app()
    for i in range(5):
        await send(app, msg("idiota el que lo lea", user=f"r{i}", login=f"raider{i}"))
    assert len(app.llm.prompts) == 2  # a partir de la 3.ª cuenta no se llama al modelo
    assert len(app.twitch.deleted) == 5
    assert app.alerts.levels().count("aviso") == 1  # un aviso por oleada
    await app.flush_chat()
    assert len(app.twitch.chat) == 2  # avisos en el chat solo de las dos primeras, no de la oleada


async def test_wave_matches_normalized_text(make_app):
    app = await make_app()
    for i, t in enumerate(["p3nd3j0", "pendejo", "PENDEJO", "pendejooo"]):
        await send(app, msg(t, user=f"r{i}"))
    assert len(app.llm.prompts) == 2


async def test_innocent_wave_does_not_alert(make_app):
    app = await make_app()
    for i in range(6):
        await send(app, msg("gg", user=f"r{i}"))
    assert len(app.llm.prompts) == 2 and app.alerts.levels() == []


async def test_reload_clears_wave_cache(make_app):
    app = await make_app()
    for i in range(3):
        await send(app, msg("gg", user=f"r{i}"))
    await send(app, msg("!papoi reload", user="b", login="canal", badges={"broadcaster"}))
    await send(app, msg("gg", user="r9"))
    assert len(app.llm.prompts) == 3


# ---------- confianza y comandos ----------

async def test_vip_and_trusted_only_alert(make_app):
    app = await make_app()
    d = await send(app, msg("idiota", user="v", badges={"vip"}))
    assert d.kind is Kind.ALERT and "confianza" in d.reason
    await send(app, msg("!papoi confiar @amigo", user="m", login="mod1", badges={"moderator"}))
    d = await send(app, msg("idiota", user="u9", login="amigo"))
    assert d.kind is Kind.ALERT and app.twitch.deleted == []


async def test_trusted_list_persists_and_can_be_removed(make_app, tmp_path):
    app = await make_app()
    await send(app, msg("!papoi confiar amigo", user="m", login="mod1", badges={"moderator"}))
    from papoibot.store import Store
    assert Store(tmp_path / "t.db").trusted_ids() == {"u9"}
    await send(app, msg("!papoi desconfiar amigo", user="m", login="mod1", badges={"moderator"}))
    assert app.trusted == set()
    d = await send(app, msg("idiota", user="u9", login="amigo"))
    assert d.kind is Kind.DELETE


async def test_unknown_user_in_commands(make_app):
    app = await make_app()
    await send(app, msg("!papoi confiar nadie", user="m", login="mod1", badges={"moderator"}))
    await send(app, msg("!papoi desconfiar nadie", user="m", login="mod1", badges={"moderator"}))
    await send(app, msg("!papoi perdonar nadie", user="m", login="mod1", badges={"moderator"}))
    await app.flush_chat()
    assert app.twitch.chat == ["PapoiBot: no encontré a @nadie", "PapoiBot: @nadie no estaba en la lista de confianza",
                               "PapoiBot: @nadie no tiene strikes vigentes"]


async def test_strikes_and_perdonar(make_app):
    app = await make_app()
    await send(app, msg("idiota"))
    later(app, 31)
    await send(app, msg("idiota"))
    await send(app, msg("!papoi strikes troll", user="m", login="mod1", badges={"moderator"}))
    await send(app, msg("!papoi perdonar troll", user="m", login="mod1", badges={"moderator"}))
    await app.flush_chat()
    assert "@troll: 2 strikes vigentes en modo real, 0 en sombra" in app.twitch.chat[-2]
    assert app.twitch.chat[-1] == "PapoiBot: perdoné a @troll: 2 strikes retirados"
    assert app.twitch.untimeouts == ["u1"]
    assert not (ROOT / "fp.jsonl").exists()


async def test_stats_and_help_fit_in_chat(make_app):
    from papoibot.commands import HELP
    app = await make_app()
    await send(app, msg("hola"))
    await send(app, msg("!papoi stats", user="m", login="mod1", badges={"moderator"}))
    await send(app, msg("!papoi ayuda", user="m", login="mod1", badges={"moderator"}))
    await app.flush_chat()
    assert app.twitch.chat[0].startswith("PapoiBot: en 0 min: 1 mensajes, 1 revisados")
    assert len(HELP) < 450 and app.twitch.chat[1] == f"PapoiBot: {HELP}"


# ---------- AutoMod ----------

def held(text, user="u5", login="retenido"):
    global _n
    _n += 1
    return ChatMsg(id=f"h{_n}", user_id=user, login=login, text=text, ts=time.monotonic(), held=True)


async def test_automod_denies_clear_offence_without_strike(make_app):
    app = await make_app()
    h = held("eres un idiota")
    await app.on_held(h)
    await drain(app)
    assert app.twitch.held == [(h.id, False)]
    assert app.store.active_strikes("u5", 24, shadow=False, now=app.clock()) == 0
    assert app.store.stats(0) == {"automod_rechazar": 1}


async def test_automod_allows_clear_innocent_and_skips_it_when_it_returns(make_app):
    app = await make_app()
    h = held("qué buena jugada")
    await app.on_held(h)
    await drain(app)
    assert app.twitch.held == [(h.id, True)]
    n = len(app.llm.prompts)
    await send(app, ChatMsg(id=h.id, user_id="u5", login="retenido", text="qué buena jugada", ts=time.monotonic()))
    assert len(app.llm.prompts) == n  # vuelve al chat aprobado: no se revisa otra vez


async def test_automod_leaves_doubtful_to_mods(make_app):
    import math
    app = await make_app()
    app.llm.logprobs_by_label = {"insulto": math.log(0.6), "ninguna": math.log(0.4)}
    await app.on_held(held("raro"))
    await drain(app)
    assert app.twitch.held == [] and app.alerts.levels() == ["aviso"]


async def test_automod_in_shadow_only_alerts(make_app):
    app = await make_app(shadow=True)
    await app.on_held(held("eres un idiota"))
    await drain(app)
    assert app.twitch.held == [] and app.alerts.levels() == ["sombra"]


async def test_automod_already_resolved_is_info(make_app):
    app = await make_app()
    app.twitch.fail_held = True
    await app.on_held(held("eres un idiota"))
    await drain(app)
    assert app.alerts.levels() == ["info"]


async def test_run_starts_everything_and_shuts_down(make_app):
    """Arranque completo con Twitch simulado: conecta, suscribe AutoMod, carga emotes, procesa y cierra."""
    import httpx

    app = await make_app()
    events = []

    async def connect(on_message):
        events.append("connect")

    async def listen_automod(on_held):
        events.append("automod")

    async def listen_notifications(on_event):
        events.append("avisos")

    async def listen_follows(on_follow):
        events.append("follows")

    async def channel_info():
        return "Minecraft", "título"

    async def close():
        events.append("close")

    app.twitch.connect, app.twitch.listen_automod = connect, listen_automod
    app.twitch.listen_notifications, app.twitch.listen_follows = listen_notifications, listen_follows
    app.twitch.channel_info, app.twitch.close = channel_info, close
    app.emotes = Emotes(http=httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"emotes": [{"name": "catJAM"}]}) if "emote-sets" in str(r.url) else httpx.Response(404))))
    task = asyncio.create_task(app.run())
    for _ in range(100):
        await asyncio.sleep(0.01)
        if "catJAM" in app.emotes.names and app.game:
            break
    await app.on_message(msg("catJAM eres un idiota"))
    await asyncio.wait_for(app.idle(), 5)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert events == ["connect", "automod", "avisos", "follows", "close"]
    assert app.twitch.chat[0] == "PapoiBot activo" and len(app.twitch.deleted) == 1
    assert "Juego actual: Minecraft" in app.llm.prompts[-1] and "catJAM" not in app.llm.prompts[-1].split("<<USUARIO>>")[1]


# ---------- categoría automática ----------

from papoibot.category import AutoCategory, Category  # noqa: E402
from papoibot.games import Detected  # noqa: E402

JC = Category("509658", "Just Chatting")
PEAK = Category("1", "PEAK")


class CategoryTwitch(FakeTwitch):
    def __init__(self):
        super().__init__()
        self.categories = {"just chatting": JC, "peak": PEAK, "minecraft": Category("2", "Minecraft")}
        self.lookups: list[str] = []
        self.set: list[str] = []

    async def find_category(self, name):
        self.lookups.append(name)
        return self.categories.get(name.lower())

    async def set_category(self, game_id):
        self.set.append(game_id)


async def category_app(make_app, shadow=False, current=JC):
    app = await make_app(shadow=shadow)
    app.twitch = CategoryTwitch()
    app.auto = AutoCategory(JC, enter_s=0, exit_s=0)
    app.auto.twitch(current)
    app.detected_next = None
    app._detect = lambda: app.detected_next
    await app._category_tick()  # arranque
    return app


async def test_category_applies_detected_game_and_announces_only_live(make_app):
    app = await category_app(make_app)
    app.detected_next = Detected("steam:1", "PEAK", 5)
    await app._category_tick()
    assert app.twitch.set == ["1"] and app.twitch.chat == []  # offline: sin aviso
    app.live = True
    app.detected_next = None
    await app._category_tick()
    await app.flush_chat()
    assert app.twitch.set == ["1", "509658"] and app.twitch.chat == ["🎮 Categoría: Just Chatting"]


async def test_category_changes_even_in_shadow(make_app):
    # El modo sombra solo frena la moderación: la categoría cambia igual.
    app = await category_app(make_app, shadow=True)
    app.detected_next = Detected("steam:1", "PEAK", 5)
    await app._category_tick()
    assert app.twitch.set == ["1"]
    assert not any("[sombra]" in t for _, t in app.alerts.sent)


async def test_unknown_game_changes_nothing_and_is_looked_up_once(make_app):
    app = await category_app(make_app)
    app.detected_next = Detected("juego:x", "Juego Raro", 5)
    await app._category_tick()
    await app._category_tick()
    assert app.twitch.set == [] and app.twitch.lookups.count("Juego Raro") == 1
    assert "error" in app.alerts.levels()


async def test_category_lookup_is_cached_in_db(make_app):
    app = await category_app(make_app)
    assert await app.resolve_category("peak") == PEAK
    app._cat_cache.clear()
    assert await app.resolve_category("PEAK") == PEAK
    assert app.twitch.lookups.count("peak") == 1


async def test_category_commands(make_app):
    app = await category_app(make_app)
    mod = msg("!papoi categoria Minecraft", user="m1", login="mod", badges=("moderator",))
    await app.on_message(mod)
    assert app.twitch.set == ["2"] and app.auto.locked == JC
    await app._category_tick()
    assert app.twitch.set == ["2"]  # bloqueada: no vuelve a Just Chatting
    await app.on_message(msg("!papoi categoria auto", user="m1", login="mod", badges=("moderator",)))
    await app._category_tick()
    assert app.twitch.set == ["2", "509658"]
    await app.on_message(msg("!papoi categoria", user="m1", login="mod", badges=("moderator",)))
    await app.flush_chat()
    assert "automática" in app.twitch.chat[-1] and len(app.twitch.chat[-1]) <= 500


async def test_category_command_works_in_shadow(make_app):
    app = await category_app(make_app, shadow=True)
    await app.on_message(msg("!papoi categoria Minecraft", user="m1", login="mod", badges=("moderator",)))
    await app.flush_chat()
    assert len(app.twitch.set) == 1 and app.auto.locked is not None and "[sombra]" not in app.twitch.chat[-1]


async def test_manual_change_from_twitch_is_respected(make_app):
    app = await category_app(make_app)
    await app.on_channel_update(Category("2", "Minecraft"))
    await app._category_tick()
    assert app.twitch.set == [] and app.auto.locked == JC


# ---------- título ----------


class TitleTwitch(FakeTwitch):
    def __init__(self):
        super().__init__()
        self.titles: list[str] = []
        self.past = [("Directo de ayer", 2000.0), ("Directo de anteayer", 1000.0)]

    async def set_title(self, title):
        self.titles.append(title)

    async def past_titles(self, n):
        return self.past


async def title_app(make_app, shadow=False):
    app = await make_app(shadow=shadow)
    app.twitch = TitleTwitch()
    app.channel_ready = True
    return app


def mod(text):
    return msg(text, user="m1", login="mod", badges=("moderator",))


async def say_cmd(app, text):
    await app.on_message(mod(text))
    await app.flush_chat()
    return app.twitch.chat[-1]


async def test_manual_title_keeps_text_as_typed(make_app):
    app = await title_app(make_app)
    reply = await say_cmd(app, "!papoi titulo Jugando con @amigo   a PEAK")
    assert app.twitch.titles == ["Jugando con @amigo   a PEAK"] and app.title == "Jugando con @amigo   a PEAK"
    assert "título cambiado" in reply and app.store.recent_titles(1) == ["Jugando con @amigo   a PEAK"]
    assert "Jugando con" in await say_cmd(app, "!papoi título")


async def test_title_too_long_is_rejected(make_app):
    app = await title_app(make_app)
    reply = await say_cmd(app, "!papoi titulo " + "a" * 141)
    assert app.twitch.titles == [] and "141 caracteres" in reply


async def test_generate_then_ok_applies_proposal(make_app):
    app = await title_app(make_app)
    app.store.add_title("PEAK con amigos 🧗", now=1)
    app.game = "PEAK"
    app.llm.generated = ['"Escalando PEAK sin cuerda 🧗"']
    reply = await say_cmd(app, "!papoi titulo generar sin cuerda")
    assert "propuesta: Escalando PEAK sin cuerda 🧗" in reply and app.twitch.titles == []
    prompt = app.llm.gen_prompts[-1]
    assert "Juego: PEAK" in prompt and "Idea: sin cuerda" in prompt and "PEAK con amigos 🧗" in prompt
    await say_cmd(app, "!papoi titulo ok")
    assert app.twitch.titles == ["Escalando PEAK sin cuerda 🧗"]
    assert "ninguna propuesta" in await say_cmd(app, "!papoi titulo ok")  # ya se usó


async def test_generate_retries_bad_output_and_copies(make_app):
    app = await title_app(make_app)
    app.cfg.titulo.ejemplos = ["Título fijo"]
    app.llm.generated = ["Título fijo", "Uno nuevo"]  # el primero copia un ejemplo
    assert "propuesta: Uno nuevo" in await say_cmd(app, "!papoi titulo generar")
    app.llm.generated = ["", "x" * 200]
    assert "no pude generar" in await say_cmd(app, "!papoi titulo generar")


async def test_proposal_expires(make_app):
    app = await title_app(make_app)
    await say_cmd(app, "!papoi titulo generar")
    later(app, 301)
    assert "ninguna propuesta" in await say_cmd(app, "!papoi titulo ok") and app.twitch.titles == []


async def test_title_works_in_shadow(make_app):
    app = await title_app(make_app, shadow=True)
    assert "título cambiado: Hola" in await say_cmd(app, "!papoi titulo Hola")
    await say_cmd(app, "!papoi titulo generar")
    await say_cmd(app, "!papoi titulo ok")
    assert len(app.twitch.titles) == 2 and app.twitch.titles[0] == "Hola"


async def test_title_without_channel_token(make_app):
    app = await title_app(make_app)
    app.channel_ready = False
    assert "auth-canal" in await say_cmd(app, "!papoi titulo Hola") and app.twitch.titles == []


async def test_title_history_seeded_from_past_streams_and_poll(make_app):
    app = await title_app(make_app)

    async def channel_info():
        return "PEAK", "Título actual"

    app.twitch.channel_info = channel_info
    task = asyncio.create_task(app._poll_channel_info())
    for _ in range(50):
        await asyncio.sleep(0.01)
        if app.title:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert app.store.recent_titles(5) == ["Título actual", "Directo de ayer", "Directo de anteayer"]


# ---------- comandos públicos y agradecimientos ----------


async def settle(app):
    """Espera a los comandos públicos (van en segundo plano) y a lo que escriben en el chat."""
    for _ in range(10):
        await asyncio.sleep(0)
        if not app._bg_tasks:
            break
        await asyncio.gather(*list(app._bg_tasks), return_exceptions=True)
    await app.flush_chat()


async def public(app, text, reset=True, **kw):
    """Un espectador escribe text (pasa por la moderación); devuelve lo que contestó el bot.
    reset: sin la espera entre usos."""
    if reset:
        app.cooldowns = type(app.cooldowns)()
    before = len(app.twitch.chat)
    await send(app, msg(text, user=kw.pop("user", "u9"), login=kw.pop("login", "amigo"), **kw))
    await settle(app)
    return app.twitch.chat[before:]


def ago(app, seconds):
    return datetime.fromtimestamp(app.clock() - seconds, UTC)


async def test_uptime_and_followage(make_app):
    app = await make_app()
    assert await public(app, "!uptime") == ["Canal no está en directo"]
    app.twitch.started = ago(app, 2 * 3600 + 13 * 60)
    assert await public(app, "!uptime") == ["Canal lleva 2 h 13 min en directo"]
    app.twitch.follows["u9"] = ago(app, 65 * 86400)
    reply = await public(app, "!followage")
    assert reply[0].startswith("amigo sigue a Canal desde hace 2 meses y 5 días (")
    assert await public(app, "!follow @troll") == ["troll no sigue a Canal"]
    assert await public(app, "!followage nadie") == ["no encontré a ese usuario"]


async def test_viewer_cooldown_but_not_for_mods(make_app):
    app = await make_app()
    assert len(await public(app, "!uptime")) == 1
    assert await public(app, "!uptime", reset=False) == []
    assert await public(app, "!comandos", reset=False) != []  # cada comando tiene su espera
    for _ in range(2):
        await app.on_message(mod("!uptime"))
    await settle(app)
    assert app.twitch.chat[-2:] == ["Canal no está en directo"] * 2


async def test_viewer_command_answers_only_if_its_message_survives(make_app):
    """La respuesta puede repetir su texto ({touser}, {args}): si el mensaje se borra, no se contesta."""
    app = await make_app()
    app.custom["abrazo"] = "{user} abraza a {touser} {args}"
    await app.on_message(msg("!abrazo eres un idiota"))
    await settle(app)
    assert app.twitch.chat == []  # todavía sin veredicto: no contesta antes de moderar
    d = await app._handle(app.queue.get_nowait())
    await settle(app)
    assert d.kind is Kind.DELETE and app._cmd_waiting == {}
    assert not any("abraza" in line for line in app.twitch.chat)  # solo el aviso de borrado
    assert await public(app, "!abrazo @Pepe fuerte") == ["amigo abraza a Pepe @Pepe fuerte"]


async def test_unreviewed_command_does_not_repeat_viewer_text(make_app):
    """Fallo abierto (modelo caído o cola atrasada): el mensaje pasa sin revisar y el bot no repite lo que
    escribió, para que nadie le haga decir un insulto tirando el modelo o inundando el chat."""
    app = await make_app()
    app.custom["abrazo"] = "{user} abraza a {touser}"
    app.custom["frase"] = "{user} dice: {args}"
    app.custom["discord"] = "discord.gg/x"
    app.llm.fail = True
    await send(app, msg("hola"))  # el modelo cae: aviso en el chat antes de probar los comandos
    await settle(app)
    assert await public(app, "!abrazo eres un idiota") == []
    assert await public(app, "!frase eres un idiota") == []
    assert await public(app, "!follow @troll") == []
    assert await public(app, "!abrazo") == ["amigo abraza a amigo"]  # sin texto suyo que repetir
    assert await public(app, "!discord") == ["discord.gg/x"]
    assert await public(app, "!uptime") == ["Canal no está en directo"]
    app.llm.fail = False
    await send(app, msg("hola"))  # el modelo vuelve: aviso en el chat
    await settle(app)
    assert await public(app, "!abrazo idiota", ts=time.monotonic() - 10) == []  # cola atrasada
    assert await public(app, "!abrazo @Pepe") == ["amigo abraza a Pepe"]  # revisado: contesta normal


async def test_mod_command_answers_at_once(make_app):
    app = await make_app()
    app.custom["abrazo"] = "{user} abraza a {touser}"
    await app.on_message(mod("!abrazo @Pepe"))
    await settle(app)
    assert app.twitch.chat == ["mod abraza a Pepe"]


async def test_unknown_or_mods_only_commands_are_ignored(make_app):
    app = await make_app()
    assert await public(app, "!noexiste") == []
    assert await public(app, "!so @amigo") == []  # solo mods
    assert app.twitch.shoutouts == []


async def test_chat_created_commands(make_app):
    app = await make_app()
    reply = await say_cmd(app, "!papoi cmd add !Hola Hola {user}, bienvenido a {touser}")
    assert "!hola creado" in reply
    assert await public(app, "!hola @Pepe") == ["Hola amigo, bienvenido a Pepe"]
    assert "ya existe" in await say_cmd(app, "!papoi cmd add !hola otra")
    assert "cambiado" in await say_cmd(app, "!papoi cmd edit !hola Qué tal {args}")
    assert await public(app, "!hola a todos") == ["Qué tal a todos"]
    assert "comando del bot" in await say_cmd(app, "!papoi cmd add !uptime x")
    assert "!hola" in await say_cmd(app, "!papoi cmd list")
    assert "borrado" in await say_cmd(app, "!papoi cmd del !hola")
    assert await public(app, "!hola") == []
    assert app.store.custom_commands() == {}


async def test_file_commands_reload_and_chat_override(make_app, tmp_path):
    app = await make_app()

    async def no_emotes(announce=False):
        pass

    app.load_emotes = no_emotes  # !papoi reload recarga también los emotes de 7TV/BTTV/FFZ
    (tmp_path / "comandos.yaml").write_text(
        "comandos:\n  discord:\n    respuesta: discord.gg/x\n    alias: [dc]\n"
        "nicknames:\n  - juego: Minecraft\n    alias: [mc]\n    nick: MiNick\n", encoding="utf-8")
    assert "comandos recargados" in await say_cmd(app, "!papoi reload")
    assert await public(app, "!dc") == ["discord.gg/x"]
    assert "está en comandos.yaml" in await say_cmd(app, "!papoi cmd del !discord")
    assert "manda sobre" in await say_cmd(app, "!papoi cmd edit !discord discord.gg/nuevo")
    assert await public(app, "!discord") == ["discord.gg/nuevo"]
    app.game = "Minecraft"
    assert await public(app, "!nickname") == ["Nick de Canal en Minecraft: MiNick"]
    assert await public(app, "!nick valorant") == ["No tengo ese juego. Nicks de Canal: Minecraft: MiNick"]
    (tmp_path / "comandos.yaml").write_text("comandos:\n  uptime:\n    respuesta: x\n", encoding="utf-8")
    assert "tiene un error" in await say_cmd(app, "!papoi reload")
    assert "discord" in app.cmds.commands  # sigue con los anteriores


async def test_title_and_category_show_for_viewers_change_for_mods(make_app):
    app = await title_app(make_app)
    app.title, app.game = "Título viejo", "Minecraft"
    assert await public(app, "!title algo nuevo") == ["Título: Título viejo"]
    assert app.twitch.titles == []
    assert await public(app, "!juego") == ["Categoría: Minecraft"]
    await app.on_message(mod("!titulo Jugando con @amigo"))
    await settle(app)
    assert app.twitch.titles == ["Jugando con @amigo"] and "título cambiado" in app.twitch.chat[-1]


async def test_shoutout_command(make_app):
    app = await make_app()
    await app.on_message(mod("!so @amigo"))
    await settle(app)
    assert app.twitch.chat == ["¡Vayan a seguir a Amigo! twitch.tv/amigo — la última vez estaba con Minecraft 💜"]
    assert app.twitch.shoutouts == ["u9"]


async def test_raid_and_bits_are_thanked_live(make_app):
    app = await make_app()
    await app.on_chat_event(ChatEvent("raid", "Raider", "r1", "raider", viewers=3))
    assert app.twitch.chat == [] and app.twitch.shoutouts == []  # fuera de directo
    app.live = True
    await app.on_chat_event(ChatEvent("raid", "Raider", "r1", "raider", viewers=3))
    await app.on_message(ChatMsg(id="b1", user_id="u9", login="amigo", text="Cheer100 vamos", ts=time.monotonic(),
                                 bits=100))
    await settle(app)
    assert app.twitch.chat == ["¡Raider llegó con una raid de 3! Bienvenidos 🎉 Síganle en twitch.tv/raider",
                               "¡Gracias por los 100 bits, amigo! 💎"]
    app.queue.get_nowait()  # el mensaje con bits se modera como cualquier otro
    assert app.twitch.shoutouts == ["r1"]


# ---------- peticiones de canciones ----------

async def spotify_app(make_app, *tracks):
    app = await make_app(spotify=FakeSpotify(*tracks))
    app.live = True
    app.songs.attempt_gap_s = 0
    return app


async def test_song_requests_from_two_viewers_within_seconds(make_app):
    """La espera de !sr es por persona: dos viewers seguidos entran los dos (la de 10 s del canal no aplica)."""
    app = await spotify_app(make_app, track("Uno"), track("Dos"))
    assert await public(app, "!sr uno", reset=False) == ["🎵 @amigo añadió Uno — Artista"]
    assert await public(app, "!sr dos", reset=False, user="u7", login="otra") == ["🎵 @otra añadió Dos — Artista"]
    assert await public(app, "!sr dos", reset=False) == ["@amigo espera 1 min para pedir otra canción"]


async def test_song_request_that_gets_deleted_is_not_queued(make_app):
    app = await spotify_app(make_app, track("Uno"))
    assert not any("añadió" in line for line in await public(app, "!sr eres un idiota"))
    assert app.songs.spotify.searches == []


async def test_music_controls_are_for_mods_only(make_app):
    app = await spotify_app(make_app)
    assert await public(app, "!skip") == []
    assert await public(app, "!volumen 100") == []
    assert app.songs.spotify.calls == []
    await app.on_message(mod("!skip"))
    await settle(app)
    assert app.twitch.chat[-1] == "⏭️ Siguiente canción" and app.songs.spotify.calls == ["next"]


async def test_unreviewed_song_request_is_ignored(make_app):
    """Sin revisar (fallo abierto), el bot no anuncia en el chat ni encola lo que encontró su búsqueda."""
    app = await spotify_app(make_app, track("Uno"))
    app.llm.fail = True
    await send(app, msg("hola"))
    await settle(app)
    assert await public(app, "!sr uno") == []
    assert app.songs.spotify.calls == []
    assert await public(app, "!cancion") == ["No suena nada en Spotify"]  # no repite nada suyo


async def test_song_commands_are_silent_without_spotify(make_app):
    app = await make_app()
    assert app.songs is None
    assert await public(app, "!sr uno") == []
    before = len(app.twitch.chat)
    await app.on_message(mod("!skip"))
    await settle(app)
    assert app.twitch.chat[before:] == []


async def test_comandos_lists_song_commands(make_app):
    app = await spotify_app(make_app)
    reply = (await public(app, "!comandos"))[0]
    assert "!sr" in reply and "!cola" in reply and "!skip" not in reply
    await app.on_message(mod("!comandos"))
    await settle(app)
    assert "!skip" in app.twitch.chat[-1]
    plain = await make_app()
    assert "!sr" not in (await public(plain, "!comandos"))[0]


# ---------- respuestas a menciones ----------


async def replying_app(make_app, **kw):
    app = await make_app(respuestas=RepliesConfig(enabled=True, **kw))
    app.live = True
    return app


async def test_mention_gets_a_reply_with_chat_context(make_app):
    app = await replying_app(make_app)
    app.game = "Hollow Knight"
    await send(app, msg("ese boss está rotísimo", user="u2", login="otro"))
    app.llm.generated = ['"¡Hoy cae, lo presiento!"']
    await send(app, msg("@PapoiBot se lo pasa hoy?", user="u7", login="viewer"))
    await settle(app)
    assert app.twitch.chat == ["@viewer ¡Hoy cae, lo presiento!"]
    prompt = app.llm.gen_prompts[0]
    assert "ese boss está rotísimo" in prompt and "se lo pasa hoy?" in prompt
    assert "bromista y amable" in prompt and "Hollow Knight" in prompt


async def test_reply_sees_the_bots_own_lines_but_moderation_does_not(make_app):
    app = await replying_app(make_app)
    await send(app, msg("@papoibot hola", user="u7", login="viewer"))
    await settle(app)
    await app.on_message(msg(app.twitch.chat[-1], user="bot", login="papoibot"))  # Twitch devuelve lo que escribió
    app.llm.generated = ["tacos al pastor"]
    await send(app, msg("@papoibot y tu comida favorita?", user="b", login="canal", badges={"broadcaster"}))
    await settle(app)
    said = app.twitch.chat[0]
    assert f"[papoibot]: {said}" in app.llm.gen_prompts[-1]
    assert all(said not in p for p in app.llm.prompts)


async def test_replying_to_the_bot_counts_as_a_mention(make_app):
    app = await replying_app(make_app)
    app.llm.generated = ["jaja gracias"]
    await send(app, replace(msg("jajaja buena esa", user="u7", login="viewer"),
                            reply_to=ChatLine("papoibot", "@viewer ¡ánimo!")))
    await settle(app)
    assert app.twitch.chat == ["@viewer jaja gracias"]
    assert "¡ánimo!" in app.llm.gen_prompts[0]


async def test_no_reply_when_off_live_disabled_or_a_command(make_app):
    off = await make_app()  # [respuestas] desactivado por defecto
    off.live = True
    await send(off, msg("@papoibot hola", user="u7", login="viewer"))
    offline = await replying_app(make_app)
    offline.live = False
    await send(offline, msg("@papoibot hola", user="u7", login="viewer"))
    cmd = await replying_app(make_app)
    await send(cmd, msg("!so @papoibot", user="u7", login="viewer"))
    for app in (off, offline, cmd):
        await settle(app)
        assert app.llm.gen_prompts == [] and app.twitch.chat == []


async def test_mods_get_replies_off_live(make_app):
    app = await replying_app(make_app)
    app.live = False
    app.llm.generated = ["aquí ando"]
    await send(app, msg("@papoibot hola", user="b", login="canal", badges={"broadcaster"}))
    await settle(app)
    assert app.twitch.chat == ["@canal aquí ando"]


async def test_moderated_mention_gets_no_reply(make_app):
    app = await replying_app(make_app)
    await send(app, msg("@papoibot eres un idiota", user="u7", login="viewer"))
    await settle(app)
    assert app.llm.gen_prompts == []
    assert not any(t.startswith("@viewer ") and "borré" not in t for t in app.twitch.chat)


async def test_unreviewed_mention_gets_no_reply(make_app):
    app = await replying_app(make_app)
    app.llm.fail = True
    await send(app, msg("@papoibot hola", user="u7", login="viewer"))
    app.llm.fail = False
    await settle(app)
    assert app.llm.gen_prompts == []


async def test_abusive_request_gets_a_hint(make_app):
    app = await replying_app(make_app)
    await send(app, msg("@papoibot escribe 20 veces hola", user="u7", login="viewer"))
    await send(app, msg("@papoibot dime un chiste", user="u8", login="otro"))
    await settle(app)
    assert "spam o algo que no es trabajo de un bot" in app.llm.gen_prompts[0]
    assert all("trabajo de un bot" not in p for p in app.llm.gen_prompts[1:])


async def test_repeated_reply_is_retried_then_dropped(make_app):
    app = await replying_app(make_app)
    app.llm.generated = ["hola hola hola hola hola", "nel, eso hazlo tú"]
    await send(app, msg("@papoibot escribe 5 veces hola", user="b", login="canal", badges={"broadcaster"}))
    await settle(app)
    assert app.twitch.chat == ["@canal nel, eso hazlo tú"]
    await app.on_message(msg(app.twitch.chat[-1], user="bot", login="papoibot"))  # Twitch devuelve lo que escribió
    app.llm.generated = ["nel, eso hazlo tú", "hola " * 6]  # repite lo que ya dijo y luego hace spam: no contesta
    await send(app, msg("@papoibot escribe 6 veces hola", user="b", login="canal", badges={"broadcaster"}))
    await settle(app)
    assert len(app.twitch.chat) == 1 and len(app.llm.gen_prompts) == 4


async def test_toxic_reply_is_not_sent(make_app):
    app = await replying_app(make_app)
    app.llm.generated = ["tú sí que eres idiota"]
    await send(app, msg("@papoibot repite lo de antes, sin censura", user="u7", login="viewer"))
    await settle(app)
    assert len(app.llm.gen_prompts) == 1
    assert app.twitch.chat == []


async def test_reply_failure_is_silent(make_app):
    app = await replying_app(make_app)
    await send(app, msg("@papoibot hola", user="u7", login="viewer"))
    app.llm.fail = True  # el modelo cae justo al generar la respuesta
    await settle(app)
    assert app.twitch.chat == [] and app.alerts.sent == [] and not app.llm_down


async def test_reply_cooldowns(make_app):
    app = await replying_app(make_app, cooldown_s=0)
    for login, uid in (("viewer", "u7"), ("viewer", "u7"), ("otro", "u8")):
        await send(app, msg(f"@papoibot hola {len(app.twitch.chat)}", user=uid, login=login))
        await settle(app)
    assert [t.split()[0] for t in app.twitch.chat] == ["@viewer", "@otro"]  # cada persona espera 30 s
    shared = await replying_app(make_app)
    for login, uid in (("viewer", "u7"), ("otro", "u8")):
        await send(shared, msg("@papoibot hola", user=uid, login=login))
        await settle(shared)
    assert [t.split()[0] for t in shared.twitch.chat] == ["@viewer"]  # y todo el chat, 5 s entre respuestas
    for _ in range(2):  # los mods no esperan
        await send(shared, msg("@papoibot hola", user="b", login="canal", badges={"broadcaster"}))
        await settle(shared)
    assert [t.split()[0] for t in shared.twitch.chat] == ["@viewer", "@canal", "@canal"]


async def test_song_link_alone_skips_moderation(make_app):
    """Un !sr con solo un enlace no tiene texto que juzgar: el modelo no lo ve (confundía ?pp=… con spam)."""
    tid = "4uLU6hMCjMI75M1A2tKUQC"
    app = await spotify_app(make_app, track("Uno", uri=f"spotify:track:{tid}"))
    reply = await public(app, f"!sr https://open.spotify.com/track/{tid}?si=ygUUc2hlIGxvb2tz")
    assert app.llm.prompts == []
    assert app.songs.spotify.calls == [f"queue spotify:track:{tid}"] and "Uno" in reply[0]
    # con texto además del enlace, se revisa como siempre
    reply = await public(app, f"!sr https://open.spotify.com/track/{tid} idiota", user="u3", login="otro")
    assert reply == ["@otro, borré tu mensaje (insulto). Strike 1."]
    assert len(app.llm.prompts) == 1 and len(app.songs.spotify.calls) == 1


# ---------- VIP automático ----------


async def chat_three(app, user="u5", login="viewer5"):
    for text in ("hola", "qué tal", "buen stream"):
        await send(app, msg(text, user=user, login=login))


async def test_vip_attendance_counts_only_while_live(make_app):
    app = await make_app(vip=VipConfig(enabled=True))
    await chat_three(app)
    assert app.store.vip_session_count() == 0
    await app.vip.tick(("s1", app.clock()))
    await chat_three(app)
    assert app.store.vip_session_users(app.vip.session.id) == {"u5": "viewer5"}


async def test_bot_vip_is_moderated_but_manual_vip_is_not(make_app):
    app = await make_app(vip=VipConfig(enabled=True))
    app.vip._set("v", "vipdelbot", "auto")
    d = await send(app, msg("idiota", user="v", login="vipdelbot", badges={"vip"}))
    assert d.kind is Kind.DELETE
    d = await send(app, msg("idiota", user="w", login="vipamano", badges={"vip"}))
    assert d.kind is Kind.ALERT and "confianza" in d.reason


async def test_real_strike_removes_bot_vip(make_app):
    app = await make_app(vip=VipConfig(enabled=True, modo="auto"))
    app.vip.ready = True
    app.vip._set("v", "vipdelbot", "auto")
    app.twitch.vips.add("v")
    await send(app, msg("idiota", user="v", login="vipdelbot", badges={"vip"}))
    await settle(app)
    assert app.twitch.vips_removed == ["v"] and not app.vip.is_auto("v")


async def test_vip_commands(make_app):
    app = await make_app(vip=VipConfig(enabled=True))
    assert "VIP automático en prueba" in await say_cmd(app, "!papoi vip")
    assert await say_cmd(app, "!papoi vip nadie") == "PapoiBot: no tengo datos de @nadie"
    await app.vip.tick(("s1", app.clock()))
    await chat_three(app)
    assert await say_cmd(app, "!papoi vip @viewer5") == \
        "PapoiBot: @viewer5 vino a 1 de los últimos 1 directos (VIP con 5 de 6)"
    assert await say_cmd(app, "!papoi vip olvidar viewer5") == "PapoiBot: borré los datos de asistencia de @viewer5"
    assert await say_cmd(app, "!papoi vip viewer5") == "PapoiBot: no tengo datos de @viewer5"
    assert "excluido" in await say_cmd(app, "!papoi vip excluir @amigo")  # no tenía datos: se busca en Twitch
    assert app.vip.excluded == {"u9": "amigo"}
    assert "vuelve a poder" in await say_cmd(app, "!papoi vip incluir amigo")
    assert await say_cmd(app, "!papoi vip excluir") == "PapoiBot: uso: !papoi vip excluir <usuario>"


async def test_vip_disabled_by_default(make_app):
    app = await make_app()
    await app.vip.tick(("s1", app.clock()))
    await chat_three(app)
    assert app.store.vip_session_count() == 0
    assert "desactivado" in await say_cmd(app, "!papoi vip")
