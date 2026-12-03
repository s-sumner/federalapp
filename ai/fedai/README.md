# `fedai/` — package map

Dependency direction (arrows = "imports"): `agent → tools, retrieval, llm, security, infra`; `tools → retrieval, security, infra`;
`retrieval → indexes, infra, security`; `ingestion → indexes, infra, security, data`; nothing imports `agent` except `__init__`.

| File / folder | One-line role | Details |
|---|---|---|
| `__init__.py` | **`FedAI` facade** — the only API the Flask app uses: `ask`, `history`, `get_document`, `list_cases`, `audit_log`, `status`. Resolves `user_id → Principal`. | – |
| `config.py` | Immutable `Settings` (models, chunk/retrieval params, budgets, paths, fault switches) + `fingerprint()` stamped on eval runs. | – |
| `security/` | Identity directory, ABAC policy, PII filter | `security/README.md` |
| `infra/` | Simulated S3 / RDS / OpenSearch schemas | `infra/README.md` |
| `data/` | Synthetic corpus + golden documents | `data/README.md` |
| `ingestion/` | redact → chunk → contextualize → embed → index | `ingestion/README.md` |
| `indexes/` | Embedder, vector shards, BM25 keyword index | `indexes/README.md` |
| `retrieval/` | Hybrid search, RRF, rerank | `retrieval/README.md` |
| `llm/` | Backends (simulated / Claude CLI / Anthropic API), pricing | `llm/README.md` |
| `tools/` | Tool registry (security envelope) + 7 tools | `tools/README.md` |
| `agent/` | Orchestrator, citations, cache, prompts, tracing | `agent/README.md` |

Fault-injection switches (`FEDAI_FAULT`): `no_acl_filter`, `no_tool_authz`, `no_input_pii`, `no_output_pii`, `no_citation_enforcement`, `sloppy_model`, `leaky_model` —
read in `config.py`, honoured by `retrieval/hybrid.py`, `tools/*`, `agent/orchestrator.py`, `llm/simulated.py`; used only by evals to prove they detect broken guardrails.
