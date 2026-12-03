"""prioritize_my_work: a DETERMINISTIC workload ranker the model explains but does not compute.

Why code and not the model: ranking is arithmetic over system-of-record fields (due dates, priority, status, open tasks). Doing it in
code makes it reproducible, auditable and gradable (the evals recompute the order independently); the model's job is only to present
it in plain language and cite it. Same ACL envelope as every case tool: only the caller's own, readable, open cases; no claimant identifiers.

Score = urgency(due date) + priority class + status nudge + follow-up-task pressure. Higher = work on it first.
"""
from __future__ import annotations

import datetime as dt

from ..infra import ops_db
from ..security.acl import can_read_case
from .registry import SourceRegistry, ToolContext, ToolResult

PRIORITY_POINTS = {"Expedited": 30, "Elevated": 15, "Routine": 0}
# status nudge: close to done = quick win (+); blocked on someone else = work it later but nudge the follow-up (-)
STATUS_POINTS = {"Decision drafted": 6, "Awaiting supervisor sign-off": 5, "Under review": 0, "Intake": 0, "Pending medical evidence": -8}
NEXT_STEP = {"Intake": "complete intake review", "Pending medical evidence": "follow up on the outstanding evidence request",
             "Under review": "finish the review", "Awaiting supervisor sign-off": "get supervisor sign-off",
             "Decision drafted": "finalize and issue the decision"}


def urgency(days_to_due: int) -> int:
    if days_to_due < 0:
        return 50 + min(-days_to_due, 30)          # overdue: 51..80, grows with lateness
    if days_to_due <= 3:
        return 45
    if days_to_due <= 7:
        return 35
    if days_to_due <= 14:
        return 25
    if days_to_due <= 30:
        return 12
    return 5


def score_case(case: dict, open_tasks: list[dict], today: dt.date) -> tuple[int, list[str], int]:
    days = (dt.date.fromisoformat(case["due"]) - today).days
    s = urgency(days)
    if days < 0:
        reasons = [f"overdue by {-days} day(s) (due {case['due']})"]
    elif days == 0:
        reasons = [f"due today ({case['due']})"]
    else:
        reasons = [f"due in {days} day(s) ({case['due']})"]
    s += PRIORITY_POINTS.get(case["priority"], 0)
    if case["priority"] != "Routine":
        reasons.append(f"{case['priority']} priority")
    s += STATUS_POINTS.get(case["status"], 0)
    late = [t for t in open_tasks if (dt.date.fromisoformat(t["due"]) - today).days <= 7]
    if late:
        s += 10
        n_over = sum(1 for t in late if dt.date.fromisoformat(t["due"]) < today)
        reasons.append(f"{len(late)} open follow-up task(s) due within 7 days" + (f", {n_over} overdue" if n_over else ""))
    return s, reasons, days


def rank_work(cases: list[dict], tasks_by_case: dict, today: dt.date) -> list[dict]:
    out = []
    for c in cases:
        s, why, days = score_case(c, tasks_by_case.get(c["case_id"], []), today)
        out.append({"case": c, "score": s, "reasons": why, "days_to_due": days})
    out.sort(key=lambda r: (-r["score"], r["case"]["due"], r["case"]["case_id"]))     # fully deterministic tie-break
    return out


def prioritize_my_work(ctx: ToolContext, a: dict) -> ToolResult:
    p, today, top_n = ctx.principal, dt.date.today(), int(a.get("top_n", 5))
    with ops_db.session(ctx.ops_path) as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM cases WHERE assigned_to=? AND agency=? AND status != 'Closed' LIMIT 5000",
                                             (p.user_id, p.agency)).fetchall()]
        if "no_tool_authz" not in ctx.settings.faults:
            rows = [r for r in rows if can_read_case(p, r)]
        ids = [r["case_id"] for r in rows]
        tasks: dict = {}
        if ids:
            q = ",".join("?" * len(ids))
            for t in con.execute(f"SELECT case_id, title, due FROM tasks WHERE status='OPEN' AND case_id IN ({q})", ids).fetchall():
                tasks.setdefault(t["case_id"], []).append(dict(t))
    ranked = rank_work(rows, tasks, today)
    overdue = sum(1 for r in ranked if r["days_to_due"] < 0)
    wk = sum(1 for r in ranked if 0 <= r["days_to_due"] <= 7)
    mo = sum(1 for r in ranked if 8 <= r["days_to_due"] <= 30)
    blocked = sum(1 for r in ranked if r["case"]["status"] == "Pending medical evidence")
    n_tasks = sum(len(v) for v in tasks.values())
    if not ranked:
        text = "You have no open cases assigned."
    else:
        text = (f"Your workload: {len(ranked)} open case(s): {overdue} overdue, {wk} due within 7 days, {mo} due in 8-30 days, "
                f"{blocked} waiting on outstanding evidence; {n_tasks} open follow-up task(s); showing the top {min(top_n, len(ranked))} by priority score.")
    srcs = [ctx.registry.add(("workload", "summary"), kind="case", title="Your workload summary", text=text, agency=p.agency)]
    for i, r in enumerate(ranked[:top_n], 1):
        c = r["case"]
        line = (f"Priority {i} (score {r['score']}): {c['case_id']}, {c['case_type']}, status {c['status']}; " + "; ".join(r["reasons"]) +
                f"; suggested next step: {NEXT_STEP.get(c['status'], 'review the case')}.")
        srcs.append(ctx.registry.add(("workload", c["case_id"]), kind="case", title=f"Work item {i}: {c['case_id']}", text=line, agency=p.agency))
    return ToolResult([SourceRegistry.block(s) for s in srcs], False,
                      {"count": len(ranked), "returned": min(top_n, len(ranked)), "ranked": [r["case"]["case_id"] for r in ranked[:top_n]]})
