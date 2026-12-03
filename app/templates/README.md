# `app/templates/`
| File | Purpose |
|---|---|
| `base.html` | Page shell (header, CSS link). No inline scripts/styles (CSP). |
| `login.html` | Simulated-SSO persona picker; each button is a CSRF-protected POST to `/login`. |
| `chat.html` | Chat UI shell; passes `csrf`, and whether the user may see cases/audit, via `data-*` attributes read by `static/app.js`. Server decides what panels exist; the API re-checks permissions anyway. |
Rendered by `app/routes.py` (`index`). Jinja auto-escapes all variables.
