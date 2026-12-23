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

const EMPTY = {
  music_dir: { path: null, found: false },
  export_dir: { path: null, found: false },
};
const GONE = 'C:\消えた 曲 & folder';
const OLD = { ...EMPTY, music_dir: { path: GONE, found: false } };
const NEW = 'C:\新しい 曲 & folder';
const controls = ['settings-music-change', 'settings-export-change', 'settings-close'];

function visibleText(node) {
  if (!visible(node)) return '';
  return [node.textContent, ...node.children.map(visibleText)].join(' ').replace(/\s+/g, ' ').trim();
}

async function setup(t, main = false) {
  const h = await cs.boot({ texts: CATALOG });
  const { doc, els } = dom();
  const raf = new FakeRaf();
  const ui = Ui.createUi({ document: doc, core: h.core, StemCore: cs.Core,
    raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  t.after(() => { ui.destroy(); h.core.dispose(); });
  if (main) {
    await h.goMain(5);
    await h.poll(cs.st('R', { job: 5, features: cs.feat(true), export: cs.exs() }));
  } else {
    await h.poll(cs.st('A'));
  }
  const get = id => {
    assert.ok(els[id], 'missing #' + id);
    return els[id];
  };
  const click = id => {
    const el = get(id);
    assert.ok(visible(el), 'visible #' + id);
    el.focus();
    assert.ok(el.click(), 'enabled #' + id);
  };
  const gear = main ? 'btn-settings-main' : 'btn-settings-select';
  const dialog = () => get('settings-dialog');
  const open = async (snapshot = OLD) => {
    click(gear);
    await h.settle();
    const requests = h.net.pending('api/settings');
    assert.equal(requests.length, 1, 'opening fetches current settings');
    assert.equal(requests[0].method, 'GET');
    requests[0].reply(snapshot);
    await h.settle();
    assert.ok(visible(dialog()));
  };
  return { h, doc, get, click, gear, dialog, open, text: () => visibleText(dialog()) };
}

for (const main of [false, true]) {
  test('G1/G2/G6 open from ' + (main ? 'main' : 'select') + ', Close restores focus', async t => {
    const x = await setup(t, main);
    if (main) {
      x.click('btn-play');
      assert.equal(x.h.mixers.at(-1).state, 'playing');
    }
    const gear = x.get(x.gear);
    assert.equal(gear.tag, 'button');
    assert.equal(gear.getAttribute('aria-label'), 'Settings');
    assert.equal(gear.getAttribute('title'), 'Settings');
    assert.equal(visibleText(gear), '');
    await x.open();
    for (const label of ['Settings', 'Songs folder', 'Export folder', 'Close', GONE,
      'This folder was not found',
      "Not set (the last folder you exported to, or the song's folder, is used)"]) {
      assert.ok(x.text().includes(label), label);
    }
    for (const id of controls.slice(0, 2)) assert.equal(visibleText(x.get(id)), 'Change…');
    assert.ok(x.get('app-body').inert);
    if (main) assert.equal(x.h.mixers.at(-1).state, 'playing');
    assert.equal(visible(x.get('export-dialog')), false);
    assert.equal(visible(x.get('library-dialog')), false);
    x.click('settings-close');
    assert.equal(visible(x.dialog()), false);
    assert.ok(!x.get('app-body').inert);
    assert.equal(x.doc.activeElement, gear);
    if (main) assert.equal(x.h.mixers.at(-1).state, 'playing');
  });
}

test('G6 settings and Export cannot be open together', async t => {
  const x = await setup(t, true);
  x.click('btn-export');
  await x.h.settle();
  assert.ok(visible(x.get('export-dialog')));
  const gear = x.get(x.gear);
  gear.focus();
  assert.notEqual(x.doc.activeElement, gear, 'the background gear cannot receive focus');
  assert.equal(visible(x.dialog()), false);
  assert.ok(visible(x.get('export-dialog')));
});

for (const [key, button] of [
  ['music_dir', 'settings-music-change'], ['export_dir', 'settings-export-change'],
]) {
  test('G3/G5 ' + key + ' saves immediately and blocks Close/Escape while picking', async t => {
    const x = await setup(t);
    await x.open(EMPTY);
    assert.ok(x.text().includes('Not set (your Music folder is used)'));
    x.click(button);
    await x.h.settle();
    assert.deepEqual(x.h.posts('api/settings_pick').map(request => request.body), [{ key }]);
    for (const id of controls) assert.ok(x.get(id).disabled, id);
    keydown(x.doc);
    assert.ok(visible(x.dialog()));
    const updated = { ...EMPTY, [key]: { path: NEW, found: true } };
    await x.h.replyPost('api/settings_pick', { accepted: true, reason: null, settings: updated });
    assert.ok(x.text().includes(NEW));
    for (const id of controls) assert.equal(x.get(id).disabled, false, id);
  });
}

for (const reason of ['dialog_cancelled', 'write_failed', 'pick_failed', 'in_managed_dir']) {
  test('G3/G4 ' + reason + ' keeps the previous display', async t => {
    const x = await setup(t);
    await x.open();
    const before = x.text();
    const existing = new Set([x.dialog(), ...x.dialog().descendants()].map(visibleText));
    x.click('settings-export-change');
    await x.h.settle();
    await x.h.replyPost('api/settings_pick', { accepted: false, reason, settings: OLD });
    assert.ok(visible(x.dialog()));
    assert.ok(x.text().includes(GONE));
    assert.ok(x.text().includes('This folder was not found'));
    for (const id of controls) assert.equal(x.get(id).disabled, false, id);
    if (reason === 'dialog_cancelled') {
      assert.equal(x.text(), before);
    } else {
      const added = x.dialog().descendants().map(visibleText).filter(message => message && !existing.has(message));
      const settingsTexts = Object.entries(CATALOG).filter(([key]) => key.startsWith('settings.'))
        .map(([, message]) => message);
      assert.ok(added.some(message => settingsTexts.includes(message)),
        'visible error inside the dialog comes from the settings dictionary');
    }
  });
}

test('G5 Esc ignores repeat/IME and closes with the same focus recovery as Close', async t => {
  const x = await setup(t);
  await x.open();
  x.get('settings-music-change').focus();
  assert.equal(x.doc.activeElement, x.get('settings-music-change'));
  for (const fields of [{ repeat: true }, { isComposing: true }, { keyCode: 229 }]) {
    keydown(x.doc, fields);
    assert.ok(visible(x.dialog()));
  }
  keydown(x.doc);
  assert.equal(visible(x.dialog()), false);
  assert.equal(x.doc.activeElement, x.get(x.gear));
});

test('a lost reply re-reads the saved folders instead of showing the old ones', async t => {
  const x = await setup(t);
  await x.open(OLD);
  x.click('settings-music-change');
  await x.h.settle();
  const pending = x.h.net.pending('api/settings_pick');
  assert.equal(pending.length, 1);
  pending[0].fail();
  await x.h.settle();
  const again = x.h.net.pending('api/settings');
  assert.equal(again.length, 1, 'current settings are fetched again');
  again[0].reply({ ...EMPTY, music_dir: { path: NEW, found: true } });
  await x.h.settle();
  assert.ok(x.text().includes(NEW));
  assert.equal(x.get('settings-close').disabled, false);
});
