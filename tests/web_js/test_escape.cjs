'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs } = require('./ui_support.cjs');

// As in test_library_search.cjs, use the served markup for element ancestry.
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
    node.focus = () => { if (focusable(node)) focused = node; };
    // HTMLElement.click() can activate a hidden button. The UI must check
    // visibility itself before using it to handle Escape.
    node.click = () => {
      if (node.disabled) return false;
      node.fire('click', { target: node, currentTarget: node, detail: 0 });
      return true;
    };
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
  doc.body = doc.descendants().find(node => node.tag === 'body');
  let focused = null;
  function focusable(node) {
    if (!doc.contains(node) || node.disabled || !visible(node)) return false;
    for (let parent = node; parent; parent = parent.parentElement) {
      if (parent.inert) return false;
    }
    return true;
  }
  Object.defineProperty(doc, 'activeElement', { get() {
    if (focused && !focusable(focused)) focused = null;
    return focused || doc.body;
  } });
  return { doc, els };
}

const visible = node => Boolean(node) && !node.hidden && node.style.display !== 'none' &&
  node.style.visibility !== 'hidden' &&
  (!node.parentElement || visible(node.parentElement));
function keydown(doc, extra = {}) {
  const target = doc.activeElement;
  assert.ok(target && visible(target), 'keydown starts at a visible focused element');
  const route = [];
  for (let node = target; node; node = node.parentElement) route.push(node);
  assert.equal(route.at(-1), doc, 'focused element must be connected to document');

  const event = {
    type: 'keydown', key: 'Escape', code: 'Escape', repeat: false, isComposing: false,
    keyCode: 27, bubbles: true, cancelable: true, ...extra, target, currentTarget: null,
    defaultPrevented: false, cancelBubble: false,
    preventDefault() { if (this.cancelable) this.defaultPrevented = true; },
    stopPropagation() { this.cancelBubble = true; },
    stopImmediatePropagation() {
      this.immediateStopped = true;
      this.stopPropagation();
    },
  };
  for (const node of route) {
    event.currentTarget = node;
    for (const listener of (node.listeners.keydown || []).slice()) {
      listener.call(node, event);
      if (event.immediateStopped) break;
    }
    if (event.cancelBubble || !event.bubbles) break;
  }
  event.currentTarget = null;
  return event;
}

const JOB = 5;
const SONG = {
  id: 'a'.repeat(64), key: 'b'.repeat(64), title: 'Harbor', seconds: 12, bytes: 100,
  valid: true, stale: false, unexpected: false, song_exists: true, mtime_ns: 1,
};
const DESTINATION = { name: 'song.mp3', format: 'mp3' };

function answer(h, route, body) {
  const requests = h.net.pending(route);
  assert.equal(requests.length, 1, route);
  requests[0].reply(body);
}

async function setup(t, screen = 'select', { dirty = false } = {}) {
  const h = await cs.boot({ texts: CATALOG });
  t.after(() => h.core.dispose());
  const { doc, els } = dom();
  const raf = new FakeRaf();
  const ui = Ui.createUi({ document: doc, core: h.core, StemCore: cs.Core,
    raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  t.after(() => ui.destroy());

  if (screen === 'main') {
    await h.goMain(JOB);
    await exportState(h);
  } else if (screen === 'wait') {
    await h.poll(cs.st('B', { job: JOB }));
    assert.equal(h.view().waitKind, 'separating');
    assert.equal(h.view().canCancel, true, 'separation can be cancelled by its button');
  } else {
    const playlist = { rev: 0, seq: 0, picking: false, last_pick: null };
    if (dirty) playlist.file = { name: null, dirty: true, last: null };
    await h.poll(cs.st('A', { playlist }));
    answer(h, 'api/playlist', { rev: 0, max: 9, failed: false,
      items: dirty ? [{ key: SONG.key, title: SONG.title, status: 'ready' }] : [] });
    answer(h, 'api/playlist_nav', { rev: 0, failed: false, nav: {} });
    await h.settle();
  }
  assert.equal(h.view().screen, screen, 'fixture screen');
  const get = id => {
    assert.ok(els[id], id);
    return els[id];
  };
  const focus = id => {
    get(id).focus();
    assert.ok(doc.activeElement === get(id), 'focused #' + id);
  };
  const click = id => {
    assert.ok(visible(get(id)), 'visible #' + id);
    assert.equal(get(id).click(), true, 'enabled #' + id);
  };
  const posts = () => h.net.all().filter(r => r.method === 'POST').map(r => [r.path, r.body]);
  return { h, doc, get, focus, click, posts, esc: extra => keydown(doc, extra) };
}

function exportState(h, state) {
  return h.poll(cs.st('R', { job: JOB, features: cs.feat(true), export: cs.exs(state) }));
}

async function openExport(x, status) {
  x.focus('btn-export');
  x.click('btn-export');
  if (status !== 'idle') {
    const state = { job: JOB, destination: DESTINATION, seq: 1, status };
    if (status === 'done') {
      state.progress = 1;
      state.result = { path: 'C:\\out\\song.mp3', clipped: false };
    } else if (status === 'failed') state.error = 'Export failed';
    else state.progress = 0.25;
    await exportState(x.h, state);
  }
  assert.ok(visible(x.get('export-dialog')), 'export dialog opened');
}

async function openLibrary(x) {
  x.focus('btn-library-select');
  x.click('btn-library-select');
  await x.h.settle();
  answer(x.h, 'api/library', { items: [SONG], count: 1, total_bytes: SONG.bytes,
    warn_bytes: 1000, warn: false, tags_pending: false, failed: false });
  await x.h.settle();
  assert.ok(visible(x.get('library-list-stage')), 'library list opened');
}

function search(x) {
  x.focus('library-search');
  const input = x.get('library-search');
  input.value = 'Harbor';
  input.fire('input', { target: input });
  assert.equal(x.h.view().library.query, 'Harbor', 'query entered');
}

function openPlaylistConfirm(x) {
  x.focus('playlist-open-file');
  x.click('playlist-open-file');
  assert.ok(visible(x.get('playlist-confirm')), 'dirty playlist confirmation opened');
}

for (const status of ['idle', 'done', 'failed']) {
  test('export ' + status + ': Escape closes like export-close (E4 focus)', async t => {
    const button = await setup(t, 'main');
    const escape = await setup(t, 'main');
    for (const x of [button, escape]) {
      await openExport(x, status);
      x.focus(status === 'idle' ? 'export-fmt-mp3' : 'export-close');
    }
    const before = escape.posts();
    button.click('export-close');
    assert.equal(visible(button.get('export-dialog')), false, 'button control closes');
    escape.esc();
    await escape.h.settle();
    assert.equal(visible(escape.get('export-dialog')), false, 'Escape closes export');
    assert.deepEqual(escape.posts(), before, 'closing does not send a cancellation');
    assert.equal(focusTarget(escape), focusTarget(button), 'same focus as closing by button');
  });
}

test('export running: Escape sends the same cancel request and leaves the window open', async t => {
  const button = await setup(t, 'main');
  const escape = await setup(t, 'main');
  for (const x of [button, escape]) {
    await openExport(x, 'running');
    x.focus('export-cancel');
  }
  const buttonStart = button.posts().length;
  const escapeStart = escape.posts().length;
  button.click('export-cancel');
  await button.h.settle();
  const expected = button.posts().slice(buttonStart);
  assert.deepEqual(expected.map(([path]) => path), ['api/export_cancel'], 'button control requests one cancel');
  escape.esc();
  await escape.h.settle();
  assert.deepEqual(escape.posts().slice(escapeStart), expected, 'one export cancellation');
  assert.ok(visible(escape.get('export-dialog')), 'cancel leaves export open');
  for (const x of [button, escape]) {
    await x.h.replyPost('api/export_cancel', { accepted: true });
    assert.ok(visible(x.get('export-dialog')), 'window also stays open after the cancel reply');
  }
});

test('library focused search with text: a single Escape clears only the text (E3)', async t => {
  const x = await setup(t);
  await openLibrary(x);
  search(x);
  const before = x.posts();
  const event = x.esc();
  await x.h.settle();
  assert.equal(x.get('library-search').value, '');
  assert.equal(x.h.view().library.query, '');
  assert.ok(event.defaultPrevented, 'the search consumes the key');
  assert.ok(visible(x.get('library-list-stage')), 'the same event does not close the list');
  assert.deepEqual(x.posts(), before);
});

for (const withText of [false, true]) {
  test('library list closes on Escape with ' + (withText ? 'text and focus outside search' : 'empty focused search'), async t => {
    const x = await setup(t, 'select', { dirty: true });
    openPlaylistConfirm(x);
    await openLibrary(x);
    if (withText) search(x);
    x.focus(withText ? 'library-close' : 'library-search');
    const before = x.posts();
    x.esc();
    await x.h.settle();
    assert.equal(visible(x.get('library-dialog')), false, 'Escape closes the list');
    assert.ok(visible(x.get('playlist-confirm')), 'one key leaves the lower confirmation in place');
    assert.deepEqual(x.posts(), before);
  });
}

function focusTarget(x) {
  const { id, tag } = x.doc.activeElement;
  return id ? '#' + id : tag;
}

test('E4 library close restores the same focus as its button', async t => {
  const button = await setup(t);
  const escape = await setup(t);
  for (const x of [button, escape]) {
    await openLibrary(x);
    x.focus('library-close');
  }
  button.click('library-close');
  assert.equal(visible(button.get('library-dialog')), false, 'button control closes');
  escape.esc();
  assert.equal(visible(escape.get('library-dialog')), false, 'Escape closes library');
  assert.equal(focusTarget(escape), focusTarget(button));
});

test('library delete confirmation: Escape returns to the list without deleting', async t => {
  const x = await setup(t);
  await openLibrary(x);
  const deleteButton = x.get('library-list').descendants().find(node => node.getAttribute('data-icon') === 'trash');
  assert.ok(visible(deleteButton), 'delete button is visible');
  assert.equal(deleteButton.click(), true);
  assert.equal(x.h.view().library.confirm.id, SONG.id);
  x.focus('library-confirm-delete');
  const before = x.posts();
  x.esc();
  await x.h.settle();
  assert.equal(x.h.view().library.confirm, null, 'Escape cancels the confirmation');
  assert.ok(visible(x.get('library-list-stage')), 'returns to the list');
  assert.deepEqual(x.h.view().library.items.map(row => row.id), [SONG.id]);
  assert.deepEqual(x.posts(), before, 'no deletion request');
});

test('dirty playlist without a dialog: Escape cancels confirmation (E4 focus)', async t => {
  const button = await setup(t, 'select', { dirty: true });
  const escape = await setup(t, 'select', { dirty: true });
  for (const x of [button, escape]) openPlaylistConfirm(x);
  const before = escape.posts();
  button.click('playlist-confirm-cancel');
  assert.equal(visible(button.get('playlist-confirm')), false, 'button control cancels');
  escape.esc();
  await escape.h.settle();
  assert.equal(visible(escape.get('playlist-confirm')), false, 'Escape cancels the dirty confirmation');
  assert.deepEqual(escape.posts(), before, 'no playlist open request');
  assert.equal(focusTarget(escape), focusTarget(button));
});

for (const [screen, focus] of [['select', 'btn-library-select'], ['wait', 'btn-cancel'], ['main', 'btn-export']]) {
  test('no overlay on ' + screen + ': Escape does nothing', async t => {
    const x = await setup(t, screen);
    x.focus(focus);
    const view = x.h.view();
    const before = x.posts();
    x.esc();
    await x.h.settle();
    assert.deepEqual(x.posts(), before, 'no request, including separation cancellation');
    assert.deepEqual(x.h.view(), view);
    assert.equal(x.doc.activeElement, x.get(focus));
  });
}

for (const unavailable of ['disabled', 'hidden']) {
  test('E1 ' + unavailable + ' top cancel does nothing and does not reach the lower confirmation', async t => {
    const x = await setup(t, 'select', { dirty: true });
    openPlaylistConfirm(x);
    await openLibrary(x);
    x.focus('library-search');
    const close = x.get('library-close');
    assert.ok(visible(close) && !close.disabled);
    close[unavailable] = true;
    const before = x.posts();
    x.esc();
    await x.h.settle();
    assert.ok(visible(x.get('library-list-stage')), 'top dialog stays open');
    assert.ok(visible(x.get('playlist-confirm')), 'lower confirmation stays open');
    assert.deepEqual(x.posts(), before);
  });
}

for (const [name, event] of [
  ['repeat', { repeat: true }],
  ['isComposing', { isComposing: true }],
  ['keyCode 229', { keyCode: 229 }],
]) {
  test('E2 ' + name + ' does not clear focused search text', async t => {
    const x = await setup(t);
    await openLibrary(x);
    search(x);
    x.esc(event);
    assert.equal(x.h.view().library.query, 'Harbor');
    assert.equal(x.get('library-search').value, 'Harbor');
    assert.ok(visible(x.get('library-list-stage')));
  });

  test('E2 ' + name + ' does not close a dialog with no search text', async t => {
    const x = await setup(t);
    await openLibrary(x);
    x.focus('library-close');
    const before = x.posts();
    x.esc(event);
    assert.ok(visible(x.get('library-dialog')));
    assert.deepEqual(x.posts(), before);
  });
}
