"""Render a portable HTML dashboard from one radar snapshot."""

import json
from collections import Counter


def _topic(path):
    parts = path.split("/")
    if len(parts) > 2 and parts[0] == "FormalConjectures":
        return parts[1]
    return parts[0] if len(parts) > 1 else ""


def _view_data(snapshot):
    scan = snapshot.get("scan") or {}
    declarations = scan.get("declarations") or []
    counts = Counter(d.get("path", "") for d in declarations)
    decl_keys = ("name", "full_name", "module", "namespace", "kind", "line", "end_line",
                 "lines", "category", "ams", "formal_proof", "sorry", "path", "formal_proofs")
    decl_rows = []
    for item in declarations:
        row = {key: item[key] for key in decl_keys if key in item}
        row["topic"] = item.get("topic") or _topic(item.get("path", ""))
        decl_rows.append(row)

    files = [{"path": path, "topic": _topic(path), "count": counts[path]}
             for path in scan.get("files", [])]
    candidate_keys = ("title", "number", "url", "path", "module", "namespace", "full_name", "name",
                      "line", "end_line", "category", "ams", "topic", "status", "score", "reason",
                      "reasons", "labels", "evidence", "formal_proof", "sorry")

    def candidates(name):
        rows = []
        for item in snapshot.get(name) or []:
            row = {key: item[key] for key in candidate_keys if key in item}
            row["topic"] = row.get("topic") or _topic(row.get("path") or "")
            row["status"] = row.get("status") or "unknown"
            rows.append(row)
        return rows

    return {"issues": candidates("issues"), "solved": candidates("solved"),
            "declarations": decl_rows, "files": files, "sources": snapshot.get("sources") or {},
            "generated": snapshot.get("generated_at") or "", "stats": scan.get("stats") or {}}


def render_html(snapshot: dict) -> str:
    """Return one self-contained HTML document. All snapshot values are untrusted data."""
    payload = json.dumps(_view_data(snapshot), ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    # HTML raw-text parsing recognizes </script> even inside JSON strings.
    payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return _TEMPLATE.replace("__RADAR_DATA__", payload)


_TEMPLATE = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Conjecture radar</title><style>
:root {
  color-scheme:light;
  --ink:#152b2a;
  --muted:#536662;
  --line:#d2dbd3;
  --paper:#f6f7f2;
  --surface:#fff;
  --teal:#005c4c;
}
* {
  box-sizing:border-box;
}
body {
  margin:0;
  background:var(--paper);
  color:var(--ink);
  font:15px/1.5 "Inter",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
}
button,input,select {
  font:inherit;
  color:inherit;
}
button,a,summary {
  cursor:pointer;
}
a {
  color:var(--teal);
  text-underline-offset:3px;
}
button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible,summary:focus-visible {
  outline:3px solid #0a816d;
  outline-offset:2px;
}
.wrap {
  max-width:1250px;
  margin:auto;
  padding:0 clamp(16px,4vw,52px);
}
header {
  border-bottom:1px solid var(--line);
  background:var(--surface);
}
.header-inner {
  display:flex;
  align-items:center;
  min-height:75px;
  gap:14px;
}
.mark {
  width:26px;
  height:26px;
  background:linear-gradient(90deg,var(--teal) 45%,transparent 45%,transparent 55%,var(--teal) 55%),linear-gradient(0deg,var(--surface) 45%,transparent 45%,transparent 55%,var(--surface) 55%);
  border-radius:5px;
  transform:rotate(-6deg);
}
h1 {
  font:600 clamp(22px,3vw,32px)/1.12 "Baskervville",Georgia,serif;
  letter-spacing:-.045em;
  margin:0;
}
.headside {
  margin-left:auto;
  display:flex;
  align-items:center;
  gap:20px;
  font-size:13px;
}
main {
  padding-block:32px 56px!important;
}
.tabs {
  display:flex;
  flex-wrap:wrap;
  gap:5px;
  border-bottom:1px solid var(--line);
  margin-bottom:23px;
}
.tab {
  border:0;
  background:transparent;
  color:var(--muted);
  font-weight:600;
  letter-spacing:-.015em;
  padding:10px 13px;
  border-bottom:3px solid transparent;
}
.tab[aria-pressed=true] {
  color:var(--teal);
  border-color:var(--teal);
}
.tab span {
  font:500 12px/1.4 "IBM Plex Mono",monospace;
  padding:2px 5px;
  background:#e8ede7;
  border-radius:4px;
  margin-left:7px;
}
.tab:hover,.link-button:hover {
  text-decoration:underline;
}
.filters {
  display:grid;
  grid-template-columns:minmax(180px,2fr) repeat(4,minmax(105px,1fr));
  gap:10px;
  margin-bottom:14px;
}
label {
  display:flex;
  flex-direction:column;
  gap:5px;
  font-size:12px;
  font-weight:650;
  color:var(--muted);
}
input,select {
  width:100%;
  height:40px;
  border:1px solid #acbbb3;
  border-radius:5px;
  background:#fff;
  padding:0 10px;
  font-size:14px;
}
select:disabled {
  opacity:.55;
}
.toolbar,.pages {
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:12px;
  padding:9px 0;
  font-size:13px;
  color:var(--muted);
}
.link-button {
  background:none;
  border:0;
  padding:4px 0;
  color:var(--teal);
  font-weight:600;
}
.panel {
  background:var(--surface);
  border:1px solid var(--line);
  border-radius:8px;
  overflow:hidden;
}
.scroll {
  overflow:auto;
}
table {
  width:100%;
  border-collapse:collapse;
  text-align:left;
  table-layout:auto;
}
th {
  color:var(--muted);
  font-size:12px;
  font-weight:650;
  background:#edf1eb;
}
th,td {
  padding:10px 15px;
  border-bottom:1px solid var(--line);
  vertical-align:top;
}
tr:last-child td {
  border-bottom:0;
}
td {
  font-size:14px;
}
.primary {
  min-width:240px;
  max-width:600px;
}
.primary button {
  border:0;
  background:transparent;
  padding:0;
  text-align:left;
  font-weight:600;
  color:var(--teal);
  overflow-wrap:anywhere;
}
.primary button::before {
  content:'▸';
  display:inline-block;
  width:1em;
}
.primary button[aria-expanded=true]::before {
  content:'▾';
}
.secondary {
  display:block;
  font-size:12px;
  color:var(--muted);
  overflow-wrap:anywhere;
}
.num {
  font-family:"IBM Plex Mono",ui-monospace,monospace;
  font-variant-numeric:tabular-nums;
}
.status {
  display:inline-block;
  border-radius:4px;
  font-size:12px;
  font-weight:650;
  padding:2px 7px;
  white-space:nowrap;
  background:#edf0ef;
  color:#354441;
}
.s-clear {
  background:#ddf0e4;
  color:#215e3f;
}
.s-review {
  background:#fbefcb;
  color:#744d00;
}
.s-collision {
  background:#f8e3dd;
  color:#853e2d;
}
.s-unknown {
  background:#eaedf0;
  color:#485b66;
}
.detail td {
  background:#f5f8f3;
  padding:12px 24px 16px;
}
.detail dl {
  display:grid;
  grid-template-columns:max-content 1fr;
  gap:3px 14px;
  margin:0 0 6px;
}
.detail dt,.detail h3 {
  font-size:12px;
  font-weight:650;
  color:var(--muted);
}
.detail dd {
  margin:0;
  overflow-wrap:anywhere;
}
.detail h3 {
  margin:12px 0 2px;
}
.detail ul,.coverage-list {
  margin:0;
  padding-left:20px;
}
.detail li {
  margin:4px 0;
  overflow-wrap:anywhere;
}
.empty {
  text-align:center;
  color:var(--muted);
  padding:36px 12px;
}
.pages {
  padding:12px 16px;
  background:#fbfcf8;
  border-top:1px solid var(--line);
}
.buttons {
  display:flex;
  gap:6px;
}
.buttons button {
  background:white;
  border:1px solid #b7c4ba;
  border-radius:4px;
  padding:4px 12px;
  color:var(--teal);
}
.buttons button:disabled {
  color:#839289;
  cursor:default;
}
.coverage {
  margin-top:23px;
  padding:15px 18px;
  background:var(--surface);
  border:1px solid var(--line);
  border-radius:7px;
}
.coverage summary {
  font-weight:650;
}
.coverage summary span {
  font-size:13px;
  color:var(--muted);
  font-weight:400;
  margin-left:10px;
}
.coverage-list {
  list-style:none;
  padding:0;
}
.coverage-list li {
  border-top:1px solid var(--line);
  padding:9px 0;
}
.coverage-list li:first-child {
  margin-top:10px;
}
.coverage-list strong {
  margin-right:10px;
}
.coverage-list p {
  margin:2px 0;
  color:var(--muted);
  overflow-wrap:anywhere;
}
.sr {
  position:absolute;
  width:1px;
  height:1px;
  overflow:hidden;
  clip-path:inset(50%);
}
[hidden] {
  display:none!important;
}
@media(max-width:850px) {
  .filters {
    grid-template-columns:repeat(4,minmax(0,1fr));
  }
  .search {
    grid-column:1/-1;
  }
  .tab {
    padding:9px 7px;
  }
}
@media(max-width:600px) {
  main {
    padding-block:18px 32px!important;
  }
  .headside time {
    display:none;
  }
  .tabs {
    gap:0;
  }
  .tab {
    font-size:13px;
  }
  .tab span {
    margin-left:3px;
  }
  .filters {
    grid-template-columns:1fr 1fr;
  }
  .primary {
    min-width:180px;
  }
  th,td {
    padding:8px 10px;
  }
  .detail dl {
    display:block;
  }
  .detail dd {
    margin-bottom:5px;
  }
}
</style></head><body><header><div class="wrap header-inner"><span class="mark" aria-hidden="true"></span><h1>Conjecture radar</h1><div class="headside"><time id="timestamp"></time><a href="#coverage" id="coverage-link">Source coverage</a></div></div></header>
<main class="wrap"><noscript>Enable JavaScript to explore this snapshot.</noscript><nav class="tabs" aria-label="Datasets" id="tabs"></nav>
<section aria-label="Filter records"><div class="filters"><label class="search">Search<input id="search" type="search" placeholder="Search titles, names, paths or evidence…"></label><label>Topic<select id="topic"></select></label><label>Category<select id="category"></select></label><label>AMS<select id="ams"></select></label><label>Collision status<select id="status"></select></label></div>
<div class="toolbar"><span role="status" aria-live="polite" id="summary"></span><button class="link-button" id="reset" type="button">Clear filters</button></div></section>
<div class="panel"><div class="scroll"><table><caption id="caption" class="sr"></caption><thead id="head"></thead><tbody id="rows"></tbody></table></div><div class="pages"><span id="pagenum" class="num"></span><div class="buttons"><button type="button" id="prev">Previous</button><button type="button" id="next">Next</button></div></div></div>
<details id="coverage" class="coverage"><summary>Source coverage<span id="coverage-summary"></span></summary><ul class="coverage-list" id="coverage-list"></ul></details></main>
<script id="radar-data" type="application/json">__RADAR_DATA__</script>
<script id="radar-model">
'use strict';

const facetNames = ['topic', 'category', 'ams', 'status'];
const memo = new WeakMap();
function values(x) {
  return x == null || x === '' ? [] : (Array.isArray(x) ? x : [x]).map(String);
}
function label(r) {
  return r.title || r.full_name || r.name || r.path || 'Untitled';
}
function searchable(row) {
  if (!memo.has(row)) {
    const evidence = (row.evidence || []).flatMap(e => [e.source, e.kind, e.text, e.url]);
    const fields = [label(row), row.path, row.module, row.namespace, row.name, row.full_name, row.number, row.number ? '#' + row.number : '', row.kind, row.topic, row.category, row.ams, row.status, row.reason, row.reasons, ...evidence];
    memo.set(row, fields.flatMap(values).join(' ').toLowerCase());
  }
  return memo.get(row);
}
function filterRows(rows, query, facets) {
  const terms = query.toLowerCase().trim().split(/\\s+/).filter(Boolean);
  const active = facetNames.filter(k => facets[k]);
  if (!terms.length && !active.length) return rows;
  return rows.filter(r => active.every(k => values(r[k]).includes(facets[k])) && terms.every(t => searchable(r).includes(t)));
}
function pageOf(rows, p, size) {
  const count = Math.max(1, Math.ceil(rows.length / size));
  const index = Math.min(Math.max(0, p), count - 1);
  return {
    count,
    index,
    items: rows.slice(index * size, (index + 1) * size)
  };
}
function safeLink(value) {
  if (typeof value !== 'string') return null;
  try {
    const url = new URL(value);
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch (_) {
    return null;
  }
}
</script>
<script>
'use strict';

const data = JSON.parse(document.getElementById('radar-data').textContent);
const $ = id => document.getElementById(id);
const el = (tag, txt, cls) => {
  const n = document.createElement(tag);
  if (txt !== undefined) n.textContent = String(txt);
  if (cls) n.className = cls;
  return n;
};
const names = {
  issues: 'Issue candidates',
  solved: 'Solved candidates',
  declarations: 'Declarations',
  files: 'Files'
};
const allLabel = {
  topic: 'All topics',
  category: 'All categories',
  ams: 'All codes',
  status: 'All statuses'
};
const statusLabel = {
  clear: 'Clear',
  review: 'Review',
  collision: 'Collision',
  unknown: 'Unknown'
};
const number = n => n.toLocaleString('en-US');
function initialView() {
  if (data.issues.length) return 'issues';
  if (data.solved.some(row => row.status !== 'unknown')) return 'solved';
  if (data.declarations.length) return 'declarations';
  if (data.solved.length) return 'solved';
  return data.files.length ? 'files' : 'declarations';
}
let view = initialView();
let page = 0;
let result = [];
const pageSize = 50;
function candidate() {
  return view === 'issues' || view === 'solved';
}
function link(url, txt) {
  const href = safeLink(url);
  if (!href) return null;
  const a = el('a', txt);
  a.href = href;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}
function badge(txt) {
  const known = Object.hasOwnProperty.call(statusLabel, txt);
  return el('span', known ? statusLabel[txt] : txt, 'status ' + (known ? 's-' + txt : 's-unknown'));
}
function loc(r) {
  return r.path ? r.line ? r.path + ':' + r.line : r.path : '';
}
function editFacets() {
  for (const k of facetNames) {
    const node = $(k);
    const old = node.value;
    const unique = new Set();
    for (const r of data[view]) for (const v of values(r[k])) unique.add(v);
    node.replaceChildren(el('option', allLabel[k]));
    node.options[0].value = '';
    for (const v of Array.from(unique).sort((a, b) => a.localeCompare(b, undefined, {
      numeric: true
    }))) {
      const o = el('option', k === 'status' && Object.hasOwnProperty.call(statusLabel, v) ? statusLabel[v] : v);
      o.value = v;
      node.append(o);
    }
    node.value = unique.has(old) ? old : '';
    node.disabled = unique.size === 0;
  }
}
function doFilter() {
  const facets = {};
  for (const k of facetNames) facets[k] = $(k).value;
  result = filterRows(data[view], $('search').value, facets);
  page = 0;
  draw();
}
function detailRow(r, width, id) {
  const tr = el('tr', undefined, 'detail'),
    td = el('td'),
    dl = el('dl');
  tr.id = id;
  td.colSpan = width;
  function pair(k, v) {
    if (v !== null && v !== undefined && v !== '') {
      dl.append(el('dt', k), el('dd', v));
    }
  }
  pair('File', loc(r));
  pair('Module', r.module);
  if (r.namespace) pair('Namespace', r.namespace);
  if (r.kind) pair('Kind', r.kind);
  if (r.lines != null) pair('Declaration lines', r.lines);
  if (r.formal_proof != null) pair('formal_proof', r.formal_proof ? 'Present' : 'Absent');
  if (r.sorry != null) pair('sorry', r.sorry ? 'Present' : 'Absent');
  if (r.number != null) pair('Issue', '#' + r.number);
  if (r.score != null) pair('Score', r.score);
  if (r.reason || r.reasons) pair('Reason', values(r.reason || r.reasons).join(' · '));
  if (dl.childNodes.length) td.append(dl);
  const direct = link(r.url, 'Open source');
  if (direct) td.append(direct);
  if (candidate()) {
    td.append(el('h3', 'Evidence'));
    const entries = r.evidence || [];
    if (!entries.length) td.append(el('span', 'No evidence recorded in this snapshot.', 'secondary'));else {
      const ul = el('ul');
      for (const e of entries) {
        const li = el('li');
        const origin = [e.source, e.kind].filter(Boolean).join(' · ');
        if (origin) li.append(el('strong', origin + ' '));
        if (e.text) li.append(document.createTextNode(String(e.text) + ' '));
        const a = link(e.url, 'View source');
        if (a) li.append(a);
        ul.append(li);
      }
      td.append(ul);
    }
  }
  for (const proof of r.formal_proofs || []) {
    const a = link(proof.link, proof.conditional ? 'View conditional formal proof' : 'View formal proof');
    if (a) {
      const wrapper = el('div');
      wrapper.append(a);
      td.append(wrapper);
    }
  }
  if (view === 'files') {
    const b = el('button', 'Show declarations in this file', 'link-button');
    b.type = 'button';
    b.addEventListener('click', () => {
      for (const k of facetNames) $(k).value = '';
      $('search').value = r.path;
      changeView('declarations');
    });
    td.append(b);
  }
  tr.append(td);
  return tr;
}
function draw() {
  const t = pageOf(result, page, pageSize);
  page = t.index;
  const body = $('rows');
  body.replaceChildren();
  const columns = view === 'files' ? ['File', 'Topic', 'Declarations'] : candidate() ? ['Candidate', 'Topic', 'Collision status', 'AMS'] : ['Declaration', 'Topic', 'Category', 'AMS'];
  const header = el('tr');
  for (const name of columns) {
    const th = el('th', name);
    th.scope = 'col';
    header.append(th);
  }
  $('head').replaceChildren(header);
  $('caption').textContent = names[view];
  const frag = document.createDocumentFragment();
  for (const [i, r] of t.items.entries()) {
    const tr = el('tr'),
      td = el('td', undefined, 'primary'),
      b = el('button', label(r)),
      id = 'detail-' + i;
    b.type = 'button';
    b.setAttribute('aria-expanded', 'false');
    b.addEventListener('click', () => {
      const existing = $(id);
      if (existing) {
        existing.remove();
        b.removeAttribute('aria-controls');
        b.setAttribute('aria-expanded', 'false');
      } else {
        tr.after(detailRow(r, columns.length, id));
        b.setAttribute('aria-controls', id);
        b.setAttribute('aria-expanded', 'true');
      }
    });
    td.append(b);
    const sub = candidate() ? r.number ? '#' + r.number : loc(r) : view === 'declarations' ? loc(r) : '';
    if (sub) td.append(el('span', sub, 'secondary'));
    tr.append(td, el('td', r.topic || '—'));
    if (view === 'files') tr.append(el('td', r.count, 'num'));else {
      if (candidate()) {
        const s = el('td');
        s.append(badge(r.status || 'unknown'));
        tr.append(s);
      } else tr.append(el('td', values(r.category).join(', ') || '—'));
      tr.append(el('td', values(r.ams).join(', ') || '—', 'num'));
    }
    frag.append(tr);
  }
  if (!t.items.length) {
    const tr = el('tr'),
      td = el('td', data[view].length ? 'No records match these filters.' : 'No records in this dataset.', 'empty');
    td.colSpan = columns.length;
    tr.append(td);
    frag.append(tr);
  }
  body.append(frag);
  $('summary').textContent = number(result.length) + ' of ' + number(data[view].length) + ' records';
  if (view === 'declarations' && data.stats.sorry != null && data.stats.formal_proof != null) {
    $('summary').append(document.createTextNode(' · Across the inventory, ' + number(data.stats.sorry) +
      ' with sorry · ' + number(data.stats.formal_proof) + ' with formal proof links'));
  }
  $('pagenum').textContent = 'Page ' + number(page + 1) + ' of ' + number(t.count);
  $('prev').disabled = page === 0;
  $('next').disabled = page + 1 >= t.count;
}
function changeView(key) {
  view = key;
  for (const b of $('tabs').children) b.setAttribute('aria-pressed', String(b.dataset.view === key));
  editFacets();
  doFilter();
}
for (const k of Object.keys(names)) {
  const b = el('button', names[k], 'tab');
  b.type = 'button';
  b.dataset.view = k;
  b.append(el('span', number(data[k].length)));
  b.addEventListener('click', () => changeView(k));
  $('tabs').append(b);
}
for (const k of facetNames) $(k).addEventListener('change', doFilter);
let timer;
$('search').addEventListener('input', () => {
  clearTimeout(timer);
  timer = setTimeout(doFilter, 90);
});
$('reset').addEventListener('click', () => {
  $('search').value = '';
  for (const k of facetNames) $(k).value = '';
  doFilter();
});
$('prev').addEventListener('click', () => {
  page--;
  draw();
});
$('next').addEventListener('click', () => {
  page++;
  draw();
});
function utcTimestamp(value) {
  const millis = typeof value === 'number' ? value * 1000 : Date.parse(value);
  const date = new Date(millis);
  if (!Number.isFinite(date.getTime())) return String(value);
  return date.toISOString().slice(0, 19).replace('T', ' ') + ' UTC';
}
const sources = Object.entries(data.sources),
  complete = sources.filter(([, v]) => v.complete === true).length;
$('coverage-summary').textContent = sources.length ? complete + ' of ' + sources.length + ' complete' : 'No sources recorded';
for (const [k, v] of sources) {
  const li = el('li');
  li.append(el('strong', k), el('span', v.status || 'unknown', 'status'), el('span', v.complete === true ? ' · Complete' : ' · Incomplete', 'num'));
  if (v.count != null) li.append(el('span', ' · ' + number(v.count) + ' records'));
  if (v.fetched_at != null) li.append(el('span', ' · ' + utcTimestamp(v.fetched_at)));
  if (v.detail) li.append(el('p', v.detail));
  $('coverage-list').append(li);
}
$('coverage-link').addEventListener('click', () => {
  $('coverage').open = true;
});
if (data.generated) {
  $('timestamp').textContent = utcTimestamp(data.generated);
  $('timestamp').dateTime = data.generated;
}
changeView(view);
</script></body></html>'''
