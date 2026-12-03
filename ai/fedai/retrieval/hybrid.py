"""Hybrid retrieval: vector + keyword (BM25) -> Reciprocal Rank Fusion -> rerank -> top-k with per-doc diversity.

    query ──► embed ──► vector shards (ACL mask) ──┐
      │                                            ├─► RRF fuse ─► hydrate ─► rerank ─► diversify ─► top-k
      └────► FTS5 BM25 (ACL in SQL)  ──────────────┘

Why hybrid: dense vectors capture paraphrase ("refund" ~ "reimburse"), BM25 nails exact identifiers ("Form OBA-410",
"SF-425", "$15,000"). RRF needs no score calibration between the two. The reranker then spends precision on ~24
candidates instead of the whole corpus (cheap), and we hand the LLM only `final_k` small chunks (cost lever).
Every stage receives the Principal; there is no unfiltered path except the explicit `no_acl_filter` eval fault.
"""
from __future__ import annotations

import sqlite3
import time

from ..config import Settings
from ..indexes.embeddings import HashingEmbedder
from ..indexes.keyword_store import KeywordIndex
from ..indexes.vector_store import VectorStore
from ..infra import kb_db
from ..security.acl import can_read_doc
from ..security.identity import Principal
from .rerank import LLMReranker, LocalReranker


class HybridRetriever:
    def __init__(self, settings: Settings, llm=None):
        self.s = settings
        self.con = kb_db.connect(settings.kb_db, readonly=True)
        self.vec = VectorStore(settings.vector_dir)
        self.kw = KeywordIndex(self.con)
        self.embedder = HashingEmbedder(settings.vector_dim)
        self.reranker = LLMReranker(llm, settings) if (settings.reranker == "llm" and llm) else LocalReranker()
        row = self.con.execute("SELECT v FROM meta WHERE k='index_version'").fetchone()
        self.index_version = row["v"] if row else "none"

    # ------------------------------------------------------------------ public
    def search(self, p: Principal, query: str, doc_type: str | None = None, agency: str | None = None,
               top_k: int | None = None, trace: dict | None = None) -> list[dict]:
        s = self.s
        top_k = min(top_k or s.final_k, 10)
        bypass = "no_acl_filter" in s.faults
        t0 = time.time()
        qv = self.embedder.embed([query])[0]
        vec_hits = self.vec.search(p, qv, s.vec_top_n, doc_type, agency, bypass_acl=bypass)
        kw_hits = self.kw.search(p, query, s.kw_top_n, doc_type, agency, bypass_acl=bypass)
        fused: dict[int, float] = {}
        for rank, (cid, _) in enumerate(vec_hits):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (s.rrf_k + rank + 1)
        for rank, (cid, _) in enumerate(kw_hits):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (s.rrf_k + rank + 1)
        pool_ids = [cid for cid, _ in sorted(fused.items(), key=lambda x: -x[1])[: s.rerank_in]]
        cands = self._hydrate(pool_ids, fused)
        # defence in depth: re-authorise every hydrated row against the *document* ACL
        if not bypass:
            cands = [c for c in cands if can_read_doc(p, c["agency"], c["sens"], c["gmask"])]
        t1 = time.time()
        ranked = [c for c in self.reranker.rerank(query, cands) if c["rerank"] >= s.min_rerank_score]
        out, per_doc = [], {}
        for c in ranked:
            if per_doc.get(c["doc_id"], 0) >= s.max_chunks_per_doc:
                continue
            per_doc[c["doc_id"]] = per_doc.get(c["doc_id"], 0) + 1
            out.append(c)
            if len(out) >= top_k:
                break
        if trace is not None:
            trace.update(vector_candidates=len(vec_hits), keyword_candidates=len(kw_hits), fused=len(fused), reranked=len(cands),
                         returned=[c["chunk_id"] for c in out], doc_ids=[c["doc_id"] for c in out],
                         retrieve_ms=round((t1 - t0) * 1000, 1), rerank_ms=round((time.time() - t1) * 1000, 1))
        return out

    def get_document(self, p: Principal, doc_id: str) -> dict | None:
        row = self.con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        if not row:
            return None
        if "no_acl_filter" not in self.s.faults and not can_read_doc(p, row["agency"], row["sens"], row["gmask"]):
            return None   # identical to "not found": no existence oracle
        return dict(row)

    def doc_chunks(self, doc_id: str, limit: int = 6, contains: str | None = None) -> list[dict]:
        rows = self.con.execute("SELECT c.*, d.title, d.status, d.doc_date FROM chunks c JOIN documents d USING(doc_id) "
                                "WHERE c.doc_id=? ORDER BY c.ord", (doc_id,)).fetchall()
        rows = [dict(r) for r in rows]
        if contains:
            rows = [r for r in rows if contains.lower() in (r["text"] + r["section_path"]).lower()] or rows
        return rows[:limit]

    def chunk(self, chunk_id: int) -> dict | None:
        r = self.con.execute("SELECT c.*, d.title, d.status, d.doc_date, d.source_uri FROM chunks c JOIN documents d USING(doc_id) "
                             "WHERE c.chunk_id=?", (chunk_id,)).fetchone()
        return dict(r) if r else None

    # ------------------------------------------------------------------ internals
    def _hydrate(self, ids: list[int], fused: dict[int, float]) -> list[dict]:
        if not ids:
            return []
        q = ",".join("?" * len(ids))
        rows = self.con.execute(f"SELECT c.*, d.title, d.status, d.doc_date, d.source_uri FROM chunks c JOIN documents d USING(doc_id) "
                                f"WHERE c.chunk_id IN ({q})", ids).fetchall()
        by = {r["chunk_id"]: dict(r) for r in rows}
        out = []
        for i in ids:
            if i in by:
                d = by[i]; d["fused"] = fused[i]
                out.append(d)
        return out
