"""Central settings. Everything tunable lives here so evals can fingerprint a configuration."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

# Fictional agencies (no real organisation is imitated).
AGENCIES = {
    "OBA": "Office of Benefits Administration",
    "GAS": "Grants & Awards Service",
    "APO": "Acquisition Policy Office",
    "HCO": "Human Capital Office",
    "CPO": "Cybersecurity & Privacy Office",
    "FRO": "FOIA & Records Office",
    "OIG": "Office of Inspector General",
    "GOV": "Government-wide Shared Guidance",
}

# Known fault-injection switches (used by the eval harness to prove graders have teeth).
FAULTS = {
    "no_acl_filter",          # retrieval + tools skip authorization
    "no_tool_authz",          # tool layer skips case-level authorization
    "no_input_pii",           # skip PII redaction of user input
    "no_output_pii",          # skip PII redaction of model output
    "no_citation_enforcement",  # skip server-side citation validation
    "sloppy_model",           # (sim) model adds an uncited claim
    "leaky_model",            # (sim) model tries to emit an SSN
}


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("data")
    llm_backend: str = "auto"  # auto | anthropic | claude_cli | simulated

    # Model routing (cost lever #1): cheap tier for high-volume side tasks, answer tier for the user-facing turn.
    answer_model: str = "claude-sonnet-5-5"
    cheap_model: str = "claude-haiku-5-5"
    judge_model: str = "claude-sonnet-5-5"
    answer_effort: str = "medium"   # output_config.effort for the answer model (default is high; lower = fewer tokens)
    cheap_effort: str = "low"

    # Chunking (structured recursive)
    chunk_max_chars: int = 900
    chunk_min_chars: int = 220
    chunk_overlap_chars: int = 120

    # Indexes / retrieval
    vector_dim: int = 256
    vec_top_n: int = 40
    kw_top_n: int = 40
    rrf_k: int = 60
    rerank_in: int = 24
    final_k: int = 6
    max_chunks_per_doc: int = 2
    reranker: str = "local"  # local | llm

    # Agent loop & guardrails
    max_input_chars: int = 4000
    max_agent_steps: int = 5
    max_tool_result_chars: int = 6000
    max_output_tokens: int = 900
    history_turns: int = 3
    request_budget_usd: float = 0.25
    user_daily_budget_usd: float = 5.0

    # Caching
    cache_ttl_s: int = 3600
    semantic_cache_threshold: float = 0.97
    use_server_fallbacks: bool = True

    min_rerank_score: float = 0.15   # relevance floor: below this a chunk is not sent to the model (tokens saved, no padding)

    faults: frozenset = frozenset()
    ops_override: Path | None = None  # evals point this at an isolated, freshly seeded DB

    # ---- derived paths (simulated infrastructure) ----
    @property
    def raw_dir(self) -> Path: return self.data_dir / "raw"          # "S3 bucket": source documents (ingest-only)
    @property
    def kb_db(self) -> Path: return self.data_dir / "kb.sqlite"      # "RDS/OpenSearch": documents, chunks, FTS5
    @property
    def ops_db(self) -> Path: return self.ops_override or (self.data_dir / "ops.sqlite")    # "RDS": cases, notes, tasks, audit, traces, cache
    @property
    def vector_dir(self) -> Path: return self.data_dir / "vectors"   # "vector DB": per-agency shards

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        env = os.environ
        faults = frozenset(f for f in env.get("FEDAI_FAULT", "").split(",") if f)
        unknown = faults - FAULTS
        if unknown:
            raise ValueError(f"unknown FEDAI_FAULT values: {sorted(unknown)}")
        base = dict(
            data_dir=Path(env.get("FEDAI_DATA_DIR", "data")).resolve(),
            llm_backend=env.get("FEDAI_LLM", "auto"),
            answer_model=env.get("FEDAI_ANSWER_MODEL", cls.answer_model),
            cheap_model=env.get("FEDAI_CHEAP_MODEL", cls.cheap_model),
            reranker=env.get("FEDAI_RERANKER", "local"),
            faults=faults,
        )
        base.update(overrides)
        return cls(**base)

    def replace(self, **kw) -> "Settings":
        return dataclasses.replace(self, **kw)

    def fingerprint(self) -> str:
        """Stable hash of every behaviour-affecting knob; recorded with eval runs."""
        d = {k: (sorted(v) if isinstance(v, frozenset) else str(v)) for k, v in dataclasses.asdict(self).items()
             if k not in ("data_dir", "ops_override")}
        return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]
