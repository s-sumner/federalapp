# `agent/` — the orchestrator and its guardrails
| File | Role |
|---|---|
| `orchestrator.py` | `Assistant.ask()` — the whole run: input guard → PII → budget → cache → **tool loop** (≤5 steps, per-request budget, egress PII scan before every LLM call, refusal handling, parallel tool calls executed in order) → citation enforcement (+1 corrective retry) → output PII → render → cache store (only validated, cited, KB-only answers) → audit/trace/ledger. Returns `AskResult` (answer, numbered citations, tools, PII findings, cost, trace). |
| `citations.py` | Enforcement: split into sentences; each *claim* needs ≥1 `[[S#]]` marker; labels must have been issued this request and still be authorised; sentence must be lexically supported (≥45%) by cited text. `render()` drops failures (or abstains) and numbers survivors `[1]`, `[2]`… with title/section/doc id. Non-claims ("I couldn't find…") need no citation. |
| `prompts.py` | Frozen system prompt (evidence-only, tool use, writes only on explicit ask, untrusted-content rule, privacy, access, style) + citation suffix (native vs markers) + judge prompt. `PROMPT_VERSION` is part of eval fingerprints. Volatile data never goes in the system prompt (cache stability). |
| `cache.py` | Exact + semantic (cosine ≥ 0.97) response cache, scoped by **ACL fingerprint + index version**, TTL'd, PII-redacted keys. |
| `tracing.py` | `Trace` spans: pii, cache, llm (tokens, cost, cache read/write), tool (redacted args, outcome), retrieval stages, citation check, policy. Persisted to `ops.traces`; graded by evals. |
Flow diagram: see `ai/README.md`. Calls: `llm/`, `tools/`, `retrieval/`, `security/`, `infra/ops_db`.
**Scale:** stateless per request (state = SQLite tables → managed DB); loop bounded; cost bounded by budgets. **Protection:** every guardrail is server-side code the model cannot talk its way past; a sloppy or leaky model is absorbed (eval-proven with `FEDAI_FAULT=sloppy_model|leaky_model`).
