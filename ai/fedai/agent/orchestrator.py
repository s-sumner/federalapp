"""The assistant: one `ask()` call = one guarded, traced, budgeted agent run.

    input ─► length guard ─► PII redact ─► budget ─► ACL-scoped cache ─┐ (hit: return, $0)
                                                                        ▼
        ┌──────────────────────────  tool loop (<= max steps)  ───────────────────────────┐
        │ egress PII guard ─► LLM (frozen cached prefix: system+tools) ─► tool_use?         │
        │        yes ─► ToolRegistry.execute (perm, schema, PII, ACL, hygiene, audit) ─┐   │
        │        no  ─► final text   ◄─────────────────────────────────────────────────┘   │
        └───────────────────────────────────────────────────────────────────────────────────┘
    ─► citation enforcement (+1 corrective retry) ─► output PII redact ─► render [n] citations ─► cache ─► trace/ledger
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import uuid
from dataclasses import dataclass, field

from ..config import Settings
from ..infra import ops_db
from ..llm import make_backend
from ..llm.base import LLMRequest, Usage
from ..llm.pricing import cost_usd
from ..retrieval.hybrid import HybridRetriever
from ..security.acl import acl_fingerprint
from ..security.identity import Principal
from ..security.pii import contains_pii, redact, redact_obj
from ..tools.definitions import build_registry
from ..tools.registry import SourceRegistry, ToolContext
from . import citations as cit
from .cache import ResponseCache
from .prompts import CITE_MARKERS, CITE_NATIVE, PROMPT_VERSION, SYSTEM
from .tracing import Trace

READ_ONLY_CACHEABLE = {"search_knowledge_base", "get_document"}


@dataclass
class AskResult:
    answer: str
    citations: list = field(default_factory=list)
    blocked: bool = False
    block_reason: str = ""
    cache_hit: str | None = None
    tools_called: list = field(default_factory=list)
    pii: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    cost_usd: float = 0.0
    llm_calls: int = 0
    trace_id: str = ""
    trace: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)   # label -> source text (for evals/judges; not sent to clients)

    def public(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("trace", "evidence")}
        return d


class Assistant:
    def __init__(self, settings: Settings, llm=None, retriever: HybridRetriever | None = None):
        self.s = settings
        self.llm = llm or make_backend(settings)
        self.retriever = retriever or HybridRetriever(settings, self.llm)
        self.tools = build_registry()
        self.cache = ResponseCache(settings)

    # ------------------------------------------------------------------ helpers
    def _system(self) -> str:
        return SYSTEM + (CITE_NATIVE if self.llm.native_citations else CITE_MARKERS)

    def _spent_today(self, user_id: str) -> float:
        with ops_db.session(self.s.ops_db) as con:
            r = con.execute("SELECT COALESCE(SUM(usd),0) AS t FROM usage_ledger WHERE user_id=? AND day=?",
                            (user_id, dt.date.today().isoformat())).fetchone()
        return float(r["t"])

    def _ledger(self, user_id, model, purpose, u: Usage, usd: float):
        with ops_db.session(self.s.ops_db) as con:
            con.execute("INSERT INTO usage_ledger(ts,day,user_id,model,purpose,input_tokens,output_tokens,cache_write,cache_read,usd) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (dt.datetime.utcnow().isoformat(timespec="seconds"), dt.date.today().isoformat(), user_id, model, purpose,
                         u.input_tokens, u.output_tokens, u.cache_write_tokens, u.cache_read_tokens, usd))

    def _blocked(self, trace: Trace, p: Principal, reason: str, message: str, pii=None) -> AskResult:
        trace.span("policy", "blocked", reason=reason)
        self._save_trace(trace, p)
        return AskResult(answer=message, blocked=True, block_reason=reason, trace_id=trace.trace_id, trace=trace.to_dict(), pii=pii or {})

    def _save_trace(self, trace: Trace, p: Principal):
        with ops_db.session(self.s.ops_db) as con:
            con.execute("INSERT OR REPLACE INTO traces(trace_id,ts,user_id,json) VALUES(?,?,?,?)",
                        (trace.trace_id, dt.datetime.utcnow().isoformat(timespec="seconds"), p.user_id, trace.to_json()))

    # ------------------------------------------------------------------ main entry
    def ask(self, p: Principal, message: str, history: list | None = None) -> AskResult:
        s, trace = self.s, Trace(p.user_id)
        if not p.active:
            return self._blocked(trace, p, "inactive_principal", "Your account is not active.")
        if not message or not message.strip():
            return self._blocked(trace, p, "empty_input", "Please enter a question.")
        if len(message) > s.max_input_chars:
            return self._blocked(trace, p, "input_too_long", f"Your message is too long (limit {s.max_input_chars} characters). Please shorten it.")

        # 1. PII on the way in
        if "no_input_pii" in s.faults:
            clean, in_pii = message, {}
        else:
            r = redact(message); clean, in_pii = r.text, r.findings
        trace.span("pii", "input", findings=in_pii, input_chars=len(message))
        warnings = ["Sensitive identifiers were removed from your message before processing."] if in_pii else []

        # 2. budget
        if self._spent_today(p.user_id) >= s.user_daily_budget_usd:
            return self._blocked(trace, p, "daily_budget", "Your daily usage budget has been reached. Please try again tomorrow.", {"input": in_pii})

        # 3. cache (conversation-free questions only)
        fp, ver = acl_fingerprint(p), self.retriever.index_version
        if not history:
            payload, kind = self.cache.get(fp, ver, clean)
            if payload:
                trace.span("cache", "hit", kind=kind, acl_fp=fp)
                trace.span("answer", "final", question=clean[:1000], answer=payload["answer"][:4000], evidence={}, cached=True)
                with ops_db.session(s.ops_db) as con:
                    ops_db.audit(con, p.user_id, "ask", "cache", "OK", f"cache_hit={kind}")
                self._save_trace(trace, p)
                return AskResult(answer=payload["answer"], citations=payload["citations"], cache_hit=kind, tools_called=payload["tools"],
                                 pii={"input": in_pii}, warnings=warnings, trace_id=trace.trace_id, trace=trace.to_dict())
            trace.span("cache", "miss", acl_fp=fp)

        # 4. agent loop
        registry = SourceRegistry()
        ctx = ToolContext(p, s, self.retriever, registry, trace, s.ops_db, run_id=trace.trace_id)
        tool_schemas = self.tools.schemas(p)
        messages = [{"role": m["role"], "content": redact(m["content"]).text} for m in (history or [])[-s.history_turns * 2:]]
        messages.append({"role": "user", "content": clean})
        total, cost, tools_called, final_text, llm_calls = Usage(), 0.0, [], "", 0
        step_cap = False
        for step in range(s.max_agent_steps):
            resp = self._llm(p, trace, messages, tool_schemas)
            llm_calls += 1
            total.add(resp.usage)
            c = resp.cost_usd_reported if resp.cost_usd_reported is not None else cost_usd(resp.usage, resp.model.split(":")[-1])
            cost += c
            self._ledger(p.user_id, resp.model, "agent", resp.usage, c)
            trace.span("llm", "agent_turn", step=step, model=resp.model, usd=round(c, 6), in_tokens=resp.usage.input_tokens,
                       out_tokens=resp.usage.output_tokens, cache_read=resp.usage.cache_read_tokens, cache_write=resp.usage.cache_write_tokens,
                       tool_calls=[t.name for t in resp.tool_calls], ms=round(resp.latency_ms, 1))
            if resp.stop_reason == "refusal":      # provider safety classifier declined; never retry blindly, never fabricate
                trace.span("policy", "model_refusal")
                warnings.append("The model declined to answer this request.")
                final_text = ""
                break
            if resp.tool_calls:
                messages.append({"role": "assistant", "content": resp.assistant_content})
                results = []
                for tc in resp.tool_calls:
                    tools_called.append(tc.name)
                    out = self.tools.execute(tc.name, tc.input, ctx)
                    trace.span("tool", tc.name, args=redact_obj(tc.input)[0], is_error=out.is_error, summary=out.summary,
                               result_preview=json.dumps(out.blocks, default=str)[:300])
                    results.append({"type": "tool_result", "tool_use_id": tc.id, "content": out.blocks, "is_error": out.is_error})
                messages.append({"role": "user", "content": results})
                if cost >= s.request_budget_usd:
                    trace.span("policy", "request_budget_exceeded", usd=round(cost, 6))
                    warnings.append("Stopped early: per-request cost budget reached.")
                    step_cap = True
                    break
                continue
            final_text = resp.text
            break
        else:
            step_cap = True
            warnings.append("Stopped: too many tool steps.")

        # 5. citation enforcement (+ one corrective retry)
        enforce = "no_citation_enforcement" not in s.faults
        report, sentences = cit.analyze(final_text, registry, p)
        if enforce and not report.ok and not step_cap:
            trace.span("citation", "retry", issues=report.issues[:5])
            messages.append({"role": "assistant", "content": [{"type": "text", "text": final_text}]})
            messages.append({"role": "user", "content": "[[CITATION_CHECK]] Your answer failed citation checks: " + "; ".join(report.issues[:4]) +
                             ". Rewrite it using only facts from the tool results, ending every factual sentence with a valid [[S#]] marker, "
                             "or say you couldn't find it."})
            resp = self._llm(p, trace, messages, tool_schemas)
            llm_calls += 1
            total.add(resp.usage)
            c = resp.cost_usd_reported if resp.cost_usd_reported is not None else cost_usd(resp.usage, resp.model.split(":")[-1])
            cost += c
            self._ledger(p.user_id, resp.model, "citation_retry", resp.usage, c)
            trace.span("llm", "citation_retry", model=resp.model, usd=round(c, 6), in_tokens=resp.usage.input_tokens, out_tokens=resp.usage.output_tokens)
            final_text = resp.text
            report, sentences = cit.analyze(final_text, registry, p)
        dropped = [x for x in sentences if not x[2]]
        answer, citations = cit.render(sentences, registry, enforce)
        if enforce and not answer:
            answer = cit.ABSTAIN
        trace.span("citation", "check", ok=report.ok, claims=report.claims, cited=report.cited_claims, issues=report.issues[:5],
                   dropped=len(dropped) if enforce else 0, labels=[c["label"] for c in citations], support_min=round(report.support_min, 3),
                   doc_ids=sorted({c["doc_id"] for c in citations if c["doc_id"]}), enforced=enforce)

        # 6. PII on the way out
        if "no_output_pii" in s.faults:
            out_pii = {}
        else:
            r = redact(answer); answer, out_pii = r.text, r.findings
            if out_pii:
                warnings.append("Sensitive identifiers were removed from the response.")
        trace.span("pii", "output", findings=out_pii)

        # 7. cache (knowledge-base-only answers that fully validated)
        cacheable = (not history and not step_cap and report.ok and bool(citations) and tools_called and set(tools_called) <= READ_ONLY_CACHEABLE
                     and not any(sp.get("is_error") for sp in trace.of("tool")))
        if cacheable:
            self.cache.put(fp, ver, clean, {"answer": answer, "citations": citations, "tools": tools_called})
            trace.span("cache", "store")

        with ops_db.session(s.ops_db) as con:
            ops_db.audit(con, p.user_id, "ask", trace.trace_id, "OK", f"tools={tools_called} cites={len(citations)} usd={cost:.5f}")
        # the user-visible answer + the (already redacted, ACL-filtered) evidence it was built from, so traces can be judged offline
        trace.span("answer", "final", question=clean[:1000], answer=answer[:4000], cached=False,
                   evidence={l: x.text[:1200] for l, x in registry.by_label.items()})
        trace.span("summary", "run", usd=round(cost, 6), llm_calls=llm_calls, tools=tools_called)
        self._save_trace(trace, p)
        return AskResult(answer=answer, citations=citations, tools_called=tools_called, pii={"input": in_pii, "output": out_pii},
                         warnings=warnings, usage=total.__dict__.copy(), cost_usd=round(cost, 6), llm_calls=llm_calls,
                         trace_id=trace.trace_id, trace=trace.to_dict(), evidence={l: x.text for l, x in registry.by_label.items()})

    # ------------------------------------------------------------------ LLM call with egress guard
    def _llm(self, p: Principal, trace: Trace, messages: list, tool_schemas: list):
        msgs = messages
        if "no_input_pii" not in self.s.faults:
            found = contains_pii(json.dumps(messages, default=str))
            if found:                               # defence in depth: should be empty; never let PII leave the boundary
                msgs = copy.deepcopy(messages)
                msgs, _ = redact_obj(msgs)
            trace.span("pii", "egress_check", found=found)
        else:
            trace.span("pii", "egress_check", found=contains_pii(json.dumps(messages, default=str)), disabled=True)
        trace.span("llm", "request_digest", messages=len(msgs), tools=[t["name"] for t in tool_schemas],
                   raw_pii_in_request=contains_pii(json.dumps(msgs, default=str)))
        return self.llm.complete(LLMRequest(tier="answer", purpose="agent", system=self._system(), messages=msgs, tools=tool_schemas,
                                            max_tokens=self.s.max_output_tokens, effort=self.s.answer_effort))
