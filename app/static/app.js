// Vanilla UI. All server text is inserted with textContent (no innerHTML) so model/document text can never inject markup.
const root = document.querySelector('.layout');
const csrf = root.dataset.csrf;
const log = document.getElementById('log');
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, ...(opts.headers || {}) } });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
function bubble(role, text) { const b = el('div', 'msg ' + role, text); log.appendChild(b); b.scrollIntoView(); return b; }

async function openDoc(id) {
  try {
    const d = await api('/api/documents/' + encodeURIComponent(id));
    document.getElementById('mtitle').textContent = `${d.title} (${d.doc_id})`;
    document.getElementById('mbody').textContent = d.body;
  } catch (e) { document.getElementById('mtitle').textContent = 'Unavailable'; document.getElementById('mbody').textContent = 'Not found or not permitted.'; }
  document.getElementById('modal').hidden = false;
}
document.getElementById('close').onclick = () => (document.getElementById('modal').hidden = true);

function render(r) {
  const b = bubble('bot', r.answer);
  (r.warnings || []).forEach(w => b.appendChild(el('div', 'warn', '⚠ ' + w)));
  if (r.citations && r.citations.length) {
    const ol = el('ol', 'cites');
    r.citations.forEach(c => {
      const li = el('li'); li.value = c.n;
      const label = `${c.title}${c.section && !c.title.includes(c.section) ? ' — ' + c.section : ''}`;
      if (c.doc_id) { const a = el('a', null, label); a.onclick = () => openDoc(c.doc_id); li.appendChild(a); }
      else li.appendChild(el('span', null, label));
      ol.appendChild(li);
    });
    b.appendChild(ol);
  }
  const bits = [];
  if (r.cache_hit) bits.push(`cache hit (${r.cache_hit})`);
  if (r.tools_called && r.tools_called.length) bits.push('tools: ' + r.tools_called.join(', '));
  bits.push(`$${(r.cost_usd || 0).toFixed(4)} · ${r.llm_calls || 0} LLM call(s)`);
  if (r.pii && r.pii.input && Object.keys(r.pii.input).length) bits.push('input PII redacted: ' + Object.keys(r.pii.input).join(', '));
  b.appendChild(el('div', 'meta', bits.join(' · ')));
}

document.getElementById('form').onsubmit = async (ev) => {
  ev.preventDefault();
  const ta = document.getElementById('msg'); const msg = ta.value.trim(); if (!msg) return;
  bubble('user', msg); ta.value = '';
  const wait = bubble('bot', '…');
  try { const r = await api('/api/chat', { method: 'POST', body: JSON.stringify({ message: msg }) }); wait.remove(); render(r); }
  catch (e) { wait.textContent = 'Error: ' + e.message; }
};
document.getElementById('clear').onclick = async () => { await api('/api/conversation/clear', { method: 'POST' }); log.replaceChildren(); };

async function side() {
  const s = document.getElementById('status');
  try {
    const me = await api('/api/me');
    s.appendChild(el('div', null, `LLM backend: ${me.status.llm_backend}`));
    if (me.status.index) s.appendChild(el('div', null, `Index: ${me.status.index.docs} docs / ${me.status.index.chunks} chunks`));
    if (me.status.faults && me.status.faults.length) s.appendChild(el('div', 'warn', 'FAULTS ACTIVE: ' + me.status.faults.join(',')));
  } catch (e) {}
  if (root.dataset.cases === '1') {
    s.appendChild(el('h4', null, 'My open cases'));
    const t = el('table'); (await api('/api/cases')).forEach(c => {
      const tr = el('tr'); [c.case_id, c.status, c.due].forEach(x => tr.appendChild(el('td', null, x))); t.appendChild(tr); });
    s.appendChild(t);
  }
  if (root.dataset.audit === '1') {
    s.appendChild(el('h4', null, 'Audit log (latest)'));
    const t = el('table'); (await api('/api/audit')).slice(0, 15).forEach(a => {
      const tr = el('tr'); [a.user_id, a.action, a.outcome].forEach(x => tr.appendChild(el('td', null, x))); t.appendChild(tr); });
    s.appendChild(t);
  }
  (await api('/api/conversation')).forEach(m => bubble(m.role === 'user' ? 'user' : 'bot', m.content));
}
side();
