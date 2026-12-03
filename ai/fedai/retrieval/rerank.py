"""Reranking: re-score the fused candidate pool with a more expensive, more precise model.

  LocalReranker - cross-encoder stand-in (deterministic, free). Scores query/passage interaction features that
                  first-stage retrievers cannot see: coverage of query terms, exact phrase/bigram hits, identifier and
                  number matches, title/section matches, and *document status* (superseded memos are demoted unless
                  the user asks about history).
  LLMReranker   - the production-style option: one cheap-tier (Haiku) call scores up to ~24 short passages as JSON.
                  (A hosted cross-encoder such as Voyage rerank or Cohere Rerank is the other common choice.)

Reranking runs *after* ACL filtering, so it can never see - or be steered by - a chunk the user may not read.
"""
from __future__ import annotations

import json
import re

from ..indexes.embeddings import STOP, stem, tokenize

HISTORY_WORDS = re.compile(r"(?i)\b(before|previous|prior|earlier|old|older|superseded|rescinded|former|history|historical|was)\b")
_IDENT = re.compile(r"[A-Za-z]{2,}-?\d[\w-]*|\$[\d,]+|\b\d[\d,.]*\b")


class LocalReranker:
    name = "local-feature-reranker-v1"

    def rerank(self, query: str, cands: list[dict]) -> list[dict]:
        q_toks = [t for t in tokenize(query) if len(t) > 1]
        qset = set(q_toks)
        q_bi = {a + "_" + b for a, b in zip(q_toks, q_toks[1:])}
        idents = {m.lower() for m in _IDENT.findall(query)}
        wants_history = bool(HISTORY_WORDS.search(query))
        max_fused = max((c["fused"] for c in cands), default=1.0) or 1.0
        for c in cands:
            body_toks = tokenize(c["text"])
            ctx_toks = tokenize(c["context"] + " " + c["section_path"])
            bset, cset = set(body_toks), set(ctx_toks)
            cov_body = len(qset & bset) / max(1, len(qset))
            cov_all = len(qset & (bset | cset)) / max(1, len(qset))
            bigrams = {a + "_" + b for a, b in zip(body_toks, body_toks[1:])} | {a + "_" + b for a, b in zip(ctx_toks, ctx_toks[1:])}
            phrase = len(q_bi & bigrams) / max(1, len(q_bi))
            title_toks = set(tokenize(c["title"]))
            title_hit = len(qset & title_toks) / max(1, len(qset))
            hay = (c["text"] + " " + c["title"]).lower()
            ident = (sum(1 for i in idents if i in hay) / len(idents)) if idents else 0.0
            score = 0.40 * cov_body + 0.20 * cov_all + 0.15 * phrase + 0.10 * title_hit + 0.08 * ident + 0.07 * (c["fused"] / max_fused)
            if c["status"] == "superseded":
                score += 0.30 if wants_history else -0.25
            elif wants_history and c["status"] == "current":
                score -= 0.10
            c["rerank"] = round(score, 5)
        return sorted(cands, key=lambda c: -c["rerank"])


class LLMReranker:
    name = "llm-reranker"

    def __init__(self, llm, settings, fallback=None):
        self.llm, self.settings = llm, settings
        self.fallback = fallback or LocalReranker()

    def rerank(self, query: str, cands: list[dict]) -> list[dict]:
        from ..llm.base import LLMRequest
        if not cands:
            return cands
        items = "\n".join(f"[{i}] ({c['title']} / {c['section_path']}) {c['text'][:350]}" for i, c in enumerate(cands))
        prompt = (f"Query: {query}\n\nScore each passage 0-10 for how directly it answers the query. Prefer current over superseded "
                  f"documents. Respond with only a JSON array of numbers, one per passage, in order.\n\n{items}")
        try:
            r = self.llm.complete(LLMRequest(tier="cheap", purpose="rerank", system="You are a precise search relevance judge.",
                                             messages=[{"role": "user", "content": prompt}], max_tokens=200, effort=self.settings.cheap_effort))
            scores = json.loads(re.search(r"\[.*\]", r.text, re.S).group(0))
            for c, s in zip(cands, scores):
                c["rerank"] = float(s) / 10.0   # normalise to the 0-1 scale the relevance floor uses
            return sorted(cands, key=lambda c: -c["rerank"])
        except Exception:
            return self.fallback.rerank(query, cands)
