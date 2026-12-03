# `scripts/`
| Script | What it does | Uses |
|---|---|---|
| `build_corpus.py --docs N` | Generates N synthetic documents (24 hand-written *golden* docs + random ones) into `data/raw` shards (simulated S3). | `fedai.data.corpus` |
| `ingest.py [--contextualizer sim\|llm]` | Redact → chunk → contextualize → embed → index; seeds the 3,000-case ops DB. `llm` mode runs real Contextual Retrieval with a cost estimate + confirmation. | `fedai.ingestion.pipeline`, `fedai.infra.ops_db` |
| `estimate_cost.py` | Prints the estimated real-API bill for LLM contextualization (Haiku/Sonnet, with/without caching & batch). | `fedai.ingestion.contextualize.estimate_cost` |
| `run_app.py` | Starts the Flask dev server on 127.0.0.1:5000. | `app.create_app` |
| `split_ai_repo.sh DEST` | `git subtree split` of `ai/` into a standalone repo with history. | git |
All honour `FEDAI_DATA_DIR` (default `./data`). The Makefile wraps them (`make corpus ingest app`).

## `grade_traces.py`
Grades the traces your own chat sessions wrote to `ops.sqlite` (`--last N`, `--user ID`, `-v`). `--judge` adds an **LLM judge** over the answer text stored in each trace (helpfulness, plain language, no disclosure; groundedness + honesty when evidence was stored; prioritisation quality for workload answers). Uses the configured backend; real backends ask before spending tokens (`--yes` to skip). Traces made before answers were stored are skipped by the judge. Trace-only deterministic checks: no raw PII in any LLM request, egress clean, citation enforcement on and no uncited claims, no tool errors, ≤6 LLM calls, ≤$0.05. Exit 1 on any failure. Fact-level correctness needs known expected answers, so that lives in `ai/evals` (`python -m evals.runner`).
