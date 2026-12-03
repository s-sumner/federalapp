# `app/static/`
| File | Purpose |
|---|---|
| `style.css` | Layout/theme. |
| `app.js` | Vanilla JS: sends chat messages (`/api/chat`, with `X-CSRF-Token`), renders answers, numbered citations (click opens `/api/documents/<id>` in a modal), cost/tool/PII notes, side panels (status, my cases, audit log). **All server text is inserted with `textContent`**, never `innerHTML`. |
