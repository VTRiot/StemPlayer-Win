'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const cs = require('./core_support.cjs');
const { Mixer, FakeCtx, makeBuffer8, makeStretchFactory } = require('./support.cjs');

const RATE = 8000;
const FRAMES = RATE * 12;
const KEY = 'b'.repeat(64);
const SECTION = { start_frame: RATE * 2, end_frame: RATE * 4 };
const SAVE = 'api/memory_save';
const REPORT = 'api/load_report';
const GO = 'api/playlist_go';
const OPEN = { accepted: true, reason: null, action: 'open' };
const WAIT_MS = 600; // Beyond the 500 ms memory debounce, before periodic position saves.

function remembered(section = SECTION) {
  return { key: KEY, prefs: {}, song: {
    gains: { vocals: 0.5 }, muted: { drums: true }, position_frame: RATE * 7, section, seq: 1,
  } };
}

async function setup(t) {
  const audio = [];
  const h = await cs.boot({ createCore(opts) {
    const core = cs.Core.create({ ...opts, createMixer(rate, mopts) {
      const ctx = new FakeCtx(rate);
      audio.push(ctx);
      return new Mixer(ctx, { ...mopts, yieldTurn: () => Promise.resolve(),
        createStretch: makeStretchFactory().create });
    } });
    core.run();
    return core;
  } });
  h.audio = audio;
  h.loader.loadOriginal = opts => h.loader.loadStems(opts);
  t.after(() => h.core.dispose());
  return h;
}

async function state(h, data) {
  if (!h.queries().length) {
    h.core.refresh();
    await h.settle();
  }
  // An outstanding GET from before a command can be discarded and reissued.
  for (let i = 0; i < 3 && h.queries().length; i++) await h.answer(data);
  assert.equal(h.queries().length, 0);
  assert.equal(h.view().state, data.state);
}

async function load(h, job, memory, source = 'stems') {
  const fields = { job, memory, source_kind: source };
  await state(h, cs.st('D', fields));
  const call = h.loader.calls.find(c => c.job === job && !c.settled);
  assert.ok(call, 'requested source must load');
  const buffer = makeBuffer8(FRAMES, RATE);
  call.ok({ buffer, frames: FRAMES, sampleRate: RATE, meta: {}, sourceKind: source });
  await h.settle();
  assert.equal(h.posts(REPORT).at(-1)?.body.ok, true);
  await h.replyPost(REPORT);
  await state(h, cs.st('R', fields));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.view().job, job);
}

async function request(h, invoke, route, reply = OPEN) {
  const before = h.posts(route).length;
  invoke();
  await h.settle();
  assert.equal(h.posts(route).length, before + 1, route);
  await h.replyPost(route, reply);
  return h.posts(route).at(-1).body;
}

function sectionView(h, marks, position, transport = 'stopped') {
  const v = h.view();
  assert.deepEqual([v.sectionA, v.sectionB, v.sectionValid], marks);
  assert.equal(h.core.getPosition().seconds, position);
  assert.equal(v.transport, transport);
}

async function quiet(h, count = 0) {
  await h.advance(WAIT_MS);
  assert.equal(h.posts(SAVE).length, count, 'unexpected memory POST count');
}

async function save(h, change) {
  const count = h.posts(SAVE).length;
  change();
  await quiet(h, count + 1);
  const body = h.posts(SAVE).at(-1).body;
  assert.equal(body.key, KEY);
  assert.ok(body.song, 'POST must contain this song');
  await h.replyPost(SAVE);
  return body.song;
}

async function automaticAdvance(h) {
  await load(h, 1, null);
  h.core.play();
  h.audio.at(-1).skipTo(FRAMES + RATE);
  await h.advance(0);
  assert.deepEqual(h.posts(GO).map(p => p.body), [{ job: 1, dir: 'next', from: 'ended', mode: 'off' }]);
  await h.replyPost(GO, OPEN);
  await load(h, 2, remembered());
  sectionView(h, [null, null, false], 0, 'playing');
  await quiet(h);
}

for (const route of ['Separated songs', 'Song list', 'Previous', 'Next', 'Select Song']) {
  test('F7a/c/f opens remembered section without playing or saving: ' + route, async t => {
    const h = await setup(t);
    if (route === 'Select Song') {
      await state(h, cs.st('A', { select_id: 0, name: null }));
      await request(h, () => h.core.pickSong(), 'api/pick');
      await state(h, cs.st('S'));
      await request(h, () => h.core.startSeparation(), 'api/start');
    } else {
      await load(h, 1, null);
      if (route === 'Separated songs') {
        assert.equal(h.core.openLibrary(), true);
        await h.settle();
        await h.replyPost('api/library', {
          items: [{ id: KEY, key: KEY, title: 'Saved song', seconds: 12, bytes: 1, valid: true,
            stale: false, unexpected: false, song_exists: true, mtime_ns: 1 }],
          count: 1, totalBytes: 1, warnBytes: 100, tags_pending: false, failed: false,
        });
        await request(h, () => h.core.libraryOpenSong(KEY), 'api/library_open');
      } else if (route === 'Song list') {
        const body = await request(h, () => h.core.playlistSelect(KEY), 'api/playlist_select');
        assert.equal(body.key, KEY);
      } else {
        const next = route === 'Next';
        const body = await request(h, () => next ? h.core.playlistNext() : h.core.playlistPrev(), GO);
        assert.equal(body.from, 'button');
        assert.equal(body.dir, next ? 'next' : 'prev');
      }
    }
    await load(h, 2, remembered());
    await quiet(h);
    sectionView(h, [2, 4, true], 2);
    assert.equal(h.view().gains.vocals, 0.5);
    assert.equal(h.view().muted.drums, true);
  });
}

for (const dir of ['Previous', 'Next']) {
  test('F7c ' + dir + ' while playing keeps playing from A of the remembered section', async t => {
    const h = await setup(t);
    await load(h, 1, null);
    h.core.play();
    assert.equal(h.view().transport, 'playing');
    await request(h, () => dir === 'Next' ? h.core.playlistNext() : h.core.playlistPrev(), GO);
    await load(h, 2, remembered());
    sectionView(h, [2, 4, true], 2, 'playing');
  });
}

for (const [name, value] of [
  ['malformed', { ...SECTION, start_frame: '16000' }],
  ['past the end', { ...SECTION, end_frame: FRAMES + 1 }],
  ['too short', { ...SECTION, end_frame: SECTION.start_frame + 1 }],
  ['absent (legacy)', undefined],
]) {
  test('F7d/e skips section and restores mix: ' + name, async t => {
    const h = await setup(t);
    const memory = remembered();
    if (value === undefined) delete memory.song.section;
    else memory.song.section = value;
    await load(h, 1, memory);
    await quiet(h);
    assert.equal(h.view().gains.vocals, 0.5);
    assert.equal(h.view().muted.drums, true);
    sectionView(h, [null, null, false], 0);
  });
}

test('F7c ended advances at zero, and an unrelated save preserves the remembered section', async t => {
  const h = await setup(t);
  await automaticAdvance(h);
  const song = await save(h, () => h.core.setGain('vocals', 0.25));
  assert.equal(song.gains.vocals, 0.25);
  if (Object.hasOwn(song, 'section')) assert.deepEqual(song.section, SECTION);
});

for (const action of ['markA', 'markB']) {
  test('F7c explicit ' + action + ' after automatic advance updates the remembered section', async t => {
    const h = await setup(t);
    await automaticAdvance(h);
    h.core.pause();
    await quiet(h); // Still at zero, so pausing did not change the saved position baseline.
    assert.equal((await save(h, () => h.core[action]())).section, null);
  });
}

test('R7 Clear is disabled after automatic advance until a mark is placed', async t => {
  const h = await setup(t);
  await automaticAdvance(h);
  h.core.pause();
  await quiet(h);
  const enabled = h.view().canSectionClear;
  const result = h.core.clearSection();
  await h.advance(WAIT_MS);
  assert.deepEqual({
    enabled, result, saves: h.posts(SAVE).map(r => r.body),
  }, { enabled: false, result: false, saves: [] });
  sectionView(h, [null, null, false], 0, 'paused');
  assert.equal(h.core.markA(), true);
  assert.equal(h.view().canSectionClear, true);
});

for (const dir of ['Previous', 'Next']) {
  for (const playing of [false, true]) {
    for (const hasSection of [false, true]) {
      test(`R5 single song ${dir}, playing=${playing}, section=${hasSection}`, async t => {
        const h = await setup(t);
        await load(h, 1, remembered(hasSection ? SECTION : null));
        h.core.seekSeconds(3);
        if (playing) h.core.play();
        assert.equal(h.core.getPosition().seconds, 3);
        const body = await request(h, () => dir === 'Next' ? h.core.playlistNext() : h.core.playlistPrev(),
          GO, { accepted: true, reason: null, action: 'same' });
        assert.deepEqual(body, { job: 1, dir: dir === 'Next' ? 'next' : 'prev', from: 'button', mode: 'off' });
        assert.equal(h.view().job, 1);
        sectionView(h, hasSection ? [2, 4, true] : [null, null, false],
          hasSection ? 2 : 0, playing ? 'playing' : 'stopped');
      });
    }
  }
}

test('R5 lands exactly on A even when the seconds do not convert back to the same frame', async t => {
  // 切り捨てで 1 フレーム手前になる A を、レートごとに探して使う
  let a = 1;
  while (Math.floor(a / RATE * RATE) === a && a < FRAMES / 2) a++;
  const h = await setup(t);
  await load(h, 1, remembered({ start_frame: a, end_frame: a + RATE * 2 }));
  h.core.seekSeconds(3);
  const seeks = [];
  const proto = Mixer.prototype.seek;
  Mixer.prototype.seek = function (frame) { seeks.push(frame); return proto.call(this, frame); };
  t.after(() => { Mixer.prototype.seek = proto; });
  await request(h, () => h.core.playlistNext(), GO, { accepted: true, reason: null, action: 'same' });
  assert.deepEqual(seeks, [a]);
});

test('F7f changing just A schedules a save of the new range', async t => {
  const h = await setup(t);
  await load(h, 1, remembered());
  await quiet(h);
  await save(h, () => h.core.seekSeconds(3));
  assert.deepEqual((await save(h, () => h.core.markA())).section,
    { start_frame: RATE * 3, end_frame: RATE * 4 });
  sectionView(h, [3, 4, true], 3);
});

for (const action of ['clearSection', 'markB']) {
  test('F7b ' + action + ' removes the remembered range', async t => {
    const h = await setup(t);
    await load(h, 1, remembered());
    await quiet(h);
    assert.equal((await save(h, () => h.core[action]())).section, null);
    const marks = action === 'markB' ? [null, 2, false] : [null, null, false];
    sectionView(h, marks, 2);
  });
}

test('F7g original audio does not persist a locally valid section', async t => {
  const h = await setup(t);
  await load(h, 1, remembered(), 'original');
  sectionView(h, [null, null, false], 0);
  h.core.seekSeconds(2);
  h.core.markA();
  h.core.seekSeconds(4);
  h.core.markB();
  assert.deepEqual([h.view().sectionA, h.view().sectionB, h.view().sectionValid], [2, 4, true]);
  await quiet(h);
});

test('F7g speed changes neither schedule memory nor enter a later song save', async t => {
  const h = await setup(t);
  await load(h, 1, { key: KEY, prefs: {}, song: null });
  h.core.setSpeed(1.25);
  await h.settle();
  assert.equal(h.view().speed, 1.25);
  await quiet(h);
  const song = await save(h, () => h.core.setGain('vocals', 0.25));
  assert.deepEqual(Object.keys(song).filter(k => !['gains', 'muted', 'position_frame', 'section'].includes(k)), []);
  const prefs = h.posts(SAVE).at(-1).body.prefs || {};
  assert.deepEqual(Object.keys(prefs).filter(k => !['master', 'repeat', 'repeat_mode'].includes(k)), []);
});
