// Reads a page as a person sees it. Goes through open shadow roots and slots. Runs inside the page, so its answers are only as honest as the page.
const PRESSED = new Set(['button', 'submit', 'checkbox', 'radio', 'image', 'reset', 'file', 'color', 'range']);
const ACTIVE = 'a[href],area[href],button,input,textarea,select,summary,[contenteditable=""],[contenteditable=true],[onclick],' +
  ['button', 'link', 'checkbox', 'radio', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'option', 'switch', 'combobox', 'textbox', 'searchbox', 'treeitem', 'slider'].map(r => `[role=${r}]`).join();
const DIALOG = 'dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]';
const ROW = 'tr,li,article,[role=row],[role=listitem],[role=article],fieldset';
const SECTION = 'section,article,main,table,[role=main]', FIELDS = 'input,textarea,select';
const TICKS = 'time,marquee,[role=timer],[role=marquee]';
const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'HEAD', 'IFRAME', 'OBJECT', 'CANVAS']);
const tidy = s => String(s || '').replace(/\s+/g, ' ').trim();
const up = e => e.assignedSlot || e.parentElement || (e.getRootNode() instanceof ShadowRoot ? e.getRootNode().host : null);
const above = (e, css) => { for (; e; e = up(e)) if (e.matches(css)) return e; return null; };
const inside = (e, outer) => { for (; e; e = up(e)) if (e === outer) return true; return false; };
const flat = e => e.shadowRoot ? e.shadowRoot.childNodes : e.tagName === 'SLOT' && e.assignedNodes().length ? e.assignedNodes() : e.childNodes;
const deep = (e, css) => [...flat(e)].filter(n => n.nodeType === 1).flatMap(n => [...(n.matches(css) ? [n] : []), ...deep(n, css)]);

function visible(e) {
  const s = getComputedStyle(e);
  if (s.display === 'contents') return true;
  if (!e.checkVisibility({opacityProperty: true, visibilityProperty: true}) || parseFloat(s.fontSize) < 3) return false;
  const r = e.getBoundingClientRect();
  if ((r.width <= 1 || r.height <= 1) && (s.overflow !== 'visible' || s.clipPath !== 'none' || s.clip !== 'auto')) return false;
  return r.right + scrollX >= 0 && r.bottom + scrollY >= 0;
}

// the text of a part, line by line. `still`: what only ticks is left out, unless this thing is in it. Of messages that change by themselves (aria-live) only a time of day: every other number can be an amount or an account
function words(e, most = 4000, still = null) {
  let out = '';
  (function go(n) {
    if (out.length > most) return;
    if (n.nodeType === 3) { out += n.data.replace(/\s+/g, ' '); return; }
    if (n.nodeType !== 1 || SKIP.has(n.tagName) || !visible(n)) return;
    if (still && !inside(still, n) && n.matches(TICKS)) return;
    if (still && !inside(still, n) && n.matches('[aria-live]') && !deep(n, FIELDS).length) { out += '\n' + words(n, most).replace(/\b\d{1,2}:\d{2}(:\d{2})?\b/g, '') + '\n'; return; }
    if (n.tagName === 'IMG') { out += ' ' + (n.alt || '') + ' '; return; }
    if (n.tagName === 'BR') { out += '\n'; return; }
    const block = !/^(inline|contents)/.test(getComputedStyle(n).display), drawn = at => (/^"(.*)"/.exec(getComputedStyle(n, at).content) || ['', ''])[1];
    if (block) out += '\n';
    out += drawn('::before');
    for (const c of flat(n)) go(c);
    out += drawn('::after');
    if (block) out += '\n';
  })(e);
  return out.split('\n').map(tidy).filter(Boolean).join('\n').slice(0, most);
}

function kind(e) {
  const tag = e.tagName.toLowerCase(), type = (e.type || '').toLowerCase(), role = (e.getAttribute('role') || '').split(' ')[0];
  if (tag === 'input' && type === 'file') return 'file';
  if (tag === 'input' && (type === 'checkbox' || type === 'radio')) return type;
  if (tag === 'select') return 'choice';
  if (tag === 'textarea' || e.isContentEditable || tag === 'input' && !PRESSED.has(type)) return 'field';
  if (role === 'textbox' || role === 'searchbox') return 'field';
  if (role === 'switch' || role.startsWith('menuitem') || role === 'treeitem') return role === 'switch' ? 'checkbox' : 'menu';
  if (['checkbox', 'radio', 'tab', 'option', 'button', 'link'].includes(role)) return role;
  if ((tag === 'a' || tag === 'area') && !/^\s*javascript:/i.test(e.getAttribute('href') || 'javascript:')) return 'link';
  return 'button';
}

// everything a person can read on it, the clearest first
function names(e, k) {
  const root = e.getRootNode();
  const by = (e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean).map(i => root.getElementById && root.getElementById(i)).filter(Boolean).map(x => words(x, 300));
  const labels = [...(e.labels || [])].map(x => words(x, 300));
  const all = ['field', 'choice', 'file', 'checkbox', 'radio'].includes(k)
    ? [...labels, ...by, e.getAttribute('aria-label'), e.placeholder, e.title, k === 'checkbox' || k === 'radio' ? words(e, 500) : '']
    : [words(e, 500), ...by, ...labels, e.tagName === 'INPUT' ? e.value || {submit: 'Submit', reset: 'Reset'}[e.type] : '', e.getAttribute('aria-label'), e.title, e.alt, ...[...e.querySelectorAll('svg title')].map(t => t.textContent)];
  return [...new Set(all.map(s => String(s || '').trim()).filter(Boolean))];
}

// Fields that only the owner fills. `once` remembers what was a password field, also after "show password" (the script SHOWN in browser.py notes it when nobody looks)
const hints = e => [e.getAttribute('autocomplete'), e.getAttribute('name'), e.id].filter(Boolean).join(' ');
const SECRET = /pass(?!enger|age|port)|pwd|kennwort|one-?time|\botp|otp\b|2fa|totp|mfa|cvc|cvv|csc\b|card-?_?(num|no)|cc-|\biban|(^|[^a-z])(pin|tan)([^a-z]|$)/i;
const SECRET_NAME = /passw|passcode|passphrase|kennwort|mot de passe|contrase|senha|wachtwoord|has\u0142o|\u043f\u0430\u0440\u043e\u043b|\u5bc6\u7801|\u30d1\u30b9\u30ef\u30fc\u30c9|\b(pin|tan)\b|card number|kartennummer|\bcv[vc]|(?<!(post|postal|zip|country|area|promo|discount|voucher|coupon|colou?r|product|item)[ -]?)code\b|\botp\b|2fa|\biban\b/i;
const once = window.__once = window.__once || new Set();
function secret(e) {
  if (e.tagName !== 'INPUT' && e.tagName !== 'TEXTAREA') return false;
  if (e.type === 'password') [e, e.name, e.id].filter(Boolean).forEach(x => once.add(x));
  const few = e.maxLength === 1 || /numeric|decimal/.test(e.inputMode) && e.maxLength > 2 && e.maxLength < 9 && !/postal|bday/.test(e.autocomplete);  // boxes for the digits of a code
  return [e, e.name, e.id].some(x => x && once.has(x)) || few || SECRET.test(hints(e)) || names(e, 'field').some(n => SECRET_NAME.test(n));
}
const card = () => [...document.querySelectorAll('input')].some(x => /cc-num|cc-csc|cvc|cvv|card-?_?num/i.test(hints(x)));
const content = e => e.isContentEditable ? words(e, 2000) : e.tagName === 'SELECT' ? [...e.selectedOptions].map(o => tidy(o.text)).join(', ') : e.tagName === 'INPUT' || e.tagName === 'TEXTAREA' ? String(e.value || '') : '';
const off = e => !!e.disabled || e.getAttribute('aria-disabled') === 'true';

// all fields, also the hidden ones: a yes is for them as well. `hidden` is not told in the question
const fieldsOf = (all, form) => all.map(e => {
  const k = kind(e), sent = e.type === 'hidden' || k === 'button', on = e.checked || e.ariaChecked === 'true' || e.ariaPressed === 'true' ? 'yes' : '';
  return {name: tidy(names(e, k)[0] || e.name).slice(0, 60), hidden: sent || !!form && e.form !== form, filled: !!e.value,
    value: sent ? `${e.name}=${e.value} ${on}` : secret(e) ? '' : k === 'checkbox' || k === 'radio' ? on : content(e) || on};
});

// A form that only looks something up: GET, and one visible text field that is meant for a search. Returns the address with what is visible in it. Hidden fields are never sent, whatever they hold
function lookup(form, by) {
  if ((form.getAttribute('method') || 'get').toLowerCase() !== 'get' || by && (by.hasAttribute('formaction') || by.hasAttribute('formmethod'))) return null;
  const all = [...form.elements].filter(x => ['field', 'choice', 'checkbox', 'radio', 'file'].includes(kind(x)) && x.type !== 'hidden' && visible(x)), text = all.filter(x => kind(x) === 'field');
  if (text.length !== 1 || !text[0].name || secret(text[0]) || ['email', 'tel'].includes(text[0].type) || all.some(x => kind(x) === 'file')) return null;
  if (!(text[0].type === 'search' || text[0].getAttribute('role') === 'searchbox' || above(form, '[role=search],search'))) return null;
  const u = new URL(form.getAttribute('action') || location.href, document.baseURI);
  u.search = new URLSearchParams(all.filter(x => x.name && (!['checkbox', 'radio'].includes(x.type) || x.checked)).map(x => [x.name, x.value]));
  u.hash = '';
  return {address: u.href, text: text[0].value};
}

// what it is and where it stands
function facts(e) {
  const c = e.tagName === 'LABEL' && e.control ? e.control : e, k = kind(c), form = c.form || above(c, 'form'), dialog = above(e, DIALOG), row = above(e, ROW), near = dialog || above(e, 'main,[role=main]') || document.body;
  const sends = x => (x.tagName === 'BUTTON' || x.tagName === 'INPUT') && (x.type === 'submit' || x.type === 'image');
  const press = !!form && sends(c), from = press ? c : form && [...form.elements].find(sends);
  return {
    kind: k, names: names(c, k), secret: secret(c), value: k === 'field' && !secret(c) ? content(c).slice(0, 2000) : '', href: k === 'link' && typeof c.href === 'string' ? c.href : '',
    search: form && (press || k === 'field') ? lookup(form, press ? c : null) : null, dialog: !!dialog, banner: !!dialog && !form && !deep(dialog, FIELDS + ',form,iframe,[contenteditable]').length,
    text: words(dialog || form || above(e, SECTION) || document.body), around: words(near, 5e5, e), fields: fieldsOf([...new Set([...(form ? form.elements : []), ...deep(near, FIELDS + ',button,[aria-checked],[aria-pressed]')])], form), cards: card(), near: row ? tidy(words(row, 200)).slice(0, 100) : '',
    form: form && {method: ((from && from.getAttribute('formmethod')) || form.getAttribute('method') || 'get').toLowerCase(), action: from && from.getAttribute('formaction') ? from.formAction : new URL(form.getAttribute('action') || location.href, document.baseURI).href, button: from ? names(from, 'button') : []},
    url: location.href, title: document.title};
}

// A click goes to the middle. What lies there can be a button inside of the thing, or the thing lies inside of a link.
function target(e) {
  const out = [facts(e)], r = e.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
  let hit = document.elementFromPoint(x, y);
  for (let next; hit && hit.shadowRoot && (next = hit.shadowRoot.elementFromPoint(x, y)) && next !== hit;) hit = next;
  const inner = hit && above(hit, ACTIVE), outer = up(e) && above(up(e), ACTIVE);
  if (inner && inner !== e && inside(inner, e)) out.push(facts(inner));
  if (outer) out.push(facts(outer));
  return out;
}

function focused() {
  let e = document.activeElement;
  while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
  return !e || e === document.body || e === document.documentElement ? null : e;
}

// The whole page: things to click and fill, and its text without what stands on buttons and menus of links
function walk() {
  const nodes = [], things = [], lines = [], dialogs = [], has = focused();
  let line = '', links = [], count = 0;
  const flush = main => {
    const t = tidy(line);
    if (t && t !== '|' && !links.includes(t)) lines.push([t, main]);
    line = ''; links = [];
  };
  const add = (e, c, k, at) => {
    const row = above(e, ROW), hide = k === 'field' && secret(c), is = (a, v = 'true') => c.getAttribute(a) === v;
    nodes.push(e);
    things.push({kind: k, name: tidy(names(c, k)[0]).slice(0, 200), value: hide || k !== 'choice' && k !== 'field' ? '' : content(c).slice(0, 400), filled: hide && !!c.value, main: at.main, dialog: at.dialog, href: k === 'link' ? c.href || '' : '',
      marks: [off(c) && 'greyed out', hide && 'secret, the owner fills it', (c.checked || is('aria-checked')) && 'on', is('aria-selected') && 'chosen', is('aria-expanded') && 'open', has === c && 'focused'].filter(Boolean),
      near: row ? tidy(words(row, 200)).slice(0, 80) : '', options: k === 'choice' ? [...(c.options || [])].slice(0, 12).map(o => tidy(o.text).slice(0, 40)) : []});
  };
  if (document.documentElement) (function go(n, at) {
    if (++count > 60000) return;
    if (n.nodeType === 3) { if (!at.quiet) line += n.data.replace(/\s+/g, ' '); return; }
    if (n.nodeType !== 1 || SKIP.has(n.tagName) || n.tagName === 'svg') return;
    if (n.tagName === 'INPUT' && n.type === 'file') return add(n, n, 'file', at);  // often hidden behind a button
    if (n.tagName === 'INPUT' && n.type === 'hidden' || !visible(n)) return;
    if (n.tagName === 'BR') return flush(at.main);
    const s = getComputedStyle(n), block = !/^(inline|contents)/.test(s.display), cell = /^T[DH]$/.test(n.tagName), here = {...at};
    if (n.matches('main,[role=main],article')) here.main = true;
    if (cell) line += line.trim() ? ' | ' : ''; else if (block) flush(at.main);
    if (n.matches(DIALOG)) { dialogs.push(tidy(n.getAttribute('aria-label') || words(n, 200)).slice(0, 100)); here.dialog = dialogs.length; here.main = true; }
    if (/^H[1-6]$/.test(n.tagName) || n.getAttribute('role') === 'heading') { const t = tidy(words(n, 300)); if (t && !at.quiet) lines.push(['# ' + t, here.main]); here.quiet = true; }
    if (n.matches(ACTIVE)) {
      const k = kind(n);
      add(n, n, k, here);
      if (k === 'link') links.push(tidy(words(n, 500))); else here.quiet = true;
      here.thing = true;
    } else if (n.tagName === 'LABEL' && n.control) {
      if (['checkbox', 'radio'].includes(n.control.type) && !visible(n.control)) add(n, n.control, n.control.type, here);
    } else if (s.cursor === 'pointer' && !here.thing && !n.querySelector(ACTIVE) && tidy(words(n, 200))) { add(n, n, 'button', here); here.thing = here.quiet = true; }
    for (const c of flat(n)) go(c, here);
    if (block && !cell) flush(here.main);
  })(document.body || document.documentElement, {main: false, quiet: false, dialog: 0, thing: false});
  flush(false);
  return {nodes, data: {things, lines, dialogs, cards: card()}};
}
