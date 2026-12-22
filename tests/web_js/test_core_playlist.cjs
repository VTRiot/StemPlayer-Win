'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { boot, st, fakeLoaded, loadErr } = require('./core_support.cjs');

const GO = 'api/playlist_go';
const SELECT = 'api/playlist_select';
const REPORT = 'api/load_report';
const SAVE = 'api/memory_save';
const KEY = 'b'.repeat(64);
const POSITION = 441000;
const GAINS = { vocals: 0.5, drums: 0.25, bass: 0.8, other: 0.75 };
const MUTED = { vocals: false, drums: true, bass: false, other: true };
const REFUSED = { accepted: false, reason: null, sent: false };
const OPEN = { accepted: true, reason: null, action: 'open' };
const SAME = { accepted: true, reason: null, action: 'same' };
const deny = (reason) => ({ accepted: false, reason });
const memory = (job) => ({
  key: (job === 1 ? 'a' : 'b').repeat(64),
  prefs: {},
  song: { gains: GAINS, muted: MUTED, position_frame: POSITION, seq: 3 },
});
const ports = [
  ['playlistNext', GO, [], { dir: 'next', from: 'button' }],
  ['playlistPrev', GO, [], { dir: 'prev', from: 'button' }],
  ['playlistSelect', SELECT, [KEY], { key: KEY }],
];
const last = (h) => h.mixers.at(-1);
const playlistPosts = (h) => h.posts().filter((r) => r.path === GO || r.path === SELECT);
const mixerCalls = (h) => h.mixers.flatMap((m) => m.calls);
const zeroTimers = (h) => h.timers.list.filter((t) => t.at === h.timers.now);
const ended = (h) => {
  last(h).state = 'stopped';
  last(h)._emit('ended');
};

async function setup(t, state = 'R', options = {}) {
  const h = await boot({
    onMixerMade(m) {
      m.seek = (frame) => {
        m.calls.push(['seek', frame]);
        m.pos = frame / m.rate;
        m._emit('seek');
      };
      m.positionFrames = () => Math.round(m.pos * m.rate);
    },
  });
  h.loader.loadOriginal = (options) => h.loader.loadStems(options);
  h.expectedStarts = 0;
  t.after(() => {
    h.core.dispose();
    assert.equal(h.posts().filter((r) => r.path === 'api/start').length, h.expectedStarts);
  });
  if (state === 'R') {
    if (options.memory || options.sourceKind) await open(h, 1, options.sourceKind);
    else await h.goMain(1);
  } else {
    await h.poll(st(state, { job: ['B', 'C', 'D', 'G'].includes(state) ? 1 : null }));
  }
  return h;
}

async function beginLoad(h, job, sourceKind = 'stems', state = 'D') {
  const extra = { job, memory: memory(job), source_kind: sourceKind };
  await deliverState(h, st(state, extra));
  const load = h.loader.calls.find((call) => call.job === job && !call.settled);
  assert.ok(load, 'state response must start loading');
  return { load, extra };
}

// 古い問い合わせ（POST の始まりか終わりをまたいだ物）に答えると、芯はそれを捨ててすぐ問い直す。
// 待っている問い合わせが無くなるまで、同じ返事で答える（上限は、古い 1 件＋問い直し＋refresh の分）。
const DRAIN_LIMIT = 3;
async function drainQueries(h, state) {
  for (let i = 0; i < DRAIN_LIMIT && h.queries().length; i++) await h.answer(state);
  assert.equal(h.queries().length, 0, 'state queries left unanswered');
}

async function deliverState(h, state) {
  // POST の前に始まった問い合わせは古い。時計を動かさず公開の refresh で最新の返事を渡す。
  if (h.queries().length) await drainQueries(h, state);
  else {
    const refreshed = h.core.refresh();
    await h.settle();
    await drainQueries(h, state);
    if ((await refreshed).s) return;
  }
  if (h.view().state === state.state && h.view().job === state.job) return;
  const refreshed = h.core.refresh();
  await h.settle();
  await drainQueries(h, state);
  await refreshed;
}

async function finishLoad(h, { load, extra }, report = true) {
  load.ok({ ...fakeLoaded(), frames: 44100 * 40 });
  await h.settle();
  if (report) {
    assert.equal(h.posts(REPORT).at(-1)?.body.ok, true);
    await h.replyPost(REPORT);
    await deliverState(h, st('R', extra));
  }
}

async function open(h, job, sourceKind) {
  await finishLoad(h, await beginLoad(h, job, sourceKind));
}

function checkLoad(h, from, { head, autoplay }) {
  const calls = last(h).calls.slice(from);
  assert.deepEqual(calls.filter(([name]) => name === 'seek'), head ? [] : [['seek', POSITION]]);
  assert.equal(calls.filter(([name]) => name === 'play').length, autoplay ? 1 : 0);
  assert.equal(last(h).positionFrames(), head ? 0 : POSITION);
}

async function ask(h, port = ports[0], args = port[2]) {
  const [name, path] = port;
  assert.equal(typeof h.core[name], 'function', name);
  const before = playlistPosts(h).length;
  const result = h.core[name](...args);
  assert.equal(typeof result?.then, 'function', 'public port returns a Promise');
  await h.settle();
  const added = playlistPosts(h).slice(before);
  assert.deepEqual(added.map((r) => r.path), [path]);
  return { result, request: added[0] };
}

async function refuse(h, port, args = port[2]) {
  const before = h.posts().length;
  assert.equal(typeof h.core[port[0]], 'function', port[0]);
  const result = h.core[port[0]](...args);
  assert.equal(typeof result?.then, 'function');
  await h.settle();
  assert.equal(h.posts().length, before);
  assert.deepEqual(await Promise.race([result, h.settle().then(() => 'pending')]), REFUSED);
}

async function reply(h, pending, body) {
  pending.request.reply(body);
  await h.settle();
  assert.deepEqual(await Promise.race([pending.result, h.settle().then(() => 'pending')]), {
    accepted: body.accepted, reason: body.reason, sent: true,
  });
}

async function timeout(h, pending) {
  await h.advance(h.postMs);
  assert.equal(pending.request.aborted, true);
  assert.deepEqual(await Promise.race([pending.result, h.settle().then(() => 'pending')]), REFUSED);
  assert.equal(h.view().playlistNote, null);
}

function assertEndedBody(h, count, mode = 'off') {
  const posts = h.posts(GO);
  assert.equal(posts.length, count, 'playlist_go count');
  assert.deepEqual(posts.at(-1).body, { job: 1, dir: 'next', from: 'ended', mode });
}

for (const [state, job] of [['A', null], ['S', null], ['R', 1]]) {
  for (const port of ports) {
    test(`D1 ${port[0]} in ${state}`, async (t) => {
      const h = await setup(t, state);
      h.core.setRepeatMode('shuffle');
      const pending = await ask(h, port);
      assert.deepEqual(pending.request.body, port[1] === SELECT ? port[3] : { job, ...port[3], mode: 'shuffle' });
      await reply(h, pending, OPEN);
    });
  }
}

for (const state of ['B', 'C', 'D', 'G', 'disposed']) {
  for (const port of ports) {
    test(`D1 refuses ${port[0]} in ${state}`, async (t) => {
      const h = await setup(t, state === 'disposed' ? 'R' : state);
      if (state === 'disposed') h.core.dispose();
      await refuse(h, port);
    });
  }
}
for (const key of [42, null, undefined, {}]) {
  test(`D1 select refuses key ${String(key)}`, async (t) => {
    await refuse(await setup(t), ports[2], [key]);
  });
}

test('D1 R uses the latest job even while that job is loading', async (t) => {
  const h = await setup(t, 'A');
  await beginLoad(h, 2, 'stems', 'R');
  const pending = await ask(h);
  assert.deepEqual(pending.request.body, { job: 2, dir: 'next', from: 'button', mode: 'off' });
  await reply(h, pending, OPEN);
});

for (const mode of ['off', 'all', 'shuffle']) {
  test(`D2 ended defers POST and mixer operations in ${mode}`, async (t) => {
    const h = await setup(t);
    h.core.setRepeatMode(mode);
    await h.settle();
    const posts = h.posts().length;
    const calls = mixerCalls(h);
    ended(h);
    assert.equal(h.posts().length, posts);
    assert.deepEqual(mixerCalls(h), calls);
    await h.advance(0);
    assertEndedBody(h, 1, mode);
  });
}

test('D2 samples repeat mode at callback time', async (t) => {
  const h = await setup(t);
  ended(h);
  h.core.setRepeatMode('shuffle');
  await h.advance(0);
  assertEndedBody(h, 1, 'shuffle');
});

for (const change of ['one', 'job changed', 'disposed']) {
  test(`D2 callback refuses when ${change}`, async (t) => {
    const h = await setup(t);
    if (change === 'job changed') {
      // Start loading the next job with an already outstanding state GET.
      await h.advance(h.pollMs);
    }
    ended(h);
    if (change === 'one') h.core.setRepeatMode('one');
    if (change === 'job changed') await h.answer(st('R', { job: 2 }));
    if (change === 'disposed') h.core.dispose();
    await h.advance(0);
    assert.deepEqual(playlistPosts(h), []);
  });
}

test('D2 no timer when notification has no current job', async (t) => {
  const h = await setup(t);
  const previousMixer = last(h);
  await h.poll(st('S'));
  const timers = zeroTimers(h).length;
  previousMixer._emit('ended');
  assert.equal(zeroTimers(h).length, timers);
  await h.advance(0);
  assert.deepEqual(playlistPosts(h), []);
});

for (const reason of ['pause', 'stop', 'seek', 'play']) {
  test(`D2 no advance timer for ${reason}`, async (t) => {
    const h = await setup(t);
    const timers = zeroTimers(h).length;
    last(h)._emit(reason);
    assert.equal(zeroTimers(h).length, timers);
    await h.advance(0);
    assert.deepEqual(playlistPosts(h), []);
  });
}

for (const [state, autoplay] of [['playing', true], ['paused', false], ['stopped', false], ['no mixer', false]]) {
  test(`D3/D4 button autoplay from ${state}; load before reply`, async (t) => {
    const h = await setup(t, state === 'no mixer' ? 'A' : 'R');
    if (state !== 'no mixer') last(h).state = state;
    const pending = await ask(h);
    const count = last(h)?.calls.length ?? 0;
    await open(h, 2);
    checkLoad(h, h.mixers.length === 1 && state === 'no mixer' ? 0 : count, { head: true, autoplay });
    await reply(h, pending, OPEN);
    const next = last(h).calls.length;
    await open(h, 3);
    checkLoad(h, next, { head: false, autoplay: false });
  });
}

for (const [source, fails] of [['stems', false], ['original', false], ['stems', true]]) {
  test(`D4 ended load order, mix and head: ${source}, play throws=${fails}`, async (t) => {
    const h = await setup(t);
    ended(h);
    await h.advance(0);
    assertEndedBody(h, 1);
    const loads = h.loader.calls.length;
    await h.replyPost(GO, OPEN);
    assert.equal(h.loader.calls.length, loads, 'OPEN reply alone cannot start loading');
    const entry = await beginLoad(h, 2, source);
    const m = last(h);
    const count = m.calls.length;
    const order = [];
    h.core.subscribe((reason) => { if (reason === 'load') order.push('load'); });
    const play = m.play.bind(m);
    m.play = () => {
      assert.equal(h.posts(REPORT).at(-1)?.body.job, 2);
      assert.deepEqual(order, ['load']);
      order.push('play');
      if (fails) { m.calls.push(['play']); throw new Error('play failed'); }
      return play();
    };
    await finishLoad(h, entry);
    assert.deepEqual(order, ['load', 'play']);
    checkLoad(h, count, { head: true, autoplay: true });
    if (source === 'stems') {
      assert.deepEqual(h.view().gains, GAINS);
      assert.deepEqual(h.view().muted, MUTED);
      assert.deepEqual(m.gains, { vocals: 0.5, drums: 0, bass: 0.8, other: 0 });
      const saves = h.posts(SAVE).length;
      h.core.flushMemory();
      await h.settle();
      assert.equal(h.posts(SAVE).length, saves, 'restore establishes the memory baseline');
    }
  });
}

test('D3 load failure clears the mark', async (t) => {
  const h = await setup(t);
  await reply(h, await ask(h), OPEN);
  const entry = await beginLoad(h, 2);
  entry.load.fail(loadErr('network'));
  await h.settle();
  assert.equal(h.posts(REPORT).at(-1)?.body.ok, false);
  await h.replyPost(REPORT);
  const count = last(h).calls.length;
  await open(h, 3);
  checkLoad(h, count, { head: false, autoplay: false });
});

test('D4 same-job reload restores memory and preserves mark for another job', async (t) => {
  const h = await setup(t);
  h.core.play();
  await reply(h, await ask(h), OPEN);
  await h.poll(st('S'));
  let count = last(h).calls.length;
  await open(h, 1);
  checkLoad(h, count, { head: false, autoplay: false });
  count = last(h).calls.length;
  await open(h, 2);
  checkLoad(h, count, { head: true, autoplay: true });
});

test('D4 no playlist: ordinary load restores position without playing', async (t) => {
  const h = await setup(t, 'A');
  await open(h, 1);
  checkLoad(h, 0, { head: false, autoplay: false });
});

for (const playing of [false, true]) {
  test(`D5 same seeks before optional play, autoplay=${playing}`, async (t) => {
    const h = await setup(t);
    if (playing) h.core.play();
    const pending = await ask(h);
    last(h).state = 'stopped';
    last(h).pos = 1;
    const count = last(h).calls.length;
    await reply(h, pending, SAME);
    const transport = last(h).calls.slice(count).filter(([name]) => ['seekSeconds', 'seek', 'play'].includes(name));
    assert.ok(['seekSeconds', 'seek'].includes(transport[0]?.[0]));
    assert.equal(transport[0][1], 0);
    assert.deepEqual(transport.slice(1), playing ? [['play']] : []);
    assert.equal(last(h).pos, 0);
    const next = last(h).calls.length;
    await open(h, 2);
    checkLoad(h, next, { head: false, autoplay: false });
  });
}

test('D5 late same reply never seeks or plays on a different job', async (t) => {
  const h = await setup(t);
  h.core.play();
  const pending = await ask(h);
  await open(h, 2);
  const calls = mixerCalls(h);
  await reply(h, pending, SAME);
  assert.deepEqual(mixerCalls(h), calls);
});

for (const [reason, note] of [
  ['end', null], ['state', null], ['job_mismatch', null], ['missing', 'missing'],
  ['decode_failed', 'decode_failed'], ['busy', 'busy'], [null, 'request_failed'],
]) {
  test(`D5 go refusal ${reason} gives note ${note} and clears mark`, async (t) => {
    const h = await setup(t);
    h.core.play();
    await reply(h, await ask(h), deny(reason));
    assert.equal(h.view().playlistNote, note);
    const count = last(h).calls.length;
    await open(h, 2);
    checkLoad(h, count, { head: false, autoplay: false });
  });
}

for (const [reason, note] of [['state', null], ['not_found', 'not_found'], [null, 'request_failed']]) {
  test(`D5 select refusal ${reason} gives note ${note}`, async (t) => {
    const h = await setup(t);
    await reply(h, await ask(h, ports[2]), deny(reason));
    assert.equal(h.view().playlistNote, note);
  });
}

test('D5 select timeout leaves note empty', async (t) => {
  const h = await setup(t);
  await timeout(h, await ask(h, ports[2]));
});

test('D6.01 duplicate ended before callback keeps one timer and sends once', async (t) => {
  const h = await setup(t);
  ended(h);
  assert.equal(zeroTimers(h).length, 1);
  ended(h);
  assert.equal(zeroTimers(h).length, 1);
  await h.advance(0);
  assertEndedBody(h, 1);
});

for (const port of ports) {
  for (const timing of ['pending', 'answered same job', 'answered changed job']) {
    test(`D6.02 timer then ${port[0]}: ${timing}`, async (t) => {
      const h = await setup(t);
      ended(h);
      const pending = await ask(h, port);
      if (timing !== 'pending') await reply(h, pending, OPEN);
      if (timing === 'answered changed job') await deliverState(h, st('R', { job: 2 }));
      await h.advance(0);
      // 次へ・前へが open で受けられた後（進み待ち）は、同じジョブのままでも、曲の終わりの頼みを出さない
      // （出すと親に断られ、その断りで、先に受けられた頼みの印が消える。「進み待ち」の決めのとおり）。
      // 行の頼みが済んだ後は、進み待ちでないので出す
      const sendsEnded = timing === 'answered same job' && port[1] !== GO;
      assert.equal(playlistPosts(h).length, sendsEnded ? 2 : 1);
      if (sendsEnded) assertEndedBody(h, 1);
    });
  }
}

for (const timing of ['pending', 'answered before callback']) {
  test(`D6.03 ended during a button request: ${timing}`, async (t) => {
    const h = await setup(t);
    const pending = await ask(h);
    ended(h);
    assert.equal(zeroTimers(h).length, 1);
    if (timing === 'answered before callback') await reply(h, pending, OPEN);
    await h.advance(0);
    // 返事待ちの間は出さない。open で受けられた後も、進み待ちなので出さない（「進み待ち」の決めのとおり）
    assert.equal(playlistPosts(h).length, 1);
  });
}

test('D6.03 duplicate ended while first ended request is pending sends once', async (t) => {
  const h = await setup(t);
  ended(h);
  await h.advance(0);
  assertEndedBody(h, 1);
  ended(h);
  // 曲の終わりからの進む頼みの返事を待っている間の 'ended' は、時計を置かない（置く数は 0）
  assert.equal(zeroTimers(h).length, 0);
  await h.advance(0);
  assertEndedBody(h, 1);
});

test('D6.03 ended again after successful open reply before job changes', async (t) => {
  const h = await setup(t);
  ended(h);
  await h.advance(0);
  assertEndedBody(h, 1);
  await h.replyPost(GO, OPEN);
  ended(h);
  await h.advance(0);
  assertEndedBody(h, 1);
});

for (const first of [ports[0], ports[2]]) {
  for (const second of ports) {
    test(`D6.04 ${first[0]} blocks ${second[0]}`, async (t) => {
      const h = await setup(t);
      const pending = await ask(h, first);
      await refuse(h, second);
      await reply(h, pending, OPEN);
    });
  }
}

const ID = 'a'.repeat(64);
async function libraryOpen(h) {
  assert.equal(h.core.openLibrary(), true);
  await h.settle();
  const request = h.net.pending('api/library')[0];
  assert.ok(request);
  request.reply({
    items: [{ id: ID, key: KEY, title: 'Saved song', seconds: 40, bytes: 1, valid: true, stale: false,
      unexpected: false, song_exists: true, mtime_ns: 1 }],
    count: 1, totalBytes: 1, warnBytes: 100, warn: false, tags_pending: false, failed: false,
  });
  await h.settle();
  return () => h.core.libraryOpenSong(ID);
}

for (const [method, path, state] of [
  ['libraryOpenSong', 'api/library_open', 'R'],
  ['pickSong', 'api/pick', 'R'],
  ['startSeparation', 'api/start', 'S'],
  ['playOriginal', 'api/play_original', 'S'],
  ['backToSelect', 'api/reselect', 'R'],
  ['playlistSelect', SELECT, 'R'],
]) {
  test(`D6.05/D3 manual ${method} clears mark`, async (t) => {
    const h = await setup(t, state, { sourceKind: method === 'backToSelect' ? 'original' : undefined });
    if (state === 'R') h.core.play();
    const pending = await ask(h);
    assert.equal(h.posts('api/start').length, 0);
    // A row request is subject to D1's shared busy guard.
    if (method === 'playlistSelect') await reply(h, pending, OPEN);
    const invoke = method === 'libraryOpenSong' ? await libraryOpen(h)
      : () => method === 'playlistSelect' ? h.core[method](KEY) : h.core[method]();
    const before = h.posts(path).length;
    if (method === 'startSeparation') h.expectedStarts += 1;
    const action = invoke();
    await h.settle();
    assert.equal(h.posts(path).length, before + 1);
    const count = last(h)?.calls.length ?? 0;
    await open(h, 2);
    checkLoad(h, count, { head: false, autoplay: false });
    await h.replyPost(path);
    await action;
    assert.equal(h.posts('api/start').length, h.expectedStarts);
    if (method !== 'playlistSelect') await reply(h, pending, OPEN);
  });
}

test('D6.06 timeout followed by parent load uses mark', async (t) => {
  const h = await setup(t);
  h.core.play();
  await timeout(h, await ask(h));
  const count = last(h).calls.length;
  await open(h, 2);
  checkLoad(h, count, { head: true, autoplay: true });
});

test('D6.07 next after timeout replaces mark with current autoplay', async (t) => {
  const h = await setup(t);
  h.core.play();
  await timeout(h, await ask(h));
  h.core.pause();
  await reply(h, await ask(h), OPEN);
  const count = last(h).calls.length;
  await open(h, 2);
  checkLoad(h, count, { head: true, autoplay: false });
});

test('D6.08 manual open while accepted advance is loading clears mark', async (t) => {
  const h = await setup(t);
  h.core.play();
  await reply(h, await ask(h), OPEN);
  // Unreported R loading still permits pickSong under the existing public guard.
  await beginLoad(h, 2, 'stems', 'R');
  const pick = h.core.pickSong();
  await h.settle();
  assert.equal(h.posts('api/pick').length, 1);
  const count = last(h).calls.length;
  await open(h, 3);
  checkLoad(h, count, { head: false, autoplay: false });
  await h.replyPost('api/pick');
  await pick;
});

test('D6.09 one ended keeps existing transport and sends no playlist POST', async (t) => {
  const h = await setup(t);
  h.core.setRepeatMode('one');
  ended(h);
  await h.advance(0);
  assert.deepEqual(playlistPosts(h), []);
  assert.equal(h.view().repeatMode, 'one');
});

for (const port of ports.slice(0, 2)) {
  test(`D6.09 one still allows ${port[0]}`, async (t) => {
    const h = await setup(t);
    h.core.setRepeatMode('one');
    const pending = await ask(h, port);
    assert.equal(pending.request.body.mode, 'one');
    await reply(h, pending, OPEN);
  });
}

for (const late of ['timer', 'reply', 'load']) {
  test(`D6.10 dispose ignores late ${late}`, async (t) => {
    const h = await setup(t);
    let release = () => {};
    if (late === 'timer') {
      ended(h);
      const timer = zeroTimers(h)[0];
      assert.ok(timer, 'ended installs a zero-delay timer');
      release = () => {
        assert.ok(!h.timers.list.some(({ id }) => id === timer.id));
        timer.fn(); // Simulate a callback already handed to the event loop.
      };
    } else if (late === 'reply') {
      h.core.play();
      const pending = await ask(h);
      // HTTP is already delivered, while the response continuation has yet to run.
      pending.request.reply(SAME);
    } else {
      h.core.play();
      await reply(h, await ask(h), OPEN);
      h.loader.ignoreAbort = true;
      const entry = await beginLoad(h, 2);
      release = () => entry.load.ok(fakeLoaded());
    }
    h.core.dispose();
    const calls = mixerCalls(h);
    const posts = h.posts().length;
    release();
    await h.advance(0);
    assert.equal(h.posts().length, posts);
    assert.deepEqual(mixerCalls(h), calls);
  });
}

for (const port of ports) {
  test(`D7 busy and note transitions when issuing ${port[0]}`, async (t) => {
    const h = await setup(t);
    assert.equal(h.view().playlistBusy, false);
    assert.equal(h.view().playlistNote, null);
    const notes = [];
    h.core.subscribe(() => notes.push(h.view().playlistNote));
    const first = await ask(h);
    assert.equal(h.view().playlistBusy, true);
    await reply(h, first, deny('missing'));
    assert.equal(h.view().playlistBusy, false);
    assert.equal(h.view().playlistNote, 'missing');
    assert.ok(notes.includes('missing'), 'emit on insertion');
    notes.length = 0;
    const second = await ask(h, port);
    assert.equal(h.view().playlistBusy, true);
    assert.equal(h.view().playlistNote, null);
    assert.ok(notes.includes(null), 'emit on removal');
    await reply(h, second, OPEN);
    assert.equal(h.view().playlistBusy, false);
  });
}

test('D7 successful load clears note and notifies', async (t) => {
  const h = await setup(t);
  await reply(h, await ask(h), deny('missing'));
  const entry = await beginLoad(h, 2);
  assert.equal(h.view().playlistNote, 'missing');
  const notes = [];
  h.core.subscribe(() => notes.push(h.view().playlistNote));
  await finishLoad(h, entry);
  assert.equal(h.view().playlistNote, null);
  assert.ok(notes.includes(null));
});

test('D7 ended request clears note and is busy through timeout', async (t) => {
  const h = await setup(t);
  await reply(h, await ask(h), deny('missing'));
  // Settle the state poll caused by the completed POST before testing the next turn.
  await h.advance(0);
  if (h.queries().length) await h.answer(st('R', { job: 1 }));
  const notes = [];
  h.core.subscribe(() => notes.push(h.view().playlistNote));
  ended(h);
  await h.advance(0);
  assertEndedBody(h, 2);
  assert.equal(h.view().playlistNote, null);
  assert.equal(h.view().playlistBusy, true);
  assert.ok(notes.includes(null));
  await h.advance(h.postMs);
  assert.equal(h.posts(GO).at(-1).aborted, true);
  assert.equal(h.view().playlistBusy, false);
  assert.equal(h.view().playlistNote, null);
});

for (const empty of [false, true]) {
  test(`Existing ended saves position and stays stopped: parent end=${empty}`, async (t) => {
    const h = await setup(t, 'R', { memory: true });
    last(h).pos = 12;
    const before = h.view();
    const mixer = mixerCalls(h);
    const saves = h.posts(SAVE).length;
    ended(h);
    await h.advance(0);
    if (empty) {
      assertEndedBody(h, 1);
      await h.replyPost(GO, deny('end'));
      assert.equal(h.view().playlistNote, null);
    }
    assert.equal(last(h).state, 'stopped');
    assert.deepEqual(mixerCalls(h), mixer);
    assert.equal(h.posts(SAVE).length, saves + 1);
    assert.equal(h.posts(SAVE).at(-1).body.song.position_frame, 12 * 44100);
    for (const key of ['screen', 'gains', 'muted', 'repeatMode']) assert.deepEqual(h.view()[key], before[key]);
  });
}


// ---- R の読み込み中の次へ・読み込み失敗・時間切れの後の頼み ----
test('R1 next while R is loading: the source job load keeps its memory, the destination starts at head', async (t) => {
  const h = await setup(t);
  const src = await beginLoad(h, 2, 'stems', 'R');
  const pending = await ask(h);
  assert.deepEqual(pending.request.body, { job: 2, dir: 'next', from: 'button', mode: 'off' });
  let count = last(h).calls.length;
  await finishLoad(h, src, false);   // R の読み込みは、親へ済んだを返さない（D6.08 と同じ筋）
  checkLoad(h, count, { head: false, autoplay: false });
  await reply(h, pending, OPEN);
  count = last(h).calls.length;
  await open(h, 3);
  checkLoad(h, count, { head: true, autoplay: false });
});

test('R2 load failure before an open reply still starts advance waiting', async (t) => {
  const h = await setup(t);
  const src = await beginLoad(h, 2, 'stems', 'R');
  const pending = await ask(h);
  src.load.fail(loadErr('other'));
  await h.settle();
  if (h.posts(REPORT).some((r) => !r.done)) await h.replyPost(REPORT);
  await reply(h, pending, OPEN);
  await refuse(h, ports[0]);
  await refuse(h, ports[1]);
});

// R3（時間切れの後の頼みが state・job_mismatch で断られた時に前の印を戻す）は、後で外した（穴として記録）
test('R3 refusal end after a timed-out ended request clears every mark', async (t) => {
  const h = await setup(t);
  h.core.play();
  ended(h);
  await h.advance(0);
  await h.advance(h.postMs);
  const again = await ask(h);
  await reply(h, again, deny('end'));
  const count = last(h).calls.length;
  await open(h, 2);
  checkLoad(h, count, { head: false, autoplay: false });
});
