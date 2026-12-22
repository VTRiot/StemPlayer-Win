// mixer.js の StemMixer の、伸縮の道の用意の「時間の上限」（P2-3 段 U1 の 7）の窓なしの試験:
// 部品の処理が途中で止まって約束が返らなくても、上限（stretchPrep.timeoutSec）で用意の失敗と同じ扱いになる
// （100% のまま鳴り続け、速さは使えない。やり直しは 1 回）。時計は試験が握る（opts.prepTimer）。待ち時間に頼らない。
// 曲の音の入った大きな物を、落ちた時の出力に出さない（真偽か数で比べる）。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, rampBuffer, FakeCtx, makeStretchFactory } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const R = Mixer.SPEED_RESULT;
const SEC_MS = 1000;   // 秒 → ミリ秒（単位の換算）

const tick = () => new Promise((resolve) => setImmediate(resolve));

function makeTimers() {
  const t = { list: [], n: 0 };
  t.set = (fn, ms) => { const id = ++t.n; t.list.push({ id, fn, ms }); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  t.fire = () => { const x = t.list.shift(); if (!x) throw new Error('見張りの時計が無い'); x.fn(); };
  return t;
}

// hang: 'create'（部品を作る所で止まる）| 'addBuffers'（曲の音を渡す所で止まる。解く関数が e.unhang）| 無し（止まらない）
// timeoutSec: 省略で既定（STRETCH_PREP_DEFAULTS の値）
// hang の 'configure'・'latency'・'yield' は、その待ちで止まる（F3 [6] の待ちごとの試験用）
// e.createImpl: 部品を作る口の中身（試験が差し替えてよい）。e.hook(reason): onStateChange の先で呼ぶ（試験が入れる。曲替え・やり直しを知らせの先で起こす）
function mk(hang, timeoutSec) {
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory();
  const events = []; const notes = [];
  const prepTimer = makeTimers();
  const e = { ctx, fac, events, notes, prepTimer, unhang: null, hook: null, createImpl: null };
  let create = fac.create;
  if (hang === 'create') create = () => new Promise(() => {});
  if (hang === 'addBuffers') {
    create = async (c, o) => {
      const node = await fac.create(c, o);
      node.addBuffers = () => new Promise((resolve) => { e.unhang = () => resolve(0); });
      return node;
    };
  }
  if (hang === 'configure' || hang === 'latency') {
    create = async (c, o) => {
      const node = await fac.create(c, o);
      node[hang] = () => new Promise(() => {});
      return node;
    };
  }
  e.createImpl = create;
  const prep = { chunkSec: 0.5 };
  if (timeoutSec !== undefined) prep.timeoutSec = timeoutSec;
  const mixer = new Mixer(ctx, {
    onStateChange: (s, r) => { events.push(r); if (e.hook) e.hook(r); },
    onSpeedChange: (r, info) => notes.push(r + ':' + info.prep + ':' + info.rate + ':' + info.wanted),
    createStretch: (c, o) => e.createImpl(c, o), stretchPrep: prep, prepTimer: prepTimer,
    yieldTurn: hang === 'yield' ? () => new Promise(() => {}) : () => Promise.resolve(),
  });
  mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  events.length = 0;
  e.mixer = mixer;
  return e;
}

test('P1 既定の上限は設定の値（60 秒）。用意を始めた時に 1 つだけ時計を掛け、済めば外す', async () => {
  const e = mk();
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  assert.equal(e.prepTimer.list.length, 1);
  assert.equal(e.prepTimer.list[0].ms, Mixer.STRETCH_PREP_DEFAULTS.timeoutSec * SEC_MS);
  assert.equal(Mixer.STRETCH_PREP_DEFAULTS.timeoutSec, 60);
  for (let i = 0; i < 50 && e.mixer.speedInfo().prep !== 'ready'; i++) await tick();
  assert.equal(e.mixer.speedInfo().prep, 'ready', '止まらなければ用意は済む');
  assert.equal(e.prepTimer.list.length, 0, '済んだら見張りの時計は外れる');
  assert.equal(e.mixer.getSpeed(), 0.75);
});

for (const hang of ['create', 'addBuffers']) {
  test('P2 用意が止まったまま上限に着く（' + hang + '）: 失敗と同じ扱い。100% のまま鳴り続け、知らせは 1 回ずつ、やり直しは 1 回だけ', async () => {
    const e = mk(hang, 2);
    assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
    await tick();
    assert.equal(e.mixer.speedInfo().prep, 'preparing', '上限の前は準備中のまま');
    assert.equal(e.prepTimer.list[0].ms, 2 * SEC_MS);
    const p = e.mixer.prepareSpeed();
    e.prepTimer.fire();
    assert.equal(await p, 'failed', '用意の約束も失敗で終わる');
    assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'unavailable', canRetry: true });
    assert.equal(e.events.filter((r) => r === 'speed_failed').length, 1);
    assert.equal(e.events.filter((r) => r === 'speed_ready').length, 0);
    assert.equal(e.notes[e.notes.length - 1], 'failed:unavailable:1:1');
    assert.equal(e.mixer.stretchParts(), null, '部品は外れた');
    assert.equal(e.mixer.speedPrepError.message, 'prep_timeout');
    // 100% の道で鳴り続ける
    assert.equal(e.mixer.play(), true);
    assert.equal(e.mixer.getSpeed(), 1);
    assert.equal(e.mixer.state, 'playing');
    // つまみをもう一度動かすと、1 回だけやり直す。また止まれば、使えないまま（やり直しは使い切り）
    assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
    assert.equal(e.mixer.speedInfo().prep, 'preparing');
    assert.equal(e.prepTimer.list.length, 1, 'やり直しにも時計が掛かる');
    e.prepTimer.fire();
    await tick();
    assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'unavailable', canRetry: false });
    assert.equal(e.mixer.setSpeed(0.75), R.UNAVAILABLE);
    assert.equal(e.events.filter((r) => r === 'speed_failed').length, 2, '失敗の知らせは用意 1 回につき 1 回');
  });
}

test('P3 上限の後に、止まっていた処理が目を覚ましても、状態も知らせも変えない（古い用意として片付けて終わる）', async () => {
  const e = mk('addBuffers', 2);
  e.mixer.setSpeed(0.75);
  for (let i = 0; i < 20 && !e.unhang; i++) await tick();
  assert.equal(typeof e.unhang, 'function', '曲の音を渡す所で止まった');
  e.prepTimer.fire();
  await tick();
  const before = JSON.stringify([e.mixer.speedInfo(), e.events, e.notes]);
  e.unhang();
  for (let i = 0; i < 20; i++) await tick();
  assert.equal(JSON.stringify([e.mixer.speedInfo(), e.events, e.notes]), before);
  assert.equal(e.mixer.stretchParts(), null);
  assert.equal(e.mixer.getSpeed(), 1);
});

test('P4 用意の途中で曲を替える・clear: 見張りの時計を外す。新しい曲は idle・選んだ速さ 100%。古い上限は何も起こさない', async () => {
  const e = mk('create', 2);
  e.mixer.setSpeed(0.75);
  assert.equal(e.prepTimer.list.length, 1);
  e.mixer.clear();
  assert.equal(e.prepTimer.list.length, 0, 'clear で時計は外れる');
  assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'idle', canRetry: false });
  // 外す前に着いていた時計が（外し損ねて）呼ばれても、新しい曲の状態を変えない
  const e2 = mk('create', 2);
  e2.mixer.setSpeed(0.75);
  const stale = e2.prepTimer.list[0];
  e2.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  stale.fn();
  assert.deepEqual(e2.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'idle', canRetry: false });
  assert.equal(e2.events.filter((r) => r === 'speed_failed').length, 0);
});

test('P5 上限は 0 や数でない値を受け付けない（設定の間違いを黙って通さない）', () => {
  for (const bad of [0, -1, NaN, Infinity]) {
    assert.throws(() => mk(undefined, bad), RangeError, String(bad));
  }
});

const PEND = 'pending-forever';
const settle = async (p) => {   // 約束が終わらない時に試験が固まらないよう、数回の譲りで見切る
  let out = PEND;
  p.then((v) => { out = v; });
  for (let i = 0; i < 30 && out === PEND; i++) await tick();
  return out;
};

for (const hang of ['create', 'configure', 'latency', 'yield', 'addBuffers']) {
  for (const how of ['setSource', 'clear']) {
    test('P6 [F3-1] 用意の待ち（' + hang + '）が返らないまま ' + how + ': 前に返した約束は stale で終わる', async () => {
      const e = mk(hang, 2);
      e.mixer.setSpeed(0.75);
      for (let i = 0; i < 10; i++) await tick();
      const p = e.mixer.prepareSpeed();
      assert.equal(e.mixer.speedInfo().prep, 'preparing');
      if (how === 'setSource') e.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
      else e.mixer.clear();
      assert.equal(await settle(p), 'stale');
      assert.equal(e.prepTimer.list.length, 0);
      assert.equal(e.mixer.speedInfo().prep, 'idle');
    });
  }
}

const newSong = (e) => e.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
const noteKinds = (e, kind) => e.notes.filter((n) => n.startsWith(kind + ':'));

test('P7a [F3-2] 用意の失敗の知らせの先でやり直す: 新しい試行の時計が残り（上限が働く）、古い試行の「失敗」の知らせは新しい状態に付かない', async () => {
  const e = mk(undefined, 2);
  e.createImpl = () => Promise.reject(new Error('first'));
  let first = true;
  e.hook = (r) => {
    if (r !== 'speed_failed' || !first) return;
    first = false;
    e.createImpl = () => new Promise(() => {});   // やり直しは止まる
    e.mixer.setSpeed(0.75);
  };
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  for (let i = 0; i < 20; i++) await tick();
  assert.equal(e.mixer.speedInfo().prep, 'preparing', 'やり直しが用意中');
  assert.equal(e.prepTimer.list.length, 1, '新しい試行の時計だけが残る（古い試行の時計は外れ、新しい時計は消されない）');
  assert.equal(noteKinds(e, 'failed').length, 0, '古い試行の failed の知らせは、新しい状態（preparing）に付けて出さない');
  e.prepTimer.fire();
  await tick();
  assert.equal(e.mixer.speedPrepError.message, 'prep_timeout', 'やり直しが上限で失敗になる');
  assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'unavailable', canRetry: false });
  assert.equal(e.events.filter((r) => r === 'speed_failed').length, 2);
});

test('P7b [F3-2] 用意の完了の知らせの先で曲を替える: 古い完了の知らせは新しい曲に付かず、約束は stale', async () => {
  const e = mk();
  e.hook = (r) => { if (r === 'speed_ready') newSong(e); };
  e.mixer.setSpeed(0.75);
  const p = e.mixer.prepareSpeed();
  assert.equal(await settle(p), 'stale');
  for (let i = 0; i < 5; i++) await tick();
  assert.equal(noteKinds(e, 'ready').length, 0);
  assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'idle', canRetry: false });
  assert.equal(e.mixer.getSpeed(), 1, '古い用意の切り替えは新しい曲に当たらない');
  assert.equal(e.prepTimer.list.length, 0);
});

test('P7c [F3-2] 用意の失敗の知らせの先で曲を替える: 古い失敗の知らせは新しい曲に付かない', async () => {
  const e = mk();
  e.createImpl = () => Promise.reject(new Error('x'));
  e.hook = (r) => { if (r === 'speed_failed') newSong(e); };
  e.mixer.setSpeed(0.75);
  const p = e.mixer.prepareSpeed();
  assert.equal(await settle(p), 'stale');
  assert.equal(noteKinds(e, 'failed').length, 0);
  assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'idle', canRetry: false });
  assert.equal(e.prepTimer.list.length, 0);
});

test('P7d [F3-2] 時間切れの知らせの先で曲を替える: 古い失敗の知らせは新しい曲に付かない', async () => {
  const e = mk('create', 2);
  e.hook = (r) => { if (r === 'speed_failed') newSong(e); };
  e.mixer.setSpeed(0.75);
  const p = e.mixer.prepareSpeed();
  e.prepTimer.fire();
  assert.equal(await settle(p), 'stale');
  assert.equal(noteKinds(e, 'failed').length, 0);
  assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'idle', canRetry: false });
  assert.equal(e.prepTimer.list.length, 0);
});

test('P7e [F3-2] 時間切れの知らせの先でやり直す: 新しい試行の時計が残り、古い失敗の知らせは新しい状態に付かない', async () => {
  const e = mk('create', 2);
  let first = true;
  e.hook = (r) => { if (r === 'speed_failed' && first) { first = false; e.mixer.setSpeed(0.75); } };
  e.mixer.setSpeed(0.75);
  e.prepTimer.fire();
  await tick();
  assert.equal(e.mixer.speedInfo().prep, 'preparing');
  assert.equal(e.prepTimer.list.length, 1, '新しい試行の時計が残る');
  assert.equal(noteKinds(e, 'failed').length, 0);
  e.prepTimer.fire();
  await tick();
  assert.deepEqual(e.mixer.speedInfo(), { rate: 1, wanted: 1, prep: 'unavailable', canRetry: false });
});

test('P8 [F3-3] 部品を作る口が無い: 100% 以外は選ばれた速さを変えずに unavailable。入れ物が無い時は 100% が applied・それ以外は not_ready', () => {
  const m = new Mixer(new FakeCtx(SR), { createStretch: null });
  m.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  assert.equal(m.setSpeed(0.8), R.UNAVAILABLE);
  assert.equal(m.speedInfo().wanted, 1);
  assert.equal(m.getWantedSpeed(), 1);
  assert.equal(m.setSpeed(1), R.APPLIED);
  const empty = new Mixer(new FakeCtx(SR), { createStretch: makeStretchFactory().create });
  assert.equal(empty.setSpeed(1), R.APPLIED);
  assert.equal(empty.setSpeed(0.8), R.NOT_READY);
  assert.equal(empty.speedInfo().wanted, 1);
});
