'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs } = require('./ui_support.cjs');

const key = 'a'.repeat(64);
const name = 'Evening & morning';
const metadata = { name, dirty: true, last: null };
const snapshot = (file, picking = false, rev = 0) => cs.st('A', {
  playlist: { rev, seq: 0, picking, last_pick: null, ...(file === undefined ? {} : { file }) },
});
const reply = (accepted, reason = null) => ({ accepted, reason, name: accepted ? name : null });
const getFile = h => {
  const view = h.view().playlistFile;
  assert.ok(view, 'getView().playlistFile is missing');
  return view;
};

async function deliver(h, state) {
  await h.advance(0);
  if (!h.queries().length) await h.advance(h.pollMs);
  for (let i = 0; i < 8; i++) {
    if (!h.queries().length) return;
    await h.answer(state);
    await h.advance(0);
  }
  assert.fail('state requests did not drain');
}

const waitingText = CATALOG['playlist.file_waiting'];   // ui.js は、配信口が index.html に入れた辞書を読む

async function loaded(t, state = snapshot(metadata), items = [{ key, title: name, status: 'ready' }]) {
  const h = await cs.boot({ texts: CATALOG });
  t.after(() => h.core.dispose());
  await deliver(h, state);
  const rev = state.playlist.rev;
  await answerList(h, rev, items);
  return h;
}

async function answerList(h, rev, items) {
  h.net.pending('api/playlist')[0].reply({ rev, max: 9, failed: false, items });
  h.net.pending('api/playlist_nav')[0].reply({
    rev, failed: false, nav: Object.fromEntries(['off', 'all', 'one', 'shuffle']
      .map(mode => [mode, { next: false, prev: false }])),
  });
  await h.settle();
  assert.equal(h.view().playlist.loaded, true);
}

function invoke(h, method, ...args) {
  assert.equal(typeof h.core[method], 'function', method + ' is missing');
  const operation = h.core[method](...args);
  // Keep cleanup safe even if an assertion fails with the request in flight.
  Promise.resolve(operation).catch(() => {});
  return { operation };
}

async function start(h, op, as = false) {
  const stateRequests = h.net.all('api/state').length;
  const { operation } = op === 'save' ? invoke(h, 'playlistSaveFile', as) : invoke(h, 'playlistOpenFile');
  await h.settle();
  const requests = h.net.pending('api/playlist_' + op);
  assert.equal(requests.length, 1);
  const [request] = requests;
  assert.equal(request.method, 'POST');
  assert.deepEqual(request.body, op === 'save' ? { as } : {});
  assert.equal(getFile(h).busy, true);
  assert.equal(getFile(h).canOpen, false);
  assert.equal(getFile(h).canSave, false);
  assert.equal(h.view().playlistEdit.canPick, false);
  assert.equal(h.view().playlistEdit.picking, false);
  await h.advance(0);
  assert.equal(h.net.all('api/state').length, stateRequests + 1, 'poll immediately');
  return { request, operation };
}

const idle = { available: true, name, dirty: true, canOpen: true, canSave: true,
  busy: false, note: null, saved: null, askDiscard: false, waiting: false };

test('D2 view fields on a loaded named list', async t => {
  assert.deepEqual(getFile(await loaded(t)), idle);
});

test('D2 empty list permits open but refuses save', async t => {
  const h = await loaded(t, snapshot({ name: null, dirty: false, last: null }), []);
  assert.deepEqual(getFile(h), { ...idle, name: null, dirty: false, canSave: false });
  const { operation } = invoke(h, 'playlistSaveFile', false);
  await h.settle();
  const pending = Symbol();
  assert.deepEqual(await Promise.race([operation, Promise.resolve(pending)]),
    { accepted: false, reason: null, sent: false });
  assert.equal(h.posts('api/playlist_save').length, 0);
});

test('D2 parent picker blocks open and save', async t => {
  const h = await loaded(t, snapshot(metadata, true));
  assert.equal(getFile(h).canOpen, false);
  assert.equal(getFile(h).canSave, false);
  const { operation } = invoke(h, 'playlistOpenFile');
  await h.settle();
  assert.deepEqual(await Promise.race([operation, Promise.resolve(Symbol())]),
    { accepted: false, reason: null, sent: false });
  assert.equal(h.posts('api/playlist_open').length, 0);
});

for (const [label, file] of [
  ['missing', undefined], ['array', []], ['name', { ...metadata, name: 5 }],
  ['dirty', { ...metadata, dirty: 1 }], ['last', { ...metadata, last: 'wrong' }],
]) {
  test('D2 ignores invalid file while keeping playlist: ' + label, async t => {
    const h = await loaded(t, snapshot(file));
    assert.equal(h.view().playlist.available, true);
    assert.equal(getFile(h).available, false);
    assert.equal(getFile(h).canOpen, false);
    assert.equal(getFile(h).canSave, false);
  });
}

for (const [label, op, result, note, saved, as] of [
  ['readable save', 'save', reply(true), null, name, true],
  ['readable open', 'open', reply(true), null, null, false],
  ['refused', 'save', reply(false, 'write_failed'), { op: 'save', reason: 'write_failed' }, null, false],
  ['cancelled', 'open', reply(false, 'dialog_cancelled'), null, null, false],
]) {
  test('D2 direct result: ' + label, async t => {
    const h = await loaded(t);
    const { request } = await start(h, op, as);
    request.reply(result);
    await h.settle();
    assert.equal(getFile(h).busy, false);
    assert.deepEqual(getFile(h).note, note);
    assert.equal(getFile(h).saved, saved);
  });
}

async function expire(h, request, state) {
  const deadline = h.timers.now + 12000;
  while (h.timers.now < deadline - 1) {
    await h.advance(Math.min(h.pollMs, deadline - 1 - h.timers.now));
    if (h.queries().length) await h.answer(state);
  }
  assert.equal(request.aborted, false);
  await h.advance(1);
  assert.equal(request.aborted, true);
  assert.equal(getFile(h).busy, true, 'wait for the parent while picking');
}

const record = (n, op, accepted, reason = null) => ({ n, op, accepted, reason });
for (const [label, last, note, saved] of [
  ['accepted', record(5, 'save', true), null, name],
  ['refused', record(5, 'save', false, 'write_failed'), { op: 'save', reason: 'write_failed' }, null],
  ['unchanged n', record(4, 'save', true), { op: 'save', reason: 'request_failed' }, null],
]) {
  test('D2 12-second timeout: ' + label, async t => {
    const initial = { ...metadata, last: record(4, 'save', true) };
    const h = await loaded(t, snapshot(initial));
    const { request } = await start(h, 'save');
    const picking = snapshot(initial, true);
    await h.answer(picking);
    assert.equal(h.view().playlistEdit.picking, false);
    await expire(h, request, picking);
    await deliver(h, snapshot({ ...initial, last, dirty: !saved }, false, saved ? 1 : 0));
    assert.equal(getFile(h).busy, false);
    assert.deepEqual(getFile(h).note, note);
    assert.equal(getFile(h).saved, saved);
  });
}

test('D2 12-second timeout: wrong op cannot settle the request', async t => {
  const h = await loaded(t);
  const { request } = await start(h, 'save');
  const picking = snapshot(metadata, true);
  await h.answer(picking);
  await expire(h, request, picking);
  await deliver(h, snapshot({ ...metadata, last: record(1, 'open', true) }, true));
  assert.equal(getFile(h).busy, true);
  assert.equal(getFile(h).saved, null);
  assert.equal(getFile(h).note, null);
  await deliver(h, snapshot({ ...metadata, dirty: false, last: record(2, 'save', true) }, false, 1));
  assert.equal(getFile(h).busy, false);
  assert.equal(getFile(h).saved, name);
});

test('D2 parent stops reporting during the POST and its late reply is ignored', async t => {
  const h = await loaded(t);
  const { request } = await start(h, 'save');
  await deliver(h, cs.st('A'));
  if (!request.aborted) request.reply(reply(true));
  await h.settle();
  assert.equal(getFile(h).available, false);
  assert.equal(getFile(h).busy, false);
  assert.equal(getFile(h).note, null);
  assert.equal(getFile(h).saved, null);
});

for (const [action, clear] of [
  ['dismiss', h => assert.equal(h.core.playlistDismiss(), true)],
  ['new open', h => invoke(h, 'playlistOpenFile')],
  ['new save', h => invoke(h, 'playlistSaveFile', false)],
  ['edit', h => invoke(h, 'playlistRemove', key)],
  ['pick', h => invoke(h, 'playlistPick')],
  ['parent stops reporting', h => deliver(h, cs.st('A'))],
]) {
  for (const outcome of ['note', 'saved', 'askDiscard']) {
    test('D2 clears ' + outcome + ' on ' + action, async t => {
      const h = await loaded(t);
      const asking = outcome === 'askDiscard';
      const { request } = await start(h, asking ? 'open' : 'save');
      request.reply(asking ? reply(false, 'unsaved') : outcome === 'saved' ? reply(true) : reply(false, 'write_failed'));
      await h.settle();
      // Let any post-operation refresh complete before starting another action.
      const saved = outcome === 'saved';
      await deliver(h, snapshot(saved
        ? { name, dirty: false, last: record(1, 'save', true) }
        : { ...metadata, last: asking ? record(1, 'open', false, 'unsaved')
          : record(1, 'save', false, 'write_failed') }, false, saved ? 1 : 0));
      for (const q of h.net.pending('api/playlist')) {
        q.reply({ rev: 1, max: 9, failed: false, items: [{ key, title: name, status: 'ready' }] });
      }
      for (const q of h.net.pending('api/playlist_nav')) {
        q.reply({ rev: 1, failed: false, nav: Object.fromEntries(['off', 'all', 'one', 'shuffle']
          .map(mode => [mode, { next: false, prev: false }])) });
      }
      await h.settle();
      assert.notEqual(getFile(h)[outcome], null);
      if (asking) assert.equal(getFile(h).askDiscard, true);
      await clear(h);
      await h.settle();
      if (asking) assert.equal(getFile(h).askDiscard, false);
      assert.equal(getFile(h).note, null);
      assert.equal(getFile(h).saved, null);
    });
  }
}

for (const op of ['save', 'open']) {
  test('D2 starting ' + op + ' clears the previous add result so its own outcome is visible', async t => {
    const h = await loaded(t);
    invoke(h, 'playlistPick');
    await h.settle();
    h.net.pending('api/playlist_pick')[0].reply({ accepted: true, reason: null, added: 2, duplicate: 0,
      unsupported: 0, unreadable: 0, full: 0, over_batch: 0 });
    await deliver(h, snapshot(metadata));
    assert.notEqual(h.view().playlistEdit.pickResult, null);
    await start(h, op);
    assert.equal(h.view().playlistEdit.pickResult, null);
    assert.equal(h.view().playlistEdit.note, null);
    assert.equal(h.view().playlistNote, null);
  });
}

const rows = [
  ['file', 'p', null, null, null, ['sub', 'side-line'], true],
  ['files', 'div', null, 'files', null, [], true],
  ['open-file', 'button', 'open_file', 'open_file_aria', 'folder-open', [], false, true],
  ['save', 'button', 'save', 'save_aria', 'save', [], false, true],
  ['save-as', 'button', 'save_as', null, 'save', [], true, true],
  ['confirm', 'div', null, 'confirm_text', null, [], true],
  ['confirm-text', 'p', 'confirm_text', null, null, ['side-line']],
  ['confirm-open', 'button', 'confirm_open', null, 'folder-open', []],
  ['confirm-cancel', 'button', 'confirm_cancel', null, 'close', []],
];
const id = suffix => 'playlist-' + suffix;
const tr = (key, values = {}) => {
  const template = CATALOG['playlist.' + key];
  assert.equal(typeof template, 'string', 'missing playlist.' + key);
  return template.replace(/\{(\w+)\}/g, (_, field) => values[field]);
};
const decode = s => s.replace(/&(amp|lt|gt|quot|#39|#x27);/g, (_, v) =>
  ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'", '#x27': "'" })[v]);

// These fixtures contain no nested p or button. Groups are checked via
// the order of their opening/closing tags within aside, independently of FakeEl.
const side = () => /<aside\b[^>]*\bid="side"[^>]*>([\s\S]*?)<\/aside>/i
  .exec(HTML)?.[1].replace(/<!--[\s\S]*?-->/g, '') ?? '';
const opening = (tag, suffix) => new RegExp('<' + tag + '\\b[^>]*\\bid="' + id(suffix) + '"[^>]*>', 'i');

for (const [suffix, tag, label, aria, icon, classes, hidden, disabled] of rows) {
  test('D1 static ' + id(suffix), () => {
    const found = opening(tag, suffix).exec(side());
    assert.ok(found, 'missing ' + id(suffix) + ' in aside#side');
    const element = parseHtml(found[0])[id(suffix)];
    assert.equal(element.tag, tag);
    if (hidden) assert.equal(element.hidden, true);
    if (disabled) assert.equal(element.disabled, true);
    for (const cls of classes) assert.ok(element.className.split(/\s+/).includes(cls), cls);
    if (tag === 'div') assert.equal(element.getAttribute('role'), 'group');
    if (icon) assert.equal(element.getAttribute('data-icon'), icon);
    if (aria) {
      assert.equal(element.getAttribute('data-i18n-aria-label'), 'playlist.' + aria);
      assert.equal(decode(element.getAttribute('aria-label') ?? ''), tr(aria));
    }
    if (label || suffix === 'file') {
      const body = side().slice(found.index + found[0].length).split('</' + tag + '>')[0];
      assert.equal(decode(body.trim()), label ? tr(label) : '');
      if (label) assert.equal(element.getAttribute('data-i18n'), 'playlist.' + label);
    }
  });
}

test('D1 groups and order immediately after the heading', () => {
  const body = side();
  let remainder = body.slice(body.indexOf('</h2>') + '</h2>'.length);
  assert.ok(body.includes('</h2>'));
  for (const [tag, suffix] of [['p', 'file'], ['div', 'files'], ['div', 'confirm']]) {
    const open = opening(tag, suffix).exec(remainder.trimStart());
    assert.equal(open?.index, 0, id(suffix));
    const end = remainder.indexOf('</' + tag + '>');
    assert.notEqual(end, -1);
    const content = remainder.slice(0, end);
    const children = suffix === 'files' ? ['open-file', 'save', 'save-as']
      : suffix === 'confirm' ? ['confirm-text', 'confirm-open', 'confirm-cancel'] : [];
    let last = -1;
    for (const child of children) {
      const childTag = rows.find(row => row[0] === child)[1];
      const index = opening(childTag, child).exec(content)?.index ?? -1;
      assert.ok(index > last, id(child));
      last = index;
    }
    remainder = remainder.slice(end + tag.length + 3);
  }
});

function screen(t, h, mock = true) {
  const els = parseHtml(HTML);
  const doc = {
    activeElement: null,
    getElementById: name => els[name] ?? null,
    createElement: tag => decorate(new FakeEl('', tag, {})),
  };
  function decorate(el) {
    el.focus = () => { if (!el.hidden && !el.disabled) doc.activeElement = el; };
    el.blur = () => { if (doc.activeElement === el) doc.activeElement = null; };
    el.append = (...nodes) => nodes.forEach(node => el.appendChild(node));
    el.scrollIntoView = () => {};
    el.removeAttribute = attr => { delete el.attrs[attr]; };
    el.contains = node => el === node || el.descendants().includes(node);
    el.closest = selector => selector === '#' + el.id ? el : el.parentElement?.closest(selector) ?? null;
    for (const [property, attribute] of [['title', 'title'], ['ariaLabel', 'aria-label']]) {
      Object.defineProperty(el, property, {
        get: () => el.getAttribute(attribute),
        set: value => el.setAttribute(attribute, value),
      });
    }
    return el;
  }
  Object.values(els).forEach(decorate);
  // Populate parent links for the served aside's new groups, so contains/closest
  // can be used to track focus. Visibility is inherited through these ancestors.
  for (const [parent, children] of [
    ['side', ['file', 'files', 'confirm']],
    [id('files'), ['open-file', 'save', 'save-as']],
    [id('confirm'), ['confirm-text', 'confirm-open', 'confirm-cancel']],
  ]) {
    for (const child of children) {
      const node = els[id(child)];
      if (node && els[parent]) {
        els[parent].appendChild(node);
        node.parentElement = els[parent];
      }
    }
  }
  const visible = el => !!el && !el.hidden && (!el.parentElement || visible(el.parentElement));
  const calls = [];
  const patch = {};
  const core = mock ? Object.assign(Object.create(h.core), {
    getView: () => ({
      ...h.view(), playlistFile: idle,
      ...patch,
    }),
    playlistOpenFile: (...args) => { calls.push(['open', ...args]); return Promise.resolve(); },
    playlistSaveFile: as => { calls.push(['save', as]); return Promise.resolve(); },
  }) : h.core;
  const raf = new FakeRaf();
  const ui = Ui.createUi({ document: doc, core, StemCore: cs.Core,
    raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  t.after(() => ui.destroy());
  const el = suffix => {
    const node = els[id(suffix)];
    assert.ok(node, 'missing #' + id(suffix));
    return node;
  };
  return {
    el, els, doc, calls, visible,
    set(view) { Object.assign(patch, view); ui.render(); },
    click(suffix) { const node = el(suffix); return visible(node) && node.click(); },
  };
}
async function uiSetup(t) {
  const h = await loaded(t, snapshot(undefined));
  const x = screen(t, h);
  x.set({});
  return { h, x };
}

test('D3 older parent hides every new component and clicking sends zero new requests', async t => {
  const h = await loaded(t, snapshot(undefined));
  const x = screen(t, h, false);
  assert.equal(x.els.side.hidden, false);
  for (const [suffix, tag] of rows) {
    assert.equal(x.visible(x.el(suffix)), false, suffix);
    if (tag === 'button') assert.equal(x.click(suffix), false);
  }
  await h.settle();
  for (const op of ['save', 'open']) assert.equal(h.posts('api/playlist_' + op).length, 0);
});

for (const [label, view, text, group, saveAs] of [
  ['clean', { dirty: false }, 'file_name', true, true],
  ['dirty', {}, 'file_name_changed', true, true],
  ['unnamed', { name: null }, null, true, false],
  ['unavailable', { name: null, available: false }, null, false, false],
]) {
  test('D3 name and group visibility: ' + label, async t => {
    const { x } = await uiSetup(t);
    x.set({ playlistFile: { ...idle, ...view } });
    const file = x.el('file');
    assert.equal(x.visible(file), text !== null);
    if (text) {
      assert.equal(file.textContent, tr(text, { name }));
      assert.equal(file.title, tr(text, { name }));
    }
    assert.equal(x.visible(x.el('files')), group);
    assert.equal(x.visible(x.el('save-as')), saveAs);
  });
}

test('D3 save and save-as forward their flags', async t => {
  const { x } = await uiSetup(t);
  assert.equal(x.click('save'), true);
  assert.equal(x.click('save-as'), true);
  assert.deepEqual(x.calls, [['save', false], ['save', true]]);
});

function showConfirmation(x) {
  assert.equal(x.click('open-file'), true);
  assert.equal(x.visible(x.el('confirm')), true);
  assert.equal(x.el('open-file').disabled, true);
  assert.deepEqual(x.calls, []);
}

test('D3 dirty nonempty list asks and focuses Cancel', async t => {
  const { x } = await uiSetup(t);
  showConfirmation(x);
  assert.equal(x.doc.activeElement, x.el('confirm-cancel'));
  assert.equal(x.click('open-file'), false);
  assert.deepEqual(x.calls, []);
});

for (const label of ['clean', 'empty']) {
  test('D3 open without confirmation: ' + label, async t => {
    const { h, x } = await uiSetup(t);
    x.set(label === 'clean' ? { playlistFile: { ...idle, dirty: false } } : {
      playlist: { ...h.view().playlist, count: 0, items: [] },
      playlistFile: { ...idle, canSave: false },
    });
    assert.equal(x.click('open-file'), true);
    assert.equal(x.visible(x.el('confirm')), false);
    assert.deepEqual(x.calls, [['open']]);
  });
}

for (const [suffix, calls] of [['confirm-open', [['open', [key]]]], ['confirm-cancel', []]]) {
  test('D3 confirmation action and focus return: ' + suffix, async t => {
    const { x } = await uiSetup(t);
    showConfirmation(x);
    x.el(suffix).focus();
    assert.equal(x.click(suffix), true);
    assert.equal(x.visible(x.el('confirm')), false);
    assert.equal(x.doc.activeElement, x.el('open-file'));
    assert.deepEqual(x.calls, calls);
  });
}

test('D3 closing confirmation leaves focus elsewhere alone', async t => {
  const { x } = await uiSetup(t);
  showConfirmation(x);
  x.el('save').focus();
  assert.equal(x.doc.activeElement, x.el('save'));
  x.set({ playlistFile: { ...idle, dirty: false } });
  assert.equal(x.visible(x.el('confirm')), false);
  assert.equal(x.doc.activeElement, x.el('save'));
});

for (const [label, update] of [
  ['clean', () => ({ playlistFile: { ...idle, dirty: false } })],
  ['empty', h => ({ playlist: { ...h.view().playlist, count: 0, items: [] } })],
  ['cannot open', () => ({ playlistFile: { ...idle, canOpen: false, canSave: false } })],
  ['side hidden', () => ({ screen: 'offline' })],
]) {
  test('D3 confirmation auto-hides: ' + label, async t => {
    const { h, x } = await uiSetup(t);
    showConfirmation(x);
    x.set(update(h));
    assert.equal(x.el('confirm').hidden, true);
    assert.deepEqual(x.calls, []);
  });
}

for (const [reason, label] of [
  ['empty', 'reason_empty'], ['bad_file', 'reason_bad_file'], ['write_failed', 'reason_save_failed'],
  ['no_dialog', 'reason_no_dialog'], ['busy', 'reason_busy'], ['request_failed', 'reason_failed'],
]) {
  test('D3 refusal message: ' + reason, async t => {
    const { x } = await uiSetup(t);
    x.set({ playlistFile: { ...idle, note: { op: 'save', reason } }, playlistNote: 'not_found' });
    assert.equal(x.el('message').hidden, false);
    assert.equal(x.el('message').textContent, tr(label));
    assert.equal(x.el('dismiss').hidden, false);
  });
}

test('D3 edit note wins over file refusal', async t => {
  const { h, x } = await uiSetup(t);
  x.set({ playlistEdit: { ...h.view().playlistEdit, note: { op: 'remove', reason: 'busy' } },
    playlistFile: { ...idle, note: { op: 'save', reason: 'write_failed' } } });
  assert.equal(x.el('message').hidden, false);
  assert.equal(x.el('message').textContent, tr('reason_busy'));
});

test('D3 saved message can be dismissed and yields to add result', async t => {
  const { h, x } = await uiSetup(t);
  const pickResult = { accepted: true, reason: null, added: 2, duplicate: 0, unsupported: 0,
    unreadable: 0, full: 0, over_batch: 0 };
  const playlistEdit = { ...h.view().playlistEdit, pickResult };
  x.set({ playlistFile: idle, playlistEdit });
  const added = x.el('result').textContent;
  assert.ok(added && added !== tr('saved', { name }));
  x.set({ playlistFile: { ...idle, saved: name }, playlistEdit });
  assert.equal(x.el('result').hidden, false);
  assert.equal(x.el('result').textContent, added);
  x.set({ playlistEdit: h.view().playlistEdit });
  assert.equal(x.el('result').hidden, false);
  assert.equal(x.el('result').textContent, tr('saved', { name }));
  assert.equal(x.el('dismiss').hidden, false);
});

test('S1 confirmation answers for the list shown when it appeared and asks again on unsaved', async t => {
  const h = await loaded(t, snapshot(metadata, false, 3));
  const x = screen(t, h, false);
  assert.equal(x.click('open-file'), true);
  assert.equal(x.visible(x.el('confirm')), true);
  assert.equal(h.posts('api/playlist_open').length, 0);

  await deliver(h, snapshot(metadata, false, 5));
  await answerList(h, 5, [{ key: 'b'.repeat(64), title: 'Displayed revision five', status: 'ready' }, { key, title: name, status: 'ready' }]);
  await deliver(h, snapshot(metadata, false, 7));
  assert.equal(h.net.pending('api/playlist').length, 1, 'revision seven has not arrived');
  assert.match(x.el('list').descendants().map(el => el.textContent).join(' '), /Displayed revision five/);
  assert.equal(x.click('confirm-open'), true);
  const [request] = h.posts('api/playlist_open');
  assert.deepEqual(request.body, { discard_keys: [key] }, 'the list shown when the question appeared');
  request.reply(reply(false, 'unsaved'));
  await h.settle();
  await deliver(h, snapshot({ ...metadata, last: record(1, 'open', false, 'unsaved') }, false, 7));
  // 新しい並びが画面に届く前に聞くと、答えが古い並びの物になり、同じ事をもう一度聞く
  assert.equal(getFile(h).askDiscard, false);
  assert.equal(x.visible(x.el('confirm')), false);
  const newest = 'c'.repeat(64);
  await answerList(h, 7, [{ key: newest, title: 'Newest', status: 'ready' }]);
  assert.equal(getFile(h).askDiscard, true);
  assert.equal(x.visible(x.el('confirm')), true);
  assert.equal(x.click('confirm-open'), true);
  assert.deepEqual(h.posts('api/playlist_open')[1].body, { discard_keys: [newest] });
});

test('S1 a failed list does not keep the question from appearing', async t => {
  const h = await loaded(t, snapshot({ ...metadata, dirty: false }, false, 3));
  const { request } = await start(h, 'open');
  request.reply(reply(false, 'unsaved'));
  await h.settle();
  await deliver(h, snapshot({ ...metadata, last: record(1, 'open', false, 'unsaved') }, false, 5));
  assert.equal(getFile(h).askDiscard, false);
  h.net.pending('api/playlist')[0].reply({ rev: 5, max: 9, failed: true, items: [] });
  h.net.pending('api/playlist_nav')[0].reply({ rev: 5, failed: true, nav: {} });
  await h.settle();
  assert.equal(getFile(h).askDiscard, true);
});

for (const timedOut of [false, true]) {
  test('S1 parent asks to discard after ' + (timedOut ? '12-second timeout' : 'readable refusal'), async t => {
    const clean = { ...metadata, dirty: false };
    const h = await loaded(t, snapshot(clean), []);
    const x = screen(t, h, false);
    assert.equal(x.click('open-file'), true);
    assert.equal(x.visible(x.el('confirm')), false);
    const [request] = h.posts('api/playlist_open');
    assert.deepEqual(request.body, {});
    const blocked = snapshot(clean, true);
    await deliver(h, blocked);
    if (timedOut) await expire(h, request, blocked);
    else {
      request.reply(reply(false, 'unsaved'));
      await h.settle();
    }
    const refused = { ...clean, last: record(1, 'open', false, 'unsaved') };
    await deliver(h, snapshot(refused));
    assert.equal(getFile(h).note, null);
    assert.equal(getFile(h).askDiscard, true);
    assert.equal(x.visible(x.el('confirm')), true);
    assert.equal(x.el('confirm-text').textContent, tr('confirm_text'));
    assert.equal(x.doc.activeElement, x.el('confirm-cancel'));
    assert.equal(x.el('open-file').disabled, true);

    await deliver(h, snapshot(refused, true));
    assert.equal(getFile(h).askDiscard, true);
    assert.equal(x.visible(x.el('confirm')), false);
    await deliver(h, snapshot(refused));
    assert.equal(x.visible(x.el('confirm')), true);
    assert.equal(x.click('confirm-cancel'), true);
    assert.equal(getFile(h).askDiscard, false);
    assert.equal(x.visible(x.el('confirm')), false);
    assert.equal(h.posts('api/playlist_open').length, 1);
  });
}

test('S1 parent confirmation preserves focus elsewhere and reappears with the side', async t => {
  const { h, x } = await uiSetup(t);
  x.el('save').focus();
  const playlistFile = { ...idle, askDiscard: true, dirty: false };
  x.set({ playlistFile });
  assert.equal(x.visible(x.el('confirm')), true);
  assert.equal(x.doc.activeElement, x.el('save'));
  x.set({ screen: 'offline' });
  assert.equal(x.el('confirm').hidden, true);
  x.set({ screen: h.view().screen });
  assert.equal(x.visible(x.el('confirm')), true);
  assert.equal(x.doc.activeElement, x.el('save'));
});

test('S1 parent confirmation moves focus from Open to Cancel', async t => {
  const { x } = await uiSetup(t);
  x.el('open-file').focus();
  x.set({ playlistFile: { ...idle, askDiscard: true, dirty: false } });
  assert.equal(x.visible(x.el('confirm')), true);
  assert.equal(x.doc.activeElement, x.el('confirm-cancel'));
});

for (const op of ['save', 'open']) {
  test('S2 ' + op + ' waits for a state query sent after the readable reply', async t => {
    const h = await loaded(t);
    const { request } = await start(h, op);
    const [early] = h.queries();
    assert.ok(early);
    request.reply(reply(op === 'save', op === 'open' ? 'dialog_cancelled' : null));
    await h.settle();
    const controls = () => [getFile(h).canOpen, getFile(h).canSave, h.view().playlistEdit.canPick];
    const afterReply = controls();
    const [pending] = h.queries();
    if (!early.aborted) {
      assert.equal(pending, early);
      await h.answer(snapshot(metadata));
      assert.deepEqual(controls(), [false, false, false], 'pre-reply query arrived late');
    }
    assert.deepEqual(afterReply, [false, false, false]);
    await deliver(h, snapshot({ ...metadata, last: record(1, op, op === 'save',
      op === 'open' ? 'dialog_cancelled' : null) }));
    assert.deepEqual(controls(), [true, true, true]);
  });
}

test('S2 previous readable save cannot settle the next save', async t => {
  const h = await loaded(t);
  const first = await start(h, 'save');
  first.request.reply(reply(true));
  await h.settle();
  const previous = { ...metadata, last: record(1, 'save', true) };
  // Deliver the pre-reply query before the first fresh snapshot.
  if (h.queries().length) await h.answer(snapshot(metadata));
  invoke(h, 'playlistSaveFile', false);
  await h.settle();
  const postsBeforeFreshState = h.posts('api/playlist_save').length;
  await deliver(h, snapshot(previous));
  assert.equal(postsBeforeFreshState, 1, 'cannot send the next save with an old last.n');
  const second = await start(h, 'save');
  const picking = snapshot(previous, true);
  await h.answer(picking);
  await expire(h, second.request, picking);
  await deliver(h, picking);
  assert.equal(getFile(h).busy, true);
  assert.equal(getFile(h).saved, null);
  await deliver(h, snapshot({ ...previous, last: record(2, 'save', false, 'write_failed') }));
  assert.equal(getFile(h).saved, null);
  assert.deepEqual(getFile(h).note, { op: 'save', reason: 'write_failed' });
});

test('S3 waiting text appears only between timeout and result', async t => {
  const h = await loaded(t, snapshot({ ...metadata, dirty: false }));
  const x = screen(t, h, false);
  const { request } = await start(h, 'open');
  const picking = snapshot(metadata, true);
  await h.answer(picking);
  const beforeTimeout = getFile(h).waiting;
  assert.equal(x.el('result').hidden, true);
  await expire(h, request, picking);
  assert.equal(x.el('result').textContent, waitingText);
  assert.equal(x.el('result').hidden, false);
  assert.equal(x.el('dismiss').hidden, true);
  assert.equal(beforeTimeout, false);
  assert.equal(getFile(h).waiting, true);
  await deliver(h, snapshot({ ...metadata, last: record(1, 'open', false, 'dialog_cancelled') }));
  assert.equal(getFile(h).waiting, false);
  assert.equal(x.el('result').hidden, true);
});

test('S3 add result takes precedence over waiting text', async t => {
  const { h, x } = await uiSetup(t);
  const playlistEdit = { ...h.view().playlistEdit, pickResult: {
    accepted: true, reason: null, added: 2, duplicate: 0, unsupported: 0,
    unreadable: 0, full: 0, over_batch: 0,
  } };
  x.set({ playlistEdit });
  const added = x.el('result').textContent;
  assert.ok(added && added !== waitingText);
  x.set({ playlistFile: { ...idle, waiting: true } });
  assert.equal(x.el('result').hidden, false);
  assert.equal(x.el('result').textContent, added);
});

for (const suffix of ['confirm-open', 'confirm-cancel']) {
  test('S4 held Enter does not activate ' + suffix + ' until pressed again', async t => {
    const { x } = await uiSetup(t);
    showConfirmation(x);
    const button = x.el(suffix);
    button.focus();
    function press(repeat) {
      let prevented = false;
      button.fire('keydown', { key: 'Enter', repeat, preventDefault() { prevented = true; } });
      // FakeEl has no native button activation.
      if (!prevented) x.click(suffix);
      return prevented;
    }
    assert.equal(press(true), true);
    assert.equal(x.visible(x.el('confirm')), true);
    assert.deepEqual(x.calls, []);
    button.fire('keyup', { key: 'Enter' });
    assert.equal(press(false), false);
    assert.equal(x.visible(x.el('confirm')), false);
    assert.deepEqual(x.calls, suffix === 'confirm-open' ? [['open', [key]]] : []);
  });
}

test('S1 second question answers for the updated list', async t => {
  const other = 'b'.repeat(64);
  const h = await loaded(t, snapshot(metadata, false, 3));
  const x = screen(t, h, false);
  x.click('open-file');
  await deliver(h, snapshot(metadata, false, 5));
  await answerList(h, 5, [{ key, title: name, status: 'ready' }, { key: other, title: 'New', status: 'ready' }]);
  x.click('confirm-open');
  h.posts('api/playlist_open')[0].reply(reply(false, 'unsaved'));
  await h.settle();
  await deliver(h, snapshot({ ...metadata, last: record(1, 'open', false, 'unsaved') }, false, 5));
  assert.equal(x.click('confirm-open'), true);
  assert.deepEqual(h.posts('api/playlist_open')[1].body, { discard_keys: [key, other] });
});

test('S1 nothing visible sends no answer', async t => {
  const { h, x } = await uiSetup(t);
  x.set({ playlist: { ...h.view().playlist, failed: true, items: [], count: 0 },
    playlistFile: { ...idle, askDiscard: true } });
  assert.equal(x.click('confirm-open'), true);
  assert.equal(x.calls.length, 1);
  assert.ok(!Array.isArray(x.calls[0][1]));
});

for (const op of ['save', 'open']) {
  test('D2 an earlier edit that fails late does not hide the ' + op + ' refusal', async t => {
    const h = await loaded(t);
    invoke(h, 'playlistRemove', key);
    await h.settle();
    const [edit] = h.net.pending('api/playlist_remove');
    const { request } = await start(h, op);
    edit.reply({ accepted: false, reason: 'busy' });
    await h.settle();
    request.reply(reply(false, 'write_failed'));
    await h.settle();
    assert.equal(h.view().playlistEdit.note, null);
    assert.deepEqual(getFile(h).note, { op, reason: 'write_failed' });
  });
}
