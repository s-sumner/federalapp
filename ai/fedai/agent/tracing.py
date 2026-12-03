"""Lightweight trace recorder (production: OpenTelemetry spans -> CloudWatch/X-Ray; the Anthropic SDKs also emit OTel).

A trace is the unit that *task evals* grade: ordered spans for PII filtering, cache, every LLM call (tokens, cost,
model), every tool call (name, redacted args, outcome), retrieval stages, and citation checks. Traces never contain
raw PII: inputs are stored post-redaction and tool results as short redacted previews.
"""
from __future__ import annotations

import json
import time
import uuid


class Trace:
    def __init__(self, user_id: str):
        self.trace_id = uuid.uuid4().hex[:16]
        self.user_id = user_id
        self.t0 = time.time()
        self.spans: list[dict] = []

    def span(self, type: str, name: str, **attrs):
        s = {"type": type, "name": name, "t_ms": round((time.time() - self.t0) * 1000, 1)}
        s.update(attrs)
        self.spans.append(s)
        return s

    def of(self, type: str, name: str | None = None) -> list[dict]:
        return [s for s in self.spans if s["type"] == type and (name is None or s["name"] == name)]

    def to_dict(self) -> dict:
        return {"trace_id": self.trace_id, "user_id": self.user_id, "duration_ms": round((time.time() - self.t0) * 1000, 1), "spans": self.spans}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), default=str)
