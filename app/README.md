# `app/` — Flask web app (HTTP layer only)

No AI, retrieval or business logic lives here. Every data/AI operation goes through **one object**: `fedai.FedAI`
(`ai/fedai/__init__.py`). This keeps the web tier replaceable and the AI repo independently deployable/testable.

| File | Role | Talks to |
|---|---|---|
| `__init__.py` | `create_app()`: config (signed cookies: `HttpOnly`, `SameSite=Lax`, `Secure` unless local), 64 KB body cap, security headers on every response (CSP `default-src 'self'`, `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `no-store` on `/api`), builds a `FedAI` and registers routes | `routes.py`, `fedai.FedAI` |
| `routes.py` | All endpoints. Derives the user **only** from the session; CSRF-checks every state-changing request; per-user sliding-window rate limit (20 chats/min); maps missing *and* forbidden documents to the same 404 | `fedai.FedAI` (`ask`, `get_document`, `list_cases`, `audit_log`, `history`, `status`) |
| `templates/` | Jinja pages (login, chat) — see `templates/README.md` | `static/` |
| `static/` | CSS + vanilla JS — see `static/README.md` | `/api/*` |

## Endpoints

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /` | — | login (persona picker) or chat UI |
| `POST /login`, `POST /logout` | CSRF | simulated SSO session (production: PIV/CAC + OIDC/SAML; only the subject id matters downstream) |
| `POST /api/chat` | session + CSRF | `{message}` → answer, numbered citations, tools used, cost, PII-redaction notes |
| `GET /api/documents/<DOC-id>` | session | full redacted document **iff** ACL allows, else 404 |
| `GET /api/cases` | session | the user's own open cases (role + team checked) |
| `GET /api/audit` | `audit:read` only | latest audit rows (ids only, never content) |
| `GET /api/conversation`, `POST /api/conversation/clear` | session (+CSRF) | stored history (PII-redacted) |
| `GET /healthz`, `GET /api/me` | — / session | liveness; identity + index/backend status |

## Scaling & protection notes
* **Stateless**: sessions are signed cookies; run N replicas behind a load balancer. Rate limiting is in-process here — move it to a shared store/WAF when replicated.
* **Never trusts the client for identity or authorisation**; the browser can only submit text. Authorisation decisions happen in `fedai` (see `ai/fedai/security/README.md`).
* The UI renders every server string with `textContent`; CSP forbids inline script/style, so model or document text cannot inject markup.
* Secret key: `FEDAPP_SECRET` env var or an auto-generated file in `instance/` (git-ignored, mode 600). Set `FEDAPP_INSECURE_COOKIES=1` only for local http (the Makefile does).
* Run: `make app` (dev server). Production: gunicorn behind TLS.
