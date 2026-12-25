// A walk through the page as a person would take it. look.py runs it in real browsers.
// Each part between two "////" lines is run by itself, and a picture is taken after it. What a part
// says with check() is the result. WORD and WRONG are put in by look.py.

//// always
window.t ||= (() => {
  const t = { errors: [], said: [], phone: innerWidth <= 700, narrow: innerWidth <= 1080 };
  addEventListener('error', e => t.errors.push(e.message || 'something did not load'));
  addEventListener('unhandledrejection', e => t.errors.push('' + e.reason));
  addEventListener('securitypolicyviolation', e => t.errors.push(`blocked: ${e.violatedDirective} ${e.blockedURI}`));
  t.wait = ms => new Promise(r => setTimeout(r, ms));
  // While the Mac's screen is asleep, Safari's engine moves nothing, and what slides in would never arrive.
  t.awake = (async () => {
    const before = document.timeline.currentTime, rules = document.styleSheets[0];
    await t.wait(400);
    const moves = document.timeline.currentTime > before;
    if (!moves) rules.insertRule('* { transition: none !important; }', rules.cssRules.length);
    return moves;
  })();
  t.until = async (what, f, ms = 15000) => {
    for (const end = performance.now() + ms; ;) {
      const v = await f();
      if (v) return v;
      if (performance.now() > end) throw new Error('waited in vain for ' + what);
      await t.wait(40);
    }
  };
  t.seen = el => !!el && getComputedStyle(el).visibility !== 'hidden' && el.getClientRects().length > 0;
  t.sideways = () => document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('#list, #reading, #wide, #folders')].some(el => t.seen(el) && el.scrollWidth > el.clientWidth + 1);
  t.head = () => $1('#list-head').innerText.replace(/\s+/g, ' ');
  t.settled = async () => { await t.wait(80); await t.until('the list', () => !$1('#rows').classList.contains('old')); await t.wait(80); };
  t.type = async words => { const q = $1('#q'); q.focus(); q.value = words; q.dispatchEvent(new Event('input', { bubbles: true })); await t.wait(620); await t.settled(); };
  t.frame = async () => {
    const f = await t.until('the email', () => $1('#reading iframe'));
    await t.until('its text', () => f.contentDocument && f.contentDocument.readyState === 'complete' && f.contentDocument.body && f.contentDocument.body.childNodes.length && f.clientHeight > 20);
    await t.wait(250);
    return f;
  };
  t.fits = f => { const r = f.contentDocument.documentElement; return r.scrollHeight <= f.clientHeight + 1 && r.scrollWidth <= f.clientWidth + 1; };
  t.folder = async name => {          // as a person: open the folders where they are behind a button, then choose
    if (t.narrow) { $1('#open-folders').click(); await t.wait(300); }
    const a = $all('#folders a, #folders button.plain').find(x => t.seen(x) && x.textContent.includes(name));
    a.click();
    await t.wait(300);
    return a;
  };
  t.close = async () => { if (t.phone) { $1('#reading .bar a').click(); await t.until('the list again', () => !document.body.classList.contains('one-open')); } };
  window.$1 = s => document.querySelector(s);
  window.$all = s => [...document.querySelectorAll(s)];
  return t;
})();
const { wait, until, seen } = t, check = (ok, what, detail) => t.said.push([!!ok, what, detail === undefined ? '' : '' + detail]);

//// a wrong password
if (!await t.awake) t.said.push([true, 'asleep', '']);
await until('the door', () => seen($1('#door')) && $1('#sign-in button').textContent);
$1('#password').value = WRONG; $1('#sign-in button').click();
await until('an answer', () => $1('#door-wrong').textContent);
check($1('#door-wrong').textContent === 'That is not the password.', 'a wrong password is told', $1('#door-wrong').textContent);
check(!seen($1('#app')), 'nothing of the archive shows');

//// the inbox
$1('#password').value = WORD; $1('#sign-in button').click();
await until('emails', () => $all('.row').length);
await t.settled();
check(t.head().includes('1,200 emails'), 'the list says how many there are', t.head().slice(0, 60));
check($all('.row').length >= 50 && seen($1('.row')), 'emails are listed', $all('.row').length);
check(!t.sideways(), 'nothing sticks out sideways');
check(seen($1('#folders')) === !t.narrow && seen($1('#open-folders')) === t.narrow, 'the folders are beside it, or behind their button');
check($1('#q').getBoundingClientRect().right <= innerWidth, 'the search box is on the screen');

//// further down the list
{
  const list = $1('#list'), before = $all('.row').length;
  list.scrollTop = list.scrollHeight;
  await until('more emails', () => $all('.row').length > before);
  list.scrollTop = 1500;
  await wait(400);
  t.kept = list.scrollTop;
  const top = list.getBoundingClientRect().top;
  t.chosen = $all('.row').find(r => r.getBoundingClientRect().top > top + 100);
  check(t.kept === 1500 && t.chosen, 'more come in when one goes on down', $all('.row').length);
}

//// an email
{
  const subject = t.chosen.querySelector('.what').textContent;
  t.chosen.click();
  const f = await t.frame();
  check($1('#reading h1').textContent === subject, 'the email chosen is shown', subject);
  check(t.fits(f), 'it is as high and wide as what it says', `${f.clientWidth}x${f.clientHeight}, inside ${f.contentDocument.documentElement.scrollWidth}x${f.contentDocument.documentElement.scrollHeight}`);
  check(f.contentDocument.body.innerText.trim().length > 20, 'its words are there');
  check(!t.sideways(), 'nothing sticks out sideways');
  check(seen($1('#list')) === !t.phone, 'the list is beside it, or behind it on a phone');
}

//// back to the list
{
  if (t.phone) $1('#reading .bar a').click(); else history.back();
  await until('the list', () => !location.hash.includes('mail'));
  await wait(400);
  check($1('#list').scrollTop === t.kept, 'the list is where it was', $1('#list').scrollTop);
  check(seen($1('#list')), 'the list is seen again');
}

//// a newsletter
{
  await t.type('from:slowkitchen');
  check(+t.head().match(/([\d,]+) emails/)[1].replace(',', '') > 10, 'a search by sender finds some', t.head().slice(0, 80));
  $1('.row').click();
  const f = await t.frame();
  await until('the notice', () => seen($1('.notice')));
  const from = f.contentWindow.performance.getEntriesByType('resource').map(r => r.name).filter(n => !n.startsWith(location.origin));
  check(!from.length, 'nothing is fetched from the internet', from.join(' '));
  check(t.fits(f), 'it fits', `${f.clientWidth}x${f.clientHeight}`);
  check(getComputedStyle(f.contentDocument.querySelector('td')).fontFamily !== '', 'its own style is kept');
}

//// its pictures from the internet
{
  const steps = history.length, f = $1('#reading iframe');
  $1('.notice button').click();
  await until('the pictures', () => f.contentWindow.location.search.includes('pictures=1') && f.contentDocument.readyState === 'complete' && f.contentDocument.images.length);
  await wait(300);
  check($1('.notice').hidden, 'the notice goes when they are asked for');
  check(history.length === steps, 'the way back is no longer for it');
  await t.close();
}

//// a search inside attachments
await t.type('warranty');
check(t.head().includes('162 emails') && $1('#list-head h1').textContent === 'Search', 'words inside attachments are found', t.head().slice(0, 80));
check($1('.row .inside') && $1('.row .inside').textContent === 'Found inside an attachment. ', 'it says where they were found');
check(!t.sideways(), 'nothing sticks out sideways');

//// search by person and date
{
  $1('#q').value = 'party';
  $1('#open-narrow').click();
  const f = $1('#narrow').elements;
  check(seen($1('#narrow')) && f.words.value === 'party', 'the words already typed are taken over');
  const box = $1('#narrow').getBoundingClientRect();
  check(box.left >= 0 && box.right <= innerWidth && box.bottom <= innerHeight, 'it is wholly on the screen', `${Math.round(box.left)} to ${Math.round(box.right)} of ${innerWidth}`);
  check([...f].every(e => { const r = e.getBoundingClientRect(); return r.left >= box.left && r.right <= box.right; }), 'its fields are inside it');
  f.words.value = ''; f.from.value = 'grandma june'; f.after.value = '2015-01-01'; f.before.value = '2020-01-01'; f.has.checked = true;
}

//// and what it finds
{
  $1('#narrow button').click();
  await wait(620); await t.settled();
  check($1('#q').value === 'from:"grandma june" after:2015-01-01 before:2020-01-01 has:attachment', 'it is written out in the search box', $1('#q').value);
  const years = $all('.row time').map(e => +e.textContent.match(/\d{4}/)[0]), who = new Set($all('.row .who').map(e => e.textContent));
  check(years.length && years.every(y => y >= 2015 && y < 2020) && who.size === 1 && who.has('Grandma June'), 'only what was asked for is listed', `${years.length} emails, ${Math.min(...years)} to ${Math.max(...years)}, ${[...who]}`);
}

//// pictures in an email
{
  $1('.row').click();
  await t.frame();
  await until('pictures', () => $all('.pictures img').length && $all('.pictures img').every(i => i.complete && i.naturalWidth) || $1('#reading iframe').contentDocument.images.length);
  check($all('.attached a').length, 'its files are listed', $all('.attached a').map(a => a.innerText.replace(/\s+/g, ' ')).join(', '));
  check(!t.sideways(), 'nothing sticks out sideways');
  await t.close();
}

//// a conversation
{
  await t.type('');
  await t.type('subject:"budget for next year"');
  if (!$all('.row').length) await t.type('budget for next year');
  $1('.row').click();
  await t.frame();
  t.talk = $all('.talk .row').length;
  const sheet = $all('.attached a')[0];
  check(sheet && sheet.innerText.includes('Budget'), 'the sheet sent with it is offered', sheet && sheet.href.replace(location.origin, ''));
  const r = await fetch(sheet.href);
  check(r.ok && (await r.blob()).size > 100, 'it can be fetched', `${r.status} ${r.headers.get('Content-Type')} ${r.headers.get('Content-Disposition')}`);
  const print = $all('.actions a').find(a => a.textContent === 'Print'), page = await fetch(print.href), save = await fetch($all('.actions a').find(a => a.textContent === 'Save email').href);
  check(page.ok && (await page.text()).includes('Budget for next year'), 'the page to print has its heading');
  check(save.ok && /attachment/.test(save.headers.get('Content-Disposition')), 'the email can be saved', save.headers.get('Content-Disposition'));
  await t.close();
}

//// one year
{
  await t.type('');
  const y = await until('the years', () => [...$1('#year').options].length > 5 && $1('#year'));
  y.value = '2012'; y.dispatchEvent(new Event('change', { bubbles: true }));
  await wait(100); await t.settled();
  check(t.head().includes('66 emails') && $all('.row time').every(e => e.textContent.includes('2012')), 'a year chosen shows that year', t.head().match(/[\d,]+ emails/));
}

//// the folders
{
  if (t.narrow) { $1('#open-folders').click(); await wait(400); }
  check(seen($1('#folders')) && $1('#folders').getBoundingClientRect().left >= 0, 'they are seen');
  check($all('#folders .account').length === 3, 'every address has its own', $all('#folders .account > div .name').map(e => e.textContent).join(', '));
  check(!t.sideways(), 'nothing sticks out sideways');
}

//// a folder
{
  const inbox = $all('#folders li a').find(a => a.innerText.includes('Travel'));
  const count = inbox.querySelector('.count').textContent;
  inbox.click();
  await wait(100); await t.settled();
  check(t.head().startsWith('Travel') && t.head().includes(`${count} emails`), 'it lists what is in it', t.head().slice(0, 30));
  check(seen($1('#folders')) === !t.narrow, 'the folders go away again where there is no room');
}

//// the files
{
  await t.folder('Files');
  await until('files', () => $all('.file').length);
  check(/^361 files/.test($1('#wide .soft').textContent), 'each is listed once', $1('#wide .soft').textContent);
  $all('.kinds a').find(a => a.textContent === 'Spreadsheets').click();
  await until('spreadsheets only', () => $all('.file').length && $all('.file .name').every(a => /xlsx/.test(a.textContent)));
  const many = $all('.file button').find(b => /emails/.test(b.textContent));
  many.click();
  await until('its emails', () => $all('.which .row').length);
  check($all('.which .row').length === parseInt(many.textContent), 'the emails that had it are listed', many.textContent);
  check(!t.sideways(), 'nothing sticks out sideways');
}

//// the imports
{
  await t.folder('Imports');
  await until('the reports', () => $all('#wide .good').length === 5);
  check($1('#wide').innerText.includes('EmailArchive/exports'), 'it says how to put emails in');
  check($all('.numbers').some(n => /278\s+in the export\s+29\s+new\s+237\s+already here\s+12\s+spam, left out/.test(n.innerText)), 'the second export of the same mail is accounted for');
  const all = $all('#wide a').find(a => a.textContent === 'List of every email'), r = await fetch(all.href);
  check(r.ok && (await r.text()).split('\n').length > 300, 'the list of every email is there', r.headers.get('Content-Type'));
  check(!t.sideways(), 'nothing sticks out sideways');
}

//// what the reports say
{
  // The originals are deleted on the strength of the green line. So it is asked with reports made up here.
  const real = window.fetch, fine = { id: 1, account: 'ann', export: 'a.zip', files: 1, size: 9, finished: 1, there: true, read: 5, new: 3, held: 1, again: 1, spam: 0, unreadable: 0, notes: [], other: [] };
  const cases = [['all is well', {}, true], ['with other files in it', { other: ['a.jpg'] }, true], ['some left out as spam', { read: 6, spam: 1 }, true], ['no email in it', { read: 0, new: 0, held: 0, again: 0, other: ['x'] }, false],
    ['a note', { notes: ['Part 2 of this export is not there'] }, false], ['one that was not readable', { read: 6, unreadable: 1 }, false], ['damaged', { fault: 'it is damaged' }, false], ['numbers that do not add up', { read: 6 }, false]];
  window.fetch = async (url, ...more) => {
    if (!String(url).startsWith('/api/imports')) return real(url, ...more);
    const all = await (await real(url, ...more)).json();
    return new Response(JSON.stringify({ ...all, done: cases.map(([name, what]) => ({ ...fine, ...what, export: name })) }), { headers: { 'Content-Type': 'application/json' } });
  };
  await t.folder('Files'); await t.folder('Imports');
  const cards = await until('them', () => { const c = $all('#wide .card').filter(c => cases.some(([name]) => c.querySelector('b')?.textContent === name)); return c.length === cases.length && c; });
  cards.forEach((c, n) => check(!!c.querySelector('.good') === cases[n][2] && !!c.querySelector('p.bad, .numbers .bad') !== cases[n][2], `${cases[n][0]}: ${cases[n][2] ? 'green' : 'not green'}`, (c.querySelector('p.good, p.bad') || {}).textContent));
  window.fetch = real;
  await t.folder('Files'); await t.folder('Imports');
  await until('the real ones', () => $all('#wide .good').length === 5);
}

//// changing the password
{
  await t.folder('Change password');
  const box = $1('dialog'), f = box.querySelector('form').elements;
  f.old.value = WORD; f.new.value = 'one made up word'; f.again.value = 'another made up word';
  box.querySelector('[type=submit]').click();
  await wait(200);
  check(box.open && box.innerText.includes('The two new ones are not the same.'), 'two that differ are told');
  const r = box.getBoundingClientRect();
  check(r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight, 'it is wholly on the screen');
}

//// the arrow keys
{
  $all('dialog button').find(b => b.textContent === 'Cancel').click();
  await wait(100);
  check(!$1('dialog'), 'Cancel closes it');
  location.hash = '#';
  await wait(200); await t.settled();
  document.activeElement.blur();          // as a real click on an email does
  $1('.row').click();
  await t.frame();
  const first = location.hash, steps = history.length;
  document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
  await wait(300); await t.frame();
  check(location.hash !== first && $1('#reading h1').textContent === $all('.row')[1].querySelector('.what').textContent, 'they go to the next email', $1('#reading h1').textContent);
  check(history.length === steps, 'without making the way back longer');
  await t.close();
}

//// signing out
{
  check(!t.errors.length, 'the browser had nothing to complain about', t.errors.join(' | '));
  const r = await fetch('/api/sign-out', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  check(r.ok && (await fetch('/api/list')).status === 401, 'nothing is shown after it');
}
