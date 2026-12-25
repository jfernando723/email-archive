'use strict';
// The archive's page. Whatever comes from an email is put in as text, never as markup. An email's
// own page is shown in a frame that may not run scripts; what that relies on is in show.py.

const $ = id => document.getElementById(id);

const ICONS = {
  menu: 'M4 6h16M4 12h16M4 18h16', narrow: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5', back: 'M15 5l-7 7 7 7', down: 'M6 9l6 6 6-6',
  all: 'M3 8l9-5 9 5v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM3 8l9 6 9-6', inbox: 'M4 13l2.5-8h11L20 13v6H4zM4 13h5l1 3h4l1-3h5', sent: 'M21 3L10 14M21 3l-7 18-4-7-7-4z',
  star: 'M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.9l-5.2 2.8 1-5.9L3.500 9.700l5.900-.8z', trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13', label: 'M4 4h8l8 8-8 8-8-8zM8 8h.01',
  files: 'M20 11l-8.500 8.500a5 5 0 0 1-7-7L13 4a3.500 3.500 0 0 1 5 5l-8.500 8.500a2 2 0 0 1-3-3L14 7', imports: 'M12 4v11M7 10.500l5 5 5-5M4 20h16', key: 'M14 10a4 4 0 1 1-1.500-3.100L20 7v3h-2v2h-3z', out: 'M10 4H5v16h5M15 8l4 4-4 4M19 12H9',
  save: 'M12 4v10M8 11l4 4 4-4M5 19h14', print: 'M7 9V4h10v5M7 17H4V9h16v8h-3M7 14h10v6H7z', page: 'M6 3h8l4 4v14H6zM14 3v4h4', picture: 'M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.500 9h.01',
  sheet: 'M5 4h14v16H5zM5 9h14M5 14h14M11 9v11', mail: 'M3 6h18v13H3zM3 7l9 7 9-7', calendar: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4', play: 'M5 4l14 8-14 8z', box: 'M4 8h16v12H4zM3 4h18v4H3zM10 12h4',
};
const KIND_ICON = { picture: 'picture', pdf: 'page', document: 'page', sheet: 'sheet', slides: 'play', 'sound or video': 'play', archive: 'box', 'calendar or contact': 'calendar', email: 'mail', other: 'page' };

function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', ICONS[name]); svg.append(path);
  return svg;
}

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v); else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false && k !== ''));
  return el;
}

const put = (el, ...kids) => el.replaceChildren(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false && k !== ''));
const many = (n, one, more) => `${n.toLocaleString()} ${n === 1 ? one : more || one + 's'}`;
function size(n) {
  for (const unit of ['bytes', 'KB', 'MB', 'GB']) { if (n < 1000 || unit === 'GB') return `${unit === 'bytes' || n >= 100 ? Math.round(n) : n.toFixed(1)} ${unit}`; n /= 1000; }
}
const when = (s, form) => new Date(s * 1000).toLocaleString(undefined, form);
function shortDate(s) {
  if (!s) return 'no date';
  const d = new Date(s * 1000), now = new Date();
  if (d.toDateString() === now.toDateString()) return when(s, { hour: 'numeric', minute: '2-digit' });
  return when(s, d.getFullYear() === now.getFullYear() ? { day: 'numeric', month: 'short' } : { day: 'numeric', month: 'short', year: 'numeric' });
}
const longDate = s => s ? when(s, { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'no date';

// ---------------------------------------------------------------- asking the server

async function ask(path, params, send) {
  const query = params ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v !== null && v !== undefined)) : '';
  let r;
  try {
    r = await fetch(path + query, send ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(send) } : {});
  } catch { throw new Error('The archive does not answer.'); }
  const said = await r.json().catch(() => ({}));
  if (r.status === 401 && !$('app').hidden) knock();
  if (!r.ok) throw Object.assign(new Error(said.error || 'Something went wrong.'), { status: r.status, wait: said.wait });
  return said;
}
const minutes = new Date().getTimezoneOffset();

// -------------------------------------------------------------- where we are: the address

const EMPTY = { view: '', label: '', year: '', q: '', kind: '', mail: '' };
let at = { ...EMPTY }, state = { accounts: [], mails: 0, files: 0 };

const read = () => { const p = new URLSearchParams(location.hash.slice(1)); return Object.fromEntries(Object.keys(EMPTY).map(k => [k, p.get(k) || ''])); };
const link = change => '#' + new URLSearchParams(Object.entries({ ...at, ...change }).filter(([, v]) => v));
const go = change => { const to = link(change); if (to === (location.hash || '#')) show(); else location.hash = to; };

function show() {
  const before = at;
  at = read();
  document.body.classList.toggle('one-open', !!at.mail);
  folders(false);
  $('narrow').hidden = true;
  $('open-narrow').setAttribute('aria-expanded', 'false');
  if (document.activeElement !== $('q')) $('q').value = at.q;
  drawFolders();
  const wide = at.view === 'files' || at.view === 'imports';
  $('wide').hidden = !wide || !!at.mail;
  $('middle').hidden = $('reading').hidden = wide && !at.mail;
  if (at.view === 'imports') soon();
  if (wide && !at.mail) return at.view === 'files' ? showFiles() : showImports();
  const key = JSON.stringify([at.view, at.label, at.year, at.q]);
  if (key !== list.key || before.view && list.mails !== state.mails) { list.key = key; startList(); }
  if (at.mail !== before.mail || !$('reading').hasChildNodes()) openMail(at.mail);
  markRow();
}

// ------------------------------------------------------------------------- the folders

const USUAL = ['Inbox', 'Sent', 'Starred', 'Drafts'], LAST = ['Chats', 'Archive', 'Trash'];
const LABEL_ICON = { Inbox: 'inbox', Sent: 'sent', Starred: 'star', Trash: 'trash', Archive: 'box' };
const order = l => USUAL.includes(l.name) ? USUAL.indexOf(l.name) : LAST.includes(l.name) ? 90 + LAST.indexOf(l.name) : 50;
const kept = (name, value) => { try { return value === undefined ? localStorage.getItem(name) : localStorage.setItem(name, value); } catch { return null; } };

function place(id) {
  for (const a of state.accounts) for (const l of a.labels) if (String(l.id) === String(id)) return { account: a.name, name: l.name, mails: l.mails };
  return null;
}

function drawFolders() {
  const item = (to, name, what, count, on, look) => h('a', { href: '#' + new URLSearchParams(Object.entries(to)), title: what, 'aria-current': on && 'page', class: look && 'look' }, name ? icon(name) : null, h('span', { class: 'name' }, what), count ? h('span', { class: 'count' }, count.toLocaleString()) : null);
  const mails = !at.view, box = $('folders'), top = box.scrollTop;
  put(box,
    item({}, 'all', 'All mail', state.mails, mails && !at.label),
    item({ view: 'files' }, 'files', 'Files', state.files, at.view === 'files'),
    item({ view: 'imports' }, 'imports', state.doing && state.doing.doing ? 'Imports (working)' : state.look ? 'Imports (look here)' : 'Imports', 0, at.view === 'imports', state.look),
    ...state.accounts.map(a => {
      const all = a.labels.find(l => !l.name), rest = a.labels.filter(l => l.name).sort((x, y) => order(x) - order(y)), shut = kept('shut ' + a.name) === '1';
      return h('div', { class: 'account' + (shut ? ' shut' : '') },
        h('div', {}, h('button', { type: 'button', class: 'icon toggle', 'aria-label': `Folders of ${a.name}`, 'aria-expanded': String(!shut), onclick: () => { kept('shut ' + a.name, shut ? '0' : '1'); drawFolders(); } }, icon('down')),
          item({ label: all.id }, '', a.name, all.mails, mails && at.label === String(all.id))),
        h('ul', {}, rest.map(l => h('li', {}, item({ label: l.id }, LABEL_ICON[l.name] || 'label', l.name, l.mails, mails && at.label === String(l.id))))));
    }),
    h('hr'),
    h('button', { type: 'button', class: 'plain', onclick: changePassword }, icon('key'), 'Change password'),
    h('button', { type: 'button', class: 'plain', onclick: async () => { await ask('/api/sign-out', null, {}).catch(() => {}); location.href = '/'; } }, icon('out'), 'Sign out'));
  box.scrollTop = top;
  const now = state.doing || {};
  $('remaking').hidden = now.doing !== 'indexing';
  $('remaking').textContent = `The search index is being made again${now.total ? `, ${Math.floor(100 * now.done / now.total)}% so far` : ''}. No email is lost: they appear here as it goes on.`;
}

function folders(open) {
  document.body.classList.toggle('folders-open', open);
  $('open-folders').setAttribute('aria-expanded', String(open));
}

// ---------------------------------------------------------------------------- the list

const list = { key: null, rows: [], more: false, busy: false, turn: 0, month: '', total: null, mails: 0, since: 0 };

function row(m, here) {
  const who = m.sent && m.receivers ? 'To: ' + m.receivers : m.sender || '(no sender)';
  return h('a', { class: 'row', href: link({ mail: m.id, ...here }), 'data-id': m.id },
    h('span', { class: 'who' }, who), h('time', {}, shortDate(m.date)),
    h('span', { class: 'what' }, m.subject || '(no subject)'), h('span', { class: 'clip' }, m.files ? icon('files') : null),
    h('span', { class: 'more' }, m.inside ? h('span', { class: 'inside' }, 'Found inside an attachment. ') : null, m.preview));
}

function startList() {
  Object.assign(list, { rows: [], more: true, busy: false, turn: list.turn + 1, month: '', total: null, mails: state.mails, since: Date.now() });
  $('rows').classList.add('old');
  $('end').textContent = '';
  $('list').scrollTop = 0;
  drawListHead();
  fillList();
}

async function fillList() {
  if (list.busy || !list.more) return;
  list.busy = true;
  const turn = list.turn, last = list.rows[list.rows.length - 1];
  try {
    const got = await ask('/api/list', { label: at.label, year: at.year, q: at.q, minutes, ...(last ? { date: last.date, id: last.id } : {}) });
    if (turn !== list.turn) return;
    list.rows.push(...got.mails);
    list.more = got.more;
    if (got.total !== null) list.total = got.total;
    const made = [];
    for (const m of got.mails) {
      const month = m.date ? when(m.date, { month: 'long', year: 'numeric' }) : 'No date';
      if (month !== list.month) made.push(h('h2', { class: 'month' }, list.month = month));
      made.push(row(m));
    }
    if (last) $('rows').append(...made); else put($('rows'), made);
    $('rows').classList.remove('old');
    markRow();
    if (!last) { drawListHead(); drawYears(turn); }
    put($('end'), list.rows.length || got.more ? '' : nothingHere());
  } catch (e) {
    if (turn === list.turn) { list.more = false; if (!last) put($('rows')); $('rows').classList.remove('old'); put($('end'), h('p', { class: 'bad' }, e.message), h('button', { type: 'button', class: 'quiet', onclick: startList }, 'Try again')); }
  } finally {
    if (turn === list.turn) list.busy = false;
  }
  if (turn === list.turn && list.more && $('end').getBoundingClientRect().top < innerHeight + 600) fillList();
}

function nothingHere() {
  if (at.q || at.year) return h('div', { class: 'empty' }, h('p', {}, 'Nothing was found.'), at.label || at.year ? h('a', { href: link({ label: '', year: '', mail: '' }) }, 'Search all mail and all years') : null);
  return h('div', { class: 'empty' }, h('p', {}, state.mails ? 'There are no emails here.' : 'There are no emails in the archive yet.'), state.mails ? null : h('a', { href: '#view=imports' }, 'How to put some in'));
}

function drawListHead() {
  const p = place(at.label), title = at.q ? 'Search' : p ? p.name || p.account : 'All mail';
  const where = p ? `in ${p.name ? p.name + ' of ' : ''}${p.account}` : '';
  put($('list-head'),
    h('h1', { title }, title), h('select', { id: 'year', 'aria-label': 'Year', onchange: e => go({ year: e.target.value, mail: '' }) }, h('option', { value: '' }, 'All years'), at.year ? h('option', { value: at.year, selected: true }, at.year) : null),
    h('p', {}, list.total === null ? ' ' : many(list.total, 'email'), ' ', at.q ? `for ${at.q} ` : '', at.q || p && p.name ? where : '', at.q && p ? [' · ', h('a', { href: link({ label: '', mail: '' }) }, 'Search all mail')] : null, at.q ? [' · ', h('a', { href: link({ q: '', mail: '' }) }, 'End search')] : null));
  document.title = `${title} – Email Archive`;
}

async function drawYears(turn) {
  const got = await ask('/api/years', { label: at.label, q: at.q, minutes }).catch(() => null);
  if (!got || turn !== list.turn) return;
  put($('year'), h('option', { value: '' }, 'All years'), ...got.years.map(([y, n]) => h('option', { value: y, selected: y === at.year }, `${y === 'none' ? 'No date' : y} (${n.toLocaleString()})`)));
}

function markRow() {
  for (const el of $('rows').querySelectorAll('.row')) {
    if (el.dataset.id === at.mail) el.setAttribute('aria-current', 'true'); else el.removeAttribute('aria-current');
    if (el.dataset.id === at.mail && matchMedia('(min-width: 701px)').matches) el.scrollIntoView({ block: 'nearest' });
  }
}

// ---------------------------------------------------------------------------- one email

let turn = 0;

const people = pairs => pairs.map(([n, a]) => n || a).join(', ');
const full = pairs => pairs.map(([n, a]) => n && a ? `${n} <${a}>` : n || a).join(', ');

async function openMail(id) {
  const mine = ++turn, box = $('reading');
  if (!id) return put(box, h('div', { class: 'empty' }, state.mails ? 'Choose an email to read it here.' : ''));
  let m;
  try { m = await ask(`/api/mail/${id}`); } catch (e) {
    if (mine === turn) put(box, bar(), h('div', { class: 'empty' }, h('p', { class: 'bad' }, e.message)));
    return;
  }
  if (mine !== turn) return;
  const base = `/api/mail/${m.id}`, [name, address] = m.from[0] || ['', ''];
  const notice = h('div', { class: 'notice', hidden: true }, 'Pictures from the internet are left out: loading them would tell the sender.', h('button', { type: 'button', onclick: () => frame.contentWindow.location.replace(`${base}/page?pictures=1&minutes=${minutes}`) }, 'Show them'));
  const frame = h('iframe', { sandbox: 'allow-same-origin allow-popups allow-popups-to-escape-sandbox', title: 'What the email says', src: `${base}/page?minutes=${minutes}` });
  const file = f => `${base}/part/${f.n}/${encodeURIComponent(f.name)}`;
  const pictures = m.files.filter(f => f.kind === 'picture' && f.opens && !f.shown && f.size < 15e6).slice(0, 30);
  const where = {};
  for (const l of m.labels) (where[l.account] ||= []).push(...(l.name ? [l.name] : []));
  put(box, bar(),
    h('div', { class: 'top' },
      h('h1', {}, m.subject || '(no subject)'),
      h('div', { class: 'people' },
        h('div', { class: 'who' }, h('b', {}, name || address || '(no sender)'), ' ', name && address ? h('a', { href: '#' + new URLSearchParams({ q: 'from:' + address }), title: 'All emails from this address' }, address) : null),
        h('time', {}, longDate(m.date)),
        m.to.length ? h('div', { class: 'to', title: full(m.to) }, 'To ', m.to.length > 8 ? people(m.to.slice(0, 8)) + ` and ${m.to.length - 8} more` : full(m.to)) : null,
        m.cc.length ? h('div', { class: 'to', title: full(m.cc) }, 'Cc ', m.cc.length > 8 ? people(m.cc.slice(0, 8)) + ` and ${m.cc.length - 8} more` : full(m.cc)) : null,
        m.bcc.length ? h('div', { class: 'to' }, 'Bcc ', full(m.bcc)) : null),
      h('div', { class: 'actions' },
        h('span', { class: 'where' }, 'In ', Object.entries(where).map(([a, l]) => l.length ? `${a}: ${l.join(', ')}` : a).join(' · ')),
        h('a', { class: 'quiet', href: `${base}/original` }, icon('save'), 'Save email'),
        h('a', { class: 'quiet', href: `${base}/page?head=1&minutes=${minutes}`, target: '_blank', rel: 'noopener' }, icon('print'), 'Print')),
      m.files.length ? h('div', { class: 'attached' }, m.files.map(f => h('a', f.opens ? { href: file(f), target: '_blank', rel: 'noopener' } : { href: file(f) + '?save=1' },
        icon(KIND_ICON[f.kind] || 'page'), h('span', {}, h('b', { title: f.name }, f.name), h('small', {}, size(f.size)))))) : null),
    notice, frame,
    pictures.length ? h('div', { class: 'pictures' }, pictures.map(f => h('a', { href: file(f), target: '_blank', rel: 'noopener' }, h('img', { src: file(f), alt: f.name, loading: 'lazy' })))) : null,
    m.thread.length ? h('div', { class: 'talk' }, h('h2', {}, many(m.thread.length, 'other email', 'other emails') + ' in this conversation'), m.thread.map(o => row({ ...o, preview: '', files: 0 }))) : null);
  box.scrollTop = 0;
  frame.addEventListener('load', () => {
    fit(frame);
    notice.hidden = !frame.contentDocument || !frame.contentDocument.documentElement.hasAttribute('data-left-out');
  });
  document.title = `${m.subject || '(no subject)'} – Email Archive`;
}

const bar = () => h('div', { class: 'bar' }, h('a', { href: link({ mail: '' }), onclick: e => { if (list.rows.length && history.length > 1 && cameFromList) { e.preventDefault(); history.back(); } } }, icon('back'), 'Back'));

// An email is as high as it is, and scrolls with everything around it. One that is wider than the screen is made smaller.
function fit(frame) {
  const doc = frame.contentDocument;
  if (!doc || !doc.body) return;
  const root = doc.documentElement;
  let width = 0, times = 0;
  const measure = () => {
    if (!frame.isConnected || frame.contentDocument !== doc) return watcher.disconnect();
    if (frame.clientWidth !== width) {
      const scroll = $('reading').scrollTop;
      width = frame.clientWidth; times = 0;
      doc.body.style.zoom = '';
      frame.style.height = '0px';
      if (root.scrollWidth > width + 1) doc.body.style.zoom = Math.max(0.35, width / (root.scrollWidth + 16));
      frame.style.height = root.scrollHeight + 'px';
      $('reading').scrollTop = scroll;
    } else if (root.scrollHeight > frame.clientHeight + 1 && times++ < 15) frame.style.height = root.scrollHeight + 'px';
  };
  const watcher = new ResizeObserver(measure);
  watcher.observe(doc.body);
  watcher.observe(frame);
  measure();
}

// ----------------------------------------------------------------------------- the files

const KINDS = [['', 'All'], ['picture', 'Pictures'], ['pdf', 'PDF'], ['document', 'Documents'], ['sheet', 'Spreadsheets'], ['slides', 'Presentations'], ['sound or video', 'Sound and video'], ['archive', 'Archives'], ['calendar or contact', 'Calendar and contacts'], ['email', 'Emails'], ['other', 'Other']];
let filesTurn = 0;

async function showFiles() {
  const mine = ++filesTurn, rows = h('div'), kinds = h('div', { class: 'kinds' }), count = h('p', { class: 'soft' }, ' '), more = h('button', { type: 'button', class: 'quiet', hidden: true }, 'Show more');
  let last = null;
  put($('wide'), h('div', { class: 'sheet' }, h('h1', {}, 'Files'), kinds, count, rows, more));
  document.title = 'Files – Email Archive';
  const load = async () => {
    more.disabled = true;
    try {
      const got = await ask('/api/files', { q: at.q, kind: at.kind, ...(last ? { date: last.date, id: last.id } : {}) });
      if (mine !== filesTurn) return;
      if (got.kinds) put(kinds, KINDS.filter(([k]) => !k || k === at.kind || got.kinds.includes(k)).map(([k, name]) => h('a', { href: link({ kind: k }), 'aria-current': at.kind === k && 'true' }, name)));
      if (got.total !== null) put(count, many(got.total, 'file'), at.q ? ` with “${at.q}” in the name · ` : got.total ? ', each listed once however often it was sent' : ' in the archive yet', at.q ? h('a', { href: link({ q: '' }) }, 'Show all') : '');
      rows.append(...got.files.map(f => h('div', { class: 'file' }, icon(KIND_ICON[f.kind] || 'page'),
        h('div', {}, h('a', { class: 'name', href: `/api/mail/${f.mail}/part/${f.n}/${encodeURIComponent(f.name)}`, target: '_blank', rel: 'noopener' }, f.name), h('small', {}, `${size(f.size)} · ${shortDate(f.date)} · ${f.sender || '(no sender)'}`)),
        f.mails === 1 ? h('a', { class: 'quiet', href: '#' + new URLSearchParams({ mail: f.mail }) }, icon('mail'), 'Email') : h('button', { type: 'button', class: 'quiet', onclick: e => whichMails(e.currentTarget, f) }, icon('mail'), many(f.mails, 'email')))));
      last = got.files[got.files.length - 1] || last;
      more.hidden = !got.more;
    } catch (e) { put(count, h('span', { class: 'bad' }, e.message)); }
    more.disabled = false;
  };
  more.addEventListener('click', load);
  load();
}

async function whichMails(button, f) {
  const open = button.closest('.file').nextElementSibling;
  if (open && open.classList.contains('which')) return open.remove();
  const got = await ask(`/api/files/${f.id}/mails`).catch(() => ({ mails: [] }));
  button.closest('.file').after(h('div', { class: 'which' }, got.mails.map(m => row(m, { view: '', kind: '', q: '' }))));
}

// --------------------------------------------------------------------------- the imports

const DOING = { checking: 'Checking that the export is whole', importing: 'Reading the emails', indexing: 'Making the search index', proving: 'Checking the email files' };
let importsTurn = 0;

function working(now) {
  const part = now.total ? Math.min(1, now.done / now.total) : 0;
  return h('div', { class: 'card' }, h('div', { class: 'line' }, h('b', {}, DOING[now.doing] || 'Working'), h('span', { class: 'soft' }, now.total ? Math.floor(part * 100) + '%' : '')),
    now.export ? h('p', { class: 'soft' }, `${now.export} in ${now.account}`) : null, h('progress', now.total ? { value: part, max: 1 } : {}), now.read ? numbers(now) : null);
}
const numbers = s => h('div', { class: 'numbers' }, [['read', 'in the export'], ['new', 'new'], ['held', 'already here'], ['again', 'twice in it'], ['spam', 'spam, left out'], ['unreadable', 'not readable']]
  .filter(([k]) => ['read', 'new', 'held'].includes(k) || s[k]).map(([k, name]) => h('div', {}, h('b', { class: k === 'unreadable' ? 'bad' : '' }, s[k].toLocaleString()), h('span', {}, name))));

async function showImports() {
  const mine = ++importsTurn, box = $('wide');
  document.title = 'Imports – Email Archive';
  let i;
  try { i = await ask('/api/imports'); } catch (e) {
    if (e.status !== 503) { put(box, h('div', { class: 'sheet' }, h('h1', {}, 'Imports'), h('p', { class: 'bad' }, e.message))); return; }
    i = { doing: { doing: 'indexing' }, waiting: [], outside: [], done: [], gone: [], lost: [], damaged: [], problem: '' };
  }
  if (mine !== importsTurn || at.view !== 'imports' || at.mail) return;
  const why = { arriving: 'Waiting until it has been copied completely', next: 'Next in line', failed: 'Could not be read' };
  const top = box.scrollTop, broken = i.gone.length + i.lost.length + i.damaged.length > 0;
  put(box, h('div', { class: 'sheet' }, h('h1', {}, 'Imports'),
    i.problem ? h('div', { class: 'card warn', role: 'alert' }, h('b', {}, 'Something needs your help'), h('p', {}, i.problem)) : null,
    i.doing.doing ? working(i.doing) : null,
    i.waiting.map(w => h('div', { class: 'card' }, h('div', { class: 'line' }, h('b', {}, w.name), h('span', { class: 'soft' }, w.account)),
      h('p', { class: w.why === 'failed' ? 'bad' : 'soft' }, `${why[w.why]} · ${many(w.files, 'file')}, ${size(w.size)}`), w.reason ? h('p', { class: 'bad' }, w.reason) : null,
      w.why === 'failed' ? h('div', { class: 'actions' }, again(w.mark, 'Try again')) : null, w.missing.length ? h('p', { class: 'bad' }, `Part ${w.missing.join(', ')} is not there.`) : null)),
    i.outside.length ? h('div', { class: 'card warn' }, h('b', {}, 'Not read, because it is in no account’s folder'), h('ul', {}, i.outside.map(n => h('li', {}, n))), h('p', {}, 'Make a folder named after the email address, and move it in there.')) : null,
    broken ? h('div', { class: 'card warn', role: 'alert' }, h('b', {}, 'Some email files are missing or damaged'),
      h('p', {}, 'Bring them back from a snapshot or backup of EmailArchive, or put the export that had them in the exports folder and press “Read again”. The files are looked at again every night.'),
      h('ul', {}, i.gone.map(g => h('li', {}, `${g.what}: ${g.subject || '(no subject)'}, ${shortDate(g.date)} `, h('span', { class: 'path' }, g.path))), i.lost.map(p => h('li', {}, 'gone: ', h('span', { class: 'path' }, p))), i.damaged.map(p => h('li', {}, 'damaged: ', h('span', { class: 'path' }, p))))) : null,
    h('div', { class: 'card' }, h('h2', {}, 'To put emails in'), h('p', {}, 'In File Station, open ', h('span', { class: 'path' }, 'EmailArchive/exports'), ', make a folder named after the email address, and copy the export into it as it was downloaded, still zipped. It is read by itself a few minutes after the copying has ended. An email that is already here is recognised and not kept twice.')),
    i.done.length ? h('h2', {}, 'What was read') : null,
    i.done.map(s => finished(s, broken)),
    i.checked ? h('p', { class: 'soft' }, `All ${i.checked_mails.toLocaleString()} email files were last read and compared on ${longDate(i.checked)}.`) : null,
    h('p', { class: 'soft' }, `Email Archive ${state.version || ''}`)));
  box.scrollTop = top;
}

const again = (mark, what) => h('button', { type: 'button', class: 'quiet', onclick: async e => { e.currentTarget.disabled = true; await ask('/api/read-again', null, { mark }).catch(() => {}); setTimeout(poll, 1500); } }, what);

function finished(s, broken) {
  const adds = s.read === s.new + s.held + s.again + s.spam + s.unreadable, well = s.read && !s.fault && adds && !s.unreadable && !s.notes.length;
  return h('div', { class: 'card' + (s.fault ? ' warn' : '') },
    h('div', { class: 'line' }, h('b', {}, s.export), h('span', { class: 'soft' }, longDate(s.finished))),
    h('p', { class: 'soft' }, `${s.account} · ${many(s.files, 'file')}, ${size(s.size)}`), numbers(s),
    s.fault ? h('p', { class: 'bad' }, `It was not read to its end: ${s.fault}. Copy it again.`) : null,
    s.read || s.fault ? null : h('p', { class: 'bad' }, 'No email was found in it.'),
    adds || s.fault ? null : h('p', { class: 'bad' }, 'These numbers do not add up. That is a fault of this program: keep the originals.'),
    s.notes.map(n => h('p', { class: 'bad' }, n + '.')),
    well ? h('p', { class: 'good' }, 'Every email in it is accounted for. Each new one was read back from the disk and compared.') : null,
    s.loose && !s.fault ? h('p', { class: 'soft' }, 'It was not zipped, so nothing in it proves that all of it was copied: compare the number with the mailbox it came from.') : null,
    s.unreadable ? h('p', {}, 'The list says which ones could not be read, and why.') : null,
    s.plain ? h('p', { class: 'soft' }, `${many(s.plain, 'email')} could not be taken apart: kept whole, but only the plain text can be read and searched.`) : null,
    s.other.length ? h('p', { class: 'soft' }, `${many(s.other.length, 'other file')} in it held no email.`) : null,
    h('div', { class: 'actions' }, s.read ? h('a', { class: 'quiet', href: `/api/imports/${s.id}/list` }, icon('save'), 'List of every email') : null,
      s.there && (broken || !well) ? again(s.mark, 'Read again') : null));
}

// ------------------------------------------------------------------- password and sign-in

function changePassword() {
  folders(false);
  const wrong = h('p', { class: 'bad', role: 'alert' });
  const box = h('dialog', {}, h('form', { onsubmit: async e => {
    e.preventDefault();
    const f = e.target.elements;
    if (f.new.value !== f.again.value) { wrong.textContent = 'The two new ones are not the same.'; return; }
    try { await ask('/api/password', null, { old: f.old.value, new: f.new.value }); box.close(); } catch (x) { wrong.textContent = x.message; }
  } }, h('h2', {}, 'Change password'), h('input', { type: 'text', name: 'user', value: 'archive', autocomplete: 'username', hidden: true }),
    h('label', {}, 'The old one ', h('input', { type: 'password', name: 'old', required: true, autocomplete: 'current-password' })),
    h('label', {}, 'The new one ', h('input', { type: 'password', name: 'new', required: true, minlength: 8, autocomplete: 'new-password' })),
    h('label', {}, 'The new one again ', h('input', { type: 'password', name: 'again', required: true, autocomplete: 'new-password' })),
    wrong, h('div', { class: 'line' }, h('button', { type: 'button', class: 'quiet', onclick: () => box.close() }, 'Cancel'), h('button', { type: 'submit', class: 'main-button' }, 'Change'))));
  box.addEventListener('close', () => box.remove());
  document.body.append(box);
  box.showModal();
}

let first = false;
async function knock() {
  $('app').hidden = true;
  $('door').hidden = false;
  document.title = 'Email Archive';
  const s = await ask('/api/state').catch(e => { $('door-wrong').textContent = e.message; return { first: false }; });
  first = !!s.first;
  $('door-text').textContent = first ? 'Choose a password. Whoever has it can read all the emails in here.' : '';
  $('twice').hidden = !first;
  $('password').autocomplete = first ? 'new-password' : 'current-password';
  $('sign-in').querySelector('button').textContent = first ? 'Set the password' : 'Sign in';
  $('password').focus();
}

$('sign-in').addEventListener('submit', async e => {
  e.preventDefault();
  const wrong = $('door-wrong'), password = $('password').value;
  wrong.textContent = '';
  if (first && password !== $('password-2').value) { wrong.textContent = 'The two are not the same.'; return; }
  try {
    await (first ? ask('/api/password', null, { new: password }) : ask('/api/sign-in', null, { password }));
    $('password').value = $('password-2').value = '';
    start();
  } catch (x) { wrong.textContent = x.message; if (x.status === 409) knock(); }
});

// ------------------------------------------------------------------------- the search box

let typing = 0;
function search(now) {
  clearTimeout(typing);
  typing = setTimeout(() => { const q = $('q').value.trim(); if (q !== at.q) go({ q, mail: '', year: '', view: at.view === 'files' ? 'files' : '' }); }, now ? 0 : 500);
}
$('q').addEventListener('input', () => search(false));
$('search').addEventListener('submit', e => { e.preventDefault(); search(true); if (matchMedia('(max-width: 700px)').matches) $('q').blur(); });
$('open-narrow').addEventListener('click', () => {
  const box = $('narrow'), f = box.elements;
  box.hidden = !box.hidden;
  $('open-narrow').setAttribute('aria-expanded', String(!box.hidden));
  if (box.hidden) return;
  box.reset();
  const left = $('q').value.replace(/(from|to|after|before|has):("[^"]*"|\S+)/gi, (_, k, v) => {
    k = k.toLowerCase(); if (k === 'has') f.has.checked = true; else f[k].value = v.replace(/"/g, ''); return '';
  });
  f.words.value = left.trim().replace(/\s+/g, ' ');
  f.from.focus();
});
$('narrow').addEventListener('submit', e => {
  e.preventDefault();
  const f = e.target.elements, part = k => f[k].value.trim() ? `${k}:${/\s/.test(f[k].value.trim()) ? `"${f[k].value.trim().replace(/"/g, '')}"` : f[k].value.trim()}` : '';
  $('q').value = [f.words.value.trim(), part('from'), part('to'), part('after'), part('before'), f.has.checked ? 'has:attachment' : ''].filter(Boolean).join(' ');
  e.target.hidden = true;
  if (at.view === 'files') { go({ view: '', kind: '', q: $('q').value, mail: '' }); } else search(true);
});

// ------------------------------------------------------------------------------- the rest

let cameFromList = false, clock = 0;
$('open-folders').append(icon('menu'));
$('open-narrow').append(icon('narrow'));
$('open-folders').addEventListener('click', () => folders(true));
$('shade').addEventListener('click', () => folders(false));
$('folders').addEventListener('click', e => {
  const a = e.target.closest('a');
  if (!a) return;
  $('q').value = '';
  folders(false);
  if (a.getAttribute('href') === (location.hash || '#')) { list.key = null; show(); }
});
$('rows').addEventListener('click', e => { if (e.target.closest('.row')) cameFromList = true; });
new IntersectionObserver(seen => { if (seen.some(s => s.isIntersecting)) fillList(); }, { root: $('list'), rootMargin: '800px' }).observe($('end'));
addEventListener('hashchange', () => { if (!$('app').hidden) show(); });
addEventListener('keydown', e => {
  if (e.key === 'Escape') { folders(false); $('narrow').hidden = true; }
  if (!['ArrowDown', 'ArrowUp'].includes(e.key) || e.altKey || e.ctrlKey || e.metaKey || at.view || !at.mail || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName) || document.querySelector('dialog')) return;
  const i = list.rows.findIndex(m => String(m.id) === at.mail), next = list.rows[i + (e.key === 'ArrowDown' ? 1 : -1)];
  if (i >= 0 && next && !$('reading').contains(document.activeElement)) { e.preventDefault(); history.replaceState(null, '', link({ mail: next.id })); show(); }
});

async function poll() {
  clearTimeout(clock);
  if (!document.hidden && !$('app').hidden) {
    const now = await ask('/api/state').catch(() => null);
    if (now && now.signed_in) {
      state = now;
      drawFolders();
      if (at.view === 'imports' && !at.mail) showImports();
      else if (now.mails !== list.mails && !at.view && !at.mail && !$('list').scrollTop && document.activeElement !== $('year') && (!now.doing.doing || !list.rows.length || Date.now() - list.since > 15000)) startList();
    } else if (now) return knock();
  }
  soon();
}
function soon() { clearTimeout(clock); clock = setTimeout(poll, state.doing && state.doing.doing ? 2500 : at.view === 'imports' ? 6000 : 60000); }
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });

async function start() {
  try { state = { ...state, ...await ask('/api/state') }; } catch (e) { $('door').hidden = false; $('door-wrong').textContent = e.message; setTimeout(start, 5000); return; }
  if (!state.signed_in) return knock();
  $('door').hidden = true;
  $('app').hidden = false;
  list.key = null;
  put($('reading'));
  show();
  soon();
}
start();
