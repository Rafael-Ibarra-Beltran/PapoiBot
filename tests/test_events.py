import asyncio
from types import SimpleNamespace as NS

from papoibot.config import EventsConfig
from papoibot.events import ChatEvent, Thanks
from papoibot.store import Store
from papoibot.twitch_io import to_chat_event


def notice(notice_type, anonymous=False, **meta):
    base = {k: None for k in ("sub", "resub", "sub_gift", "community_sub_gift", "raid")}
    return NS(event=NS(notice_type=notice_type, chatter_is_anonymous=anonymous, chatter_user_name="Pepe",
                       chatter_user_id="u5", chatter_user_login="pepe", **{**base, **meta}))


def test_sub_and_resub():
    assert to_chat_event(notice("sub", sub=NS())) == ChatEvent("sub", "Pepe", "u5", "pepe")
    assert to_chat_event(notice("prime_paid_upgrade")).kind == "sub"
    ev = to_chat_event(notice("resub", resub=NS(cumulative_months=7)))
    assert (ev.kind, ev.months) == ("resub", 7)


def test_gift_bomb_is_thanked_once():
    bomb = to_chat_event(notice("community_sub_gift", community_sub_gift=NS(total=5)))
    assert (bomb.kind, bomb.count) == ("regalo_masivo", 5)
    part = notice("sub_gift", sub_gift=NS(recipient_user_name="Ana", community_gift_id="g1"))
    assert to_chat_event(part) is None  # cada sub del regalo masivo
    single = to_chat_event(notice("sub_gift", sub_gift=NS(recipient_user_name="Ana", community_gift_id=None)))
    assert (single.kind, single.recipient) == ("regalo", "Ana")


def test_anonymous_gift():
    ev = to_chat_event(notice("community_sub_gift", anonymous=True, community_sub_gift=NS(total=3)))
    assert ev.user == "Anónimo"


def test_raid_uses_raider_not_chatter():
    raid = NS(user_id="r1", user_name="Raider", user_login="raider", viewer_count=12)
    ev = to_chat_event(notice("raid", raid=raid))
    assert ev == ChatEvent("raid", "Raider", "r1", "raider", viewers=12)


def test_ignores_shared_chat_and_others():
    assert to_chat_event(notice("shared_chat_sub", sub=NS())) is None
    assert to_chat_event(notice("announcement")) is None
    assert to_chat_event(notice("pay_it_forward")) is None


class Rig:
    def __init__(self, tmp_path, live=True, **cfg):
        self.chat: list[str] = []
        self.alerts: list[str] = []
        self.shoutouts: list[str] = []
        self.spawned = []
        self.live = live
        self.store = Store(tmp_path / "t.db")

        async def shoutout(uid):
            self.shoutouts.append(uid)

        self.thanks = Thanks(EventsConfig(**cfg), store=self.store, say=self.chat.append, is_live=lambda: self.live,
                             alert=self.alerts.append, shoutout=shoutout, spawn=self.spawned.append)

    def close(self):
        for c in self.spawned:
            c.close()


def test_follows_are_batched_and_thanked_once(tmp_path):
    r = Rig(tmp_path, follow_max_nombres=2)
    for i, name in enumerate(["Ana", "Beto", "Caro"]):
        r.thanks.on_follow(f"u{i}", name.lower(), name)
    r.thanks.on_follow("u0", "ana", "Ana")  # repetido en la ventana
    assert len(r.spawned) == 1 and r.chat == []
    r.thanks.flush_follows()
    assert r.chat == ["¡Gracias por el follow, Ana, Beto y 1 más! 💜"]
    r.thanks.on_follow("u1", "beto", "Beto")  # dejó de seguir y volvió
    r.thanks.flush_follows()
    assert len(r.chat) == 1
    r.close()


async def test_follow_window_flushes_by_itself(tmp_path):
    r = Rig(tmp_path, follow_ventana_s=0)
    r.thanks.spawn = lambda coro: asyncio.create_task(coro)
    r.thanks.on_follow("u1", "ana", "Ana")
    await asyncio.sleep(0.01)
    assert r.chat == ["¡Gracias por el follow, Ana! 💜"]


def test_follow_wave_alerts_instead_of_thanking(tmp_path):
    r = Rig(tmp_path, follow_oleada=3)
    t = [0.0]
    r.thanks.clock = lambda: t[0]
    for wave in range(3):
        for i in range(4):
            r.thanks.on_follow(f"b{wave}{i}", f"bot{i}", f"bot{i}")
        r.thanks.flush_follows()
        t[0] += 150
    assert r.chat == [] and "oleada de follow-bots: 4 follows" in r.alerts[0]
    assert len(r.alerts) == 2  # en un ataque largo, un aviso cada 5 min, no uno por ventana
    assert not r.store.follow_thanked("b00")
    r.close()


def test_offline_and_blocked_names(tmp_path):
    r = Rig(tmp_path, live=False, nombres_prohibidos=["nazi"])
    r.thanks.on_follow("u1", "ana", "Ana")
    assert r.spawned == [] and not r.store.follow_thanked("u1")  # fuera de directo: ni se cuenta
    r.live = True
    r.thanks.on_follow("u2", "n4z1lover", "N4Z1_lover")
    r.thanks.on_follow("u3", "ana", "Ana")
    r.thanks.flush_follows()
    assert r.chat == ["¡Gracias por el follow, Ana! 💜"] and r.store.follow_thanked("u2")
    r.close()


def test_offline_thanks_when_configured(tmp_path):
    r = Rig(tmp_path, live=False, solo_en_directo=False)
    r.thanks.on_bits("pepe", 100)
    assert r.chat == ["¡Gracias por los 100 bits, pepe! 💎"]


async def test_raid_thanks_and_shoutout(tmp_path):
    r = Rig(tmp_path)
    await r.thanks.on_event(ChatEvent("raid", "Raider", "r1", "raider", viewers=12))
    assert r.chat == ["¡Raider llegó con una raid de 12! Bienvenidos 🎉 Síganle en twitch.tv/raider"]
    assert r.shoutouts == ["r1"]


async def test_shoutout_failure_is_not_fatal(tmp_path):
    r = Rig(tmp_path)

    async def fail(uid):
        raise RuntimeError("no está en directo")

    r.thanks.shoutout = fail
    await r.thanks.on_event(ChatEvent("raid", "Raider", "r1", "raider", viewers=1))
    assert len(r.chat) == 1


async def test_subs_gifts_and_disabled_template(tmp_path):
    r = Rig(tmp_path, sub="")
    await r.thanks.on_event(ChatEvent("sub", "Pepe"))
    await r.thanks.on_event(ChatEvent("resub", "Pepe", months=7))
    await r.thanks.on_event(ChatEvent("regalo_masivo", "Pepe", count=1))
    await r.thanks.on_event(ChatEvent("regalo", "Pepe", recipient="Ana"))
    assert r.chat == ["¡Gracias por los 7 meses de sub, Pepe! 💜", "¡Gracias Pepe por regalar 1 sub! 🎁",
                      "¡Gracias Pepe por regalarle una sub a Ana! 🎁"]


def test_bits_minimum(tmp_path):
    r = Rig(tmp_path, bits_minimo=100)
    r.thanks.on_bits("pepe", 50)
    r.thanks.on_bits("pepe", 100)
    assert r.chat == ["¡Gracias por los 100 bits, pepe! 💎"]
