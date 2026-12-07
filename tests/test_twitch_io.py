import asyncio
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace as NS

from papoibot.twitch_io import held_to_chat_msg, sent_at, submit, text_without_emotes, to_chat_msg


def frag(type_, text):
    return NS(type=type_, text=text)


def test_removes_emotes_keeps_text_and_mentions():
    msg = NS(text="jaja sinsonyaEVIL @pepe eres un crack Kappa",
             fragments=[frag("text", "jaja "), frag("emote", "sinsonyaEVIL"), frag("text", " "),
                        frag("mention", "@pepe"), frag("text", " eres un crack "), frag("emote", "Kappa")])
    assert text_without_emotes(msg) == "jaja @pepe eres un crack"


def test_only_emotes_is_empty():
    msg = NS(text="sinsonyaEVIL Kappa", fragments=[frag("emote", "sinsonyaEVIL"), frag("text", " "), frag("emote", "Kappa")])
    assert text_without_emotes(msg) == ""


def test_without_fragments_uses_plain_text():
    assert text_without_emotes(NS(text="hola", fragments=None)) == "hola"


async def test_event_from_socket_thread_wakes_main_loop():
    """El bucle principal está parado esperando (como con el chat tranquilo y solo sleep(60) pendiente):
    un mensaje que llega por el hilo de EventSub debe procesarse al momento."""
    loop = asyncio.get_running_loop()
    done = asyncio.Event()

    async def on_message():
        done.set()

    def from_socket_thread():
        time.sleep(0.1)  # para entonces el bucle principal ya está dormido en select()
        submit(on_message(), loop)

    t0 = time.monotonic()
    threading.Thread(target=from_socket_thread).start()
    await asyncio.wait_for(done.wait(), 5)
    assert time.monotonic() - t0 < 1.0


def test_sent_at_reads_eventsub_metadata_in_utc():
    ts = datetime(2026, 11, 29, 8, 0, 0, 500000, tzinfo=UTC)
    assert sent_at(NS(metadata=NS(message_timestamp=ts))) == ts.timestamp()
    assert sent_at(NS(metadata=NS(message_timestamp=ts.replace(tzinfo=None)))) == ts.timestamp()
    assert sent_at(NS()) is None


def test_held_v2_payload():
    payload = {
        "metadata": {"message_timestamp": "2026-11-29T08:00:00.123456789Z"},
        "event": {
            "broadcaster_user_id": "1", "user_id": "5", "user_login": "pepe", "user_name": "Pepe",
            "message_id": "abc", "reason": "automod",
            "message": {"text": "eres un idiota Kappa", "fragments": [
                {"type": "text", "text": "eres un idiota "}, {"type": "emote", "text": "Kappa"}]},
            "automod": {"category": "aggressive", "level": 3, "boundaries": []}, "blocked_term": None,
            "held_at": "2026-11-29T08:00:00Z",
        },
    }
    msg = held_to_chat_msg(payload)
    assert (msg.id, msg.user_id, msg.login, msg.text, msg.held) == ("abc", "5", "pepe", "eres un idiota", True)
    assert abs(msg.sent_at - datetime(2026, 11, 29, 8, 0, 0, 123456, tzinfo=UTC).timestamp()) < 1e-6
    payload["event"]["reason"] = "blocked_term"
    assert held_to_chat_msg(payload) is None  # los términos bloqueados del canal los decide un mod


def chat_event(cheer=None):
    e = NS(message_id="m1", chatter_user_id="5", chatter_user_login="pepe", reply=None, badges=[], cheer=cheer,
           message=NS(text="Cheer100 vamos", fragments=[frag("cheermote", "Cheer100"), frag("text", " vamos")]))
    return NS(event=e, metadata=NS(message_timestamp=None))


def test_cheer_bits_reach_chat_msg():
    assert to_chat_msg(chat_event(NS(bits=100))).bits == 100
    assert to_chat_msg(chat_event()).bits == 0
