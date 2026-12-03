# `data/` — synthetic data (all fictional)
| File | Role |
|---|---|
| `synth.py` | Deterministic generators: `make_case(i)` (3,000 cases: OBA benefits, GAS grant reviews, FRO FOIA; claimant PII included — the system of record), `make_doc(idx, type)` (16 document types with realistic ACLs: public FAQs/NOFOs, internal SOPs, SENSITIVE case files/HR actions/monitoring reports/source selections, RESTRICTED incident reports & OIG workpapers), `plan_types()` (proportions summing to 50,000). Case files embed the same PII as the case DB so ingestion-time redaction is exercised (≈85k PII items redacted in a full build). |
| `golden.py` | 24 hand-written documents with known facts: current vs **superseded** memo, same-topic distractors in other agencies, restricted twins (grant monitoring, source selection, HR action, incident, OIG workpaper, FOIA file), a **prompt-injection payload inside a document** (DOC-G020), and a doc where only the contextual header contains the search words (DOC-G024). Evals reference these ids. |
| `corpus.py` | `build_corpus()` → writes golden + random docs to the object store. |
Seeded RNG ⇒ identical corpus every build (stable eval ground truth). Case-file docs and `make_case` share generators, so evals can compute expected values (`{{case:CASE-…​.status}}`).
