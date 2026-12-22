'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { HTML, CATALOG, FakeEl, parseHtml, bootUi, cs } = require('./ui_support.cjs');

// Reflect the DOM attributes used by the acceptance checks.
FakeEl.prototype.removeAttribute = function (name) { delete this.attrs[name]; };
Object.defineProperty(FakeEl.prototype, 'title', {
  get() { return this.getAttribute('title') ?? ''; },
  set(value) { this.setAttribute('title', value); },
});
Object.defineProperty(FakeEl.prototype, 'dataset', {
  get() {
    return new Proxy({}, {
      get: (_, key) => this.getAttribute('data-' + key) ?? undefined,
      set: (_, key, value) => { this.setAttribute('data-' + key, value); return true; },
      deleteProperty: (_, key) => { this.removeAttribute('data-' + key); return true; },
    });
  },
});

const parts = ['vocals', 'drums', 'bass', 'other'];
const text = key => {
  assert.equal(typeof CATALOG['page.' + key], 'string', 'missing dictionary entry page.' + key);
  return CATALOG['page.' + key];
};
function element(els, id) {
  assert.ok(els[id], 'missing index.html element #' + id);
  return els[id];
}
const play = 'btn-play-original';
const split = 'btn-split-now';
const note = 'select-original-note';
const badge = 'main-original-badge';
const tracksNote = 'tracks-note';

// The shared model is flat. Keep ancestry and text for initial HTML checks.
function initialNodes() {
  const root = { children: [] };
  const stack = [root];
  const nodes = {};
  const markup = HTML.replace(/<!--[\s\S]*?-->|<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
  for (const match of markup.matchAll(/<(\/?)([a-z][\w-]*)\b[^>]*>|([^<]+)/gi)) {
    const parent = stack.at(-1);
    if (match[3]) {
      for (const node of stack.slice(1)) node.text += match[3];
    } else if (match[1]) {
      stack.pop();
    } else {
      const id = /\sid="([^"]+)"/.exec(match[0])?.[1];
      const node = { id, text: '', parent, previous: parent.children.at(-1), children: [] };
      parent.children.push(node);
      if (id) nodes[id] = node;
      if (!/^(area|base|br|col|embed|hr|img|input|link|meta|param|source|track|wbr)$/i.test(match[2])) {
        stack.push(node);
      }
    }
  }
  return nodes;
}

for (const [id, attrs] of [
  [play, { 'data-icon': 'play', 'data-i18n': 'page.play_original' }],
  [note, { role: 'alert' }],
  [badge, { 'data-i18n': 'page.original_badge' }],
  [tracksNote, { role: 'status', 'data-i18n': 'page.original_tracks_note' }],
  [split, { 'data-icon': 'split', 'data-i18n': 'page.split_now', 'data-i18n-aria-label': 'page.split_now_aria' }],
]) {
  test('D1 initial markup: ' + id, () => {
    const el = element(parseHtml(HTML), id);
    assert.equal(el.hidden, true);
    if (id === play || id === split) {
      assert.equal(el.tag, 'button');
      assert.equal(el.disabled, true);
    }
    for (const [name, value] of Object.entries(attrs)) assert.equal(el.getAttribute(name), value, name);
    const nodes = initialNodes();
    assert.equal(nodes[id].text.trim(), attrs['data-i18n'] ? text(attrs['data-i18n'].slice(5)) : '');
    if (id === split) assert.equal(el.getAttribute('aria-label'), text('split_now_aria'));
  });
}

// 注意: パートの行の入れ物（.tracks）には id を付けない（付けると、基準の版との文の比べの
// 場所の名前が、今ある文まで変わる）。data-mix は、メイン画面の section（screen-main）に書く
const mixHost = 'screen-main';

test('D1 placement', () => {
  const nodes = initialNodes();
  for (const id of [play, note, badge, tracksNote, split]) element(nodes, id);
  nodes.tracks = nodes['gain-vocals'].parent.parent;   // 行（.track）の親 = 入れ物（.tracks）
  for (const part of parts) assert.equal(nodes['gain-' + part].parent.parent, nodes.tracks, part);
  assert.equal(nodes.tracks.id, undefined);
  assert.equal(nodes[play].previous, nodes['btn-start']);
  assert.equal(nodes[note].previous, nodes['select-error']);
  assert.ok(nodes[badge].previous === nodes['main-title'] ||
    nodes[badge].parent.previous === nodes['main-title'] ||
    nodes[badge].parent.previous === nodes['main-title'].parent);
  assert.ok(nodes[tracksNote].previous === nodes.tracks || nodes[tracksNote].parent.previous === nodes.tracks);
  assert.equal(nodes[split].previous, nodes[tracksNote]);
});

async function setup(t) {
  const commands = [];
  const h = await bootUi({
    createCore(options) {
      options.loader.loadOriginal = options.loader.loadStems.bind(options.loader);
      const core = cs.Core.create(options);
      for (const name of ['playOriginal', 'backToSelect', 'startSeparation', 'pickSong']) {
        const command = core[name];
        core[name] = (...args) => {
          commands.push(name);
          return command(...args);
        };
      }
      core.run();
      return core;
    },
  });
  h.commands = commands;
  t.after(() => { h.ui.destroy(); h.core.dispose(); });
  return h;
}

async function main(h, kind, job) {
  const state = { job, source_kind: kind, features: cs.feat(true) };
  await h.poll(cs.st('D', state));
  const load = h.loader.calls.at(-1);
  assert.equal(load?.job, job);
  load.ok();
  await h.settle();
  await h.replyPost('api/load_report');
  await h.poll(cs.st('R', state));
  assert.deepEqual(h.visible(), ['screen-main']);
}

const posts = h => h.posts().map(r => r.path);
async function disabledClick(h, id) {
  const el = element(h.els, id);
  const before = posts(h);
  assert.equal(el.disabled, true, id);
  el.click();
  await h.settle();
  assert.deepEqual(posts(h), before, id);
}

test('D2 original button follows start and isolates its POST while pending', async t => {
  const h = await setup(t);
  const e = h.els;
  await h.answer(cs.st('A', { name: null, select_id: 0 }));
  const button = element(e, play);
  assert.equal(e['btn-start'].hidden, true);
  assert.equal(button.hidden, true);
  await disabledClick(h, play);

  await h.poll(cs.st('S'));
  assert.equal(e['btn-start'].hidden, false);
  assert.equal(button.hidden, false);
  assert.equal(e['btn-start'].disabled, false);
  assert.equal(button.disabled, false);
  assert.equal(e['select-busy'].hidden, true);
  const offset = posts(h).length;
  button.click();
  await h.settle();
  assert.deepEqual(posts(h).slice(offset), ['api/play_original']);
  assert.equal(e['select-busy'].hidden, false);
  assert.equal(e['btn-pick'].disabled, !h.view().canPick);
  await disabledClick(h, play);
  await disabledClick(h, 'btn-start');
  assert.deepEqual(h.commands, ['playOriginal']);
  await h.replyPost('api/play_original', { accepted: false, reason: 'busy' });
  assert.deepEqual(posts(h).slice(offset), ['api/play_original']);
});

for (const [reason, key] of [
  ['busy', 'play_original_busy'],
  ['not_audio', 'play_original_unreadable'],
  ['decode_failed', 'play_original_unreadable'],
  ['invalid', 'play_original_unreadable'],
  ['state', 'play_original_failed'],
  ['stale', 'play_original_failed'],
  ['bad_request', 'play_original_failed'],
  ['request_failed', 'play_original_failed'],
  ['unknown_reason', 'play_original_failed'],
  ['constructor', 'play_original_failed'],
]) {
  test('D4 refusal and reset: ' + reason, async t => {
    const h = await setup(t);
    await h.answer(cs.st('S'));
    const message = element(h.els, note);
    assert.equal(message.hidden, true);
    element(h.els, play).click();
    await h.settle();
    await h.replyPost('api/play_original', { accepted: false, reason });
    assert.equal(message.hidden, false);
    assert.equal(message.textContent, text(key));
    await h.poll(cs.st('S', { select_id: 2 }));
    assert.equal(message.hidden, true);
  });
}

const transport = ['gain-master', 'speed', 'speed-reset', 'btn-play', 'seek',
  'section-mark-a', 'section-mark-b', 'section-clear', 'repeat-toggle'];
const transportState = h => transport.map(id => [id, element(h.els, id).disabled]);

function mixerEnabled(h) {
  for (const part of parts) {
    assert.equal(element(h.els, 'gain-' + part).disabled, false, part);
    assert.equal(element(h.els, 'mute-' + part).disabled, false, part);
  }
}

function outsideOriginal(h) {
  const e = h.els;
  for (const id of [badge, tracksNote, split]) assert.equal(element(e, id).hidden, true, id);
  assert.equal(e[split].disabled, true);
  assert.equal(element(e, mixHost).getAttribute('data-mix'), 'on');
  assert.equal(e['btn-export'].getAttribute('title'), null);
}

test('D3 existing separated controls are available', async t => {
  const h = await setup(t);
  await main(h, 'stems', 1);
  mixerEnabled(h);
  for (const id of ['gain-master', 'btn-play', 'seek', 'btn-export']) {
    assert.equal(h.els[id].disabled, false, id);
  }
});

test('D2 existing select and wait controls retain their states', async t => {
  const h = await setup(t);
  const e = h.els;
  await h.answer(cs.st('A', { name: null, select_id: 0 }));
  assert.deepEqual(h.visible(), ['screen-select']);
  assert.equal(e['btn-start'].hidden, true);
  assert.equal(e['btn-pick'].disabled, false);
  assert.equal(e['select-busy'].hidden, true);
  await h.poll(cs.st('S'));
  assert.deepEqual(h.visible(), ['screen-select']);
  assert.equal(e['btn-start'].hidden, false);
  assert.equal(e['btn-start'].disabled, false);
  assert.equal(e['btn-pick'].disabled, false);
  assert.equal(e['select-busy'].hidden, true);
  await h.poll(cs.st('B', { job: 1, progress: { bar: 0.3 } }));
  assert.deepEqual(h.visible(), ['screen-wait']);
  assert.equal(e['btn-cancel'].disabled, false);
});

test('D3 stems → original → stems restores the mixer and clears indicators', async t => {
  const h = await setup(t);
  const e = h.els;
  await main(h, 'stems', 1);
  const existing = transportState(h);
  await main(h, 'original', 2);
  assert.deepEqual(transportState(h), existing);
  for (const part of parts) {
    const gain = e['gain-' + part];
    assert.equal(gain.disabled, true, part);
    assert.equal(Number(gain.value), 100, part);
    assert.equal(e['gain-label-' + part].textContent, '100%', part);
    await disabledClick(h, 'mute-' + part);
    assert.equal(e['mute-' + part].getAttribute('aria-pressed'), 'false', part);
  }
  assert.equal(element(e, mixHost).getAttribute('data-mix'), 'off');
  for (const id of [badge, tracksNote, split]) assert.equal(element(e, id).hidden, false, id);
  await disabledClick(h, 'btn-export');
  assert.equal(e['btn-export'].getAttribute('title'), text('export_no_stems'));
  assert.equal(e[split].disabled, false);
  await main(h, 'stems', 3);
  mixerEnabled(h);
  outsideOriginal(h);
});

test('D3 split from original isolates its POST and returns to selection', async t => {
  const h = await setup(t);
  await main(h, 'original', 1);
  const button = element(h.els, split);
  const mixer = h.mixers.at(-1);
  h.els['btn-play'].click();
  assert.equal(mixer.state, 'playing');
  assert.equal(button.disabled, false);
  const offset = posts(h).length;
  button.click();
  await h.settle();
  assert.deepEqual(posts(h).slice(offset), ['api/reselect']);
  await disabledClick(h, split);
  assert.deepEqual(h.commands, ['backToSelect']);
  await h.replyPost('api/reselect');
  assert.deepEqual(posts(h).slice(offset), ['api/reselect']);
  await h.poll(cs.st('S', { select_id: 2 }));
  assert.deepEqual(h.visible(), ['screen-select']);
  assert.notEqual(mixer.state, 'playing');
  outsideOriginal(h);
  assert.equal(h.els['btn-start'].disabled, false);
  await disabledClick(h, split);
  // メイン画面を出た後に、つまみの押せない見え方を残さない
  for (const part of parts) assert.equal(h.els['gain-' + part].disabled, false, part);
});

// 未分離の曲の読み込み中（待つ画面）は、
// 書き出しのボタンに理由の title を付けない（付けるのはメイン画面の間だけ）。つまみは、芯の canMix のとおり押せない
test('D3 loading an original: no export title yet, gains follow canMix', async t => {
  const h = await setup(t);
  await h.poll(cs.st('D', { job: 1, source_kind: 'original', features: cs.feat(true) }));
  assert.deepEqual(h.visible(), ['screen-wait']);
  assert.equal(h.view().canMix, false);
  assert.equal(h.els['btn-export'].getAttribute('title'), null);
  assert.equal(element(h.els, 'screen-main').getAttribute('data-mix'), 'on');
  for (const id of [badge, tracksNote, split]) assert.equal(element(h.els, id).hidden, true, id);
  for (const part of parts) assert.equal(h.els['gain-' + part].disabled, true, part);
});

for (const [label, screen, prepare] of [
  ['empty selection', 'select', h => h.answer(cs.st('A', { name: null, select_id: 0 }))],
  ['selected song', 'select', h => h.answer(cs.st('S'))],
  ['waiting', 'wait', h => h.answer(cs.st('B', { job: 1, progress: { bar: 0.3 } }))],
  ['separated song', 'main', h => main(h, 'stems', 1)],
]) {
  test('D3 inactive original indicators: ' + label, async t => {
    const h = await setup(t);
    await prepare(h);
    assert.deepEqual(h.visible(), ['screen-' + screen]);
    outsideOriginal(h);
    assert.equal(element(h.els, note).hidden, true);
  });
}
