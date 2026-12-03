# `ingestion/`
| File | Role | Talks to |
|---|---|---|
| `chunking.py` | **Structured recursive chunking**: parse headings → section tree (breadcrumb `section_path`) → recursive split on `\n\n`, `\n`, sentence, clause, word up to 900 chars → greedy merge → overlap within a section only. | called by `pipeline._prep` |
| `contextualize.py` | **Contextual Retrieval.** `SimulatedContextualizer` (deterministic header from title/agency/date/section/status) and `LLMContextualizer` (Anthropic's technique: whole doc as a *cached* prefix, chunk as the variable part, cheap tier, ≤100 tokens, falls back to simulated on error). `estimate_cost()` prices the real run. | `llm/*` (LLM mode), `data/synth` labels |
| `pipeline.py` | The orchestrated job. Per 1,000-doc shard: **prep** (workers: PII-redact title/body incl. known identifiers, chunk) → **context** (main) → **embed** (workers) → **write** (documents, chunks, FTS5, per-agency vector buffers) → finalize shards + `index_version`. | `infra/*`, `indexes/*`, `security/pii`, `data` |
Measured: 50,000 docs → 160,758 chunks in ~12 s (4 workers, simulated headers).
**Scale-out:** shard = unit of work (SQS message); stages are pure functions; re-ingest changes `index_version` which invalidates response caches. For LLM mode use Batch API (50% off) and expect docs ≳1–4k tokens before prompt caching of the document pays (below the minimum cacheable prefix it does nothing).
**Protection:** PII is removed *before* chunking, so no index, embedding, cache or LLM prompt ever contains it. Source docs stay in the raw bucket.
