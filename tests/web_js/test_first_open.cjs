'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { bootUi, FakeEl, cs } = require('./ui_support.cjs');

const KEY = 'a'.repeat(64);
const SONG = { id: KEY, key: KEY, title: 'Harbor', seconds: 40, bytes: 500, valid: true };
const ITEM = { key: KEY, title: SONG.title, status: 'ready' };
const OTHER = { key: 'b'.repeat(64), title: 'Another song', status: 'ready' };
const JOB = 5;
const RATE = 44100;
const destination = { name: 'song.mp3', format: 'mp3' };

FakeEl.prototype.removeAttribute = function (name) { delete this.attrs[name]; };
FakeEl.prototype.scrollIntoView = function () {};

async function boot(t) {
  const h = await bootUi({ onMixerMade(mixer) {
    mixer.seek = frame => { mixer.pos = frame / mixer.rate; mixer._emit('seek'); };
    mixer.positionFrames = () => Math.round(mixer.pos * mixer.rate);
  } });
  t.after(() => { h.ui.destroy(); h.core.dispose(); });
  return h;
}

function click(node) {
  assert.ok(node, 'expected button');
  assert.equal(node.click(), true, node.id || node.className);
}

function buttons(row, cls) {
  return row.descendants().filter(node => node.tag === 'button' && node.className.split(/\s+/).includes(cls));
}

async function list(h, rev, items) {
  await h.poll(cs.st('A', { playlist: { rev, seq: rev, picking: false, last_pick: null } }));
  await h.replyPost('api/playlist', { rev, max: 9, failed: false, items });
  await h.replyPost('api/playlist_nav', { rev, failed: false, nav: {} });
  assert.equal(h.view().playlist.count, items.length);
}

async function library(h) {
  click(h.els['btn-library-select']);
  await h.settle();
  await h.replyPost('api/library', { items: [SONG], count: 1, total_bytes: SONG.bytes,
    warn_bytes: 1000, warn: false, tags_pending: false, failed: false });
  assert.equal(h.els['library-dialog'].hidden, false);
}

function libraryRow(h) {
  assert.equal(h.els['library-list'].children.length, 1);
  return h.els['library-list'].children[0];
}

for (const counts of [[0], [0, 1], [1, 0]]) {
  test('F1 library remains open with Song list counts ' + counts.join(' -> '), async t => {
    const h = await boot(t);
    for (const [rev, count] of counts.entries()) {
      await list(h, rev, count ? [OTHER] : []);
      if (rev === 0) await library(h);
    }
    assert.equal(h.els['library-dialog'].hidden, false);
    const row = libraryRow(h);
    assert.equal(buttons(row, 'library-open').length, 1);
    assert.equal(buttons(row, 'library-delete').length, 1);
    const add = buttons(row, 'library-add');
    assert.equal(add.length, counts.at(-1), 'Add to list presence');
    if (add.length) {
      assert.equal(add[0].hidden, false);
      assert.equal(add[0].disabled, false);
    }
  });
}

async function request(h, node, path) {
  click(node);
  await h.settle();
  assert.equal(h.posts(path).length, 1);
  await h.replyPost(path);
}

for (const source of ['Select Song', 'Separated songs', 'Song list']) {
  test('F2 opens at zero and restores mix from ' + source, async t => {
    const h = await boot(t);
    await list(h, 0, source === 'Song list' ? [ITEM] : []);
    if (source === 'Select Song') {
      await request(h, h.els['btn-pick'], 'api/pick');
      await h.poll(cs.st('S'));
      await request(h, h.els['btn-start'], 'api/start');
    } else if (source === 'Separated songs') {
      await library(h);
      await request(h, buttons(libraryRow(h), 'library-open')[0], 'api/library_open');
    } else {
      await request(h, buttons(h.els['playlist-list'].children[0], 'playlist-open')[0], 'api/playlist_select');
    }

    const memory = { key: KEY, prefs: { master: 0.8 },
      song: { gains: { vocals: 0.5 }, muted: { drums: true }, position_frame: RATE * 10, seq: 1 } };
    await h.poll(cs.st('D', { job: JOB, memory }));
    const load = h.loader.calls.find(call => call.job === JOB && !call.settled);
    assert.ok(load, 'opening requested the audio source');
    load.ok({ ...cs.fakeLoaded(RATE), frames: RATE * 40 });
    await h.settle();
    assert.equal(h.posts('api/load_report').at(-1)?.body.ok, true);
    await h.replyPost('api/load_report');
    await h.poll(cs.st('R', { job: JOB, memory }));
    assert.equal(h.view().screen, 'main');
    assert.equal(h.view().gains.vocals, 0.5);
    assert.equal(h.view().muted.drums, true);
    assert.equal(h.mixers.at(-1).gains.drums, 0);
    assert.equal(h.core.getPosition().seconds, 0, 'remembered position was 10 s');
  });
}

function marks(h, ends = ['A', 'B']) {
  for (const end of ends) {
    h.core.seekSeconds(end === 'A' ? 1 : 2);
    h.core['mark' + end]();
  }
}

async function exportReady(t, ends) {
  const h = await boot(t);
  await h.goMain(JOB);
  await h.poll(cs.st('R', { job: JOB, features: cs.feat(true), export: cs.exs({ job: JOB, destination }) }));
  marks(h, ends);
  click(h.els['btn-export']);
  assert.equal(h.els['export-dialog'].hidden, false);
  return h;
}

function section(h, enabled, on) {
  const button = h.els['export-section'];
  assert.equal(button.disabled, !enabled);
  assert.equal(button.getAttribute('aria-pressed'), String(on));
  return button;
}

test('F3 valid section starts on, including after closing an opted-out dialog', async t => {
  const h = await exportReady(t);
  click(section(h, true, true));
  section(h, true, false);
  click(h.els['export-close']);
  click(h.els['btn-export']);
  section(h, true, true);
});

for (const ends of [[], ['A'], ['B']]) {
  test('F4 section unavailable with marks: ' + (ends.join(', ') || 'none'), async t => {
    const h = await exportReady(t, ends);
    assert.equal(section(h, false, false).click(), false);
    section(h, false, false);
  });
}

test('F4 an enabled choice clears when the section becomes invalid', async t => {
  const h = await exportReady(t);
  const button = h.els['export-section'];
  // Exercise invalidation independently of the default-on acceptance.
  if (button.getAttribute('aria-pressed') === 'false') click(button);
  section(h, true, true);
  h.core.clearSection();
  section(h, false, false);
});

test('F5 opting out persists through a valid section change in the same dialog', async t => {
  const h = await exportReady(t);
  const button = h.els['export-section'];
  if (button.getAttribute('aria-pressed') === 'false') click(button);
  click(section(h, true, true));
  section(h, true, false);
  h.core.seekSeconds(2.5);
  h.core.markB();
  assert.equal(h.els['export-dialog'].hidden, false);
  assert.equal(h.view().exportSectionRange.end, 2.5);
  section(h, true, false);
});

for (const optOut of [false, true]) {
  test('POST export_start ' + (optOut ? 'omits range after opting out' : 'includes the default section range'), async t => {
    const h = await exportReady(t);
    if (optOut) {
      const button = h.els['export-section'];
      if (button.getAttribute('aria-pressed') === 'false') click(button);
      click(section(h, true, true));
      section(h, true, false);
    }
    click(h.els['export-start']);
    await h.settle();
    const posts = h.posts('api/export_start');
    assert.equal(posts.length, 1);
    const body = posts[0].body;
    if (optOut) assert.equal(Object.hasOwn(body, 'range'), false);
    else assert.deepEqual(body.range, { start: RATE, end: 2 * RATE, rate: RATE });
    await h.replyPost('api/export_start');
  });
}
