'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs } = require('./ui_support.cjs');

const A = 'a'.repeat(64);
const B = 'b'.repeat(64);
const rows = [
  { id: A, key: '1'.repeat(64), title: 'よる Ａ１２ LOUD が', artist: 'Blue Voice',
    album: 'Harbor', folder: 'C:\\Music\\Archive\\Live', bytes: 4e9 },
  { id: B, key: '2'.repeat(64), title: '昼', artist: null,
    album: 'Voice Harbor', folder: null, bytes: 3e9 },
].map(row => ({ seconds: 12, valid: true, stale: false, unexpected: false,
  song_exists: true, mtime_ns: 1, ...row }));
const library = h => h.view().library;
const ids = h => library(h).items.map(row => row.id);
const fill = (key, values) => {
  assert.equal(typeof CATALOG[key], 'string', key);
  return CATALOG[key].replace(/\{(\w+)\}/g, (_, name) => {
    assert.ok(Object.hasOwn(values, name), name);
    return values[name];
  });
};

function pending(h, route) {
  const requests = h.net.pending(route);
  assert.equal(requests.length, 1, route);
  return requests[0];
}

async function answerList(h, items, tagsPending = false) {
  const total = items.reduce((sum, row) => sum + row.bytes, 0);
  pending(h, 'api/library').reply({ items, count: items.length, total_bytes: total,
    warn_bytes: 6e9, warn: total > 6e9, tags_pending: tagsPending, failed: false });
  await h.settle();
}

async function setup(t, main = false) {
  const h = await cs.boot({ texts: CATALOG });
  t.after(() => h.core.dispose());
  if (main) await h.goMain(5);
  else await h.poll(cs.st('A', { playlist: { rev: 0, seq: 0, picking: false, last_pick: null } }));
  if (!main) {
    pending(h, 'api/playlist').reply({ rev: 0, max: 9, failed: false, items: [] });
    pending(h, 'api/playlist_nav').reply({ rev: 0, failed: false, nav: {} });
    await h.settle();
  }
  return h;
}

async function open(h, items = rows, tagsPending = false) {
  assert.equal(h.core.openLibrary(), true);
  await h.settle();
  await answerList(h, items, tagsPending);
}

for (const [name, query, expected] of [
  ['half-width kana', 'ﾖﾙ', [A]],
  ['full-width alphanumeric', 'A12', [A]],
  ['full-width query against ASCII text', 'ＬＯＵＤ', [A]],
  ['case', 'loud', [A]],
  ['combining dakuten', 'か\u3099', [A]],
  ['katakana and hiragana', 'ヨル', [A]],
  ['ideographic space', 'LOUD　Harbor', [A]],
  ['AND across fields', 'Blue Harbor', [A]],
  ['folder intermediate component', 'Archive', [A]],
  ['album only', 'Voice Harbor', [A, B]],
  ['missing AND term', 'LOUD absent', []],
  ['whitespace only', ' 　 ', [A, B]],
]) {
  test('D2 match: ' + name, async t => {
    const h = await setup(t);
    await open(h);
    h.core.setLibraryQuery(query);
    const view = library(h);
    assert.equal(view.query, query);
    assert.deepEqual(ids(h), expected);
    assert.equal(view.shown, expected.length);
    assert.deepEqual([view.count, view.totalBytes, view.warn], [2, 7e9, true]);
  });
}

test('D2 older or malformed metadata still allows title search', async t => {
  const h = await setup(t);
  const { artist, album, folder, ...old } = rows[0];
  await open(h, [old, { ...rows[1], artist: ['Blue'], album: { title: 'Blue' }, folder: 731 }]);
  for (const [query, expected] of [['loud', [A]], ['昼', [B]], ['Blue', []], ['731', []]]) {
    h.core.setLibraryQuery(query);
    assert.deepEqual(ids(h), expected);
  }
});

test('D2 query survives tag and delete reloads and resets on reopen', async t => {
  const h = await setup(t);
  await open(h, rows, true);
  h.core.setLibraryQuery('Harbor');
  await h.advance(h.cfg.library_tag_poll_sec * 1000);
  await answerList(h, [{ ...rows[0], album: 'New Album' }, rows[1]]);
  assert.equal(library(h).query, 'Harbor');
  assert.deepEqual(ids(h), [B]);
  assert.equal(h.core.libraryAskDelete(B), true);
  h.core.libraryConfirmDelete();
  await h.settle();
  pending(h, 'api/library_delete').reply({ accepted: true });
  await h.settle();
  await answerList(h, [rows[0]]);
  assert.equal(library(h).query, 'Harbor');
  assert.deepEqual(ids(h), [A]);
  assert.equal(h.core.closeLibrary(), true);
  await open(h);
  assert.equal(library(h).query, '');
  assert.deepEqual(ids(h), [A, B]);
});

test('D2 active delete confirmation freezes query and keeps its row', async t => {
  const h = await setup(t);
  await open(h);
  h.core.setLibraryQuery('loud');
  assert.equal(h.core.libraryAskDelete(A), true);
  h.core.setLibraryQuery('昼');
  assert.equal(library(h).query, 'loud');
  assert.deepEqual(ids(h), [A]);
  assert.equal(library(h).confirm.id, A);
});

for (const [operation, route, act] of [
  ['open', 'api/library_open', (h, id) => h.core.libraryOpenSong(id)],
  ['delete', 'api/library_delete', (h, id) => {
    h.core.libraryAskDelete(id);
    h.core.libraryConfirmDelete();
  }],
  ['add', 'api/playlist_add', (h, id) => h.core.playlistAdd(id)],
]) {
  test('D2 zero requests for hidden row: ' + operation, async t => {
    const h = await setup(t);
    await open(h);
    h.core.setLibraryQuery('loud');
    assert.deepEqual(ids(h), [A]);
    act(h, B);
    await h.settle();
    assert.equal(h.posts(route).length, 0);
    assert.equal(library(h).confirm, null);
    act(h, A);
    await h.settle();
    assert.equal(h.posts(route).length, 1, 'visible row is a positive control');
  });
}

// Extend the existing fake DOM with containment, event propagation, and focus.
// Real markup determines parentage and order, including nodes without IDs.
function dom() {
  const els = parseHtml(HTML);
  const doc = new FakeEl('', '#document', {});
  const tree = [doc];
  const voidTags = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr']);
  const container = node => {
    node.parentElement = null;
    node.tagName = node.tag.toUpperCase();
    node.localName = node.tag;
    node.type = node.getAttribute('type') || '';
    node.contains = other => node === other || node.descendants().includes(other);
    node.focus = () => { if (visible(node)) doc.activeElement = node; };
    node.classList = { contains: name => node.className.split(/\s+/).includes(name) };
    node.appendChild = child => {
      child.parentElement = node;
      return FakeEl.prototype.appendChild.call(node, child);
    };
    node.replaceChildren = (...children) => {
      for (const child of node.children) child.parentElement = null;
      node.children = [];
      children.forEach(child => node.appendChild(child));
    };
    for (const [prop, attr] of [['title', 'title'], ['placeholder', 'placeholder'],
      ['ariaLabel', 'aria-label'], ['role', 'role']]) {
      Object.defineProperty(node, prop, {
        get: () => node.getAttribute(attr) ?? '',
        set: value => node.setAttribute(attr, value),
      });
    }
    return node;
  };
  container(doc);
  Object.values(els).forEach(container);
  const source = HTML.replace(/<!--[^]*?-->|<script\b[^]*?<\/script>/gi, '');
  for (const match of source.matchAll(/<(\/?)([a-z][\w-]*)([^<>]*)>|([^<]+)/gi)) {
    const [, close, tagName, attrs, plain] = match;
    const parent = tree.at(-1);
    if (plain) {
      parent.textContent += plain.trim();
      continue;
    }
    const tag = tagName.toLowerCase();
    if (close) {
      const index = tree.findLastIndex(node => node.tag === tag);
      if (index > 0) tree.length = index;
      continue;
    }
    const id = /\sid="([^"]+)"/.exec(attrs)?.[1];
    const anonAttrs = Object.fromEntries([...attrs.matchAll(/([\w:-]+)(?:="([^"]*)")?/g)]
      .map(([, key, val]) => [key, val ?? '']));
    const node = els[id] ?? container(new FakeEl('', tag, anonAttrs));
    parent.appendChild(node);
    if (!voidTags.has(tag) && !attrs.endsWith('/')) tree.push(node);
  }
  doc.getElementById = id => els[id] ?? null;
  doc.createElement = tag => container(new FakeEl('', tag, {}));
  doc.activeElement = null;
  return { doc, els };
}

const visible = node => Boolean(node) && !node.hidden && node.style.display !== 'none' &&
  node.style.visibility !== 'hidden' &&
  (!node.parentElement || visible(node.parentElement));
const text = node => [node.textContent, ...node.children.map(text)].join('');

function fire(target, type, extra = {}) {
  let stopped = false;
  const event = { type, target, ...extra, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { stopped = true; },
    stopImmediatePropagation() { stopped = true; },
  };
  for (let node = target; node && !stopped; node = node.parentElement) {
    event.currentTarget = node;
    node.fire(type, event);
  }
  return event;
}

async function screen(t, items = rows, main = false) {
  const h = await setup(t, main);
  const { doc, els } = dom();
  const raf = new FakeRaf();
  // Count calls at the UI/core boundary as well as checking mixer state.
  let transportCalls = 0;
  const core = Object.create(h.core);
  for (const method of ['play', 'pause', 'togglePlay']) {
    core[method] = (...args) => {
      transportCalls++;
      return h.core[method](...args);
    };
  }
  const ui = Ui.createUi({ document: doc, core, StemCore: cs.Core,
    raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  t.after(() => ui.destroy());
  const search = els['library-search'];
  assert.ok(search, 'served index must contain #library-search');
  const opener = els[main ? 'btn-library-main' : 'btn-library-select'];
  opener.focus();
  assert.equal(opener.click(), true);
  await h.settle();
  await answerList(h, items);
  ui.render();
  const input = (value, extra) => {
    search.value = value;
    fire(search, 'input', extra);
    ui.render();
  };
  return { h, doc, els, ui, search, input, opener, transportCalls: () => transportCalls,
    list: els['library-list'],
    stage: els['library-list-stage'], dialog: els['library-dialog'] };
}

test('D3 search control is first, localized, and focused when opened', async t => {
  const x = await screen(t);
  assert.ok(x.stage.children[0]?.contains(x.search));
  assert.equal(x.search.tag, 'input');
  for (const [attr, value] of [['type', 'search'], ['autocomplete', 'off'], ['spellcheck', 'false'],
    ['placeholder', fill('library.search', {})]]) {
    assert.equal(x.search.getAttribute(attr), value, attr);
  }
  const labelledBy = x.search.getAttribute('aria-labelledby')?.split(/\s+/).map(id => x.els[id]);
  const label = x.search.getAttribute('aria-label') ??
    (labelledBy?.every(Boolean) ? labelledBy.map(text).join(' ') : null);
  assert.equal(label, fill('library.search', {}));
  assert.equal(x.doc.activeElement, x.search);
});

test('D3 input filters immediately, localizes no-match and announces count before total', async t => {
  const x = await screen(t);
  const total = x.els['library-total'];
  const prior = total.textContent;
  x.input('loud');
  assert.deepEqual(x.list.children.filter(visible).map(row => row.getAttribute('data-id')), [A]);
  const count = fill('library.search_count', { shown: 1, count: 2 });
  const nodes = x.stage.descendants();
  const status = nodes.find(node => node.getAttribute('role') === 'status' && text(node) === count && visible(node));
  assert.ok(status);
  assert.ok(nodes.indexOf(status) < nodes.indexOf(total));
  assert.equal(total.textContent, prior);
  assert.ok(visible(x.els['library-warn']));
  x.input(' NO MATCH ');
  const message = fill('library.search_none', { query: ' NO MATCH ' });
  assert.ok(x.stage.descendants().some(node => visible(node) && text(node) === message));
  assert.deepEqual(x.list.children.filter(visible), []);
  x.input('');
  assert.equal(x.list.children.filter(visible).length, 2);
  assert.ok(!x.stage.descendants().some(node => visible(node) && text(node) === count));
});

test('D3 empty library keeps its existing message and hides search', async t => {
  const x = await screen(t, []);
  assert.ok(!visible(x.search));
  assert.ok(visible(x.els['library-empty']));
  assert.equal(x.els['library-empty'].textContent, fill('library.empty', {}));
});

test('D3 artist appears below the title when present and folder appears in row tooltip', async t => {
  const x = await screen(t);
  const [first, second] = x.list.children;
  const parts = first.descendants().filter(node => node.children.length === 0).map(text);
  assert.ok(parts.includes(rows[0].title));
  assert.ok(parts.indexOf(rows[0].artist) > parts.indexOf(rows[0].title));
  assert.ok(first.title.includes('Live'));
  assert.ok(!text(second).includes('Blue Voice') && !text(second).includes('null'));
});

test('D3 composition leaves value untouched, even when a render runs', async t => {
  const x = await screen(t);
  let value = x.search.value;
  const writes = [];
  Object.defineProperty(x.search, 'value', {
    get: () => value,
    set: next => { writes.push(next); value = next; },
  });
  fire(x.search, 'compositionstart');
  for (const composing of ['よ', 'よる']) {
    value = composing; // Browser-owned edit.
    fire(x.search, 'input', { isComposing: true });
    x.ui.render();
    assert.equal(x.search.value, composing);
  }
  assert.deepEqual(writes, []);
  fire(x.search, 'compositionend');
  fire(x.search, 'input', { isComposing: false });
  x.ui.render();
  assert.deepEqual(ids(x.h), [A]);
});

test('D3 Escape clears text first and keeps existing empty Escape behavior', async t => {
  const x = await screen(t);
  x.input('loud');
  fire(x.search, 'keydown', { key: 'Escape', code: 'Escape' });
  x.ui.render();
  assert.equal(x.search.value, '');
  assert.equal(library(x.h).query, '');
  assert.equal(x.dialog.hidden, false);
  assert.deepEqual(ids(x.h), [A, B]);
  fire(x.search, 'keydown', { key: 'Escape', code: 'Escape' });
  x.ui.render();
  // Current web UI leaves the library open on an empty Escape.
  assert.equal(x.dialog.hidden, false);
});

test('D3 while typing in the main screen the background stays inert and playback does not start', async t => {
  const x = await screen(t, rows, true);
  assert.equal(x.doc.activeElement, x.search);
  assert.equal(x.els['app-body'].inert, true);
  const transport = x.h.view().transport;
  assert.notEqual(transport, 'empty');
  fire(x.search, 'keydown', { key: ' ', code: 'Space' });
  x.input(' ');
  assert.equal(x.h.view().transport, transport);
  assert.equal(x.transportCalls(), 0);
});

test('D3 closing and opening again clears the displayed search field', async t => {
  const x = await screen(t);
  x.input('loud');
  assert.equal(x.els['library-close'].click(), true);
  assert.equal(x.dialog.hidden, true);
  assert.equal(x.opener.click(), true);
  await x.h.settle();
  await answerList(x.h, rows);
  x.ui.render();
  assert.equal(x.search.value, '');
  assert.deepEqual(ids(x.h), [A, B]);
});

test('D2 duplicate ids never show a row that did not match', async t => {
  const h = await setup(t);
  await open(h, [{ ...rows[0], title: 'Wrong', artist: null, album: null, folder: null }, { ...rows[1], id: A, title: 'Match' }]);
  for (const word of ['Match', 'Wrong']) {
    h.core.setLibraryQuery(word);
    assert.ok(library(h).items.every(row => row.title === word), word);
  }
});

test('D3 rebuilding the rows keeps the focus on the same row button, or returns it to the search box', async t => {
  const x = await screen(t);
  const button = () => x.list.children[0].descendants().find(node => node.className.includes('library-open'));
  button().focus();
  assert.equal(x.doc.activeElement, button());
  x.h.core.setLibraryQuery('loud');   // 行の組が替わる
  x.ui.render();
  assert.equal(x.doc.activeElement, button());
  x.h.core.setLibraryQuery('昼');     // その行が消える
  x.ui.render();
  assert.equal(x.doc.activeElement, x.search);
});

test('D2 a deleted row leaves the list as soon as the deletion is confirmed', async t => {
  const h = await setup(t);
  await open(h);
  h.core.setLibraryQuery('loud');
  assert.equal(h.core.libraryAskDelete(A), true);
  h.core.libraryConfirmDelete();
  await h.settle();
  pending(h, 'api/library_delete').reply({ accepted: true });
  await h.settle();
  assert.deepEqual(ids(h), []);   // 一覧の取り直しは、まだ返っていない
  assert.deepEqual([library(h).count, library(h).totalBytes], [1, 3e9]);
  h.core.setLibraryQuery('');
  assert.deepEqual(ids(h), [B]);
});
