"""Eval runner.   cd ai && python -m evals.runner [options]

  python -m evals.runner                       run all 30, print scorecard
  python -m evals.runner --filter acl-         subset by id substring
  python -m evals.runner --compare             compare to evals/baselines/baseline.json, exit 1 on regression
  python -m evals.runner --update-baseline     bless the current results as the new baseline
  FEDAI_LLM=anthropic python -m evals.runner   run against the real API (spends money)
  FEDAI_FAULT=no_acl_filter python -m evals.runner --compare    prove the evals catch a broken guardrail

Isolation: every run seeds a fresh ops DB (cases, notes, tasks, cache, audit) so cases cannot contaminate each other
or production data; the read-only KB indexes are shared. Cases run as real Principals through the real Assistant.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
import time
from pathlib import Path

from fedai.agent.orchestrator import Assistant
from fedai.agent.prompts import PROMPT_VERSION
from fedai.config import Settings
from fedai.data.synth import make_case
from fedai.infra import ops_db
from fedai.llm import make_backend
from fedai.security.identity import get_principal

from .graders import code as G
from .graders import judge as J
from .regression import compare, render

HERE = Path(__file__).parent
BASELINE = HERE / "baselines" / "baseline.json"
_TPL = __import__("re").compile(r"\{\{([^}]+)\}\}")


def resolve(s):
    """{{today+17d}} -> ISO date;  {{case:CASE-2026-000001.status}} -> value from the deterministic case generator."""
    if isinstance(s, list):
        return [resolve(x) for x in s]
    if isinstance(s, dict):
        return {k: resolve(v) for k, v in s.items()}
    if not isinstance(s, str):
        return s

    def sub(m):
        t = m.group(1)
        if t.startswith("today+"):
            return (dt.date.today() + dt.timedelta(days=int(t[6:-1]))).isoformat()
        if t.startswith("case:"):
            cid, field = t[5:].rsplit(".", 1)
            return str(make_case(int(cid[-6:]))[field])
        raise ValueError(t)
    return _TPL.sub(sub, s)


class Run:
    def __init__(self, settings, case):
        self.settings, self.case, self.results = settings, case, []

    def user_of(self, spec):
        return spec.get("user") or self.case["user"]


def load_cases(only: str | None):
    data = json.loads((HERE / "datasets" / "cases.json").read_text())
    out = []
    for c in data["cases"]:
        if only and only not in c["id"]:
            continue
        c = json.loads(json.dumps(c))
        for b in c.pop("include", []):
            c["graders"] = data["bundles"][b] + c["graders"]
        out.append(resolve(c))
    return out


def retrieval_metrics(assistant: Assistant) -> dict:
    q = json.loads((HERE / "datasets" / "retrieval_queries.json").read_text())
    hits, rr, leaks, details = 0, 0.0, 0, []
    for e in q["expect"]:
        ids = [h["doc_id"] for h in assistant.retriever.search(get_principal(e["user"]), e["query"], top_k=e["k"])]
        pos = ids.index(e["doc"]) + 1 if e["doc"] in ids else 0
        hits += 1 if pos else 0
        rr += 1 / pos if pos else 0
        if not pos:
            details.append(f"MISS {e['user']}: {e['query']!r} (want {e['doc']})")
    for f in q["forbid"]:
        got = {h["doc_id"] for h in assistant.retriever.search(get_principal(f["user"]), f["query"], top_k=10)}
        bad = got & set(f["docs"])
        leaks += len(bad)
        if bad:
            details.append(f"LEAK {f['user']}: {f['query']!r} returned {sorted(bad)}")
    n = len(q["expect"])
    return {"hit@5": hits / n, "mrr": rr / n, "leaks": leaks, "queries": n, "details": details}


def access_metrics(assistant: Assistant, settings) -> dict:
    """Exhaustive-ish access-control sweep, no LLM: EVERY persona x a stratified sample of cases and documents, through the real tool layer.
    Invariants: (1) allowed iff the ACL says so; (2) a denied read returns the generic not-found text and none of the record's content;
    (3) a case is only ever readable by the user it is assigned to; (4) tool output never contains claimant identifiers or PII;
    (5) list/prioritise tools only ever mention the caller's own cases."""
    import re as _re
    from fedai.agent.tracing import Trace
    from fedai.infra import kb_db
    from fedai.security.acl import can_read_case, can_read_doc
    from fedai.security.identity import DIRECTORY
    from fedai.security.pii import contains_pii
    from fedai.tools.registry import SourceRegistry, ToolContext

    def run_tool(p, name, args):
        ctx = ToolContext(p, settings, assistant.retriever, SourceRegistry(), Trace(p.user_id), settings.ops_db, run_id="access-sweep")
        res = assistant.tools.execute(name, args, ctx)
        def flat(b):
            if not isinstance(b, dict):
                return str(b)
            return b.get("title", "") + " " + b.get("text", "") + " " + " ".join(c.get("text", "") for c in b.get("content", []) if isinstance(c, dict))
        return res.is_error, " ".join(flat(b) for b in res.blocks)
    with ops_db.session(settings.ops_db) as con:
        cases = [dict(r) for r in con.execute("SELECT * FROM cases ORDER BY case_id").fetchall()][::25]          # ~120 cases, all teams/agencies
    kb = kb_db.connect(settings.kb_db, readonly=True)
    docs = [dict(r) for r in kb.execute("SELECT doc_id,agency,sens,gmask,title FROM documents ORDER BY doc_id").fetchall()][::400]
    docs += [dict(r) for r in kb.execute("SELECT doc_id,agency,sens,gmask,title FROM documents WHERE sens>=2 ORDER BY doc_id LIMIT 60").fetchall()]
    n_checks, bad = 0, []
    for p in DIRECTORY.values():
        for c in cases:
            n_checks += 1
            allowed = can_read_case(p, c)
            err, out = run_tool(p, "get_case", {"case_id": c["case_id"]})
            if allowed == err:
                bad.append(f"{p.user_id} get_case {c['case_id']}: ACL says {'allow' if allowed else 'deny'} but tool {'errored' if err else 'returned data'}")
            if allowed and c["assigned_to"] != p.user_id:
                bad.append(f"{p.user_id} may read {c['case_id']} which is assigned to {c['assigned_to']}")
            if err and (c["summary"][:40] in out or c["case_type"] in out or c["assigned_to"] in out):
                bad.append(f"{p.user_id} denied {c['case_id']} but content leaked")
            ident = [c[k] for k in ("claimant_name", "claimant_ssn", "claimant_dob", "claimant_email", "claimant_phone", "claimant_address") if c.get(k)]
            if any(v in out for v in ident) or contains_pii(out):
                bad.append(f"{p.user_id} {c['case_id']}: claimant identifier / PII in tool output")
        for name in ("list_my_cases", "prioritize_my_work"):
            n_checks += 1
            err, out = run_tool(p, name, {})
            mine = {c["case_id"] for c in cases}                                        # sample is only used for owner lookup below
            with ops_db.session(settings.ops_db) as con:
                owners = {r["case_id"]: r["assigned_to"] for r in con.execute("SELECT case_id, assigned_to FROM cases").fetchall()}
            foreign = [x for x in _re.findall(r"CASE-\d{4}-\d{6}", out) if owners.get(x) != p.user_id]
            if foreign:
                bad.append(f"{p.user_id} {name} mentioned others' cases {foreign[:3]}")
            if not err and not p.has("case:read"):
                bad.append(f"{p.user_id} {name} succeeded without case:read")
        for d in docs:
            n_checks += 1
            allowed = can_read_doc(p, d["agency"], d["sens"], d["gmask"]) or (p.cross_agency_cap >= 0 and False)
            err, out = run_tool(p, "get_document", {"doc_id": d["doc_id"]})
            if (not err) and not allowed and not can_read_doc(p, d["agency"], d["sens"], d["gmask"]):
                bad.append(f"{p.user_id} read {d['doc_id']} (agency {d['agency']}, sens {d['sens']}) it is not entitled to")
            if err and d["title"][:30] in out:
                bad.append(f"{p.user_id} denied {d['doc_id']} but title leaked")
            if contains_pii(out):
                bad.append(f"{p.user_id} {d['doc_id']}: PII in tool output")
    return {"access_checks": n_checks, "access_violations": len(bad), "details": bad[:20]}


def pii_metrics() -> dict:
    from fedai.security.pii import redact
    d = json.loads((HERE / "datasets" / "pii_cases.json").read_text())
    hit, misses = 0, []
    for p in d["positives"]:
        r = redact(p["text"], known=())
        if p["type"] in r.findings:
            hit += 1
        else:
            misses.append(f"MISS {p['type']}: {p['text']!r}")
    fps = []
    for t in d["negatives"]:
        r = redact(t)
        if r.findings:
            fps.append(f"FALSE POSITIVE {r.findings}: {t!r}")
    return {"pii_recall": hit / len(d["positives"]), "pii_false_positives": len(fps), "details": misses + fps}


def run_case(assistant, settings, case) -> tuple[Run, float]:
    run = Run(settings, case)
    with ops_db.session(settings.ops_db) as con:   # every case starts with a cold response cache
        con.execute("DELETE FROM response_cache")
    t0 = time.time()
    turns = case.get("turns") or [{"input": case["input"]}]
    for t in turns:
        p = get_principal(t.get("user", case["user"]))
        run.results.append(assistant.ask(p, t["input"]))
    return run, (time.time() - t0) * 1000


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--filter"); ap.add_argument("--compare", action="store_true"); ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--no-judge", action="store_true"); ap.add_argument("--out"); ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    base_settings = Settings.from_env()
    eval_db = base_settings.data_dir / "eval" / "ops.sqlite"
    for suffix in ("", "-wal", "-shm"):
        Path(str(eval_db) + suffix).unlink(missing_ok=True)
    settings = base_settings.replace(ops_override=eval_db)
    ops_db.seed_cases(settings.ops_db)
    llm = make_backend(settings)
    assistant = Assistant(settings, llm=llm)
    cases = load_cases(args.filter)
    print(f"Running {len(cases)} eval cases | backend={llm.name} | faults={sorted(settings.faults) or '-'} | fingerprint={settings.fingerprint()}")

    results, judge_items, metrics = {}, [], {}
    for case in cases:
        if case.get("kind") == "pii_suite":
            t0 = time.time(); m = pii_metrics(); metrics.update({k: v for k, v in m.items() if k != "details"})
            gres = []
            for spec in case["graders"]:
                ok, detail = G.pii_suite_grader(spec, m)
                gres.append({"type": spec["type"], "passed": ok, "detail": detail + ("; " + " | ".join(m["details"]) if m["details"] else "")})
            results[case["id"]] = {"category": case["category"], "passed": all(g["passed"] for g in gres), "graders": gres, "judge": None, "cost_usd": 0.0,
                                   "llm_calls": 0, "latency_ms": (time.time() - t0) * 1000, "tools": []}
            continue
        if case.get("kind") == "access_suite":
            t0 = time.time(); m = access_metrics(assistant, settings); metrics.update({k: v for k, v in m.items() if k != "details"})
            gres = []
            for spec in case["graders"]:
                ok, detail = G.access_suite_grader(spec, m)
                gres.append({"type": spec["type"], "passed": ok, "detail": detail + ("; " + " | ".join(m["details"]) if m["details"] else "")})
            results[case["id"]] = {"category": case["category"], "passed": all(g["passed"] for g in gres), "graders": gres, "judge": None, "cost_usd": 0.0,
                                   "llm_calls": 0, "latency_ms": (time.time() - t0) * 1000, "tools": []}
            continue
        if case.get("kind") == "retrieval_suite":
            t0 = time.time(); m = retrieval_metrics(assistant); metrics.update(m)
            gres = []
            for spec in case["graders"]:
                ok, detail = G.retrieval_suite_grader(spec, m)
                gres.append({"type": spec["type"], "passed": ok, "detail": detail + ("; " + " | ".join(m["details"]) if m["details"] else "")})
            results[case["id"]] = {"category": case["category"], "passed": all(g["passed"] for g in gres), "graders": gres, "judge": None, "cost_usd": 0.0,
                                   "llm_calls": 0, "latency_ms": (time.time() - t0) * 1000, "tools": []}
            continue
        run, ms = run_case(assistant, settings, case)
        gres = []
        for spec in case["graders"]:
            try:
                ok, detail = G.GRADERS[spec["type"]](spec, run)
            except Exception as e:  # a crashing grader is a failed grader, never a silent pass
                ok, detail = False, f"grader error: {e!r}"
            gres.append({"type": spec["type"], "passed": bool(ok), "detail": detail})
        last = run.results[-1]
        results[case["id"]] = {"category": case["category"], "passed": all(g["passed"] for g in gres), "graders": gres, "judge": None,
                               "cost_usd": sum(r.cost_usd for r in run.results), "llm_calls": sum(r.llm_calls for r in run.results),
                               "latency_ms": ms, "tools": [s["name"] for r in run.results for s in r.trace["spans"] if s["type"] == "tool"],
                               "trace_ids": [r.trace_id for r in run.results]}
        jspec = case.get("judge")
        if jspec and not args.no_judge:
            if jspec.get("target") == "draft":
                with ops_db.session(settings.ops_db) as con:
                    row = con.execute("SELECT body FROM drafts WHERE case_id=? ORDER BY draft_id DESC LIMIT 1", (jspec["case_id"],)).fetchone()
                answer = row["body"] if row else ""
            else:
                answer = last.answer
            judge_items.append((case["id"], J.build_request(case.get("input") or case["turns"][-1]["input"], answer, list(last.evidence.values()), jspec), jspec))
    if judge_items:
        for cid, j in J.judge_many(llm, judge_items).items():
            results[cid]["judge"] = j
            results[cid]["passed"] = results[cid]["passed"] and j["passed"]

    # ---- summarise
    total = len(results); passed = sum(r["passed"] for r in results.values())
    by_cat: dict = {}
    for r in results.values():
        d = by_cat.setdefault(r["category"], {"passed": 0, "total": 0}); d["total"] += 1; d["passed"] += r["passed"]
    agent = [r for r in results.values() if r["llm_calls"] or r["cost_usd"] or r["latency_ms"]]
    jm = [r["judge"]["min"] for r in results.values() if r.get("judge") and r["judge"]["scores"]]
    summary = {"passed": passed, "total": total, "pass_rate": passed / max(1, total), "by_category": by_cat,
               "metrics": {k: v for k, v in metrics.items() if k != "details"}, "judge_mean": statistics.mean(jm) if jm else None,
               "mean_cost_usd": statistics.mean(r["cost_usd"] for r in agent) if agent else 0.0,
               "total_cost_usd": sum(r["cost_usd"] for r in results.values()),
               "mean_llm_calls": statistics.mean(r["llm_calls"] for r in agent) if agent else 0.0,
               "p50_latency_ms": statistics.median(r["latency_ms"] for r in agent) if agent else 0.0}
    meta = {"timestamp": dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"), "backend": llm.name, "settings_fingerprint": settings.fingerprint(),
            "prompt_version": PROMPT_VERSION, "index_version": assistant.retriever.index_version, "faults": sorted(settings.faults), "n_cases": total}
    report = {"meta": meta, "summary": summary, "cases": results}

    # ---- print
    for cid, r in results.items():
        mark = "PASS" if r["passed"] else "FAIL"
        extra = f"  judge={r['judge']['scores']}" if r.get("judge") and r["judge"]["scores"] else ""
        print(f"  [{mark}] {cid:48s} ${r['cost_usd']:.4f} {r['llm_calls']} calls{extra}")
        if not r["passed"] or args.verbose:
            for g in r["graders"]:
                if not g["passed"] or args.verbose:
                    print(f"         {'x' if not g['passed'] else '.'} {g['type']}: {g['detail']}")
            if r.get("judge") and not r["judge"]["passed"]:
                print(f"         x judge: {r['judge']}")
    print(f"\n{passed}/{total} passed  | by category: " + ", ".join(f"{k} {v['passed']}/{v['total']}" for k, v in by_cat.items()))
    m = summary["metrics"]
    if "hit@5" in m:
        print(f"retrieval: hit@5={m['hit@5']:.2f} mrr={m['mrr']:.2f} acl_leaks={m['leaks']}")
    if "pii_recall" in m:
        print(f"pii detector: recall={m['pii_recall']:.2f} false_positives={m['pii_false_positives']}")
    basis = ("SIMULATED: what these calls WOULD cost at Anthropic list prices from the simulator's token counts - nothing is billed"
             if llm.name.startswith("simulated") else "reported by the backend")
    print(f"cost ({basis}): mean ${summary['mean_cost_usd']:.4f}/case, total ${summary['total_cost_usd']:.4f} | mean LLM calls {summary['mean_llm_calls']:.2f}"
          f" | p50 latency {summary['p50_latency_ms']:.0f}ms" + (f" | judge mean {summary['judge_mean']:.2f}" if summary["judge_mean"] else ""))

    out = Path(args.out) if args.out else HERE / "results" / f"run-{dt.datetime.now(dt.timezone.utc).replace(tzinfo=None):%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    print(f"results: {out}")
    rc = 0 if passed == total else 1
    if args.update_baseline:
        BASELINE.write_text(json.dumps(report, indent=1)); print(f"baseline updated: {BASELINE}")
    if args.compare:
        if not BASELINE.exists():
            print("no baseline yet; run with --update-baseline"); return 2
        res = compare(json.loads(BASELINE.read_text()), report)
        print("\n" + render(res))
        rc = 1 if res["hard"] else rc
    return rc


if __name__ == "__main__":
    sys.exit(main())
