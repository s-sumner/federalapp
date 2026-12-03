"""Flask web app: thin HTTP/session layer. No AI logic lives here; every AI/data call goes through `fedai.FedAI`.
Responsibilities: authentication session (simulated SSO), CSRF, rate limiting, security headers, JSON API, static UI."""
from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for

from fedai import DIRECTORY, FedAI

RATE_LIMIT = 20          # chat requests ...
RATE_WINDOW = 60.0       # ... per rolling minute per user


def create_app(ai: FedAI | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    key_file = Path(app.instance_path) / "secret.key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
        key_file.chmod(0o600)
    app.config.update(
        SECRET_KEY=os.environ.get("FEDAPP_SECRET", key_file.read_text()),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("FEDAPP_INSECURE_COOKIES") != "1" and os.environ.get("FLASK_DEBUG") != "1",
        MAX_CONTENT_LENGTH=64 * 1024,
        PERMANENT_SESSION_LIFETIME=3600,
    )
    ai = ai or FedAI()
    app.extensions["fedai"] = ai
    hits: dict[str, deque] = defaultdict(deque)

    from .routes import register
    register(app, ai, hits, RATE_LIMIT, RATE_WINDOW)

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    return app
