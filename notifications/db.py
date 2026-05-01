"""
SQLite persistence layer for the notification module.
All functions accept db_path — no global state.
Thread safety: SQLite WAL mode + short-lived connections per call.
"""
import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def norm_player_name(s: str) -> str:
    """Strip accents, uppercase, collapse spaces. Mirrors _norm() in scraper.py."""
    s = unicodedata.normalize('NFD', s)
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s.strip().upper())


EMAIL_RE = re.compile(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$')
E164_RE  = re.compile(r'^\+[1-9]\d{7,14}$')


def validate_email(addr: str) -> bool:
    return bool(addr and EMAIL_RE.match(addr.strip()))


def validate_phone(phone: str) -> bool:
    """Validate E.164 international format: +countrycode + digits."""
    return bool(phone and E164_RE.match(phone.strip()))


@contextmanager
def _conn(db_path: str):
    con = sqlite3.connect(db_path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA foreign_keys=ON')
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Bootstrap / schema
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS recipients (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    email       TEXT    UNIQUE,
    whatsapp    TEXT    UNIQUE,
    email_valid INTEGER NOT NULL DEFAULT 0,
    wa_valid    INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS lists (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS list_members (
    list_id      INTEGER NOT NULL REFERENCES lists(id)      ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES recipients(id) ON DELETE CASCADE,
    PRIMARY KEY (list_id, recipient_id)
);

CREATE TABLE IF NOT EXISTS player_watchlists (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS watchlist_entries (
    watchlist_id INTEGER NOT NULL REFERENCES player_watchlists(id) ON DELETE CASCADE,
    player_name  TEXT    NOT NULL,
    PRIMARY KEY (watchlist_id, player_name)
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_ref TEXT,
    player_nrs     TEXT,
    watchlist_id   INTEGER REFERENCES player_watchlists(id) ON DELETE CASCADE,
    event_type     TEXT    NOT NULL CHECK(event_type IN ('new_result','new_pairings','all')),
    recipient_id   INTEGER REFERENCES recipients(id) ON DELETE CASCADE,
    list_id        INTEGER REFERENCES lists(id)      ON DELETE CASCADE,
    channels       TEXT    NOT NULL DEFAULT 'email,whatsapp',
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_sub_tournament ON subscriptions(tournament_ref);
CREATE INDEX IF NOT EXISTS ix_sub_watchlist  ON subscriptions(watchlist_id);

CREATE TABLE IF NOT EXISTS templates (
    event_type  TEXT NOT NULL,
    channel     TEXT NOT NULL,
    subject     TEXT,
    body        TEXT NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (event_type, channel)
);

CREATE TABLE IF NOT EXISTS notif_queue (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_hash      TEXT    NOT NULL UNIQUE,
    subscription_id INTEGER REFERENCES subscriptions(id) ON DELETE SET NULL,
    recipient_id    INTEGER NOT NULL REFERENCES recipients(id) ON DELETE CASCADE,
    channel         TEXT    NOT NULL CHECK(channel IN ('email','whatsapp')),
    tournament_ref  TEXT    NOT NULL,
    event_type      TEXT    NOT NULL,
    player_nr       INTEGER NOT NULL,
    player_name     TEXT    NOT NULL DEFAULT '',
    payload_json    TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'pending'
                            CHECK(status IN ('pending','sent','failed','skipped')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT    NOT NULL DEFAULT (datetime('now')),
    last_error      TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    sent_at         TEXT
);

CREATE INDEX IF NOT EXISTS ix_queue_status ON notif_queue(status, next_attempt_at);

CREATE TABLE IF NOT EXISTS notif_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_hash     TEXT    NOT NULL,
    recipient_id   INTEGER,
    recipient_name TEXT,
    channel        TEXT    NOT NULL,
    tournament_ref TEXT    NOT NULL,
    event_type     TEXT    NOT NULL,
    player_nr      INTEGER NOT NULL,
    player_name    TEXT,
    status         TEXT    NOT NULL,
    error_msg      TEXT,
    attempts       INTEGER,
    sent_at        TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_history_tournament ON notif_history(tournament_ref);
CREATE INDEX IF NOT EXISTS ix_history_sent_at    ON notif_history(sent_at);

CREATE TABLE IF NOT EXISTS tournament_snapshots (
    tournament_ref TEXT    NOT NULL,
    player_nr      INTEGER NOT NULL,
    rounds_json    TEXT    NOT NULL,
    num_rounds     INTEGER NOT NULL DEFAULT 0,
    updated_at     TEXT    NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (tournament_ref, player_nr)
);

CREATE TABLE IF NOT EXISTS notif_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT NOT NULL DEFAULT 'INFO',
    component  TEXT,
    message    TEXT NOT NULL,
    detail     TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_log_created ON notif_log(created_at);

CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def bootstrap_db(db_path: str) -> None:
    """Create all tables if they don't exist. Idempotent."""
    with _conn(db_path) as con:
        con.executescript(_SCHEMA)
        con.execute("INSERT OR IGNORE INTO schema_version (version) VALUES (1)")


# ---------------------------------------------------------------------------
# Recipients
# ---------------------------------------------------------------------------

def get_recipients(db_path: str) -> list:
    with _conn(db_path) as con:
        rows = con.execute(
            "SELECT id, name, email, whatsapp, email_valid, wa_valid, active, created_at "
            "FROM recipients ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]


def get_recipient(db_path: str, rid: int) -> Optional[dict]:
    with _conn(db_path) as con:
        row = con.execute("SELECT * FROM recipients WHERE id = ?", (rid,)).fetchone()
        return dict(row) if row else None


def create_recipient(db_path: str, name: str, email: Optional[str] = None,
                     whatsapp: Optional[str] = None) -> int:
    email    = email.strip()    if email    else None
    whatsapp = whatsapp.strip() if whatsapp else None
    with _conn(db_path) as con:
        cur = con.execute(
            "INSERT INTO recipients (name, email, whatsapp, email_valid, wa_valid) "
            "VALUES (?, ?, ?, ?, ?)",
            (name,
             email    or None,
             whatsapp or None,
             1 if validate_email(email)   else 0,
             1 if validate_phone(whatsapp) else 0)
        )
        return cur.lastrowid


def update_recipient(db_path: str, rid: int, **fields) -> None:
    allowed = {'name', 'email', 'whatsapp', 'active', 'email_valid', 'wa_valid'}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if 'email' in sets and sets['email']:
        sets['email_valid'] = 1 if validate_email(sets['email']) else 0
    if 'whatsapp' in sets and sets['whatsapp']:
        sets['wa_valid'] = 1 if validate_phone(sets['whatsapp']) else 0
    sets['updated_at'] = _now()
    clause = ', '.join(f'{k} = ?' for k in sets)
    values = list(sets.values()) + [rid]
    with _conn(db_path) as con:
        con.execute(f"UPDATE recipients SET {clause} WHERE id = ?", values)


def delete_recipient(db_path: str, rid: int) -> None:
    with _conn(db_path) as con:
        con.execute("DELETE FROM recipients WHERE id = ?", (rid,))


# ---------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------

def get_lists(db_path: str) -> list:
    with _conn(db_path) as con:
        lists_rows = con.execute(
            "SELECT id, name, created_at FROM lists ORDER BY name"
        ).fetchall()
        result = []
        for lst in lists_rows:
            members = con.execute(
                "SELECT r.id, r.name, r.email, r.whatsapp FROM list_members lm "
                "JOIN recipients r ON r.id = lm.recipient_id WHERE lm.list_id = ?",
                (lst['id'],)
            ).fetchall()
            d = dict(lst)
            d['members'] = [dict(m) for m in members]
            result.append(d)
        return result


def create_list(db_path: str, name: str) -> int:
    with _conn(db_path) as con:
        cur = con.execute("INSERT INTO lists (name) VALUES (?)", (name,))
        return cur.lastrowid


def update_list(db_path: str, lid: int, name: Optional[str] = None,
                member_ids: Optional[list] = None) -> None:
    with _conn(db_path) as con:
        if name:
            con.execute("UPDATE lists SET name = ? WHERE id = ?", (name, lid))
        if member_ids is not None:
            con.execute("DELETE FROM list_members WHERE list_id = ?", (lid,))
            for rid in member_ids:
                con.execute(
                    "INSERT OR IGNORE INTO list_members (list_id, recipient_id) VALUES (?, ?)",
                    (lid, rid)
                )


def delete_list(db_path: str, lid: int) -> None:
    with _conn(db_path) as con:
        con.execute("DELETE FROM lists WHERE id = ?", (lid,))


# ---------------------------------------------------------------------------
# Watchlists
# ---------------------------------------------------------------------------

def get_watchlists(db_path: str) -> list:
    with _conn(db_path) as con:
        wls = con.execute(
            "SELECT id, name, created_at FROM player_watchlists ORDER BY name"
        ).fetchall()
        result = []
        for wl in wls:
            entries = con.execute(
                "SELECT player_name FROM watchlist_entries "
                "WHERE watchlist_id = ? ORDER BY player_name",
                (wl['id'],)
            ).fetchall()
            d = dict(wl)
            d['entries'] = [e['player_name'] for e in entries]
            result.append(d)
        return result


def create_watchlist(db_path: str, name: str) -> int:
    with _conn(db_path) as con:
        cur = con.execute("INSERT INTO player_watchlists (name) VALUES (?)", (name,))
        return cur.lastrowid


def update_watchlist(db_path: str, wid: int, name: Optional[str] = None,
                     entries: Optional[list] = None) -> None:
    with _conn(db_path) as con:
        if name:
            con.execute("UPDATE player_watchlists SET name = ? WHERE id = ?", (name, wid))
        if entries is not None:
            con.execute("DELETE FROM watchlist_entries WHERE watchlist_id = ?", (wid,))
            for pname in entries:
                normed = norm_player_name(pname)
                con.execute(
                    "INSERT OR IGNORE INTO watchlist_entries "
                    "(watchlist_id, player_name) VALUES (?, ?)",
                    (wid, normed)
                )


def delete_watchlist(db_path: str, wid: int) -> None:
    with _conn(db_path) as con:
        con.execute("DELETE FROM player_watchlists WHERE id = ?", (wid,))


def add_watchlist_entry(db_path: str, wid: int, player_name: str) -> None:
    normed = norm_player_name(player_name)
    with _conn(db_path) as con:
        con.execute(
            "INSERT OR IGNORE INTO watchlist_entries (watchlist_id, player_name) VALUES (?, ?)",
            (wid, normed)
        )


def delete_watchlist_entry(db_path: str, wid: int, player_name: str) -> None:
    normed = norm_player_name(player_name)
    with _conn(db_path) as con:
        con.execute(
            "DELETE FROM watchlist_entries WHERE watchlist_id = ? AND player_name = ?",
            (wid, normed)
        )


def get_watchlist_names(db_path: str, wid: int) -> set:
    """Return the set of normalised player names in a watchlist."""
    with _conn(db_path) as con:
        rows = con.execute(
            "SELECT player_name FROM watchlist_entries WHERE watchlist_id = ?", (wid,)
        ).fetchall()
        return {r['player_name'] for r in rows}


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------

def get_subscriptions(db_path: str, tournament_ref: Optional[str] = None,
                      watchlist_id: Optional[int] = None) -> list:
    with _conn(db_path) as con:
        q = """
            SELECT s.*,
                   r.name  AS recipient_name,
                   l.name  AS list_name,
                   w.name  AS watchlist_name
            FROM subscriptions s
            LEFT JOIN recipients       r ON r.id = s.recipient_id
            LEFT JOIN lists            l ON l.id = s.list_id
            LEFT JOIN player_watchlists w ON w.id = s.watchlist_id
            WHERE 1=1
        """
        params: list = []
        if tournament_ref:
            q += " AND s.tournament_ref = ?"
            params.append(tournament_ref)
        if watchlist_id is not None:
            q += " AND s.watchlist_id = ?"
            params.append(watchlist_id)
        q += " ORDER BY s.id"
        rows = con.execute(q, params).fetchall()
        return [dict(r) for r in rows]


def create_subscription(db_path: str, event_type: str,
                        recipient_id: Optional[int] = None,
                        list_id: Optional[int] = None,
                        tournament_ref: Optional[str] = None,
                        player_nrs: Optional[list] = None,
                        watchlist_id: Optional[int] = None,
                        channels: str = 'email,whatsapp') -> int:
    player_nrs_json = json.dumps(player_nrs) if player_nrs else None
    with _conn(db_path) as con:
        cur = con.execute(
            "INSERT INTO subscriptions "
            "(tournament_ref, player_nrs, watchlist_id, event_type, "
            " recipient_id, list_id, channels) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (tournament_ref, player_nrs_json, watchlist_id, event_type,
             recipient_id, list_id, channels)
        )
        return cur.lastrowid


def update_subscription(db_path: str, sid: int, **fields) -> None:
    allowed = {'tournament_ref', 'player_nrs', 'watchlist_id', 'event_type',
               'recipient_id', 'list_id', 'channels', 'active'}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    clause = ', '.join(f'{k} = ?' for k in sets)
    values = list(sets.values()) + [sid]
    with _conn(db_path) as con:
        con.execute(f"UPDATE subscriptions SET {clause} WHERE id = ?", values)


def delete_subscription(db_path: str, sid: int) -> None:
    with _conn(db_path) as con:
        con.execute("DELETE FROM subscriptions WHERE id = ?", (sid,))


def get_active_subscriptions_for_event(db_path: str, event_type: str,
                                       tournament_ref: str) -> list:
    """Return active subscriptions matching this event type and tournament."""
    with _conn(db_path) as con:
        rows = con.execute(
            """
            SELECT * FROM subscriptions
            WHERE active = 1
              AND event_type IN (?, 'all')
              AND (
                    tournament_ref = ?
                    OR watchlist_id IS NOT NULL
              )
            """,
            (event_type, tournament_ref)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def get_templates(db_path: str) -> list:
    with _conn(db_path) as con:
        rows = con.execute(
            "SELECT * FROM templates ORDER BY event_type, channel"
        ).fetchall()
        return [dict(r) for r in rows]


def get_template(db_path: str, event_type: str, channel: str) -> Optional[dict]:
    with _conn(db_path) as con:
        row = con.execute(
            "SELECT * FROM templates WHERE event_type = ? AND channel = ?",
            (event_type, channel)
        ).fetchone()
        return dict(row) if row else None


def upsert_template(db_path: str, event_type: str, channel: str,
                    body: str, subject: Optional[str] = None) -> None:
    with _conn(db_path) as con:
        con.execute(
            "INSERT INTO templates (event_type, channel, subject, body, updated_at) "
            "VALUES (?, ?, ?, ?, datetime('now')) "
            "ON CONFLICT(event_type, channel) DO UPDATE SET "
            "subject=excluded.subject, body=excluded.body, updated_at=excluded.updated_at",
            (event_type, channel, subject, body)
        )


def delete_template(db_path: str, event_type: str, channel: str) -> None:
    with _conn(db_path) as con:
        con.execute(
            "DELETE FROM templates WHERE event_type = ? AND channel = ?",
            (event_type, channel)
        )


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------

def insert_queue_item(db_path: str, *, dedup_hash: str,
                      subscription_id: Optional[int],
                      recipient_id: int, channel: str,
                      tournament_ref: str, event_type: str,
                      player_nr: int, player_name: str,
                      payload_json: str) -> bool:
    """Insert a queue item. Returns True if inserted, False if duplicate."""
    with _conn(db_path) as con:
        con.execute(
            "INSERT OR IGNORE INTO notif_queue "
            "(dedup_hash, subscription_id, recipient_id, channel, tournament_ref, "
            " event_type, player_nr, player_name, payload_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (dedup_hash, subscription_id, recipient_id, channel, tournament_ref,
             event_type, player_nr, player_name, payload_json)
        )
        return con.execute("SELECT changes()").fetchone()[0] > 0


def get_pending_queue(db_path: str, up_to: Optional[str] = None,
                      status_filter: Optional[str] = None) -> list:
    with _conn(db_path) as con:
        base = ("SELECT nq.*, r.name AS recipient_name, r.email, r.whatsapp "
                "FROM notif_queue nq "
                "JOIN recipients r ON r.id = nq.recipient_id ")
        if status_filter and status_filter != 'all':
            rows = con.execute(
                base + "WHERE nq.status = ? ORDER BY nq.created_at DESC",
                (status_filter,)
            ).fetchall()
        elif up_to:
            rows = con.execute(
                base + "WHERE nq.status = 'pending' AND nq.next_attempt_at <= ? "
                       "ORDER BY nq.next_attempt_at",
                (up_to,)
            ).fetchall()
        else:
            rows = con.execute(
                base + "ORDER BY nq.created_at DESC LIMIT 200"
            ).fetchall()
        return [dict(r) for r in rows]


def update_queue_item(db_path: str, item_id: int, **fields) -> None:
    allowed = {'status', 'attempts', 'next_attempt_at', 'last_error', 'sent_at'}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    clause = ', '.join(f'{k} = ?' for k in sets)
    values = list(sets.values()) + [item_id]
    with _conn(db_path) as con:
        con.execute(f"UPDATE notif_queue SET {clause} WHERE id = ?", values)


def delete_queue_item(db_path: str, item_id: int) -> None:
    with _conn(db_path) as con:
        con.execute("DELETE FROM notif_queue WHERE id = ?", (item_id,))


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def insert_history(db_path: str, row: dict, status: str,
                   error_msg: Optional[str] = None) -> None:
    with _conn(db_path) as con:
        con.execute(
            "INSERT INTO notif_history "
            "(dedup_hash, recipient_id, recipient_name, channel, tournament_ref, "
            " event_type, player_nr, player_name, status, error_msg, attempts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row['dedup_hash'], row['recipient_id'], row.get('recipient_name', ''),
             row['channel'], row['tournament_ref'], row['event_type'],
             row['player_nr'], row.get('player_name', ''),
             status, error_msg, row.get('attempts', 0))
        )


def get_history(db_path: str, tournament_ref: Optional[str] = None,
                limit: int = 50, offset: int = 0) -> list:
    with _conn(db_path) as con:
        if tournament_ref:
            rows = con.execute(
                "SELECT * FROM notif_history WHERE tournament_ref = ? "
                "ORDER BY sent_at DESC LIMIT ? OFFSET ?",
                (tournament_ref, limit, offset)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM notif_history ORDER BY sent_at DESC LIMIT ? OFFSET ?",
                (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

def get_snapshot(db_path: str, tournament_ref: str,
                 player_nr: int) -> Optional[dict]:
    with _conn(db_path) as con:
        row = con.execute(
            "SELECT rounds_json, num_rounds FROM tournament_snapshots "
            "WHERE tournament_ref = ? AND player_nr = ?",
            (tournament_ref, player_nr)
        ).fetchone()
        if not row:
            return None
        return {'rounds': json.loads(row['rounds_json']),
                'num_rounds': row['num_rounds']}


def upsert_snapshot(db_path: str, tournament_ref: str, player_nr: int,
                    rounds_json: str, num_rounds: int) -> None:
    with _conn(db_path) as con:
        con.execute(
            "INSERT INTO tournament_snapshots "
            "(tournament_ref, player_nr, rounds_json, num_rounds, updated_at) "
            "VALUES (?, ?, ?, ?, datetime('now')) "
            "ON CONFLICT(tournament_ref, player_nr) DO UPDATE SET "
            "rounds_json=excluded.rounds_json, num_rounds=excluded.num_rounds, "
            "updated_at=excluded.updated_at",
            (tournament_ref, player_nr, rounds_json, num_rounds)
        )


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------

def append_log(db_path: str, level: str, component: str,
               message: str, detail: Optional[str] = None) -> None:
    try:
        with _conn(db_path) as con:
            con.execute(
                "INSERT INTO notif_log (level, component, message, detail) "
                "VALUES (?, ?, ?, ?)",
                (level, component, message, detail)
            )
    except Exception:
        pass  # Logging must never crash the caller


def get_logs(db_path: str, level: Optional[str] = None,
             limit: int = 100) -> list:
    with _conn(db_path) as con:
        if level:
            rows = con.execute(
                "SELECT * FROM notif_log WHERE level = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (level, limit)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM notif_log ORDER BY created_at DESC LIMIT ?",
                (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
