"""SQLite state store. Every piece of the harness is just a table:

  events     = INBOX   (pending -> processing -> done | failed)
  outbox     = OUTBOX  (pending -> sent)
  timers     = TIMERS  (active -> done | cancelled)
  approvals  = PERMISSIONS queue (pending -> approved -> executed | denied | expired)
  usage      = cost ledger (one row per model call)
  audit      = append-only log of everything the agent tried to do
"""
import sqlite3
from datetime import datetime, timedelta, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, created_at TEXT, source TEXT, text TEXT,
  status TEXT DEFAULT 'pending', reply TEXT, error TEXT,
  can_schedule INTEGER DEFAULT 1, finished_at TEXT);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY, created_at TEXT, event_id INTEGER, kind TEXT,
  text TEXT, status TEXT DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS timers(
  id INTEGER PRIMARY KEY, created_at TEXT, prompt TEXT, due_at TEXT,
  every_min INTEGER, status TEXT DEFAULT 'active', fires INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS approvals(
  id INTEGER PRIMARY KEY, created_at TEXT, event_id INTEGER, tool TEXT,
  args TEXT, status TEXT DEFAULT 'pending', result TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, ts TEXT, event_id INTEGER, engine TEXT, model TEXT,
  prompt_tokens INTEGER, completion_tokens INTEGER, cost_usd REAL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, ts TEXT, event_id INTEGER, kind TEXT, detail TEXT);
"""

_ready = False


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_ago(**kw) -> str:
    return iso(now() - timedelta(**kw))


def today() -> str:
    return iso()[:10]


def connect() -> sqlite3.Connection:
    global _ready
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    if not _ready:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        _ready = True
    return con


def q(sql: str, args: tuple = ()) -> list[dict]:
    con = connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


def one(sql: str, args: tuple = ()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql: str, args: tuple = ()) -> int:
    con = connect()
    try:
        return con.execute(sql, args).lastrowid
    finally:
        con.close()


# ---------- convenience ----------
def add_event(source: str, text: str, can_schedule: bool = True) -> int:
    return x("INSERT INTO events(created_at, source, text, can_schedule) VALUES(?,?,?,?)",
             (iso(), source, text, int(can_schedule)))


def add_outbox(text: str, kind: str = "reply", event_id: int | None = None) -> int:
    return x("INSERT INTO outbox(created_at, event_id, kind, text) VALUES(?,?,?,?)",
             (iso(), event_id, kind, text))


def audit(kind: str, detail: str, event_id: int | None = None) -> None:
    x("INSERT INTO audit(ts, event_id, kind, detail) VALUES(?,?,?,?)",
      (iso(), event_id, kind, detail[:2000]))
