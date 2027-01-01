/* Mirror Drive Manager: the page inside the DSM window. No libraries. Text from drives and users is only ever added as text, never as HTML. */
'use strict';
(function () {
const $ = s => document.querySelector(s), main = $('#main'), layer = $('#layer'), NS = 'http://www.w3.org/2000/svg';
const S = { view: 'overview', st: null, open: new Set(), sig: '', seen: {}, ui: '', logq: '', logreads: false, wiz: null, fail: 0, prog: {} };
const COL = ['#057feb', '#14a39a', '#8a63d2', '#e08a1e', '#d0508a', '#6b8e23'];

// ---------------------------------------------------------------- small helpers
function h(tag, a, ...kids) {
  const svg = /^(svg|path|rect|circle|line|g|text|polygon|title|defs|pattern)$/.test(tag), e = svg ? document.createElementNS(NS, tag) : document.createElement(tag);
  for (const k in a || {}) {
    const v = a[k];
    if (v === false || v == null) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'style' && typeof v === 'object') Object.assign(e.style, v);
    else if (k === 'value' || k === 'checked' || k === 'selected' || k === 'disabled') { if (svg) e.setAttribute(k, v); else e[k] = v; }
    else e.setAttribute(k === 'cls' ? 'class' : k, v === true ? '' : v);
  }
  for (const c of kids.flat(9)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
}
const size = n => { n = +n || 0; for (const u of ['B', 'KB', 'MB', 'GB', 'TB']) { if (n < 1000 || u === 'TB') return (n < 10 && u !== 'B' ? n.toFixed(1) : Math.round(n * (n < 100 ? 10 : 1)) / (n < 100 ? 10 : 1)) + ' ' + u; n /= 1000; } };
const span = s => { if (s == null) return ''; s = Math.round(s); return s < 90 ? s + ' s' : s < 5400 ? Math.round(s / 60) + ' min' : s < 172800 ? (s / 3600).toFixed(1) + ' h' : (s / 86400).toFixed(1) + ' days'; };
const when = t => typeof t === 'number' ? new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : t || '';
const q = text => h('button', { cls: 'q', type: 'button', 'data-tip': text, 'aria-label': text }, '?');
const btn = (label, fn, cls, more) => h('button', Object.assign({ type: 'button', cls: 'b ' + (cls || ''), onclick: fn }, more), label);
const note = (kind, ...t) => h('div', { cls: 'note ' + kind }, h('div', {}, t));
const chip = (t, color, tip) => h('span', { cls: 'chip', 'data-tip': tip }, color ? h('i', { style: { background: color } }) : null, t);
const kv = o => h('div', { cls: 'kv' }, Object.entries(o).filter(([, v]) => v !== '' && v != null).map(([k, v]) => [h('span', {}, k), h('span', {}, v)]));
const table = (heads, rows) => h('div', { cls: 'tw' }, h('table', {}, h('thead', {}, h('tr', {}, heads.map(x => h('th', { cls: x[0] === '>' ? 'r' : '' }, x.replace(/^>/, ''))))), h('tbody', {}, rows.map(r => h('tr', {}, r.map((c, i) => h('td', { cls: heads[i][0] === '>' ? 'r' : '' }, c)))))));

const P = {
  overview: 'M1 2h14v12H1zM3 5h4v4H3zM9 5h4M9 8h4M3 12h10', storage: 'M1 2h14v12H1zM5 2v12M8 2v12M11 2v12', drive: 'M2 1h12v14H2zM8 4a3 3 0 100 6 3 3 0 000-6M4 13h8', layout: 'M1 3h14v3H1zM1 10h14v3H1zM6 3v3M10 10v3', cache: 'M9 1L3 9h4l-1 6 7-9H8z',
  wizard: 'M2 14L11 5M9 3l1-2 1 2 2 1-2 1-1 2-1-2-2-1zM13 9l1 2', speed: 'M2 13a7 7 0 1112 0M8 10l3-5', wipe: 'M2 14h12M4 11l6-8 4 3-5 6H5z', activity: 'M1 8h3l2-5 3 10 2-5h4', log: 'M2 2h12v12H2zM4 6l2 2-2 2M8 10h4', history: 'M8 2a6 6 0 11-5.5 3.6M2 2v4h4M8 5v3l2 2', about: 'M8 1a7 7 0 100 14A7 7 0 008 1M8 7v4M8 4.5v.5',
  chev: 'M2 5l6 6 6-6', power: 'M8 1v7M4 3.5a6 6 0 108 0', swap: 'M2 5h10l-3-3M14 11H4l3 3', cut: 'M3 13L12 2M4 2l9 11M3 13a2 2 0 100-.1M13 13a2 2 0 100-.1', merge: 'M2 2v4l6 4v4M14 2v4l-6 4', shield: 'M8 1l6 2v5c0 4-3 6-6 7-3-1-6-3-6-7V3z', trash: 'M2 4h12M6 4V2h4v2M4 4l1 10h6l1-10', copy: 'M5 5h9v9H5zM2 11V2h9', ssd: 'M2 3h12v10H2zM5 6h2v4H5zM9 6h2v4H9z', net: 'M8 1a7 7 0 100 14A7 7 0 008 1M1 8h14M8 1c-5 4-5 10 0 14M8 1c5 4 5 10 0 14', wand: 'M2 14L11 5M9 3l1-2 1 2 2 1-2 1-1 2-1-2-2-1z'
};
const icon = n => h('svg', { viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'aria-hidden': 'true' }, h('path', { d: P[n] || P.wizard }));
const badge = l => { const c = { normal: '', ok: '', warning: 'warn', critical: 'bad' }[l] ?? l; return h('i', { cls: c, title: { '': 'Healthy', warn: 'Needs a look', bad: 'Critical' }[c] || 'Not in use' }, { '': '✓', off: '–' }[c] ?? '!'); };
function driveIcon(d) {
  const ssd = d.kind !== 'HDD';
  if (d.net) return h('span', { cls: 'ic' }, h('svg', { viewBox: '0 0 34 34', 'aria-hidden': 'true' }, h('rect', { x: 5, y: 2, width: 24, height: 30, rx: 2, fill: 'none', stroke: '#7d8790', 'stroke-width': 2, 'stroke-dasharray': '3 2' }), h('path', { d: 'M17 8a8 8 0 100 16 8 8 0 000-16M9 16h16M17 8c-5 4-5 12 0 16M17 8c5 4 5 12 0 16', fill: 'none', stroke: '#057feb', 'stroke-width': 1.5 })), badge(d.health));
  return h('span', { cls: 'ic' }, h('svg', { viewBox: '0 0 34 34', 'aria-hidden': 'true' }, h('rect', { x: 5, y: 2, width: 24, height: 30, rx: 2, fill: '#7d8790' }), ssd ? [0, 1, 2, 3].map(i => h('rect', { x: 9 + (i % 2) * 9, y: 7 + (i >> 1) * 9, width: 7, height: 7, fill: '#fff' })) : [h('circle', { cx: 17, cy: 14, r: 8, fill: '#fff' }), h('circle', { cx: 17, cy: 14, r: 2.6, fill: '#7d8790' })], h('rect', { x: 9, y: 26, width: 12, height: 2.5, fill: '#fff' })), badge(d.health));
}
function arrayIcon(a, c) {          // little stripes with the parity blocks darker: what the RAID level looks like
  const n = Math.min(6, a.disks), w = 24 / n, par = { raid5: 1, raid6: 2 }[a.level] || 0, g = [];
  for (let i = 0; i < n; i++) for (let j = 0; j < 4; j++) {
    const isp = par && [...Array(par).keys()].some(k => (n - 1 - j % n + k + n) % n === i);
    g.push(h('rect', { x: 5 + i * w + .5, y: 6 + j * 5.7, width: w - 1, height: 4.7, rx: .8, fill: isp ? '#5b6672' : c, opacity: isp ? 1 : a.level === 'raid1' && i ? .55 : .85 }));
  }
  return h('span', { cls: 'ic' }, h('svg', { viewBox: '0 0 34 34', 'aria-hidden': 'true' }, h('circle', { cx: 17, cy: 17, r: 17, fill: '#dfe7ee' }), g), badge(a.health));
}
const cube = (cls) => h('span', { cls: 'ic' }, h('svg', { viewBox: '0 0 34 34', 'aria-hidden': 'true', fill: 'none', stroke: '#4b5661', 'stroke-width': 1.8, 'stroke-linejoin': 'round' }, h('circle', { cx: 17, cy: 17, r: 17, fill: '#dfe7ee', stroke: 'none' }), h('path', { d: 'M17 8l8 4.5v9L17 26l-8-4.5v-9zM9 12.5l8 4.5 8-4.5M17 17v9' })), badge(cls));

// ---------------------------------------------------------------- tooltips
const TIP = {
  array: 'An array joins one partition from each of several drives. Linux calls it md (multiple devices). DSM builds everything on it, but hides it.',
  spare: 'How many more drives can fail right now without losing data.', list: 'The change list (write-intent bitmap) remembers which areas changed lately. A drive that drops out and returns then catches up in minutes.',
  pv: 'Physical volume: an array handed over to LVM, the layer that pools space.', vg: 'Volume group: the pool. DSM calls it a storage pool.', lv: 'Logical volume: a slice of the pool. A DSM volume lives on one.',
  tail: 'With drives of different sizes, SHR builds a second array on the end of the larger ones: the long tail. The volume is then spread over both.',
  part: 'A drive is cut into partitions. The first two hold DSM itself and swap, on every drive. The others carry your data.', sector: 'A sector is 512 bytes. Start and end tell you exactly where a partition lies.',
  mism: 'Places where copies or parity did not agree at the last check. 0 is what you want.', stripe: 'RAM used to put full stripes together before writing. RAID 5 and 6 only.', chunk: 'How much goes to one drive before moving to the next.',
  event: 'Drives keep DSM warnings even after they have recovered.', est: 'Learned from earlier runs on this NAS where possible, otherwise typical speeds.', fp: 'The plan is tied to the exact state of the drives. If anything changes before you press the button, it is refused.'
};
const tipBox = $('#tip');
function showTip(e) {
  const t = e.target.closest && e.target.closest('[data-tip]');
  if (!t || !t.getAttribute('data-tip')) { tipBox.style.display = 'none'; return; }
  tipBox.textContent = t.getAttribute('data-tip'); tipBox.style.display = 'block';
  const r = t.getBoundingClientRect(), b = tipBox.getBoundingClientRect();
  tipBox.style.left = Math.max(6, Math.min(innerWidth - b.width - 6, r.left)) + 'px';
  tipBox.style.top = (r.bottom + b.height + 8 < innerHeight ? r.bottom + 6 : Math.max(4, r.top - b.height - 6)) + 'px';
}
document.addEventListener('mouseover', showTip); document.addEventListener('focusin', showTip); document.addEventListener('scroll', () => tipBox.style.display = 'none', true);

// ---------------------------------------------------------------- talking to the service
function token() {
  try { return window.parent.SYNO.SDS.Session.SynoToken || ''; } catch (e) { return new URLSearchParams(location.search).get('SynoToken') || ''; }
}
async function api(cmd, data) {
  const t = token(); let r;
  try {
    r = await fetch('api.cgi' + (t ? '?SynoToken=' + encodeURIComponent(t) : ''), { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-SYNO-TOKEN': t }, body: JSON.stringify(Object.assign({}, data, { cmd })) });
    r = await r.json();
  } catch (e) { r = { ok: false, code: 'net', error: 'The NAS did not answer' }; }
  if (r.ui) S.ui = r.ui;
  if (r.ok) return r.data;
  throw Object.assign(new Error(r.error || 'Unknown error'), { code: r.code, version: r.version });
}
function toast(kind, text) {
  const t = h('div', { cls: 'toast ' + kind, onclick: () => t.remove() }, text);
  $('#toasts').append(t); setTimeout(() => t.remove(), kind === 'ok' ? 6000 : 15000);
}
const guard = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast('bad', e.message); } };

// ---------------------------------------------------------------- dialogs and menus
function dialog(title, body, foot, wide, onclose) {
  const back = document.activeElement, close = () => { shade.remove(); document.removeEventListener('keydown', key); if (onclose) onclose(); if (back && back.isConnected) back.focus(); };
  const key = e => { if (e.key === 'Escape' && shade === layer.lastChild) close(); };
  const box = h('div', { cls: 'dlg' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title }, h('header', {}, h('span', {}, title), h('button', { cls: 'dots x', type: 'button', 'aria-label': 'Close', onclick: close }, '✕')), h('div', { cls: 'body' }, body), foot ? h('footer', {}, foot) : null);
  const shade = h('div', { cls: 'shade' }, box);
  layer.append(shade); document.addEventListener('keydown', key);
  const f = box.querySelector('.body input,.body select,footer .b') || box.querySelector('.x'); if (f) f.focus();
  return { close, box, body: box.querySelector('.body'), foot: box.querySelector('footer') };
}
let menuEl = null;
const closeMenu = () => { if (menuEl) { menuEl.remove(); menuEl = null; } };
document.addEventListener('mousedown', e => { if (menuEl && !menuEl.contains(e.target)) closeMenu(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenu(); });
window.addEventListener('blur', closeMenu);
const actionMenu = guard(async (ev, target, name) => {
  const at = ev.currentTarget; ev.stopPropagation(); closeMenu();
  const r = at.getBoundingClientRect();
  menuEl = h('div', { cls: 'menu', role: 'menu' }, h('div', { cls: 'g' }, 'Checking what is possible…')); layer.append(menuEl);
  const place = () => { const b = menuEl.getBoundingClientRect(); menuEl.style.left = Math.max(4, Math.min(innerWidth - b.width - 6, r.right - b.width)) + 'px'; menuEl.style.top = Math.max(4, Math.min(innerHeight - b.height - 6, r.bottom + 2)) + 'px'; };
  place(); const mine = menuEl, list = await api('actions', { target, name });
  if (menuEl !== mine) return;
  mine.replaceChildren(); let g = '';
  for (const o of list) {
    if (o.group !== g) mine.append(h('div', { cls: 'g' }, g = o.group));
    mine.append(h('button', { type: 'button', role: 'menuitem', cls: (o.reason ? 'no ' : '') + (o.danger ? 'danger' : ''), 'data-tip': (o.reason ? 'Not now: ' + o.reason + '. ' : '') + o.tip, onclick: () => { closeMenu(); o.never ? dialog(o.label, [h('p', {}, o.tip), note('warn', o.reason + '.')], [btn('Close', e => e.target.closest('.shade').remove())]) : act(o.name, target === 'system' ? {} : { [target]: name }); } }, o.label));
  }
  place(); const f = mine.querySelector('button'); if (f) f.focus();
});
const dots = (target, name, label) => h('button', { cls: 'dots', type: 'button', 'aria-label': 'Actions for ' + (label || name), 'aria-haspopup': 'menu', onclick: e => actionMenu(e, target, name) }, '•••');

// ---------------------------------------------------------------- one action: form, plan, confirm, follow
const act = guard(async (name, params) => {
  const o = await api('describe', { op: name, params }), v = Object.assign({}, params);
  for (const p of o.params) if (v[p.name] == null) v[p.name] = p.type === 'multi' ? [] : p.default != null ? p.default : p.choices && p.choices.length ? p.choices[0][0] : p.type === 'bool' ? false : '';
  let plan = null, timer = 0, seq = 0;
  const area = h('div', {}), go = btn('Go', null, o.danger ? 'red' : 'go', { disabled: true }), left = h('span', { cls: 'grow' });
  let typed = '', ticked = false; const ask = h('div', { cls: 'ask' });
  const field = p => {
    const set = x => { v[p.name] = x; clearTimeout(timer); timer = setTimeout(refresh, p.type === 'text' || p.type === 'number' || p.type === 'password' ? 600 : 30); };
    const id = 'f_' + p.name, L = h('label', { for: id }, p.label, p.tip ? q(p.tip) : null);
    if (p.type === 'bool') return [L, h('div', {}, h('input', { type: 'checkbox', id, checked: v[p.name] === true, onchange: e => set(e.target.checked) }))];
    if (p.type === 'multi') return [L, h('div', {}, p.choices.length ? p.choices.map(c => h('label', { style: { display: 'flex' } }, h('input', { type: 'checkbox', onchange: e => set(e.target.checked ? v[p.name].concat(c[0]) : v[p.name].filter(x => x !== c[0])) }), c[1])) : h('span', { cls: 'soft' }, 'None available'))];
    if (p.type === 'choice') return [L, p.choices.length ? h('select', { id, onchange: e => set(e.target.value) }, p.choices.map(c => h('option', { value: c[0], selected: String(c[0]) === String(v[p.name]) }, c[1]))) : h('span', { cls: 'soft' }, 'None available')];
    return [L, h('input', { type: p.type === 'number' ? 'number' : p.type === 'password' ? 'password' : 'text', autocomplete: p.type === 'password' ? 'new-password' : 'off', placeholder: p.optional ? 'optional' : '', id, value: v[p.name], oninput: e => set(e.target.value) })];
  };
  const arm = () => { go.disabled = !plan || plan.blocked.length > 0 || (plan.confirm === 'type' && typed !== plan.word) || (plan.confirm === 'yes' && !ticked); };
  async function refresh() {
    const n = ++seq; go.disabled = true;
    let p; try { p = await api('plan', { op: name, params: v }); } catch (e) { p = null; area.replaceChildren(note('bad', e.message)); }
    if (n !== seq || !p) return;
    plan = p; typed = ''; ticked = false; area.replaceChildren(); ask.replaceChildren();
    p.blocked.forEach(b => area.append(note('bad', h('b', {}, "This can't be done now. "), b + '.')));
    if (!p.blocked.length) p.warnings.forEach(w => area.append(note('warn', w)));
    if (p.facts.length) area.append(h('ul', { style: { margin: '2px 0 8px', paddingLeft: '18px' } }, p.facts.map(f => h('li', {}, f))));
    if (p.steps.length && !p.blocked.length) area.append(h('h2', {}, 'What will happen', q(TIP.fp)), h('ol', { cls: 'steps' }, p.steps.map(s => h('li', {}, s.desc || 'Step', h('code', {}, s.show)))));
    if (!p.blocked.length) {
      if (p.undo) area.append(h('p', { cls: 'soft', style: { margin: '6px 0' } }, 'To undo: ' + p.undo));
      if (p.confirm === 'type') ask.append(note(o.danger ? 'bad' : 'warn', h('label', {}, 'To go ahead, type ', h('b', { cls: 'mono' }, p.word), ' ', h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'Confirmation word', style: { width: '260px', marginLeft: '6px' }, oninput: e => { typed = e.target.value.trim(); arm(); } }))));
      if (p.confirm === 'yes') ask.append(h('label', { style: { display: 'flex', gap: '6px' } }, h('input', { type: 'checkbox', onchange: e => { ticked = e.target.checked; arm(); } }), 'I have read this and want to go ahead'));
    }
    left.replaceChildren(...(p.blocked.length ? [] : ['Takes ', h('b', {}, p.time), ' ', q((p.basis ? 'Based on: ' + p.basis + '. ' : '') + TIP.est)]));
    arm();
  }
  const d = dialog(o.label, [h('p', { cls: 'soft', style: { marginTop: 0 } }, o.tip), o.params.length ? h('div', { cls: 'f' }, o.params.map(field)) : null, area], [left, btn('Cancel', () => d.close()), go]);
  d.foot.before(ask); go.textContent = o.danger ? o.label : 'Start';
  go.addEventListener('click', async () => {
    go.disabled = true;
    try { const j = await api('run', { op: name, params: v, fingerprint: plan.fingerprint, confirm: plan.confirm === 'type' ? typed : true }); d.close(); S.seen[j.id] = 'running'; follow(j.id); poll(); }
    catch (e) { area.prepend(note('bad', e.message)); d.body.scrollTop = 0; arm(); }
  });
  await refresh();
});
function bars(rows, max) {
  max = max || Math.max(...rows.map(r => r[1]), 1);
  return h('div', { cls: 'cmp' }, rows.map(r => [h('b', {}, r[0]), h('div', { cls: 'meter' }, h('i', { style: { width: 100 * r[1] / max + '%', background: r[3] } })), h('span', {}, r[2])]));
}
function result(j) {
  const r = j.result || {}, o = [];
  if (r.kind === 'ab') return [h('h2', {}, r.what), h('p', { cls: 'soft' }, r.test + ', ' + r.unit), bars([['A', r.a, String(r.a)], ['B', r.b, String(r.b), '#14a39a']]), note(r.clear ? 'ok' : 'info', r.verdict), h('p', { cls: 'soft' }, 'Runs A: ' + r.runs_a.join(', ') + '. Runs B: ' + r.runs_b.join(', ') + '. The old setting is back.')];
  if (r.kind === 'volume') return [kvSpeed(r)];
  if (r.kind === 'drive') return [h('p', {}, 'Speed from the start to the end of the drive, MB/s. A slow fall is normal: the inner tracks are shorter.'), bars(r.seq.map(x => [x.at + '%', x.mbs, x.mbs + ' MB/s'])), h('p', {}, 'Small random reads: ' + r.iops + ' per second, ' + r.ms + ' ms on average, slowest 1% above ' + r.ms99 + ' ms.')];
  if ('bad_ranges' in r) {
    o.push(note(r.unreadable ? 'warn' : 'ok', r.unreadable ? size(r.unreadable) + ' could not be read; those places are zero in the copy.' : 'Every byte was read.', r.verified ? ' The copy was read back and matches.' : ''), kv({ From: r.source, To: r.target, Size: size(r.bytes), 'SHA-256': h('code', { style: { overflowWrap: 'anywhere' } }, r.sha256) }));
    if (r.bad_ranges.length) o.push(h('h2', {}, 'Unreadable places'), table(['>Starts at byte', '>Bytes'], r.bad_ranges.slice(0, 100).map(b => [b.offset.toLocaleString('en'), b.bytes.toLocaleString('en')])));
    return o;
  }
  const k = Object.entries(r).filter(([, x]) => typeof x !== 'object');
  if (k.length) o.push(kv(Object.fromEntries(k.map(([a, b]) => [a.replace(/_/g, ' '), String(b)]))));
  return o;
}
function jobBody(j) {
  const run = j.state === 'running';
  return [
    j.state === 'done' ? note(j.warnings.length ? 'warn' : 'ok', h('b', {}, 'Finished. '), 'Took ' + span(j.end - j.start) + '. ' + (j.after || '')) : j.state === 'failed' ? note('bad', h('b', {}, 'Failed. '), j.error) : run ? null : note('warn', j.text),
    j.warnings.map(w => note('warn', w)),
    run ? h('div', { style: { margin: '2px 0 10px' } }, h('div', { style: { display: 'flex', justifyContent: 'space-between' } }, h('span', {}, j.text), h('span', { cls: 'soft' }, j.pct + '%' + (j.left ? ', about ' + span(j.left) + ' left' : ''))), h('div', { cls: 'meter go', role: 'progressbar', 'aria-valuenow': j.pct, 'aria-valuemin': 0, 'aria-valuemax': 100 }, h('i', { style: { width: j.pct + '%' } }))) : null,
    result(j), h('details', { open: run || j.state === 'failed' }, h('summary', {}, 'Steps and commands'), h('ol', { cls: 'steps' }, j.steps.map(s => h('li', { cls: s.state }, s.desc || 'Step', h('code', {}, s.show), s.out && s.out.trim() ? h('code', {}, '→ ' + s.out.trim().slice(0, 600)) : null))))];
}
function follow(id) {
  let live = true, last = '';
  const stop = btn('Stop', guard(async () => { const r = await api('stop', { id }); toast('warn', r.note || 'Stopping'); })), d = dialog('Working…', 'Starting…', [h('span', { cls: 'grow soft' }), stop, btn('Close', () => d.close())], false, () => { live = false; });
  (async function tick() {
    while (live) {
      let j; try { j = await api('job', { id }); } catch (e) { if (e.code !== 'net' && e.code !== 'busy') { d.body.replaceChildren(note('bad', e.message)); return; } await new Promise(r => setTimeout(r, 3000)); continue; }
      const sig = JSON.stringify([j.state, j.step, j.pct, j.text, j.warnings]);
      if (sig !== last) { last = sig; d.body.replaceChildren(...[jobBody(j)].flat(9).filter(Boolean)); d.box.querySelector('header span').textContent = j.title; }
      if (j.state !== 'running') { stop.remove(); S.seen[id] = j.state; d.foot.querySelector('.grow').textContent = ''; poll(); return; }
      d.foot.querySelector('.grow').textContent = 'You can close this; it goes on in the background.';
      await new Promise(r => setTimeout(r, 1000));
    }
  })();
}

// ---------------------------------------------------------------- the map: drives, spans, pool, volumes
const dataArrays = () => S.st.arrays.filter(a => a.role !== 'system');
const color = n => { const i = dataArrays().findIndex(a => a.name === n); return i < 0 ? '#a9b4be' : COL[i % COL.length]; };
function map() {
  const st = S.st, ds = st.disks, W = Math.max(700, main.clientWidth - 62), H = 196, top = 22, tall = 140, max = Math.max(...ds.map(d => d.bytes), 1);
  const dw = Math.min(74, (W * .5 - 10) / Math.max(1, ds.length) - 22), gap = 22, g = [], back = [], x0 = 6, spot = {};
  ds.forEach((d, i) => {
    const x = x0 + i * (dw + gap), H1 = Math.max(46, tall * d.bytes / max), y0 = top + tall - H1, ps = d.parts.filter(p => !p.use.includes('container')), small = ps.filter(p => p.sectors * 512 < d.bytes * .06).length, room = H1 - small * 7;
    const big = ps.filter(p => p.sectors * 512 >= d.bytes * .06).reduce((s, p) => s + p.sectors, 0) || 1, freeB = Math.max(0, d.bytes / 512 - ps.reduce((s, p) => s + p.sectors, 0)), whole = big + (freeB * 512 > d.bytes * .04 ? freeB : 0);
    let y = y0;
    g.push(h('text', { x: x + dw / 2, y: 12, 'text-anchor': 'middle' }, d.bay.replace('Drive ', 'Drive ')), h('rect', { x, y: y0, width: dw, height: H1, rx: 3, fill: d.mark ? '#eef8ee' : '#fff', stroke: '#b9c4ce' }));
    ps.forEach(p => {
      const hh = p.sectors * 512 < d.bytes * .06 ? 7 : Math.max(9, room * p.sectors / whole), c = p.md ? color(p.md) : p.use ? '#a9b4be' : 'none', bad = p.md && !p.state.includes('in_sync');
      g.push(h('rect', { x: x + 1, y: y + .5, width: dw - 2, height: hh - 1, rx: 1.5, fill: c === 'none' ? '#f1f4f7' : c, opacity: bad ? .35 : hh < 8 ? .8 : .9, stroke: bad ? '#e64040' : 'none', 'data-tip': `${p.dev}: ${size(p.sectors * 512)}${p.md ? ', member of ' + p.md + (p.use ? ' (' + p.use + ')' : '') : p.use ? ', ' + p.use : ', not in use'}${p.name ? ', name "' + p.name + '"' : ''}` }));
      if (hh > 15 && dw > 40) g.push(h('text', { x: x + dw / 2, y: y + hh / 2 + 4, 'text-anchor': 'middle', style: 'pointer-events:none;fill:' + (c === 'none' ? '#7b8691' : '#fff') }, p.md || (p.use ? 'other' : 'free')));
      if (p.md) (spot[p.md] = spot[p.md] || []).push({ x, y, hh, i });
      y += hh;
    });
    if (d.mark) g.push(h('text', { cls: 's', x: x + dw / 2, y: y0 + H1 / 2 + 3, 'text-anchor': 'middle', style: 'fill:#009e05' }, 'zero-filled'));
    else if (!ps.length) g.push(h('text', { cls: 's', x: x + dw / 2, y: y0 + H1 / 2 + 3, 'text-anchor': 'middle' }, 'blank'));
    g.push(h('text', { cls: 's', x: x + dw / 2, y: top + tall + 13, 'text-anchor': 'middle' }, size(d.bytes)), h('text', { cls: 's', x: x + dw / 2, y: top + tall + 25, 'text-anchor': 'middle' }, d.temp ? d.temp + ' °C' : ''));
  });
  const xa = Math.max(W * .54, x0 + ds.length * (dw + gap) + 26), aw = Math.min(200, (W - xa) * .42), xv = xa + aw + 44, vw = W - xv - 6, ar = dataArrays(), ah = Math.min(48, (tall + 12) / Math.max(1, ar.length) - 8), pos = {};
  ar.forEach((a, i) => {
    const c = color(a.name), s = (spot[a.name] || []).sort((p, r) => p.i - r.i), y = top + i * (ah + 10);
    for (let k = 1; k < s.length; k++) back.push(h('polygon', { points: `${s[k - 1].x + dw},${s[k - 1].y} ${s[k].x},${s[k].y} ${s[k].x},${s[k].y + s[k].hh} ${s[k - 1].x + dw},${s[k - 1].y + s[k - 1].hh}`, fill: c, opacity: .22 }));
    const l = s[s.length - 1]; if (l) back.push(h('polygon', { points: `${l.x + dw},${l.y} ${xa},${y} ${xa},${y + ah} ${l.x + dw},${l.y + l.hh}`, fill: c, opacity: .1 }));
    pos[a.name] = y;
    g.push(h('rect', { cls: 'hit', x: xa, y, width: aw, height: ah, rx: 4, fill: '#fff', stroke: c, 'stroke-width': 1.5, onclick: () => go('storage'), 'data-tip': `${a.name}: ${a.level_text} on ${a.disks} drives, ${size(a.bytes)}. ${a.can_lose ? a.can_lose + ' more may fail without loss.' : 'No protection right now.'}` }), h('rect', { x: xa, y, width: 5, height: ah, rx: 2, fill: c }),
      h('text', { x: xa + 14, y: y + Math.min(17, ah / 2 + 4), style: 'font-weight:bold;pointer-events:none' }, `${a.name}  ${a.level_text}`));
    if (ah > 34) g.push(h('text', { cls: 's', x: xa + 14, y: y + 32, style: 'pointer-events:none' + (a.can_lose ? '' : ';fill:#e64040') }, a.progress ? `${a.progress.action} ${a.progress.pct}%` : `${size(a.bytes)}, ${a.can_lose ? 'any ' + a.can_lose + ' may fail' : 'no protection'}`));
  });
  if (!ar.length) g.push(h('text', { cls: 's', x: xa, y: top + 20 }, 'No data arrays'));
  let y = top; const vs = st.volumes.filter(v => !v.reserved);
  st.lvm.vgs.forEach(vg => {
    const mine = vs.filter(v => v.vg === vg.vg_name), hh = 18 + Math.max(1, mine.length) * 42;
    ar.filter(a => a.vg === vg.vg_name).forEach(a => back.push(h('path', { d: `M${xa + aw} ${pos[a.name] + ah / 2}C${xa + aw + 24} ${pos[a.name] + ah / 2} ${xv - 24} ${y + hh / 2} ${xv} ${y + hh / 2}`, fill: 'none', stroke: color(a.name), 'stroke-width': 2, opacity: .6 })));
    g.push(h('rect', { x: xv, y, width: vw, height: hh, rx: 4, fill: '#f4f6fa', stroke: '#c6d0da' }), h('text', { cls: 's', x: xv + 8, y: y + 13 }, `Pool ${vg.vg_name}, ${size(vg.vg_free)} unallocated`));
    mine.forEach((v, i) => {
      const yy = y + 20 + i * 42; let x = xv + 8; const w = vw - 16, tot = v.segments.reduce((s, z) => s + z.bytes, 0) || 1;
      g.push(h('text', { x: xv + 8, y: yy + 9, style: 'font-weight:bold' }, v.mount || v.name), h('text', { cls: 's', x: xv + vw - 8, y: yy + 9, 'text-anchor': 'end' }, v.mount ? `${size(v.used)} of ${size(v.size || v.bytes)}` : 'not mounted'));
      v.segments.forEach(z => { const ww = w * z.bytes / tot; g.push(h('rect', { x, y: yy + 14, width: Math.max(1, ww - 1), height: 12, rx: 1.5, fill: color(z.pv), opacity: .85, 'data-tip': `${size(z.bytes)} of ${v.mount || v.name} lies on ${z.pv}` })); x += ww; });
    });
    y += hh + 8;
  });
  return h('svg', { cls: 'map', viewBox: `0 0 ${W} ${Math.max(H, y)}`, height: Math.max(H, y), role: 'img', 'aria-label': 'How drives, arrays, pools and volumes fit together' }, back, g);
}

// ---------------------------------------------------------------- views
const V = {};
function banner() {
  const st = S.st, o = [];
  if (st.lab) o.push(note('info', h('b', {}, 'Lab mode. '), 'Only virtual drives are shown and changed.'));
  if (st.restart) o.push(note('warn', h('b', {}, 'Restart needed. '), st.restart + '.'));
  if (S.ui && S.ui !== '?' && st.version !== S.ui) o.push(note('warn', h('b', {}, 'Finish the update. '), `The package is version ${S.ui}, the service still ${st.version}. Run the enable step again: `, h('code', {}, ENABLE)));
  if (st.station.on) o.push(note('bad', h('b', {}, 'The wipe station is on. '), `Every new drive put into this NAS is wiped, until ${when(st.station.until)}.`, Object.entries(st.station.waiting).map(([s, t]) => [' ', h('b', {}, `${s} in ${t} s. `), btn('Keep this one', guard(async () => { await api('station', { on: true, skip: s, confirm: 'WIPE EVERY NEW DRIVE' }); poll(); }), 's')]), ' ', btn('Switch off', guard(async () => { await api('station', { on: false }); toast('ok', 'The wipe station is off'); poll(); }), 's')));
  return o;
}
function jobLine(j) {
  const run = j.state === 'running';
  return h('div', { cls: 'row click', tabindex: 0, onclick: () => follow(j.id), onkeydown: e => { if (e.key === 'Enter') follow(j.id); } }, h('span', { cls: { done: 'ok', failed: 'bad', running: 'blue' }[j.state] || 'warn', style: { width: '84px' } }, { done: 'Finished', failed: 'Failed', running: 'Running', stopped: 'Stopped', interrupted: 'Interrupted' }[j.state]),
    h('div', { cls: 't' }, h('b', {}, j.title), ' ', h('span', { cls: 'soft' }, j.target), h('div', { cls: 'ell ' + (j.error ? 'bad' : 'soft') }, j.error || (run ? j.text : (j.when || when(j.start)) + ', ' + span(j.end - j.start) + (j.user ? ', ' + j.user : '')))),
    run ? h('div', { cls: 'm' }, h('div', { cls: 'meter go' }, h('i', { style: { width: j.pct + '%' } })), h('span', { cls: 'soft' }, j.pct + '%' + (j.left ? ', ' + span(j.left) + ' left' : ''))) : null,
    ['interrupted', 'stopped', 'failed'].includes(j.state) && j.mark && /zerofill|clone/.test(j.op) ? btn('Continue', e => { e.stopPropagation(); act(j.op, Object.assign({}, j.params, { resume: j.mark })); }, 's', { 'data-tip': 'Goes on from ' + size(j.mark) }) : null);
}
V.overview = () => {
  const st = S.st, bad = [...st.arrays.filter(a => a.health !== 'normal').map(a => [a.health, `${a.name} is missing a drive${a.can_lose ? '' : ' and has no protection left'}`]), ...st.disks.filter(d => d.health !== 'normal').map(d => ['warning', `${d.bay}: ${d.health_why}`]), ...st.volumes.filter(v => v.ro).map(v => ['critical', v.mount + ' is read-only'])];
  const worst = bad.some(b => b[0] === 'critical') ? 'bad' : bad.length ? 'warn' : 'ok', busy = st.arrays.filter(a => a.progress), jobs = st.jobs.filter(j => j.state === 'running');
  return [banner(), h('div', { cls: 'box' }, h('div', { cls: 'in', style: { display: 'flex', gap: '14px', alignItems: 'center' } },
    h('svg', { viewBox: '0 0 34 34', width: 34, height: 34, style: 'flex:none' }, h('circle', { cx: 17, cy: 17, r: 17, fill: { ok: '#18b41a', warn: '#f0a020', bad: '#e64040' }[worst] }), h('path', { d: worst === 'ok' ? 'M9 17l6 6 11-11' : 'M17 8v11M17 24v1', fill: 'none', stroke: '#fff', 'stroke-width': 3.4, 'stroke-linecap': 'round' })),
    h('div', { style: { flex: 1 } }, h('div', { style: { fontSize: '16px', fontWeight: 'bold' } }, { ok: 'Healthy', warn: 'Needs a look', bad: 'Act now' }[worst]), bad.length ? bad.map(b => h('div', { cls: b[0] === 'critical' ? 'bad' : 'warn' }, b[1])) : h('div', { cls: 'soft' }, 'All arrays are complete and no drive reports a problem.')),
    h('div', { cls: 'soft', style: { textAlign: 'right', fontSize: '12px' } }, st.system.model, h('br'), st.system.dsm))),
  h('div', { cls: 'box' }, h('div', { cls: 'in' }, h('h2', {}, 'How it fits together', q('Left: your drives, cut into partitions. Same colour = same array. Middle: the arrays. Right: the pool and the volumes, coloured by the array each part lies on.')), map())),
  busy.length || jobs.length ? h('div', { cls: 'box' }, jobs.map(jobLine), busy.map(a => h('div', { cls: 'row' }, h('span', { cls: 'blue', style: { width: '84px' } }, a.progress.waiting ? 'Waiting' : 'Syncing'), h('div', { cls: 't' }, h('b', {}, a.name), ' ', a.progress.action), h('div', { cls: 'm' }, h('div', { cls: 'meter go' }, h('i', { style: { width: a.progress.pct + '%' } })), h('span', { cls: 'soft' }, `${a.progress.pct}%, ${size(a.progress.speed)}/s${a.progress.left ? ', ' + span(a.progress.left) + ' left' : ''}`))))) : null];
};
const flip = (id, e) => { if (e) e.stopPropagation(); S.open.has(id) ? S.open.delete(id) : S.open.add(id); draw(); };
const chev = id => h('button', { cls: 'chev' + (S.open.has(id) ? ' up' : ''), type: 'button', 'aria-label': 'Details', 'aria-expanded': String(S.open.has(id)), onclick: e => flip(id, e) }, icon('chev'));
const protect = a => a.role === 'system' ? 'DSM keeps a copy on every drive' : a.can_lose ? `${a.can_lose} more drive${a.can_lose > 1 ? 's' : ''} may fail` : a.level === 'raid0' || a.level === 'linear' ? 'No protection by design' : 'No protection left';
function arrayRow(a) {
  const c = color(a.name), id = 'a:' + a.name, st = S.st;
  return [h('div', { cls: 'row click', onclick: () => flip(id), style: { paddingLeft: '26px' } }, arrayIcon(a, c), h('div', { cls: 't' }, h('b', {}, a.name), ' ', h('span', { cls: 'soft' }, `${a.level_text} on ${a.disks} drives`), h('div', { cls: a.health === 'normal' ? 'ok' : a.health === 'critical' ? 'bad' : 'warn' }, a.progress ? `${a.progress.action} ${a.progress.pct}%` : a.health === 'normal' ? 'Healthy' : 'Drive missing')),
    h('div', { cls: 'm' }, size(a.bytes), h('div', { cls: a.can_lose || a.role === 'system' ? 'soft' : 'bad' }, protect(a))), a.role === 'system' ? h('span', { style: { width: '30px' } }) : dots('array', a.name), chev(id)),
  S.open.has(id) ? h('div', { cls: 'pane' }, h('div', { cls: 'cols' }, h('div', { style: { flex: '2 1 380px' } }, table(['Drive', 'Partition', 'Role', 'State', '>Errors'], a.members.map(m => { const d = st.disks.find(x => x.name === m.disk); return [d ? d.bay : m.disk, h('code', {}, m.dev), m.slot == null ? 'spare' : 'slot ' + m.slot, h('span', { cls: m.state.includes('faulty') ? 'bad' : m.state.includes('in_sync') ? 'ok' : 'warn' }, m.state.replace('in_sync', 'in sync') || 'rebuilding'), m.errors]; }))),
    h('div', {}, kv({ 'Change list': h('span', {}, a.bitmap ? 'on ' : 'off ', q(TIP.list)), 'Mismatches': h('span', { cls: a.mismatches ? 'warn' : '' }, a.mismatches + ' ', q(TIP.mism)), 'Per drive': size(a.component), Chunk: a.chunk ? h('span', {}, size(a.chunk) + ' ', q(TIP.chunk)) : '', 'Stripe cache': a.stripe_cache ? h('span', {}, a.stripe_cache + ' pages ', q(TIP.stripe)) : '', 'Read-ahead': a.read_ahead + ' KB', Format: a.metadata, Pool: a.vg ? a.vg + (a.pv_empty ? ' (holds no data)' : '') : 'none' })))) : null];
}
function volRow(v) {
  const id = 'v:' + v.dev, key = v.vg + '/' + v.name, pct = v.mount ? 100 * v.used / (v.used + v.free || 1) : 0;
  return [h('div', { cls: 'row click', style: { paddingLeft: '26px' }, onclick: () => flip(id) }, cube(v.ro ? 'critical' : v.mount ? 'ok' : 'off'), h('div', { cls: 't' }, h('b', {}, v.mount || v.name), ' ', h('span', { cls: 'soft' }, v.fs + (v.cache ? ', with SSD cache' : '')), h('div', { cls: v.ro ? 'bad' : v.mount ? 'ok' : 'soft' }, v.ro ? 'Read-only' : v.mount ? 'Healthy' : 'Not mounted')),
    h('div', { cls: 'm' }, v.mount ? [h('div', { cls: 'meter', style: { marginBottom: '4px' } }, h('i', { style: { width: pct + '%', background: pct > 90 ? 'var(--bad)' : '' } })), h('span', { cls: 'blue' }, size(v.used)), h('span', { cls: 'soft' }, ' | ' + size(v.free) + ' free')] : size(v.bytes)), dots('volume', key, v.mount), chev(id)),
  S.open.has(id) ? h('div', { cls: 'pane' }, h('h2', {}, 'Where it lies', q(TIP.tail)), table(['Array', '>From', '>Length'], v.segments.map(s => [chip(s.pv, color(s.pv)), size(s.start), size(s.bytes)]))) : null];
}
V.storage = () => {
  const st = S.st, used = new Set();
  const pools = st.lvm.vgs.map(g => { const ar = st.arrays.filter(a => a.vg === g.vg_name); ar.forEach(a => used.add(a.name)); return h('div', { cls: 'box' }, h('div', { cls: 'row' }, h('div', { cls: 't' }, h('b', {}, 'Pool ' + g.vg_name), ' ', q(TIP.vg)), h('div', { cls: 'm' }, h('span', { cls: 'blue' }, size(g.vg_size - g.vg_free) + ' allocated'), h('span', { cls: 'soft' }, ' | ' + size(g.vg_free) + ' free'))), ar.map(arrayRow), st.volumes.filter(v => v.vg === g.vg_name && !v.reserved).map(volRow)); });
  const rest = st.arrays.filter(a => !used.has(a.name)), data = rest.filter(a => a.role !== 'system'), sys = rest.filter(a => a.role === 'system');
  return [banner(), h('div', { cls: 'bar' }, btn('New array', () => act('array.create', {})), btn('Rebuild speed', () => act('system.sync_speed', {})), btn('More ▾', e => actionMenu(e, 'system', '')), h('span', { cls: 'grow' }), h('span', { cls: 'soft' }, 'Arrays ', q(TIP.array))), pools, data.length ? h('div', { cls: 'box' }, data.map(arrayRow)) : null, sys.length ? h('div', { cls: 'box' }, sys.map(arrayRow)) : null];
};
const askNote = serial => {
  const t = h('textarea', { 'aria-label': 'Note', placeholder: 'For example: new from the shop, arrived Friday' }), list = (S.st.notes[serial] || []);
  const d = dialog('Notes for ' + serial, [list.map((n, i) => h('div', { style: { display: 'flex', gap: '8px' } }, h('span', { cls: 'soft' }, n.t.slice(0, 16)), h('span', { style: { flex: 1 } }, n.text), btn('Remove', guard(async () => { await api('note', { serial, delete: i }); d.close(); S.sig = ''; await poll(); askNote(serial); }), 's'))), t],
    [btn('Close', () => d.close()), btn('Add note', guard(async () => { await api('note', { serial, text: t.value }); d.close(); S.sig = ''; toast('ok', 'Note saved'); poll(); }), 'go')]); t.focus();
};
const smart = guard(async d => {
  const g = dialog('Health of ' + d.bay, 'Asking the drive…', [btn('Quick self-test', () => act('disk.smart_short', { disk: d.serial })), btn('Full self-test', () => act('disk.smart_long', { disk: d.serial })), h('span', { cls: 'grow' }), btn('Close', () => g.close())], true);
  let r; try { r = await api('smart', { disk: d.serial }); } catch (e) { g.body.replaceChildren(note('bad', e.message)); return; }
  const good = /PASSED|OK/.test(r.health), attn = r.attrs.filter(a => a.level !== 'ok');
  g.body.replaceChildren(note(!good ? (r.health === 'unknown' ? 'warn' : 'bad') : attn.some(a => a.level === 'bad') ? 'bad' : attn.length ? 'warn' : 'ok', h('b', {}, good ? 'The drive says it is fine. ' : r.health === 'unknown' ? 'The drive gives no overall verdict. ' : 'The drive says: ' + r.health + '. '), attn.length ? 'Look at: ' + attn.map(a => a.name).join(', ') + '. ' : 'No worrying values. ', r.errors ? r.errors + ' errors in its own log. ' : '', r.testing != null ? `Self-test running, ${r.testing}% left.` : ''),
    r.attrs.length ? table(['>ID', 'What', '>Now', '>Worst', '>Limit', 'Raw value'], r.attrs.map(a => [a.id, h('span', { cls: a.level === 'ok' ? '' : a.level }, a.name + ' ', q(a.tip)), a.value, a.worst, a.limit, h('span', { cls: a.level === 'ok' ? '' : a.level }, a.raw)])) : kv(Object.fromEntries(r.info)),
    h('h2', {}, 'Self-tests'), r.tests.length ? table(['Test', 'Result', '>At hour'], r.tests.slice(0, 8).map(t => [t.kind, h('span', { cls: /without error/.test(t.result) ? 'ok' : /progress|Abort|Interrupt/.test(t.result) ? '' : 'bad' }, t.result), t.hours])) : h('p', { cls: 'soft' }, 'None yet.'), h('details', {}, h('summary', {}, 'Full smartctl output'), h('pre', { cls: 'mono' }, r.raw)));
});
V.drives = () => [banner(), h('div', { cls: 'bar' }, btn('Look for drives', () => act('disk.rescan', {})), btn('Connect a network drive', () => act('net.connect', {})), btn('Restart, copy and wipe: use ••• on a drive', null, '', { disabled: true, style: { background: 'none' } })),
  h('div', { cls: 'box' }, S.st.disks.map(d => {
    const id = 'd:' + d.serial, ns = S.st.notes[d.serial] || [];
    return [h('div', { cls: 'row click', onclick: () => flip(id) }, driveIcon(d), h('div', { cls: 't' }, h('b', {}, d.bay), h('span', { cls: 'soft' }, ` - ${d.model} (${d.kind})`), h('div', {}, h('span', { cls: d.health === 'normal' ? 'ok' : 'warn' }, d.health === 'normal' ? 'Healthy' : 'Look at this'), h('span', { cls: 'soft' }, `  ${d.serial}`), ns.length ? h('span', { cls: 'soft', 'data-tip': ns.map(n => n.t.slice(0, 10) + ' ' + n.text).join(' | ') }, '  ✎ ' + ns[ns.length - 1].text.slice(0, 40)) : null)),
      h('div', { cls: 'm' }, size(d.bytes), d.temp ? h('span', { cls: d.temp > 50 ? 'bad' : 'soft' }, `  ${d.temp} °C`) : null, h('div', {}, d.busy.length ? d.busy.map(b => chip(b, /^md/.test(b) ? color(b) : null)) : chip(d.role))), btn('Health', e => { e.stopPropagation(); smart(d); }, 's', { disabled: d.lab || !!d.net }), dots('disk', d.serial, d.bay), chev(id)),
    S.open.has(id) ? h('div', { cls: 'pane' }, d.health_why ? note('warn', d.health_why + '.') : null, d.mark ? note('ok', d.mark) : null, h('div', { cls: 'cols' }, h('div', { style: { flex: '2 1 420px' } }, partTable(d)), h('div', {}, kv({ Device: h('code', {}, '/dev/' + d.name), Serial: d.serial, Firmware: d.firmware, 'Partition table': d.table, 'Command queue': d.queue_depth || '', TRIM: d.trim ? 'yes' : 'no' }), h('div', { style: { marginTop: '6px' } }, btn(ns.length ? 'Notes (' + ns.length + ')' : 'Add a note', () => askNote(d.serial), 's'))))) : null];
  }))];
const partTable = d => d.parts.length ? table(['Partition', '>Size', '>Start', '>End', 'Used for'], d.parts.map(p => [h('code', {}, p.dev), size(p.sectors * 512), p.start.toLocaleString('en'), p.end.toLocaleString('en'), p.md ? chip(p.md + ' ' + (p.use || ''), color(p.md)) : p.use.includes('container') ? h('span', { cls: 'soft', 'data-tip': 'The old MBR table allows only four partitions. An extended partition is a box for more of them.' }, 'extended') : p.use || (p.name ? `"${p.name}"` : 'free')])) : h('p', { cls: 'soft' }, 'No partitions.');
V.layout = () => {
  const l = S.st.lvm;
  return [banner(), h('h2', {}, 'Partitions', q(TIP.part), h('span', { cls: 'soft' }, 'in sectors of 512 bytes'), q(TIP.sector)), h('div', { cls: 'cols' }, S.st.disks.map(d => h('div', { style: { flex: '1 1 440px' } }, h('div', {}, h('b', {}, d.bay), h('span', { cls: 'soft' }, ` ${d.serial}, ${size(d.bytes)}, ${d.table === 'none' ? 'no table' : d.table}`)), partTable(d)))),
    h('div', { cls: 'cols' }, h('div', {}, h('h2', {}, 'Physical volumes', q(TIP.pv)), table(['PV', 'Pool', '>Size', '>Free'], l.pvs.map(p => [chip(p.pv_name.replace('/dev/', ''), color(p.pv_name.replace('/dev/', ''))), p.vg_name, size(p.pv_size), size(p.pv_free)]))), h('div', {}, h('h2', {}, 'Volume groups', q(TIP.vg)), table(['VG', '>Size', '>Free', '>PVs', '>LVs'], l.vgs.map(g => [g.vg_name, size(g.vg_size), size(g.vg_free), g.pv_count, g.lv_count])))),
    h('h2', {}, 'Logical volumes', q(TIP.lv)), table(['LV', 'Pool', '>Size', 'Mounted on', 'Lies on'], l.lvs.map(v => { const m = S.st.volumes.find(x => x.name === v.lv_name && x.vg === v.vg_name) || {}; return [v.lv_name, v.vg_name, size(v.lv_size), m.mount || (m.reserved ? 'kept by DSM' : '-'), v.segments.map(s => chip(`${s.pv}: ${size(s.bytes)}`, color(s.pv)))]; }))];
};
V.cache = () => {
  const cs = S.st.caches;
  return [banner(), h('div', { cls: 'bar' }, btn('Use free SSD space as a folder', () => act('ssd.space', {})), btn('Remove an SSD folder', () => act('ssd.space_remove', {})), btn('Split the SSDs: step by step', () => { S.wiz = { name: 'ssd' }; go('wizards'); })),
    cs.length ? cs.map(c => { const s = c.stats, r = s.reads ? 100 * (s.read_hits || 0) / s.reads : 0, w = s.writes ? 100 * (s.write_hits || 0) / s.writes : 0, dirty = c.total_blocks ? 100 * (c.dirty_blocks || 0) / c.total_blocks : 0;
      return h('div', { cls: 'box' }, h('div', { cls: 'row' }, cube('ok'), h('div', { cls: 't' }, h('b', {}, c.name), h('div', { cls: 'soft' }, `${c.ssd} in front of ${c.disk}`)), h('div', { cls: 'm' }, c.mode.replace(/_/g, ' ').toLowerCase()), dots('cache', c.name)), h('div', { cls: 'pane' }, h('div', { cls: 'cols' }, h('div', {}, h('h2', {}, 'Answered by the SSDs', q('Share of requests that did not need the hard disks, since the cache was started. A cache needs days to warm up.')), bars([['R', r, r.toFixed(1) + '% reads'], ['W', w, w.toFixed(1) + '% writes', '#14a39a']], 100), h('p', { cls: 'soft' }, `Filled ${c.cache_percent || 0}%. Not yet on the hard disks: ${dirty.toFixed(1)}%.`)), c.tunables ? h('div', {}, h('h2', {}, 'Settings'), kv(c.tunables)) : null))); })
      : h('div', { cls: 'box' }, h('div', { cls: 'in' }, h('b', {}, 'No SSD cache. '), 'Storage Manager creates one from two SSDs. A read-write cache should have two SSDs in a mirror and a UPS: it holds data that is not on the hard disks yet.'))];
};
V.wizards = () => {
  if (S.wiz) return wizardView();
  const o = h('div', { cls: 'tiles' }, h('span', { cls: 'soft' }, 'Loading…'));
  api('wizards').then(l => o.replaceChildren(...l.map(w => h('button', { cls: 'tile', type: 'button', onclick: () => { S.wiz = { name: w.name }; draw(true); } }, icon(w.icon), h('span', {}, h('b', {}, w.title), h('span', { cls: 'soft' }, w.text)))))).catch(e => o.replaceChildren(note('bad', e.message)));
  return [banner(), o];
};
function wizardView() {
  const o = h('div', {}, S.wizHtml || h('span', { cls: 'soft' }, 'Looking at your NAS…')), w = S.wiz;
  api('wizard', w).then(r => { if (S.wiz !== w) return; w.pick = r.pick;
    S.wizHtml = [h('div', { cls: 'bar' }, h('h1', {}, r.title), r.choices.length ? h('select', { 'aria-label': 'For', onchange: e => { S.wiz = { name: w.name, pick: e.target.value }; draw(true); } }, r.choices.map(c => h('option', { value: c[0], selected: c[0] === r.pick }, c[1]))) : null), h('p', { cls: 'soft', style: { margin: '0 0 8px', maxWidth: '760px' } }, r.text),
      h('div', { cls: 'box' }, h('div', { cls: 'in' }, h('ol', { cls: 'steps' }, r.steps.map(s => h('li', { cls: s.done ? 'done' : s.next ? 'next' : '', style: { paddingBottom: '9px' } }, h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center' } }, h('div', { style: { flex: 1 } }, h('b', {}, s.title), h('div', { cls: 'soft' }, s.text), s.why && !s.done ? h('div', { cls: 'warn' }, s.why + '.') : null), s.op && !s.done ? btn(s.next ? 'Do this' : 'Open', () => act(s.op, s.params), s.next ? 'go' : '') : null)))))), h('p', { cls: 'soft' }, 'You can leave at any time, even restart the NAS. The steps are worked out from what is really there.')]; o.replaceChildren(...S.wizHtml); }).catch(e => o.replaceChildren(note('bad', e.message)));
  return [banner(), h('div', { cls: 'bar' }, btn('‹ All wizards', () => { S.wiz = null; S.wizHtml = null; draw(true); }, 's')), o];
}
const kvSpeed = r => h('div', {}, h('div', { cls: 'cmp', style: { gridTemplateColumns: '210px 1fr' } }, Object.entries(r.results).map(([k, v]) => [h('span', {}, { seqwrite: 'Large file write', seqread: 'Large file read', syncwrite: 'Small safe writes', randread: 'Small random reads', mixed: 'Office mix' }[k] || k), h('b', {}, v.toLocaleString('en') + (/^seq/.test(k) ? ' MB/s' : ' per second'))])));
V.speed = () => {
  const vols = S.st.volumes.filter(v => v.mount && !v.reserved), o = h('div', {}, h('span', { cls: 'soft' }, 'Loading…'));
  api('speed').then(l => {
    const dr = {}; l.filter(r => r.kind === 'drive').forEach(r => { dr[r.serial] = dr[r.serial] || r; });
    const D = Object.values(dr), M = Math.max(1, ...D.flatMap(r => r.seq.map(x => x.mbs))), rest = l.filter(r => r.kind !== 'drive');
    o.replaceChildren(...[D.length ? [h('h2', {}, 'Drives side by side', q('Latest test of each drive. An array is as fast as its slowest member.')), table(['Drive', 'Start to end of the drive', '>Average', '>Random reads', 'Tested'], D.map(r => [h('span', {}, r.bay + ' ', h('span', { cls: 'soft' }, r.serial)), h('svg', { width: 130, height: 22 }, r.seq.map((x, i) => h('rect', { x: i * 26, y: 22 - 20 * x.mbs / M, width: 22, height: 20 * x.mbs / M, fill: '#057feb', opacity: .8, 'data-tip': `${x.at}%: ${x.mbs} MB/s` }))), Math.round(r.seq.reduce((s, x) => s + x.mbs, 0) / r.seq.length) + ' MB/s', r.iops + '/s', r.t]))] : null,
      rest.length ? [h('h2', {}, 'Volumes'), h('div', { cls: 'box' }, rest.slice(0, 30).map(r => h('div', { cls: 'row' }, h('div', { cls: 'soft', style: { width: '130px' } }, r.t, h('br'), r.volume), h('div', { cls: 't' }, r.kind === 'ab' ? [h('b', {}, r.what), h('div', {}, r.test + ': ', h('span', { cls: r.clear ? 'ok' : 'soft' }, r.verdict))] : kvSpeed(r)), r.kind === 'ab' ? h('div', { cls: 'm' }, bars([['A', r.a, `${r.a}`], ['B', r.b, `${r.b}`, '#14a39a']])) : null)))] : null, l.length ? null : h('p', { cls: 'soft' }, 'No results yet. Tests are safe: they use a temporary file, or only read.')].flat(9).filter(Boolean));
  }).catch(e => o.replaceChildren(note('bad', e.message)));
  return [banner(), h('div', { cls: 'bar' }, vols.map(v => [btn('Test ' + v.mount, () => act('volume.speed', { volume: v.vg + '/' + v.name }), 'go'), btn('Compare A and B on ' + v.mount, () => act('volume.ab', { volume: v.vg + '/' + v.name }))]), h('select', { 'aria-label': 'Test one drive', onchange: e => { const s = e.target.value; e.target.value = ''; if (s) act('disk.speed', { disk: s }); } }, h('option', { value: '' }, 'Test one drive…'), S.st.disks.map(d => h('option', { value: d.serial }, d.bay + ', ' + d.model)))), o];
};
V.wipe = () => {
  const st = S.st, free = st.disks.filter(d => !d.busy.length);
  return [banner(), h('h2', {}, 'Drives that can be wiped', q('Only drives that no array, volume or mount uses. To wipe another one, take it out first, or use the wizard "Retire a drive safely".')), h('div', { cls: 'box' }, free.length ? free.map(d => h('div', { cls: 'row' }, driveIcon(d), h('div', { cls: 't' }, h('b', {}, d.bay), h('span', { cls: 'soft' }, ` - ${d.model}, ${d.serial}`), st.jobs.some(j => j.state === 'running' && j.target === d.serial) ? h('div', { cls: 'blue' }, 'Busy, see Activity') : h('div', { cls: d.mark ? 'ok ell' : 'soft' }, d.mark || (d.parts.length ? 'Has old partitions' : 'Blank'))), h('div', { cls: 'm' }, size(d.bytes)), d.trim ? btn('TRIM', () => act('disk.trim', { disk: d.serial }), 's') : null, btn('Zero-fill', () => act('disk.zerofill', { disk: d.serial }), 's'), d.lab ? null : btn('Secure erase', () => act('disk.secure_erase', { disk: d.serial }), 's'))) : h('div', { cls: 'in soft' }, 'Every drive in this NAS is in use.')),
    h('h2', {}, 'Copy a drive bit for bit', q('An exact image, for insurance or forensics. Bad spots are retried, skipped and listed. The source is only read.')), h('div', { cls: 'bar' }, st.disks.map(d => btn(d.bay, () => act('disk.clone', { disk: d.serial }), '', { 'data-tip': d.model + ', ' + d.serial }))),
    h('h2', {}, 'Wipe station', q('Turns this NAS into a wiping machine: every drive you put in from now on is wiped and marked by itself.')), h('div', { cls: 'box' }, h('div', { cls: 'in', style: { display: 'flex', gap: '12px', alignItems: 'center' } }, h('div', { style: { flex: 1 } }, st.station.on ? 'On until ' + when(st.station.until) + '.' : 'Off. Drives that are in the NAS now, drives of its own arrays and drives that are already zero-filled are never touched. Each new drive waits 60 seconds, so you can still stop it.'), st.station.on ? btn('Switch off', guard(async () => { await api('station', { on: false }); poll(); })) : btn('Switch on…', stationDlg, 'red')))];
};
function stationDlg() {
  const w = h('input', { type: 'text', 'aria-label': 'Confirmation', autocomplete: 'off' }), hh = h('select', { id: 'sh' }, [1, 4, 8, 24, 72].map(x => h('option', { value: x, selected: x === 8 }, x + ' hours')));
  const d = dialog('Switch on the wipe station', [note('bad', 'Every drive put into this NAS while this is on loses all its data, without another question.'), h('div', { cls: 'f' }, h('label', { for: 'sh' }, 'Switch off by itself after'), hh, h('label', {}, 'Type ', h('b', { cls: 'mono' }, 'WIPE EVERY NEW DRIVE')), w)], [btn('Cancel', () => d.close()), btn('Switch on', guard(async () => { await api('station', { on: true, hours: +hh.value, confirm: w.value.trim() }); d.close(); toast('warn', 'The wipe station is on'); poll(); }), 'red')]);
}
V.activity = () => { const o = h('div', { cls: 'box' }, h('div', { cls: 'in soft' }, 'Loading…')); api('jobs').then(l => o.replaceChildren(...(l.length ? l.map(jobLine) : [h('div', { cls: 'in soft' }, 'Nothing has been done yet.')]))).catch(e => o.replaceChildren(note('bad', e.message))); return [banner(), o]; };
V.log = () => {
  const o = h('div', { cls: 'log', tabindex: 0, 'aria-label': 'Commands' });
  const load = guard(async () => { const r = await api('log', { find: S.logq, reads: S.logreads, n: 400 }), l = S.logreads ? r.reads : r.changes;
    o.replaceChildren(...(l.length ? l.map(x => h('div', {}, h('div', { cls: 'l' }, h('span', { cls: 'soft' }, x.t), h('span', { cls: 'soft', 'data-tip': x.user ? 'By ' + x.user : null }, x.job || '-'), h('code', { cls: x.rc ? 'bad' : '' }, x.cmd), h('span', {}, h('span', { cls: x.rc ? 'bad' : 'ok' }, x.rc ? 'code ' + x.rc : 'ok'), ' ', h('button', { cls: 'dots', type: 'button', 'aria-label': 'Copy command', 'data-tip': 'Copy', onclick: () => copy(x.cmd) }, h('svg', { viewBox: '0 0 16 16', width: 12, height: 12, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4 }, h('path', { d: P.copy }))))), x.out && x.out.trim() ? h('pre', { cls: 'mono' }, x.out.trim().slice(0, 1500)) : null)) : [h('div', { style: { padding: '10px' }, cls: 'soft' }, 'Nothing found.')])); });
  load(); let t;
  return [h('div', { cls: 'bar' }, h('h1', {}, 'Commands run on this NAS'), q('Everything this app ran, ready to repeat in a terminal (as root) or to look up. Red means the command reported an error.'), h('span', { cls: 'grow' }), h('select', { 'aria-label': 'Which commands', onchange: e => { S.logreads = e.target.value === 'r'; load(); } }, h('option', { value: 'c', selected: !S.logreads }, 'Changes'), h('option', { value: 'r', selected: S.logreads }, 'Reading only')), h('input', { type: 'text', placeholder: 'Find…', 'aria-label': 'Find', value: S.logq, oninput: e => { S.logq = e.target.value; clearTimeout(t); t = setTimeout(load, 300); } }), btn('Refresh', load)), o];
};
function copy(text) {
  const t = h('textarea', { style: { position: 'fixed', opacity: 0 } }); t.value = text; document.body.append(t); t.select();
  const ok = document.execCommand('copy'); t.remove(); toast(ok ? 'ok' : 'bad', ok ? 'Copied' : 'The browser did not allow copying');
}
V.history = () => {
  const o = h('div', { cls: 'box' }, h('div', { cls: 'in soft' }, 'Loading…'));
  const load = () => api('drives').then(r => o.replaceChildren(...(r.drives.length ? r.drives.map(d => { const id = 'h:' + d.serial, ns = r.notes[d.serial] || []; const body = h('div', { cls: 'pane', style: { display: S.open.has(id) ? '' : 'none' } }, ns.map(n => h('div', {}, h('span', { cls: 'soft' }, `${n.t} ${n.user}: `), n.text)), table(['When', 'What', 'By'], d.events.slice().reverse().map(e => [e.t, e.what, e.user || '']))); const tog = e => { e.stopPropagation(); S.open.has(id) ? S.open.delete(id) : S.open.add(id); body.style.display = S.open.has(id) ? '' : 'none'; };
    return [h('div', { cls: 'row click', tabindex: 0, onclick: tog, onkeydown: e => { if (e.key === 'Enter' && e.target === e.currentTarget) tog(e); } }, h('div', { cls: 't' }, h('b', {}, d.serial), h('span', { cls: 'soft' }, ` ${d.model || ''} ${d.bytes ? size(d.bytes) : ''}`), h('div', { cls: d.here ? 'ok' : 'soft' }, d.here ? 'In ' + d.bay : 'Not here since ' + d.last)), h('div', { cls: 'm' }, h('div', { cls: 'soft' }, 'First seen ' + d.first.slice(0, 10)), h('div', { cls: 'ell' }, ns.length ? '✎ ' + ns[ns.length - 1].text : d.mark ? 'Zero-filled' : '')), btn('Note', e => { e.stopPropagation(); askNote(d.serial); }, 's')), body]; }).flat() : [h('div', { cls: 'in soft' }, 'No drives yet.')]))).catch(e => o.replaceChildren(note('bad', e.message)));
  load(); return [h('div', { cls: 'bar' }, h('h1', {}, 'Every drive this NAS has seen'), q('Kept by serial number, also after the drive has left: when it came and went, which bay, what was done to it.')), o];
};
const ENABLE = 'sudo sh @ENABLE@';
V.about = () => { const s = S.st.system; return [banner(), h('div', { cls: 'cols' }, h('div', { cls: 'box' }, h('div', { cls: 'in' }, h('h2', {}, 'Mirror Drive Manager ' + S.st.version), kv({ Package: S.ui, NAS: s.model, System: s.dsm, Kernel: s.kernel, Memory: size(s.mem) }), h('p', {}, 'Free software under the GPL, version 3. Not made or endorsed by Synology. Have a backup before you change arrays: no tool replaces one.'), h('p', { cls: 'soft' }, 'In a terminal: ', h('code', {}, 'sudo synoctl-md status')))),
  h('div', { cls: 'box' }, h('div', { cls: 'in' }, h('h2', {}, 'What this NAS can not do', q('Linux can do more than DSM ships. If you need these, look at TrueNAS or plain Linux.')), (() => { const u = h('div', { cls: 'soft' }, '…'); Promise.all(['array', 'volume', 'cache', 'system'].map(t => api('never', { target: t }))).then(l => u.replaceChildren(...l.flat().map(x => h('p', { style: { margin: '0 0 6px' } }, h('b', {}, x.label + ' '), q(x.tip), h('br'), x.reason + '.')))).catch(e => u.replaceChildren(e.message)); return u; })())))]; };

function setup(v) {
  $('#nav').replaceChildren();
  main.replaceChildren(h('div', { cls: 'box', style: { maxWidth: '760px', margin: '10px auto' } }, h('div', { cls: 'in' }, h('h2', { style: { fontSize: '16px' } }, 'One step to finish: enable the service'), h('p', {}, 'DSM does not let packages from outside Synology work with drives. So you switch that on yourself, once, as an administrator. Until then this app can not see or change anything.'), ENABLE.includes('scheduled_task') ? h('p', {}, 'The installation wizard offers to do this for you. If you said yes, wait a minute. Otherwise:') : null,
    h('ol', {}, ['Open Control Panel, Task Scheduler.', 'Create, Triggered Task, User-defined script. User: root. Event: Boot-up. Take the tick off "Enabled", so that it never runs by itself.', ['On the tab Task Settings, paste this as the script: ', h('code', {}, ENABLE.replace('sudo ', '')), ' ', btn('Copy', () => copy(ENABLE.replace('sudo ', '')), 's')], 'Save, select the task and choose Run.'].map(x => h('li', { style: { marginBottom: '5px' } }, x))),
    h('p', { cls: 'soft' }, 'With SSH: ', h('code', {}, ENABLE)), h('p', { cls: 'soft' }, 'This page goes on by itself when the service answers. Version ' + (v || '?')))));
}

// ---------------------------------------------------------------- frame
const NAV = [['overview', 'Overview'], ['storage', 'Storage'], ['drives', 'HDD/SSD', 'drive'], ['layout', 'Partitions & LVM'], ['cache', 'SSD Cache'], ['wizards', 'Wizards', 'wizard'], ['speed', 'Performance'], ['wipe', 'Wipe & Copy'], ['activity', 'Activity'], ['log', 'Log'], ['history', 'Drive History'], ['about', 'About']];
const LIVE = new Set(['overview', 'storage', 'drives', 'layout', 'cache', 'wipe']);
function nav() {
  const n = S.st.jobs.filter(j => j.state === 'running').length, had = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.v;
  $('#nav').replaceChildren(...NAV.map(([k, t, i]) => h('button', { type: 'button', 'data-v': k, cls: S.view === k ? 'on' : '', 'aria-current': S.view === k ? 'page' : null, onclick: () => { S.wiz = k === 'wizards' ? null : S.wiz; go(k); }, title: t }, icon(i || k), h('span', {}, t), k === 'activity' && n ? h('span', { cls: 'n' }, n) : null)), h('div', { cls: 'ver' }, 'Version ' + S.st.version));
  if (had) { const b = document.querySelector(`#nav [data-v=${had}]`); if (b) b.focus(); }
}
function go(v) { S.view = v; S.wizHtml = null; main.scrollTop = 0; draw(true); }
function draw() {
  if (!S.st) return;
  const top = main.scrollTop; nav(); main.replaceChildren(...[V[S.view]()].flat(9).filter(Boolean)); main.scrollTop = top;
}
let polling = false;
async function poll() {
  if (polling) return; polling = true;
  try {
    const st = await api('state'), first = !S.st; S.st = st; S.fail = 0;
    let ended = false;
    for (const j of st.jobs) { if (S.seen[j.id] === 'running' && j.state !== 'running') { ended = true; toast(j.state === 'done' ? (j.warnings.length ? 'warn' : 'ok') : 'bad', `${j.title}: ${j.state === 'done' ? 'finished' + (j.warnings.length ? ', with a warning' : '') : j.error || j.state}`); } S.seen[j.id] = j.state; }
    const sig = JSON.stringify(st, (k, v) => ['t', 'uptime', 'load', 'mem_free'].includes(k) ? 0 : ['used', 'free'].includes(k) && typeof v === 'number' ? Math.round(v / 5e7) : v), changed = sig !== S.sig; S.sig = sig;
    const typing = main.contains(document.activeElement) && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
    if (first || (changed && !typing && (LIVE.has(S.view) || (S.view === 'wizards' && S.wiz) || (ended && ['activity', 'speed'].includes(S.view))))) draw(); else if (changed) nav();
  } catch (e) {
    if (e.code === 'off') { S.st = null; S.sig = ''; setup(e.version); }
    else if (++S.fail === 1 && S.st) toast('bad', e.message);
    else if (!S.st) main.replaceChildren(note('bad', e.message));
  } finally { polling = false; }
}
let rs; window.addEventListener('resize', () => { clearTimeout(rs); rs = setTimeout(() => { if (S.st && S.view === 'overview') draw(); }, 150); });
main.append(h('p', { cls: 'soft' }, 'Loading…'));
poll(); setInterval(() => { if (!document.hidden) poll(); }, 4000);
window.MDM = { go, act, S };
})();
