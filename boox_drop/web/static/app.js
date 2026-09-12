'use strict';

const $ = id => document.getElementById(id);
const CARDS = ['waitCard', 'dropCard', 'planCard', 'progressCard', 'reportCard'];
const showOnly = id => {
  CARDS.forEach(c => $(c).classList.toggle('hidden', c !== id));
  $('libraryCard').classList.toggle('hidden', id !== 'dropCard');  // the library sits under the drop zone
  if (id === 'dropCard' && libStale) loadLibrary();
};

function fmt(n) {
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
}
function fmtDur(s) {
  s = Math.round(s);
  if (s < 60) return `${s} s`;
  return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const loc = (folder, name) => (folder ? '/' + folder : '') + '/' + name;
const host = url => (url || '').replace(/^https?:\/\//, '');

function receipt(rows) {
  return '<dl class="receipt">' + rows.map(([k, v, cls]) =>
    `<div><dt>${k}</dt><span class="lead"></span><dd class="${cls || ''}">${v}</dd></div>`).join('') + '</dl>';
}
function section(title, count, inner) {
  return count ? `<details><summary>${title} <span class="n">· ${count}</span></summary>${inner}</details>` : '';
}
function grouped(items, right) {
  let html = '', last = null;
  for (const it of items) {
    if (it.folder !== last) {
      html += `<li class="folder">${esc(it.folder ? '/' + it.folder : '/')}</li>`;
      last = it.folder;
    }
    html += `<li><span>${esc(it.name)}</span><span class="note">${right(it)}</span></li>`;
  }
  return `<ul class="files">${html}</ul>`;
}
const plain = rows => `<ul class="files">${rows.map(([l, r, cls]) =>
  `<li><span>${l}</span><span class="note ${cls || ''}">${r}</span></li>`).join('')}</ul>`;

let connected = false, busy = false, session = null, plan = null, files = new Map();
let stopRequested = false, logNext = 0, logLines = 0, pollTimer = null, run = null, lastPoll = null;

async function pollStatus() {
  let s;
  try {
    s = await (await fetch('/api/status')).json();
  } catch (e) {
    $('cell').className = 'cell';
    $('statusText').textContent = 'panel server not reachable';
    return;
  }
  $('cell').className = 'cell' + (s.connected ? ' on' : s.searching ? ' search' : '');
  if (s.connected) {
    const d = s.device || {};
    $('statusText').textContent = [d.model || 'BOOX',
      d.storageUsed && d.storageTotal ? `${d.storageUsed} of ${d.storageTotal}` : null, host(s.url)].filter(Boolean).join(' · ');
  } else {
    $('statusText').textContent = s.searching ? 'scanning network' : 'offline · ' + host(s.url);
  }
  $('panelLink').href = (s.url || '') + '/#/pc/document';
  if (s.connected && !connected) libStale = true;  // the library may have changed while the reader was away
  connected = !!s.connected;
  if (busy) return;
  if (connected) {
    showOnly('dropCard');
    return;
  }
  $('waitTitle').firstChild.textContent = s.searching ? 'Looking for your BOOX' : 'Waiting for BOOX Drop';
  $('waitHint').innerHTML = s.searching
    ? 'Wake the reader, open <b>BOOX Drop</b> and leave it on screen. The local network is scanned until the device answers.'
    : `Wake the reader and open <b>BOOX Drop</b>. Expecting it at <span class="mono">${esc(s.url)}</span>; this page connects on its own when it answers.`;
  showOnly('waitCard');
}

function readEntry(entry, prefix, out) {
  return new Promise(resolve => {
    const path = prefix + entry.name;
    if (entry.isFile) {
      entry.file(f => { out.entries.push({path, size: f.size}); out.files.set(path, f); resolve(); }, () => resolve());
    } else if (entry.isDirectory) {
      out.entries.push({path, dir: true});
      const reader = entry.createReader();
      const batch = () => reader.readEntries(async list => {  // readEntries returns at most 100 per call
        if (!list.length) return resolve();
        for (const e of list) await readEntry(e, path + '/', out);
        batch();
      }, () => resolve());
      batch();
    } else {
      resolve();
    }
  });
}

async function collectFromDrop(dt) {
  const out = {entries: [], files: new Map()};
  const roots = [];
  for (const item of dt.items) {  // must run before any await: the DataTransfer is emptied afterwards
    const e = item.webkitGetAsEntry && item.webkitGetAsEntry();
    if (e) roots.push(e);
  }
  if (roots.length) {
    for (const e of roots) await readEntry(e, '', out);
  } else {
    for (const f of dt.files) { out.entries.push({path: f.name, size: f.size}); out.files.set(f.name, f); }
  }
  return out;
}

const drop = $('drop');
const setReading = on => {
  drop.classList.toggle('reading', on);
  drop.querySelector('.title').textContent = on ? 'Reading folder…' : 'Drop folders here';
};
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, () => drop.classList.remove('over')));
window.addEventListener('dragover', e => e.preventDefault());
window.addEventListener('drop', e => e.preventDefault());
drop.addEventListener('drop', async e => {
  e.preventDefault();
  if (busy) return;
  setReading(true);
  await handleEntries(await collectFromDrop(e.dataTransfer));
});
drop.addEventListener('click', () => { if (!busy) $('picker').click(); });
drop.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('picker').click(); } });
$('picker').addEventListener('change', async () => {
  const out = {entries: [], files: new Map()};
  for (const f of $('picker').files) {
    const p = f.webkitRelativePath || f.name;
    out.entries.push({path: p, size: f.size});
    out.files.set(p, f);
  }
  $('picker').value = '';
  setReading(true);
  await handleEntries(out);
});

async function handleEntries(out) {
  $('dropError').classList.add('hidden');
  if (!out.entries.length) { setReading(false); return; }
  busy = true;
  files = out.files;
  try {
    const r = await fetch('/api/plan', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({entries: out.entries, force: $('force').checked})});
    const p = await r.json();
    if (!r.ok) throw new Error(p.error || r.statusText);
    session = p.session;
    plan = p;
    renderPlan(p);
    showOnly('planCard');
  } catch (e) {
    $('dropError').textContent = 'Could not plan the upload: ' + e.message;
    $('dropError').classList.remove('hidden');
    busy = false;
  } finally {
    setReading(false);
  }
}

function renderPlan(p) {
  const pending = p.items.filter(i => i.status === 'pending');
  const exists = p.items.filter(i => i.status === 'exists');
  const renamed = p.items.filter(i => i.name !== i.local_name);
  const bytes = pending.reduce((a, i) => a + i.size, 0);
  const newFolders = p.folders.length - p.folders_existing.length;
  $('planStats').innerHTML = receipt([
    ['Folders', `${p.folders.length} <small>${newFolders} new · ${p.folders_existing.length} merged</small>`],
    ['Documents to upload', `${pending.length} <small>${fmt(bytes)}</small>`],
    ['Already on the reader', String(exists.length)],
    ['Renamed for the reader', String(renamed.length), renamed.length ? 'warn' : ''],
    ['Left out', String(p.dropped.length), p.dropped.length ? 'warn' : ''],
  ]);
  const size = it => fmt(it.size) + (it.kind === 'epub_dir' ? ' · zipped' : '');
  $('planDetails').innerHTML =
    section('To upload', pending.length, grouped(pending, size)) +
    section('Already on the reader', exists.length, grouped(exists, size)) +
    section('Renamed', renamed.length, plain(renamed.map(it =>
      [`${esc(loc(it.folder, it.local_name))} → <b>${esc(it.name)}</b>`, it.dup_of ? 'duplicate name' : 'invalid characters', 'warn']))) +
    section('Left out', p.dropped.length, plain(p.dropped.map(d => ['/' + esc(d.path), esc(d.reason), 'warn']))) +
    section('Folders', p.folders.length, plain(p.folders.map(f => ['/' + esc(f), p.folders_existing.includes(f) ? 'merge' : 'create'])));
  $('startBtn').disabled = !pending.length && !newFolders;
  $('startBtn').textContent = pending.length ? `Upload ${pending.length} document${pending.length === 1 ? '' : 's'}`
    : newFolders ? 'Create folders' : 'Nothing to upload';
}

function reset() {
  session = null;
  plan = null;
  files = new Map();
  busy = false;
  showOnly(connected ? 'dropCard' : 'waitCard');
}
$('cancelPlanBtn').onclick = () => {
  if (session) fetch(`/api/finish/${session}`, {method: 'POST'}).catch(() => {});
  reset();
};
$('againBtn').onclick = reset;

const setBar = (id, frac) => { $(id).style.width = `${Math.max(0, Math.min(1, frac)) * 100}%`; };

function updateTotal(current) {
  const frac = run.totalBytes ? run.doneBytes / run.totalBytes : run.total ? run.done / run.total : 1;
  setBar('totalBar', frac);
  $('totalPct').textContent = `${Math.round(frac * 100)}%`;
  $('totalText').textContent = `${run.done} of ${run.total} documents`;
  const elapsed = (Date.now() - run.started) / 1000;
  const rate = elapsed > 0 ? run.doneBytes / elapsed : 0;
  const left = rate > 0 && run.done < run.total ? (run.totalBytes - run.doneBytes) / rate : null;
  $('totalBytes').textContent = `${fmt(run.doneBytes)} of ${fmt(run.totalBytes)}` + (left != null ? ` · about ${fmtDur(left)} left` : '');
  if (current) $('currentName').innerHTML = `<small>${run.done + 1}/${run.total}</small>${esc(loc(current.folder, current.name))}`;
}

function appendLog(lines) {
  const el = $('log');
  const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 8;
  el.textContent += lines.join('\n') + '\n';
  logLines += lines.length;
  $('logCount').textContent = String(logLines);
  if (atBottom) el.scrollTop = el.scrollHeight;
}

async function pollProgress() {
  if (!session) return;
  let p;
  try {
    p = await (await fetch(`/api/progress/${session}?since=${logNext}`)).json();
  } catch (e) {
    return;
  }
  if (p.log.length) { appendLog(p.log); logNext = p.next; }
  const c = p.current;
  if (c && c.phase === 'zipping') {
    setBar('fileBar', 0);
    $('fileText').textContent = 'zipping EPUB folder';
    $('speedText').textContent = fmt(c.total);
  } else if (c) {
    const f = c.total ? c.sent / c.total : 0;
    setBar('fileBar', f);
    $('fileText').textContent = `${fmt(c.sent)} of ${fmt(c.total)} · ${Math.round(f * 100)}%`;
    const now = Date.now();
    if (lastPoll && lastPoll.id === c.id && now > lastPoll.t) {
      const speed = (c.sent - lastPoll.sent) / ((now - lastPoll.t) / 1000);
      if (speed > 0) $('speedText').textContent = `${fmt(speed)}/s`;
    }
    lastPoll = {id: c.id, sent: c.sent, t: now};
  }
  const waiting = p.waiting && (p.waiting.state === 'waiting' || p.waiting.state === 'still_waiting');
  $('waitingBanner').classList.toggle('hidden', !waiting);
  if (waiting) {
    $('waitingBanner').textContent = `The reader stopped answering; its Wi-Fi sleeps with the screen. `
      + `Tap the screen to wake it. Retrying for another ${p.waiting.seconds_left} s.`;
  }
}

$('stopBtn').onclick = () => {
  stopRequested = true;
  $('stopBtn').disabled = true;
  $('stopBtn').textContent = 'Stopping after current file';
};

async function startUpload() {
  const pending = plan.items.filter(i => i.status === 'pending');
  busy = true;
  stopRequested = false;
  logNext = logLines = 0;
  lastPoll = null;
  run = {doneBytes: 0, totalBytes: pending.reduce((a, i) => a + i.size, 0), done: 0, total: pending.length, started: Date.now()};
  $('log').textContent = '';
  $('logCount').textContent = '0';
  $('stopBtn').disabled = false;
  $('stopBtn').textContent = 'Stop after current file';
  $('progressHeading').textContent = 'Creating folders';
  $('currentName').textContent = '';
  ['fileText', 'speedText', 'totalText', 'totalBytes'].forEach(id => { $(id).textContent = ''; });
  setBar('totalBar', 0);
  setBar('fileBar', 0);
  $('totalPct').textContent = '0%';
  $('waitingBanner').classList.add('hidden');
  showOnly('progressCard');
  pollTimer = setInterval(pollProgress, 500);

  try {
    let r = await fetch(`/api/start/${session}`, {method: 'POST'});
    if (!r.ok) throw new Error((await r.json()).error || r.statusText);
    $('progressHeading').textContent = 'Uploading';
    for (const it of pending) {
      if (stopRequested) break;
      updateTotal(it);
      setBar('fileBar', 0);
      $('fileText').textContent = 'handing to the panel';
      $('speedText').textContent = '';
      for (const m of it.kind === 'epub_dir' ? it.members : [it.path]) {
        const f = files.get(m);
        if (!f) continue;  // the server reports the missing file as a failure
        r = await fetch(`/api/stage/${session}?path=${encodeURIComponent(m)}`, {method: 'POST', body: f});
        if (!r.ok) break;
      }
      r = await fetch(`/api/upload/${session}`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({id: it.id})});
      const res = r.ok ? await r.json()
        : {status: 'failed', error: (await r.json().catch(() => ({}))).error || r.statusText, unreachable: r.status === 503};
      Object.assign(it, res);
      run.done++;
      run.doneBytes += it.size;
      updateTotal(null);
      if (res.unreachable) break;
    }
  } catch (e) {
    appendLog([`Error: ${e.message}`]);
  }
  clearInterval(pollTimer);
  await pollProgress();
  $('progressHeading').textContent = 'Finishing';
  try {
    const rep = await (await fetch(`/api/finish/${session}`, {method: 'POST'})).json();
    renderReport(rep);
    showOnly('reportCard');
  } catch (e) {
    appendLog([`Could not fetch the report: ${e.message}`]);
  }
}
$('startBtn').onclick = startUpload;

function renderReport(r) {
  const secs = r.seconds || 0;
  const rows = [
    ['Uploaded', `${r.uploaded} <small>${fmt(r.bytes)}</small>`, r.uploaded ? 'ok' : ''],
    ['Already on the reader', String(r.skipped)],
    ['Failed', String(r.failed.length), r.failed.length ? 'bad' : ''],
  ];
  if (r.not_attempted) rows.push(['Not attempted', String(r.not_attempted), 'warn']);
  rows.push(
    ['Renamed for the reader', String(r.renamed.length), r.renamed.length ? 'warn' : ''],
    ['Left out', String(r.dropped.length), r.dropped.length ? 'warn' : ''],
    ['Folders', `${r.folders_total} <small>${r.folders_created} new · ${r.folders_merged} merged</small>`],
    ['Duration', fmtDur(secs) + (r.bytes && secs ? ` <small>${fmt(r.bytes / secs)}/s</small>` : '')],
  );
  $('reportStats').innerHTML = receipt(rows);
  $('reportDetails').innerHTML =
    (r.stopped_early ? '<p class="hint warn">The upload stopped before every document was sent. Drop the folder again to resume; documents already on the reader are skipped.</p>' : '') +
    section('Failed', r.failed.length, plain(r.failed.map(i => [esc(loc(i.folder, i.name)), esc(i.error || ''), 'bad']))) +
    section('Renamed', r.renamed.length, plain(r.renamed.map(x => [`${esc(loc(x.folder, x.from))} → <b>${esc(x.to)}</b>`, esc(x.reason), 'warn']))) +
    section('Left out', r.dropped.length, plain(r.dropped.map(d => ['/' + esc(d.path), esc(d.reason), 'warn']))) +
    section('Already on the reader', r.skipped_items.length, grouped(r.skipped_items, it => fmt(it.size)));
  $('log2').textContent = r.log.join('\n');
  $('logCount2').textContent = String(r.log.length);
  libStale = true;
}

// -- library: browse and remove --------------------------------------------------

let lib = null, libStale = true, libLoading = false;
const libOpen = new Set();  // folder paths left open across re-renders

async function loadLibrary() {
  if (libLoading) return;
  libLoading = true;
  libStale = false;
  $('libRefresh').textContent = 'reading…';
  try {
    const r = await fetch('/api/library');
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || r.statusText);
    lib = data;
    $('libError').classList.add('hidden');
    renderLibrary();
  } catch (e) {
    $('libError').textContent = 'Could not read the library: ' + e.message;
    $('libError').classList.remove('hidden');
  } finally {
    libLoading = false;
    $('libRefresh').textContent = 'refresh';
  }
}
$('libRefresh').onclick = e => { e.preventDefault(); loadLibrary(); };

const docsUnder = path => lib.folders.filter(f => f.path === path || f.path.startsWith(path + '/'))
  .reduce((a, f) => a + f.doc_count, 0);
const removeLink = (kind, path) => `<a href="#" data-act="rm" data-kind="${kind}" data-path="${esc(path)}">remove</a>`;

function folderNode(f) {
  const kids = lib.folders.filter(k => k.parent_id === f.id);
  const inside = kids.map(folderNode).join('')
    + (f.doc_count ? `<ul class="files docs" data-id="${esc(f.id)}" data-base="${esc(f.path)}/"></ul>` : '')
    + (!kids.length && !f.doc_count ? '<p class="empty">empty folder</p>' : '');
  return `<details data-path="${esc(f.path)}"${libOpen.has(f.path) ? ' open' : ''}>
    <summary><span class="name">${esc(f.name)}/</span><span class="n">${f.doc_count}</span>
      <span class="act">${removeLink('folder', f.path)}</span></summary>${inside}</details>`;
}

function renderLibrary() {
  $('libStats').textContent = `${lib.folders.length} folders · ${lib.documents} documents`;
  let html = lib.folders.filter(f => !f.parent_id).map(folderNode).join('');
  if (lib.root_count) html += '<ul class="files docs" data-id="" data-base=""></ul>';
  $('libTree').innerHTML = html || '<p class="empty">The library is empty.</p>';
  $('libTree').querySelectorAll('#libTree > ul.docs, details[open] > ul.docs').forEach(loadDocs);
}

async function loadDocs(ul) {
  if (ul.dataset.loaded) return;
  ul.dataset.loaded = '1';
  ul.innerHTML = '<li class="empty">reading…</li>';
  try {
    const r = await fetch(`/api/library/documents?id=${encodeURIComponent(ul.dataset.id)}`);
    const docs = await r.json();
    if (!r.ok) throw new Error(docs.error || r.statusText);
    ul.innerHTML = docs.map(d => `<li><span>${esc(d.name)}</span><span class="note">${fmt(d.size)} · `
      + `${removeLink('document', ul.dataset.base + d.name)}</span></li>`).join('');
  } catch (e) {
    ul.innerHTML = `<li class="empty bad">${esc(e.message)}</li>`;
  }
}

$('libTree').addEventListener('toggle', e => {  // toggle does not bubble; listen in the capture phase
  const d = e.target;
  if (d.tagName !== 'DETAILS') return;
  if (d.open) {
    libOpen.add(d.dataset.path);
    d.querySelectorAll(':scope > ul.docs').forEach(loadDocs);
  } else {
    libOpen.delete(d.dataset.path);
  }
}, true);

$('libTree').addEventListener('click', async e => {
  const a = e.target.closest('a[data-act]');
  if (!a) return;
  e.preventDefault();  // also keeps the <summary> from toggling
  const holder = a.closest('.act, .note');
  const {act, kind, path} = a.dataset;
  if (act === 'rm') {
    const n = kind === 'folder' ? docsUnder(path) : 0;
    const what = kind === 'folder'
      ? `<b>/${esc(path)}</b>${n ? ` and the ${n} document${n === 1 ? '' : 's'} inside` : ''}`
      : 'this document';
    holder.dataset.orig = holder.innerHTML;
    holder.innerHTML = `<span class="confirm">remove ${what}? `
      + `<a href="#" data-act="yes" data-kind="${kind}" data-path="${esc(path)}">yes</a> · <a href="#" data-act="no">no</a></span>`;
  } else if (act === 'no') {
    holder.innerHTML = holder.dataset.orig;
  } else if (act === 'yes') {
    holder.innerHTML = '<span class="confirm">removing…</span>';
    try {
      const r = await fetch('/api/library/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({[kind]: path})});
      const res = await r.json();
      if (!r.ok) throw new Error(res.error || r.statusText);
      if (!res.complete) throw new Error('the reader still lists it; refresh in a moment');
      loadLibrary();
    } catch (err) {
      holder.innerHTML = `<span class="bad">${esc(err.message)}</span>`;
    }
  }
});

pollStatus();
setInterval(pollStatus, 2000);
