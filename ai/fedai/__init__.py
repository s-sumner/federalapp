"""fedai - the AI repo. The Flask app (or any other client) talks to this package only through `FedAI`.

    from fedai import FedAI
    ai = FedAI()                       # settings from env (FEDAI_DATA_DIR, FEDAI_LLM, ...)
    result = ai.ask("alice.nguyen", "What is the micro-purchase threshold?")

Identity comes from the caller's *authenticated session* (user_id). The facade resolves it to a Principal; nothing the
model or the request body says can change it.
"""
from __future__ import annotations

from .config import Settings
from .infra import ops_db
from .security.acl import can_read_doc
from .security.identity import DIRECTORY, Principal, get_principal

__all__ = ["FedAI", "Settings", "Principal", "DIRECTORY", "get_principal"]


class FedAI:
    def __init__(self, settings: Settings | None = None, llm=None):
        self.settings = settings or Settings.from_env()
        self._llm = llm
        self._assistant = None

    @property
    def assistant(self):
        if self._assistant is None:
            from .agent.orchestrator import Assistant
            self._assistant = Assistant(self.settings, llm=self._llm)
        return self._assistant

    def ready(self) -> bool:
        return self.settings.kb_db.exists() and (self.settings.vector_dir / "manifest.json").exists()

    def principal(self, user_id: str) -> Principal | None:
        return get_principal(user_id)

    # ---- chat
    def ask(self, user_id: str, message: str, use_history: bool = True) -> dict:
        p = self._require(user_id)
        history = self.history(user_id)[-self.settings.history_turns * 2:] if use_history else []
        res = self.assistant.ask(p, message, history)
        with ops_db.session(self.settings.ops_db) as con:
            ts = __import__("datetime").datetime.utcnow().isoformat(timespec="seconds")
            from .security.pii import redact
            con.execute("INSERT INTO conversations(user_id,ts,role,content) VALUES(?,?,?,?)", (user_id, ts, "user", redact(message).text))
            con.execute("INSERT INTO conversations(user_id,ts,role,content) VALUES(?,?,?,?)", (user_id, ts, "assistant", res.answer))
        return res.public()

    def history(self, user_id: str, limit: int = 40) -> list[dict]:
        with ops_db.session(self.settings.ops_db) as con:
            rows = con.execute("SELECT role, content, ts FROM conversations WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def clear_history(self, user_id: str):
        with ops_db.session(self.settings.ops_db) as con:
            con.execute("DELETE FROM conversations WHERE user_id=?", (user_id,))

    # ---- direct reads (same ACL as the agent's tools)
    def get_document(self, user_id: str, doc_id: str) -> dict | None:
        p = self._require(user_id)
        doc = self.assistant.retriever.get_document(p, doc_id)
        with ops_db.session(self.settings.ops_db) as con:
            ops_db.audit(con, user_id, "view_document", doc_id, "OK" if doc else "DENIED_OR_MISSING")
        if not doc:
            return None
        return {k: doc[k] for k in ("doc_id", "title", "agency", "doc_type", "doc_date", "status", "case_id")} | {"body": doc["body"]}

    def list_cases(self, user_id: str, limit: int = 25) -> list[dict]:
        from .security.acl import can_read_case
        p = self._require(user_id)
        if not p.has("case:read"):
            return []
        with ops_db.session(self.settings.ops_db) as con:
            rows = [dict(r) for r in con.execute("SELECT case_id,case_type,status,priority,opened,due,agency,sens,team_group FROM cases "
                                                 "WHERE assigned_to=? AND status!='Closed' ORDER BY due LIMIT ?", (user_id, limit)).fetchall()]
        return [{k: r[k] for k in ("case_id", "case_type", "status", "priority", "opened", "due")} for r in rows if can_read_case(p, r)]

    def audit_log(self, user_id: str, limit: int = 100) -> list[dict] | None:
        p = self._require(user_id)
        if not p.has("audit:read"):
            return None
        with ops_db.session(self.settings.ops_db) as con:
            return [dict(r) for r in con.execute("SELECT ts,user_id,action,resource,outcome,detail FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

    def status(self) -> dict:
        import json
        from .infra import kb_db
        info = {"ready": self.ready(), "llm_backend": self.assistant.llm.name if self.ready() else self.settings.llm_backend,
                "faults": sorted(self.settings.faults)}
        if self.ready():
            con = kb_db.connect(self.settings.kb_db, readonly=True)
            row = con.execute("SELECT v FROM meta WHERE k='stats'").fetchone()
            info["index"] = json.loads(row["v"]) if row else {}
            info["index_version"] = self.assistant.retriever.index_version
        return info

    def _require(self, user_id: str) -> Principal:
        p = get_principal(user_id)
        if p is None:
            raise PermissionError("unknown user")
        return p
