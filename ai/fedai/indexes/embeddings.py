"""Local, deterministic embedding model (stand-in for a hosted embedding API).

Anthropic does not offer an embeddings endpoint; its docs recommend Voyage AI. In a GovCloud deployment you would
call Voyage (via Bedrock/Marketplace) or Titan/Cohere embeddings. To keep this project fully offline we use a
*signed feature-hashing* embedder over stemmed unigrams, bigrams and a small concept lexicon (so "refund" ~ "reimburse").
It is intentionally weaker than a neural model, which makes hybrid retrieval + reranking visibly earn their keep.

Swap point: implement `Embedder.embed(list[str]) -> np.ndarray[float32, (n, dim)]`, L2-normalised.
"""
from __future__ import annotations

import re
import zlib

import numpy as np

STOP = set("a an the and or of to in for on at by with from as is are was were be been it its this that these those "
           "who whom what which when where how why do does did can could should would may might must will shall not no "
           "if then than so such into over under per via about any all each every other their there they them we our you your "
           "i me my he she his her".split())

CONCEPTS = [
    {"refund", "reimburse", "reimbursement", "repay", "repayment", "payback"},
    {"deadline", "due", "cutoff", "timeline", "timeframe", "within"},
    {"appeal", "reconsideration", "reconsider", "dispute"},
    {"decision", "determination", "ruling", "adjudication"},
    {"threshold", "limit", "cap", "ceiling", "maximum"},
    {"employee", "staff", "personnel", "worker"},
    {"contract", "procurement", "acquisition", "purchase"},
    {"grant", "award", "funding", "subsidy"},
    {"incident", "breach", "compromise", "intrusion"},
    {"telework", "remote", "wfh"},
    {"retain", "retention", "archive", "preserve"},
    {"waive", "waiver", "forgive", "forgiveness"},
    {"audit", "review", "inspection", "examination"},
    {"travel", "trip", "lodging", "hotel", "per", "diem"},
    {"report", "submit", "file", "filing"},
    {"claim", "application", "request", "petition"},
]
_CONCEPT_OF = {w: f"c{i}" for i, s in enumerate(CONCEPTS) for w in s}
_TOK = re.compile(r"[a-z0-9][a-z0-9$.%-]*[a-z0-9]|[a-z0-9]")
_SUFFIXES = ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ied", "ed", "es", "s", "ly")


def stem(w: str) -> str:
    for s in _SUFFIXES:
        if len(w) > len(s) + 3 and w.endswith(s):
            return w[: -len(s)] + ("y" if s in ("ies", "ied") else "")
    return w


_FEAT_CACHE: dict[str, tuple[int, float]] = {}


def _slot(feature: str, dim: int) -> tuple[int, float]:
    r = _FEAT_CACHE.get(feature)
    if r is None:
        h = zlib.crc32(feature.encode())
        r = (h % dim, 1.0 if (h >> 16) & 1 else -1.0)
        if len(_FEAT_CACHE) < 2_000_000:
            _FEAT_CACHE[feature] = r
    return r


def tokenize(text: str) -> list[str]:
    return [stem(t) for t in _TOK.findall(text.lower()) if t not in STOP]


def embed_one(text: str, dim: int = 256) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    toks = tokenize(text)
    counts: dict[str, float] = {}
    for i, t in enumerate(toks):
        counts[t] = counts.get(t, 0.0) + 1.0
        if i:
            b = toks[i - 1] + "_" + t
            counts[b] = counts.get(b, 0.0) + 0.6
        c = _CONCEPT_OF.get(t)
        if c:
            counts["#" + c] = counts.get("#" + c, 0.0) + 0.8
    for f, n in counts.items():
        idx, sign = _slot(f, dim)
        v[idx] += sign * (1.0 + np.log(n)) if n > 0 else 0
    nrm = float(np.linalg.norm(v))
    return v / nrm if nrm else v


class HashingEmbedder:
    name = "hashing-256-v1"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            out[i] = embed_one(t, self.dim)
        return out
