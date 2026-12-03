# `retrieval/`
| File | Role |
|---|---|
| `hybrid.py` | `HybridRetriever.search(principal, query, doc_type?, agency?, top_k?)`: embed → vector top-40 (ACL) ∥ BM25 top-40 (ACL) → **RRF** (`1/(60+rank)`) → hydrate 24 → re-authorise each row → **rerank** → relevance floor (`min_rerank_score`) → ≤2 chunks/doc → top-k (default 6, max 10). Also `get_document` (ACL; missing ≡ forbidden), `doc_chunks`, `chunk`. Records stage timings/candidate counts into the trace. |
| `rerank.py` | `LocalReranker` (cross-encoder stand-in: query-term coverage in body and in header, bigram/phrase hits, title hits, identifier/number matches, fused score, **document status** — superseded memos demoted unless the query is historical). `LLMReranker` (Haiku scores 24 passages as JSON; falls back to local on any error). |
Callers: `tools/definitions.py` (`search_knowledge_base`, `get_document`), evals (`retrieval_metrics`). Calls: `indexes/*`, `infra/kb_db`, `security/acl`.
**Why hybrid + rerank:** vectors catch paraphrase, BM25 catches ids/numbers/forms; reranking spends precision where it's cheap (≤30 candidates) so cost doesn't grow with corpus size. **Measured:** p50 26–36 ms / p95 ≤ 86 ms on 160k chunks; golden set Hit@5 1.00, MRR 1.00, 0 leaks (the set is small — grow it).
**Protection:** ACL in both first-stage indexes + defence-in-depth re-check; reranker/LLM never see unauthorised text.
