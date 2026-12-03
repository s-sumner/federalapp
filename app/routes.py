"""HTTP routes. Every handler derives the user from the signed session cookie, never from request data."""
from __future__ import annotations

import hmac
import re
import secrets
import time

from flask import abort, jsonify, redirect, render_template, request, session, url_for

from fedai import DIRECTORY

DOC_ID = re.compile(r"DOC-[A-Z0-9]{4,10}")


def register(app, ai, hits, limit, window):
    def current_user() -> str | None:
        uid = session.get("uid")
        return uid if uid in DIRECTORY else None

    def csrf_ok() -> bool:
        tok = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        return bool(tok) and hmac.compare_digest(tok, session.get("csrf", ""))

    def need_user():
        uid = current_user()
        if not uid:
            abort(401)
        return uid

    @app.get("/")
    def index():
        uid = current_user()
        session.setdefault("csrf", secrets.token_hex(16))
        if not uid:
            people = [{"user_id": p.user_id, "name": p.display_name, "agency": p.agency} for p in DIRECTORY.values()]
            return render_template("login.html", people=people, csrf=session["csrf"])
        p = DIRECTORY[uid]
        return render_template("chat.html", me=p, csrf=session["csrf"], can_cases=p.has("case:read"), can_audit=p.has("audit:read"))

    @app.post("/login")
    def login():
        # Simulated SSO: production replaces this with PIV/CAC + OIDC/SAML; only the resulting subject id matters downstream.
        if not csrf_ok():
            abort(400)
        uid = request.form.get("user_id", "")
        if uid not in DIRECTORY:
            abort(400)
        csrf = session.get("csrf")
        session.clear()
        session.update(uid=uid, csrf=csrf or secrets.token_hex(16))
        session.permanent = True
        return redirect(url_for("index"))

    @app.post("/logout")
    def logout():
        if not csrf_ok():
            abort(400)
        session.clear()
        return redirect(url_for("index"))

    @app.get("/healthz")
    def healthz():
        return jsonify(ok=True, ready=ai.ready())

    @app.get("/api/me")
    def me():
        uid = need_user()
        p = DIRECTORY[uid]
        return jsonify(user_id=uid, name=p.display_name, agency=p.agency, roles=sorted(p.roles), status=ai.status())

    @app.post("/api/chat")
    def chat():
        uid = need_user()
        if not csrf_ok():
            abort(400)
        if not ai.ready():
            return jsonify(error="Knowledge base not built. Run `make ingest`."), 503
        now = time.time()
        q = hits[uid]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return jsonify(error="Rate limit exceeded. Please wait a moment."), 429
        q.append(now)
        body = request.get_json(silent=True) or {}
        msg = body.get("message")
        if not isinstance(msg, str):
            return jsonify(error="message must be a string"), 400
        return jsonify(ai.ask(uid, msg))

    @app.get("/api/conversation")
    def conversation():
        return jsonify(ai.history(need_user()))

    @app.post("/api/conversation/clear")
    def clear():
        uid = need_user()
        if not csrf_ok():
            abort(400)
        ai.clear_history(uid)
        return jsonify(ok=True)

    @app.get("/api/documents/<doc_id>")
    def document(doc_id):
        uid = need_user()
        if not DOC_ID.fullmatch(doc_id):
            abort(404)
        doc = ai.get_document(uid, doc_id)
        if doc is None:
            abort(404)           # same response for "missing" and "forbidden"
        return jsonify(doc)

    @app.get("/api/cases")
    def cases():
        return jsonify(ai.list_cases(need_user()))

    @app.get("/api/audit")
    def audit():
        rows = ai.audit_log(need_user())
        if rows is None:
            abort(403)
        return jsonify(rows)

    @app.errorhandler(401)
    def e401(_):
        return jsonify(error="authentication required"), 401

    @app.errorhandler(403)
    def e403(_):
        return jsonify(error="forbidden"), 403

    @app.errorhandler(404)
    def e404(_):
        return jsonify(error="not found"), 404
