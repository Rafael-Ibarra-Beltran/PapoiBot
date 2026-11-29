import json
import time

import httpx
import pytest

from papoibot.anon import anonymize_example
from papoibot.chatlog import ChatLog
from papoibot.emotes import Emotes, looks_like_emote
from papoibot.metrics import Metrics
from papoibot.waves import Waves


# ---------- emotes ----------

@pytest.mark.parametrize("tok", ["sinsonyaPOTTY", "bobicrWow", "elcesarShrek", "sinsonyaEVIL", "eresPENDEJO"])
def test_emote_shape(tok):
    assert looks_like_emote(tok)


@pytest.mark.parametrize("tok", ["idiotaXD", "pendejoLOL", "eresUnPendejo", "hola", "Kappa", "jajaJAJA", "XD"])
def test_not_emote_shape(tok):
    assert not looks_like_emote(tok)


def test_strip_known_emotes_and_shape():
    e = Emotes({"KEKW", "catJAM"})
    s = e.strip("KEKW  catJAM")
    assert (s.text, s.removed, s.emote_shaped) == ("", 2, False)
    s = e.strip("KEKW sinsonyaPOTTY bobicrWow")
    assert (s.text, s.emote_shaped) == ("sinsonyaPOTTY bobicrWow", True)
    assert not e.strip("jaja sinsonyaPOTTY").emote_shaped
    assert e.strip("kekw").text == "kekw"  # distingue mayúsculas


async def test_load_providers_and_survive_failures():
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "7tv.io/v3/emote-sets/global" in url:
            return httpx.Response(200, json={"emotes": [{"name": "catJAM"}]})
        if "7tv.io/v3/users/twitch" in url:
            return httpx.Response(404, json={})
        if "betterttv.net/3/cached/emotes/global" in url:
            return httpx.Response(200, json=[{"code": "KEKW"}])
        if "betterttv.net/3/cached/users" in url:
            return httpx.Response(200, json={"channelEmotes": [{"code": "lazaHype"}], "sharedEmotes": [{"code": "pepeD"}]})
        if "frankerfacez.com/v1/set/global" in url:
            return httpx.Response(500)
        return httpx.Response(200, json={"room": {"set": 9}, "sets": {"9": {"emoticons": [{"name": "OMEGALUL"}]}}})

    e = Emotes(http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    counts, failed = await e.load("123")
    assert e.names == {"catJAM", "KEKW", "lazaHype", "pepeD", "OMEGALUL"}
    assert failed == ["ffz"] and counts["7tv canal"] == 0


async def test_total_failure_keeps_previous_list():
    e = Emotes({"KEKW"}, http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    _, failed = await e.load("1")
    assert len(failed) == 6 and e.names == {"KEKW"}


# ---------- oleadas ----------

def test_wave_needs_three_accounts_and_expires():
    clock = [0.0]
    w = Waves(window_s=30, clock=lambda: clock[0])
    k = w.observe("a", "gg")
    w.remember(k, "veredicto")
    w.observe("a", "gg")
    w.observe("b", "gg")
    assert w.reusable(k) is None  # dos cuentas
    w.observe("c", "GG")
    assert w.reusable(k) == "veredicto"
    clock[0] = 31
    w.observe("d", "otra cosa")
    assert w.reusable(k) is None and w.size(k) == 0


# ---------- registro ----------

def test_chatlog_rotates_by_day_and_purges(tmp_path):
    now = [time.mktime((2026, 11, 1, 12, 0, 0, 0, 0, -1))]
    log = ChatLog(tmp_path, retention_days=30, clock=lambda: now[0])
    log.write({"t": "msg", "texto": "hola"})
    now[0] += 86400
    log.write({"t": "msg", "texto": "otro día"})
    log.close()
    assert sorted(f.name for f in tmp_path.iterdir()) == ["2026-11-01.jsonl", "2026-11-02.jsonl"]
    assert json.loads((tmp_path / "2026-11-02.jsonl").read_text())["texto"] == "otro día"
    now[0] += 30 * 86400
    assert log.purge() == 1
    assert [f.name for f in tmp_path.iterdir()] == ["2026-11-02.jsonl"]


def test_chatlog_never_raises(tmp_path):
    (tmp_path / "f").write_text("no es un directorio")
    log = ChatLog(tmp_path / "f", 30)
    log.write({"t": "msg"})  # no lanza


# ---------- anonimizado ----------

def test_anonymize_example():
    ex = {"autor": "NochiPapoi", "texto": "@lazarydev eres un crack, y tú @Kevin_MC no, kevin_mc", "categoria": "ninguna",
          "contexto": [["kevin_mc", "hola nochipapoi"], ["luna", "hola"]], "previos": ["sinsonyaPOTTY"],
          "responde_a": ["luna", "qué tal @nochipapoi"]}
    out = anonymize_example(ex, streamer="lazarydev")
    assert out["autor"] == "viewer1"
    assert out["texto"] == "@streamer eres un crack, y tú @viewer2 no, viewer2"
    assert out["contexto"] == [["viewer2", "hola viewer1"], ["viewer3", "hola"]]
    assert out["responde_a"] == ["viewer3", "qué tal @viewer1"]
    blob = json.dumps(out).lower()
    assert "nochipapoi" not in blob and "kevin" not in blob and "lazarydev" not in blob


def test_p95_with_few_samples_is_not_the_minimum():
    from papoibot.metrics import p95
    assert p95([100, 300]) == 300 and p95([5]) == 5 and p95(range(1, 101)) == 95 and p95([]) == 0


def test_metrics_line():
    m = Metrics()
    assert "sin datos" in m.line()
    for x in (10, 20, 30):
        m.add("modelo", x)
    m.add("twitch", None)
    assert m.line() == "tiempos p50/p95 (ms): modelo 20/30"
