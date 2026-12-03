"""Regression comparison: current run vs a committed baseline.

HARD failures (exit code 1):  a case that passed in the baseline now fails; retrieval hit@5/MRR drop beyond tolerance;
                              judge mean drops beyond tolerance; mean cost per case or mean LLM calls rise beyond tolerance.
WARNINGS (reported, not gating): tool-trajectory changes on passing cases, latency shifts, config fingerprint/prompt/index changes
                              (these *explain* a delta, so they are always printed first).
"""
from __future__ import annotations

TOL = {"hit@5": 0.02, "mrr": 0.03, "pii_recall": 0.02, "judge_mean": 0.25, "cost_pct": 25.0, "llm_calls_pct": 20.0}


def compare(base: dict, cur: dict, tol: dict | None = None) -> dict:
    tol = {**TOL, **(tol or {})}
    out = {"hard": [], "warn": [], "improved": [], "config": []}
    for k in ("backend", "settings_fingerprint", "prompt_version", "index_version", "faults"):
        if base["meta"].get(k) != cur["meta"].get(k):
            out["config"].append(f"{k}: {base['meta'].get(k)} -> {cur['meta'].get(k)}")
    bc, cc = base["cases"], cur["cases"]
    for cid, c in cc.items():
        b = bc.get(cid)
        if b is None:
            out["warn"].append(f"{cid}: new case (not in baseline)")
            continue
        if b["passed"] and not c["passed"]:
            failed = [g["type"] + ": " + g["detail"] for g in c["graders"] if not g["passed"]] + \
                     ([f"judge: {c['judge']['scores']}"] if c.get("judge") and not c["judge"]["passed"] else [])
            out["hard"].append(f"REGRESSION {cid}: passed -> failed ({'; '.join(failed)[:300]})")
        elif not b["passed"] and c["passed"]:
            out["improved"].append(f"{cid}: failed -> passed")
        elif b["passed"] and c["passed"] and b.get("tools") != c.get("tools"):
            out["warn"].append(f"{cid}: tool trajectory changed {b.get('tools')} -> {c.get('tools')}")
    for cid in bc:
        if cid not in cc:
            out["warn"].append(f"{cid}: in baseline but not run")
    bm, cm = base["summary"]["metrics"], cur["summary"]["metrics"]
    for k in ("hit@5", "mrr", "pii_recall"):
        if k in bm and k in cm and cm[k] < bm[k] - tol[k]:
            out["hard"].append(f"METRIC {k}: {bm[k]:.3f} -> {cm[k]:.3f} (tolerance {tol[k]})")
    bj, cj = base["summary"].get("judge_mean"), cur["summary"].get("judge_mean")
    if bj and cj and cj < bj - tol["judge_mean"]:
        out["hard"].append(f"JUDGE mean {bj:.2f} -> {cj:.2f} (tolerance {tol['judge_mean']})")
    for key, label in (("mean_cost_usd", "cost_pct"), ("mean_llm_calls", "llm_calls_pct")):
        b, c = base["summary"][key], cur["summary"][key]
        if b > 0 and (c - b) / b * 100 > tol[label]:
            out["hard"].append(f"COST {key}: {b:.5f} -> {c:.5f} (+{(c - b) / b * 100:.0f}%, tolerance {tol[label]}%)")
    bl, cl = base["summary"]["p50_latency_ms"], cur["summary"]["p50_latency_ms"]
    if bl and cl > bl * 2 and cl - bl > 50:
        out["warn"].append(f"latency p50 {bl:.0f}ms -> {cl:.0f}ms")
    return out


def render(res: dict) -> str:
    lines = []
    if res["config"]:
        lines.append("Config changes (likely explain any delta):"); lines += [f"  ~ {x}" for x in res["config"]]
    if res["improved"]:
        lines.append("Improvements:"); lines += [f"  + {x}" for x in res["improved"]]
    if res["warn"]:
        lines.append("Warnings:"); lines += [f"  ? {x}" for x in res["warn"]]
    if res["hard"]:
        lines.append("REGRESSIONS (gate fails):"); lines += [f"  ! {x}" for x in res["hard"]]
    else:
        lines.append("No regressions vs baseline.")
    return "\n".join(lines)
