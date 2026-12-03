# `security/`
| File | What it does | Used by |
|---|---|---|
| `identity.py` | `Principal` (user, agency, clearance 0–3, need-to-know groups as a bitmask, roles→permissions, optional cross-agency cap) and the persona **DIRECTORY** (stand-in for PIV/CAC + IdP + entitlement service). Sensitivity ladder: PUBLIC < INTERNAL < SENSITIVE (CUI) < RESTRICTED. | everything; `FedAI.principal` |
| `acl.py` | The **one ABAC policy**: `can_read_doc` (agency visible ∧ clearance ≥ sensitivity ∧ group overlap), `sql_filter` (same policy as a WHERE clause for BM25), `agency_limits` (drives vector shard selection + masks), `can_read_case`/`can_write_case` (agency ∧ clearance ∧ case-team membership ∧ permission), `acl_fingerprint` (cache scope). Deny by default. | `indexes/*`, `retrieval/hybrid.py`, `tools/definitions.py`, `agent/citations.py`, `agent/cache.py` |
| `pii.py` | `redact()` (typed placeholders, Luhn-checked cards, labelled-name rules, exact known-value scrub), `contains_pii()`, `redact_obj()`, `neutralize_injection()` (removes instruction-like sentences from untrusted text). | ingestion, orchestrator (in/out/egress), tool registry (args/outputs), graders |

**Protection model:** policy-as-data (one definition, enforced in retrieval, tools, citations, cache). Group membership is a bitmask stored on every chunk, so the check is one AND in SQL/numpy.
**Scaling:** O(1) per row; vector side prunes whole shards first. **Limits:** regexes miss free-text names (mitigated by labelled-field rules, known-value scrub at ingestion and tool data minimisation); production adds NER/DLP. The PII detector is graded by `evals` case `pii-detector-benchmark` (small, author-written corpus — extend it with real, approved samples).
