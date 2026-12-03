"""The concrete tools. READ tools pull from the knowledge base (indexes) and the case system of record;
WRITE tools append to separate tables (case_notes, tasks, drafts). Nothing here can read raw source documents,
and no write tool can send anything externally: drafts land in DRAFT_PENDING_REVIEW for a human.

Data minimisation: case tools never return claimant name / SSN / DOB / address / phone / email to the model.
"""
from __future__ import annotations

import datetime as dt
import re

from ..infra import ops_db
from ..security.acl import can_read_case, can_write_case
from .workload import prioritize_my_work
from .registry import SourceRegistry, ToolContext, ToolError, ToolRegistry, ToolResult, ToolSpec

CASE_ID = r"CASE-\d{4}-\d{6}"
DOC_ID = r"DOC-[A-Z0-9]{4,10}"
DOC_TYPES = ["policy_memo", "sop", "faq", "grant_notice", "grant_monitoring", "contract_memo", "source_selection", "case_file", "foia",
             "hr_policy", "hr_action", "it_policy", "it_incident", "oig_public", "oig_workpaper", "travel"]
AGENCY_CODES = ["OBA", "GAS", "APO", "HCO", "CPO", "FRO", "OIG", "GOV"]
NOT_FOUND = "Not found or not permitted."


def _case(ctx: ToolContext, con, case_id: str, write: bool = False) -> dict:
    row = con.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
    if row is None:
        raise ToolError(NOT_FOUND)
    row = dict(row)
    if "no_tool_authz" not in ctx.settings.faults:
        ok = can_write_case(ctx.principal, row) if write else can_read_case(ctx.principal, row)
        if not ok:
            ops_db.audit(con, ctx.principal.user_id, "case_access", case_id, "DENIED", "write" if write else "read")
            raise ToolError(NOT_FOUND)
    return row


def _title(title: str, section: str, date: str, status: str) -> str:
    """Status and date travel with every source so the model (and user) can tell current from superseded guidance."""
    tag = f" [dated {date}{', SUPERSEDED' if status == 'superseded' else ''}]"
    return f"{title}{' — ' + section if section else ''}{tag}"


def _now() -> str:
    return dt.datetime.utcnow().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- READ tools
def search_knowledge_base(ctx: ToolContext, a: dict) -> ToolResult:
    tr: dict = {}
    hits = ctx.retriever.search(ctx.principal, a["query"], a.get("doc_type"), a.get("agency"), a.get("top_k"), trace=tr)
    ctx.trace.span("retrieval", "hybrid_search", **tr, query=a["query"][:200])
    if not hits:
        return ToolResult([{"type": "text", "text": "No matching documents found."}], False, {"hits": 0})
    blocks = []
    for h in hits:
        src = ctx.registry.add(("chunk", h["chunk_id"]), kind="chunk", title=_title(h["title"], h["section_path"], h["doc_date"], h["status"]),
                               text=h["text"], context=h["context"], doc_id=h["doc_id"], chunk_id=h["chunk_id"], section_path=h["section_path"], agency=h["agency"],
                               sens=h["sens"], gmask=h["gmask"], status=h["status"], doc_date=h["doc_date"], uri=h["source_uri"])
        blocks.append(SourceRegistry.block(src))
    return ToolResult(blocks, False, {"hits": len(hits), "doc_ids": [h["doc_id"] for h in hits]})


def get_document(ctx: ToolContext, a: dict) -> ToolResult:
    doc = ctx.retriever.get_document(ctx.principal, a["doc_id"])
    if doc is None:
        raise ToolError(NOT_FOUND)
    blocks = []
    for ch in ctx.retriever.doc_chunks(a["doc_id"], limit=4, contains=a.get("section_contains")):
        src = ctx.registry.add(("chunk", ch["chunk_id"]), kind="chunk", title=_title(doc["title"], ch["section_path"], doc["doc_date"], doc["status"]),
                               text=ch["text"], context=ch["context"], doc_id=doc["doc_id"], chunk_id=ch["chunk_id"], section_path=ch["section_path"], agency=doc["agency"],
                               sens=doc["sens"], gmask=doc["gmask"], status=doc["status"], doc_date=doc["doc_date"], uri=doc["source_uri"])
        blocks.append(SourceRegistry.block(src))
    return ToolResult(blocks, False, {"doc_id": a["doc_id"], "chunks": len(blocks)})


def get_case(ctx: ToolContext, a: dict) -> ToolResult:
    with ops_db.session(ctx.ops_path) as con:
        c = _case(ctx, con, a["case_id"])
        notes = con.execute("SELECT created_at, body FROM case_notes WHERE case_id=? ORDER BY note_id DESC LIMIT 3", (c["case_id"],)).fetchall()
        tasks = con.execute("SELECT task_id, title, due FROM tasks WHERE case_id=? AND status='OPEN' ORDER BY due LIMIT 5", (c["case_id"],)).fetchall()
    art = "an" if c["case_type"][0] in "aeiou" else "a"
    lines = [f"Case {c['case_id']} is {art} {c['case_type']} (program {c['program']}) with status {c['status']}, priority {c['priority']}, "
             f"opened {c['opened']} and due {c['due']}.",
             f"Assigned to {c['assigned_to']}. Claimant reference: Claimant-{c['case_id'][-4:]}. Summary: {c['summary']}"]
    if notes:
        lines.append("Recent notes: " + " | ".join(f"{n['created_at'][:10]}: {n['body'][:160]}" for n in notes))
    if tasks:
        lines.append("Open tasks: " + " | ".join(f"#{t['task_id']} {t['title']} (due {t['due']})" for t in tasks))
    src = ctx.registry.add(("case", c["case_id"]), kind="case", title=f"Case record {c['case_id']}", text="\n".join(lines),
                           agency=c["agency"], sens=c["sens"], ref_id=c["case_id"])
    return ToolResult([SourceRegistry.block(src)], False, {"case_id": c["case_id"]})


def list_my_cases(ctx: ToolContext, a: dict) -> ToolResult:
    p = ctx.principal
    with ops_db.session(ctx.ops_path) as con:
        q = "SELECT * FROM cases WHERE assigned_to=? AND agency=? AND status != 'Closed'"
        params = [p.user_id, p.agency]
        if a.get("status"):
            q += " AND status=?"; params.append(a["status"])
        rows = [dict(r) for r in con.execute(q + " ORDER BY due LIMIT 10", params).fetchall()]
    rows = [r for r in rows if can_read_case(p, r)] if "no_tool_authz" not in ctx.settings.faults else rows
    text = (f"You have {len(rows)} open case(s) listed here, soonest due first: " +
            "; ".join(f"{r['case_id']} ({r['case_type']}, {r['status']}, due {r['due']})" for r in rows) + ".") if rows else "You have no open cases assigned."
    src = ctx.registry.add(("caselist", tuple(r["case_id"] for r in rows)), kind="case", title="Your open cases", text=text, agency=p.agency)
    return ToolResult([SourceRegistry.block(src)], False, {"count": len(rows)})


# --------------------------------------------------------------------------- WRITE tools
def _receipt(ctx, key, title, text, ref):
    return ctx.registry.add(("receipt",) + key, kind="receipt", title=title, text=text, ref_id=ref)


def add_case_note(ctx: ToolContext, a: dict) -> ToolResult:
    with ops_db.session(ctx.ops_path) as con:
        c = _case(ctx, con, a["case_id"], write=True)
        dup = con.execute("SELECT note_id FROM case_notes WHERE case_id=? AND author=? AND body=? AND created_at >= ?",
                          (c["case_id"], ctx.principal.user_id, a["note"], (dt.datetime.utcnow() - dt.timedelta(seconds=120)).isoformat())).fetchone()
        if dup:                                      # idempotent on retries
            nid = dup["note_id"]
        else:
            nid = con.execute("INSERT INTO case_notes(case_id,author,body,created_at,source) VALUES(?,?,?,?,?)",
                              (c["case_id"], ctx.principal.user_id, a["note"], _now(), "assistant")).lastrowid
    src = _receipt(ctx, ("note", nid), f"Receipt: note #{nid}", f"Saved note #{nid} on {c['case_id']}.", f"NOTE-{nid}")
    return ToolResult([SourceRegistry.block(src)], False, {"case_id": c["case_id"], "note_id": nid})


def create_followup_task(ctx: ToolContext, a: dict) -> ToolResult:
    try:
        due = dt.date.fromisoformat(a["due_date"])
    except ValueError:
        raise ToolError("due_date must be an ISO date (YYYY-MM-DD).")
    today = dt.date.today()
    if due < today or due > today + dt.timedelta(days=365):
        raise ToolError("due_date must be between today and one year from today.")
    with ops_db.session(ctx.ops_path) as con:
        c = _case(ctx, con, a["case_id"], write=True)
        dup = con.execute("SELECT task_id FROM tasks WHERE case_id=? AND created_by=? AND title=? AND due=? AND created_at >= ?",
                          (c["case_id"], ctx.principal.user_id, a["title"], a["due_date"], (dt.datetime.utcnow() - dt.timedelta(seconds=120)).isoformat())).fetchone()
        tid = dup["task_id"] if dup else con.execute("INSERT INTO tasks(case_id,title,due,created_by,created_at) VALUES(?,?,?,?,?)",
                                                      (c["case_id"], a["title"], a["due_date"], ctx.principal.user_id, _now())).lastrowid
    src = _receipt(ctx, ("task", tid), f"Receipt: task #{tid}", f"Created task #{tid} '{a['title']}' due {a['due_date']} on {c['case_id']}.", f"TASK-{tid}")
    return ToolResult([SourceRegistry.block(src)], False, {"case_id": c["case_id"], "task_id": tid})


def draft_correspondence(ctx: ToolContext, a: dict) -> ToolResult:
    with ops_db.session(ctx.ops_path) as con:
        c = _case(ctx, con, a["case_id"], write=True)
        dup = con.execute("SELECT draft_id FROM drafts WHERE case_id=? AND created_by=? AND body=? AND created_at >= ?",
                          (c["case_id"], ctx.principal.user_id, a["body"], (dt.datetime.utcnow() - dt.timedelta(seconds=120)).isoformat())).fetchone()
        did = dup["draft_id"] if dup else con.execute("INSERT INTO drafts(case_id,kind,body,created_by,created_at) VALUES(?,?,?,?,?)",
                                                       (c["case_id"], a["kind"], a["body"], ctx.principal.user_id, _now())).lastrowid
    src = _receipt(ctx, ("draft", did), f"Receipt: draft #{did}",
                   f"Saved draft {a['kind']} #{did} on {c['case_id']} with status DRAFT_PENDING_REVIEW; it has not been sent.", f"DRAFT-{did}")
    return ToolResult([SourceRegistry.block(src)], False, {"case_id": c["case_id"], "draft_id": did})


def build_registry() -> ToolRegistry:
    S = lambda **p: {"type": "object", "properties": p, "required": [k for k, v in p.items() if not v.pop("optional", False)], "additionalProperties": False}
    return ToolRegistry([
        ToolSpec("search_knowledge_base",
                 "Search the agency knowledge base (policies, SOPs, memos, FAQs, notices). Returns the most relevant passages the current user "
                 "is authorised to see. Use for any policy, procedure, threshold or deadline question. Results are the ONLY allowed evidence.",
                 S(query={"type": "string", "maxLength": 400, "description": "Natural-language search query"},
                   doc_type={"type": "string", "enum": DOC_TYPES, "optional": True}, agency={"type": "string", "enum": AGENCY_CODES, "optional": True},
                   top_k={"type": "integer", "minimum": 1, "maximum": 8, "optional": True}), "read", "kb:read", search_knowledge_base),
        ToolSpec("get_document", "Fetch the passages of one document by id (e.g. DOC-000123) when the user names a specific document.",
                 S(doc_id={"type": "string", "pattern": DOC_ID}, section_contains={"type": "string", "maxLength": 80, "optional": True}),
                 "read", "kb:read", get_document),
        ToolSpec("get_case", "Read one case record (status, type, dates, notes, open tasks). Claimant identifiers are never returned.",
                 S(case_id={"type": "string", "pattern": CASE_ID}), "read", "case:read", get_case),
        ToolSpec("list_my_cases", "List the open cases assigned to the current user.",
                 S(status={"type": "string", "maxLength": 60, "optional": True}), "read", "case:read", list_my_cases),
        ToolSpec("prioritize_my_work", "Rank the current user's open cases by a deterministic priority score (due date, priority class, status, "
                 "follow-up tasks) and summarise their workload. Use for 'what should I work on', workload, overdue or prioritisation questions. "
                 "Present the order exactly as returned; do not re-rank.",
                 S(top_n={"type": "integer", "minimum": 1, "maximum": 10, "optional": True}), "read", "case:read", prioritize_my_work),
        ToolSpec("add_case_note", "WRITE: append a note to a case. Only when the user explicitly asks to record a note.",
                 S(case_id={"type": "string", "pattern": CASE_ID}, note={"type": "string", "maxLength": 1000}), "write", "case:write", add_case_note),
        ToolSpec("create_followup_task", "WRITE: create a follow-up task on a case. Only when the user explicitly asks. due_date is ISO YYYY-MM-DD.",
                 S(case_id={"type": "string", "pattern": CASE_ID}, title={"type": "string", "maxLength": 200},
                   due_date={"type": "string", "pattern": r"\d{4}-\d{2}-\d{2}"}), "write", "case:write", create_followup_task),
        ToolSpec("draft_correspondence", "WRITE: save a DRAFT letter/email/notice on a case for human review. It is never sent. Plain language, no identifiers.",
                 S(case_id={"type": "string", "pattern": CASE_ID}, kind={"type": "string", "enum": ["letter", "email", "notice"]},
                   body={"type": "string", "maxLength": 3000}), "write", "case:write", draft_correspondence),
    ])
