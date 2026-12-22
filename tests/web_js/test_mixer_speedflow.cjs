// mixer.js の StemMixer の、速さの流れ（P2-3 段 M2b-2）の窓なしの試験:
// 用意を自動で始める・済んだ時に最後に選ばれた速さへ切り替える・用意の失敗・鳴っている最中の部品の故障・曲を替える/clear・製品の部品の既定の口。
// M1 の模型（FakeCtx・FakeStretchNode）の上で、順・位置・音の位置・知らせを見る。用意の進み方は、区切りの間に譲る口（yieldTurn）を試験が握って決める。
// 時刻は試験が決める（ctx.advanceTo）。終わりの見張りの時計も試験が握る。待ち時間に頼らない。
// 曲の音の入った大きな物を、落ちた時の出力に出さない（真偽か数で比べる）。
// 題の頭の記号は、段 M2b-2 の状態の表の行に当たる。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, rampBuffer, FakeCtx, makeStretchFactory, kOf, decodeN } = require('./support.cjs');   // 段 F1 は新しい模型を足していない

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const FADE = Math.ceil(C.speed_fade_sec * SR);
const LEAD = Math.ceil(C.start_lead_sec * SR);
const R = Mixer.SPEED_RESULT;

const tick = () => new Promise((resolve) => setImmediate(resolve));

function makeTurns() {
  const q = [];
  const t = {
    yieldTurn() { return new Promise((resolve) => q.push(resolve)); },
    get waiting() { return q.length; },
    async release() { const r = q.shift(); if (r) r(); await tick(); },
  };
  return t;
}
function makeTimers() {
  const t = { list: [], n: 0 };
  t.set = (fn, ms) => { const id = ++t.n; t.list.push({ id, fn, ms }); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  return t;
}

// extra: noFactory・facOpts・frames・onState（onStateChange の中で呼ぶ物）
function mk(extra) {
  const x = extra || {};
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory(x.facOpts);
  const events = []; const notes = []; const states = [];
  const timers = makeTimers(); const turns = makeTurns();
  const opts = {
    onStateChange: (s, r) => { events.push(r); states.push(s + ':' + r); if (x.onState) x.onState(s, r); },
    onSpeedChange: (r, info) => notes.push(r + ':' + info.prep + ':' + info.rate + ':' + info.wanted),
    yieldTurn: turns.yieldTurn, stretchPrep: { chunkSec: 0.5 }, timer: timers,
  };
  if (!x.noFactory) opts.createStretch = x.createStretch || fac.create;
  const mixer = new Mixer(ctx, opts);
  const frames = x.frames || N;
  const e = { ctx, fac, mixer, events, notes, states, timers, turns, T: mixer.transport, frames };
  e.load = (f) => mixer.setSource({ buffer: rampBuffer(f || frames, SR), frames: f || frames, sampleRate: SR });
  e.load();
  events.length = 0; states.length = 0;
  return e;
}

// 用意が終わるまで、区切りを 1 つずつ通す。返り: 用意の結果
async function finish(e, p) {
  const s = { done: false, value: undefined };
  p.then((v) => { s.done = true; s.value = v; });
  for (let i = 0; i < 200 && !s.done; i++) { await tick(); if (e.turns.waiting) await e.turns.release(); }
  assert.equal(s.done, true, '用意が終わった');
  return s.value;
}
// 用意が済んだ混ぜ器（速さは 1 のまま）
async function ready(extra) {
  const e = mk(extra);
  assert.equal(e.mixer.setSpeed(1), R.APPLIED);
  const p = e.mixer.prepareSpeed();
  assert.equal(await finish(e, p), 'ready');
  e.events.length = 0; e.notes.length = 0; e.states.length = 0;
  e.node = e.fac.nodes[0];
  return e;
}

const adv = (e, f) => e.ctx.advanceTo(f);
const posAt = (e, F) => e.T.positionAt(F / SR);
function soundN(e, F) {
  const L = e.ctx.out.L[F];
  if (!(L > 0)) return null;
  return decodeN(L, kOf(e.mixer.getGains()) * e.mixer.getMasterGain());
}
function assertSoundIsPosition(e, f0, f1, label, tol) {
  for (let F = f0; F < f1; F++) {
    const n = soundN(e, F);
    assert.ok(n !== null, label + ': 音が出ている F=' + F);
    assert.ok(Math.abs(n - posAt(e, F)) <= (tol === undefined ? 1 : tol), label + ': 音の位置 = 表示の位置 F=' + F);
  }
}
function assertSilent(e, f0, f1, label) {
  for (let F = f0; F < f1; F++) assert.ok(e.ctx.out.L[F] === 0, label + ': 無音 F=' + F);
}
const lastSched = (e, node) => { const s = (node || e.fac.nodes[0]).calls.schedule; return s[s.length - 1]; };
const boom = () => { throw new Error('boom'); };
// 壊れた時に画面が示していた位置（フレーム。小数は切り捨て）
const pos0 = (e) => Math.floor(e.T.positionAt(e.ctx.currentTime));

// 段 F1: 伸縮が音に関わっている時の故障の、終わりの状態（その場の一時停止）。p0 = 壊れた時に画面が示していた位置。
// 状態 paused・位置 p0・rate 1・wanted 1・prep unavailable・部品なし・鳴っている音源 0・知らせは 1 回ずつ。その後の play は同じ位置から 100% の道（F1-2）
function assertFaultPaused(e, node, p0, label) {
  const m = e.mixer;
  assert.equal(m.state, 'paused', label + ': 一時停止');
  assert.equal(m.positionFrames(), p0, label + ': 位置 = 壊れた時に画面が示していた位置');
  const info = m.speedInfo();
  assert.deepEqual([info.rate, info.wanted, info.prep], [1, 1, 'unavailable'], label + ': rate 1・wanted 1・unavailable');
  assert.equal(m.getSpeed(), 1);
  assert.equal(m.stretchParts(), null, label + ': 部品なし');
  assert.ok(node.disconnected === true, label + ': 部品は外れた');
  assert.equal(e.timers.list.length, 0, label + ': 終わりの見張りは止まった');
  assert.equal(e.events.filter((r) => r === 'speed_failed').length, 1, label + ': speed_failed は 1 回');
  assert.equal(e.notes.filter((n) => n.indexOf('failed:') === 0).length, 1, label + ': onSpeedChange(failed) は 1 回');
  assert.ok(e.states.indexOf('paused:speed_failed') >= 0, label + ': 状態 paused で知らせが出た');
  assert.ok(e.events.lastIndexOf('play') < e.events.indexOf('speed_failed'), label + ': 一時停止の後に play の知らせは出ない');
  const f = e.ctx.frame;
  adv(e, f + 8000);
  assertSilent(e, f, f + 8000, label + ': 全部の音が黙った');
  for (const s of e.ctx.sources) {
    if (s.startFrame === null) continue;
    assert.ok(s.outs.length === 0 || (s.stopFrame !== null && s.stopFrame <= f), label + ': 鳴っている音源が残っていない');
  }
  assert.equal(m.positionFrames(), p0, label + ': 止まったまま');
  // F1-2: 再生を押すと、同じ位置から 100% の道で鳴る
  const calls = node.calls.schedule.length;
  assert.equal(m.play(), true);
  assert.equal(m.state, 'playing');
  assert.equal(e.T.stretch, false, label + ': 100% の道');
  const S = e.T.startFrame;
  adv(e, S + 3000);
  assert.ok(Math.abs(posAt(e, S) - p0) <= 1, label + ': 同じ位置から');
  assertSoundIsPosition(e, S + 5, S + 3000, label + ': 再生は 100% の音');
  assert.equal(node.calls.schedule.length, calls, label + ': 外した部品へは命令しない');
}

// 速さ r で再生を始めて、絞りが上がった後まで進める（用意が済んだ混ぜ器で）。返り: 区間の始め S
function playAt(e, r) {
  assert.equal(e.mixer.setSpeed(r), R.APPLIED);
  e.mixer.play();
  const S = Math.round(lastSched(e, e.node).output * SR);
  adv(e, S + FADE + 3000);
  return S;
}

// ---------------- 速さを選ぶ → 用意を始める → 済んだ所で切り替わる ----------------

test('[S1] 100% で鳴っている最中に速さを選ぶ: pending を返し、用意の間は 100% のまま鳴り続け、済んだ所で選んだ速さへ切り替わる。知らせは preparing → ready → changed', async () => {
  const e = mk();
  e.mixer.play(); adv(e, 2000);
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  let info = e.mixer.speedInfo();
  assert.deepEqual([info.prep, info.rate, info.wanted, info.canRetry], ['preparing', 1, 0.5, false]);
  adv(e, LEAD + 3000);
  assertSoundIsPosition(e, LEAD + 5, LEAD + 3000, '用意の間も 100% の音');
  assert.equal(e.T.stretch, false);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 0.5);
  assert.equal(e.T.stretch, true);
  const node = e.fac.nodes[0];
  assert.equal(lastSched(e, node).rate, 0.5);
  const S = Math.round(lastSched(e, node).output * SR);
  adv(e, S + FADE + 3000);
  assertSoundIsPosition(e, LEAD + 3000, S - FADE - 1, '切り替えの前（100% の音）');
  assertSoundIsPosition(e, S + FADE + 5, S + FADE + 3000, '切り替えの後（伸縮の音）。位置は連続');
  assert.deepEqual(e.notes, ['preparing:preparing:1:0.5', 'ready:ready:1:0.5', 'changed:ready:0.5:0.5']);
  assert.deepEqual(e.events.filter((r) => r.indexOf('speed') === 0), ['speed_ready']);
  info = e.mixer.speedInfo();
  assert.deepEqual([info.prep, info.rate, info.wanted], ['ready', 0.5, 0.5]);
});

test('[S2] 用意の間に何度か選び直したら、済んだ時に切り替わるのは最後に選んだ速さ。部品への予定は 1 つだけ', async () => {
  const e = mk();
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  assert.equal(e.mixer.setSpeed(1.25), R.PENDING);
  assert.equal(e.mixer.getWantedSpeed(), 1.25);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 1.25);
  assert.equal(e.fac.calls.length, 1, '部品は 1 つだけ作る');
  e.mixer.play();
  assert.deepEqual(e.fac.nodes[0].calls.schedule.map((s) => s.rate), [1.25], '予定は最後に選んだ速さの 1 つ');
});

test('[S3] 用意の間に 100% へ戻したら、済んでも切り替えない（用意した物は次に使える）', async () => {
  const e = mk();
  e.mixer.play(); adv(e, LEAD + 1000);   // F4: 再生開始の先読みの間は「途中」。この試験は途中が終わった後に選ぶ
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(e.mixer.setSpeed(1), R.APPLIED);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.T.stretch, false);
  assert.equal(e.fac.nodes[0].calls.schedule.length, 0, '部品は一度も鳴らない');
  assert.deepEqual(e.notes, ['preparing:preparing:1:0.5', 'ready:ready:1:1']);
  // 次は用意が要らず、すぐ切り替わる
  assert.equal(e.mixer.setSpeed(0.75), R.APPLIED);
  assert.equal(e.mixer.getSpeed(), 0.75);
  assert.equal(e.fac.calls.length, 1);
});

test('[S4a] 止まっている間に選んだ速さは、用意が済むと速さだけ替わる（音は出ない）。次の再生から伸縮の道', async () => {
  const e = mk();
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 0.5);
  assert.equal(e.mixer.state, 'stopped');
  assert.equal(e.fac.nodes[0].calls.schedule.length, 0);
  e.mixer.play();
  assert.equal(e.T.stretch, true);
  const S = Math.round(lastSched(e, e.fac.nodes[0]).output * SR);
  adv(e, S + FADE + 2000);
  assertSoundIsPosition(e, S + FADE + 5, S + FADE + 2000, '伸縮の道の音');
});

test('[S4b] 用意の間に 一時停止・シーク・再生 をしても、位置がずれない（済んだ所が一時停止中でも、再生中でも）', async () => {
  const e = mk();
  e.mixer.play(); adv(e, 1500);
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  e.mixer.pause(); adv(e, 3000);
  e.mixer.seek(40000);
  assert.equal(e.mixer.positionFrames(), 40000);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');   // 一時停止の最中に済む
  assert.equal(e.mixer.getSpeed(), 0.5);
  assert.equal(e.mixer.state, 'paused');
  assert.equal(e.mixer.positionFrames(), 40000, '済んでも位置は動かない');
  e.mixer.play();
  const S = Math.round(lastSched(e, e.fac.nodes[0]).output * SR);
  assert.equal(e.fac.nodes[0].calls.schedule.length, 1);
  adv(e, S + FADE + 2000);
  assert.ok(Math.abs(posAt(e, S) - 40000) <= 1, '再開は止めた位置から');
  assertSoundIsPosition(e, S + FADE + 5, S + FADE + 2000, '再開後の音');
});

test('[S4c] 用意の間に再生中のシークをして、そのまま済む: 位置は連続で、音は位置と同じ（100% → 伸縮の切り替えをまたぐ）', async () => {
  const e = mk();
  e.mixer.play(); adv(e, 1500);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  e.mixer.seek(30000);
  adv(e, 1500 + LEAD + 100);   // F4: シークの切り替えの途中に済むと、切り替えは途中が終わるまで待つ（test_mixer_coalesce.cjs）。ここは途中が終わった後に済ませる
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  const S = Math.round(lastSched(e, e.fac.nodes[0]).output * SR);
  adv(e, S + FADE + 3000);
  assertSoundIsPosition(e, 1500 + LEAD + 5, S - FADE - 1, 'シーク後・切り替えの前（100% の音）');
  assertSoundIsPosition(e, S + FADE + 5, S + FADE + 3000, '切り替えの後（伸縮の音）。位置は連続', 1);
});

test('[S4d] 用意の間に曲の終わりが来ても（100% の音源が鳴り切る）、済んだ後は止まったまま・速さだけ替わる', async () => {
  const e = mk({ frames: 6000 });
  e.mixer.play();
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  adv(e, 20000);
  assert.equal(e.mixer.state, 'stopped');
  assert.ok(e.events.indexOf('ended') >= 0);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.state, 'stopped');
  assert.equal(e.mixer.getSpeed(), 0.5);
  assert.equal(e.mixer.positionFrames(), 0);
  assert.equal(e.fac.nodes[0].calls.schedule.length, 0);
});

test('[S4e] 入れ物が無い間: 100% 以外は not_ready で何も始めない。100% は applied', async () => {
  const e = mk();
  e.mixer.clear();
  assert.equal(e.mixer.setSpeed(0.5), R.NOT_READY);
  assert.equal(e.mixer.setSpeed(1), R.APPLIED);
  assert.equal(e.mixer.speedPrepState, 'idle');
  assert.equal(e.fac.calls.length, 0);
});

test('[S4f] 口が無い（部品が読み込まれていない）時: setSpeed は unavailable で 100% のまま。落ちない', async () => {
  const e = mk({ noFactory: true });
  e.mixer.play(); adv(e, 1000);
  assert.equal(e.mixer.setSpeed(0.5), R.UNAVAILABLE);
  assert.equal(e.mixer.getSpeed(), 1);
  const info = e.mixer.speedInfo();
  assert.deepEqual([info.prep, info.canRetry], ['unavailable', false]);
  adv(e, LEAD + 3000);
  assertSoundIsPosition(e, LEAD + 5, LEAD + 3000, '100% の音');
});

// ---------------- 用意の失敗 ----------------

test('[F1] 用意が失敗した: 100% のまま鳴り続け、状態は使えない。speed_failed は 1 回。自動では繰り返さない', async () => {
  const e = mk();
  e.fac.failWith = new Error('wasm');
  e.mixer.play(); adv(e, 1000);
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'failed');
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.getWantedSpeed(), 1, '選んだ速さにならなかったので、選ばれている速さも戻る');
  let info = e.mixer.speedInfo();
  assert.deepEqual([info.prep, info.canRetry], ['unavailable', true]);
  assert.equal(e.mixer.state, 'playing');
  adv(e, LEAD + 4000);
  assertSoundIsPosition(e, LEAD + 5, LEAD + 4000, '失敗しても 100% の音');
  assert.deepEqual(e.events.filter((r) => r.indexOf('speed') === 0), ['speed_failed']);
  assert.deepEqual(e.notes, ['preparing:preparing:1:0.5', 'failed:unavailable:1:1']);
  for (let i = 0; i < 20; i++) await tick();
  assert.equal(e.fac.calls.length, 1, '自動でやり直さない');
});

test('[F2] 失敗の後、つまみをもう一度動かすと 1 回だけやり直す。成功すれば切り替わる。2 回目の失敗の後は、同じ曲の間は試さない。曲を替えると数え直し', async () => {
  const e = mk();
  e.fac.failWith = new Error('x');
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'failed');
  // やり直し 1 回目: 失敗が直っていれば成功
  e.fac.failWith = null;
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  assert.equal(e.mixer.speedPrepState, 'preparing');
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 0.75);
  // 別の曲: 数え直し。失敗 → やり直しも失敗 → 使い切り
  e.load();
  e.fac.failWith = new Error('y');
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'failed');
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'failed');
  const calls = e.fac.calls.length;
  const info = e.mixer.speedInfo();
  assert.deepEqual([info.prep, info.canRetry], ['unavailable', false]);
  assert.equal(e.mixer.setSpeed(0.5), R.UNAVAILABLE);
  assert.equal(e.mixer.setSpeed(1), R.APPLIED);
  assert.equal(e.fac.calls.length, calls, '使い切った後は部品を作らない');
  // 曲を替えると、また試せる
  e.load(); e.fac.failWith = null;
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 0.5);
});

// ---------------- 鳴っている最中の部品の故障 ----------------

// 段 F1 で期待を書き換えた: 前の X1 は「100% → 伸縮の命令が投げたら 100% の道で鳴り続ける」。伸縮が音に関わっている故障は、その場の一時停止にそろえた
test('[X1] 100% → 伸縮の切り替えの命令で部品が投げた: unavailable を返し、その場で一時停止する（位置は画面が示していた位置）。部品は外れる', async () => {
  const e = await ready();
  e.mixer.play(); adv(e, 3000);
  e.node.schedule = boom;
  const p0 = pos0(e);
  assert.equal(e.mixer.setSpeed(0.5), R.UNAVAILABLE);
  assert.equal(e.mixer.speedPrepState, 'failed');
  assert.deepEqual(e.events.filter((r) => r.indexOf('speed') === 0), ['speed_failed']);
  assert.deepEqual(e.notes, ['failed:unavailable:1:1']);
  assertFaultPaused(e, e.node, p0, 'X1');
});

// 段 F1 で期待を書き換えた: 前の X2 は「再生が 100% の道で始まる」。伸縮での再生開始が投げたら、始めた位置で一時停止にそろえた
test('[X2] 止まっていて速さが 0.5 の時、再生で部品が投げた: 再生は始まらず（true）、始めた位置で一時停止・使えない', async () => {
  const e = await ready();
  assert.equal(e.mixer.setSpeed(0.5), R.APPLIED);
  e.mixer.seek(20000);
  e.node.schedule = boom;
  assert.equal(e.mixer.play(), true);
  assert.equal(e.mixer.speedPrepState, 'failed');
  assert.equal(e.mixer.state, 'paused');
  assert.equal(e.mixer.positionFrames(), 20000, '位置は止めた位置のまま');
  assertFaultPaused(e, e.node, 20000, 'X2');
});

test('[X3] 伸縮で鳴っている最中の一時停止で部品が投げた: 止まる・速さは 100%・使えない。止めた後は無音', async () => {
  const e = await ready();
  playAt(e, 0.5);
  e.node.schedule = boom;
  assert.equal(e.mixer.pause(), true);
  assert.equal(e.mixer.state, 'paused');
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.speedPrepState, 'failed');
  const p = e.mixer.positionFrames();
  adv(e, e.ctx.frame + 8000);
  assert.equal(e.mixer.positionFrames(), p, '止まった位置のまま');
  assertSilent(e, e.ctx.frame - 3000, e.ctx.frame, '止めた後');
  assert.deepEqual(e.events.filter((r) => r.indexOf('speed') === 0), ['speed_failed']);
});

test('[X4] 伸縮の道の終わりを見る時（位置を聞く所）に部品が投げた: ended を 1 回・stopped・位置 0・速さは 100%・使えない', async () => {
  const e = await ready();
  playAt(e, 1.5);
  e.node.schedule = boom;
  adv(e, e.T.endFrame() + 2);
  assert.equal(e.mixer.positionFrames(), 0);
  assert.equal(e.mixer.state, 'stopped');
  assert.equal(e.events.filter((r) => r === 'ended').length, 1);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.speedPrepState, 'failed');
  assert.equal(e.mixer.positionFrames(), 0);
  assert.equal(e.events.filter((r) => r === 'ended').length, 1, '2 回目は出ない');
});

// 段 F1 で期待を書き換えた: 前の X5 は「伸縮で鳴っている時の processorerror は 100% の道で鳴り続ける」。その場の一時停止にそろえた
test('[X5] 部品の処理の故障の知らせ（onprocessorerror）: 伸縮で鳴っていればその場で一時停止し、止まっていれば速さが 100% に戻る', async () => {
  const e = await ready();
  playAt(e, 0.5);
  assert.equal(typeof e.node.onprocessorerror, 'function');
  const p0 = pos0(e);
  e.node.onprocessorerror();
  assert.equal(e.mixer.speedPrepState, 'failed');
  e.node.onprocessorerror();   // F1-5: 2 回目の知らせは何もしない（assertFaultPaused が 1 回ずつを確かめる）
  assertFaultPaused(e, e.node, p0, 'X5');
  const s = await ready();
  assert.equal(s.mixer.setSpeed(0.75), R.APPLIED);
  s.node.onprocessorerror();
  assert.equal(s.mixer.getSpeed(), 1);
  assert.equal(s.mixer.state, 'stopped');
  assert.equal(s.mixer.speedPrepState, 'failed');
});

test('[X6] 故障の後も、つまみをもう一度動かすと 1 回だけ用意をやり直せる。知らせの口が投げても故障の後始末は進む', async () => {
  const e = await ready();
  e.mixer.play(); adv(e, LEAD + 2000);   // F4: 再生開始の途中（先読みの間）の setSpeed は待つので、始まった後に選ぶ
  e.mixer.onStateChange = () => { throw new Error('listener'); };
  e.node.schedule = boom;
  assert.equal(e.mixer.setSpeed(0.5), R.UNAVAILABLE);
  assert.equal(e.mixer.getSpeed(), 1);
  e.mixer.onStateChange = null;
  assert.equal(e.mixer.speedInfo().canRetry, true);
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  assert.equal(e.mixer.getSpeed(), 0.5);
  assert.equal(e.fac.nodes.length, 2, '新しい部品を作った');
});

// ---------------- 段 F1: 伸縮の部品が壊れたら、止める ----------------
// 題の頭の G は、段 F1 の状態の表の行（入口）に当たる。

test('[G1] 伸縮で鳴っている最中の processorerror: その場で一時停止（F1-1・F1-5）', async () => {
  const e = await ready();
  playAt(e, 0.5);
  const p0 = pos0(e);
  e.node.onprocessorerror();
  e.node.onprocessorerror();
  e.mixer._speedFault(new Error('別の入口からの 2 回目'));   // 命令が投げた側の入口が続けて来ても、故障の後始末は 1 回（F1-5）
  assertFaultPaused(e, e.node, p0, 'G1');
});

test('[G2] 伸縮 → 伸縮の命令が投げた: unavailable を返し、その場で一時停止（F1-1）', async () => {
  const e = await ready();
  playAt(e, 0.5);
  e.node.schedule = boom;
  const p0 = pos0(e);
  assert.equal(e.mixer.setSpeed(0.75), R.UNAVAILABLE);
  assertFaultPaused(e, e.node, p0, 'G2');
});

test('[G3] 伸縮 → 100% の命令が投げた: unavailable を返し、新しく始めた 100% の音源も含めて黙って一時停止（F1-1）', async () => {
  const e = await ready();
  playAt(e, 0.5);
  e.node.schedule = boom;
  const p0 = pos0(e);
  assert.equal(e.mixer.setSpeed(1), R.UNAVAILABLE);
  assertFaultPaused(e, e.node, p0, 'G3');
});

test('[G4] 伸縮での再生開始が投げた（止まっていて速さ 0.5）: 再生の知らせは出ず、始めた位置で一時停止（F1-1。X2 と同じ。play の知らせが無い事も見る）', async () => {
  const e = await ready();
  assert.equal(e.mixer.setSpeed(0.5), R.APPLIED);
  e.mixer.seek(33333);
  e.node.schedule = boom;
  assert.equal(e.mixer.play(), true);
  assert.equal(e.events.indexOf('play'), -1, 'play の知らせは出ない');
  assertFaultPaused(e, e.node, 33333, 'G4');
});

test('[G5] 伸縮でのシークが投げた: シークの目標の位置で一時停止（F1-1）', async () => {
  const e = await ready();
  playAt(e, 0.5);
  e.node.schedule = boom;
  e.mixer.seek(40000);
  assertFaultPaused(e, e.node, 40000, 'G5');
});

test('[G6] 100% → 伸縮の切り替えの途中のシークが投げた: 古い 100% の音源も止まり、違う位置の音が重ならない。位置はシークの目標（F1-1）', async () => {
  const e = await ready();
  e.mixer.play(); adv(e, 3000);
  assert.equal(e.mixer.setSpeed(0.5), R.APPLIED);   // 切り替えは先の時刻（まだ 100% の音源が鳴っている）
  assert.equal(e.T.stretch, true);
  e.node.schedule = boom;
  e.mixer.seek(40000);
  assertFaultPaused(e, e.node, 40000, 'G6');
});

test('[G7] 伸縮 → 100% の切り替えの途中の processorerror: 切り替えで始めた 100% の音源・古い伸縮の部品の全部が黙り、画面が示していた位置で一時停止（F1-1）', async () => {
  const e = await ready();
  playAt(e, 0.5);
  assert.equal(e.mixer.setSpeed(1), R.APPLIED);   // 100% の音源は先の時刻に始まる（切り替えの途中）
  assert.ok(e.mixer.stretchParts(), '部品はまだ生きている');
  const p0 = pos0(e);
  e.node.onprocessorerror();
  assertFaultPaused(e, e.node, p0, 'G7');
});

test('[G8] 100% → 伸縮の切り替えの途中の processorerror: 古い 100% の音源（止める予定を持つ）も黙る（F1-1）', async () => {
  const e = await ready();
  e.mixer.play(); adv(e, 3000);
  assert.equal(e.mixer.setSpeed(0.5), R.APPLIED);
  const p0 = pos0(e);
  e.node.onprocessorerror();
  assertFaultPaused(e, e.node, p0, 'G8');
});

test('[G9] 伸縮が音に関わっていない時の processorerror（F1-3）: 止まっている・一時停止中は状態と位置が変わらない。速さは 100% に戻る', async () => {
  // 止まっていて速さが 0.75
  const s = await ready();
  assert.equal(s.mixer.setSpeed(0.75), R.APPLIED);
  s.mixer.seek(5000);
  s.node.onprocessorerror();
  assert.equal(s.mixer.state, 'stopped');
  assert.equal(s.mixer.positionFrames(), 5000);
  assert.deepEqual([s.mixer.getSpeed(), s.mixer.getWantedSpeed(), s.mixer.speedInfo().prep], [1, 1, 'unavailable']);
  assert.equal(s.mixer.stretchParts(), null);
  assert.equal(s.events.filter((r) => r === 'speed_failed').length, 1);
  // 伸縮で鳴らした後の一時停止中
  const p = await ready();
  playAt(p, 0.5);
  p.mixer.pause();
  adv(p, p.ctx.frame + 8000);
  const pp = p.mixer.positionFrames();
  assert.equal(p.mixer.state, 'paused');
  p.node.onprocessorerror();
  assert.equal(p.mixer.state, 'paused');
  assert.equal(p.mixer.positionFrames(), pp, '位置は変わらない');
  assert.deepEqual([p.mixer.getSpeed(), p.mixer.speedInfo().prep], [1, 'unavailable']);
  assert.equal(p.events.filter((r) => r === 'speed_failed').length, 1);
});

test('[G10] 100% で鳴っていて切り替えの途中でない時の processorerror（F1-3）: 100% で鳴り続け、位置も音もそのまま。一時停止しない', async () => {
  const e = await ready();
  e.mixer.play(); adv(e, 3000);
  e.node.onprocessorerror();
  assert.equal(e.mixer.state, 'playing');
  assert.deepEqual([e.mixer.getSpeed(), e.mixer.speedInfo().prep], [1, 'unavailable']);
  assert.equal(e.mixer.stretchParts(), null);
  assert.equal(e.events.indexOf('pause'), -1);
  assert.equal(e.events.filter((r) => r === 'speed_failed').length, 1);
  const S = e.T.startFrame;
  adv(e, S + 5000);
  assertSoundIsPosition(e, S + 5, S + 5000, '鳴り続ける 100% の音');
});

// 用意中の processorerror（F1-4）。待つ所ごと（configure・latency・addBuffers の待ち）で、止まった待ちを握ってから部品が壊れた事にする
function holdingCreate(fac, point) {
  const h = { release: null, node: null };
  h.create = async (ctx, o) => {
    const n = await fac.create(ctx, o);
    const orig = n[point].bind(n);
    let held = false;   // 最初の 1 回だけ握る（後の呼びは素通し）
    n[point] = (...a) => {
      if (held) return orig(...a);
      held = true;
      return new Promise((resolve, reject) => { h.release = () => { try { resolve(orig(...a)); } catch (err) { reject(err); } }; });
    };
    h.node = n;
    return n;
  };
  return h;
}

for (const point of ['configure', 'latency', 'addBuffers']) {
  test('[G11:' + point + '] 用意中（' + point + ' の待ち）に今の部品の processorerror: 用意の失敗になる。時間切れを待たず、後から待ちが成功で返っても使えるにならない。100% の再生は続く', async () => {
    const h = holdingCreate(makeStretchFactory(), point);
    const e = mk({ createStretch: h.create });
    e.mixer.play(); adv(e, 3000);
    assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
    const p = e.mixer.prepareSpeed();
    const st = { done: false, value: undefined };
    p.then((v) => { st.done = true; st.value = v; });
    for (let i = 0; i < 60 && !h.release; i++) { await tick(); if (e.turns.waiting) await e.turns.release(); }
    assert.ok(h.release, point + ' の待ちに着いた');
    assert.equal(e.mixer.speedPrepState, 'preparing');
    h.node.onprocessorerror();
    await tick();
    assert.equal(st.done, true, '用意の約束は、時間切れを待たずに終わった');
    assert.equal(st.value, 'failed');
    assert.equal(e.mixer.speedPrepState, 'failed');
    assert.equal(e.mixer.getSpeed(), 1);
    assert.equal(e.mixer.getWantedSpeed(), 1);
    assert.ok(h.node.disconnected === true, '部品は外れた');
    assert.equal(e.mixer.stretchParts(), null);
    // 止まっていた待ちが成功で返っても、使えるにならない
    h.release();
    for (let i = 0; i < 30; i++) { await tick(); if (e.turns.waiting) await e.turns.release(); }
    assert.equal(e.mixer.speedPrepState, 'failed', '成功で返っても ready にならない');
    assert.equal(e.mixer.stretchParts(), null);
    assert.deepEqual(e.events.filter((r) => r.indexOf('speed') === 0), ['speed_failed'], '知らせは 1 回');
    assert.deepEqual(e.notes, ['preparing:preparing:1:0.5', 'failed:unavailable:1:1'], '知らせは 1 回ずつ');
    // 100% の再生には触らない
    assert.equal(e.mixer.state, 'playing');
    assert.equal(e.events.indexOf('pause'), -1);
    const S = e.T.startFrame;
    adv(e, S + 5000);
    assertSoundIsPosition(e, S + 5, S + 5000, '100% の音は続く');
    assert.equal(e.mixer.speedInfo().canRetry, true, '用意の失敗と同じ（つまみをもう一度動かせばやり直せる）');
  });
}

test('[G12] 外した部品・前の曲の部品の知らせは見ない（F1-4）: 用意の失敗の後にやり直した用意が、古い部品の processorerror で壊れない。曲を替えた後の古い部品も同じ', async () => {
  const e = mk();
  e.mixer.play(); adv(e, 1000);
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  for (let i = 0; i < 20 && e.fac.nodes.length < 1; i++) await tick();
  const old = e.fac.nodes[0];
  old.onprocessorerror();                                  // 用意が失敗になる
  assert.equal(e.mixer.speedPrepState, 'failed');
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);         // やり直し
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready');
  const cur = e.fac.nodes[1];
  assert.notEqual(cur, old);
  old.onprocessorerror();                                  // 外した部品の知らせ
  assert.equal(e.mixer.speedPrepState, 'ready', '外した部品の知らせは見ない');
  assert.equal(e.mixer.state, 'playing');
  // 曲を替えた後の、前の曲の部品
  e.load();
  cur.onprocessorerror();
  assert.equal(e.mixer.speedPrepState, 'idle', '前の曲の部品の知らせは見ない');
  assert.equal(e.events.filter((r) => r === 'speed_failed').length, 1, '失敗の知らせは最初の 1 回だけ');
});

// ---------------- 曲を替える・clear ----------------

test('[Z1] 伸縮の道で鳴っている最中に曲を替える: 先に黙らせ（ゲート 0・予定を止める）てから外す。新しい曲は 100%・まだ。古い部品の音は残らない', async () => {
  const e = await ready();
  playAt(e, 0.5);
  const node = e.node; const gate = e.mixer.stretchParts().gate;
  const now = e.ctx.frame;
  e.load();
  assert.equal(e.ctx.gainAt(gate, now), 0, '外す前に、ゲートを今 0 にした');
  assert.equal(lastSched(e, node).active, false, '予定を止めた');
  assert.equal(e.mixer.stretchParts(), null);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.getWantedSpeed(), 1);
  assert.equal(e.mixer.speedPrepState, 'idle');
  assert.equal(e.mixer.state, 'stopped');
  assert.equal(e.timers.list.length, 0, '終わりの見張りは止まった');
  adv(e, now + 5000);
  assertSilent(e, now + 2, now + 5000, '曲を替えた後');
  assert.ok(node.disconnected === true);
  // 新しい曲は、いつもの速さから。速さを選べばまた用意する
  const f0 = e.ctx.frame;
  e.mixer.play(); adv(e, f0 + LEAD + 3000);
  assertSoundIsPosition(e, f0 + LEAD + 5, f0 + LEAD + 3000, '新しい曲は 100% の音');
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
});

test('[Z2] clear（releaseSound も同じ）: 伸縮の道が鳴っていれば黙らせて外す。入れ物が無くなり、速さは 100%・状態は まだ', async () => {
  const e = await ready();
  playAt(e, 1.25);
  const node = e.node; const gate = e.mixer.stretchParts().gate;
  const now = e.ctx.frame;
  e.mixer.clear();
  assert.equal(e.ctx.gainAt(gate, now), 0);
  assert.equal(lastSched(e, node).active, false);
  assert.equal(e.mixer.state, 'empty');
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.speedPrepState, 'idle');
  assert.equal(e.timers.list.length, 0);
  adv(e, now + 4000);
  assertSilent(e, now + 2, now + 4000, 'clear の後');
});

test('[Z3] 用意の途中で曲を替える: 古い用意の結果は捨てられ、新しい曲に付かない（速さも切り替わらない）。新しい曲は選び直せば用意できる', async () => {
  const e = mk();
  e.mixer.play(); adv(e, 1000);
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  await tick(); await e.turns.release();             // 区切りを 1 つ通した所で止める
  e.load();
  assert.equal(e.mixer.getWantedSpeed(), 1);
  assert.equal(e.mixer.speedPrepState, 'idle');
  assert.equal(await finish(e, e.mixer.prepareSpeed()), 'ready', '新しい曲の用意（ここから始めた）');   // prepareSpeed は新しい曲の用意を始める
  assert.equal(e.mixer.getSpeed(), 1, '古い曲の選んだ速さは付かない');
  assert.equal(e.fac.nodes[0].disconnected === true, true, '古い用意の部品は外れた');
  assert.equal(e.fac.nodes[0].calls.schedule.length, 0);
  assert.equal(e.mixer.setSpeed(0.75), R.APPLIED);
  assert.equal(e.mixer.getSpeed(), 0.75);
});

// ---------------- 製品の入口・知らせの再入 ----------------

test('[P1] 部品を作る口を渡さない時の既定: 大域の SignalsmithStretch と AudioWorklet が在れば、それで作る。無ければ使えない（落ちない）', async () => {
  const fac = makeStretchFactory();
  const had = Object.prototype.hasOwnProperty.call(globalThis, 'SignalsmithStretch');
  const saved = globalThis.SignalsmithStretch;
  try {
    delete globalThis.SignalsmithStretch;
    assert.equal(new Mixer(new FakeCtx(SR), {}).speedSupported, false, '部品が読み込まれていない');
    globalThis.SignalsmithStretch = (c, o) => fac.create(c, o);
    const ctx = new FakeCtx(SR);
    const m = new Mixer(ctx, {});
    assert.equal(m.speedSupported, true);
    m.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
    assert.equal(await m.prepareSpeed(), 'ready');
    assert.equal(fac.nodes.length, 1);
    const noWorklet = new FakeCtx(SR); noWorklet.audioWorklet = undefined;
    assert.equal(new Mixer(noWorklet, {}).speedSupported, false, 'AudioWorklet が無い');
    globalThis.SignalsmithStretch = {};
    assert.equal(new Mixer(new FakeCtx(SR), {}).speedSupported, false, '関数でない');
    assert.equal(new Mixer(new FakeCtx(SR), { createStretch: {} }).speedSupported, false, '渡された物が関数でない');
  } finally {
    if (had) globalThis.SignalsmithStretch = saved; else delete globalThis.SignalsmithStretch;
  }
});

test('[P2] 位置を聞いている最中に ended が出ても、知らせの中でもう一度位置を聞いて困らない（ended は 1 回・無限に再入しない）', async () => {
  let e = null; const inner = []; let inside = false;
  e = await ready({ onState: (s, r) => { if (r === 'ended' && e) { inside = true; inner.push(e.mixer.positionFrames()); inner.push(e.mixer.positionSeconds()); inside = false; } } });
  playAt(e, 1.5);
  adv(e, e.T.endFrame() + 2);
  assert.equal(e.mixer.positionFrames(), 0);
  assert.equal(e.events.filter((r) => r === 'ended').length, 1);
  assert.deepEqual(inner, [0, 0]);
  assert.equal(inside, false);
  assert.equal(e.mixer.state, 'stopped');
});
