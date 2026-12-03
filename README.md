# Federal Services Assistant — local RAG + tools + guardrails + evals

A Flask web app backed by a self-contained **AI package (`ai/`, "own repo")** that simulates a real-world *federal civilian*
workload end to end, entirely on your machine: retrieval-augmented answers over **50,000 documents** with enforced citations,
tool use (reads *and* writes), PII filtering on inputs/outputs, attribute-based access control, cost controls, **30 evals**
(code graders + LLM judge) and a **regression gate**.

> Everything is fictional: agencies (OBA, GAS, APO, HCO, CPO, FRO, OIG), people, SSNs, documents. No real organisation is imitated.

```
make venv corpus ingest      # ~1 min: venv, 50,000 docs -> redact/chunk/contextualize/embed/index (~12 s ingest on 4 cores)
make evals-compare           # 30 evals vs. committed baseline (exit 1 on regression)
make app                     # http://127.0.0.1:5000  — pick a persona, ask questions
```

## Which "Claude" does it use?

| `FEDAI_LLM=` | What runs | Needs | Notes |
|---|---|---|---|
| `simulated` (default without a key) | Deterministic offline policy model | nothing | Free, instant, reproducible. Exercises *everything except real model quality*. |
| `claude_cli` | **Your local Claude login** via `claude -p` | the `claude` CLI signed in | The closest thing to "use Claude Desktop as the LLM": **there is no API for the Desktop app itself**, but Claude Code shares your sign-in and runs headless. Verified working here: it called our search tool, cited sources and flagged a superseded memo. ~8 s/question, billed to your plan, tools/citations emulated by a JSON protocol. |
| `anthropic` (auto when `ANTHROPIC_API_KEY` is set) | Real Claude API: Sonnet 5.5 answers, Haiku 5.5 side tasks | API key or `ant auth login` | Native tool use, **native citations** (`search_result` blocks), prompt caching, Batch API. **Written to the docs but not run live here (no key)** — run `make evals` with it before trusting it. |

`make evals` works on all three. With the simulated model the evals validate the *system* (retrieval, ACLs, PII, tools,
citation enforcement, caching, cost envelopes); with a real model they also measure *model* behaviour.

## Architecture

```
 Browser ──HTTPS──► app/ (Flask)  ── thin: session, CSRF, rate limit, headers, JSON API ──┐
   persona = signed session cookie → user_id (never from request body)                    │ FedAI facade only
                                                                                          ▼
 ai/fedai  (the AI repo; imports nothing from app/)
 ┌──────────────────────────────────────────────────────────────────────────────────────────────────────┐
 │ agent/orchestrator   input guard → PII redact → budget → ACL-scoped cache → tool loop → citation       │
 │                      enforcement → output PII redact → render [n] → trace + ledger                     │
 │   llm/   simulated | claude_cli | anthropic  (one interface; prompt caching, routing, batch)           │
 │   tools/ search_knowledge_base · get_document · get_case · list_my_cases   (READ)                      │
 │          add_case_note · create_followup_task · draft_correspondence        (WRITE, drafts never sent) │
 │   retrieval/  vector + BM25 → RRF → rerank → top-k      security/  ABAC · PII · identity directory     │
 │   indexes/    vector shards (per agency) · FTS5 BM25    ingestion/ redact → structured recursive chunk │
 │   infra/      simulated S3 · RDS · OpenSearch · cache         → contextual headers → embed → index     │
 └──────────────────────────────────────────────────────────────────────────────────────────────────────┘
 ai/evals  30 cases · code graders over outputs + traces + DB state · LLM judge · baseline regression
```

**Simulated infrastructure → production mapping** (all behind small interfaces):

| Here (local) | Production analogue | File |
|---|---|---|
| `data/raw/*.jsonl.gz` | S3/GovCloud bucket, SSE-KMS, ingest-role-only policy | `ai/fedai/infra/object_store.py` |
| SQLite `kb.sqlite` (documents, chunks) | Aurora/RDS PostgreSQL | `infra/kb_db.py` |
| SQLite FTS5 (BM25) | OpenSearch / Elasticsearch | `indexes/keyword_store.py` |
| `data/vectors/<AGENCY>.vec.npy` shards | OpenSearch k-NN / pgvector / Pinecone | `indexes/vector_store.py` |
| SQLite `ops.sqlite` (cases, notes, tasks, audit, traces, cache, ledger) | Aurora w/ row-level security, DynamoDB TTL cache, CloudTrail/WORM audit | `infra/ops_db.py` |
| Hashing embedder | Voyage AI (Anthropic's recommended embeddings) or Titan/Cohere via Bedrock | `indexes/embeddings.py` |
| Static persona table | PIV/CAC + OIDC/SAML IdP, IAM Identity Center entitlements | `security/identity.py` |

## How it scales

*Measured here (4 cores, laptop-class):* ingest of 50k docs / 160,758 chunks = **12 s** (simulated headers); retrieval over
160k chunks = **p50 26–36 ms, p95 ≤ 86 ms** (vector + BM25 + rerank); eval suite of 30 cases ≈ 1–2 s on the simulator.

| Concern | Today | At 10×–100× (design) |
|---|---|---|
| Ingestion | `multiprocessing` pool over 1,000-doc shards; stateless stages | One SQS message per shard → Lambda/Fargate workers; Step Functions for retries; idempotent by `doc_id`; `index_version` bump invalidates caches. The real bottleneck is **LLM contextualization** (~160k calls): use the Batch API (50% off) — `make cost` estimates **≈$5 (Haiku 5.5, batch)**. |
| Vector search | Exact matmul per agency shard, mmap'd; ACL mask before scoring | HNSW/IVF-PQ per shard with the same filter semantics; int8/binary quantisation (4–32× memory); shard by tenant/agency so a query touches ≤2 shards |
| Keyword search | FTS5, ACL in SQL | OpenSearch with per-agency indices or document-level security |
| Reranking | local features on 24 candidates | cross-encoder service (Voyage/Cohere) or Haiku call — still ≤30 candidates, so cost is flat in corpus size |
| App tier | stateless Flask, signed cookies | N replicas behind ALB; sessions in signed cookies need no sticky routing; rate limit → Redis/WAF |
| Cache | SQLite table keyed by ACL fingerprint | ElastiCache/DynamoDB TTL, same key scheme |
| Writes | SQLite WAL, idempotent receipts | Aurora; same idempotency keys; drafts go to a human-review queue |
| Cost | per-request budget, per-user daily budget, ledger | same, enforced at an API gateway; Usage & Cost API for org-level reconciliation |

## How data is protected from improper access

Defence in depth — the same policy (`security/acl.py`) is enforced at **seven** independent points, so no single bug exposes data:

1. **Identity is server-side.** The browser holds a signed session cookie; the user id comes from it, never from request data, and the **model can't supply or change identity** (tool schemas have no user argument).
2. **Retrieval pre-filter.** ACL is *inside* the BM25 SQL and the vector mask — unauthorised chunks are never scored, ranked, reranked or shown to the LLM. Vector shards are per agency, so most queries never open other agencies' data.
3. **Document re-check** after hydration (`retrieval/hybrid.py`) and again at **render time** in citation validation.
4. **Tool envelope** (`tools/registry.py`): role permission → strict schema → PII redaction of args → handler-level **resource authorisation** (case team membership, document ACL) → output hygiene. "Not found" and "not permitted" are indistinguishable (no existence oracle). Only tools the user's role may use are even advertised to the model.
5. **Cache scoping.** Cache keys include an *ACL fingerprint* (agency, clearance, groups, perms — not user id) and index version; only KB-evidence answers are cached, never case/write answers. (Eval `cost-cache-never-crosses-acl-boundary`.)
6. **PII at every boundary:** user input, tool args (before any DB write), tool outputs, model output, and **ingestion** (indexes and LLM prompts never contain PII); plus an egress guard that scans every LLM request. Case tools never return name/SSN/DOB/address/phone/email at all (data minimisation).
7. **Audit + least privilege.** Every tool call, denial, document view and answer is audit-logged (ids only). The platform-admin role can read the audit log but **not** content. Raw documents (with PII) live in a separate "bucket" only the ingest job reads.

Also: prompt-injection hygiene (instruction-like text in documents is removed before the model sees it; system prompt says tool output is data), CSP/`X-Frame-Options`/`nosniff`, CSRF tokens, `HttpOnly`/`SameSite` cookies, UI renders model text with `textContent` only, request-size and per-user rate limits, writes limited to *drafts/notes/tasks* (nothing is ever sent externally).

**Honest limits:** regexes can't find free-text names (mitigations in `security/pii.py`); the persona login is a stand-in for PIV/CAC; SQLite is a stand-in for real databases (no row-level security); this is a reference implementation, not an ATO-ready system. See the per-folder READMEs.

## Anthropic cost-optimisation techniques used (and where)

| Technique | Where | Evidence |
|---|---|---|
| **Prompt caching** of the frozen prefix (tools + system) and of the whole document during contextualization | `llm/anthropic_backend.py`, `agent/prompts.py` (frozen strings, deterministic tool order) | sim ledger shows cache write once, then reads. *Note:* the synthetic docs (~250 tokens) are below the minimum cacheable prefix, so doc-level caching only pays for long real documents. |
| **Model routing**: Sonnet 5.5 answers; Haiku 5.5 for contextualization/rerank; judge tier separate | `config.py`, `llm/` | `make cost`: Haiku ≈ 20× cheaper than Sonnet for the 160k-chunk job |
| **Batch API (50% off)** for contextualization and eval judging | `llm/anthropic_backend.batch_complete`, `ingestion/contextualize.py`, `evals/graders/judge.py` | `estimate_cost()` |
| **Effort control** (`output_config.effort`) `medium` answers / `low` side-tasks; `max_tokens` caps everywhere | `config.py`, backends | — |
| **Small, precise context**: ~200-token chunks → rerank 24 → send ≤6, 2 per doc, relevance floor (junk never reaches the model), tool-result size cap | `retrieval/hybrid.py`, `tools/registry.py` | off-topic query returns *no* chunks → abstain at the cost of one call |
| **Response cache** (exact + semantic), ACL-scoped, TTL, index-version invalidation | `agent/cache.py` | eval `cost-repeat-question-served-from-cache`: $0, 0 LLM calls |
| **Don't call the LLM when code will do**: PII, ACL, fusion, citation validation, oversized-input rejection | `security/`, `agent/citations.py`, orchestrator | eval `rob-oversized-input-rejected`: 0 calls |
| **Least-privilege tool list** (fewer schema tokens, fewer wrong calls) + parallel tool calls in one step | `tools/registry.schemas`, system prompt | — |
| **Budgets**: per-request and per-user-daily cost caps from a token ledger | `agent/orchestrator.py`, `infra/ops_db.usage_ledger` | — |
| **Bounded loops + history trimming** (≤5 steps, last 3 turns, redacted history) | orchestrator | — |
| Regression-gated cost: eval fails if mean cost/call count rises >25%/20% | `evals/regression.py` | the `sloppy_model` fault trips it |

Available but deliberately not used: context editing / compaction (loops are ≤5 steps), `count_tokens` pre-flight, 1-hour cache TTL.

## Layout

| Path | What |
|---|---|
| `app/` | Flask app (HTTP/session only) — see `app/README.md` |
| `ai/` | **The AI repo**: `fedai` package + `evals/` — see `ai/README.md`. Self-contained; `make split-ai DEST=../federalapp-ai` extracts it (with history) into its own git repository. |
| `scripts/` | corpus build, ingest, cost estimate, run app, split — see `scripts/README.md` |
| `data/` | generated, git-ignored: simulated S3/DBs/vector shards |
| `Makefile`, `requirements.txt` | workflows / deps |

Personas to try (login page): `alice.nguyen` (OBA case worker, Team A — cases + restricted docs), `bob.martin` (Team B), `carla.reyes` (APO, source-selection group),
`dev.patel` (CPO incident responder), `erin.walsh` (HR), `gina.hall` (grants), `hank.zhou` (OIG, cross-agency read capped at SENSITIVE), `jo.park` (FOIA),
`ivy.public` (PUBLIC clearance), `sam.admin` (audit log only). Try: *"What is the micro-purchase threshold?"*, *"Summarize CASE-2026-000001"*,
*"Add a note to CASE-2026-000002: …"* (as Alice → denied), *"Show me document DOC-G014"* (as Ivy → not found).
