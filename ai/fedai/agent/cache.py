"""Response cache (exact + semantic), scoped by ACL fingerprint and index version.

Cost lever: repeated questions ("what's the micro-purchase threshold?") cost zero tokens.
Security rules baked in:
  * the cache key includes `acl_fingerprint(principal)` - two users share entries only if their entitlements are identical,
    so a cached answer built from restricted documents can never be served to a less-privileged user;
  * only answers built from knowledge-base evidence are cached - never case-record or write-action answers (user-specific);
  * entries die when the index version changes (re-ingest) or after the TTL;
  * keys/queries are the PII-redacted text.
Semantic matching reuses the embedder (cosine >= threshold) but ONLY among entries with the same fingerprint+version.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

import numpy as np

from ..infra import ops_db
from ..indexes.embeddings import HashingEmbedder


def normalize(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s$%.-]", "", q.lower())).strip()


class ResponseCache:
    def __init__(self, settings):
        self.s = settings
        self.emb = HashingEmbedder(settings.vector_dim)

    def _key(self, fp, ver, q):
        return hashlib.sha256(f"{fp}|{ver}|{q}".encode()).hexdigest()

    def get(self, fp: str, ver: str, query: str):
        q = normalize(query)
        now = time.time()
        with ops_db.session(self.s.ops_db) as con:
            con.execute("DELETE FROM response_cache WHERE created < ?", (now - self.s.cache_ttl_s,))
            row = con.execute("SELECT payload FROM response_cache WHERE key=? AND acl_fp=? AND index_version=?",
                              (self._key(fp, ver, q), fp, ver)).fetchone()
            if row:
                return json.loads(row["payload"]), "exact"
            rows = con.execute("SELECT qvec, payload FROM response_cache WHERE acl_fp=? AND index_version=?", (fp, ver)).fetchall()
            if rows:
                qv = self.emb.embed([q])[0]
                best, bp = 0.0, None
                for r in rows:
                    sim = float(np.frombuffer(r["qvec"], dtype=np.float32) @ qv)
                    if sim > best:
                        best, bp = sim, r["payload"]
                if bp is not None and best >= self.s.semantic_cache_threshold:
                    return json.loads(bp), "semantic"
        return None, None

    def put(self, fp: str, ver: str, query: str, payload: dict):
        q = normalize(query)
        with ops_db.session(self.s.ops_db) as con:
            con.execute("INSERT OR REPLACE INTO response_cache(key,acl_fp,index_version,created,qvec,payload) VALUES(?,?,?,?,?,?)",
                        (self._key(fp, ver, q), fp, ver, time.time(), self.emb.embed([q])[0].astype(np.float32).tobytes(), json.dumps(payload)))
