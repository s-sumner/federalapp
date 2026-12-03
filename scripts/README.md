# `scripts/`
| Script | What it does | Uses |
|---|---|---|
| `build_corpus.py --docs N` | Generates N synthetic documents (24 hand-written *golden* docs + random ones) into `data/raw` shards (simulated S3). | `fedai.data.corpus` |
| `ingest.py [--contextualizer sim\|llm]` | Redact → chunk → contextualize → embed → index; seeds the 3,000-case ops DB. `llm` mode runs real Contextual Retrieval with a cost estimate + confirmation. | `fedai.ingestion.pipeline`, `fedai.infra.ops_db` |
| `estimate_cost.py` | Prints the estimated real-API bill for LLM contextualization (Haiku/Sonnet, with/without caching & batch). | `fedai.ingestion.contextualize.estimate_cost` |
| `run_app.py` | Starts the Flask dev server on 127.0.0.1:5000. | `app.create_app` |
| `split_ai_repo.sh DEST` | `git subtree split` of `ai/` into a standalone repo with history. | git |
All honour `FEDAI_DATA_DIR` (default `./data`). The Makefile wraps them (`make corpus ingest app`).
