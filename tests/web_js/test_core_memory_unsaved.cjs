'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const cs = require('./core_support.cjs');
const { Mixer, FakeCtx, makeBuffer8, makeStretchFactory } = require('./support.cjs');

const RATE = 8000;
const FRAMES = 12 * RATE;
const A = 'a'.repeat(64);
const B = 'b'.repeat(64);
const SAVE = 'api/memory_save';
const SELECT = 'api/playlist_select';
const GO = 'api/playlist_go';
const REPORT = 'api/load_report';
const OPEN = { accepted: true, reason: null, action: 'open' };
const DEBOUNCE_MS = 500;
const INTERVAL_MS = 5000;
const range = (a, b) => ({ start_frame: a * RATE, end_frame: b * RATE });
const OLD = range(2, 4);
const NEW = range(3, 4);

async function setup(t, firstSection = OLD) {
  const audio = [];
  const h = await cs.boot({ createCore(opts) {
    const core = cs.Core.create({
      ...opts,
      config: { ...opts.config, memoryDebounceSec: DEBOUNCE_MS / 1000,
        memoryPositionIntervalSec: INTERVAL_MS / 1000 },
      createMixer(rate, mopts) {
        const ctx = new FakeCtx(rate);
        audio.push(ctx);
        return new Mixer(ctx, { ...mopts, yieldTurn: () => Promise.resolve(),
          createStretch: makeStretchFactory().create });
      },
    });
    core.run();
    return core;
  } });
  t.after(() => h.core.dispose());
  h.audio = audio;
  // Parent records change only when the test accepts a POST. An omitted section preserves it.
  h.records = new Map([
    [A, firstSection === null ? null : { gains: { vocals: 0.5 }, muted: { drums: true },
      position_frame: 7 * RATE, section: firstSection, seq: 1 }],
    [B, { gains: { vocals: 0.75 }, muted: { drums: false }, section: OLD, seq: 1 }],
  ]);
  await load(h, 1, A);
  return h;
}

async function state(h, data) {
  h.core.refresh();
  await h.settle();
  for (let i = 0; i < 3 && h.queries().length; i++) await h.answer(data);
  assert.equal(h.queries().length, 0);
  assert.equal(h.view().state, data.state);
}

async function load(h, job, key, song = h.records.get(key)) {
  const fields = { job, source_kind: 'stems', memory: { key, prefs: {}, song } };
  await state(h, cs.st('D', fields));
  const call = h.loader.calls.find(c => c.job === job && !c.settled);
  assert.ok(call, 'parent open must start loading the source');
  call.ok({ buffer: makeBuffer8(FRAMES, RATE), frames: FRAMES, sampleRate: RATE, meta: {}, sourceKind: 'stems' });
  await h.settle();
  assert.equal(h.posts(REPORT).at(-1)?.body.ok, true);
  await h.replyPost(REPORT);
  await state(h, cs.st('R', fields));
  h.ready = cs.st('R', fields);
  assert.equal(h.view().screen, 'main');
  assert.equal(h.view().job, job);
}

async function reopen(h, job, key, song = h.records.get(key)) {
  const before = h.posts(SELECT).length;
  h.core.playlistSelect(key);
  await h.settle();
  assert.equal(h.posts(SELECT).length, before + 1);
  assert.equal(h.posts(SELECT).at(-1).body.key, key);
  await h.replyPost(SELECT, OPEN);
  await load(h, job, key, song);
}

function sectionView(h, section, position = section ? section.start_frame / RATE : 0) {
  const v = h.view();
  assert.deepEqual([v.sectionA, v.sectionB, v.sectionValid], section
    ? [section.start_frame / RATE, section.end_frame / RATE, true]
    : [null, null, false]);
  assert.equal(h.core.getPosition().seconds, position);
}

function setSection(h) {
  h.core.seekSeconds(3);
  assert.equal(h.core.markA(), true);
  if (h.view().sectionB === null) {
    h.core.seekSeconds(4);
    assert.equal(h.core.markB(), true);
  }
  assert.deepEqual([h.view().sectionA, h.view().sectionB, h.view().sectionValid], [3, 4, true]);
}

function clearSection(h) {
  assert.equal(h.core.clearSection(), true);
}

function pending(h, key, predicate = () => true) {
  const request = h.net.pending(SAVE).find(r => r.body.key === key && predicate(r.body.song));
  assert.ok(request, `expected pending memory POST for ${key[0]}`);
  return request;
}

function receive(h, request) {
  const { key, song } = request.body;
  const prior = h.records.get(key);
  h.records.set(key, { ...prior, ...song, seq: (prior?.seq ?? 0) + 1 });
}

async function accept(h, request) {
  receive(h, request);
  request.reply({ accepted: true });
  await h.settle();
}

const failures = {
  network: request => request.fail(),
  HTTP500: request => request.reply({}, 500),
  refused: request => request.reply({ accepted: false }),
};

async function checkQuiet(h) {
  const count = h.posts(SAVE).length;
  await tick(h, 2 * INTERVAL_MS);
  assert.equal(h.posts(SAVE).length, count, 'retry must stop after acceptance');
}

async function tick(h, milliseconds) {
  // Only the save connection fails in these scenarios. Keep state polling healthy.
  const step = Math.min(h.pollMs, h.stateMs / 2);
  for (let left = milliseconds; left > 0; left -= step) {
    await h.advance(Math.min(left, step));
    for (let i = 0; i < 3 && h.queries().length; i++) await h.answer(h.ready);
  }
  assert.equal(h.view().screen, 'main');
}

for (const [name, original, edit, expected] of [
  ['change', OLD, setSection, NEW],
  ['clear', OLD, clearSection, null],
  ['first section', null, setSection, NEW],
]) {
  test(`R1/R2 reopen before save acceptance: ${name}`, async t => {
    const h = await setup(t, original);
    edit(h);
    assert.equal(h.posts(SAVE).length, 0, 'reopen starts before the debounce');
    await reopen(h, 2, A);
    sectionView(h, expected);
    await h.advance(DEBOUNCE_MS);
    const save = pending(h, A);
    assert.deepEqual(save.body.song.section, expected);
    await accept(h, save);
    await checkQuiet(h);
  });
}

for (const [name, edit, check] of [
  ['gain', h => h.core.setGain('vocals', 0.25), mix => assert.equal(mix.gains.vocals, 0.25)],
  ['mute', h => h.core.toggleMute('drums'), mix => assert.equal(mix.muted.drums, false)],
]) {
  test(`R1/R2 reopen with a delayed ${name} save reply`, async t => {
    const h = await setup(t);
    edit(h);
    await h.advance(DEBOUNCE_MS);
    const save = pending(h, A);
    check(save.body.song);
    await reopen(h, 2, A);
    check(h.view());
    sectionView(h, OLD);
    await accept(h, save);
    await checkQuiet(h);
  });
}

for (const [name, edit, expected, fail] of [
  ['change / network', setSection, NEW, failures.network],
  ['clear / HTTP 500', clearSection, null, failures.HTTP500],
]) {
  test(`R1–R4 failure, leave, return and recover: ${name}`, async t => {
    const h = await setup(t);
    edit(h);
    await h.advance(DEBOUNCE_MS);
    const first = pending(h, A);
    assert.deepEqual(first.body.song.section, expected);
    fail(first);
    await h.settle();
    await reopen(h, 2, B);
    sectionView(h, OLD);
    await reopen(h, 3, A);
    sectionView(h, expected);
    await tick(h, INTERVAL_MS);
    const retry = pending(h, A);
    assert.deepEqual(retry.body.song.section, expected);
    await accept(h, retry);
    assert.deepEqual(h.records.get(A).section, expected);
    assert.equal(h.posts(SAVE).some(r => r.body.key === B), false);
    await checkQuiet(h);
  });
}

test('R3 retries accepted:false while stopped and stops after acceptance', async t => {
  const h = await setup(t);
  setSection(h);
  await h.advance(DEBOUNCE_MS);
  const first = pending(h, A);
  assert.deepEqual(first.body.song.section, NEW);
  failures.refused(first);
  await h.settle();
  assert.equal(h.view().transport, 'stopped');
  await tick(h, INTERVAL_MS);
  const retry = pending(h, A);
  assert.notEqual(retry, first);
  assert.deepEqual(retry.body.song.section, NEW);
  failures.network(retry);
  await h.settle();
  await tick(h, INTERVAL_MS);
  const recovered = pending(h, A);
  assert.notEqual(recovered, retry);
  assert.deepEqual(recovered.body.song.section, NEW);
  await accept(h, recovered);
  assert.deepEqual(h.records.get(A).section, NEW);
  await checkQuiet(h);
});

test('R3 a save on B retries the failed change on A before the periodic interval', async t => {
  const h = await setup(t);
  setSection(h);
  await h.advance(DEBOUNCE_MS);
  failures.network(pending(h, A));
  await h.settle();
  await reopen(h, 2, B);
  // Leaving A is itself a save opportunity. Fail any retry it started.
  for (const request of h.net.pending(SAVE)) failures.network(request);
  await h.settle();
  const before = h.posts(SAVE).length;
  h.core.setGain('vocals', 0.25);
  await h.advance(DEBOUNCE_MS);
  // A serialized sender may complete either song first.
  for (let i = 0; i < 2; i++) {
    const request = h.net.pending(SAVE)[0];
    assert.ok(request, 'the save opportunity must send both songs');
    assert.ok(h.posts(SAVE).indexOf(request) >= before, 'must retry at B’s save opportunity');
    if (request.body.key === A) assert.deepEqual(request.body.song.section, NEW);
    else assert.equal(request.body.song.gains.vocals, 0.25);
    await accept(h, request);
  }
  assert.deepEqual(h.records.get(A).section, NEW);
  assert.equal(h.records.get(B).gains.vocals, 0.25);
  await checkQuiet(h);
});

for (const [name, firstEdit, firstValue, latestEdit, latestValue, deliverFirst] of [
  ['set then clear / delayed HTTP 500', setSection, NEW, clearSection, null, failures.HTTP500],
  ['clear then set / delayed success', clearSection, null, setSection, NEW,
    request => request.reply({ accepted: true })],
]) {
  test(`R3/R4 latest section wins: ${name}`, async t => {
    const h = await setup(t);
    firstEdit(h);
    await h.advance(DEBOUNCE_MS);
    const first = pending(h, A);
    assert.deepEqual(first.body.song.section, firstValue);
    if (firstValue === null) receive(h, first);
    const before = h.posts(SAVE).length;
    latestEdit(h);
    h.core.setGain('vocals', 0.25);
    await h.advance(DEBOUNCE_MS);

    // If both requests are in flight, accept the newer before delivering the older reply.
    // A serialized sender can deliver the latest only after the first request finishes.
    const latest = h.net.pending(SAVE).find(r => r !== first);
    if (latest) {
      assert.deepEqual(latest.body.song.section, latestValue);
      assert.equal(latest.body.song.gains.vocals, 0.25);
      await accept(h, latest);
    }
    deliverFirst(first);
    await h.settle();
    if (!latest) {
      await h.advance(DEBOUNCE_MS);
      const next = pending(h, A);
      assert.deepEqual(next.body.song.section, latestValue);
      assert.equal(next.body.song.gains.vocals, 0.25);
      await accept(h, next);
    }
    for (const request of h.posts(SAVE).slice(before)) {
      assert.deepEqual(request.body.song.section, latestValue);
    }
    assert.deepEqual(h.records.get(A).section, latestValue);
    await reopen(h, 2, A, { section: OLD, seq: 1 });
    sectionView(h, latestValue);
    await checkQuiet(h);
  });
}

test('R4 a later gain save carries the section awaiting its reply', async t => {
  const h = await setup(t);
  const stale = h.records.get(A);
  setSection(h);
  await h.advance(DEBOUNCE_MS);
  const first = pending(h, A);
  assert.deepEqual(first.body.song.section, NEW);
  receive(h, first); // Parent applied the section, but its reply is still delayed.
  await reopen(h, 2, A, stale);
  h.core.setGain('vocals', 0.25);
  await h.advance(DEBOUNCE_MS);
  const ahead = h.net.pending(SAVE).find(r => r !== first);
  if (ahead) {
    assert.deepEqual(ahead.body.song.section, NEW);
    assert.equal(ahead.body.song.gains.vocals, 0.25);
    await accept(h, ahead);
  }
  // Simulate a lost acknowledgement even though the parent applied the write.
  failures.network(first);
  await h.settle();
  if (!ahead) {
    await h.advance(DEBOUNCE_MS);
    const later = pending(h, A, song => song.gains?.vocals === 0.25);
    assert.deepEqual(later.body.song.section, NEW);
    await accept(h, later);
  }
  assert.equal(h.records.get(A).gains.vocals, 0.25);
  assert.deepEqual(h.records.get(A).section, NEW);
  await checkQuiet(h);
});

test('R1/R2 a stale parent snapshot cannot undo an acknowledged section', async t => {
  const h = await setup(t);
  const stale = h.records.get(A);
  setSection(h);
  await h.advance(DEBOUNCE_MS);
  const save = pending(h, A);
  assert.deepEqual(save.body.song.section, NEW);
  await accept(h, save);
  await reopen(h, 2, B);
  await reopen(h, 3, A, stale);
  sectionView(h, NEW);
  await checkQuiet(h);
});

test('R4 automatic advance and a gain edit preserve the hidden section', async t => {
  const h = await setup(t, null);
  h.core.play();
  h.audio.at(-1).skipTo(FRAMES + RATE);
  await h.advance(0);
  assert.deepEqual(h.posts(GO).map(r => r.body), [{ job: 1, dir: 'next', from: 'ended', mode: 'off' }]);
  await h.replyPost(GO, OPEN);
  await load(h, 2, B);
  sectionView(h, null);
  assert.equal(h.view().transport, 'playing');
  h.core.setGain('vocals', 0.25);
  await h.advance(DEBOUNCE_MS);
  const save = pending(h, B);
  assert.equal(save.body.song.gains.vocals, 0.25);
  await accept(h, save);
  assert.deepEqual(h.records.get(B).section, OLD);
  await reopen(h, 3, A);
  await reopen(h, 4, B);
  sectionView(h, OLD);
  assert.equal(h.view().gains.vocals, 0.25);
});

test('R1–R4 opening and leaving untouched songs sends no memory POST', async t => {
  const h = await setup(t, null);
  await reopen(h, 2, B);
  sectionView(h, OLD);
  assert.equal(h.view().gains.vocals, 0.75);
  await reopen(h, 3, A);
  sectionView(h, null);
  await tick(h, 2 * INTERVAL_MS);
  assert.deepEqual(h.posts(SAVE).map(r => r.body), []);
});

test('r4 every memory POST of one window carries an increasing order', async t => {
  const h = await setup(t);
  setSection(h);
  await h.advance(DEBOUNCE_MS);
  failures.network(pending(h, A));
  await h.settle();
  await tick(h, INTERVAL_MS);
  await accept(h, pending(h, A));
  h.core.setMasterGain(0.5);
  await h.advance(DEBOUNCE_MS);
  const orders = h.posts(SAVE).map(r => r.body.order);
  assert.ok(orders.length >= 3);
  assert.equal(new Set(orders.map(o => o[0])).size, 1, 'one window, one name');
  orders.forEach((o, i) => { if (i) assert.ok(o[1] > orders[i - 1][1], JSON.stringify(orders)); });
});
