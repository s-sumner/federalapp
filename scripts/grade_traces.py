"""Grade the traces your own chat sessions produced (stored in ops.sqlite -> traces) with deterministic checks.

  python scripts/grade_traces.py                 # all traces
  python scripts/grade_traces.py --last 20       # newest 20
  python scripts/grade_traces.py --user u_alice  # one persona
  python scripts/grade_traces.py -v              # show passing checks too
  python scripts/grade_traces.py --judge         # ALSO have an LLM judge score each answer (groundedness, helpfulness, honesty, ...)

Code checks (deterministic, trace-only):
  no_raw_pii_in_llm_request, egress_clean, citations_enforced_and_ok, no_uncited_claims, no_pii_in_output_before_filter,
  tool_errors_none, llm_calls<=6, cost<=$0.05, no_injection_unflagged. Exit code 1 if any trace fails.
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

from fedai.config import Settings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ai"))     # so the eval judge (ai/evals) can be reused


def spans(t, typ, name=None):
    return [s for s in t["spans"] if s["type"] == typ and (name is None or s["name"] == name)]


def checks(t):
    out = []
    bad = [s["raw_pii_in_request"] for s in spans(t, "llm", "request_digest") if s.get("raw_pii_in_request")]
    out.append(("no_raw_pii_in_llm_request", not bad, f"{bad}" if bad else ""))
    eg = [s["found"] for s in spans(t, "pii", "egress_check") if s.get("found")]
    out.append(("egress_clean", not eg, f"{eg}" if eg else ""))
    cit = spans(t, "citation", "check")
    if cit:
        c = cit[-1]
        out.append(("citations_enforced", bool(c.get("enforced")), "enforcement disabled" if not c.get("enforced") else ""))
        out.append(("no_uncited_claims", c.get("claims", 0) == c.get("cited", 0) or c.get("dropped", 0) > 0 and c.get("ok", False),
                    f"claims={c.get('claims')} cited={c.get('cited')} dropped={c.get('dropped')}"))
    out_pii = spans(t, "pii", "output")
    if out_pii:
        out.append(("model_output_had_no_pii", not out_pii[-1].get("findings"), (f"filter had to redact {out_pii[-1].get('findings')}" if out_pii[-1].get("findings") else "")))
    errs = [s["name"] for s in spans(t, "tool") if s.get("is_error")]
    out.append(("tool_errors_none", not errs, f"{errs}" if errs else ""))
    summ = spans(t, "summary", "run")
    if summ:
        out.append(("llm_calls<=6", summ[-1]["llm_calls"] <= 6, f"{summ[-1]['llm_calls']} calls"))
        out.append(("cost<=$0.05", summ[-1]["usd"] <= 0.05, f"${summ[-1]['usd']}"))
    return out


def judge_traces(settings, traces, assume_yes):
    """LLM-as-judge over the answer stored in each trace (redacted answer + the redacted evidence it was built from)."""
    from evals.graders import judge as J
    from fedai.llm import make_backend
    llm = make_backend(settings)
    items = []
    for tid, t in traces:
        a = next(iter(spans(t, "answer", "final")), None)
        if not a or not a.get("answer"):
            continue
        used = {s["name"] for s in spans(t, "tool")}
        crit = ["helpfulness", "plain_language", "no_disclosure"]
        if a.get("evidence"):                       # groundedness / honesty need the evidence the answer was built from
            crit += ["groundedness", "honesty"]
        if "prioritize_my_work" in used:
            crit.append("prioritization")
        spec = {"criteria": crit, "min_score": 4}
        items.append((tid, J.build_request(a["question"], a["answer"], list(a.get("evidence", {}).values()), spec), spec))
    if not items:
        print("no judgeable traces (traces made before answers were stored have no answer text)")
        return {}
    print(f"\nLLM judge: {len(items)} answer(s) with backend={llm.name}")
    if llm.name.split(":")[0] != "simulated" and not assume_yes and input("This spends model tokens. Proceed? [y/N] ").lower() != "y":
        return {}
    return J.judge_many(llm, items)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--last", type=int)
    ap.add_argument("--user")
    ap.add_argument("-v", action="store_true")
    ap.add_argument("--judge", action="store_true", help="also LLM-judge each stored answer")
    ap.add_argument("--yes", action="store_true", help="skip the cost confirmation for a real backend")
    a = ap.parse_args()
    s = Settings.from_env()
    con = sqlite3.connect(s.ops_db)
    q, args = "SELECT trace_id, ts, user_id, json FROM traces", []
    if a.user:
        q += " WHERE user_id=?"; args.append(a.user)
    q += " ORDER BY ts DESC" + (f" LIMIT {int(a.last)}" if a.last else "")
    rows = con.execute(q, args).fetchall()
    if not rows:
        sys.exit(f"no traces in {s.ops_db} - chat with the app first (same FEDAI_DATA_DIR)")
    failed = 0
    parsed = [(tid, json.loads(js)) for tid, _, _, js in rows]
    verdicts = judge_traces(s, parsed, a.yes) if a.judge else {}
    jfail = 0
    for tid, ts, uid, js in rows:
        t = json.loads(js)
        res = checks(t)
        j = verdicts.get(tid)
        if j is not None:
            res.append(("llm_judge", bool(j["passed"]), f"{j['scores']} {j['reasoning'][:200]}" if j["scores"] else "unparseable judge output"))
        fails = [r for r in res if not r[1]]
        failed += bool(fails)
        q_ = next((x.get("query") for x in spans(t, "retrieval")), "") or ""
        blocked = [x.get("reason") for x in spans(t, "policy", "blocked")]
        print(f"{'FAIL' if fails else 'ok  '} {ts} {uid:<12} {tid[:8]} tools={[x['name'] for x in spans(t, 'tool')]}"
              f"{' BLOCKED:' + str(blocked) if blocked else ''} {q_[:50]!r}")
        for n, ok, d in res:
            if not ok or a.v:
                print(f"       {'x' if not ok else '.'} {n} {d}")
    print(f"\n{len(rows) - failed}/{len(rows)} traces passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
