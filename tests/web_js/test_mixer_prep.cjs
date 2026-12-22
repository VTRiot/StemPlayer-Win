// mixer.js の「伸縮の道の用意」（P2-3 M2a）の窓なしの試験。M1 の模型（support.cjs の FakeStretchNode・makeStretchFactory）の上で、
// 用意の入口（prepareSpeed）・状態・世代の印・失敗・100% の道が用意の間も後も同じ事、を見る。
// 処理の順は、待ち時間でなく試験が決める: 区間の間に譲る口（yieldTurn）を試験が握り、部品を作る約束・addBuffers の約束も試験が解く。
// 伸縮の道で実際に鳴らす所（速さの切り替え・一時停止・シーク・曲の終わり）は M2b の仕事で、ここには無い。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, rampBuffer, FakeCtx, makeStretchFactory } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const CHUNK_SEC = 0.5;                                      // 試験用の区切り（既定の 10 秒だと曲より長く、区切りが 1 つになる）
const CHUNK_FRAMES = Math.ceil(CHUNK_SEC * SR);
const CHUNKS = Math.ceil(N / CHUNK_FRAMES);                 // 区切りの数（最後は短い）
const BASE_GAINS = 5;                                       // 作った直後の GainNode の数（パート 4 + 全体 1）

// setImmediate は、いま溜まっている約束の処理（微小タスク）が全部済んでから呼ばれる。時間を待たずに「落ち着いた」所へ進める
const tick = () => new Promise((resolve) => setImmediate(resolve));

// 区間の間に譲る口の模型: 呼ばれるたびに待たせ、試験が release で 1 つずつ通す
function makeTurns() {
  const q = [];
  const t = {
    calls: 0,
    yieldTurn() { t.calls++; return new Promise((resolve) => q.push(resolve)); },
    get waiting() { return q.length; },
    async release() { const r = q.shift(); if (r) r(); await tick(); },
  };
  return t;
}

function settle(p) { const s = { done: false, value: undefined }; p.then((v) => { s.done = true; s.value = v; }); return s; }

// 用意が終わるまで、区間を 1 つずつ通す
async function finish(m, p) {
  const s = settle(p);
  for (let i = 0; i < 200 && !s.done; i++) { await tick(); if (m.turns.waiting) await m.turns.release(); }
  assert.equal(s.done, true, '用意が終わった');
  return s.value;
}

// extra: noFactory・facOpts（FakeStretchNode の設定）・onNode(node)・mixerOpts（Mixer の opts に足す）・frames
function make(extra) {
  const x = extra || {};
  const ctx = new FakeCtx(x.sr || SR);
  const events = [];
  const fac = makeStretchFactory(x.facOpts);
  const turns = makeTurns();
  const m = { ctx, fac, turns, events, hold: false, held: [] };
  // 部品を作る口。hold の間は、作った部品を試験が release するまで返さない（曲を替える・捨てる時機を、試験が決める）
  const createStretch = (c, o) => {
    const p = fac.create(c, o).then((n) => { if (x.onNode) x.onNode(n); return n; });
    p.catch(() => {});                                       // 保留中に拒否されても、未処理の拒否にしない（後で試験が受ける）
    if (!m.hold) return p;
    return new Promise((resolve, reject) => m.held.push(() => p.then(resolve, reject)));
  };
  const opts = Object.assign({ onStateChange: (s, r) => events.push([s, r]), yieldTurn: turns.yieldTurn, stretchPrep: { chunkSec: CHUNK_SEC } }, x.mixerOpts || {});
  if (!x.noFactory) opts.createStretch = x.rawCreate || createStretch;
  m.mixer = new Mixer(ctx, opts);
  m.load = (frames) => m.mixer.setSource({ buffer: rampBuffer(frames || x.frames || N, ctx.sampleRate), frames: frames || x.frames || N, sampleRate: ctx.sampleRate });
  if (!x.noSource) m.load();
  events.length = 0;
  return m;
}

const node0 = (m) => m.fac.nodes[0];
const reasons = (m) => m.events.map((e) => e[1]);

// ---------------- 状態 U: 口が無い（速さは使えない） ----------------

test('U 口が無い: speedSupported は偽・状態 unavailable・prepareSpeed は unavailable を返し、何も作らない（GainNode は作った直後と同じ数）', async () => {
  for (const extra of [{ noFactory: true }, { mixerOpts: { createStretch: {} } }, { mixerOpts: { createStretch: 'x' } }]) {
    const m = make(Object.assign({ noFactory: true }, extra));
    assert.equal(m.mixer.speedSupported, false);
    assert.equal(m.mixer.speedPrepState, 'unavailable');
    assert.equal(await m.mixer.prepareSpeed(), 'unavailable');
    assert.equal(m.mixer.speedPrepState, 'unavailable');
    assert.equal(m.mixer.stretchParts(), null);
    assert.equal(m.ctx.gainNodes.length, BASE_GAINS);
    assert.equal(m.ctx.stretches.length, 0);
    assert.deepEqual(m.events, []);
    m.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });   // 曲を替えても unavailable のまま
    assert.equal(m.mixer.speedPrepState, 'unavailable');
    m.mixer.clear();
    assert.equal(m.mixer.speedPrepState, 'unavailable');
  }
});

// ---------------- 状態 I: まだ用意していない ----------------

test('I 曲を開いただけでは用意しない: 口は呼ばれず、部品もゲートも作られない（速さを使わない人に曲 1 本ぶんの音を持たせない）', async () => {
  const m = make();
  assert.equal(m.mixer.speedSupported, true);
  assert.equal(m.mixer.speedPrepState, 'idle');
  m.load();                                                 // もう一度開いても
  await tick();
  assert.equal(m.fac.calls.length, 0);
  assert.equal(m.fac.nodes.length, 0);
  assert.equal(m.ctx.gainNodes.length, BASE_GAINS);
  assert.equal(m.turns.calls, 0);
  assert.equal(m.mixer.stretchParts(), null);
});

test('I 入れ物が無い間の prepareSpeed は empty を返し、何も始めない（状態は idle のまま）', async () => {
  const m = make({ noSource: true });
  assert.equal(await m.mixer.prepareSpeed(), 'empty');
  assert.equal(m.mixer.speedPrepState, 'idle');
  assert.equal(m.fac.calls.length, 0);
  assert.deepEqual(m.events, []);
  m.load();
  m.mixer.clear();                                          // 捨てた後も同じ
  assert.equal(await m.mixer.prepareSpeed(), 'empty');
  assert.equal(m.fac.calls.length, 0);
});

test('定数・設定の検査: 用意の既定は凍結されている。chunkSec が正の有限の数でなければ RangeError。speedOpts は Transport へ届く', () => {
  assert.equal(Object.isFrozen(Mixer.STRETCH_PREP_DEFAULTS), true);
  assert.equal(Object.isFrozen(Mixer.STRETCH_PREP_DEFAULTS.configure), true);
  assert.equal(Object.isFrozen(Mixer.SPEED_PREP), true);
  assert.deepEqual(Mixer.STRETCH_PREP_DEFAULTS.configure, { blockMs: 120, intervalMs: 30, splitComputation: true });
  // 製品の既定は「区切らない」（本物の部品は、2 回以上に分けて渡すと再生中に壊れる。mixer.js の STRETCH_PREP_DEFAULTS の注記）
  assert.equal(Mixer.STRETCH_PREP_DEFAULTS.chunkSec, null);
  for (const bad of [0, -1, NaN, Infinity, 'a', undefined]) {
    assert.throws(() => make({ mixerOpts: { stretchPrep: { chunkSec: bad } } }), RangeError, String(bad));
  }
  const m = make({ mixerOpts: { speedOpts: { fadeSec: 0.1 } } });
  assert.equal(m.mixer.transport.fadeFrames, Math.ceil(0.1 * SR));
  const d = make();
  assert.equal(d.mixer.transport.fadeFrames, Math.ceil(Mixer.SPEED_DEFAULTS.fadeSec * SR));
});

// ---------------- 状態 I → P → R: 用意が済む ----------------

test('用意が済む: 部品の作り方・設定・つなぎ・区切り・転送・中身が、決めたとおり。済んだ知らせは 1 回', async () => {
  const m = make();
  const p = m.mixer.prepareSpeed();
  assert.equal(m.mixer.speedPrepState, 'preparing');
  await tick();
  // 最初の区間に着く前に、部品は作られ・つながれ・設定され、遅れが取られている
  const node = node0(m);
  assert.equal(m.fac.calls.length, 1);
  assert.deepEqual(m.fac.calls[0].options, { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [8] });
  assert.deepEqual(node.calls.configure, [{ blockMs: 120, intervalMs: 30, splitComputation: true }]);
  assert.equal(node.calls.addBuffers.length, 0);
  assert.equal(m.turns.waiting, 1);
  const parts = m.mixer.stretchParts();
  assert.equal(parts.node, node);
  const gate = parts.gate;
  assert.equal(gate.channelCount, 8); assert.equal(gate.channelCountMode, 'explicit'); assert.equal(gate.channelInterpretation, 'discrete');
  assert.equal(gate.gain.value, 0, 'ゲートは 0 から始まる（鳴らさない）');
  assert.deepEqual(gate.events, []);
  assert.equal(node.outs.length, 1); assert.equal(node.outs[0].dest, gate);
  assert.equal(gate.outs.length, 1);
  assert.equal(gate.outs[0].dest.kind, 'splitter');
  assert.equal(m.ctx.gainNodes.length, BASE_GAINS + 1);
  // 区切り 1 つずつ、譲ってから渡す（1 回ごとに 1 区切り）
  for (let k = 1; k <= CHUNKS; k++) {
    assert.equal(m.mixer.speedPrepState, 'preparing');
    await m.turns.release();
    assert.equal(node.calls.addBuffers.length, k, '譲るたびに 1 区切り');
  }
  assert.equal(m.turns.calls, CHUNKS, '譲る回数 = 区切りの数');
  assert.equal(await p, 'ready');
  assert.equal(m.mixer.speedPrepState, 'ready');
  assert.equal(m.mixer.speedPrepError, null);
  assert.deepEqual(m.events, [['stopped', 'speed_ready']]);
  // 区切り: 8 本・転送・長さの和 = 曲の長さ・最後だけ短い
  assert.deepEqual(node.calls.addBuffers.map((c) => c.channels), new Array(CHUNKS).fill(8));
  assert.ok(node.calls.addBuffers.every((c) => c.transferred === true));
  assert.deepEqual(node.calls.addBuffers.map((c) => c.length), Array.from({ length: CHUNKS }, (_, i) => Math.min(CHUNK_FRAMES, N - i * CHUNK_FRAMES)));
  assert.equal(node.calls.addBuffers.reduce((a, c) => a + c.length, 0), N);
  // 中身: 部品が受け取った 8 本が、曲の音と 1 サンプルも違わない。曲の音（100% の道の入れ物）は残っている
  const buf = m.mixer._buffer;
  for (let c = 0; c < 8; c++) {
    const got = new Float32Array(N);
    for (const ch of node._chunks) got.set(ch.arrays[c], ch.start);
    assert.deepEqual(got, buf.data[c], 'チャンネル ' + c);
  }
  assert.equal(buf.getChannelData(0).length, N);
  assert.ok(buf.data[0].buffer.byteLength > 0, '入れ物は転送で空にならない');
  // 配線: 部品から出口まで 4 パート × 2（左右）の経路。ゲートは ChannelSplitter の手前
  const paths = m.ctx.pathsToOut(node);
  assert.equal(paths.length, 8);
  assert.ok(paths.every((pa) => pa[1] === gate && pa[2].kind === 'splitter' && pa[3].kind === 'merger' && pa[4].kind === 'gain' && pa[5].kind === 'gain' && pa[6].kind === 'destination'));
  // 用意は、速さの動きを何も起こさない
  assert.equal(node.calls.schedule.length, 0);
  assert.equal(m.mixer.transport.rate, 1);
});

test('用意が済んだ後の prepareSpeed は ready をすぐ返し、部品を作り直さない。用意中に呼ぶと同じ約束', async () => {
  const m = make();
  const p1 = m.mixer.prepareSpeed();
  const p2 = m.mixer.prepareSpeed();
  assert.equal(p1, p2, '用意中は同じ約束');
  await tick();
  assert.equal(m.mixer.prepareSpeed(), p1);
  assert.equal(await finish(m, p1), 'ready');
  assert.equal(await m.mixer.prepareSpeed(), 'ready');
  assert.equal(m.fac.calls.length, 1);
  assert.equal(m.fac.nodes[0].calls.addBuffers.length, CHUNKS);
  assert.deepEqual(reasons(m), ['speed_ready']);
});

test('部品の遅れが分かったら、伸縮の道の先読みを替える（遅れ + 余裕が先読みより長い時）。既定の遅れでは変わらない', async () => {
  const m = make({ facOpts: { latencySec: 0.5 } });
  const before = m.mixer.transport.stretchLeadFrames;
  assert.equal(before, Math.ceil(Mixer.SPEED_DEFAULTS.stretchLeadSec * SR));
  assert.equal(await finish(m, m.mixer.prepareSpeed()), 'ready');
  assert.equal(m.mixer.transport.stretchLeadFrames, Math.ceil(Mixer.speedLeadSec(0.5) * SR));
  assert.ok(m.mixer.transport.stretchLeadFrames > before);
  const d = make();
  await finish(d, d.mixer.prepareSpeed());
  assert.equal(d.mixer.transport.stretchLeadFrames, Math.ceil(Mixer.SPEED_DEFAULTS.stretchLeadSec * SR));
});

test('設定の上書き: stretchPrep の chunkSec・configure が効く。yieldTurn を省くと setTimeout で譲って終わる', async () => {
  const m = make({ mixerOpts: { stretchPrep: { chunkSec: 1, configure: { blockMs: 50, intervalMs: 10, splitComputation: false } } } });
  assert.equal(await finish(m, m.mixer.prepareSpeed()), 'ready');
  assert.deepEqual(node0(m).calls.configure, [{ blockMs: 50, intervalMs: 10, splitComputation: false }]);
  assert.equal(node0(m).calls.addBuffers.length, Math.ceil(N / Math.ceil(1 * SR)));
  // yieldTurn を省いた既定
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory();
  const mixer = new Mixer(ctx, { createStretch: fac.create, stretchPrep: { chunkSec: CHUNK_SEC } });
  mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  assert.equal(await mixer.prepareSpeed(), 'ready');
  assert.equal(fac.nodes[0].calls.addBuffers.length, CHUNKS);
});

test('製品の既定（stretchPrep を渡さない）: 曲の全部を 1 回で渡す（区切らない）', async () => {
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory();
  const mixer = new Mixer(ctx, { createStretch: fac.create });
  mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  assert.equal(await mixer.prepareSpeed(), 'ready');
  assert.deepEqual(fac.nodes[0].calls.addBuffers.map((c) => c.length), [N]);
  assert.ok(fac.nodes[0].calls.addBuffers.every((c) => c.channels === 8 && c.transferred === true));
});

// ---------------- 用意は 100% の道に触らない（状態 I・P・R・F のどれでも） ----------------

// 同じ操作の列を、用意の無い混ぜ器（対照）と、用意が進んでいる混ぜ器へ流し、出口の値・音源の予定・知らせが全部同じである事を見る
function steps(ctx, mixer) {
  return [
    () => mixer.play(), () => ctx.advanceSec(0.3), () => mixer.setGain(1, 0.5), () => ctx.advanceSec(0.2), () => mixer.setMasterGain(0.7),
    () => mixer.pause(), () => ctx.advanceSec(0.1), () => mixer.seek(5000), () => mixer.play(), () => ctx.advanceSec(0.2),
    () => mixer.seek(60000), () => ctx.advanceSec(0.1), () => mixer.setGain(0, 0), () => mixer.pause(), () => mixer.play(), () => ctx.advanceSec(3),
  ];
}
function snapshot(m) {
  return {
    L: m.ctx.out.L, R: m.ctx.out.R, state: m.mixer.state, pos: m.mixer.positionFrames(),
    sources: m.ctx.sources.map((s) => [s.startFrame, s.offsetSec, s.stopFrame, s.startCalls, s.stopCalls, s.endedFired]),
    events: m.events.filter((e) => e[1] !== 'speed_ready' && e[1] !== 'speed_failed'),
    gains: m.mixer.getGains(), master: m.mixer.getMasterGain(),
  };
}

test('100% の道は、用意の前・用意の間・用意の後で、1 サンプルも 1 回の呼び出しも変わらない（用意の無い混ぜ器と同じ操作を流して突き合わせる）', async () => {
  const ref = make({ noFactory: true });
  for (const s of steps(ref.ctx, ref.mixer)) s();
  const want = snapshot(ref);
  assert.ok(want.L.some((v) => v !== 0), '対照が鳴っている');
  assert.equal(want.events.at(-1)[1], 'ended', '対照は曲の終わりまで鳴る');

  // 用意の前（口はあるが用意しない）
  const a = make();
  for (const s of steps(a.ctx, a.mixer)) s();
  assert.deepEqual(snapshot(a), want);
  assert.equal(a.fac.calls.length, 0);

  // 用意の間（1 操作ごとに用意が 1 区切りずつ進む）。用意は操作の途中で済む
  const b = make();
  const pb = b.mixer.prepareSpeed();
  await tick();
  for (const s of steps(b.ctx, b.mixer)) { s(); await b.turns.release(); }
  assert.equal(await finish(b, pb), 'ready');
  assert.deepEqual(snapshot(b), want);

  // 用意の後
  const c = make();
  assert.equal(await finish(c, c.mixer.prepareSpeed()), 'ready');
  for (const s of steps(c.ctx, c.mixer)) s();
  assert.deepEqual(snapshot(c), want);
  assert.equal(c.ctx.sources.length, ref.ctx.sources.length, '音源の数も同じ');
  assert.equal(c.ctx.stretches[0].calls.schedule.length, 0, '部品への予定は 1 つも出ていない');
  assert.deepEqual(c.mixer.stretchParts().gate.events, [], 'ゲートの自動化は無い');
  assert.equal(c.mixer.stretchParts().gate.gain.value, 0);
});

// ---------------- 失敗（P → F） ----------------

test('失敗: 部品を作れない（拒否）。状態 failed・知らせ 1 回・つないだ物は無い・ゲートも作らない。同じ曲では繰り返さない', async () => {
  const m = make();
  const err = new Error('wasm の失敗');
  m.fac.failWith = err;
  const p = m.mixer.prepareSpeed();
  assert.equal(await finish(m, p), 'failed');
  assert.equal(m.mixer.speedPrepState, 'failed');
  assert.equal(m.mixer.speedPrepError, err);
  assert.equal(m.mixer.stretchParts(), null);
  assert.equal(m.ctx.gainNodes.length, BASE_GAINS);
  assert.deepEqual(m.events, [['stopped', 'speed_failed']]);
  // 繰り返さない
  m.fac.failWith = null;
  assert.equal(await m.mixer.prepareSpeed(), 'failed');
  assert.equal(m.fac.calls.length, 1);
  assert.equal(m.events.length, 1);
  // 曲を替えると、また用意できる
  m.load();
  assert.equal(m.mixer.speedPrepState, 'idle');
  assert.equal(m.mixer.speedPrepError, null);
  assert.equal(await finish(m, m.mixer.prepareSpeed()), 'ready');
  assert.equal(m.fac.calls.length, 2);
});

test('失敗: 部品を作る口が同期で投げても、約束は failed で終わる（呼びの中では投げない・知らせも呼びの中で出ない）', async () => {
  const m = make({ rawCreate: () => { throw new Error('sync'); } });
  const p = m.mixer.prepareSpeed();
  assert.deepEqual(m.events, [], '呼びの中では知らせを出さない');
  assert.equal(await p, 'failed');
  assert.equal(m.mixer.speedPrepError.message, 'sync');
  assert.deepEqual(m.events, [['stopped', 'speed_failed']]);
});

test('失敗: 渡す途中で投げる・設定で投げる・遅れの取得で投げる。つないだ物（部品とゲート）を外し、渡した物を捨て、状態 failed', async () => {
  const cases = {
    '3 つ目の区切りで投げる': (n) => { let k = 0; const o = n.addBuffers.bind(n); n.addBuffers = (a, t) => { if (++k === 3) throw new Error('addBuffers'); return o(a, t); }; },
    '3 つ目の区切りの約束が拒否': (n) => { let k = 0; const o = n.addBuffers.bind(n); n.addBuffers = (a, t) => (++k === 3 ? Promise.reject(new Error('addBuffers')) : o(a, t)); },
    '設定で投げる': (n) => { n.configure = () => { throw new Error('configure'); }; },
    '遅れの取得で投げる': (n) => { n.latency = () => { throw new Error('latency'); }; },
  };
  for (const [label, onNode] of Object.entries(cases)) {
    const m = make({ onNode });
    const p = m.mixer.prepareSpeed();
    assert.equal(await finish(m, p), 'failed', label);
    const node = node0(m);
    assert.equal(m.mixer.speedPrepState, 'failed', label);
    assert.equal(m.mixer.stretchParts(), null, label);
    assert.deepEqual(node.outs, [], label + ': 部品は外れている');
    const gate = m.ctx.gainNodes[BASE_GAINS];
    assert.deepEqual(gate.outs, [], label + ': ゲートも外れている');
    assert.equal(node.calls.dropBuffers.length, 1, label + ': 渡した物を捨てた');
    assert.deepEqual(m.events, [['stopped', 'speed_failed']], label);
    // 失敗の後も、出口へ届く経路は 100% の道だけ（部品から出口へ届く経路は無い）
    assert.deepEqual(m.ctx.pathsToOut(node), [], label);
  }
});

test('失敗しても 100% の再生は止まらない: 鳴っている最中に失敗が起きても、状態は playing のまま・音は用意の無い混ぜ器と同じ', async () => {
  const ref = make({ noFactory: true });
  for (const s of steps(ref.ctx, ref.mixer)) s();
  const want = snapshot(ref);
  const m = make({ onNode: (n) => { let k = 0; const o = n.addBuffers.bind(n); n.addBuffers = (a, t) => { if (++k === 2) throw new Error('途中で壊れた'); return o(a, t); }; } });
  const p = m.mixer.prepareSpeed();
  await tick();
  for (const s of steps(m.ctx, m.mixer)) { s(); await m.turns.release(); }
  assert.equal(await finish(m, p), 'failed');
  assert.deepEqual(snapshot(m), want);
  const r = reasons(m);
  assert.equal(r.filter((x) => x === 'speed_failed').length, 1);
  assert.ok(r.indexOf('play') >= 0 && r.indexOf('speed_failed') > r.indexOf('play'), '再生の途中で失敗した');
});

test('知らせの口が投げても、用意の結果は変わらず、約束は投げない（済んだ時も失敗の時も）', async () => {
  const m = make({ mixerOpts: { onStateChange: (s, r) => { if (r === 'speed_ready' || r === 'speed_failed') throw new Error('知らせが投げた'); } } });
  assert.equal(await finish(m, m.mixer.prepareSpeed()), 'ready');
  assert.equal(m.mixer.speedPrepState, 'ready');
  m.fac.failWith = new Error('x');
  m.load();
  assert.equal(await finish(m, m.mixer.prepareSpeed()), 'failed');
  assert.equal(m.mixer.speedPrepState, 'failed');
});

// ---------------- 曲を替える・捨てる・作り直す（P・R・F → I）と、古い用意の結果 ----------------

test('用意が済んだ後に曲を替える: 部品とゲートを外し、渡した物を捨て、状態 idle。新しい曲では、まだ用意しない', async () => {
  const m = make();
  await finish(m, m.mixer.prepareSpeed());
  const node = node0(m); const gate = m.mixer.stretchParts().gate;
  m.events.length = 0;
  m.load();
  assert.equal(m.mixer.speedPrepState, 'idle');
  assert.equal(m.mixer.stretchParts(), null);
  assert.deepEqual(node.outs, []); assert.deepEqual(gate.outs, []);
  assert.equal(node.calls.dropBuffers.length, 1);
  assert.deepEqual(reasons(m), ['source'], '曲を替えただけでは用意の知らせは出ない');
  await tick();
  assert.equal(m.fac.calls.length, 1, '勝手に用意し直さない');
  assert.deepEqual(m.ctx.pathsToOut(node), []);
});

test('clear も同じ（済んだ後）: 部品とゲートを外し、捨て、状態 idle', async () => {
  const m = make();
  await finish(m, m.mixer.prepareSpeed());
  const node = node0(m); const gate = m.mixer.stretchParts().gate;
  m.mixer.clear();
  assert.equal(m.mixer.speedPrepState, 'idle');
  assert.equal(m.mixer.stretchParts(), null);
  assert.deepEqual(node.outs, []); assert.deepEqual(gate.outs, []);
  assert.equal(node.calls.dropBuffers.length, 1);
  assert.equal(await m.mixer.prepareSpeed(), 'empty');
});

test('曲を替える時に投げた setSource（サンプルレート違い・8 本でない）は、用意の途中の物に触らない', async () => {
  const m = make();
  const p = m.mixer.prepareSpeed();
  await tick(); await m.turns.release();
  const node = node0(m);
  assert.throws(() => m.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR + 1 }), /rate_mismatch|違う/);
  assert.throws(() => m.mixer.setSource({ buffer: { numberOfChannels: 2 }, frames: N, sampleRate: SR }));
  assert.equal(m.mixer.speedPrepState, 'preparing');
  assert.equal(await finish(m, p), 'ready');
  assert.equal(node.calls.addBuffers.length, CHUNKS);
  assert.equal(node.calls.dropBuffers.length, 0);
});

test('部品を作っている途中で曲が替わる: 古い用意は stale で終わり、部品はつながれず捨てられる。新しい曲の用意に混ざらない', async () => {
  const m = make();
  m.hold = true;
  const p1 = m.mixer.prepareSpeed();
  await tick();
  assert.equal(m.fac.calls.length, 1);
  m.load();                                                 // 曲が替わる
  assert.equal(m.mixer.speedPrepState, 'idle');
  m.hold = false;
  const p2 = m.mixer.prepareSpeed();                         // 新しい曲の用意
  m.held.shift()();                                          // 古い用意の部品が、いま返る
  assert.equal(await settleValue(p1), 'stale');
  const old = m.fac.nodes[0];
  assert.deepEqual(old.outs, [], '古い部品はつながれない');
  assert.equal(old.calls.dropBuffers.length, 1);
  assert.equal(old.calls.addBuffers.length, 0);
  assert.equal(m.mixer.speedPrepState, 'preparing', '新しい用意の状態を、古い用意が書き換えない');
  assert.equal(await finish(m, p2), 'ready');
  assert.equal(m.mixer.stretchParts().node, m.fac.nodes[1]);
  assert.equal(m.fac.nodes[1].calls.addBuffers.length, CHUNKS);
  assert.equal(m.ctx.gainNodes.length, BASE_GAINS + 1, 'ゲートは新しい曲の分だけ');
  assert.equal(reasons(m).filter((x) => x === 'speed_ready').length, 1, '済んだ知らせは新しい用意の 1 回だけ');
});

async function settleValue(p) { const s = settle(p); for (let i = 0; i < 50 && !s.done; i++) await tick(); assert.equal(s.done, true); return s.value; }

test('区切りを渡している途中で曲が替わる: 古い用意はそれ以上区切りを足さず stale で終わり、部品とゲートを外して捨てる', async () => {
  const m = make();
  const p1 = m.mixer.prepareSpeed();
  await tick();
  await m.turns.release(); await m.turns.release();
  const old = node0(m); const oldGate = m.mixer.stretchParts().gate;
  assert.equal(old.calls.addBuffers.length, 2);
  m.load();
  assert.deepEqual(old.outs, []); assert.deepEqual(oldGate.outs, []);
  assert.equal(old.calls.dropBuffers.length, 1);
  // 譲る口を通すと、古い用意は止まる（3 つ目は足さない）
  await m.turns.release();
  assert.equal(await settleValue(p1), 'stale');
  assert.equal(old.calls.addBuffers.length, 2);
  assert.equal(m.mixer.speedPrepState, 'idle');
  assert.deepEqual(reasons(m), ['source'], '古い用意の知らせは出ない');
});

test('addBuffers の約束を待っている間に曲が替わる: 戻ってきた所で止まる', async () => {
  let release = null;
  const m = make({ onNode: (n) => { let k = 0; const o = n.addBuffers.bind(n); n.addBuffers = (a, t) => { if (++k === 2) return new Promise((res) => { release = () => res(o(a, t)); }); return o(a, t); }; } });
  const p1 = m.mixer.prepareSpeed();
  await tick(); await m.turns.release(); await m.turns.release();   // 2 つ目の addBuffers で保留
  assert.equal(typeof release, 'function');
  const old = node0(m);
  m.mixer.clear();
  release(); await tick();
  assert.equal(await settleValue(p1), 'stale');
  assert.equal(m.turns.waiting, 0, '次の区切りへ進まない');
  assert.deepEqual(old.outs, []);
  assert.equal(m.mixer.speedPrepState, 'idle');
});

test('clear（サンプルレートが変わって混ぜ器を作り直す時に、呼び手が先に呼ぶ）: 用意中の作業を捨て、新しい混ぜ器・文脈の用意に混ざらない', async () => {
  const m = make();
  const p = m.mixer.prepareSpeed();
  await tick(); await m.turns.release();
  const old = node0(m);
  m.mixer.clear();                                          // ui_core が、作り直す前に旧い混ぜ器へ呼ぶ
  // 別のサンプルレートで作り直した新しい混ぜ器
  const n2 = make({ sr: 48000 });
  const p2 = n2.mixer.prepareSpeed();
  await tick();
  await m.turns.release();                                   // 旧い用意が目を覚ます
  assert.equal(await settleValue(p), 'stale');
  assert.deepEqual(old.outs, []);
  assert.equal(m.mixer.stretchParts(), null);
  assert.equal(await finish(n2, p2), 'ready');
  assert.equal(n2.mixer.stretchParts().node, n2.fac.nodes[0]);
  assert.equal(n2.fac.nodes[0].calls.addBuffers.reduce((a, c) => a + c.length, 0), N);
  assert.equal(old.calls.addBuffers.length, 1);
});

test('古い用意の失敗は、新しい曲の用意に効かない（状態・知らせ・部品を書き換えない）', async () => {
  const m = make();
  m.fac.failWith = new Error('古い用意の失敗');
  m.hold = true;
  const p1 = m.mixer.prepareSpeed();
  await tick();
  m.load();                                                  // 曲が替わる
  m.fac.failWith = null; m.hold = false;
  const p2 = m.mixer.prepareSpeed();
  m.held.shift()();                                          // 古い用意の拒否が、いま返る
  assert.equal(await settleValue(p1), 'stale');
  assert.equal(m.mixer.speedPrepState, 'preparing');
  assert.equal(m.mixer.speedPrepError, null);
  assert.equal(reasons(m).includes('speed_failed'), false);
  assert.equal(await finish(m, p2), 'ready');
  assert.deepEqual(reasons(m).filter((x) => x.startsWith('speed_')), ['speed_ready']);
});

test('用意の途中で曲が替わっても、新しい曲の再生は 100% の道のまま普通に鳴る（古い部品は音を足さない）', async () => {
  const m = make();
  const p = m.mixer.prepareSpeed();
  await tick(); await m.turns.release();
  m.load();
  m.mixer.play(); m.ctx.advanceSec(0.2);
  const seq = m.ctx.out.L.filter((v) => v !== 0);
  assert.ok(seq.length > 0);
  await m.turns.release();
  assert.equal(await settleValue(p), 'stale');
  assert.equal(m.mixer.state, 'playing');
});

// 用意の状態の表のうち、再生・一時停止・シーク・音量が「伸縮の部品・ゲートに何も呼ばない」事を、状態ごとに見る
test('状態 I・P・R・F のどれでも、再生・一時停止・シーク・音量は、部品とゲートに触らない（予定・自動化・値の代入が 0 件）', async () => {
  const cases = {
    I: async () => make(),
    P: async () => { const m = make(); m.p = m.mixer.prepareSpeed(); await tick(); await m.turns.release(); return m; },
    R: async () => { const m = make(); await finish(m, m.mixer.prepareSpeed()); return m; },
    F: async () => { const m = make({ onNode: (n) => { n.configure = () => { throw new Error('x'); }; } }); await finish(m, m.mixer.prepareSpeed()); return m; },
  };
  for (const [name, mk] of Object.entries(cases)) {
    const m = await mk();
    const parts = m.mixer.stretchParts();
    const gateHist = parts ? parts.gate.history.length : 0;
    m.mixer.play(); m.ctx.advanceSec(0.1); m.mixer.setGain(2, 0.4); m.mixer.setMasterGain(1.5);
    m.mixer.pause(); m.mixer.seek(3000); m.mixer.play(); m.ctx.advanceSec(0.1); m.mixer.stop();
    assert.equal(m.mixer.state, 'stopped', name);
    for (const n of m.fac.nodes) {
      assert.equal(n.calls.schedule.length, 0, name + ': 予定');
    }
    if (parts) {
      assert.equal(parts.gate.history.length, gateHist, name + ': ゲートの値の代入');
      assert.deepEqual(parts.gate.events, [], name + ': ゲートの自動化');
    }
    assert.equal(m.mixer.transport.rate, 1, name);
    if (m.p) await finish(m, m.p);
  }
});
