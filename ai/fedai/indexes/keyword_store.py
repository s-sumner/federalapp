"""Keyword index = SQLite FTS5 (BM25 ranking). Production analogue: OpenSearch/Elasticsearch BM25.

The indexed text is `context + section path + chunk` (contextual BM25), tokenised with the Porter stemmer.
The ACL predicate is part of the SQL, so BM25 only ever ranks rows the principal may read.
"""
from __future__ import annotations

import re
import sqlite3

from ..security.acl import sql_filter
from ..security.identity import Principal
from .embeddings import STOP

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9$.%-]*[A-Za-z0-9]|[A-Za-z0-9]")


def fts_query(text: str, max_terms: int = 14) -> str | None:
    seen, terms = set(), []
    for w in _WORD.findall(text.lower()):
        if w in STOP or len(w) < 2 or w in seen:
            continue
        seen.add(w)
        terms.append('"' + w.replace('"', "") + '"')
    # prefer longer / rarer-looking tokens when the query is long
    terms = sorted(terms, key=lambda t: -len(t))[:max_terms] if len(terms) > max_terms else terms
    return " OR ".join(terms) if terms else None


class KeywordIndex:
    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def search(self, p: Principal, query: str, top_n: int = 40, doc_type: str | None = None,
               agency: str | None = None, bypass_acl: bool = False) -> list[tuple[int, float]]:
        q = fts_query(query)
        if not q:
            return []
        if bypass_acl:
            where, params = "1", []
        else:
            where, params = sql_filter(p, "c")
        extra = ""
        if doc_type:
            extra += " AND c.doc_type = ?"; params.append(doc_type)
        if agency:
            extra += " AND c.agency = ?"; params.append(agency)
        sql = (f"SELECT chunks_fts.rowid AS id, bm25(chunks_fts) AS s FROM chunks_fts JOIN chunks c ON c.chunk_id = chunks_fts.rowid "
               f"WHERE chunks_fts MATCH ? AND {where}{extra} ORDER BY s LIMIT ?")
        rows = self.con.execute(sql, [q, *params, top_n]).fetchall()
        return [(int(r["id"]), -float(r["s"])) for r in rows]   # bm25() is lower=better; flip sign
