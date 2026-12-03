# `ai/` — the AI repository (`fedai` package + evals)

Everything AI-related lives here and nowhere else: ingestion, indexes, retrieval, LLM backends, tools, guardrails, agent loop,
evals. It has its own `pyproject.toml`, imports **nothing** from `../app`, and exposes a single facade, `fedai.FedAI`.
To make it a separate git repository: `make split-ai DEST=../federalapp-ai` (history preserved via `git subtree split`).
(This session could only push to `s-sumner/federalapp`, so it lives as a self-contained directory; creating a second GitHub repo is one command for you.)

```
ai/
├── pyproject.toml          package metadata (deps: numpy; optional: anthropic)
├── fedai/                  the library — see fedai/README.md for the file-by-file map and request flow
│   ├── security/  infra/  data/  ingestion/  indexes/  retrieval/  llm/  tools/  agent/
└── evals/                  30 evals + runner + regression gate — see evals/README.md
```

## Request lifecycle (what talks to what)

```
FedAI.ask(user_id, text)                                   fedai/__init__.py
 └─ Assistant.ask(principal, text, history)                agent/orchestrator.py
     1 length guard → PII redact(text)                      security/pii.py
     2 daily budget check                                   infra/ops_db.usage_ledger
     3 cache.get(acl_fingerprint, index_version, text)      agent/cache.py ← security/acl.py
     4 loop ≤5×:  egress PII scan → LLM.complete()          llm/*  (system+tools = frozen cached prefix)
                  tool_use → ToolRegistry.execute()         tools/registry.py → tools/definitions.py
                       perm → schema → redact args → handler (resource ACL) → injection/PII hygiene → audit
                       search_knowledge_base → HybridRetriever.search   retrieval/hybrid.py
                            vector (indexes/vector_store) + BM25 (indexes/keyword_store) → RRF → rerank → floor → top-k
                       get_case / writes → infra/ops_db (SQLite)
     5 citation analysis (+1 corrective retry) → drop unsupported sentences → abstain if empty     agent/citations.py
     6 output PII redact → render [n] citations → cache.put (KB-only, cited answers) → trace → ledger
```

## Design decisions (and the Anthropic guidance behind them)

* **Contextual Retrieval** (`ingestion/contextualize.py`): every chunk gets a short situating header before embedding *and* BM25 indexing; the same header is shown to the model with the chunk. Eval `qa-contextual-header-retrieval` has a chunk whose body never says "hardship waiver" — only its header does.
* **Structured recursive chunking** (`ingestion/chunking.py`): headings → sections → paragraph → sentence → clause → word, ~900 chars, overlap only inside a section, breadcrumb kept as metadata.
* **Two indexes, hybrid retrieval, rerank**: dense vector + BM25, fused with RRF (no score calibration), reranked on a small pool. Eval `ret-suite-quality` gates Hit@5, MRR and **zero ACL leaks** over a golden query set.
* **Citations enforced, not requested**: tool results are `search_result` blocks with citations enabled (native Claude citations on the API backend; `[[S#]]` markers elsewhere); the server then *guarantees* every factual sentence is cited, supported, from an authorised source — else it's removed or the assistant abstains.
* **Tools that read and write**: reads (KB, case DB) and writes (notes, tasks, drafts) with role permissions, schema validation, idempotent receipts; writes are limited to reviewable artefacts.
* **PII**: regex+checksum detectors at every boundary (`security/pii.py`) and data minimisation in tools.
* **Evals are first-class** (`evals/`): code graders for what's deterministic (facts, citations, PII, **tool behaviour from traces, DB state**), an LLM judge only for qualitative traits, a regression gate on pass/fail, retrieval metrics, judge mean, **cost and call counts**, plus fault injection to prove the graders bite.

## Install / run (from repo root)
```
make venv corpus ingest      # builds data/ (git-ignored)
cd ai && python -m evals.runner --compare
```
Config: `fedai/config.py` (env overrides: `FEDAI_DATA_DIR`, `FEDAI_LLM`, `FEDAI_ANSWER_MODEL`, `FEDAI_CHEAP_MODEL`, `FEDAI_RERANKER=local|llm`, `FEDAI_FAULT=<fault,...>`).

## What is simulated vs real
Simulated: object store, databases, vector DB, embeddings, IdP, the default LLM. Real code: chunking, ACL, PII, hybrid retrieval math (RRF, BM25 via FTS5), tool envelope, citation enforcement, caching, tracing, evals, regression logic, and the Anthropic/CLI backends.
See each subfolder README for the production analogue and the limits.
