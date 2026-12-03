# `infra/` — simulated infrastructure
| File | Simulates | Contents |
|---|---|---|
| `object_store.py` | S3/GovCloud bucket (raw source docs *with PII*; only ingestion reads it) | gzip-jsonl shards of 1,000 docs |
| `kb_db.py` | Aurora/RDS + OpenSearch BM25 | `documents`, `chunks` (denormalised ACL cols `agency, sens, gmask`), contentless FTS5 `chunks_fts` (porter stemmer), `meta` (index_version, stats). `connect(readonly=True)` for serving. |
| `ops_db.py` | Aurora/DynamoDB/CloudTrail | system of record `cases`; assistant writes `case_notes`, `tasks`, `drafts`; `audit_log` (append-only, ids only); `traces`; `response_cache`; `usage_ledger`; `conversations`. `audit()` helper, `seed_cases()`. |
Callers: `ingestion/pipeline.py` (writes kb), `retrieval/hybrid.py` & `indexes/keyword_store.py` (read kb), `tools/*` and `agent/*` (ops), evals (fresh ops DB per run via `Settings.ops_override`).
**Scaling:** swap each module for its managed service; schemas are already index-friendly (ACL columns, per-user/day ledger index). **Protection:** raw bucket and serving DB are separate trust zones; the serving DB holds only redacted text.
