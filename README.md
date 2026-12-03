# Federal Services Assistant — local RAG + tools + guardrails + evals

A Flask web app backed by a self-contained **AI package (`ai/`, "own repo")** that simulates a real-world *federal civilian*
workload end to end, entirely on your machine: retrieval-augmented answers over **50,000 documents** with enforced citations,
tool use (reads *and* writes), PII filtering on inputs/outputs, attribute-based access control, cost controls, **35 evals**
(code graders + LLM judge) and a **regression gate**.

> Everything is fictional: agencies (OBA, GAS, APO, HCO, CPO, FRO, OIG), people, SSNs, documents. No real organisation is imitated.

```
make venv corpus ingest      # ~1 min: venv, 50,000 docs -> redact/chunk/contextualize/embed/index (~12 s ingest on 4 cores)
make evals-compare           # 35 evals vs. committed baseline (exit 1 on regression)
make app                     # http://127.0.0.1:5000  — pick a persona, ask questions
```

## How it works, in plain language

Think of it as a **very careful research assistant for government staff**. A person logs in, asks a question in plain English, and gets a short answer where every factual sentence has a footnote pointing at the document it came from.

**What happens when you press Enter**

1. **Who are you?** The server knows who you are from your login, never from anything you type. Your agency, clearance and teams decide what you may see.
2. **Clean the question.** Social Security numbers, phone numbers, emails and similar identifiers are blanked out *before* anything goes to the AI. Text that tries to hijack the AI ("ignore your rules…") is neutralised.
3. **Find the evidence.** The assistant searches 50,000 documents two ways at once: by *meaning* (vector search) and by *exact words* (keyword search). It merges the two lists and re-orders the best candidates (reranking). Documents you are not allowed to see are filtered out **inside the search itself**, so they never reach the AI.
4. **Use tools when needed.** Besides searching documents, the assistant can look up your cases, **rank your workload so you know what to do first** (`prioritize_my_work`), and — only when you explicitly ask — save a case note, create a follow-up task, or draft a letter. Drafts are never sent; a human reviews them.
5. **Answer with receipts.** The AI may only state things found in the evidence. Our code checks each sentence: it needs a footnote, the footnote must point at something you are allowed to see, and the sentence must actually be supported by that text. Anything that fails is removed; if nothing survives, the assistant says it could not find an answer instead of guessing.
6. **Clean the answer.** One more privacy pass on the way out. Everything is written to an audit log and a trace so a reviewer can replay what happened.

**"What should I work on first?"** is answered by plain code, not by guesswork: each open case gets a score from its due date (overdue counts most), priority class, status (cases close to done get a nudge, cases waiting on someone else a small discount) and any overdue follow-up tasks. The AI only *explains* the ranked list in friendly language and cites it. Because the ranking is arithmetic, the evals can recompute it independently and confirm the order.

**What the "cost" numbers are.** Every answer shows an estimated dollar cost (and the evals print a mean cost per case). With the default `simulated` model this is **what the same calls would cost at Anthropic's published list prices**, computed from token counts — **nothing is actually billed**. With the `anthropic` backend it is real spend; with `claude_cli` it is billed to your Claude plan.

**How we know it works.** 35 automated evals ask realistic questions as different people and check, with code, that answers are correct and cited, private data stays private, the right tools ran, and cost stays small. A judge model grades the things code cannot (clarity, tone, honesty), and `scripts/grade_traces.py --judge` applies the same checks to *your own* chat sessions. A regression gate compares each run with a saved baseline so a change that makes things worse is caught before it ships.

## How this aligns with AI best practices

| Practice | What this app does | Where |
|---|---|---|
| **Ground answers in sources; cite them** | Retrieved passages are the only allowed evidence; native `search_result` citations (API) or `[[S#]]` markers; every claim validated; abstain when unsupported | `agent/citations.py`, `agent/prompts.py` |
| **Improve retrieval, not just prompts** | Structured recursive chunking, *contextual retrieval* (each chunk gets a short explanation of where it sits), hybrid vector + BM25, rank fusion, reranking | `ingestion/`, `retrieval/` |
| **Least privilege & defence in depth** | Access rules enforced in the search query, again after loading, in every tool, in citation checks and in cache keys; roles get only the tools they need; "not found" looks identical to "not permitted" | `security/`, `tools/registry.py` |
| **Don't trust model output or documents** | Documents are treated as untrusted data (injection neutralised); tool arguments strictly validated; writes need explicit user intent, are idempotent and reviewable | `tools/`, `security/pii.py` |
| **Protect personal data** | PII redacted at input, tool arguments/results, model output, ingestion, and before every model call; tools never return claimant identifiers | `security/pii.py`, `agent/orchestrator.py` |
| **Use deterministic code for deterministic work** | Prioritisation, ACLs, citation checks and PII rules are code the model cannot override; the model only explains | `tools/workload.py` |
| **Human in the loop for consequential actions** | Letters are saved as `DRAFT_PENDING_REVIEW`, never sent | `tools/definitions.py` |
| **Measure with evals** | Code graders for outputs, tool traces and database state; LLM judge only for qualitative traits; an exhaustive access sweep (every user × ~120 cases × ~150 documents); fault injection proves the checks catch broken guardrails | `ai/evals/` |
| **Regression testing** | Baseline file + tolerances for pass/fail, retrieval quality, PII recall, judge scores, cost and call counts; exit code for CI | `evals/regression.py` |
| **Observe everything** | Per-request trace (PII findings, retrieval stages, each model call's tokens and cost, tool calls, citation check, final answer + evidence) and an append-only audit log | `agent/tracing.py` |
| **Control cost** | Prompt caching, small-model tier for side tasks, Batch API for bulk work, response cache scoped per access level, hard budgets per question and per user per day, capped context | cost table below |
| **Be honest about limits** | Simulated model/judge don't measure real quality; real-API backend untested; regex PII has gaps (e.g. free-text names); datasets are small | "Honest limits" below |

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
 ai/evals  35 cases · code graders over outputs + traces + DB state · LLM judge · baseline regression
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
160k chunks = **p50 26–36 ms, p95 ≤ 86 ms** (vector + BM25 + rerank); eval suite of 35 cases ≈ 1–2 s on the simulator.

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
