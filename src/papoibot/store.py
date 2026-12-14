"""SQLite local: mensajes marcados, strikes, incidentes, lista de confianza y asistencia para el VIP automático."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

# Esquema original (versión 0). Los cambios posteriores van en MIGRATIONS.
SCHEMA = """
CREATE TABLE IF NOT EXISTS flagged (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    message_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    login TEXT NOT NULL,
    text TEXT NOT NULL,
    context TEXT NOT NULL,      -- JSON con lo que vio el modelo
    category TEXT NOT NULL,
    confidence REAL NOT NULL,
    probs TEXT NOT NULL,
    action TEXT NOT NULL,       -- nada | aviso | borrar | borrar_fallido | deshecho | automod_*
    shadow INTEGER NOT NULL,
    timeout_s INTEGER NOT NULL DEFAULT 0,
    latency_ms REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS flagged_user ON flagged(user_id, ts);
CREATE TABLE IF NOT EXISTS strikes (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    user_id TEXT NOT NULL,
    login TEXT NOT NULL,
    flagged_id INTEGER NOT NULL REFERENCES flagged(id),  -- primer mensaje del incidente
    shadow INTEGER NOT NULL,    -- los strikes en sombra no cuentan al pasar a modo real
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS strikes_user ON strikes(user_id, ts);
"""

# MIGRATIONS[i] lleva la base de la versión i a la i+1 (PRAGMA user_version).
MIGRATIONS = [
    # 1: un strike agrupa todos los borrados de una ráfaga (incidente)
    """
    ALTER TABLE flagged ADD COLUMN strike_id INTEGER;
    UPDATE flagged SET strike_id = (SELECT id FROM strikes WHERE strikes.flagged_id = flagged.id);
    CREATE INDEX flagged_strike ON flagged(strike_id);
    """,
    # 2: tiempos por etapa (JSON)
    "ALTER TABLE flagged ADD COLUMN timings TEXT;",
    # 3: lista de confianza (!papoi confiar)
    """
    CREATE TABLE trusted (
        user_id TEXT PRIMARY KEY,
        login TEXT NOT NULL,
        added_by TEXT NOT NULL,
        ts REAL NOT NULL
    );
    """,
    # 4: caché de categorías de Twitch (nombre buscado → categoría encontrada)
    """
    CREATE TABLE categories (
        query TEXT PRIMARY KEY COLLATE NOCASE,
        game_id TEXT NOT NULL,
        name TEXT NOT NULL,
        ts REAL NOT NULL
    );
    """,
    # 5: historial de títulos del stream (el estilo que imita el modelo al generar uno)
    "CREATE TABLE titles (title TEXT PRIMARY KEY, ts REAL NOT NULL);",
    # 6: comandos creados desde el chat (!papoi cmd) y follows ya agradecidos
    """
    CREATE TABLE custom_commands (
        name TEXT PRIMARY KEY COLLATE NOCASE,
        response TEXT NOT NULL,
        added_by TEXT NOT NULL,
        ts REAL NOT NULL
    );
    CREATE TABLE follows_thanked (
        user_id TEXT PRIMARY KEY,
        login TEXT NOT NULL,
        ts REAL NOT NULL
    );
    """,
    # 7: VIP automático. Solo quién vino a cada directo (sin mensajes) y a quién dio VIP el bot.
    """
    CREATE TABLE vip_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,  -- sin reutilizar ids de directos borrados
        stream_id TEXT NOT NULL,    -- último id de directo de Twitch visto en la sesión
        started REAL NOT NULL,
        last_seen REAL NOT NULL,
        closed INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE vip_attendance (
        session_id INTEGER NOT NULL,
        user_id TEXT NOT NULL,
        login TEXT NOT NULL,
        PRIMARY KEY (session_id, user_id)
    );
    CREATE INDEX vip_attendance_user ON vip_attendance(user_id);
    CREATE TABLE vip_users (
        user_id TEXT PRIMARY KEY,
        login TEXT NOT NULL,
        status TEXT NOT NULL,       -- auto: VIP que dio el bot | excluido: nunca recibe VIP automático
        ts REAL NOT NULL
    );
    """,
]


@dataclass
class VipSession:
    id: int
    stream_id: str
    started: float
    last_seen: float


@dataclass
class FlagRow:
    id: int
    message_id: str
    user_id: str
    login: str
    text: str
    context: dict
    category: str
    action: str
    shadow: bool
    timeout_s: int


@dataclass
class Incident:
    """Un strike y todos los mensajes borrados que cuentan para él."""
    strike_id: int
    user_id: str
    login: str
    shadow: bool
    rows: list[FlagRow] = field(default_factory=list)


_FLAG_COLS = "id, message_id, user_id, login, text, context, category, action, shadow, timeout_s"


def _flag(row) -> FlagRow:
    return FlagRow(*row[:5], json.loads(row[5]), row[6], row[7], bool(row[8]), row[9])


class Store:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path)
        # WAL + NORMAL: cada commit no espera a un fsync; una caída del PC puede perder el último
        # segundo de registros, nunca corromper la base.
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        (version,) = self.db.execute("PRAGMA user_version").fetchone()
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            self.db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={i};\nCOMMIT;")

    @property
    def version(self) -> int:
        return self.db.execute("PRAGMA user_version").fetchone()[0]

    def close(self) -> None:
        self.db.close()

    # ---------- mensajes marcados y strikes ----------

    def record_flag(self, *, message_id: str, user_id: str, login: str, text: str, context: dict,
                    category: str, confidence: float, probs: dict, action: str, shadow: bool,
                    timeout_s: int, latency_ms: float, strike_id: int | None = None,
                    timings: dict | None = None, now: float | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO flagged (ts, message_id, user_id, login, text, context, category, confidence,"
            " probs, action, shadow, timeout_s, latency_ms, strike_id, timings)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now or time.time(), message_id, user_id, login, text, json.dumps(context, ensure_ascii=False),
             category, confidence, json.dumps(probs), action, int(shadow), timeout_s, latency_ms,
             strike_id, json.dumps(timings) if timings else None),
        )
        self.db.commit()
        return cur.lastrowid

    def active_strikes(self, user_id: str, hours: float, *, shadow: bool, now: float | None = None) -> int:
        since = (now or time.time()) - hours * 3600
        (n,) = self.db.execute(
            "SELECT COUNT(*) FROM strikes WHERE user_id=? AND revoked=0 AND shadow=? AND ts>=?",
            (user_id, int(shadow), since),
        ).fetchone()
        return n

    def add_strike(self, user_id: str, login: str, flagged_id: int, *, shadow: bool, now: float | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO strikes (ts, user_id, login, flagged_id, shadow) VALUES (?,?,?,?,?)",
            (now or time.time(), user_id, login, flagged_id, int(shadow)),
        )
        self.db.execute("UPDATE flagged SET strike_id=? WHERE id=?", (cur.lastrowid, flagged_id))
        self.db.commit()
        return cur.lastrowid

    def open_incident(self, user_id: str, window_s: float, *, shadow: bool, now: float | None = None) -> int | None:
        """Strike vigente que empezó hace menos de window_s: los borrados de la misma ráfaga cuentan para él.

        La ventana es fija desde el inicio del incidente; si fuera deslizante, alguien que no para
        de insultar nunca subiría de strike.
        """
        row = self.db.execute(
            "SELECT id FROM strikes WHERE user_id=? AND revoked=0 AND shadow=? AND ts>=? ORDER BY ts DESC LIMIT 1",
            (user_id, int(shadow), (now or time.time()) - window_s),
        ).fetchone()
        return row[0] if row else None

    def last_incident(self, login: str) -> Incident | None:
        """Último strike no deshecho de un usuario (real o en sombra), con sus mensajes, para !papoi undo."""
        row = self.db.execute(
            "SELECT id, user_id, login, shadow FROM strikes WHERE lower(login)=lower(?) AND revoked=0"
            " ORDER BY ts DESC, id DESC LIMIT 1",
            (login,),
        ).fetchone()
        if not row:
            return None
        rows = self.db.execute(
            f"SELECT {_FLAG_COLS} FROM flagged WHERE strike_id=? AND action='borrar' ORDER BY ts, id", (row[0],)
        ).fetchall()
        return Incident(row[0], row[1], row[2], bool(row[3]), [_flag(r) for r in rows])

    def revoke_incident(self, strike_id: int) -> None:
        self.db.execute("UPDATE strikes SET revoked=1 WHERE id=?", (strike_id,))
        self.db.execute("UPDATE flagged SET action='deshecho' WHERE strike_id=? AND action='borrar'", (strike_id,))
        self.db.commit()

    def revoke_active(self, login: str, hours: float, *, shadow: bool, now: float | None = None) -> tuple[int, str | None]:
        """!papoi perdonar: retira los strikes vigentes sin marcarlos como falso positivo."""
        since = (now or time.time()) - hours * 3600
        rows = self.db.execute(
            "SELECT id, user_id FROM strikes WHERE lower(login)=lower(?) AND revoked=0 AND shadow=? AND ts>=?",
            (login, int(shadow), since),
        ).fetchall()
        if rows:
            self.db.executemany("UPDATE strikes SET revoked=1 WHERE id=?", [(r[0],) for r in rows])
            self.db.commit()
        return len(rows), (rows[0][1] if rows else None)

    def strikes_since(self, user_id: str, since: float) -> int:
        """Strikes no retirados desde since, reales o en sombra."""
        (n,) = self.db.execute("SELECT COUNT(*) FROM strikes WHERE user_id=? AND revoked=0 AND ts>=?",
                               (user_id, since)).fetchone()
        return n

    def strike_counts(self, login: str, hours: float, now: float | None = None) -> dict[str, int]:
        since = (now or time.time()) - hours * 3600
        rows = self.db.execute(
            "SELECT shadow, COUNT(*) FROM strikes WHERE lower(login)=lower(?) AND revoked=0 AND ts>=? GROUP BY shadow",
            (login, since),
        ).fetchall()
        counts = {"real": 0, "sombra": 0}
        for shadow, n in rows:
            counts["sombra" if shadow else "real"] = n
        return counts

    def stats(self, since: float) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT action, COUNT(*) FROM flagged WHERE ts>=? GROUP BY action", (since,)
        ).fetchall()
        return dict(rows)

    def purge(self, days: int, now: float | None = None) -> int:
        cutoff = (now or time.time()) - days * 86400
        self.db.execute("DELETE FROM strikes WHERE ts<?", (cutoff,))
        cur = self.db.execute(
            "DELETE FROM flagged WHERE ts<? AND id NOT IN (SELECT flagged_id FROM strikes)", (cutoff,)
        )
        self.db.commit()
        return cur.rowcount

    # ---------- lista de confianza ----------

    def trust(self, user_id: str, login: str, added_by: str, now: float | None = None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO trusted (user_id, login, added_by, ts) VALUES (?,?,?,?)",
            (user_id, login, added_by, now or time.time()),
        )
        self.db.commit()

    def untrust(self, login: str) -> str | None:
        row = self.db.execute("SELECT user_id FROM trusted WHERE lower(login)=lower(?)", (login,)).fetchone()
        if not row:
            return None
        self.db.execute("DELETE FROM trusted WHERE user_id=?", (row[0],))
        self.db.commit()
        return row[0]

    def trusted_ids(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT user_id FROM trusted")}

    # ---------- caché de categorías ----------

    def category(self, query: str) -> tuple[str, str] | None:
        row = self.db.execute("SELECT game_id, name FROM categories WHERE query=?", (query,)).fetchone()
        return (row[0], row[1]) if row else None

    def save_category(self, query: str, game_id: str, name: str, now: float | None = None) -> None:
        self.db.execute("INSERT OR REPLACE INTO categories (query, game_id, name, ts) VALUES (?,?,?,?)",
                        (query, game_id, name, now or time.time()))
        self.db.commit()

    # ---------- historial de títulos ----------

    def add_title(self, title: str, now: float | None = None, keep: int = 20) -> None:
        """Guarda un título (si ya estaba, pasa a ser el más reciente) y deja solo los keep últimos."""
        self.db.execute("INSERT OR REPLACE INTO titles (title, ts) VALUES (?,?)", (title, now or time.time()))
        self.db.execute("DELETE FROM titles WHERE title NOT IN (SELECT title FROM titles ORDER BY ts DESC LIMIT ?)",
                        (keep,))
        self.db.commit()

    def recent_titles(self, n: int) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT title FROM titles ORDER BY ts DESC LIMIT ?", (n,))]

    # ---------- comandos del chat (!papoi cmd) ----------

    def set_command(self, name: str, response: str, added_by: str, now: float | None = None) -> None:
        self.db.execute("INSERT OR REPLACE INTO custom_commands (name, response, added_by, ts) VALUES (?,?,?,?)",
                        (name, response, added_by, now or time.time()))
        self.db.commit()

    def delete_command(self, name: str) -> bool:
        cur = self.db.execute("DELETE FROM custom_commands WHERE name=?", (name,))
        self.db.commit()
        return cur.rowcount > 0

    def custom_commands(self) -> dict[str, str]:
        return {r[0].lower(): r[1] for r in self.db.execute("SELECT name, response FROM custom_commands ORDER BY name")}

    # ---------- follows agradecidos ----------

    def follow_thanked(self, user_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM follows_thanked WHERE user_id=?", (user_id,)).fetchone() is not None

    def mark_follow_thanked(self, user_id: str, login: str, now: float | None = None) -> None:
        self.db.execute("INSERT OR IGNORE INTO follows_thanked (user_id, login, ts) VALUES (?,?,?)",
                        (user_id, login, now or time.time()))
        self.db.commit()

    # ---------- VIP automático ----------

    def vip_open_sessions(self) -> list[VipSession]:
        rows = self.db.execute("SELECT id, stream_id, started, last_seen FROM vip_sessions WHERE closed=0 ORDER BY started")
        return [VipSession(*r) for r in rows]

    def vip_new_session(self, stream_id: str, started: float, now: float) -> VipSession:
        cur = self.db.execute("INSERT INTO vip_sessions (stream_id, started, last_seen) VALUES (?,?,?)",
                              (stream_id, started, now))
        self.db.commit()
        return VipSession(cur.lastrowid, stream_id, started, now)

    def vip_touch(self, session_id: int, stream_id: str, now: float) -> None:
        self.db.execute("UPDATE vip_sessions SET stream_id=?, last_seen=? WHERE id=?", (stream_id, now, session_id))
        self.db.commit()

    def vip_close(self, session_id: int) -> None:
        self.db.execute("UPDATE vip_sessions SET closed=1 WHERE id=?", (session_id,))
        self.db.commit()

    def vip_drop_session(self, session_id: int) -> None:
        """Directo demasiado corto: no cuenta ni a favor ni en contra."""
        self.db.execute("DELETE FROM vip_attendance WHERE session_id=?", (session_id,))
        self.db.execute("DELETE FROM vip_sessions WHERE id=?", (session_id,))
        self.db.commit()

    def vip_keep_sessions(self, keep: int) -> None:
        """Deja solo los keep directos más recientes (y su asistencia)."""
        old = [r[0] for r in self.db.execute("SELECT id FROM vip_sessions ORDER BY started DESC LIMIT -1 OFFSET ?",
                                             (keep,))]
        if old:
            self.db.executemany("DELETE FROM vip_attendance WHERE session_id=?", [(i,) for i in old])
            self.db.executemany("DELETE FROM vip_sessions WHERE id=?", [(i,) for i in old])
            self.db.commit()

    def vip_mark(self, session_id: int, user_id: str, login: str) -> None:
        self.db.execute("INSERT INTO vip_attendance (session_id, user_id, login) VALUES (?,?,?)"
                        " ON CONFLICT DO UPDATE SET login=excluded.login", (session_id, user_id, login))
        self.db.commit()

    def vip_attended(self, session_id: int, user_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM vip_attendance WHERE session_id=? AND user_id=?",
                               (session_id, user_id)).fetchone() is not None

    def vip_session_users(self, session_id: int) -> dict[str, str]:
        return dict(self.db.execute("SELECT user_id, login FROM vip_attendance WHERE session_id=?", (session_id,)).fetchall())

    def vip_attendance(self, user_id: str, last: int) -> tuple[int, int]:
        """(directos a los que vino, directos contados) entre los last más recientes."""
        ids = [r[0] for r in self.db.execute("SELECT id FROM vip_sessions ORDER BY started DESC LIMIT ?", (last,))]
        if not ids:
            return 0, 0
        (n,) = self.db.execute(
            f"SELECT COUNT(*) FROM vip_attendance WHERE user_id=? AND session_id IN ({','.join('?' * len(ids))})",
            (user_id, *ids)).fetchone()
        return n, len(ids)

    def vip_regulars(self, minimum: int, last: int) -> list[tuple[str, str]]:
        """(user_id, login) de quien vino a minimum o más de los last directos más recientes."""
        rows = self.db.execute(
            "SELECT user_id, MAX(login) FROM vip_attendance WHERE session_id IN"
            " (SELECT id FROM vip_sessions ORDER BY started DESC LIMIT ?)"
            " GROUP BY user_id HAVING COUNT(*) >= ? ORDER BY COUNT(*) DESC, MAX(login)", (last, minimum))
        return [(r[0], r[1]) for r in rows]

    def vip_session_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM vip_sessions").fetchone()[0]

    def vip_find(self, login: str) -> str | None:
        """user_id de un login que el bot conoce (asistencia o lista de VIP), sin preguntar a Twitch."""
        row = self.db.execute(
            "SELECT user_id FROM vip_users WHERE lower(login)=lower(?)"
            " UNION ALL SELECT user_id FROM vip_attendance WHERE lower(login)=lower(?) LIMIT 1", (login, login)).fetchone()
        return row[0] if row else None

    def vip_users(self, status: str) -> dict[str, str]:
        """user_id → login de la lista de VIP con ese estado (auto | excluido)."""
        return dict(self.db.execute("SELECT user_id, login FROM vip_users WHERE status=?", (status,)).fetchall())

    def vip_status(self, user_id: str) -> str | None:
        row = self.db.execute("SELECT status FROM vip_users WHERE user_id=?", (user_id,)).fetchone()
        return row[0] if row else None

    def vip_set(self, user_id: str, login: str, status: str, now: float | None = None) -> None:
        self.db.execute("INSERT OR REPLACE INTO vip_users (user_id, login, status, ts) VALUES (?,?,?,?)",
                        (user_id, login, status, now or time.time()))
        self.db.commit()

    def vip_unset(self, user_id: str) -> None:
        self.db.execute("DELETE FROM vip_users WHERE user_id=?", (user_id,))
        self.db.commit()

    def vip_forget_attendance(self, user_id: str) -> None:
        self.db.execute("DELETE FROM vip_attendance WHERE user_id=?", (user_id,))
        self.db.commit()
