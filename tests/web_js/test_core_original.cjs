'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { BASE, Core, boot, st, feat, loadErr, settle } = require('./core_support.cjs');

const PLAY = 'api/play_original';
const BACK = 'api/reselect';
const SAVE = 'api/memory_save';
const REPORT = 'api/load_report';
const RATE = 44100;
const ONE = { vocals: 1, drums: 1, bass: 1, other: 1 };
const UNMUTED = { vocals: false, drums: false, bass: false, other: false };

function memory(job) {
  return {
    key: String(job).repeat(64), prefs: {},
    song: { gains: { ...ONE, other: 0.2 }, muted: { ...UNMUTED, other: true }, position_frame: RATE },
  };
}

async function setup(t) {
  const reports = [];
  let mixer;
  const captureSource = () => mixer && ({
    gains: { ...mixer.gains }, pos: mixer.pos, calls: mixer.calls.slice(),
  });
  const h = await boot({
    createCore(options) {
      const fetch = options.fetchFn;
      options.fetchFn = (url, init) => {
        if (url === BASE + REPORT) reports.push(captureSource());
        return fetch(url, init);
      };
      const loader = options.loader;
      const load = loader.loadStems.bind(loader);
      for (const method of ['loadStems', 'loadOriginal']) {
        loader[method] = opts => {
          const result = load(opts);
          Object.assign(loader.calls.at(-1), { method, fetchFn: opts.fetchFn });
          return result;
        };
      }
      const core = Core.create(options);
      core.run();
      return core;
    },
    onMixerMade(m) {
      mixer = m;
      m.seek = frame => {
        m.pos = frame / m.rate;
        m._emit('seek');
      };
      m.positionFrames = () => Math.round(m.pos * m.rate);
      let speed = 1;
      m.speedInfo = () => ({ wanted: speed, rate: speed, prep: Core.SPEED_PREP.IDLE });
      m.setSpeed = value => {
        speed = value;
        return 'applied';
      };
    },
  });
  h.reportSources = reports;
  t.after(() => h.core.dispose());
  return h;
}

function status(state, kind, job = 1, extra = {}) {
  return st(state, {
    job: state === 'D' || state === 'R' ? job : null,
    ...(kind === undefined ? {} : { source_kind: kind }),
    features: feat(true), memory: memory(job), ...extra,
  });
}

function sourceView(h, kind) {
  assert.equal(h.view().sourceKind, kind);
  assert.equal(h.view().canMix, kind !== 'original');
  assert.equal(h.view().exportBlock, kind === 'original' ? 'no_stems' : null);
}

async function startLoad(h, kind, job = 1) {
  const count = h.loader.calls.length;
  await h.poll(status('D', kind, job));
  const calls = h.loader.calls.slice(count);
  assert.equal(calls.length, 1);
  const [call] = calls;
  assert.equal(call.method, kind === 'original' ? 'loadOriginal' : 'loadStems');
  assert.equal(call.job, job);
  assert.equal(call.base, BASE);
  assert.equal(typeof call.fetchFn, 'function');
  assert.equal(call.signal.aborted, false);
  return call;
}

async function main(h, kind, job = 1, atReport = () => {}) {
  const call = await startLoad(h, kind, job);
  call.ok({ buffer: {}, frames: RATE * 10, sampleRate: RATE, meta: {} });
  await settle();
  const report = h.net.pending(REPORT)[0];
  assert.ok(report);
  assert.equal(report.body.job, job);
  assert.equal(report.body.ok, true);
  atReport(h.reportSources.at(-1));
  await h.replyPost(REPORT);
  await h.poll(status('R', kind, job));
  assert.equal(h.view().screen, 'main');
}

function noSong(h, from = 0) {
  for (const { body } of h.posts(SAVE).slice(from)) {
    assert.equal(Object.hasOwn(body, 'song'), false);
    assert.equal(Object.hasOwn(body, 'key'), false);
  }
}

function noImplicitSeparation(h, allowPick = false) {
  assert.equal(h.posts('api/start').length, 0);
  if (!allowPick) assert.equal(h.posts('api/pick').length, 0);
}

for (const [label, kind] of [['absent', undefined], ['null', null], ['unknown', 'future'], ['wrong type', ['original']], ['stems', 'stems']]) {
  test('D2-D3 stems route: ' + label, async t => {
    const h = await setup(t);
    await main(h, kind);
  });
  test('D2-D4 compatible view: ' + label, async t => {
    const h = await setup(t);
    await main(h, kind);
    sourceView(h, kind === 'stems' ? 'stems' : null);
  });
}

test('D2 initial and offline original view', async t => {
  const h = await setup(t);
  sourceView(h, null);
  await main(h, 'original');
  for (let i = 0; i < h.failLimit; i++) await h.failOne('network');
  sourceView(h, 'original');
  assert.equal(h.core.setGain('other', 0.2), false);
  assert.equal(h.core.toggleMute('other'), false);
  for (const op of ['playOriginal', 'backToSelect']) assert.equal(await h.core[op](), false);
  assert.equal(h.posts(PLAY).length + h.posts(BACK).length, 0);
  noImplicitSeparation(h);
});

test('D3 original load failures, 404 recheck and cancellation', async t => {
  const h = await setup(t);
  const missing = await startLoad(h, 'original');
  missing.fail(loadErr('not_found'));
  await settle();
  assert.equal(h.posts(REPORT).length, 0);
  await h.poll(status('D', 'original'));
  assert.equal(h.posts(REPORT).at(-1).body.ok, false);
  await h.replyPost(REPORT);
  const network = await startLoad(h, 'original', 2);
  network.fail(loadErr('network'));
  await settle();
  assert.equal(h.posts(REPORT).at(-1).body.ok, false);
  await h.replyPost(REPORT);
  const abandoned = await startLoad(h, 'original', 3);
  const reports = h.posts(REPORT).length;
  await h.poll(status('S', null));
  assert.equal(abandoned.signal.aborted, true);
  assert.equal(h.posts(REPORT).length, reports);
});

test('D3-D4 stems to original to stems', async t => {
  const h = await setup(t);
  await main(h, 'stems');
  h.core.setGain('vocals', 0.4);
  h.core.toggleMute('drums');
  h.core.flushMemory();
  await h.replyPost(SAVE);
  await main(h, 'original', 2, mixer => {
    assert.deepEqual(mixer.gains, ONE);
    assert.equal(mixer.pos, 0);
    const source = mixer.calls.findLastIndex(call => call[0] === 'setSource');
    assert.ok(source >= 0);
    for (const part of Object.keys(ONE)) {
      assert.ok(mixer.calls.slice(source + 1).some(([method, p, amp]) => method === 'setGain' && p === part && amp === 1));
    }
  });
  sourceView(h, 'original');
  assert.deepEqual(h.view().gains, ONE);
  assert.deepEqual(h.view().muted, UNMUTED);

  const from = h.posts(SAVE).length;
  await main(h, 'stems', 3);
  noSong(h, from);
  sourceView(h, 'stems');
  assert.deepEqual(h.view().gains, memory(3).song.gains);
  assert.deepEqual(h.view().muted, memory(3).song.muted);
  assert.equal(h.core.getPosition().seconds, 0);
  h.core.setGain('vocals', 0.6);
  h.core.toggleMute('drums');
  assert.equal(h.view().gains.vocals, 0.6);
  assert.equal(h.view().muted.drums, true);
  assert.equal(h.view().canExportOpen, true);
  assert.equal(h.core.openExport(), true);
  h.core.flushMemory();
  const third = h.posts(SAVE).slice(from).filter(r => r.body.key === memory(3).key);
  assert.ok(third.some(r => r.body.song?.gains.vocals === 0.6 && r.body.song?.gains.other === 0.2));
  assert.ok(third.every(r => r.body.song?.gains.other === 0.2));
});

// 分離済みの曲から未分離の曲へ移った時、
// 前の曲の最後の記録は、未分離の曲を離れるのを待たずに、すぐ送る（待たせると、その間に道具を閉じた時に失われる）
test('D4 leaving a separated song for an original sends its last record at once', async t => {
  const h = await setup(t);
  await main(h, 'stems');
  h.core.setGain('vocals', 0.4);
  await h.poll(status('D', 'original', 2));
  const saved = h.posts(SAVE).filter(r => r.body.key === memory(1).key);
  assert.ok(saved.some(r => r.body.song?.gains.vocals === 0.4));
  assert.ok(h.posts(SAVE).every(r => r.body.key === undefined || r.body.key === memory(1).key));
});

// 選ぶ画面で動かしたつまみの値が、
// 元の曲のままの結果の読み込みの間・読み込みの失敗の後に、音の部品と芯に残らない
test('D3 original load start forces full mix even when the load fails', async t => {
  const h = await setup(t);
  await main(h, 'stems');
  await h.poll(status('S', null));
  assert.equal(h.core.setGain('other', 0.5), 0.5);
  assert.equal(h.mixers.at(-1).gains.other, 0.5);
  const call = await startLoad(h, 'original', 2);
  assert.deepEqual({ ...h.mixers.at(-1).gains }, ONE);
  call.fail(loadErr('network'));
  await settle();
  assert.deepEqual({ ...h.mixers.at(-1).gains }, ONE);
  await h.replyPost(REPORT);
  await h.poll(status('S', null));
  assert.deepEqual(h.view().gains, ONE);
  assert.deepEqual(h.view().muted, UNMUTED);
  noSong(h);
});

test('D4 original transport and prefs without song saves', async t => {
  const h = await setup(t);
  await main(h, 'original');
  const mixer = h.mixers.at(-1);
  let emissions = 0;
  h.core.subscribe(() => { emissions++; });
  const count = emissions;
  const calls = mixer.calls.length;
  assert.throws(() => h.core.setGain('unknown', 0.2), RangeError);
  assert.throws(() => h.core.setGain('other', NaN), TypeError);
  assert.throws(() => h.core.toggleMute('unknown'), RangeError);
  assert.equal(h.core.setGain('other', 0.2), false);
  assert.equal(h.core.toggleMute('other'), false);
  assert.equal(mixer.calls.length, calls);
  assert.equal(emissions, count);
  await h.advance(Core.DEFAULTS.memoryDebounceSec * 1000);
  assert.equal(h.posts(SAVE).length, 0);
  assert.equal(h.core.setSpeed(0.8), 'applied');
  assert.equal(mixer.speedInfo().wanted, 0.8);
  h.core.setMasterGain(0.7);
  assert.equal(mixer.master, 0.7);
  h.core.setRepeat(true);
  assert.equal(mixer.sectionInfo().repeat, true);
  h.core.flushMemory();
  assert.ok(h.posts(SAVE).some(r => r.body.prefs?.master === 0.7 && r.body.prefs.repeat === true));
  await h.replyPost(SAVE);
  await h.core.play();
  assert.equal(mixer.state, 'playing');
  h.core.seekSeconds(1);
  assert.equal(h.core.getPosition().seconds, 1);
  h.core.markA();
  h.core.seekSeconds(2);
  h.core.markB();
  assert.equal(mixer.sectionInfo().valid, true);
  await h.advance(Core.DEFAULTS.memoryPositionIntervalSec * 1000);
  noSong(h);
  h.core.pause();
  assert.equal(mixer.state, 'paused');
  noSong(h);
  await h.core.play();
  mixer.state = 'stopped';
  mixer.pos = 10;
  mixer._emit('ended');
  h.core.flushMemory();
  noSong(h);
  await h.poll(status('S', null));
  noSong(h);
});

const rows = [
  ['A'], ['B'], ['C'], ['G'], ['S'],
  ['D', 'stems'], ['D', null], ['R', 'stems'], ['R', null],
  ['D', 'original'], ['R', 'original'],
];
for (const [state, kind] of rows) {
  test('Table ' + state + '/' + kind + ' new operations', async t => {
    const h = await setup(t);
    if (state === 'R') await main(h, kind);
    else await h.poll(status(state, kind));
    const canPlay = state === 'S';
    const canBack = state === 'R' && kind === 'original';
    assert.equal(h.view().canPlayOriginal, canPlay);
    assert.equal(h.view().canBackToSelect, canBack);
    for (const [op, path, enabled] of [['playOriginal', PLAY, canPlay], ['backToSelect', BACK, canBack]]) {
      const p = h.core[op]();
      assert.equal(typeof p.then, 'function');
      if (enabled) {
        await h.settle();
        assert.equal(h.posts(path).length, 1);
        await h.replyPost(path, { accepted: false, reason: 'busy' });
        assert.deepEqual(await p, { accepted: false, sent: true, reason: 'busy' });
      } else {
        assert.equal(await p, false);
        assert.equal(h.posts(path).length, 0);
      }
      noImplicitSeparation(h);
    }
  });
  test('Table ' + state + '/' + kind + ' mix, export and memory', async t => {
    const h = await setup(t);
    if (state === 'R') await main(h, kind);
    else await h.poll(status(state, kind));
    assert.equal(h.core.setGain('other', 0.5), kind === 'original' ? false : 0.5);
    if (kind === 'original') {
      sourceView(h, 'original');
      assert.deepEqual(h.view().gains, ONE);
      assert.deepEqual(h.view().muted, UNMUTED);
      assert.equal(h.core.toggleMute('other'), false);
    }
    else if (state === 'R') {
      h.core.toggleMute('other');
      assert.equal(h.view().muted.other, true);
    }
    if (state !== 'R' && kind !== 'original') assert.equal(h.core.toggleMute('other'), false);
    const canExport = state === 'R' && kind !== 'original';
    assert.equal(h.view().canExportOpen, canExport);
    assert.equal(h.core.openExport(), canExport);
    assert.equal(h.posts('api/export_pick').length + h.posts('api/export_start').length, 0);
    h.core.flushMemory();
    if (canExport) {
      assert.ok(h.posts(SAVE).some(r => r.body.key === memory(1).key &&
        r.body.song?.gains.other === 0.5 && r.body.song.muted.other === true));
    } else noSong(h);
  });
}

const replies = [
  ['accepted', q => q.reply({ accepted: true }), true, true, null, null],
  ['reason', q => q.reply({ accepted: false, reason: 'busy' }), false, true, 'busy', 'busy'],
  ['no reason', q => q.reply({ accepted: false }), false, true, null, Core.REASON_REQUEST_FAILED],
  ['non-string reason', q => q.reply({ accepted: false, reason: 3 }), false, true, null, Core.REASON_REQUEST_FAILED],
  ['HTTP', q => q.reply({}, 503), false, false, null, Core.REASON_REQUEST_FAILED],
  ['unreadable', q => q.badJson(), false, false, null, Core.REASON_REQUEST_FAILED],
  ['network', q => q.fail(), false, false, null, null],
  ['timeout', (q, h) => h.advance(h.postMs), false, false, null, null],
];

async function request(h, op, path, body) {
  const previous = h.posts(path).length;
  const promise = h.core[op]();
  assert.equal(typeof promise.then, 'function');
  await settle();
  assert.equal(h.posts(path).length, previous + 1);
  const q = h.posts(path).at(-1);
  assert.deepEqual(q.body, body);
  return { promise, q };
}

for (const [label, respond, accepted, sent, reason, note] of replies) {
  test('D5 playOriginal reply: ' + label, async t => {
    const h = await setup(t);
    await h.answer(status('S', null, 1, { select_id: 27 }));
    assert.equal(h.view().canStart, true);
    const { promise, q } = await request(h, 'playOriginal', PLAY, { select_id: 27 });
    assert.equal(h.view().canPlayOriginal, false);
    assert.equal(h.view().canStart, false);
    assert.equal(h.view().selectBusy, true);
    assert.equal(await h.core.playOriginal(), false);
    assert.equal(await h.core.startSeparation(), false);
    assert.equal(h.posts(PLAY).length, 1);
    await respond(q, h);
    assert.deepEqual(await promise, { accepted, sent, reason });
    assert.equal(h.view().playOriginalNote, note);
    // 時間切れの後の最初の問い合わせの返事は、古い物として捨てられる事がある（既存の test_core.cjs の書き出しの時間切れの試験と同じ扱い）
    if (label === 'timeout') await h.poll(status('S', null, 1, { select_id: 27 }));
    if (accepted || label === 'timeout' || label === 'network') await main(h, 'original');
    noImplicitSeparation(h, true);
  });

  test('D6 backToSelect reply: ' + label, async t => {
    const h = await setup(t);
    await main(h, 'original', 2);
    h.core.play();
    const before = h.view();
    const { promise, q } = await request(h, 'backToSelect', BACK, { job: 2 });
    assert.equal(h.view().canBackToSelect, false);
    assert.equal(await h.core.backToSelect(), false);
    assert.equal(h.posts(BACK).length, 1);
    await respond(q, h);
    assert.deepEqual(await promise, { accepted, sent, reason });
    if (accepted) {
      await h.poll(status('S', null, 2, { select_id: 28 }));
      assert.equal(h.view().screen, 'select');
      assert.equal(h.mixers.at(-1).state === 'playing', false);
      assert.equal(h.view().canStart, true);
      noSong(h);
    } else {
      assert.equal(h.view().screen, 'main');
      assert.equal(h.mixers.at(-1).state, 'playing');
      assert.deepEqual(h.view(), before);
    }
    noImplicitSeparation(h);
  });
}

for (const trigger of ['playOriginal', 'startSeparation', 'pickSong', 'leave S', 'new select_id']) {
  test('D5 clear note: ' + trigger, async t => {
    const h = await setup(t);
    await h.answer(status('S', null));
    const refused = await request(h, 'playOriginal', PLAY, { select_id: 1 });
    refused.q.reply({ accepted: false, reason: 'busy' });
    await refused.promise;
    assert.equal(h.view().playOriginalNote, 'busy');
    await h.poll(status('S', null));
    assert.equal(h.view().playOriginalNote, 'busy');
    if (trigger === 'leave S') await h.poll(status('A', null));
    else if (trigger === 'new select_id') await h.poll(status('S', null, 1, { select_id: 2 }));
    else {
      const p = h.core[trigger]();
      await settle();
      const path = { playOriginal: PLAY, startSeparation: 'api/start', pickSong: 'api/pick' }[trigger];
      assert.equal(h.net.pending(path).length, 1);
      assert.equal(h.view().playOriginalNote, null);
      await h.replyPost(path);
      await p;
    }
    assert.equal(h.view().playOriginalNote, null);
  });
}

test('D5 requires an integer selection and waits for start', async t => {
  const h = await setup(t);
  await h.answer(status('S', null, 1, { select_id: '3' }));
  assert.equal(h.view().canPlayOriginal, false);
  assert.equal(await h.core.playOriginal(), false);
  assert.equal(h.posts(PLAY).length, 0);
  noImplicitSeparation(h);
  await h.poll(status('S', null, 1, { select_id: 3 }));
  const start = h.core.startSeparation();
  await settle();
  assert.equal(h.net.pending('api/start').length, 1);
  assert.equal(h.view().canPlayOriginal, false);
  assert.equal(await h.core.playOriginal(), false);
  assert.equal(h.posts(PLAY).length, 0);
  assert.equal(h.posts('api/start').length, 1);
  await h.replyPost('api/start');
  await start;
});
