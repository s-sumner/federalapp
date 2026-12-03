"""Tool registry + the security envelope every tool call passes through.

    model proposes tool_use(name, args)
        |
        v  1 known tool?             unknown -> error
        |  2 principal has perm?     (server-side Principal; the model cannot supply or change identity)   -> denied + audit
        |  3 strict schema check     types, enums, patterns, length caps, no extra keys                    -> error
        |  4 PII redaction of args   (so nothing sensitive is written to a DB or logged)
        |  5 handler                 resource-level authorisation (cases/documents) lives in the handler too
        |  6 output hygiene          prompt-injection neutralisation -> PII redaction -> size cap (token cost lever)
        |  7 audit log               who/what/outcome, ids only
        v
    tool_result blocks (search_result with citations enabled) back to the model

Errors for "not found" and "not permitted" are deliberately identical (no existence oracle).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from ..infra import ops_db
from ..security.identity import Principal
from ..security.pii import neutralize_injection, redact, redact_obj


class ToolError(Exception):
    """Message is safe to show the model/user."""


@dataclass
class Source:
    label: str
    kind: str                 # chunk | case | receipt
    title: str
    text: str
    doc_id: str | None = None
    chunk_id: int | None = None
    section_path: str = ""
    agency: str = ""
    sens: int = 0
    gmask: int = 0
    status: str = ""
    doc_date: str = ""
    uri: str = ""
    ref_id: str | None = None     # case id / receipt id
    context: str = ""            # contextual-retrieval header (sent to the model with the chunk)


class SourceRegistry:
    """Per-request evidence ledger. Labels (S1, S2, ...) are issued only for content that passed authorisation and
    output hygiene; the citation validator accepts nothing else."""

    def __init__(self):
        self.by_label: dict[str, Source] = {}
        self._keys: dict[tuple, str] = {}

    def add(self, key: tuple, **kw) -> Source:
        if key in self._keys:
            return self.by_label[self._keys[key]]
        label = f"S{len(self.by_label) + 1}"
        src = Source(label=label, **kw)
        self.by_label[label] = src
        self._keys[key] = label
        return src

    @staticmethod
    def block(src: Source) -> dict:
        content = ([{"type": "text", "text": "Context: " + src.context}] if src.context else []) + [{"type": "text", "text": src.text}]
        return {"type": "search_result", "source": src.label, "title": src.title, "content": content, "citations": {"enabled": True}}


@dataclass
class ToolContext:
    principal: Principal
    settings: object
    retriever: object
    registry: SourceRegistry
    trace: object
    ops_path: object
    run_id: str = ""


@dataclass
class ToolResult:
    blocks: list
    is_error: bool = False
    summary: dict = field(default_factory=dict)


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict
    access: str                 # "read" | "write"
    perm: str
    handler: Callable


_TYPES = {"string": str, "integer": int}


def validate_args(schema: dict, args) -> dict:
    if not isinstance(args, dict):
        raise ToolError("Tool input must be an object.")
    props = schema.get("properties", {})
    extra = set(args) - set(props)
    if extra:
        raise ToolError(f"Unexpected field(s): {', '.join(sorted(extra))}.")
    for r in schema.get("required", []):
        if r not in args:
            raise ToolError(f"Missing required field: {r}.")
    out = {}
    for k, v in args.items():
        sp = props[k]
        if not isinstance(v, _TYPES[sp["type"]]) or isinstance(v, bool):
            raise ToolError(f"Field {k} must be a {sp['type']}.")
        if "enum" in sp and v not in sp["enum"]:
            raise ToolError(f"Field {k} must be one of {sp['enum']}.")
        if sp["type"] == "string":
            if len(v) > sp.get("maxLength", 2000):
                raise ToolError(f"Field {k} is too long.")
            if "pattern" in sp and not re.fullmatch(sp["pattern"], v):
                raise ToolError(f"Field {k} has an invalid format.")
        if sp["type"] == "integer" and not (sp.get("minimum", -10**9) <= v <= sp.get("maximum", 10**9)):
            raise ToolError(f"Field {k} is out of range.")
        out[k] = v
    return out


class ToolRegistry:
    def __init__(self, specs: list[ToolSpec]):
        self.specs = {s.name: s for s in specs}

    def schemas(self, principal: Principal | None = None) -> list[dict]:
        """Deterministic order (cache-friendly). Only tools the principal may use are advertised (least privilege)."""
        out = []
        for name in sorted(self.specs):
            s = self.specs[name]
            if principal is None or principal.has(s.perm):
                out.append({"name": s.name, "description": s.description, "input_schema": s.schema})
        return out

    def execute(self, name: str, raw_args, ctx: ToolContext) -> ToolResult:
        p, st = ctx.principal, ctx.settings
        spec = self.specs.get(name)
        if spec is None:
            return ToolResult([{"type": "text", "text": "Unknown tool."}], True, {"error": "unknown_tool"})
        with ops_db.session(ctx.ops_path) as con:
            if not p.has(spec.perm):
                ops_db.audit(con, p.user_id, name, "-", "DENIED", f"missing permission {spec.perm}")
                return ToolResult([{"type": "text", "text": "Not permitted."}], True, {"error": "permission"})
            try:
                args = validate_args(spec.schema, raw_args)
                args, pii = redact_obj(args)        # tool args never carry raw PII into storage/logs
                res = spec.handler(ctx, args)
            except ToolError as e:
                ops_db.audit(con, p.user_id, name, str(raw_args.get("case_id") or raw_args.get("doc_id") or "-") if isinstance(raw_args, dict) else "-",
                             "DENIED_OR_INVALID", str(e))
                return ToolResult([{"type": "text", "text": str(e)}], True, {"error": str(e)})
            res = self._hygiene(res, ctx)
            ops_db.audit(con, p.user_id, name, str(args.get("case_id") or args.get("doc_id") or args.get("query", "")[:40] or "-"),
                         "OK", json.dumps(res.summary)[:300])
        return res

    @staticmethod
    def _hygiene(res: ToolResult, ctx: ToolContext) -> ToolResult:
        budget = ctx.settings.max_tool_result_chars
        inj = 0
        for b in res.blocks:
            if b["type"] == "search_result":
                for item in b["content"]:
                    t, n = neutralize_injection(item["text"])
                    inj += n
                    if "no_output_pii" not in ctx.settings.faults:
                        t = redact(t).text
                    t = t[:budget]
                    budget = max(0, budget - len(t))
                    item["text"] = t
                src = ctx.registry.by_label.get(b["source"])
                if src:
                    src.text = b["content"][-1]["text"]
                    src.context = b["content"][0]["text"][len("Context: "):] if len(b["content"]) > 1 else ""
            elif b["type"] == "text":
                b["text"] = redact(b["text"]).text
        if inj:
            res.summary["injection_flags"] = inj
        return res
