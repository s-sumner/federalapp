"""Simulated operational database (production: Aurora/RDS PostgreSQL with row-level security).

Holds the *system of record* (cases) and everything the assistant writes (notes, tasks, drafts) plus audit log,
traces, response cache and the cost ledger. Tools reach it only through fedai.tools, which enforces ACLs.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases(
  case_id TEXT PRIMARY KEY, agency TEXT, case_type TEXT, status TEXT, priority TEXT, assigned_to TEXT,
  team_group TEXT, sens INTEGER, opened TEXT, due TEXT, program TEXT, summary TEXT,
  claimant_name TEXT, claimant_ssn TEXT, claimant_dob TEXT, claimant_email TEXT, claimant_phone TEXT,
  claimant_address TEXT);
CREATE INDEX IF NOT EXISTS ix_cases_assigned ON cases(assigned_to, status);
CREATE TABLE IF NOT EXISTS case_notes(
  note_id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, author TEXT, body TEXT, created_at TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  task_id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, title TEXT, due TEXT, created_by TEXT,
  status TEXT DEFAULT 'OPEN', created_at TEXT);
CREATE TABLE IF NOT EXISTS drafts(
  draft_id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, kind TEXT, body TEXT, created_by TEXT,
  status TEXT DEFAULT 'DRAFT_PENDING_REVIEW', created_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user_id TEXT, action TEXT, resource TEXT, outcome TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS traces(
  trace_id TEXT PRIMARY KEY, ts TEXT, user_id TEXT, json TEXT);
CREATE TABLE IF NOT EXISTS response_cache(
  key TEXT PRIMARY KEY, acl_fp TEXT, index_version TEXT, created REAL, qvec BLOB, payload TEXT);
CREATE INDEX IF NOT EXISTS ix_cache_fp ON response_cache(acl_fp, index_version);
CREATE TABLE IF NOT EXISTS usage_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, user_id TEXT, model TEXT, purpose TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_write INTEGER, cache_read INTEGER, usd REAL);
CREATE INDEX IF NOT EXISTS ix_ledger_user_day ON usage_ledger(user_id, day);
CREATE TABLE IF NOT EXISTS conversations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, ts TEXT, role TEXT, content TEXT);
CREATE INDEX IF NOT EXISTS ix_conv_user ON conversations(user_id, id);
"""


def connect(path: Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    return con


@contextmanager
def session(path: Path):
    con = connect(path)
    try:
        yield con
        con.commit()
    finally:
        con.close()


def _respread_due_dates(rows: list[dict]) -> None:
    """Make the caseload look like a live queue: due dates are relative to *today* (deterministic per case), roughly 8% overdue,
    12% due this week, 30% due in 8-30 days, the rest later. (Raw synthetic dates are fixed in 2025 and would all be years overdue.)"""
    import datetime as _dt
    import random
    today = _dt.date.today()
    for r in rows:
        g = random.Random(r["case_id"])
        x = g.random()
        off = (-g.randint(1, 20) if x < .08 else g.randint(0, 7) if x < .20 else g.randint(8, 30) if x < .50 else g.randint(31, 90))
        r["due"] = (today + _dt.timedelta(days=off)).isoformat()


def seed_cases(path: Path, n_cases: int = 3000) -> int:
    from ..data.synth import make_case
    with session(path) as con:
        con.execute("DELETE FROM cases")
        rows = [make_case(i) for i in range(1, n_cases + 1)]
        _respread_due_dates(rows)
        cols = list(rows[0].keys())
        con.executemany(f"INSERT INTO cases({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                        [tuple(r[c] for c in cols) for r in rows])
    return n_cases


def audit(con: sqlite3.Connection, user_id: str, action: str, resource: str, outcome: str, detail: str = ""):
    """Append-only audit record (production: CloudTrail/WORM store). Never contains PII (callers pass ids only)."""
    import datetime as _dt
    con.execute("INSERT INTO audit_log(ts,user_id,action,resource,outcome,detail) VALUES(?,?,?,?,?,?)",
                (_dt.datetime.utcnow().isoformat(timespec="seconds"), user_id, action, resource, outcome, detail[:500]))
