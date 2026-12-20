// mixer.js の窓なしの試験（M3-B2）。Web Audio の模型（support.cjs）の上で、S1 の操作を当てる。
// 実機の Web Audio での出口の数値は M4 の自己試験が測る。ここは「予定の出し方・位置の計算・接続・音量の値」が決まりどおりかを見る。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Loader, Mixer, cfg, rampBuffer, rampValue, FakeCtx, FakeNode, decodeN, kOf, RIGHT_RATIO } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const SEEK = C.seek_frame;
const LEAD = Math.ceil(Mixer.DEFAULTS.startLeadSec * SR);
const ALL = [1, 1, 1, 1];

function make(extra) {
  const ctx = new FakeCtx(SR);
  const events = [];
  const opts = Object.assign({ onStateChange: (s, r) => events.push([s, r]) }, extra || {});
  const mixer = new Mixer(ctx, opts);
  mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  events.length = 0;
  return { ctx, mixer, events };
}

// 出口の記録を読む。gainsAt(f) = そのフレームでの音量（試験が決めた値）。鳴っているフレームを { f, n } で返す
function runs(ctx, gainsAt) {
  const g = gainsAt || (() => ALL);
  const out = [];
  for (let f = 0; f < ctx.out.L.length; f++) {
    const L = ctx.out.L[f]; const R = ctx.out.R[f];
    if (L === 0 && R === 0) continue;
    assert.equal(R * RIGHT_RATIO, L, '右は左の 32 分の 1（左右が入れ替わっていない） f=' + f);
    out.push({ f, n: decodeN(L, kOf(g(f))) });
  }
  return out;
}
function silentBetween(ctx, from, to) {
  for (let f = from; f < to; f++) if (ctx.out.L[f] !== 0 || ctx.out.R[f] !== 0) return false;
  return true;
}
// 鳴っているフレームの n が、連続して 1 ずつ進む（途切れも戻りも無い）。pauseOk なら、途切れても戻らず飛ばない（n が続く）ことだけ見る
function assertContiguous(seq) {
  for (let i = 1; i < seq.length; i++) {
    assert.equal(seq[i].n, seq[i - 1].n + 1, 'n が 1 ずつ進む: i=' + i + ' f=' + seq[i].f);
  }
}
const startOf = (ctx) => ctx.sources[ctx.sources.length - 1].startFrame;

test('S1-1: 停止から再生。最初に出るサンプルの番号が 0・予定のフレームちょうど・4 本同時・右は左の 1/32', () => {
  const { ctx, mixer } = make();
  ctx.advanceTo(4417); // 区切りに揃っていない時刻
  assert.equal(mixer.play(), true);
  const start = 4417 + LEAD;
  assert.equal(startOf(ctx), start);
  ctx.advanceTo(start + 1000);
  const seq = runs(ctx);
  assert.equal(seq[0].f, start);
  assert.equal(seq[0].n, 0);
  assert.equal(seq.length, 1000);
  assertContiguous(seq);
  assert.equal(mixer.positionFrames(), seq[seq.length - 1].n + 1, '今の位置 = 最後に出たサンプルの番号 + 1');
  assert.equal(mixer.state, 'playing');
});

test('開始の前の間は、位置が始めた位置のまま（0）。予定の時刻を過ぎてから進む', () => {
  const { ctx, mixer } = make();
  mixer.play();
  ctx.advanceTo(LEAD - 1);
  assert.equal(mixer.positionFrames(), 0);
  ctx.advanceTo(LEAD + 10);
  assert.equal(mixer.positionFrames(), 10);
});

test('S1-2: 再生したまま音量を 7 段に替える。段ごとに K が決まりどおり・n は途切れも戻りも無い', () => {
  const { ctx, mixer } = make();
  mixer.play();
  const start = startOf(ctx);
  ctx.advanceTo(start);
  const stages = [ALL, [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1], [0.5, 1, 1, 1], ALL];
  const expectedK = [0.9375, 0.5, 0.25, 0.125, 0.0625, 0.6875, 0.9375];
  const len = Math.floor(N / (stages.length + 1));
  const changeAt = [];
  stages.forEach((s, i) => {
    if (i > 0) { s.forEach((v, p) => mixer.setGain(p, v)); }
    changeAt.push(ctx.frame);
    ctx.advanceTo(ctx.frame + len);
  });
  const gainsAt = (f) => { let k = 0; changeAt.forEach((c, i) => { if (f >= c) k = i; }); return stages[k]; };
  const seq = runs(ctx, gainsAt);
  assert.equal(seq.length, len * stages.length);
  assertContiguous(seq);
  assert.equal(seq[0].n, 0);
  stages.forEach((s, i) => assert.equal(kOf(s), expectedK[i], '段 ' + i + ' の K'));
});

test('S1-3: 一時停止。止めている間の出口はすべて 0・今の位置が変わらず、最後に出たサンプルの番号 + 1', () => {
  const { ctx, mixer, events } = make();
  mixer.play();
  const start = startOf(ctx);
  ctx.advanceTo(start + 3000);
  assert.equal(mixer.pause(), true);
  assert.deepEqual(events.at(-1), ['paused', 'pause']);
  const stopFrame = ctx.sources[0].stopFrame;
  ctx.advanceTo(stopFrame + 4 * LEAD);
  const seq = runs(ctx);
  assert.equal(seq.at(-1).f, stopFrame - 1, '予定の時刻の 1 つ前のフレームまで鳴る');
  assertContiguous(seq);
  assert.equal(mixer.positionFrames(), seq.at(-1).n + 1);
  assert.ok(silentBetween(ctx, stopFrame, ctx.frame));
  const pos = mixer.positionFrames();
  ctx.advanceTo(ctx.frame + 777);
  assert.equal(mixer.positionFrames(), pos, '止めている間は変わらない');
});

test('S1-4: 再開。最初に出るサンプルの番号が一時停止の位置と同じ。5 回繰り返しても番号が 1 ずつ続く（ずれが溜まらない）', () => {
  const { ctx, mixer } = make();
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 1500);
  for (let i = 0; i < 5; i++) {
    mixer.pause();
    const pos = mixer.positionFrames();
    ctx.advanceTo(ctx.frame + 3 * LEAD + 13 * i); // 止めている時間は毎回違う（端数込み）
    assert.equal(mixer.positionFrames(), pos);
    assert.equal(mixer.play(), true);
    const s = startOf(ctx);
    ctx.advanceTo(s + 1);
    assert.equal(ctx.out.L.at(-1) > 0, true);
    assert.equal(decodeN(ctx.out.L.at(-1), kOf(ALL)), pos, '再開の最初の番号 = 止めたときの位置');
    ctx.advanceTo(s + 1200 + 7 * i);
  }
  assertContiguous(runs(ctx)); // 全部の鳴った区間を通して、n が 1 ずつ（途切れた所で飛ばない・戻らない）
});

test('S1-5: 再生したままシーク。切り替わりのフレームで最初に出る番号が狙った番号・隙間も二重も無い', () => {
  const { ctx, mixer } = make();
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 500);
  const targets = [SEEK, 1, Math.floor(N / 2)];
  const switches = [];
  for (const t of targets) {
    ctx.advanceTo(ctx.frame + 313);
    mixer.seek(t);
    const sw = startOf(ctx);
    switches.push({ t, sw });
    assert.equal(mixer.positionFrames(), t, '切り替わる前でも、位置は狙った番号');
    ctx.advanceTo(sw + 700);
    assert.equal(mixer.positionFrames(), t + 700);
  }
  const seq = runs(ctx);
  // 隙間・二重が無い: 鳴っているフレームは連続し、1 フレームに 1 つの番号だけ（二重なら K が合わず n が読めない値になる）
  for (let i = 1; i < seq.length; i++) assert.equal(seq[i].f, seq[i - 1].f + 1, '鳴るフレームが途切れない');
  for (const { t, sw } of switches) {
    const at = seq.find((s) => s.f === sw);
    assert.equal(at.n, t);
    const before = seq.find((s) => s.f === sw - 1);
    assert.equal(before.n, seq.find((s) => s.f === sw - 2).n + 1, '切り替わりの直前は古い音源が続いている');
  }
});

test('S1-6: 一時停止したままシーク。出口は 0・位置が狙った番号。再生すると狙った番号から', () => {
  const { ctx, mixer } = make();
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 400);
  mixer.pause();
  ctx.advanceTo(ctx.frame + 3 * LEAD);
  for (const t of [1, Math.floor(N / 7), Math.floor(N * 0.7)]) {
    const from = ctx.frame;
    mixer.seek(t);
    assert.equal(mixer.state, 'paused');
    assert.equal(mixer.positionFrames(), t);
    ctx.advanceTo(ctx.frame + 2 * LEAD);
    assert.ok(silentBetween(ctx, from, ctx.frame), 'シークの後・再生の前は出口が 0');
    mixer.play();
    const s = startOf(ctx);
    ctx.advanceTo(s + 1);
    assert.equal(decodeN(ctx.out.L.at(-1), kOf(ALL)), t);
    ctx.advanceTo(s + 300);
    mixer.pause();
    ctx.advanceTo(ctx.frame + 3 * LEAD);
  }
});

test('停止中のシーク: 位置だけ替わり、状態は stopped のまま。再生は狙った番号から', () => {
  const { ctx, mixer } = make();
  mixer.seek(SEEK);
  assert.equal(mixer.state, 'stopped');
  assert.equal(mixer.positionFrames(), SEEK);
  ctx.advanceTo(3 * LEAD);
  assert.equal(mixer.positionFrames(), SEEK);
  assert.ok(silentBetween(ctx, 0, ctx.frame));
  mixer.play();
  const s = startOf(ctx);
  ctx.advanceTo(s + 1);
  assert.equal(decodeN(ctx.out.L.at(-1), kOf(ALL)), SEEK);
});

test('シークの範囲: 負は 0・終わりを超えたら最後のサンプル・数でない値は TypeError', () => {
  const { mixer } = make();
  mixer.seek(-5); assert.equal(mixer.positionFrames(), 0);
  mixer.seek(N + 1000); assert.equal(mixer.positionFrames(), N - 1);
  mixer.seek(12.9); assert.equal(mixer.positionFrames(), 12);
  for (const bad of [NaN, Infinity, '5', null, undefined]) assert.throws(() => mixer.seek(bad), TypeError);
});

test('S1-7: 終わりまで再生。最後に出る番号が N-1・その後は出口が 0・位置 0・stopped・ended の知らせが 1 回', () => {
  const { ctx, mixer, events } = make();
  const E = Math.floor(N / 10);
  mixer.seek(N - E);
  mixer.play();
  const s = startOf(ctx);
  ctx.advanceTo(s + E - 1);
  assert.equal(mixer.state, 'playing');
  assert.ok(mixer.positionFrames() <= N);
  ctx.advanceTo(s + E + 3 * LEAD);
  const seq = runs(ctx);
  assert.equal(seq.at(-1).n, N - 1);
  assert.equal(seq.at(-1).f, s + E - 1);
  assert.ok(silentBetween(ctx, s + E, ctx.frame));
  assert.equal(mixer.state, 'stopped');
  assert.equal(mixer.positionFrames(), 0);
  assert.equal(events.filter((e) => e[1] === 'ended').length, 1);
  assert.deepEqual(events.at(-1), ['stopped', 'ended']);
  // もう一度再生すると、先頭から
  mixer.play();
  const s2 = startOf(ctx);
  ctx.advanceTo(s2 + 1);
  assert.equal(decodeN(ctx.out.L.at(-1), kOf(ALL)), 0);
});

test('終わりの直前の一時停止: 止める時刻の前に鳴り切るなら、終わりとして扱う（stopped・位置 0・ended は 1 回）', () => {
  const { ctx, mixer, events } = make();
  mixer.seek(N - 1);
  mixer.play();
  const s = startOf(ctx);
  ctx.advanceTo(s);
  assert.equal(mixer.pause(), true);
  assert.equal(mixer.state, 'stopped');
  assert.equal(mixer.positionFrames(), 0);
  ctx.advanceTo(s + 5 * LEAD);
  assert.equal(events.filter((e) => e[1] === 'ended').length, 1);
  assert.equal(events.filter((e) => e[1] === 'pause').length, 0);
});

test('止めた・替えた音源の「終わり」の知らせは、状態を替えない（一時停止して再開しても ended が出ない）', () => {
  const { ctx, mixer, events } = make();
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 100);
  mixer.pause();
  ctx.advanceTo(ctx.frame + 3 * LEAD); // 止めた音源の onended が呼ばれる
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 100);
  mixer.seek(SEEK);
  ctx.advanceTo(ctx.frame + 3 * LEAD); // 古い音源の onended
  assert.equal(events.filter((e) => e[1] === 'ended').length, 0);
  assert.equal(mixer.state, 'playing');
});

test('読み込み直し（setSource）: 鳴っていたら止まり、stopped・位置 0。音量は引き継ぐ。新しい中身が先頭から鳴る', () => {
  const { ctx, mixer } = make();
  mixer.setGain('vocals', 0);
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 500);
  const second = rampBuffer(N, SR);
  second.data[0].fill(0); second.data[1].fill(0); // 目印: 新しい入れ物はボーカルが無音
  mixer.setSource({ buffer: second, frames: N, sampleRate: SR });
  assert.equal(mixer.state, 'stopped');
  assert.equal(mixer.positionFrames(), 0);
  const stopFrame = ctx.frame;
  ctx.advanceTo(ctx.frame + 3 * LEAD);
  assert.ok(silentBetween(ctx, stopFrame, ctx.frame), '古い音源は今すぐ止まる');
  assert.deepEqual(mixer.getGains(), [0, 1, 1, 1]);
  mixer.play();
  const s = startOf(ctx);
  ctx.advanceTo(s + 1);
  assert.equal(decodeN(ctx.out.L.at(-1), kOf([0, 1, 1, 1])), 0);
});

test('setSource の失敗: サンプルレートが違う・8 チャンネルでない・buffer が無い。失敗しても状態は変わらない', () => {
  const { ctx, mixer } = make();
  mixer.seek(SEEK);
  assert.throws(() => mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR + 1 }),
                (e) => e instanceof Mixer.MixerError && e.code === 'rate_mismatch');
  const six = rampBuffer(N, SR); six.numberOfChannels = 6;
  assert.throws(() => mixer.setSource({ buffer: six, frames: N, sampleRate: SR }),
                (e) => e instanceof Mixer.MixerError && e.code === 'bad_channels');
  assert.throws(() => mixer.setSource({}), TypeError);
  assert.throws(() => mixer.setSource(null), TypeError);
  assert.equal(mixer.state, 'stopped');
  assert.equal(mixer.positionFrames(), SEEK);
  void ctx;
});

test('入れ物が無い状態（読み込む前・読み込み中）: play と seek は MixerError(no_source)・pause と stop は false・音量は覚える', () => {
  const ctx = new FakeCtx(SR);
  const mixer = new Mixer(ctx);
  assert.equal(mixer.state, 'empty');
  assert.throws(() => mixer.play(), (e) => e instanceof Mixer.MixerError && e.code === 'no_source');
  assert.throws(() => mixer.seek(1), (e) => e instanceof Mixer.MixerError && e.code === 'no_source');
  assert.equal(mixer.pause(), false);
  assert.equal(mixer.stop(), false);
  assert.equal(mixer.positionFrames(), 0);
  mixer.setGain('bass', 0.25);
  assert.deepEqual(mixer.getGains(), [1, 1, 0.25, 1]);
  assert.equal(ctx.sources.length, 0, '何も鳴らす部品を作らない');
});

test('clear: 鳴っていても止まり empty へ。音は残らない', () => {
  const { ctx, mixer, events } = make();
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 300);
  mixer.clear();
  assert.equal(mixer.state, 'empty');
  assert.deepEqual(events.at(-1), ['empty', 'clear']);
  const f = ctx.frame;
  ctx.advanceTo(f + 3 * LEAD);
  assert.ok(silentBetween(ctx, f, ctx.frame));
  assert.equal(mixer.positionFrames(), 0);
});

test('音量: 名前でも番号でも替えられ、範囲外は [0, 1] に収め、数でない値は TypeError・パートが不正なら RangeError', () => {
  const { ctx, mixer } = make();
  mixer.setGain('vocals', 0.5); mixer.setGain(1, 0); mixer.setGain('bass', 1.5); mixer.setGain(3, -2);
  assert.deepEqual(mixer.getGains(), [0.5, 0, 1, 0]);
  assert.deepEqual(ctx.gainNodes.slice(0, 4).map((g) => g.gain.value), [0.5, 0, 1, 0], '4 パートの部品（5 つ目は全体の音量の部品）');
  for (const bad of [NaN, Infinity, '1', null, undefined]) assert.throws(() => mixer.setGain(0, bad), TypeError);
  for (const bad of ['piano', 4, -1, 1.5, undefined]) assert.throws(() => mixer.setGain(bad, 1), RangeError);
  assert.deepEqual(mixer.getGains(), [0.5, 0, 1, 0], '失敗した呼び出しは値を替えない');
});

test('つなぎ方: パート p の左右はバッファのチャンネル 2p・2p+1・パートごとの音量だけで出口へ。1 本だけ 1 にすると K = 2^-(p+1)', () => {
  for (let p = 0; p < 4; p++) {
    const { ctx, mixer } = make();
    const g = [0, 0, 0, 0]; g[p] = 1;
    g.forEach((v, i) => mixer.setGain(i, v));
    mixer.play();
    const s = startOf(ctx);
    ctx.advanceTo(s + 3);
    const seq = runs(ctx, () => g);
    assert.deepEqual(seq.map((x) => x.n), [0, 1, 2]);
    assert.equal(ctx.out.L[s], Math.pow(2, -(p + 1)) / 1048576);
  }
});

test('出口の部品を差し替えられる: destination を渡すと、全体の音量の部品（4 本の音量の部品の先）がそこへつながる（ctx.destination へはつながらない）', () => {
  // M7-fix-r3: 4 本の音量の部品は全体の音量の部品だけへつながり、出口へつながるのは全体の音量の部品だけ（直した行。前は 4 本が直に出口へ）
  const dest = new FakeNode('capture');
  const { ctx, mixer } = make({ destination: dest });
  const master = ctx.gainNodes[4];
  for (const g of ctx.gainNodes.slice(0, 4)) assert.deepEqual(g.outs.map((o) => o.dest), [master]);
  assert.deepEqual(master.outs.map((o) => o.dest), [dest]);
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 10);
  assert.equal(runs(ctx).length, 10);
  const def = new FakeCtx(SR);
  new Mixer(def);
  assert.equal(def.gainNodes.length, 5);
  assert.deepEqual(def.gainNodes[4].outs.map((o) => o.dest), [def.destination]);
});

test('文脈が止まっていたら再生の時に resume を要求する（待たない）。動いていれば呼ばない', () => {
  const { ctx, mixer } = make();
  mixer.play();
  assert.equal(ctx.resumeCalls, 0);
  const b = make();
  b.ctx.state = 'suspended';
  b.mixer.play();
  assert.equal(b.ctx.resumeCalls, 1);
  assert.equal(b.mixer.state, 'playing');
});

test('開始の予定は整数フレームの秒（f / sampleRate）。何度やっても四捨五入で元のフレームに戻る', () => {
  const t = new Mixer.Transport(SR, Mixer.DEFAULTS.startLeadSec);
  t.load(N);
  for (let now = 0; now < 20000; now += 37) {
    t.pos = 0; t.state = 'stopped';
    const plan = t.play(now / SR);
    assert.equal(Math.round(plan.whenSec * SR), now + LEAD);
    assert.ok(Math.abs(plan.whenSec * SR - (now + LEAD)) < 1e-6);
  }
});

test('Transport: 二重の play は null・playing でない pause は null・位置は終わりを超えない', () => {
  const t = new Mixer.Transport(SR, Mixer.DEFAULTS.startLeadSec);
  t.load(N);
  assert.equal(t.pause(0), null);
  assert.ok(t.play(0));
  assert.equal(t.play(1), null);
  assert.equal(t.positionAt(1000 * N / SR), N);
  assert.throws(() => new Mixer.Transport(0, 0.05), RangeError);
  assert.throws(() => new Mixer.Transport(SR, -1), RangeError);
});

test('部品の定義: PARTS は loader.js と同じ・既定の先読みは正の数・音量の範囲は 0〜1', () => {
  assert.deepEqual(Mixer.PARTS, Loader.PARTS);
  assert.ok(Mixer.DEFAULTS.startLeadSec > 0);
  assert.equal(Mixer.GAIN_MIN, 0);
  assert.equal(Mixer.GAIN_MAX, 1);
});

// ---- 操作 × 状態の表（報告の表と同じ）----
// 各セルで、結果（戻り値か投げる物）・状態・位置・出口の鳴り方を決まりどおりに確かめる
const BUILD = {
  empty() { const ctx = new FakeCtx(SR); const events = []; const mixer = new Mixer(ctx, { onStateChange: (s, r) => events.push([s, r]) }); return { ctx, mixer, events }; },
  stopped() { const m = make(); m.mixer.seek(SEEK); return m; },
  playing() { const m = make(); m.mixer.seek(SEEK); m.mixer.play(); m.ctx.advanceTo(startOf(m.ctx) + 300); return m; },
  paused() { const m = BUILD.playing(); m.mixer.pause(); m.ctx.advanceTo(m.ctx.frame + 3 * LEAD); return m; },
  ended() {
    const m = make(); const E = 2000; m.mixer.seek(N - E); m.mixer.play();
    m.ctx.advanceTo(startOf(m.ctx) + E + 10); return m;
  },
};
const T = Math.floor(N / 3); // 操作の seek の行き先
const OPS = {
  play: (m) => m.mixer.play(),
  pause: (m) => m.mixer.pause(),
  stop: (m) => m.mixer.stop(),
  seek: (m) => m.mixer.seek(T),
  setGain: (m) => m.mixer.setGain('drums', 0.5),
  setSource: (m) => m.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR }),
  clear: (m) => m.mixer.clear(),
};
// 期待: { r: 戻り値（'throws:code' なら MixerError(code)）, state, pos: 数 | 'same' | 'play-from-same' | 'T', audible: 真偽 }
const E_ = (r, state, pos, audible) => ({ r, state, pos, audible });
const TABLE = {
  empty: {
    play: E_('throws:no_source', 'empty', 0, false), pause: E_(false, 'empty', 0, false), stop: E_(false, 'empty', 0, false),
    seek: E_('throws:no_source', 'empty', 0, false), setGain: E_(undefined, 'empty', 0, false),
    setSource: E_(undefined, 'stopped', 0, false), clear: E_(undefined, 'empty', 0, false),
  },
  stopped: {
    play: E_(true, 'playing', 'play-from-same', true), pause: E_(false, 'stopped', 'same', false), stop: E_(true, 'stopped', 0, false),
    seek: E_(undefined, 'stopped', 'T', false), setGain: E_(undefined, 'stopped', 'same', false),
    setSource: E_(undefined, 'stopped', 0, false), clear: E_(undefined, 'empty', 0, false),
  },
  playing: {
    play: E_(false, 'playing', 'continues', true), pause: E_(true, 'paused', 'frozen', false), stop: E_(true, 'stopped', 0, false),
    seek: E_(undefined, 'playing', 'T-from-switch', true), setGain: E_(undefined, 'playing', 'continues', true),
    setSource: E_(undefined, 'stopped', 0, false), clear: E_(undefined, 'empty', 0, false),
  },
  paused: {
    play: E_(true, 'playing', 'play-from-same', true), pause: E_(false, 'paused', 'same', false), stop: E_(true, 'stopped', 0, false),
    seek: E_(undefined, 'paused', 'T', false), setGain: E_(undefined, 'paused', 'same', false),
    setSource: E_(undefined, 'stopped', 0, false), clear: E_(undefined, 'empty', 0, false),
  },
  ended: {
    play: E_(true, 'playing', 'play-from-same', true), pause: E_(false, 'stopped', 'same', false), stop: E_(true, 'stopped', 0, false),
    seek: E_(undefined, 'stopped', 'T', false), setGain: E_(undefined, 'stopped', 'same', false),
    setSource: E_(undefined, 'stopped', 0, false), clear: E_(undefined, 'empty', 0, false),
  },
};

for (const st of Object.keys(TABLE)) {
  for (const op of Object.keys(OPS)) {
    test('表 [' + st + ' × ' + op + ']', () => {
      const exp = TABLE[st][op];
      const m = BUILD[st]();
      assert.equal(m.mixer.state, st === 'ended' ? 'stopped' : st, '組み立てた状態');
      if (st === 'ended') assert.equal(m.mixer.positionFrames(), 0);
      const posBefore = m.mixer.positionFrames();
      const t0 = m.ctx.frame;
      let r; let thrown = null;
      try { r = OPS[op](m); } catch (e) { thrown = e; }
      if (typeof exp.r === 'string') {
        assert.ok(thrown instanceof Mixer.MixerError && thrown.code === exp.r.split(':')[1], '投げる ' + exp.r);
      } else {
        assert.equal(thrown, null, '投げない');
        assert.equal(r, exp.r);
      }
      assert.equal(m.mixer.state, exp.state);
      const sw = m.ctx.sources.length ? m.ctx.sources[m.ctx.sources.length - 1].startFrame : null;
      const p = exp.pos;
      if (p === 'same') assert.equal(m.mixer.positionFrames(), posBefore);
      else if (p === 'T') assert.equal(m.mixer.positionFrames(), T);
      else if (typeof p === 'number') assert.equal(m.mixer.positionFrames(), p);
      else if (p === 'play-from-same') assert.equal(m.mixer.positionFrames(), posBefore);
      else if (p === 'T-from-switch') assert.equal(m.mixer.positionFrames(), T);
      // 時間を進めて、出口の鳴り方と位置の進み方を見る
      const settle = t0 + LEAD + 2; // 予定の停止・切り替えはこの時刻までに済む
      m.ctx.advanceTo(settle + 400);
      if (p === 'frozen') {
        const frozen = m.mixer.positionFrames();
        const lastN = decodeN(m.ctx.out.L[t0 + LEAD - 1], kOf(ALL));
        assert.equal(frozen, lastN + 1, '止まった位置 = 最後に出たサンプルの番号 + 1');
      }
      assert.equal(!silentBetween(m.ctx, settle, settle + 400), exp.audible, '出口が鳴っているか');
      if (exp.audible) {
        if (p === 'play-from-same' || p === 'T-from-switch' || p === 'continues') {
          const f = settle + 399;
          const n = decodeN(m.ctx.out.L[f], kOf(op === 'setGain' ? [1, 0.5, 1, 1] : ALL));
          const base = p === 'T-from-switch' ? T : (p === 'play-from-same' ? posBefore : null);
          if (base !== null) assert.equal(n, base + (f - sw), '始めた位置から 1 ずつ進んでいる');
          assert.equal(m.mixer.positionFrames(), n + 1);
        }
      } else {
        const after = m.mixer.positionFrames();
        m.ctx.advanceTo(m.ctx.frame + 500);
        assert.equal(m.mixer.positionFrames(), after, '止まっている間は位置が動かない');
      }
    });
  }
}

// ---------- M7-fix-r2: 全体の音量 ----------
// 出口の記録から、サンプルの番号 n を読み、連続して 1 ずつ進むかを見る。K = パートの音量の和 × 全体の音量
function nsOf(ctx, from, to, K) {
  const ns = [];
  for (let f = from; f < to; f++) { if (ctx.out.L[f] !== 0) ns.push(decodeN(ctx.out.L[f], K)); }
  return ns;
}

test('M7-fix-r2 11: 全体の音量は 4 パートの音量の後に掛かる。出口の値が（パートの K × 全体の音量）になる（0・1・1.5・2）', () => {
  const { ctx, mixer } = make();
  const g = [1, 0.5, 0, 0.25];
  g.forEach((v, p) => mixer.setGain(p, v));
  mixer.play();
  ctx.advanceTo(startOf(ctx));
  let n0 = 0;
  for (const m of [1, 1.5, 2, 0, 1]) {
    mixer.setMasterGain(m);
    assert.equal(mixer.getMasterGain(), m);
    const from = ctx.frame;
    ctx.advanceTo(from + 20);
    if (m === 0) { assert.ok(silentBetween(ctx, from, from + 20), '0% は無音'); n0 += 20; continue; }
    const ns = nsOf(ctx, from, from + 20, kOf(g) * m);
    assert.equal(ns.length, 20, 'm=' + m);
    assert.equal(ns[0], n0, 'm=' + m + ' の最初の n（出口の値が K × m で読める）');
    n0 += 20;
  }
  assert.deepEqual(mixer.getGains(), g, 'パートの音量は変わらない');
  assert.equal(ctx.gainNodes.length, 5, '4 パート + 全体の音量');
  assert.equal(ctx.gainNodes[4].gain.value, 1, '最後に 100% へ戻した値');
});

test('M7-fix-r2 11: 全体の音量の範囲外は [0, 2]・数でない値は TypeError で値を替えない。部品の値も 0・1・1.5・2 のとおり', () => {
  const { ctx, mixer } = make();
  for (const m of [0, 1.5, 2]) { mixer.setMasterGain(m); assert.equal(ctx.gainNodes[4].gain.value, m); }
  mixer.setMasterGain(5); assert.equal(mixer.getMasterGain(), 2); assert.equal(ctx.gainNodes[4].gain.value, 2);
  mixer.setMasterGain(-3); assert.equal(mixer.getMasterGain(), 0); assert.equal(ctx.gainNodes[4].gain.value, 0);
  for (const bad of [NaN, Infinity, '1', null, undefined]) assert.throws(() => mixer.setMasterGain(bad), TypeError);
  assert.equal(mixer.getMasterGain(), 0);
  assert.equal(Mixer.MASTER_MIN, 0); assert.equal(Mixer.MASTER_MAX, 2); assert.equal(Mixer.MASTER_UNITY, 1);
});

// ---------- M7-fix-r3: 全体の音量の部品は、はじめから挟む（配線は作った時に決まり、あとで替えない）----------
// 相対 1e-12 で比べる（掛け算の順で最後の桁がずれうる）。期待値が 0 のときは、ちょうど 0 でなければ落ちる
function near(actual, expected, label) {
  assert.ok(Math.abs(actual - expected) <= 1e-12 * Math.abs(expected), label + ': 出口 ' + actual + ' / 期待 ' + expected);
}
// 全部品の出先の記録（部品の番号か種類で書く）。配線が変わったかを比べる
function wiringOf(ctx) {
  const name = (d) => (ctx.gainNodes.indexOf(d) >= 0 ? 'g' + ctx.gainNodes.indexOf(d) : d.kind);
  return ctx.gainNodes.map((g) => g.outs.map((o) => name(o.dest) + ':' + o.output + ':' + o.input).join(',')).join('|');
}

test('M7-fix-r3 15: 作った直後から、4 本の音量の部品は全体の音量の部品だけへ・全体の音量の部品（値 1）は出口だけへ。出口へ届く経路は各パート 1 本', () => {
  const dest = new FakeNode('capture');
  const { ctx } = make({ destination: dest });
  assert.equal(ctx.gainNodes.length, 5, '4 パート + 全体の音量');
  const master = ctx.gainNodes[4];
  assert.equal(master.gain.value, 1, '作った直後は 100%');
  assert.deepEqual(master.outs.map((o) => o.dest), [dest]);
  for (const g of ctx.gainNodes.slice(0, 4)) {
    assert.deepEqual(g.outs.map((o) => o.dest), [master]);
    const paths = ctx.pathsToOut(g);
    assert.equal(paths.length, 1, '出口へ届く経路は 1 本');
    assert.deepEqual(paths[0], [g, master, dest]);
  }
  assert.equal(ctx.pathsToOut(master).length, 1);
});

test('M7-fix-r3 15: setMasterGain は値を替えるだけで、配線を替えない（どの値・何回・再生中でも、作った直後と同じ。部品の切断も起きない）', () => {
  const dest = new FakeNode('capture');
  const { ctx, mixer } = make({ destination: dest });
  const before = wiringOf(ctx);
  const master = ctx.gainNodes[4];
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 10);
  for (const m of [1.5, 2, 0, 0.5, 1, 1, 5, -3, 1]) {
    mixer.setMasterGain(m);
    assert.equal(wiringOf(ctx), before, 'm=' + m + ' で配線が替わった');
    assert.equal(ctx.gainNodes.length, 5, 'm=' + m + ' で部品が増えた');
    assert.equal(ctx.gainNodes[4], master);
    for (const g of ctx.gainNodes) assert.ok(!g.disconnected, 'm=' + m + ' で切断が起きた');
    assert.equal(ctx.pathsToOut(ctx.gainNodes[0]).length, 1);
  }
  assert.equal(master.gain.value, 1, '最後に 100% へ戻した値（配線は作った直後と同じ）');
  assert.equal(mixer.getMasterGain(), 1);
});

test('M7-fix-r3 17: 全体の音量 0・0.5・1・1.5・2 × 4 パート × 左右で、出口の値 = パートの音量 × 全体の音量 × 元の値（再生の前に設定）', () => {
  for (const m of [0, 0.5, 1, 1.5, 2]) {
    for (let p = 0; p < 4; p++) {
      const { ctx, mixer } = make();
      const gp = 0.5;
      for (let q = 0; q < 4; q++) mixer.setGain(q, q === p ? gp : 0);
      mixer.setMasterGain(m);
      mixer.play();
      const s = startOf(ctx);
      ctx.advanceTo(s + 3);
      for (let n = 0; n < 3; n++) {
        const raw = rampValue(n, p);
        near(ctx.out.L[s + n], gp * m * raw, 'm=' + m + ' p=' + p + ' n=' + n + ' 左');
        near(ctx.out.R[s + n], gp * m * raw / RIGHT_RATIO, 'm=' + m + ' p=' + p + ' n=' + n + ' 右');
      }
    }
  }
});

test('M7-fix-r3 17: 4 パートがそれぞれ違う音量のとき、再生中に最初に動かした直後のフレームから、左右の出口の値が期待値と合う（0・0.5・1・1.5・2 と 100% へ戻す）', () => {
  const g = [1, 0.5, 0.25, 0.75];
  const { ctx, mixer } = make();
  g.forEach((v, p) => mixer.setGain(p, v));
  mixer.play();
  const s = startOf(ctx);
  ctx.advanceTo(s);
  let f = s;
  for (const m of [1.5, 0.5, 2, 0, 1]) {   // 最初の操作（1.5）の直後から全フレームを見る
    mixer.setMasterGain(m);
    ctx.advanceTo(f + 4);
    for (; f < ctx.frame; f++) {
      const n = f - s;
      let L = 0; let R = 0;
      for (let p = 0; p < 4; p++) { L += g[p] * m * rampValue(n, p); R += g[p] * m * rampValue(n, p) / RIGHT_RATIO; }
      near(ctx.out.L[f], L, 'm=' + m + ' f=' + f + ' 左');
      near(ctx.out.R[f], R, 'm=' + m + ' f=' + f + ' 右');
    }
  }
  assert.deepEqual(mixer.getGains(), g, 'パートの音量は変わらない');
});

test('M7-fix-r3 16 模型: 出口の計算は、出口へ届く経路を全部足す。別の経路を足すとその分だけ増える（パートを出口へ直につなぎ足す・全体の部品から値 1 の部品を通る別の経路を足すと 2 倍）', () => {
  const play = (setup) => {
    const { ctx, mixer } = make();
    mixer.setGain(0, 1); mixer.setGain(1, 0); mixer.setGain(2, 0); mixer.setGain(3, 0);
    mixer.setMasterGain(1.5);
    if (setup) setup(ctx);
    mixer.play();
    const s = startOf(ctx);
    ctx.advanceTo(s + 2);
    return { L: ctx.out.L[s + 1], R: ctx.out.R[s + 1], raw: rampValue(1, 0) };
  };
  const base = play();
  near(base.L, 1.5 * base.raw, '正しい配線');
  const direct = play((ctx) => ctx.gainNodes[0].connect(ctx.destination));       // パートの音量の部品が、出口へも直に
  near(direct.L, (1.5 + 1) * direct.raw, '出口へ直に足した（1.5 + 1 倍）');
  near(direct.R, (1.5 + 1) * direct.raw / RIGHT_RATIO, '右も同じ');
  // 同じ倍率の別の経路 2 本: 全体の部品（1.5）が、出口へ直と、値 1 の部品を通る道の 2 本。倍率が等しいので出口は 2 倍
  const twoPaths = play((ctx) => { const u = ctx.createGain(); ctx.gainNodes[4].connect(u); u.connect(ctx.destination); });
  near(twoPaths.L, 2 * 1.5 * twoPaths.raw, '同じ倍率の別の経路 2 本（2 倍）');
  near(twoPaths.R, 2 * 1.5 * twoPaths.raw / RIGHT_RATIO, '右も 2 倍');
});

test('M7-fix-r4 23 模型: 同じ出どころ・相手・番号の connect を繰り返しても 1 本のまま（出口は 1 倍）。番号か相手が違えば別の接続', () => {
  const play = (setup) => {
    const { ctx, mixer } = make();
    mixer.setGain(0, 1); mixer.setGain(1, 0); mixer.setGain(2, 0); mixer.setGain(3, 0);
    mixer.setMasterGain(1.5);
    if (setup) setup(ctx);
    mixer.play();
    const s = startOf(ctx);
    ctx.advanceTo(s + 2);
    return { ctx, L: ctx.out.L[s + 1], R: ctx.out.R[s + 1], raw: rampValue(1, 0) };
  };
  const base = play();
  const repeated = play((ctx) => { ctx.gainNodes[4].connect(ctx.destination); ctx.gainNodes[4].connect(ctx.destination, 0, 0); ctx.gainNodes[0].connect(ctx.gainNodes[4]); });
  near(repeated.L, base.L, '同じ接続の繰り返し（出口へ 2 回・番号を明示した繰り返し・パート → 全体の繰り返し）は 1 本のまま');
  near(repeated.R, base.R, '右も同じ');
  assert.equal(repeated.ctx.gainNodes[4].outs.length, 1);
  assert.equal(repeated.ctx.pathsToOut(repeated.ctx.gainNodes[0]).length, 1);
  // 別の接続: 同じ相手でも出力の番号が違えば別の接続として足す（実機も別の接続）
  const n = new FakeNode('splitter'); const t = new FakeNode('merger');
  n.connect(t, 0, 0); n.connect(t, 0, 0); assert.equal(n.outs.length, 1);
  n.connect(t, 1, 0); n.connect(t, 0, 1); assert.equal(n.outs.length, 3);
  // 切断: 繰り返した接続は 1 本なので、1 回の disconnect(相手) で全部外れ、2 回目は投げる（実機と同じ）
  const a = new FakeNode('gain'); const x = new FakeNode('gain');
  x.connect(a); x.connect(a); x.disconnect(a);
  assert.equal(x.outs.length, 0);
  assert.throws(() => x.disconnect(a));
});

// ---------- M7-fix-r4 22: 模型の GainNode のチャンネルの設定（左右を 1 つにまとめる設定を無視しない）----------
test('M7-fix-r4 22 模型: GainNode の既定は channelCount 2・max・speakers。範囲外の値は投げる', () => {
  const g = new FakeCtx(SR).createGain();
  assert.equal(g.channelCount, 2); assert.equal(g.channelCountMode, 'max'); assert.equal(g.channelInterpretation, 'speakers');
  assert.throws(() => { g.channelCount = 0; }); assert.throws(() => { g.channelCount = 1.5; });
  assert.throws(() => { g.channelCountMode = 'bogus'; }); assert.throws(() => { g.channelInterpretation = 'bogus'; });
  assert.equal(g.channelCount, 2);
});

// 全体の音量の部品に設定 [count, mode, interpretation] を与えたときの、出口の左右（パート 0 だけ・全体 1.5・パート 0.5）
// 数が 1 になる設定（explicit で 1・clamped-max で 1）は左右の平均が両側に出る。ならない設定（既定・explicit で 2・clamped-max で 2・max で 1）は左右のまま
const CHANNEL_CASES = [
  [undefined, undefined, undefined, false, '既定'],
  [1, 'max', 'speakers', false, 'max は入力の数（2）のまま。count は効かない'],
  [2, 'explicit', 'speakers', false, 'explicit で 2'],
  [2, 'clamped-max', 'speakers', false, 'clamped-max で 2'],
  [1, 'explicit', 'speakers', true, 'explicit で 1（平均）'],
  [1, 'clamped-max', 'speakers', true, 'clamped-max で 1（平均）'],
  [1, 'explicit', 'discrete', true, 'explicit で 1・discrete（左だけ）'],
];
for (const [count, mode, interp, mono, label] of CHANNEL_CASES) {
  test('M7-fix-r4 22 模型: 全体の音量の部品の設定 ' + label + ' → 左右は' + (mono ? '同じ値になる' : 'そのまま'), () => {
    const { ctx, mixer } = make();
    mixer.setGain(0, 0.5); mixer.setGain(1, 0); mixer.setGain(2, 0); mixer.setGain(3, 0);
    mixer.setMasterGain(1.5);
    const master = ctx.gainNodes[4];
    if (mode !== undefined) { master.channelCountMode = mode; master.channelCount = count; master.channelInterpretation = interp; }
    mixer.play();
    const s = startOf(ctx);
    ctx.advanceTo(s + 3);
    for (let n = 0; n < 3; n++) {
      const l = 0.5 * 1.5 * rampValue(n, 0); const r = l / RIGHT_RATIO;
      const wantL = mono ? (interp === 'discrete' ? l : (l + r) / 2) : l;
      const wantR = mono ? wantL : r;
      near(ctx.out.L[s + n], wantL, label + ' n=' + n + ' 左');
      near(ctx.out.R[s + n], wantR, label + ' n=' + n + ' 右');
    }
  });
}

test('M7-fix-r4 22: 全体の音量の部品を左右 1 つにまとめる設定にすると、条件 17 の出口の検査が落ちる（検査が左右の違いを見ている）', () => {
  const { ctx, mixer } = make();
  mixer.setGain(0, 1); mixer.setGain(1, 0); mixer.setGain(2, 0); mixer.setGain(3, 0);
  const master = ctx.gainNodes[4];
  master.channelCountMode = 'explicit'; master.channelCount = 1;
  mixer.play();
  const s = startOf(ctx);
  ctx.advanceTo(s + 3);
  const raw = rampValue(2, 0);
  assert.throws(() => near(ctx.out.R[s + 2], raw / RIGHT_RATIO, '右'), /右/, '右が元の 1/32 にならない');
  assert.throws(() => near(ctx.out.L[s + 2], raw, '左'), /左/, '左が元の値にならない');
});

test('M7-fix-r3 16 模型: disconnect(相手) は渡した相手だけを外す。つながっていない相手なら投げる。引数なしは全部', () => {
  const ctx = new FakeCtx(SR);
  const a = new FakeNode('gain'); const b = new FakeNode('gain'); const x = new FakeNode('gain');
  x.connect(a); x.connect(b);
  x.disconnect(a);
  assert.deepEqual(x.outs.map((o) => o.dest), [b]);
  assert.throws(() => x.disconnect(a));
  x.disconnect();
  assert.deepEqual(x.outs, []);
  assert.ok(ctx);
});

test('M7-fix-r3 15: 全体の音量を替えても、再生は途切れず n が進む（配線が替わらないので、初回も以後も同じ）', () => {
  const { ctx, mixer } = make();
  mixer.play();
  ctx.advanceTo(startOf(ctx) + 30);
  mixer.setMasterGain(1.5);
  mixer.setMasterGain(2);
  const from = ctx.frame;
  ctx.advanceTo(from + 30);
  const ns = nsOf(ctx, from, from + 30, kOf(ALL) * 2);
  assert.equal(ns.length, 30);
  assert.equal(ns[0], 30, '前の 30 サンプルの続きから');
  for (let i = 1; i < ns.length; i++) assert.equal(ns[i], ns[i - 1] + 1);
});
