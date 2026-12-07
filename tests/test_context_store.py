import sqlite3

from papoibot.commands import parse_command
from papoibot.context import ChatContext, ChatMsg
from papoibot.store import MIGRATIONS, SCHEMA, Store


def m(i, user="u", ts=0.0, text="hola"):
    return ChatMsg(id=f"m{i}", user_id=user, login=user, text=text, ts=ts)


def test_snapshot_only_sees_earlier_messages():
    ctx = ChatContext(channel_n=15)
    a = ctx.add(m(1, ts=0, text="antes"))
    b = ctx.add(m(2, user="otro", ts=1, text="durante"))
    ctx.add(m(3, ts=2, text="después"))
    assert [c.text for c in ctx.snapshot(b).channel] == ["antes"]
    assert ctx.snapshot(a).channel == []


def test_snapshot_excludes_current_and_respects_window():
    ctx = ChatContext(channel_n=3, author_n=5, author_window_s=30)
    for i, ts in enumerate([0, 10, 50, 55]):
        ctx.add(m(i, ts=ts))
    ctx.add(m(9, user="otro", ts=56))
    snap = ctx.snapshot(m(10, ts=60))
    assert [c.text for c in snap.channel] == ["hola"] * 3  # solo los 3 últimos del canal
    assert [x.id for x in snap.author_recent] == ["m2", "m3"]  # dentro de 30 s


def test_remove_deleted_messages():
    ctx = ChatContext()
    ctx.add(m(1, ts=0, text="insulto"))
    ctx.add(m(2, ts=1))
    ctx.remove(["m1"])
    snap = ctx.snapshot(m(3, ts=2))
    assert [c.text for c in snap.channel] == ["hola"]
    assert [x.id for x in snap.author_recent] == ["m2"]


KW = dict(user_id="u", login="u", text="x", context={}, category="insulto", confidence=0.9,
          probs={}, action="borrar", shadow=False, timeout_s=0, latency_ms=1)


def test_strikes_expire_and_revoke(tmp_path):
    s = Store(tmp_path / "t.db")
    f1 = s.record_flag(message_id="a", now=1000, **KW)
    f2 = s.record_flag(message_id="b", now=90000, **KW)
    s1 = s.add_strike("u", "u", f1, shadow=False, now=1000)
    s2 = s.add_strike("u", "u", f2, shadow=False, now=90000)
    assert s.active_strikes("u", 24, shadow=False, now=90001) == 1  # el de hace >24 h caducó
    inc = s.last_incident("U")  # login sin distinguir mayúsculas
    assert inc.strike_id == s2 and [r.id for r in inc.rows] == [f2]
    s.revoke_incident(s2)
    assert s.active_strikes("u", 24, shadow=False, now=90001) == 0
    assert s.last_incident("u").strike_id == s1  # un segundo undo pasa al strike anterior
    s.revoke_incident(s1)
    assert s.last_incident("u") is None
    assert s.purge(30, now=90000 + 31 * 86400) == 2


def test_open_incident_window_is_fixed_from_its_start(tmp_path):
    s = Store(tmp_path / "t.db")
    f = s.record_flag(message_id="a", now=1000, **KW)
    sid = s.add_strike("u", "u", f, shadow=False, now=1000)
    assert s.open_incident("u", 30, shadow=False, now=1029) == sid
    assert s.open_incident("u", 30, shadow=False, now=1031) is None
    assert s.open_incident("u", 30, shadow=True, now=1001) is None  # sombra y real no se mezclan


def test_revoke_active_and_counts(tmp_path):
    s = Store(tmp_path / "t.db")
    for i, shadow in enumerate([False, False, True]):
        f = s.record_flag(message_id=f"m{i}", now=1000 + i, **KW)
        s.add_strike("u", "Pepe", f, shadow=shadow, now=1000 + i)
    assert s.strike_counts("pepe", 24, now=2000) == {"real": 2, "sombra": 1}
    assert s.revoke_active("PEPE", 24, shadow=False, now=2000) == (2, "u")
    assert s.strike_counts("pepe", 24, now=2000) == {"real": 0, "sombra": 1}


def test_migrates_existing_v0_database_with_data(tmp_path):
    path = tmp_path / "viejo.db"
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.execute("INSERT INTO flagged (ts, message_id, user_id, login, text, context, category, confidence, probs,"
               " action, shadow, timeout_s, latency_ms) VALUES (1000,'a','u','u','x','{}','insulto',0.9,'{}','borrar',0,0,1)")
    db.execute("INSERT INTO strikes (ts, user_id, login, flagged_id, shadow) VALUES (1000,'u','u',1,0)")
    db.commit()
    db.close()
    s = Store(path)
    assert s.version == len(MIGRATIONS)
    assert s.last_incident("u").rows[0].message_id == "a"  # strike_id rellenado desde strikes.flagged_id
    s.trust("u2", "amigo", "mod")
    assert s.trusted_ids() == {"u2"}
    s.set_command("Hola", "hola {user}", "mod")
    assert s.custom_commands() == {"hola": "hola {user}"} and s.delete_command("HOLA") and not s.delete_command("x")
    s.mark_follow_thanked("u3", "ana")
    s.mark_follow_thanked("u3", "ana")
    assert s.follow_thanked("u3") and not s.follow_thanked("u4")
    s.close()
    assert Store(path).version == len(MIGRATIONS)  # abrir otra vez no repite migraciones


def test_parse_command():
    assert parse_command("!papoi") == ("status", [])
    assert parse_command("!PAPOI undo @Troll") == ("undo", ["Troll"])
    assert parse_command("hola !papoi") is None


def test_block_context_keeps_start_fixed_and_at_least_n_lines():
    ctx = ChatContext(channel_n=3, channel_extra=2)
    msgs = [ctx.add(m(i, user=f"u{i}", ts=i, text=f"l{i}")) for i in range(12)]
    seen = [[c.text for c in ctx.snapshot(x).channel] for x in msgs[3:9]]
    assert seen == [
        ["l0", "l1", "l2"], ["l0", "l1", "l2", "l3"], ["l0", "l1", "l2", "l3", "l4"],  # mismo inicio: caché
        ["l3", "l4", "l5"], ["l3", "l4", "l5", "l6"], ["l3", "l4", "l5", "l6", "l7"],
    ]
    ctx.remove(["m4"])  # un borrado en medio del bloque
    snap = ctx.snapshot(msgs[9])
    assert len(snap.channel) >= 3 and "l4" not in [c.text for c in snap.channel]


def test_fixed_window_without_extra():
    ctx = ChatContext(channel_n=3)
    msgs = [ctx.add(m(i, user=f"u{i}", ts=i, text=f"l{i}")) for i in range(6)]
    assert [c.text for c in ctx.snapshot(msgs[5]).channel] == ["l2", "l3", "l4"]


def test_title_history_keeps_latest_without_duplicates(tmp_path):
    s = Store(tmp_path / "t.db")
    for i in range(25):
        s.add_title(f"t{i}", now=1000 + i)
    s.add_title("t5", now=2000)  # repetido: pasa a ser el más reciente
    assert s.recent_titles(3) == ["t5", "t24", "t23"]
    assert len(s.recent_titles(100)) == 20
