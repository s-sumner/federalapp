# `datasets/`
* `cases.json` — `{bundles, cases}`. A case: `id, category, user (persona), input | turns[], graders[], include[] (bundle names), judge{criteria,key_points,min_score,target}, description`. `kind: retrieval_suite | pii_suite` for non-LLM suites. Inputs may use `{{today+Nd}}` and `{{case:ID.field}}`.
* `retrieval_queries.json` — `expect` (user, query, expected doc id, k) and `forbid` (queries whose restricted target docs must never be returned for that user).
* `pii_cases.json` — labelled positives (text, type) and negatives (look-alike ids, amounts, dates, forms).
Ground truth ids (`DOC-G###`) come from `fedai/data/golden.py`; case facts from `fedai/data/synth.make_case`. Used by `runner.py`.
