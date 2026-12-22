'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs } = require('./ui_support.cjs');

const directions = [
  ['D1.01', 'btn-prev', 'prev', 'page.prev_song', 'canPlaylistPrev', 'playlistPrev'],
  ['D1.02', 'btn-next', 'next', 'page.next_song', 'canPlaylistNext', 'playlistNext'],
];
const repeatRows = [
  ['D3.01', 'off', 'false', 'repeat', 'page.repeat_off', false, false],
  ['D3.02', 'all', 'true', 'repeat', 'page.repeat_all', true, false],
  ['D3.03', 'one', 'true', 'repeat-one', 'page.repeat_one', true, true],
  ['D3.04', 'shuffle', 'true', 'shuffle', 'page.repeat_shuffle', true, false],
];
const classHas = (attrs, name) => (attrs.class ?? '').split(/\s+/).includes(name);

function tr(key) {
  assert.equal(typeof CATALOG[key], 'string', 'missing dictionary entry ' + key);
  return CATALOG[key];
}

// ui_support keeps only IDs. Read the footer tree to check actual siblings,
// nesting, and served text, including unnamed elements.
function footer() {
  const html = HTML.replace(/<!--[\s\S]*?-->/g, '');
  const root = { children: [] };
  const stack = [root];
  const voidTags = ['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr'];
  const attrsOf = source => Object.fromEntries(Array.from(
    source.matchAll(/([^\s=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g),
    ([, key, double, single, bare]) => [key.toLowerCase(), double ?? single ?? bare ?? ''],
  ));
  for (const [token, close, rawTag, source] of html.matchAll(/<(\/?)([a-z][\w-]*)((?:[^<>"']|"[^"]*"|'[^']*')*)>|[^<]+/gi)) {
    const parent = stack.at(-1);
    const tag = rawTag?.toLowerCase();
    if (parent === root && (tag !== 'footer' || close)) continue;
    if (!tag) {
      parent.text += token;
    } else if (close) {
      assert.equal(parent.tag, tag, 'footer markup nesting');
      stack.pop();
      if (stack.length === 1) {
        if (classHas(parent.attrs, 'transport')) return parent;
        root.children.length = 0;
      }
    } else {
      const node = { tag, attrs: attrsOf(source), text: '', children: [] };
      parent.children.push(node);
      if (!voidTags.includes(tag)) stack.push(node);
    }
  }
  assert.fail('missing footer.transport');
}

function findNode(parent, predicate, description) {
  const nodes = parent.children.filter(predicate);
  assert.equal(nodes.length, 1, description);
  return nodes[0];
}

const childById = (parent, id) => findNode(parent, node => node.attrs.id === id, '#' + id);
const repeatGroup = parent => findNode(parent,
  node => node.tag === 'div' && classHas(node.attrs, 'repeat'), 'div.repeat');

function staticLabel(node, key) {
  assert.equal(node.attrs['data-i18n'], key);
  assert.equal(node.text.trim(), tr(key));
}

for (const [row, id, icon, key] of directions) {
  test(`${row} initial ${id}`, () => {
    const button = childById(footer(), id);
    assert.equal(button.tag, 'button');
    assert.ok(classHas(button.attrs, 'btn'));
    assert.ok(Object.hasOwn(button.attrs, 'disabled'));
    assert.ok(Object.hasOwn(button.attrs, 'hidden'));
    assert.equal(button.attrs['data-icon'], icon);
    staticLabel(button, key);
  });
}

test('D1.03 initial repeat-toggle', () => {
  const button = childById(repeatGroup(footer()), 'repeat-toggle');
  assert.equal(button.tag, 'button');
  assert.ok(Object.hasOwn(button.attrs, 'disabled'));
  assert.equal(Object.hasOwn(button.attrs, 'hidden'), false);
  for (const [attr, expected] of [
    ['data-icon', 'repeat'], ['data-mode', 'off'], ['data-on', 'false'], ['data-active', 'false'],
    ['role', undefined], ['aria-checked', undefined],
  ]) assert.equal(button.attrs[attr], expected, attr);
});

test('D1.04 initial repeat-name', () => {
  const name = childById(childById(repeatGroup(footer()), 'repeat-toggle'), 'repeat-name');
  assert.equal(name.tag, 'span');
  assert.ok(classHas(name.attrs, 'repeat-name'));
  staticLabel(name, 'page.repeat_off');
});

test('D1.05 footer order and adjacency', () => {
  const bar = footer();
  const nodes = ['btn-prev', 'btn-play', 'btn-next'].map(id => childById(bar, id));
  const [prev, play, next] = nodes.map(node => bar.children.indexOf(node));
  assert.equal(prev + 1, play);
  assert.equal(play + 1, next);
  assert.ok(next < bar.children.indexOf(repeatGroup(bar)));
});

test('D1.06 no repeat knob', () => {
  function walk(node) {
    assert.equal(classHas(node.attrs, 'repeat-knob'), false);
    node.children.forEach(walk);
  }
  walk(footer());
});

test('D1.07 repeat-note stays in the repeat group', () => {
  const note = childById(repeatGroup(footer()), 'repeat-note');
  assert.equal(note.tag, 'span');
  assert.ok(classHas(note.attrs, 'repeat-note'));
  assert.equal(note.attrs.role, 'status');
  assert.equal(note.attrs['aria-live'], 'polite');
  assert.equal(note.text.trim(), '');
});

// Reflect public DOM properties used by either style of UI implementation.
class TransportEl extends FakeEl {
  setAttribute(name, value) {
    super.setAttribute(name, value);
    if (name === 'hidden' || name === 'disabled') this[name] = true;
  }
  getAttribute(name) {
    if (name === 'hidden' || name === 'disabled') return this[name] ? '' : null;
    return super.getAttribute(name);
  }
  focus() { if (!this.disabled && !this.hidden && this.doc) this.doc.activeElement = this; }
  removeAttribute(name) {
    delete this.attrs[name];
    if (name === 'hidden' || name === 'disabled') this[name] = false;
  }
  toggleAttribute(name, force = this.getAttribute(name) === null) {
    if (force) this.setAttribute(name, '');
    else this.removeAttribute(name);
    return Boolean(force);
  }
  get title() { return this.getAttribute('title') ?? ''; }
  set title(value) { this.setAttribute('title', value); }
  get innerText() { return this.textContent; }
  set innerText(value) { this.textContent = String(value); }
  get ariaLabel() { return this.getAttribute('aria-label'); }
  set ariaLabel(value) {
    if (value === null) this.removeAttribute('aria-label');
    else this.setAttribute('aria-label', value);
  }
  get dataset() {
    const attr = key => 'data-' + key.replace(/[A-Z]/g, ch => '-' + ch.toLowerCase());
    return new Proxy({}, {
      get: (_, key) => this.getAttribute(attr(key)) ?? undefined,
      set: (_, key, value) => { this.setAttribute(attr(key), value); return true; },
      deleteProperty: (_, key) => { this.removeAttribute(attr(key)); return true; },
    });
  }
}

const playlist = available => ({ available, loaded: available, failed: false, max: 9, count: 0, items: [] });
const methods = ['playlistPrev', 'playlistNext', 'cycleRepeat', 'toggleRepeat', 'setRepeat', 'setRepeatMode',
  'playlistMoveBy', 'playlistRemove', 'playlistSelect'];

async function boot(t, mock) {
  const h = await cs.boot({ texts: CATALOG });
  t.after(() => h.core.dispose());
  const els = parseHtml(HTML);
  for (const el of Object.values(els)) Object.setPrototypeOf(el, TransportEl.prototype);
  const document = {
    getElementById: id => els[id] ?? null,
    createElement: tag => new TransportEl('', tag, {}),
    body: new TransportEl('', 'body', {}),
  };
  document.activeElement = document.body;
  const docListeners = [];
  document.addEventListener = (type, fn) => docListeners.push([type, fn]);
  document.removeEventListener = (type, fn) => docListeners.splice(docListeners.findIndex(l => l[0] === type && l[1] === fn), 1);
  document.fire = (type, event) => docListeners.filter(l => l[0] === type).forEach(l => l[1](event));
  for (const el of Object.values(els)) el.doc = document;
  const extra = {};
  const calls = [];
  const core = mock ? {
    getView: () => ({ ...h.core.getView(), ...extra }),
    getPosition: () => h.core.getPosition(),
    subscribe: fn => h.core.subscribe(fn),
  } : h.core;
  if (mock) {
    for (const name of methods) {
      core[name] = (...args) => {
        calls.push([name, ...args]);
        if (name === 'cycleRepeat') return 'all';
        if (name === 'toggleRepeat' || name === 'setRepeat') return true;
        if (name === 'setRepeatMode') return args[0];
        return mock.reject === name ? Promise.reject(new Error(name)) : Promise.resolve();
      };
    }
  }
  const raf = new FakeRaf();
  const ui = Ui.createUi({ document, core, StemCore: cs.Core,
    raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  t.after(() => ui.destroy());
  await h.poll(cs.st('A', { memory: { key: null, prefs: {}, song: null } }));
  await h.goMain(1);
  return {
    h, calls, ui, doc: document,
    // ブラウザの決まり: 押せなくなった部品は、次の描画で焦点を失う
    fixFocus() { if (document.activeElement.disabled) document.activeElement = document.body; },
    el(id) {
      assert.ok(els[id], 'missing #' + id);
      return els[id];
    },
    set(view) { Object.assign(extra, view); ui.render(); },
  };
}

for (const [, id, , , can, method] of directions) {
  for (const [label, value, visible] of [
    ['available', playlist(true), true],
    ['unavailable', playlist(false), false],
    ['missing', undefined, false],
  ]) {
    for (const allowed of [false, true]) {
      test(`D2.01 D2.02 D2.03 ${id} ${label} can=${allowed}`, async t => {
        const x = await boot(t, {});
        x.set({ playlist: playlist(true), [can]: !allowed });
        x.set({ playlist: value, [can]: allowed });
        const button = x.el(id);
        assert.equal(button.hidden, !visible);
        if (visible || !allowed) assert.equal(button.disabled, !allowed);
        assert.equal(button.click(), visible && allowed);
        await x.h.settle();
        assert.deepEqual(x.calls, visible && allowed ? [[method]] : []);
      });
    }
  }

  test(`D2.04 ${id} rejected Promise stays in the UI`, async t => {
    const x = await boot(t, { reject: method });
    x.set({ playlist: playlist(true), [can]: true });
    assert.equal(x.el(id).click(), true);
    // Give Node an event-loop turn to report an unhandled rejection to node:test.
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(x.calls, [[method]]);
  });
}

for (const [row, mode, on, icon, key, active, legacyRepeat] of repeatRows) {
  test(`${row} D3.05 renders ${mode} label, icon and accessible name`, async t => {
    const x = await boot(t, {});
    if (mode === 'off') x.set({ repeatMode: 'all', repeatActive: true });
    x.set({ repeatMode: mode, repeat: legacyRepeat, repeatActive: active, canRepeat: true });
    const button = x.el('repeat-toggle');
    assert.equal(button.getAttribute('data-mode'), mode);
    assert.equal(button.getAttribute('data-on'), on);
    assert.equal(button.getAttribute('data-icon'), icon);
    assert.equal(button.getAttribute('role'), null);
    assert.equal(button.getAttribute('aria-checked'), null);
    const label = tr(key);
    assert.equal(x.el('repeat-name').textContent, label);
    const name = tr('page.repeat_aria').replace('{mode}', label);
    assert.equal(button.getAttribute('aria-label'), name);
    assert.equal(button.getAttribute('title'), name);
  });

  test(`${row} D3.06 D3.07 section override notice for ${mode}`, async t => {
    const x = await boot(t, {});
    const button = x.el('repeat-toggle');
    const note = x.el('repeat-note');
    x.set({ repeatMode: mode, repeat: legacyRepeat, repeatActive: active, canRepeat: true });
    assert.equal(button.getAttribute('data-active'), String(active));
    assert.equal(note.textContent, '');
    x.set({ sectionKind: 'valid', sectionValid: true, repeatActive: false });
    assert.equal(button.getAttribute('data-active'), 'false');
    assert.equal(note.textContent, mode === 'off' ? '' : tr('page.repeat_overridden'));
    x.set({ sectionKind: 'none', sectionValid: false, repeatActive: active });
    assert.equal(button.getAttribute('data-active'), String(active));
    assert.equal(note.textContent, '');
  });
}

test('D3.06 D3.08 repeat canRepeat gates one cycleRepeat call', async t => {
  const x = await boot(t, {});
  const button = x.el('repeat-toggle');
  x.set({ canRepeat: false });
  assert.equal(button.disabled, true);
  assert.equal(button.click(), false);
  assert.deepEqual(x.calls, []);
  x.set({ canRepeat: true });
  assert.equal(button.disabled, false);
  assert.equal(button.click(), true);
  await x.h.settle();
  assert.deepEqual(x.calls, [['cycleRepeat']]);
});

const SAVE = 'api/memory_save';
const LIST = 'api/playlist';
const NAV = 'api/playlist_nav';
const GO = 'api/playlist_go';

async function supplyPlaylist(h, nav) {
  const rev = 0;
  await h.poll(cs.st('R', { job: 1, playlist: { rev, seq: 0 } }));
  const items = [
    { key: 'a'.repeat(64), title: 'First', status: 'ready' },
    { key: 'b'.repeat(64), title: 'Second', status: 'ready' },
  ];
  for (const [path, body] of [
    [LIST, { rev, max: 9, items, failed: false }],
    [NAV, { rev, nav, failed: false }],
  ]) {
    const pending = h.net.pending(path);
    assert.equal(pending.length, 1, path);
    pending[0].reply(body);
  }
  await h.settle();
}

test('D3.08 real core cycles four presses and saves repeat_mode', async t => {
  const x = await boot(t);
  const { h } = x;
  const button = x.el('repeat-toggle');
  assert.equal(h.view().repeatMode, 'off');
  assert.equal(button.getAttribute('data-mode'), 'off');
  for (const mode of ['all', 'one', 'shuffle', 'off']) {
    assert.equal(button.click(), true);
    assert.equal(h.view().repeatMode, mode);
    assert.equal(button.getAttribute('data-mode'), mode);
    const previousSaves = h.posts(SAVE).length;
    // The existing core tests allow 600 ms for the 500 ms prefs debounce.
    await h.advance(600);
    const saves = h.posts(SAVE).slice(previousSaves);
    assert.equal(saves.length, 1, mode);
    assert.equal(saves[0].body.prefs?.repeat_mode, mode);
    await h.replyPost(SAVE);
  }
});

test('D2.01 D2.02 D3.08 real core draws each nav row immediately', async t => {
  const x = await boot(t);
  const { h } = x;
  await supplyPlaylist(h, {
    off: { prev: false, next: true },
    all: { prev: true, next: false },
    one: { prev: true, next: true },
    shuffle: { prev: false, next: false },
  });
  const prev = x.el('btn-prev');
  const next = x.el('btn-next');
  const repeat = x.el('repeat-toggle');
  const navCount = h.net.all(NAV).length;
  const snapshots = [
    ['off', true, false], ['all', false, true], ['one', false, false],
    ['shuffle', true, true], ['off', true, false],
  ];
  for (const [index, [mode, prevDisabled, nextDisabled]] of snapshots.entries()) {
    if (index > 0) assert.equal(repeat.click(), true);
    assert.equal(repeat.getAttribute('data-mode'), mode);
    assert.deepEqual([prev.hidden, next.hidden], [false, false], mode);
    assert.deepEqual([prev.disabled, next.disabled], [prevDisabled, nextDisabled], mode);
    assert.equal(h.net.all(NAV).length, navCount);
  }
});

test('D2.03 D3.08 real core Next posts once with the current repeat mode', async t => {
  const x = await boot(t);
  const { h } = x;
  await supplyPlaylist(h, {
    off: { prev: false, next: false },
    all: { prev: false, next: true },
    one: { prev: false, next: false },
    shuffle: { prev: false, next: false },
  });
  assert.equal(x.el('repeat-toggle').click(), true);
  assert.equal(h.view().repeatMode, 'all');
  assert.equal(x.el('btn-next').click(), true);
  await h.settle();
  const posts = h.posts(GO);
  assert.equal(posts.length, 1);
  assert.deepEqual(posts[0].body, { job: 1, dir: 'next', from: 'button', mode: 'all' });
  await h.replyPost(GO, { accepted: true, action: 'open' });
  assert.equal(h.posts(GO).length, 1);
});

// ---- 押したボタンへ焦点を戻す ----
const EDIT = { canEdit: true, canPick: true, picking: false, note: null, pickResult: null };
const listOf = keys => ({ available: true, loaded: true, failed: false, max: 9, count: keys.length,
  items: keys.map(key => ({ key, title: key, status: 'ready', current: false, canOpen: true })) });
const editing = on => ({ playlistEdit: { ...EDIT, canEdit: on } });
const keepers = [
  ['btn-prev', on => ({ canPlaylistPrev: on })],
  ['btn-next', on => ({ canPlaylistNext: on })],
  ['playlist-up', editing],
  ['playlist-down', editing],
  ['playlist-remove', editing],
];
const KEYBOARD = { detail: 0 };
const MOUSE = { detail: 1 };

// 焦点を持ったボタンを press で押し（null なら押さない）、待ちで押せなくなって、ブラウザが焦点を外した所まで進める
async function pressAndWait(t, [id, view], press) {
  const x = await boot(t, {});
  x.set({ playlist: listOf(['a', 'b', 'c']), playlistEdit: EDIT, canPlaylistPrev: true, canPlaylistNext: true });
  x.el('playlist-list').children[1].children[1].click();   // まん中の曲を選ぶ
  const button = x.el(id);
  assert.equal(button.disabled, false);
  button.focus();
  if (press !== null) button.fire('click', press);
  assert.equal(x.calls.length, press === null ? 0 : 1);
  x.set(view(false));
  assert.equal(button.disabled, true);
  x.fixFocus();
  x.set({});
  assert.equal(x.doc.activeElement, x.doc.body);
  return { x, button, ready() { x.set(view(true)); assert.equal(button.disabled, false); } };
}

for (const row of keepers) {
  const id = row[0];
  test(`R2-1 ${id} pressed by a key gets the focus back once`, async t => {
    const { x, button, ready } = await pressAndWait(t, row, KEYBOARD);
    ready();
    assert.equal(x.doc.activeElement, button);
    x.doc.activeElement = x.doc.body;
    x.set({});
    assert.equal(x.doc.activeElement, x.doc.body);
  });

  for (const [label, act] of [
    ['another key', x => x.doc.fire('keydown', { key: 'Tab', repeat: false })],
    ['the pointer', x => x.doc.fire('pointerdown', {})],
    ['focus elsewhere', x => { x.el('btn-play').focus(); x.set({}); }],
  ]) {
    test(`R2-1 ${id} does not take the focus back after ${label}`, async t => {
      const { x, ready } = await pressAndWait(t, row, KEYBOARD);
      act(x);
      x.doc.activeElement = x.doc.body;   // 移った先が消えて、焦点が body に戻った
      ready();
      assert.equal(x.doc.activeElement, x.doc.body);
    });
  }

  for (const [label, press] of [['a mouse press', MOUSE], ['no press at all', null]]) {
    test(`R2-2 ${id} does not take the focus after ${label}`, async t => {
      const { x, ready } = await pressAndWait(t, row, press);
      ready();
      assert.equal(x.doc.activeElement, x.doc.body);
    });
  }

  test(`R2-3 ${id} is not pressed again by a held Enter`, async t => {
    const { x, button, ready } = await pressAndWait(t, row, KEYBOARD);
    const down = (target, event) => {
      let prevented = false;
      target.fire('keydown', { ...event, preventDefault() { prevented = true; } });
      return prevented;
    };
    x.doc.fire('keydown', { key: 'Enter', repeat: true });   // 押したままの反復は、使う人の新しい操作ではない
    ready();
    assert.equal(x.doc.activeElement, button);
    assert.equal(down(button, { key: 'Enter', repeat: true }), true);
    assert.equal(down(button, { key: 'Enter', repeat: false }), false);
    assert.equal(down(button, { key: 'Tab', repeat: true }), false);
  });
}

test('R2-4 a destroyed UI does not open songs from the rows', async t => {
  const x = await boot(t, {});
  x.set({ playlist: listOf(['a', 'b']) });
  const [open, name] = x.el('playlist-list').children[0].children;
  name.fire('click', { detail: 1 });
  x.ui.destroy();
  open.click();
  name.fire('dblclick', {});
  assert.deepEqual(x.calls, []);
});

for (const first of ['prev', 'next']) {
  for (const second of ['prev', 'next']) {
    test(`R1-3 real core ${first} then ${second}: one POST until the next song is ready`, async t => {
      const x = await boot(t);
      const { h } = x;
      const both = { prev: true, next: true };
      const nav = { off: both, all: both, one: both, shuffle: both };
      const refused = label => {
        assert.deepEqual([x.el('btn-prev').disabled, x.el('btn-next').disabled], [true, true], label);
        assert.equal(x.el('btn-' + second).click(), false, label);
        assert.equal(h.posts(GO).length, 1, label);
      };
      await supplyPlaylist(h, nav);
      assert.equal(x.el('btn-' + first).click(), true);
      refused('before the request leaves');
      await h.settle();
      refused('while the request is waiting');
      await h.replyPost(GO, { accepted: true, action: 'same' });
      // 返事の後は、列と行き先を取り直すまで押せない
      refused('before the list is loaded again');
      const rev = 0;
      const items = ['a', 'b'].map(k => ({ key: k.repeat(64), title: k, status: 'ready' }));
      await h.poll(cs.st('R', { job: 1, playlist: { rev, seq: 1 } }));
      for (const [path, body] of [[LIST, { rev, max: 9, items, failed: false }], [NAV, { rev, nav, failed: false }]]) {
        for (const p of h.net.pending(path)) p.reply(body);
      }
      await h.settle();
      assert.equal(x.el('btn-' + second).click(), true);
      await h.settle();
      assert.deepEqual(h.posts(GO).map(p => p.body.dir), [first, second]);
    });
  }
}

for (const canRepeat of [true, false]) {
  for (const section of [false, true]) {
    test(`R1-4 every repeat mode is drawn in full with canRepeat=${canRepeat} section=${section}`, async t => {
      const x = await boot(t, {});
      const button = x.el('repeat-toggle');
      for (const [, mode, on, icon, key, active, legacy] of repeatRows) {
        const isActive = active && !section;
        x.set({ repeatMode: mode, repeat: legacy, repeatActive: isActive, canRepeat,
          sectionKind: section ? 'valid' : 'none', sectionValid: section });
        const label = tr(key);
        const name = tr('page.repeat_aria').replace('{mode}', label);
        assert.equal(button.disabled, !canRepeat);
        assert.deepEqual(['data-mode', 'data-on', 'data-icon', 'data-active', 'aria-label', 'title'].map(a => button.getAttribute(a)),
          [mode, on, icon, String(isActive), name, name]);
        assert.equal(x.el('repeat-name').textContent, label);
        assert.equal(x.el('repeat-note').textContent, section && mode !== 'off' ? tr('page.repeat_overridden') : '');
      }
    });
  }
}
