"""Simulated knowledge-base store (production: OpenSearch/Aurora for metadata + BM25; here SQLite + FTS5).

documents  - redacted bodies + ACL attributes (source of truth for citations / document viewer)
chunks     - one row per chunk with denormalised ACL columns (agency, sens, gmask) for pre-filtering
chunks_fts - contentless FTS5 index over `context + text` (the *contextual BM25* keyword index)
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
  doc_id TEXT PRIMARY KEY, agency TEXT, doc_type TEXT, title TEXT, sens INTEGER, gmask INTEGER,
  groups TEXT, doc_date TEXT, status TEXT, case_id TEXT, source_uri TEXT, n_chunks INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS chunks(
  chunk_id INTEGER PRIMARY KEY, doc_id TEXT, ord INTEGER, section_path TEXT, text TEXT, context TEXT,
  agency TEXT, sens INTEGER, gmask INTEGER, doc_type TEXT);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id, ord);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(content, content='', tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if readonly and Path(path).exists():
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    else:
        con = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA cache_size=-65536")
    return con


def reset(path: Path):
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            p.unlink()
