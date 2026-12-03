"""Contextual Retrieval (Anthropic): prepend a short, chunk-specific context to each chunk *before* embedding and
BM25 indexing ("contextual embeddings" + "contextual BM25"). Small chunks lose their referent ("the threshold"
-> which threshold? whose memo?); the header restores it and measurably reduces retrieval failures.

Two implementations behind one interface:

  SimulatedContextualizer  - deterministic, free, offline: builds the header from document metadata + section path.
  LLMContextualizer        - the real technique: for every chunk ask a cheap model (Haiku tier) to situate the chunk
                             within the full document. Cost controls built in:
        * prompt caching - the whole document is the cached prefix, so only the chunk is "new" for chunks 2..N
        * Message Batches API (50% discount) for bulk ingestion when the backend supports it
        * cheap model tier, tiny max_tokens (<=100), PII-redacted document text only
        * fallback to the simulated header on any failure (ingestion never blocks on an LLM)

Estimating the real-API bill for 50k docs: see `estimate_cost()` below and `ai/README.md`.
"""
from __future__ import annotations

from ..config import AGENCIES
from ..data.synth import TYPE_LABEL

CTX_PROMPT = ("Here is the chunk we want to situate within the whole document:\n<chunk>\n{chunk}\n</chunk>\n"
              "Please give a short succinct context (1-2 sentences) to situate this chunk within the overall document "
              "for the purposes of improving search retrieval of the chunk. Answer only with the succinct context and nothing else.")
CTX_SYSTEM = "You write retrieval context for document chunks. Never include personal data. Be concise and factual."


class SimulatedContextualizer:
    name = "simulated"
    uses_llm = False

    def contextualize(self, meta: dict, chunks: list) -> list[str]:
        label = TYPE_LABEL.get(meta["doc_type"], meta["doc_type"])
        agency = AGENCIES.get(meta["agency"], meta["agency"])
        status = " This document is superseded and no longer in force." if meta.get("status") == "superseded" else ""
        case = f" Case {meta['case_id']}." if meta.get("case_id") else ""
        out = []
        for c in chunks:
            sec = f" Section: {c.section_path}." if c.section_path else ""
            out.append(f"{label} '{meta['title']}' from the {agency}, dated {meta['doc_date']}.{case}{sec}{status}")
        return out


class LLMContextualizer:
    name = "llm"
    uses_llm = True

    def __init__(self, llm, settings, fallback=None):
        self.llm, self.settings = llm, settings
        self.fallback = fallback or SimulatedContextualizer()

    def contextualize(self, meta: dict, chunks: list) -> list[str]:
        from ..llm.base import LLMRequest
        doc_block = f"<document>\n{meta['body_redacted']}\n</document>"
        out = []
        for c in chunks:
            try:
                r = self.llm.complete(LLMRequest(
                    tier="cheap", purpose="contextualize", system=CTX_SYSTEM, max_tokens=100,
                    cache_prefix=doc_block,   # backend marks this block cache_control=ephemeral (doc reused for every chunk)
                    messages=[{"role": "user", "content": CTX_PROMPT.format(chunk=c.text)}], effort=self.settings.cheap_effort))
                out.append(r.text.strip() or self.fallback.contextualize(meta, [c])[0])
            except Exception:
                out.append(self.fallback.contextualize(meta, [c])[0])
        return out


def estimate_cost(n_docs=50_000, avg_doc_tokens=250, chunks_per_doc=3, chunk_tokens=200, out_tokens=60,
                  model="claude-haiku-5-5", batch=True) -> dict:
    """Rough bill for LLM contextualization with caching (+ optional Batch API). Assumptions printed with result."""
    from ..llm.pricing import price_for
    p = price_for(model)
    n_chunks = n_docs * chunks_per_doc
    # per doc: 1 cache write of the document, (chunks-1) cache reads; per chunk: chunk tokens + prompt as uncached input
    write = n_docs * avg_doc_tokens * p["in"] * 1.25
    read = n_docs * (chunks_per_doc - 1) * avg_doc_tokens * p["cache_read"]
    fresh = n_chunks * (chunk_tokens + 80) * p["in"]
    outp = n_chunks * out_tokens * p["out"]
    total = (write + read + fresh + outp) / 1e6
    no_cache = (n_chunks * (avg_doc_tokens + chunk_tokens + 80) * p["in"] + outp) / 1e6
    disc = 0.5 if batch else 1.0
    return {"model": model, "chunks": n_chunks, "usd_with_caching": round(total * disc, 2),
            "usd_without_caching": round(no_cache * disc, 2), "batch_discount_applied": batch,
            "assumptions": f"{avg_doc_tokens} tok/doc, {chunks_per_doc} chunks/doc, {chunk_tokens} tok/chunk, {out_tokens} out tok/chunk"}
