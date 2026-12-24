'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs } = require('./ui_support.cjs');

const scrolls = new WeakMap();
const { setAttribute, getAttribute } = FakeEl.prototype;
const booleanAttrs = ['hidden', 'disabled'];
FakeEl.prototype.setAttribute = function (name, value) {
  setAttribute.call(this, name, value);
  if (booleanAttrs.includes(name)) this[name] = true;
  if (name === 'class') this.className = String(value);
};
FakeEl.prototype.getAttribute = function (name) {
  if (booleanAttrs.includes(name)) return this[name] ? '' : null;
  if (name === 'class' && this.className) return this.className;
  return getAttribute.call(this, name);
};
FakeEl.prototype.removeAttribute = function (name) {
  delete this.attrs[name];
  if (booleanAttrs.includes(name)) this[name] = false;
  if (name === 'class') this.className = '';
};
FakeEl.prototype.append = function (...nodes) { nodes.forEach(node => this.appendChild(node)); };
FakeEl.prototype.scrollIntoView = function (options) { scrolls.get(this)?.push([this, options]); };
for (const [property, attribute] of [['title', 'title'], ['ariaLabel', 'aria-label'],
  ['ariaPressed', 'aria-pressed'], ['role', 'role']]) {
  Object.defineProperty(FakeEl.prototype, property, {
    get() { return this.getAttribute(attribute); },
    set(value) { this.setAttribute(attribute, value); },
  });
}
Object.defineProperty(FakeEl.prototype, 'dataset', {
  get() {
    const attr = key => 'data-' + key.replace(/[A-Z]/g, ch => '-' + ch.toLowerCase());
    return new Proxy({}, {
      get: (_, key) => this.getAttribute(attr(key)) ?? undefined,
      set: (_, key, value) => { this.setAttribute(attr(key), value); return true; },
      deleteProperty: (_, key) => { this.removeAttribute(attr(key)); return true; },
    });
  },
});
Object.defineProperty(FakeEl.prototype, 'textContent', {
  get() { return (this.text ?? '') + this.children.map(child => child.textContent).join(''); },
  set(value) { this.text = String(value); this.children = []; },
});
// FakeEl has no HTML parser. Retain the source separately so that innerHTML
// cannot masquerade as literal text, while permitting the standard empty clear.
Object.defineProperty(FakeEl.prototype, 'innerHTML', {
  get() { return this.markup ?? ''; },
  set(value) { this.textContent = ''; this.markup = String(value); },
});

function tr(key, values = {}) {
  assert.equal(typeof CATALOG[key], 'string', 'missing dictionary entry ' + key);
  return CATALOG[key].replace(/\{(\w+)\}/g, (_, name) => {
    assert.ok(Object.hasOwn(values, name), key + ': missing ' + name);
    return values[name];
  });
}
const text = (key, values) => tr('playlist.' + key, values);
const [A, B, C] = ['a', 'b', 'c'].map(ch => ch.repeat(64));
const song = (key, extra = {}) => ({
  key, title: 'Song ' + key[0], status: 'ready', current: false, canOpen: true, ...extra,
});
const standard = [song(A), song(B), song(C)];
const listView = (items = standard, extra = {}) => ({
  available: true, loaded: true, failed: false, count: items.length, max: 9, items, ...extra,
});
const editView = (extra = {}) => ({
  canEdit: true, busy: false, note: null, canPick: true, picking: false,
  pickResult: null, libraryAddable: [], libraryInList: [], ...extra,
});
const libItem = (id, extra = {}) => ({
  id, key: id, title: 'Library ' + id[0], seconds: 42, bytes: 500,
  valid: true, stale: false, current: false, canOpen: true, canDelete: true, deleteBlock: null, ...extra,
});
const libraryView = (extra = {}) => ({
  open: true, loading: false, failed: false, count: 2, totalBytes: 1000, warn: false,
  warnBytes: 2000, canClose: true, busy: false, note: null, confirm: null,
  items: [libItem(A, { stale: true }), libItem(B)], ...extra,
});
const playlistMethods = ['playlistSelect', 'playlistMoveBy', 'playlistRemove',
  'playlistPick', 'playlistDismiss', 'playlistAdd'];

async function boot(t, mock) {
  const h = await cs.boot({ texts: CATALOG });
  t.after(() => h.core.dispose());
  const els = parseHtml(HTML);
  const scrolled = [];
  const doc = {
    getElementById: id => els[id] ?? null,
    createElement(tag) {
      const el = new FakeEl('', tag, {});
      scrolls.set(el, scrolled);
      return el;
    },
  };
  const calls = [];
  const extra = { playlist: listView(), playlistEdit: editView(), playlistNote: null, library: null };
  const core = mock ? {
    getView: () => ({ ...h.core.getView(), ...extra }),
    getPosition: () => h.core.getPosition(),
    subscribe: fn => h.core.subscribe(fn),
  } : h.core;
  if (mock) {
    for (const name of [...playlistMethods, ...Object.values(Ui.LIBRARY_CORE_API)]) {
      core[name] = (...args) => {
        calls.push([name, ...args]);
        return mock.reject === name ? Promise.reject(new Error(name)) : Promise.resolve();
      };
    }
  }
  const raf = new FakeRaf();
  const ui = Ui.createUi({ document: doc, core, StemCore: cs.Core,
    raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  t.after(() => ui.destroy());
  if (mock) await h.poll(cs.st('A', { select_id: 0, name: null }));
  function el(id) {
    assert.ok(els[id], 'missing #' + id);
    return els[id];
  }
  return {
    h, el, calls, scrolled,
    rows: () => el('playlist-list').children,
    libRows: () => el('library-list').children,
    set(view) { Object.assign(extra, view); ui.render(); },
  };
}

const hasClass = (el, cls) => el.className.split(/\s+/).includes(cls);
function parts(el, cls) { return el.descendants().filter(node => hasClass(node, cls)); }
function part(el, cls) {
  const matches = parts(el, cls);
  assert.equal(matches.length, 1, cls);
  return matches[0];
}
const keyOf = row => row.getAttribute('data-key');
const keysOf = x => x.rows().map(keyOf);
const selected = x => x.rows().filter(row => row.getAttribute('data-selected') === 'true').map(keyOf);
function choose(x, key) {
  const row = x.rows().find(node => keyOf(node) === key);
  assert.ok(row, 'no row for ' + key);
  assert.equal(part(row, 'playlist-name').click(), true);
}
function message(x, id, expected) {
  const el = x.el(id);
  assert.equal(el.hidden, expected === null, id);
  if (expected !== null) assert.equal(el.textContent, expected, id);
}

// Parse the served static tags separately: parseHtml only keeps elements with IDs
// and does not retain nesting or their text.
function sideHtml() {
  const match = /<aside\b([^>]*\bid="side"[^>]*)>([\s\S]*?)<\/aside>/i.exec(HTML);
  assert.ok(match, 'missing aside#side');
  return { open: '<aside' + match[1] + '>', body: match[2].replace(/<!--[\s\S]*?-->/g, '') };
}
const decode = value => value.replace(/&(amp|lt|gt|quot|#x27|#39);/g, (_, name) =>
  ({ amp: '&', lt: '<', gt: '>', quot: '"', '#x27': "'", '#39': "'" })[name]);
function attributes(tag) {
  return Object.fromEntries(Array.from(tag.matchAll(/\s+([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g),
    ([, key, double, single, bare]) => [key, decode(double ?? single ?? bare ?? '')]));
}
function staticNode(body, tag, id) {
  const openings = Array.from(body.matchAll(/<([a-z][\w-]*)\b[^>]*>/gi));
  const matches = openings.filter(open => id ? attributes(open[0]).id === id :
    open[1] === tag && !Object.hasOwn(attributes(open[0]), 'id'));
  assert.equal(matches.length, 1, id ?? tag);
  const [open] = matches;
  assert.equal(open[1], tag, id);
  const start = open.index + open[0].length;
  const boundaries = new RegExp('</?' + tag + '(?=\\s|>)[^>]*>', 'gi');
  boundaries.lastIndex = start;
  let depth = 1;
  for (let next = boundaries.exec(body); next; next = boundaries.exec(body)) {
    depth += next[0].startsWith('</') ? -1 : 1;
    if (depth === 0) {
      return { attrs: attributes(open[0]), content: body.slice(start, next.index), index: open.index };
    }
  }
  assert.fail('unclosed ' + (id ?? tag));
}

// D1 rows in the order specified. Boolean attributes concern their presence.
const staticRows = [
  ['D1.01', 'h2', null, {}, 'title'],
  ['D1.02', 'p', 'playlist-message', { role: 'alert', hidden: true }, ''],
  ['D1.03', 'p', 'playlist-result', { role: 'status', hidden: true }, ''],
  ['D1.04', 'button', 'playlist-dismiss', { hidden: true, 'data-icon': 'close' }, 'dismiss'],
  ['D1.05', 'p', 'playlist-empty', { hidden: true }, ''],
  ['D1.06', 'ol', 'playlist-list', {}, ''],
  ['D1.07', 'div', 'playlist-tools', { role: 'group' }, null, 'tools'],
  ['D1.08a', 'button', 'playlist-up', { disabled: true, 'data-icon': 'up' }, 'up', 'up_aria'],
  ['D1.08b', 'button', 'playlist-down', { disabled: true, 'data-icon': 'down' }, 'down', 'down_aria'],
  ['D1.08c', 'button', 'playlist-remove', { disabled: true, 'data-icon': 'close' }, 'remove', 'remove_aria'],
  ['D1.09', 'p', 'playlist-picking', { role: 'status', hidden: true }, 'picking'],
  ['D1.10', 'button', 'playlist-pick', { disabled: true, 'data-icon': 'plus' }, 'pick'],
];
function assertStaticLabel(attrs, key) {
  assert.equal(attrs['data-i18n-aria-label'], 'playlist.' + key);
  assert.equal(attrs['aria-label'], text(key));
}
for (const [number, tag, id, expected, label, aria] of staticRows) {
  test(number + ' static ' + (id ?? tag), () => {
    const { body } = sideHtml();
    const { attrs, content } = staticNode(body, tag, id);
    for (const name of ['hidden', 'disabled']) {
      assert.equal(Object.hasOwn(attrs, name), expected[name] === true, name);
    }
    for (const [name, value] of Object.entries(expected)) {
      if (typeof value !== 'boolean') assert.equal(attrs[name], value, name);
    }
    if (label === '') assert.equal(content.trim(), '');
    if (label) {
      assert.equal(attrs['data-i18n'], 'playlist.' + label);
      assert.ok(!content.includes('<'), 'label contains markup');
      assert.equal(decode(content.trim()), text(label));
    }
    if (aria) assertStaticLabel(attrs, aria);
  });
}
test('D1.11 aside initially hidden and named', () => {
  const attrs = attributes(sideHtml().open);
  assert.ok(Object.hasOwn(attrs, 'hidden'));
  assertStaticLabel(attrs, 'title');
});
test('D1.12 aside order and tools containment', () => {
  const { body } = sideHtml();
  let previous = -1;
  for (const [, tag, id] of staticRows) {
    const { index } = staticNode(body, tag, id);
    assert.ok(index > previous, id);
    previous = index;
  }
  const tools = staticNode(body, 'div', 'playlist-tools').content;
  for (const id of ['playlist-up', 'playlist-down', 'playlist-remove']) staticNode(tools, 'button', id);
});

for (const [screen, available, shown] of [
  ['connecting', false, false], ['connecting', true, false],
  ['offline', false, false], ['offline', true, false],
  ['fatal', false, false], ['fatal', true, false],
  ['select', false, false], ['select', true, true],
  ['wait', false, false], ['wait', true, true],
  ['main', false, false], ['main', true, true],
]) {
  test(`D2.01 side matrix ${screen} available=${available}`, async t => {
    const x = await boot(t, {});
    x.set({ screen, playlist: available ? listView() :
      listView([], { available: false, loaded: false, max: null }) });
    assert.equal(x.el('side').hidden, !shown);
  });
}
for (const field of ['playlist', 'playlistEdit']) {
  test('D2.02 missing ' + field + ' hides the side', async t => {
    const x = await boot(t, {});
    assert.equal(x.el('side').hidden, false);
    x.set({ [field]: undefined });
    assert.equal(x.el('side').hidden, true);
  });
}

test('D3.01 row order, attributes and three children', async t => {
  const x = await boot(t, {});
  x.set({ playlist: listView([song(B, { current: true }), song(C), song(A)]) });
  assert.deepEqual(keysOf(x), [B, C, A]);
  for (const [index, row] of x.rows().entries()) {
    assert.equal(row.tag, 'li');
    assert.ok(hasClass(row, 'playlist-row'));
    assert.equal(row.getAttribute('data-status'), 'ready');
    assert.equal(row.getAttribute('data-current'), index === 0 ? 'true' : 'false');
    assert.equal(row.getAttribute('data-selected'), 'false');
    assert.equal(row.children.length, 3);
    for (const [i, tag, cls] of [[0, 'button', 'playlist-open'], [1, 'button', 'playlist-name'], [2, 'span', 'playlist-status']]) {
      assert.equal(row.children[i].tag, tag);
      assert.ok(hasClass(row.children[i], cls), cls);
    }
  }
});

test('D3.02 open only when enabled and forwards the row key once', async t => {
  const x = await boot(t, {});
  x.set({ playlist: listView([song(A, { canOpen: false }), song(B)]) });
  const [a, b] = x.rows().map(row => part(row, 'playlist-open'));
  assert.equal(a.disabled, true);
  assert.equal(a.click(), false);
  assert.equal(b.disabled, false);
  assert.equal(b.getAttribute('data-icon'), 'play');
  assert.equal(b.textContent, '');
  assert.equal(b.getAttribute('aria-label'), text('open_aria', { name: 'Song b' }));
  assert.equal(b.click(), true);
  assert.deepEqual(x.calls, [['playlistSelect', B]]);
});

test('D3.03 name, untitled, title and pressed; selection alone never opens', async t => {
  const x = await boot(t, {});
  const literal = '<b>Title & text</b>';
  x.set({ playlist: listView([
    song(A, { title: literal }), song(B, { title: null, status: 'missing', canOpen: false }),
  ]) });
  const [a, b] = x.rows().map(row => part(row, 'playlist-name'));
  for (const [button, name] of [[a, literal], [b, tr('library.untitled')]]) {
    assert.equal(button.textContent, name);
    assert.equal(button.children.length, 0);
    assert.equal(button.title, name);
    assert.equal(button.disabled, false);
    assert.equal(button.getAttribute('aria-pressed'), 'false');
  }
  assert.equal(part(x.rows()[1], 'playlist-open').getAttribute('aria-label'),
    text('open_aria', { name: tr('library.untitled') }));
  choose(x, A);
  choose(x, B);
  assert.equal(a.getAttribute('aria-pressed'), 'false');
  assert.equal(b.getAttribute('aria-pressed'), 'true');
  assert.deepEqual(x.calls, []);
});

test('D3.04 two name clicks and dblclick forward one open', async t => {
  const x = await boot(t, {});
  const a = part(x.rows()[0], 'playlist-name');
  a.click();
  assert.equal(part(x.rows()[0], 'playlist-name'), a);
  a.click();
  assert.deepEqual(x.calls, []);
  a.fire('dblclick');
  assert.deepEqual(x.calls, [['playlistSelect', A]]);
});

for (const [status, label, ready] of [
  ['ready', 'status_ready', true], ['needs_split', 'status_needs_split', false],
  ['missing', 'status_missing', false],
]) {
  test('D3.05 status ' + status, async t => {
    const x = await boot(t, {});
    x.set({ playlist: listView([song(A, { status, canOpen: status !== 'missing' })]) });
    const row = x.rows()[0];
    const mark = part(row, 'playlist-status');
    assert.equal(row.getAttribute('data-status'), status);
    assert.equal(mark.getAttribute('data-kind'), status);
    assert.equal(mark.textContent, ready ? '' : text(label));
    if (ready) {
      assert.equal(mark.getAttribute('role'), 'img');
      assert.equal(mark.getAttribute('aria-label'), text(label));
      assert.equal(mark.title, text(label));
    }
  });
}

test('D3.06 current, canOpen and selected update the same li', async t => {
  const x = await boot(t, {});
  const original = [...x.rows()];
  function same() { original.forEach((row, index) => assert.equal(x.rows()[index], row)); }
  x.set({ playlist: listView(standard.map(item => ({ ...item }))) });
  same();
  x.set({ playlist: listView([song(A, { current: true }), song(B), song(C)]) });
  same();
  assert.equal(original[0].getAttribute('data-current'), 'true');
  x.set({ playlist: listView([song(A, { current: true, canOpen: false }), song(B), song(C)]) });
  same();
  assert.equal(part(original[0], 'playlist-open').disabled, true);
  choose(x, B);
  same();
  assert.deepEqual(selected(x), [B]);
  assert.deepEqual(x.scrolled, []);
});

for (const [label, replacement] of [
  ['key order', [song(A), song(C), song(B)]],
  ['title', [song(A, { title: 'Renamed' }), song(B), song(C)]],
  ['status', [song(A, { status: 'missing', canOpen: false }), song(B), song(C)]],
]) {
  test('D3.07 the same li is reused by key after ' + label, async t => {
    const x = await boot(t, {});
    const old = x.rows().find(row => keyOf(row) === (label === 'key order' ? B : A));
    x.set({ playlist: listView(replacement) });
    assert.deepEqual(keysOf(x), replacement.map(item => item.key));
    assert.equal(x.rows().find(row => keyOf(row) === (label === 'key order' ? B : A)), old);
    for (const [index, item] of replacement.entries()) {
      const row = x.rows()[index];
      assert.equal(part(row, 'playlist-name').textContent, item.title);
      assert.equal(row.getAttribute('data-status'), item.status);
    }
  });
}

test('D3.08 scroll once only when selected position moves', async t => {
  const x = await boot(t, {});
  choose(x, B);
  x.set({ playlist: listView([song(C), song(B), song(A)]) });
  x.set({ playlist: listView([song(C), song(B, { title: 'New title' }), song(A)]) });
  x.set({ playlist: listView([song(C), song(B, { title: 'New title', status: 'needs_split' }), song(A)]) });
  assert.deepEqual(x.scrolled, []);
  x.set({ playlist: listView([song(B), song(C), song(A)]) });
  assert.equal(x.scrolled.length, 1);
  assert.equal(x.scrolled[0][0], x.rows()[0]);
  assert.deepEqual(x.scrolled[0][1], { block: 'nearest' });
  x.set({ playlist: listView([song(B), song(C), song(A)]) });
  assert.equal(x.scrolled.length, 1);
});
test('D3.09 reordering without scrollIntoView still works', async t => {
  const scroll = FakeEl.prototype.scrollIntoView;
  t.after(() => { FakeEl.prototype.scrollIntoView = scroll; });
  // An absent method is represented by an undefined property.
  FakeEl.prototype.scrollIntoView = undefined;
  const x = await boot(t, {});
  choose(x, B);
  x.set({ playlist: listView([song(B), song(A), song(C)]) });
  assert.deepEqual(keysOf(x), [B, A, C]);
  assert.deepEqual(selected(x), [B]);
});

test('D4.01 initially none; selecting another row leaves one selected', async t => {
  const x = await boot(t, {});
  assert.deepEqual(selected(x), []);
  choose(x, A);
  assert.deepEqual(selected(x), [A]);
  choose(x, C);
  assert.deepEqual(selected(x), [C]);
});
for (const [label, unavailable] of [
  ['unavailable', listView([], { available: false, loaded: false, max: null })],
  ['loaded list lacks key', listView([song(A), song(C)])],
]) {
  test('D4.02 selection cleared by ' + label, async t => {
    const x = await boot(t, {});
    choose(x, B);
    x.set({ playlist: unavailable });
    x.set({ playlist: listView() });
    assert.deepEqual(selected(x), []);
  });
}
for (const [label, temporary] of [
  ['failed', listView([], { failed: true })],
  ['not yet loaded', listView([], { loaded: false, max: null })],
]) {
  test('D4.03 selection survives ' + label, async t => {
    const x = await boot(t, {});
    choose(x, B);
    x.set({ playlist: temporary });
    x.set({ playlist: listView([song(B), song(A), song(C)]) });
    assert.deepEqual(selected(x), [B]);
  });
}
test('D4.04 opening and current changes leave selected key alone', async t => {
  const x = await boot(t, {});
  choose(x, B);
  part(x.rows()[2], 'playlist-open').click();
  assert.deepEqual(x.calls, [['playlistSelect', C]]);
  assert.deepEqual(selected(x), [B]);
  x.set({ playlist: listView([song(A), song(B), song(C, { current: true })]) });
  assert.equal(x.rows()[2].getAttribute('data-current'), 'true');
  assert.deepEqual(selected(x), [B]);
});
test('D4.06 a hidden side or removal of a different row leaves selection alone', async t => {
  const x = await boot(t, {});
  choose(x, B);
  x.set({ screen: 'offline' });
  assert.equal(x.el('side').hidden, true);
  x.set({ screen: 'select', playlist: listView([song(B), song(C)]) });
  assert.deepEqual(selected(x), [B]);
});

const tools = [
  ['D5.01', 'up', 'playlistMoveBy', [B, -1]],
  ['D5.02', 'down', 'playlistMoveBy', [B, 1]],
  ['D5.03', 'remove', 'playlistRemove', [B]],
];
for (const [section, button, method, args] of tools) {
  test(section + ' ' + button + ' forwards exactly once', async t => {
    const x = await boot(t, {});
    choose(x, B);
    const el = x.el('playlist-' + button);
    assert.equal(el.disabled, false);
    assert.equal(el.click(), true);
    assert.deepEqual(x.calls, [[method, ...args]]);
  });
}
for (const [label, key, canEdit, up, down, remove] of [
  ['none', null, true, false, false, false],
  ['first', A, true, false, true, true],
  ['last', C, true, true, false, true],
  ['cannot edit', B, false, false, false, false],
]) {
  test('D5.01-D5.03 tool availability: ' + label, async t => {
    const x = await boot(t, {});
    if (key !== null) choose(x, key);
    x.set({ playlistEdit: editView({ canEdit }) });
    for (const [name, enabled] of [['up', up], ['down', down], ['remove', remove]]) {
      const button = x.el('playlist-' + name);
      assert.equal(button.disabled, !enabled, name);
      if (!enabled) assert.equal(button.click(), false, name);
    }
    assert.deepEqual(x.calls, []);
  });
}
test('D5.01-D5.03 remembered key outside items cannot be edited', async t => {
  const x = await boot(t, {});
  choose(x, B);
  x.set({ playlist: listView([], { loaded: false, max: null }) });
  for (const name of ['up', 'down', 'remove']) assert.equal(x.el('playlist-' + name).disabled, true);
  assert.deepEqual(x.calls, []);
});
test('D5.04 pick follows canPick independently of the selected row', async t => {
  const x = await boot(t, {});
  const button = x.el('playlist-pick');
  x.set({ playlistEdit: editView({ canPick: false }) });
  assert.equal(button.disabled, true);
  assert.equal(button.click(), false);
  x.set({ playlistEdit: editView({ canEdit: false, canPick: true }) });
  assert.equal(button.disabled, false);
  assert.equal(button.click(), true);
  assert.deepEqual(x.calls, [['playlistPick']]);
});
test('D5.05 visible dismiss forwards exactly once', async t => {
  const x = await boot(t, {});
  const button = x.el('playlist-dismiss');
  assert.equal(button.click(), false);
  x.set({ playlistEdit: editView({ note: { op: 'move', reason: 'busy' } }) });
  assert.equal(button.hidden, false);
  assert.equal(button.disabled, false);
  assert.equal(button.click(), true);
  assert.deepEqual(x.calls, [['playlistDismiss']]);
});
for (const [method, button, args] of [
  ['playlistSelect', x => part(x.rows()[1], 'playlist-open'), [B]],
  ['playlistMoveBy', x => x.el('playlist-up'), [B, -1]],
  ['playlistMoveBy', x => x.el('playlist-down'), [B, 1]],
  ['playlistRemove', x => x.el('playlist-remove'), [B]],
  ['playlistPick', x => x.el('playlist-pick'), []],
  ['playlistDismiss', x => x.el('playlist-dismiss'), []],
  ['playlistAdd', x => part(x.libRows()[0], 'library-add'), [A]],
]) {
  test('D5.06 rejected Promise: ' + [method, ...args.map(arg => arg === A || arg === B ? arg[0] : arg)].join(' '), async t => {
    const x = await boot(t, { reject: method });
    x.set({ playlistEdit: editView({ note: { op: 'move', reason: 'busy' }, libraryAddable: [A] }),
      library: libraryView() });
    choose(x, B);
    assert.equal(button(x).click(), true);
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(x.calls, [[method, ...args]]);
  });
}
test('D5.06 rejected Promise: name dblclick', async t => {
  const x = await boot(t, { reject: 'playlistSelect' });
  part(x.rows()[0], 'playlist-name').click();   // ブラウザは、1 回目の押しの無い dblclick を送らない
  part(x.rows()[0], 'playlist-name').fire('dblclick');
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(x.calls, [['playlistSelect', A]]);
});

for (const [label, playlist, expected] of [
  ['failed precedes not loaded and empty', listView([], { loaded: false, failed: true }), 'list_failed'],
  ['not loaded precedes empty', listView([], { loaded: false }), 'loading'],
  ['loaded empty', listView([]), 'empty'],
  ['populated', listView(), null],
]) {
  test('D6.01 empty message: ' + label, async t => {
    const x = await boot(t, {});
    x.set({ playlist });
    message(x, 'playlist-empty', expected === null ? null : text(expected));
  });
}
test('D6.02 picking text appears and disappears', async t => {
  const x = await boot(t, {});
  assert.equal(x.el('playlist-picking').hidden, true);
  x.set({ playlistEdit: editView({ picking: true }) });
  assert.equal(x.el('playlist-picking').hidden, false);
  x.set({ playlistEdit: editView({ picking: false }) });
  assert.equal(x.el('playlist-picking').hidden, true);
});

for (const [label, note, open, playlistNote, expected] of [
  ['edit beats open failure', { op: 'move', reason: 'busy' }, true, 'missing', 'reason_busy'],
  ['add with closed window', { op: 'add', reason: 'full' }, false, 'missing', 'reason_full'],
  ['add with open window falls back to open failure', { op: 'add', reason: 'full' }, true, 'missing', 'reason_missing'],
  ['add with open window and no fallback', { op: 'add', reason: 'full' }, true, null, null],
  ['only open failure', null, false, 'missing', 'reason_missing'],
  ['no note', null, false, null, null],
]) {
  test('D6.03 sidebar message: ' + label, async t => {
    const x = await boot(t, {});
    x.set({ playlistEdit: editView({ note }), library: libraryView({ open }), playlistNote });
    message(x, 'playlist-message', expected === null ? null : text(expected));
  });
}

const pickResult = (accepted, reason, counts = {}) => ({
  accepted, reason, added: 0, duplicate: 0, unsupported: 0, unreadable: 0, full: 0, over_batch: 0, ...counts,
});
const reasonRows = [
  ['01', 'duplicate', 'reason_duplicate'],
  ['02', 'full', 'reason_full'],
  ['03', 'missing', 'reason_missing'],
  ['04', 'not_found', 'reason_changed'], ['04', 'key_mismatch', 'reason_changed'],
  ['04', 'out_of_range', 'reason_changed'],
  ['05', 'invalid', 'reason_unreadable'], ['05', 'not_audio', 'reason_unreadable'],
  ['05', 'decode_failed', 'reason_unreadable'],
  ['06', 'write_failed', 'reason_write_failed'],
  ['07', 'busy', 'reason_busy'],
  ['08', 'no_dialog', 'reason_no_dialog'],
  ['09', 'new_reason', 'reason_failed'], ['09', 'request_failed', 'reason_failed'],
  ['09', 'constructor', 'reason_failed'], ['09', 'toString', 'reason_failed'], ['09', null, 'reason_failed'],
];
for (const [number, reason, key] of reasonRows) {
  test(`D6.R${number} reason ${reason}`, async t => {
    const x = await boot(t, {});
    x.set({ playlistEdit: editView({ note: { op: 'remove', reason } }) });
    message(x, 'playlist-message', text(key));
    x.set({ playlistEdit: editView({ pickResult: pickResult(false, reason) }) });
    message(x, 'playlist-result', text(key));
    if (reason !== null) {
      x.set({ playlistNote: reason });
      message(x, 'playlist-message', text(key));
    }
    x.set({ library: libraryView(), playlistEdit: editView({ note: { op: 'add', reason } }) });
    message(x, 'library-message', text(key));
  });
}
for (const [label, result, lines] of [
  ['accepted with all skip counts', pickResult(true, null, {
    added: 2, duplicate: 1, unsupported: 3, unreadable: 4, full: 5, over_batch: 6,
  }), [['result_added', 2], ['result_duplicate', 1], ['result_unsupported', 3],
    ['result_unreadable', 4], ['result_full', 5], ['result_over_batch', 6]]],
  ['accepted with zero added and some skipped', pickResult(true, null, { unsupported: 3, full: 1 }),
    [['result_none'], ['result_unsupported', 3], ['result_full', 1]]],
  ['accepted with all counts zero', pickResult(true, null), [['result_none']]],
  ['refused with partial additions', pickResult(false, 'write_failed', { added: 1, unreadable: 2, over_batch: 1 }),
    [['reason_write_failed'], ['result_added', 1], ['result_unreadable', 2], ['result_over_batch', 1]]],
  ['refused without additions', pickResult(false, 'no_dialog'), [['reason_no_dialog']]],
]) {
  test('D6.04 result lines: ' + label, async t => {
    const x = await boot(t, {});
    message(x, 'playlist-result', null);
    x.set({ playlistEdit: editView({ pickResult: result }) });
    message(x, 'playlist-result', lines.map(([key, count]) => text(key, { count })).join('\n'));
    x.set({ playlistEdit: editView() });
    message(x, 'playlist-result', null);
  });
}
for (const [label, note, result, open, playlistNote, shown] of [
  ['neither', null, null, false, null, false],
  ['core open failure alone', null, null, false, 'missing', true],
  ['edit note alone', { op: 'remove', reason: 'busy' }, null, false, null, true],
  ['add note redirected to the window', { op: 'add', reason: 'full' }, null, true, null, true],
  ['result alone', null, pickResult(true, null), false, null, true],
  ['both', { op: 'move', reason: 'busy' }, pickResult(true, null), false, null, true],
]) {
  test('D6.05 dismiss visibility: ' + label, async t => {
    const x = await boot(t, {});
    x.set({ playlistEdit: editView({ note, pickResult: result }), library: libraryView({ open }), playlistNote });
    assert.equal(x.el('playlist-dismiss').hidden, !shown);
  });
}
test('D6.06 a refusal and an add result are both shown', async t => {
  const x = await boot(t, {});
  x.set({ playlistEdit: editView({
    note: { op: 'remove', reason: 'busy' },
    pickResult: pickResult(true, null, { added: 2 }),
  }) });
  message(x, 'playlist-message', text('reason_busy'));
  message(x, 'playlist-result', text('result_added', { count: 2 }));
});

test('D7.01 add between open and delete, per-id enablement and one call', async t => {
  const x = await boot(t, {});
  x.set({ library: libraryView(), playlistEdit: editView({ libraryAddable: [B] }) });
  const rows = x.libRows();
  assert.equal(rows.length, 2);
  for (const [row, title, enabled] of [[rows[0], 'Library a', false], [rows[1], 'Library b', true]]) {
    const add = part(row, 'library-add');
    const descendants = row.descendants();
    assert.equal(add.tag, 'button');
    assert.ok(descendants.indexOf(part(row, 'library-open')) < descendants.indexOf(add));
    assert.ok(descendants.indexOf(add) < descendants.indexOf(part(row, 'library-delete')));
    assert.equal(add.getAttribute('data-icon'), 'playlist');
    assert.equal(add.textContent, text('add'));
    assert.equal(add.getAttribute('aria-label'), text('add_aria', { name: title }));
    assert.equal(add.disabled, !enabled);
    assert.equal(add.click(), enabled);
  }
  assert.deepEqual(x.calls, [['playlistAdd', B]]);
});
const badgeKinds = row => parts(row, 'library-badge').map(badge => badge.getAttribute('data-kind'));
test('D7.02 listed badge follows existing badges and only matching id', async t => {
  const x = await boot(t, {});
  x.set({ library: libraryView(), playlistEdit: editView({ libraryInList: [A] }) });
  const [a, b] = x.libRows();
  assert.deepEqual(badgeKinds(a), ['stale', 'listed']);
  assert.equal(parts(a, 'library-badge')[1].textContent, text('badge_listed'));
  assert.deepEqual(badgeKinds(b), []);
});
test('D7.03 unavailable keeps existing library row child counts, actions and badges', async t => {
  const x = await boot(t, {});
  x.set({ library: libraryView(), playlist: listView([], { available: false, loaded: false, max: null }),
    playlistEdit: editView({ libraryInList: [A], libraryAddable: [B] }) });
  // Pre-playlist rows: name, meta container, open and delete; meta holds
  // meta-text and the optional stale badge.
  assert.deepEqual(x.libRows().map(row => row.children.length), [4, 4]);
  assert.deepEqual(x.libRows().map(row => row.descendants().length), [6, 5]);
  assert.deepEqual(x.libRows().map(badgeKinds), [['stale'], []]);
  for (const row of x.libRows()) {
    assert.equal(parts(row, 'library-add').length, 0);
    part(row, 'library-open');
    part(row, 'library-delete');
  }
});
test('D7.04 library notice takes precedence over add rejection', async t => {
  const x = await boot(t, {});
  x.set({ library: libraryView(), playlistEdit: editView({ note: { op: 'add', reason: 'duplicate' } }) });
  message(x, 'library-message', text('reason_duplicate'));
  x.set({ library: libraryView({ note: 'in_use' }) });
  message(x, 'library-message', tr('library.reason_in_use'));
  x.set({ library: libraryView(), playlistEdit: editView({ note: { op: 'remove', reason: 'full' } }) });
  message(x, 'library-message', null);
  x.set({ library: libraryView({ open: false }), playlistEdit: editView({ note: { op: 'add', reason: 'duplicate' } }) });
  assert.equal(x.el('library-dialog').hidden, true);
  message(x, 'playlist-message', text('reason_duplicate'));
});
test('D7.05 refreshing playlist data updates library controls and badges across zero songs', async t => {
  const x = await boot(t, {});
  x.set({ library: libraryView(), playlist: listView([], { available: false, loaded: false, max: null }) });
  const withoutAdd = x.libRows()[0];
  assert.equal(parts(withoutAdd, 'library-add').length, 0);
  x.set({ playlist: listView([song(C)]), playlistEdit: editView({ libraryAddable: [A] }) });
  const withAdd = x.libRows()[0];
  assert.notEqual(withAdd, withoutAdd);
  assert.equal(part(withAdd, 'library-add').disabled, false);
  x.set({ playlistEdit: editView({ libraryInList: [A] }) });
  const listed = x.libRows()[0];
  assert.notEqual(listed, withAdd);
  assert.equal(part(listed, 'library-add').disabled, true);
  assert.deepEqual(badgeKinds(listed), ['stale', 'listed']);
  x.set({ playlistEdit: editView({ libraryAddable: [A], libraryInList: [A] }) });
  assert.equal(part(x.libRows()[0], 'library-add').disabled, false);
  x.set({ playlistEdit: editView({ libraryAddable: [A] }) });
  assert.deepEqual(badgeKinds(x.libRows()[0]), ['stale']);
  x.set({ playlist: listView([]) });
  assert.equal(parts(x.libRows()[0], 'library-add').length, 0);
  part(x.libRows()[0], 'library-open');
  part(x.libRows()[0], 'library-delete');
  x.set({ playlist: listView([], { available: false, loaded: false, max: null }) });
  assert.equal(parts(x.libRows()[0], 'library-add').length, 0);
});

const nav = { off: { next: true, prev: true }, all: { next: true, prev: true },
  one: { next: true, prev: true }, shuffle: { next: true, prev: true } };
function pending(h, path, method) {
  const requests = h.net.pending(path);
  assert.equal(requests.length, 1, path);
  assert.equal(requests[0].method, method, path);
  return requests[0];
}
async function deliverPlaylist(h, rev, keys) {
  await h.advance(0);
  await h.poll(cs.st('A', { select_id: 0, name: null,
    playlist: { rev, seq: 0, picking: false, last_pick: null } }));
  pending(h, 'api/playlist', 'GET').reply({
    rev, max: 9, failed: false, items: keys.map(key => ({ key, title: 'Song ' + key[0], status: 'ready' })),
  });
  pending(h, 'api/playlist_nav', 'GET').reply({ rev, failed: false, nav });
  await h.settle();
  assert.deepEqual(h.view().playlist.items.map(item => item.key), keys);
}
async function connected(t) {
  const x = await boot(t);
  await deliverPlaylist(x.h, 0, [A, B, C]);
  assert.deepEqual(keysOf(x), [A, B, C]);
  return x;
}
test('D4.05/D5.01 real core: two ups with fresh list move the same selected key', async t => {
  const x = await connected(t);
  const { h } = x;
  choose(x, C);
  const up = x.el('playlist-up');
  assert.equal(up.click(), true);
  await h.settle();
  const first = pending(h, 'api/playlist_move', 'POST');
  assert.deepEqual(first.body, { key: C, to: 1 });
  await h.replyPost('api/playlist_move', { accepted: true });
  await deliverPlaylist(h, 1, [A, C, B]);
  assert.deepEqual(keysOf(x), [A, C, B]);
  assert.deepEqual(selected(x), [C]);
  assert.equal(up.click(), true);
  await h.settle();
  assert.deepEqual(pending(h, 'api/playlist_move', 'POST').body, { key: C, to: 0 });
  await h.replyPost('api/playlist_move', { accepted: true });
  await deliverPlaylist(h, 2, [C, A, B]);
  assert.deepEqual(keysOf(x), [C, A, B]);
  assert.deepEqual(selected(x), [C]);
  assert.equal(up.disabled, true);
  assert.deepEqual(h.posts().map(request => [request.path, request.body]), [
    ['api/playlist_move', { key: C, to: 1 }], ['api/playlist_move', { key: C, to: 0 }],
  ]);
});
test('D3.10 real core: row open produces one playlist_select POST', async t => {
  const x = await connected(t);
  assert.equal(part(x.rows()[1], 'playlist-open').click(), true);
  await x.h.settle();
  assert.deepEqual(x.h.posts().map(request => [request.path, request.body]), [
    ['api/playlist_select', { key: B }],
  ]);
  await x.h.replyPost('api/playlist_select', { accepted: true });
  assert.equal(x.h.posts().length, 1);
});
test('D3.11 real core: choosing a row sends no POST', async t => {
  const x = await connected(t);
  choose(x, B);
  await x.h.settle();
  assert.deepEqual(selected(x), [B]);
  assert.deepEqual(x.h.posts(), []);
});


// ---- 一覧の行の扱い（窓の裏の inert・ダブルクリック・印・選択・編集） ----
for (const [label, view, inert] of [
  ['no window', {}, false], ['library window', { library: libraryView() }, true],
  ['library confirm stage', { library: libraryView({ confirm: { id: A, title: 'x', bytes: 1, canConfirm: true, canCancel: true } }) }, true],
]) {
  test('R2-1 everything behind an open window is inert: ' + label, async t => {
    const x = await boot(t, {});
    x.set(view);
    assert.equal(x.el('app-body').inert === true, inert);
    x.set({ library: libraryView({ open: false }) });
    assert.equal(x.el('app-body').inert === true, false);
  });
}

test('R2-2 the second press of a double click never moves the selection to another song', async t => {
  const x = await boot(t, {});
  const name = key => part(x.rows().find(row => keyOf(row) === key), 'playlist-name');
  name(A).fire('click', { detail: 1 });
  x.set({ playlist: listView([song(B), song(A), song(C)]) });
  name(B).fire('click', { detail: 2 });
  assert.deepEqual(selected(x), [A]);
  name(B).fire('click', { detail: 1 });
  assert.deepEqual(selected(x), [B]);
  name(B).fire('click', { detail: 2 });
  assert.deepEqual(selected(x), [B]);
  assert.deepEqual(x.calls, []);
});

test('R2-3 status and title changes rewrite the marks of the same row', async t => {
  const x = await boot(t, {});
  const li = x.rows()[0];
  const steps = [['needs_split', 'Renamed'], ['missing', 'Again'], ['ready', null]];
  for (const [status, title] of steps) {
    x.set({ playlist: listView([song(A, { status, title }), song(B), song(C)]) });
    const name = title ?? tr('library.untitled');
    const mark = part(li, 'playlist-status');
    assert.equal(x.rows()[0], li);
    assert.equal(part(li, 'playlist-name').textContent, name);
    assert.equal(part(li, 'playlist-name').title, name);
    assert.equal(part(li, 'playlist-open').getAttribute('aria-label'), text('open_aria', { name }));
    assert.equal(mark.getAttribute('data-kind'), status);
    assert.equal(mark.textContent, status === 'ready' ? '' : text('status_' + status));
    assert.equal(mark.getAttribute('role'), status === 'ready' ? 'img' : null);
    assert.equal(mark.getAttribute('aria-label'), status === 'ready' ? text('status_ready') : null);
    assert.equal(mark.getAttribute('title'), status === 'ready' ? text('status_ready') : null);
  }
});

test('R2-3 the selected row is revealed again when a failed list comes back', async t => {
  const x = await boot(t, {});
  choose(x, C);
  x.set({ playlist: listView([], { failed: true }) });
  assert.equal(x.rows().length, 0);
  assert.deepEqual(x.scrolled, []);
  x.set({ playlist: listView() });
  assert.deepEqual(selected(x), [C]);
  assert.equal(x.scrolled.length, 1);
  assert.equal(x.scrolled[0][0], x.rows()[2]);
});

test('R2-5 unchanged views do not write row attributes', async t => {
  const x = await boot(t, {});
  choose(x, B);
  let writes = 0;
  for (const row of x.rows()) {
    for (const node of [row, ...row.descendants()]) {
      const write = node.setAttribute.bind(node);
      node.setAttribute = (...args) => { writes++; write(...args); };
    }
  }
  x.set({ playlist: listView(standard.map(item => ({ ...item }))) });
  assert.equal(writes, 0);
  x.set({ playlist: listView([song(A, { current: true }), song(B), song(C)]) });
  assert.equal(writes, 1);
});

test('R2-6 real core: a failed list, a removed key and disposal never edit another song', async t => {
  const x = await connected(t);
  const { h } = x;
  const tools = ['playlist-up', 'playlist-down', 'playlist-remove'];
  const pressAll = () => tools.map(id => x.el(id).click());
  choose(x, B);
  assert.equal(x.el('playlist-up').click(), true);
  await h.settle();
  assert.deepEqual(pressAll(), [false, false, false], 'waiting for the reply');
  await h.replyPost('api/playlist_move', { accepted: true });
  assert.deepEqual(pressAll(), [false, false, false], 'waiting for the new list');
  choose(x, C);
  await deliverPlaylist(h, 1, [B, A, C]);
  assert.deepEqual(selected(x), [C]);
  assert.equal(x.el('playlist-remove').click(), true);
  await h.settle();
  assert.deepEqual(pending(h, 'api/playlist_remove', 'POST').body, { key: C });
  await h.replyPost('api/playlist_remove', { accepted: true });
  await deliverPlaylist(h, 2, [B, A]);
  assert.deepEqual(selected(x), []);
  assert.deepEqual(pressAll(), [false, false, false], 'nothing is selected after the removal');
  choose(x, A);
  const count = h.posts().length;
  h.core.dispose();
  pressAll();
  await h.settle();
  assert.equal(h.posts().length, count, 'a disposed core sends nothing');
});

test('R2-4 real core: dismiss clears a failed open together with the other messages', async t => {
  const x = await connected(t);
  const { h } = x;
  part(x.rows()[0], 'playlist-open').click();
  await h.settle();
  await h.replyPost('api/playlist_select', { accepted: false, reason: 'missing' });
  message(x, 'playlist-message', text('reason_missing'));
  assert.equal(x.el('playlist-dismiss').hidden, false);
  assert.equal(x.el('playlist-dismiss').click(), true);
  message(x, 'playlist-message', null);
  assert.equal(x.el('playlist-dismiss').hidden, true);
});


// ---- ダブルクリックは、最初に押した曲だけを開く----
test('R3-1 a double click opens only the song that received the first press', async t => {
  const x = await boot(t, {});
  const name = key => part(x.rows().find(row => keyOf(row) === key), 'playlist-name');
  const press = (key, detail) => name(key).fire('click', { detail });
  press(A, 1);
  x.set({ playlist: listView([song(B), song(A), song(C)]) });
  press(B, 2);
  name(B).fire('dblclick', { detail: 2 });
  assert.deepEqual(x.calls, [], 'another song came under the pointer');
  assert.deepEqual(selected(x), [A]);
  press(A, 1);
  x.set({ playlist: listView([song(C), song(A), song(B)]) });
  press(A, 2);
  name(A).fire('dblclick', { detail: 2 });
  assert.deepEqual(x.calls, [['playlistSelect', A]], 'the pressed song itself still opens');
});


// ---- 名前の外を押したら、前の押下を忘れる----
test('R4-1 a first press outside the names forgets an earlier press', async t => {
  const x = await boot(t, {});
  const name = part(x.rows()[0], 'playlist-name');
  // The fake DOM does not bubble. Deliver the event to the button and then to the side panel.
  const press = (target, detail) => {
    const event = { detail, target };   // one event object bubbles, as in a browser
    if (target !== x.el('side')) target.fire('click', event);
    x.el('side').fire('click', event);
  };
  press(name, 1);
  assert.deepEqual(selected(x), [A]);
  press(x.el('side'), 1);
  press(name, 2);
  name.fire('dblclick', { detail: 2 });
  assert.deepEqual(x.calls, [], 'only one of the two presses hit the name');
  press(name, 1);
  press(name, 2);
  name.fire('dblclick', { detail: 2 });
  assert.deepEqual(x.calls, [['playlistSelect', A]]);
});
