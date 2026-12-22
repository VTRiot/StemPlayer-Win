// 試験の模型（support.cjs）に足した物の試験（P2-3 M1）: 自動化つきの GainNode・伸び縮みの模型（FakeStretchNode）・
// 8 チャンネルの経路（伸び縮み → ゲート → splitter → パートの音量 → 全体の音量 → 出口）。次の段（M2）が、
// 「速さを変えた時のつなぎ方」を窓なしで試験するための道具が、決まりどおりに動くかを見る。製品（mixer.js）は使わない。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { FakeCtx, FakeNode, FakeStretchNode, makeStretchFactory, STRETCH_LATENCY_SEC, cfg, rampValue, decodeN, kOf, RIGHT_RATIO } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const PARTS = 4;
const CH = 8;
const FRAMES = 4 * SR;                                  // 入力の長さ
const FADE = Math.ceil(C.speed_fade_sec * SR);          // 絞りの長さ（設定から）

// 入力の音（8 チャンネル）: パート p の左右 = ramp（support.cjs と同じ並び）
function rampArrays(frames) {
  const arrs = [];
  for (let c = 0; c < CH; c++) {
    const a = new Float32Array(frames); const p = c >> 1;
    for (let n = 0; n < frames; n++) a[n] = c % 2 === 0 ? rampValue(n, p) : rampValue(n, p) / RIGHT_RATIO;
    arrs.push(a);
  }
  return arrs;
}

// mixer.js と同じつなぎ: splitter(8) → merger(2)×4 → パートの GainNode → 全体の GainNode → destination。
// 伸び縮みの模型 → ゲート（8 チャンネルを保つ GainNode）→ splitter
function wire(opts) {
  const ctx = new FakeCtx(SR);
  const stretch = new FakeStretchNode(ctx, Object.assign({ channels: CH }, opts || {}));
  const gate = ctx.createGain();
  gate.channelCount = CH; gate.channelCountMode = 'explicit'; gate.channelInterpretation = 'discrete';
  const splitter = ctx.createChannelSplitter(CH);
  stretch.connect(gate); gate.connect(splitter);
  const parts = [];
  const master = ctx.createGain();
  for (let p = 0; p < PARTS; p++) {
    const merger = ctx.createChannelMerger(2);
    splitter.connect(merger, 2 * p, 0); splitter.connect(merger, 2 * p + 1, 1);
    const g = ctx.createGain(); merger.connect(g); g.connect(master); parts.push(g);
  }
  master.connect(ctx.destination);
  return { ctx, stretch, gate, splitter, parts, master };
}

// 出口の L から「入力のフレーム番号 n」を読む（音量の和 K で割る）
const readN = (ctx, f, gains) => decodeN(ctx.out.L[f], kOf(gains));

// ---- 自動化つきの GainNode ----
test('GainNode: value の代入だけの間は、今までと同じ（履歴 {frame, v}・読み戻しは代入した値）', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  assert.deepEqual(g.history, [{ frame: 0, v: 1 }]);
  ctx.frame = 10; g.gain.value = 0.5;
  assert.deepEqual(g.history, [{ frame: 0, v: 1 }, { frame: 10, v: 0.5 }]);
  assert.equal(g.gain.value, 0.5);
  assert.equal(ctx.gainAt(g, 9), 1);
  assert.equal(ctx.gainAt(g, 10), 0.5);
  assert.deepEqual(g.events, []);
});

test('GainNode: setValueAtTime は、その時刻のフレームから効く。前は元の値', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  g.gain.setValueAtTime(0.25, 100 / SR);
  assert.equal(ctx.gainAt(g, 99), 1);
  assert.equal(ctx.gainAt(g, 100), 0.25);
  assert.equal(ctx.gainAt(g, 100000), 0.25);
});

test('GainNode: linearRampToValueAtTime は、前の予定の値と時刻から直線で進み、着いたら値が残る', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  g.gain.setValueAtTime(1, 100 / SR);
  g.gain.linearRampToValueAtTime(0, 200 / SR);
  assert.equal(ctx.gainAt(g, 100), 1);
  assert.equal(ctx.gainAt(g, 150), 0.5);
  assert.equal(ctx.gainAt(g, 175), 0.25);
  assert.equal(ctx.gainAt(g, 200), 0);
  assert.equal(ctx.gainAt(g, 5000), 0);
});

test('GainNode: 予定が無いところへ ramp を足すと、呼んだ時刻の今の値から始まる（仕様）', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  ctx.frame = 50; g.gain.value = 0.5;
  ctx.frame = 100;
  g.gain.linearRampToValueAtTime(1, 200 / SR);
  assert.equal(ctx.gainAt(g, 99), 0.5);
  assert.equal(ctx.gainAt(g, 100), 0.5);
  assert.equal(ctx.gainAt(g, 150), 0.75);
  assert.equal(ctx.gainAt(g, 200), 1);
});

test('GainNode: cancelAndHoldAtTime は、途中までの ramp をその時点の値で止め、後の予定を消す', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  g.gain.setValueAtTime(1, 0);
  g.gain.linearRampToValueAtTime(0, 100 / SR);
  g.gain.cancelAndHoldAtTime(40 / SR);
  const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-12, `${a} vs ${b}`);
  near(ctx.gainAt(g, 39), 1 - 39 / 100);            // 止める前は ramp の途中（元の傾きのまま）
  near(ctx.gainAt(g, 40), 0.6);
  near(ctx.gainAt(g, 100), 0.6);                    // 以後は持ち続ける
  g.gain.linearRampToValueAtTime(1, 140 / SR);      // 新しい予定は、持った値 0.6 から
  near(ctx.gainAt(g, 90), 0.8);
});

test('GainNode: cancelScheduledValues は、その時刻以後の予定を消す', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  g.gain.setValueAtTime(0.5, 10 / SR);
  g.gain.setValueAtTime(0.1, 20 / SR);
  g.gain.cancelScheduledValues(20 / SR);
  assert.equal(ctx.gainAt(g, 25), 0.5);
});

test('GainNode: 予定がある間の value の代入は「今の時刻に setValueAtTime」と同じ。時刻の値が数でなければ投げる', () => {
  const ctx = new FakeCtx(SR);
  const g = ctx.createGain();
  g.gain.setValueAtTime(1, 0);
  ctx.frame = 30; g.gain.value = 0.3;
  assert.equal(ctx.gainAt(g, 29), 1);
  assert.equal(ctx.gainAt(g, 30), 0.3);
  assert.equal(g.gain.value, 0.3);
  assert.throws(() => g.gain.setValueAtTime(1, -1), RangeError);
  assert.throws(() => g.gain.linearRampToValueAtTime(1, NaN), RangeError);
});

// ---- 伸び縮みの模型 ----
test('伸び縮み: 予定どおりの時刻から、入力の位置の音が、速さの歩幅で出る（速さ 0.5・0.75・1・1.25・1.5）', async () => {
  for (const rate of [0.5, 0.75, 1, 1.25, 1.5]) {
    const w = wire();
    await w.stretch.addBuffers(rampArrays(FRAMES));
    const at = 300; const inputSec = 0.5; const inputFrame = Math.round(inputSec * SR);
    w.stretch.schedule({ output: at / SR, active: true, input: inputSec, rate });
    w.ctx.advanceTo(at + 400);
    for (let f = 0; f < at; f++) assert.equal(w.ctx.out.L[f], 0, '予定の前は無音 f=' + f);
    for (let f = at; f < at + 400; f++) {
      assert.equal(readN(w.ctx, f, [1, 1, 1, 1]), Math.round(inputFrame + rate * (f - at)), `rate ${rate} f ${f}`);
      assert.equal(w.ctx.out.R[f] * RIGHT_RATIO, w.ctx.out.L[f], '右は左の 1/32');
    }
    assert.equal(w.stretch.inputTimeAt(at + 100), Math.round(inputFrame + rate * 100) / SR);
    assert.equal(w.stretch.inputTimeAt(at - 1), null);
  }
});

test('伸び縮み: パートの音量・ミュート・全体の音量は、模型の後ろで効く（ミュートの倍率は 0）', async () => {
  const w = wire();
  await w.stretch.addBuffers(rampArrays(FRAMES));
  w.stretch.schedule({ output: 0, active: true, input: 0, rate: 0.5 });
  const gains = [0.5, 0, 1, 0.25];
  gains.forEach((v, p) => { w.parts[p].gain.value = v; });
  w.master.gain.value = 0.5;
  w.ctx.advanceTo(200);
  const K = kOf(gains) * 0.5;
  for (let f = 0; f < 200; f++) assert.equal(decodeN(w.ctx.out.L[f], K), Math.round(0.5 * f), 'f=' + f);
  // ミュート（パート 1 だけ残す→ほかを 0）
  const w2 = wire();
  await w2.stretch.addBuffers(rampArrays(FRAMES));
  w2.stretch.schedule({ output: 0, active: true, input: 0, rate: 1 });
  w2.parts.forEach((g, p) => { g.gain.value = p === 2 ? 1 : 0; });
  w2.ctx.advanceTo(100);
  for (let f = 0; f < 100; f++) assert.equal(decodeN(w2.ctx.out.L[f], kOf([0, 0, 1, 0])), f);
  w2.parts[2].gain.value = 0;
  w2.ctx.advanceTo(110);
  for (let f = 100; f < 110; f++) assert.equal(w2.ctx.out.L[f], 0, 'ミュートで 0');
});

test('伸び縮み: ゲートの絞りが、そのまま出口の大きさになる（絞りの途中の値・0 で無音）', async () => {
  const w = wire();
  await w.stretch.addBuffers(rampArrays(FRAMES));
  w.stretch.schedule({ output: 0, active: true, input: 0, rate: 1 });
  w.gate.gain.setValueAtTime(1, 0);
  w.gate.gain.linearRampToValueAtTime(0, FADE / SR);
  w.ctx.advanceTo(FADE + 10);
  const ones = [1, 1, 1, 1];
  for (let f = 1; f < FADE; f++) {
    const expectGain = 1 - f / FADE;
    assert.ok(Math.abs(w.ctx.out.L[f] - expectGain * kOf(ones) * (f + 1) / 1048576) < 1e-12, 'f=' + f);
  }
  for (let f = FADE; f < FADE + 10; f++) assert.equal(w.ctx.out.L[f], 0);
});

test('伸び縮み: active:false の後は無音。tailSec を指定すると、その長さだけ前の区間が鳴り残る', async () => {
  const tail = 50;
  const a = wire(); const b = wire({ tailSec: tail / SR });
  for (const w of [a, b]) {
    await w.stretch.addBuffers(rampArrays(FRAMES));
    w.stretch.schedule({ output: 0, active: true, input: 0, rate: 1 });
    w.stretch.schedule({ output: 100 / SR, active: false });
    w.ctx.advanceTo(300);
  }
  for (let f = 100; f < 300; f++) assert.equal(a.ctx.out.L[f], 0, '鳴り残し無し f=' + f);
  for (let f = 100; f < 100 + tail; f++) assert.equal(readN(b.ctx, f, [1, 1, 1, 1]), f, '鳴り残し f=' + f);   // 前の区間の続き
  for (let f = 100 + tail; f < 300; f++) assert.equal(b.ctx.out.L[f], 0);
});

test('伸び縮み: 新しい予定は、その時刻以後の古い予定を消す。書かなかった項目は引き継ぐ（input は進んだ位置）', async () => {
  const w = wire();
  await w.stretch.addBuffers(rampArrays(FRAMES));
  w.stretch.schedule({ output: 0, active: true, input: 0, rate: 1 });
  w.stretch.schedule({ output: 500 / SR, active: false });       // 先の予定
  w.stretch.schedule({ output: 300 / SR, rate: 2 });             // これより後（500）の予定は消える。active・input は引き継ぎ
  w.ctx.advanceTo(700);
  const ones = [1, 1, 1, 1];
  assert.equal(readN(w.ctx, 299, ones), 299);
  assert.equal(readN(w.ctx, 300, ones), 300);                    // 引き継いだ位置 300 から
  assert.equal(readN(w.ctx, 400, ones), 300 + 2 * 100);          // 歩幅 2
  assert.equal(readN(w.ctx, 650, ones), 300 + 2 * 350);          // 500 の停止は消えたので、止まらない
  assert.equal(w.stretch.calls.schedule.length, 3);
});

test('伸び縮み: addBuffers は後ろへ足される。足していない所・終わりの先は無音。dropBuffers は入力を捨てる', async () => {
  const w = wire();
  const half = 1000;
  const all = rampArrays(2 * half);
  const first = all.map((a) => a.slice(0, half)); const second = all.map((a) => a.slice(half));
  const end1 = await w.stretch.addBuffers(first);
  assert.equal(end1, half / SR);
  w.stretch.schedule({ output: 0, active: true, input: (half - 100) / SR, rate: 1 });
  w.ctx.advanceTo(100);
  for (let f = 0; f < 100; f++) assert.equal(readN(w.ctx, f, [1, 1, 1, 1]), half - 100 + f);
  w.ctx.advanceTo(150);
  for (let f = 100; f < 150; f++) assert.equal(w.ctx.out.L[f], 0, 'まだ足していない所は無音');
  const end2 = await w.stretch.addBuffers(second);
  assert.equal(end2, 2 * half / SR);
  w.stretch.schedule({ output: 150 / SR, active: true, input: half / SR, rate: 1 });
  w.ctx.advanceTo(160);
  assert.equal(readN(w.ctx, 155, [1, 1, 1, 1]), half + 5);
  w.stretch.dropBuffers();
  w.ctx.advanceTo(170);
  for (let f = 160; f < 170; f++) assert.equal(w.ctx.out.L[f], 0, '捨てた後は無音');
  assert.deepEqual(w.stretch.calls.dropBuffers, [null]);
});

test('伸び縮み: addBuffers に転送の一覧を渡すと、呼んだ側の配列は空になる（複写されない）。渡さなければ複写', async () => {
  const w = wire();
  const arrs = rampArrays(100);
  await w.stretch.addBuffers(arrs, arrs.map((a) => a.buffer));
  assert.ok(arrs.every((a) => a.byteLength === 0 && a.length === 0), '転送したら空');
  const arrs2 = rampArrays(100);
  await w.stretch.addBuffers(arrs2);
  assert.ok(arrs2.every((a) => a.length === 100), '渡さなければ複写');
  assert.deepEqual(w.stretch.calls.addBuffers.map((c) => c.transferred), [true, false]);
});

test('伸び縮み: チャンネル数・長さ・型が合わない addBuffers は投げる', () => {
  const w = wire();
  assert.throws(() => w.stretch.addBuffers(rampArrays(10).slice(0, 4)), /チャンネル数/);
  const bad = rampArrays(10); bad[3] = new Float32Array(9);
  assert.throws(() => w.stretch.addBuffers(bad), /同じ長さ/);
  assert.throws(() => w.stretch.addBuffers(rampArrays(10).map((a) => Array.from(a))), /Float32Array/);
});

test('伸び縮み: latency・configure・start・stop・作る時のオプションが読める', () => {
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory({});
  return fac.create(ctx, { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [CH] }).then((n) => {
    assert.equal(n.channels, CH);
    assert.equal(n.latency(), STRETCH_LATENCY_SEC);
    n.configure({ blockMs: 120, intervalMs: 30, splitComputation: true });
    assert.deepEqual(n.calls.configure, [{ blockMs: 120, intervalMs: 30, splitComputation: true }]);
    n.start(0.5); n.stop(1);
    assert.deepEqual(n.calls.schedule, [{ output: 0.5, active: true }, { output: 1, active: false }]);
    assert.deepEqual(n.createOptions.outputChannelCount, [CH]);
    assert.deepEqual(fac.nodes, [n]);
    assert.deepEqual(ctx.stretches, [n]);
  });
});

test('工場: failWith を入れると作る時に拒否する（部品の用意の失敗を試験できる）。作った物は残らない', async () => {
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory();
  fac.failWith = new Error('wasm の失敗');
  await assert.rejects(fac.create(ctx, {}), /wasm の失敗/);
  assert.deepEqual(fac.nodes, []);
  assert.equal(fac.calls.length, 1);
  assert.deepEqual(ctx.stretches, []);
});

test('audioWorklet・createAudioWorkletNode の形: addModule は記録して解決し、node の port へ送った物が残る', async () => {
  const ctx = new FakeCtx(SR);
  await ctx.audioWorklet.addModule('blob:x');
  assert.deepEqual(ctx.audioWorklet.modules, ['blob:x']);
  const n = ctx.createAudioWorkletNode('stretch', { outputChannelCount: [CH] });
  n.port.postMessage({ a: 1 });
  assert.equal(n.kind, 'worklet');
  assert.deepEqual(n.port.messages, [{ a: 1 }]);
});

// ---- 8 チャンネルの経路 ----
test('経路: 伸び縮み → ゲート → splitter → merger → パート → 全体 → 出口 が、パートごとに 2 本ずつ（つなぎ 1 本で 1 経路）', () => {
  const w = wire();
  const paths = w.ctx.pathsToOut(w.stretch);
  assert.equal(paths.length, 2 * PARTS);
  for (const p of paths) {
    assert.deepEqual(p.map((n) => n.kind), ['stretch', 'gain', 'splitter', 'merger', 'gain', 'gain', 'destination']);
    assert.equal(p[1], w.gate); assert.equal(p[5], w.master);
  }
  assert.equal(new Set(paths.map((p) => p[4])).size, PARTS, '4 パート全部へ届く');
});

test('経路: ゲートが 8 チャンネルを保たない設定（2 本へ混ぜ落とし）だと、模型が投げる（実機で音が変わるので）', async () => {
  for (const [mode, count] of [['explicit', 2], ['clamped-max', 2]]) {
    const w = wire();
    w.gate.channelCountMode = mode; w.gate.channelCount = count;
    await w.stretch.addBuffers(rampArrays(100));
    w.stretch.schedule({ output: 0, active: true, input: 0, rate: 1 });
    assert.throws(() => w.ctx.advanceTo(5), /8 チャンネルの経路/, mode);
  }
  const ok = wire();                                   // 既定（max）と explicit 8 は通る
  ok.gate.channelCountMode = 'max'; ok.gate.channelCount = 2;
  await ok.stretch.addBuffers(rampArrays(100));
  ok.stretch.schedule({ output: 0, active: true, input: 0, rate: 1 });
  ok.ctx.advanceTo(5);
  assert.equal(readN(ok.ctx, 3, [1, 1, 1, 1]), 3);
});

test('100% の道: 音源 → 一時の GainNode（8 チャンネルを保つ）→ splitter でも鳴り、その音量が掛かる。ゲートの絞りと同じ形で試験できる', () => {
  const ctx = new FakeCtx(SR);
  const splitter = ctx.createChannelSplitter(CH);
  const master = ctx.createGain(); master.connect(ctx.destination);
  for (let p = 0; p < PARTS; p++) {
    const merger = ctx.createChannelMerger(2);
    splitter.connect(merger, 2 * p, 0); splitter.connect(merger, 2 * p + 1, 1);
    const g = ctx.createGain(); merger.connect(g); g.connect(master);
  }
  const fade = ctx.createGain();
  fade.channelCount = CH; fade.channelCountMode = 'explicit'; fade.channelInterpretation = 'discrete';
  fade.gain.value = 0.5;
  const src = ctx.createBufferSource();
  src.buffer = { length: 100, numberOfChannels: CH, getChannelData: (c) => rampArrays(100)[c] };
  src.connect(fade); fade.connect(splitter);
  src.start(0, 0);
  ctx.advanceTo(10);
  for (let f = 0; f < 10; f++) assert.equal(decodeN(ctx.out.L[f], kOf([1, 1, 1, 1]) * 0.5), f);
  assert.equal(new Set(ctx.pathsToOut(src).map((p) => p[p.length - 1])).size, 1);
});

test('FakeNode: 既存の接続の決まり（同じ相手は 1 本のまま・つながっていない相手の disconnect は投げる）は変わっていない', () => {
  const a = new FakeNode('x'); const b = new FakeNode('gain');
  a.connect(b); a.connect(b);
  assert.equal(a.outs.length, 1);
  assert.throws(() => a.disconnect(new FakeNode('y')), /つながっていない/);
});
