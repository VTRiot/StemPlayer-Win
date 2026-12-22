// mixer.js の StemMixer が、Transport の命令の列（伸縮の道）を実際の部品へ当てる所（P2-3 段 M2b-1）の窓なしの試験。
// M1 の模型（FakeCtx・FakeStretchNode）の上で、つなぎ方・呼び出しの順・絞りの値・位置・音の位置を見る。
// 時刻は試験が決める（ctx.advanceTo）。終わりの見張りの時計も試験が握る（opts.timer）。待ち時間に頼らない。
// 音の位置は、模型の出口の値から読む（rampBuffer は、曲の位置 n から値が一意に決まる）: n = decodeN(L, K)。期待は、実装の式を写さず、整数と分数で別に出す。
// 状態の表（段 M2b-1）の 1 マスごとに、下の試験の題の頭（[A1] など）が当たる。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, rampBuffer, FakeCtx, makeStretchFactory, kOf, decodeN } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const LEAD = Math.ceil(C.start_lead_sec * SR);
const FADE = Math.ceil(C.speed_fade_sec * SR);
const TAIL = Math.ceil(C.speed_tail_sec * SR);
const LS = Math.ceil(C.speed_lead_sec * SR);
const RATES = [0.5, 0.75, 1.25, 1.5];                       // 2 進で割り切れる速さ（1.0 は 100% の道。伸縮で 1.0 は forceStretchAtUnity）
const ALL_RATES = [0.5, 0.75, 1, 1.25, 1.5];
const EPS = 1e-9;

function makeTimers() {
  const t = { list: [], n: 0 };
  t.set = (fn, ms) => { const id = ++t.n; t.list.push({ id, fn, ms }); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  t.fire = () => { const x = t.list.shift(); x.fn(); };
  return t;
}

// extra: noFactory・noPrep・facOpts・speedOpts・frames・mixerOpts
async function mk(extra) {
  const x = extra || {};
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory(x.facOpts);
  const events = [];
  const timers = makeTimers();
  const opts = Object.assign({
    onStateChange: (s, r) => events.push(r), yieldTurn: () => Promise.resolve(), stretchPrep: { chunkSec: 0.5 }, timer: timers, speedOpts: x.speedOpts,
  }, x.mixerOpts || {});
  if (!x.noFactory) opts.createStretch = fac.create;
  const mixer = new Mixer(ctx, opts);
  const frames = x.frames || N;
  mixer.setSource({ buffer: rampBuffer(frames, SR), frames, sampleRate: SR });
  if (!x.noFactory && !x.noPrep) assert.equal(await mixer.prepareSpeed(), 'ready');
  events.length = 0;
  return { ctx, fac, mixer, events, timers, T: mixer.transport, node: fac.nodes[0], frames };
}

const adv = (e, f) => e.ctx.advanceTo(f);
const posAt = (e, F) => e.T.positionAt(F / SR);
// 出口の値から読んだ、曲の位置（フレーム）。鳴っていなければ null
function soundN(e, F) {
  const L = e.ctx.out.L[F];
  if (!(L > 0)) return null;
  return decodeN(L, kOf(e.mixer.getGains()) * e.mixer.getMasterGain());
}
function assertSoundIsPosition(e, f0, f1, label, tol) {
  for (let F = f0; F < f1; F++) {
    const n = soundN(e, F);
    assert.notEqual(n, null, label + ': 音が出ている F=' + F);
    assert.ok(Math.abs(n - posAt(e, F)) <= (tol === undefined ? 1 : tol), label + ': 音の位置 ' + n + ' = 表示の位置 ' + posAt(e, F) + ' F=' + F);
  }
}
function assertSilent(e, f0, f1, label) {
  for (let F = f0; F < f1; F++) assert.equal(e.ctx.out.L[F], 0, label + ': 無音 F=' + F);
}
// 絞りの 1 フレームの変わり方が、1 / fade を超えない（段差が無い）
function assertSmooth(g, ctx, f0, f1, label) {
  for (let F = f0; F < f1; F++) {
    assert.ok(Math.abs(ctx.gainAt(g, F + 1) - ctx.gainAt(g, F)) <= 1 / FADE + 1e-12, label + ': 絞りの傾き F=' + F);
  }
}
// 出口の連続フレームの差の最大（絞りが無い硬い切り替えなら、音の大きさそのものの差が出る）
function maxStep(e, f0, f1) {
  let m = 0;
  for (let F = f0; F < f1; F++) m = Math.max(m, Math.abs(e.ctx.out.L[F + 1] - e.ctx.out.L[F]));
  return m;
}
function maxLevel(e, f0, f1) { let m = 0; for (let F = f0; F < f1; F++) m = Math.max(m, e.ctx.out.L[F]); return m; }
const lastSched = (e) => e.node.calls.schedule[e.node.calls.schedule.length - 1];
const cdiv = (a, b) => Math.ceil(a / b - EPS);

// 速さ r で再生を始めて、絞りが上がった後まで進める。返り: 区間の始め S
function playAt(e, r, extraFrames) {
  e.mixer.setSpeed(r);
  e.mixer.play();
  const S = lastSched(e).output * SR;
  adv(e, Math.round(S) + FADE + (extraFrames === undefined ? 3000 : extraFrames));
  return Math.round(S);
}

// ---------------- 速さを替える入口（setSpeed） ----------------

// M2b-2 で変えた所: 用意が済んでいない時の setSpeed は、用意を始める（pending）・使えない（unavailable）を返す。速さも部品も今のまま（切り替えは用意が済んでから。test_mixer_speedflow.cjs）
test('[入口] 用意が済んでいない（口なし・idle・用意中・失敗済み・入れ物なし）間の setSpeed は、速さも部品も今のまま。同じ値は何もしない', async () => {
  const R = Mixer.SPEED_RESULT;
  const cases = [];
  cases.push([await mk({ noFactory: true }), R.UNAVAILABLE]);
  cases.push([await mk({ noPrep: true }), R.PENDING]);
  const pending = await mk({ noPrep: true }); pending.mixer.prepareSpeed(); cases.push([pending, R.PENDING]);   // 用意中（途中）
  const failed = await mk({ noPrep: true }); failed.fac.failWith = new Error('x'); await failed.mixer.prepareSpeed(); failed.mixer.setSpeed(0.5); await failed.mixer.prepareSpeed(); cases.push([failed, R.UNAVAILABLE]);   // 失敗済み・やり直しも使い切った
  for (const [e, want] of cases) {
    assert.equal(e.mixer.setSpeed(0.5), want, e.mixer.speedPrepState);
    assert.equal(e.mixer.getSpeed(), 1);
    assert.equal(e.mixer.setSpeed(1), R.APPLIED, '100% のままの同じ値は適用済み');
    e.mixer.play(); e.mixer.setSpeed(0.75);
    assert.equal(e.mixer.getSpeed(), 1);
    assert.equal(e.T.stretch, false);
    assert.equal(e.mixer.state, 'playing');
    for (const nd of e.fac.nodes) assert.equal(nd.calls.schedule.length, 0);
  }
  const empty = await mk({ noPrep: true }); empty.mixer.clear();
  assert.equal(empty.mixer.setSpeed(0.5), R.NOT_READY, '入れ物なしは not_ready（投げない）');
  // 用意が済めば替わる
  const ok = await mk();
  assert.equal(ok.mixer.setSpeed(0.5), R.APPLIED);
  assert.equal(ok.mixer.getSpeed(), 0.5);
  assert.equal(ok.mixer.setSpeed(0.5), R.APPLIED);
});

test('[入口] 速さの値の検査: 数でなければ TypeError・範囲外は RangeError（用意の前後どちらでも）', async () => {
  for (const e of [await mk(), await mk({ noPrep: true })]) {
    for (const bad of ['a', NaN, Infinity, null, undefined]) assert.throws(() => e.mixer.setSpeed(bad), TypeError, String(bad));
    for (const bad of [e.T.minRate - 0.01, e.T.maxRate + 0.01, 0, -1]) assert.throws(() => e.mixer.setSpeed(bad), RangeError, String(bad));
    assert.equal(e.mixer.getSpeed(), 1);
  }
});

// ---------------- 状態 B: 止まっている × 100% でない ----------------

test('[B1][B7] 止まっている間の速さの変更は、速さだけ替わる: 部品も音源も呼ばれず、位置は動かない。100% へ戻せる', async () => {
  const e = await mk();
  const before = { gains: e.ctx.gainNodes.length, src: e.ctx.sources.length };
  for (const r of ALL_RATES) {
    assert.equal(e.mixer.setSpeed(r), 'applied');
    assert.equal(e.mixer.getSpeed(), r);
    assert.equal(e.mixer.positionFrames(), 0);
    assert.equal(e.mixer.state, 'stopped');
  }
  assert.equal(e.node.calls.schedule.length, 0);
  assert.equal(e.ctx.sources.length, before.src);
  assert.equal(e.ctx.gainNodes.length, before.gains);
  assert.equal(e.ctx.gainNodes.find((g) => g === e.mixer.stretchParts().gate).events.length, 0, 'ゲートに絞りの予定は入らない');
  assert.deepEqual(e.events, []);
  assert.equal(e.timers.list.length, 0);
});

test('[B2][B3] 再生（止まっている × 100% でない）: 音源は作らず、伸縮ノードの予定とゲートの上げだけ。位置は進み、音の位置と一致する（全部の速さ・伸縮の 1.0 を含む）', async () => {
  for (const r of ALL_RATES.concat([1])) {
    const force = r === 1;
    const e = await mk({ speedOpts: force ? { forceStretchAtUnity: true } : undefined });
    if (!force) e.mixer.setSpeed(r);
    assert.equal(e.mixer.play(), true);
    const S = LS;                                            // 今 F = 0。先読みは max(LS, FADE) と鳴り残しの後
    assert.equal(e.ctx.sources.length, 0, '音源は作らない');
    assert.deepEqual(lastSched(e), { output: S / SR, active: true, input: 0, rate: r, loopStart: 0, loopEnd: 0 });   // P2-4 A2a: 戻り無しも 0・0 を明示
    const g = e.mixer.stretchParts().gate;
    assert.equal(e.ctx.gainAt(g, S), 0); assert.equal(e.ctx.gainAt(g, S + FADE), 1);
    assertSmooth(g, e.ctx, S - 10, S + FADE + 10, 'ゲートの上げ r=' + r);
    adv(e, S + FADE + 4000);
    assertSilent(e, 0, S, '始まる前 r=' + r);
    assertSoundIsPosition(e, S + FADE, S + FADE + 4000, 'r=' + r);
    assert.ok(Math.abs(e.mixer.positionFrames() - r * (e.ctx.frame - S)) <= 1);
    assert.deepEqual(e.events, ['play']);
    assert.equal(e.mixer.play(), false, '鳴っている間の再生は何もしない');
    assert.equal(e.node.calls.schedule.length, 1);
  }
});

test('[B5] 止まっている間のシーク: 位置だけ替わる（部品は呼ばれない）。端に収める。数でなければ TypeError', async () => {
  const e = await mk();
  e.mixer.setSpeed(0.75);
  e.mixer.seek(5000);
  assert.equal(e.mixer.positionFrames(), 5000);
  e.mixer.seek(-5); assert.equal(e.mixer.positionFrames(), 0);
  e.mixer.seek(1e9); assert.equal(e.mixer.positionFrames(), N - 1);
  assert.throws(() => e.mixer.seek(NaN), TypeError);
  assert.equal(e.node.calls.schedule.length, 0);
  assert.equal(e.mixer.getSpeed(), 0.75);
  // そこから再生すれば、その位置から
  e.mixer.seek(20000);
  e.mixer.play();
  assert.equal(lastSched(e).input, 20000 / SR);
});

// ---------------- 状態 D: 鳴っている × 100% でない ----------------

test('[D2][D3] 一時停止と再開（伸縮の道）: 絞ってから止める。止めた位置で固定。止めた後は無音。再開はその位置から（全部の速さ）', async () => {
  for (const r of ALL_RATES.concat([1])) {
    const force = r === 1;
    const e = await mk({ speedOpts: force ? { forceStretchAtUnity: true } : undefined });
    const S = playAt(e, force ? 1 : r);
    const F0 = e.ctx.frame;
    assert.equal(e.mixer.pause(), true);
    const Z = F0 + Math.max(LEAD, FADE);
    const g = e.mixer.stretchParts().gate;
    assert.deepEqual(lastSched(e), { output: Z / SR, active: false });
    assert.equal(e.ctx.gainAt(g, Z - FADE), 1); assert.equal(e.ctx.gainAt(g, Z), 0);
    assertSmooth(g, e.ctx, Z - FADE - 5, Z + 5, '絞り r=' + r);
    const reached = Math.floor(r * (Z - S));
    assert.ok(Math.abs(e.mixer.positionFrames() - reached) <= 1, '止めた位置 ' + e.mixer.positionFrames() + ' ≒ ' + reached);
    const p = e.mixer.positionFrames();
    adv(e, Z + 5000);
    assertSilent(e, Z, Z + 5000, '止めた後 r=' + r);
    assert.equal(e.mixer.positionFrames(), p, '止まっている間は動かない');
    assert.equal(e.mixer.state, 'paused');
    assert.equal(e.ctx.sources.length, 0);
    assert.equal(e.mixer.pause(), false);
    // 再開
    const F1 = e.ctx.frame;
    e.mixer.play();
    const S2 = Math.round(lastSched(e).output * SR);
    assert.equal(S2, F1 + LS);
    assert.equal(lastSched(e).input, p / SR);
    adv(e, S2 + FADE + 3000);
    assertSoundIsPosition(e, S2 + FADE, S2 + FADE + 3000, '再開 r=' + r);
    assert.deepEqual(e.events, ['play', 'pause', 'play']);
  }
});

test('[D3] すぐ再開しても、停止後の鳴り残しが終わる前には鳴らさない（鳴り残しが先読みより長い設定）', async () => {
  const tail = 0.5;
  const e = await mk({ speedOpts: { tailSec: tail } });
  playAt(e, 0.5);
  const F0 = e.ctx.frame;
  e.mixer.pause();
  const Z = F0 + Math.max(LEAD, FADE);
  e.mixer.play();
  assert.equal(Math.round(lastSched(e).output * SR), Z + Math.ceil(tail * SR));
});

test('[D4] シーク（伸縮の道で再生中）: ゲートを谷にして、その間に予定を替える。表示は目標を出す。音は目標から（全部の速さ）。範囲外は端に収める', async () => {
  for (const r of RATES) {
    const e = await mk({ frames: 441000 });
    playAt(e, r);
    const F0 = e.ctx.frame;
    const target = 200000;
    e.mixer.seek(target);
    const S = F0 + LS;
    const g = e.mixer.stretchParts().gate;
    assert.deepEqual(lastSched(e), { output: S / SR, active: true, input: target / SR, rate: r, loopStart: 0, loopEnd: 0 });   // P2-4 A2a: 戻り無しも 0・0 を明示
    assert.equal(e.ctx.gainAt(g, S - FADE), 1); assert.equal(e.ctx.gainAt(g, S), 0); assert.equal(e.ctx.gainAt(g, S + FADE), 1);
    assertSmooth(g, e.ctx, S - FADE - 5, S + FADE + 5, '谷 r=' + r);
    assert.equal(e.mixer.positionFrames(), target, '押した瞬間に目標を出す');
    adv(e, S + FADE + 3000);
    assertSoundIsPosition(e, S + FADE, S + FADE + 3000, 'シーク後 r=' + r);
    assert.ok(Math.abs(e.mixer.positionFrames() - (target + r * (e.ctx.frame - S))) <= 1);
    assert.equal(e.ctx.sources.length, 0);
    assert.equal(e.mixer.state, 'playing');
    assert.deepEqual(e.events, ['play'], 'シークは知らせを出さない');
    e.mixer.seek(-100); assert.equal(e.mixer.positionFrames(), 0);
    e.mixer.seek(1e9); assert.equal(e.mixer.positionFrames(), 441000 - 1);
  }
});

test('[D5] 再生中の速さの変更（伸縮 → 伸縮）: 先の時刻から新しい速さ。ゲートは動かさない。位置は連続（20 通り）', async () => {
  for (const r of RATES) for (const r2 of RATES) {
    if (r === r2) continue;
    const e = await mk({ frames: 441000 });
    playAt(e, r);
    const F0 = e.ctx.frame;
    const g = e.mixer.stretchParts().gate;
    const nEv = g.events.length;
    assert.equal(e.mixer.setSpeed(r2), 'applied');
    const S2 = F0 + LS;
    const S = Math.round(e.node.calls.schedule[0].output * SR);
    const P = Math.floor(r * (S2 - S));
    const call = lastSched(e);
    assert.equal(Math.round(call.output * SR), S2);
    assert.ok(Math.abs(call.input * SR - P) <= 1, '入力の位置 ' + call.input * SR + ' ≒ ' + P);
    assert.equal(call.rate, r2); assert.equal(call.active, true);
    assert.equal(g.events.length, nEv, 'ゲートは動かさない');
    assert.equal(e.ctx.sources.length, 0);
    assert.equal(e.mixer.getSpeed(), r2);
    adv(e, S2 + 3000);
    let prev = posAt(e, F0);
    for (let F = F0 + 1; F <= S2 + 3000; F++) {
      const p = posAt(e, F);
      assert.ok(p >= prev - EPS && p - prev <= Math.max(r, r2) + EPS, '位置が連続 F=' + F);
      prev = p;
    }
    assertSoundIsPosition(e, F0, S2 + 3000, r + '→' + r2);
    assert.equal(e.timers.list.length, 1, '終わりの見張りが掛け直される');
  }
});

test('[D5] 先読みの間に速さを 2 回続けて替えても、表示は飛ばず戻らない', async () => {
  const e = await mk({ frames: 441000 });
  playAt(e, 0.5);
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(1.5);
  adv(e, F0 + 1000);
  e.mixer.setSpeed(0.75);
  adv(e, F0 + LS + 4000);
  let prev = posAt(e, F0);
  for (let F = F0 + 1; F <= F0 + LS + 4000; F++) {
    const p = posAt(e, F);
    assert.ok(p >= prev - EPS && p - prev <= 1.5 + EPS, '位置が連続 F=' + F);
    prev = p;
  }
  assertSoundIsPosition(e, F0, F0 + LS + 4000, '2 回続けて', 1);
});

// ---------------- 道の切り替え ----------------

test('[C6][E] 100% から外す（鳴っている）: 古い音源を絞って止め、伸縮ノードを始める。音源の出口は GainNode 越し。位置は連続・音は途切れず・ぷつが無い', async () => {
  for (const r of RATES) {
    const e = await mk({ frames: 441000 });
    e.mixer.play();
    adv(e, LEAD + 4000);
    const F0 = e.ctx.frame;
    const src = e.ctx.sources[0];
    assert.equal(src.outs[0].dest, e.mixer._splitter, '切り替える前は直につながっている（100% の道）');
    assert.equal(e.mixer.setSpeed(r), 'applied');
    const Tb = F0 + LS;
    assert.equal(e.ctx.sources.length, 1, '新しい音源は作らない');
    assert.ok(e.mixer._src === null, '古い音源は「いまの音源」から外れる（止まる知らせが終わりと取り違えられない）');
    assert.ok(e.mixer._srcGain === null);
    assert.equal(e.mixer._dying.length, 1);
    assert.equal(src.stopFrame, Tb);
    assert.equal(src.outs.length, 1); const sg = src.outs[0].dest;
    assert.equal(sg.kind, 'gain'); assert.equal(sg.outs[0].dest, e.mixer._splitter);
    assert.equal(sg.channelCount, 8); assert.equal(sg.channelCountMode, 'explicit'); assert.equal(sg.channelInterpretation, 'discrete');
    assert.equal(e.ctx.gainAt(sg, Tb - FADE), 1); assert.equal(e.ctx.gainAt(sg, Tb), 0);
    assertSmooth(sg, e.ctx, Tb - FADE - 5, Tb + 5, '音源の絞り');
    const call = lastSched(e);
    assert.equal(Math.round(call.output * SR), Tb);
    assert.ok(Math.abs(call.input * SR - (Tb - LEAD)) <= 1, '入力の位置 ≒ ' + (Tb - LEAD));
    assert.equal(call.rate, r);
    const g = e.mixer.stretchParts().gate;
    assert.equal(e.ctx.gainAt(g, Tb), 0); assert.equal(e.ctx.gainAt(g, Tb + FADE), 1);
    adv(e, Tb + FADE + 4000);
    assert.deepEqual(e.events, ['play'], '古い音源が止まっても、終わりは出ない');
    assert.equal(e.mixer.state, 'playing');
    assertSoundIsPosition(e, F0, Tb - FADE, '切り替える前 r=' + r);
    assertSoundIsPosition(e, Tb + FADE, Tb + FADE + 4000, '切り替えた後 r=' + r);
    // ぷつが無い: 窓の中の連続フレームの差が、絞りの傾き（音の大きさ ÷ 絞りの長さ）の程度（硬い切り替えなら音の大きさそのもの）
    const lvl = maxLevel(e, Tb - FADE - 5, Tb + FADE + 5);
    assert.ok(maxStep(e, Tb - FADE - 5, Tb + FADE + 5) <= 3 * lvl / FADE, '切り替えの段差 ' + maxStep(e, Tb - FADE - 5, Tb + FADE + 5) + ' lvl ' + lvl);
    // 位置は連続
    let prev = posAt(e, F0);
    for (let F = F0 + 1; F <= Tb + 3000; F++) { const p = posAt(e, F); assert.ok(p >= prev - EPS && p - prev <= Math.max(1, r) + EPS, '連続 F=' + F); prev = p; }
  }
});

test('[C7][F] 100% にする（鳴っている）: ゲートを絞って伸縮ノードを止め、新しい音源を GainNode 越しに始めて上げる。位置は連続・ぷつが無い。曲の終わりは音源の知らせ', async () => {
  for (const r of RATES) {
    const e = await mk({ frames: 441000 });
    playAt(e, r);
    const F0 = e.ctx.frame;
    assert.equal(e.mixer.setSpeed(1), 'applied');
    const Tb = F0 + Math.max(LEAD, FADE);
    assert.equal(e.ctx.sources.length, 1);
    const src = e.ctx.sources[0];
    const P = Math.floor(r * (Tb - Math.round(e.node.calls.schedule[0].output * SR)));
    assert.equal(src.startFrame, Tb);
    assert.ok(Math.abs(Math.round(src.offsetSec * SR) - P) <= 1, '始める位置 ' + Math.round(src.offsetSec * SR) + ' ≒ ' + P);
    const sg = src.outs[0].dest;
    assert.equal(sg.kind, 'gain'); assert.equal(sg.outs[0].dest, e.mixer._splitter);
    assert.equal(e.ctx.gainAt(sg, Tb), 0); assert.equal(e.ctx.gainAt(sg, Tb + FADE), 1);
    const g = e.mixer.stretchParts().gate;
    assert.equal(e.ctx.gainAt(g, Tb - FADE), 1); assert.equal(e.ctx.gainAt(g, Tb), 0);
    assert.deepEqual(lastSched(e), { output: Tb / SR, active: false });
    assertSmooth(g, e.ctx, Tb - FADE - 5, Tb + 5, 'ゲート');
    assertSmooth(sg, e.ctx, Tb - 5, Tb + FADE + 5, '音源の入口');
    adv(e, Tb + FADE + 4000);
    assertSoundIsPosition(e, F0, Tb - FADE, '切り替える前 r=' + r);
    assertSoundIsPosition(e, Tb + FADE, Tb + FADE + 4000, '切り替えた後 r=' + r);
    const lvl = maxLevel(e, Tb - FADE - 5, Tb + FADE + 5);
    assert.ok(maxStep(e, Tb - FADE - 5, Tb + FADE + 5) <= 3 * lvl / FADE, '切り替えの段差');
    assert.deepEqual(e.events, ['play']);
    assert.equal(e.timers.list.length, 0, '100% の道に戻れば、終わりの見張りは要らない');
    // そのまま鳴り切る: 音源の知らせで終わる（伸縮の見張りではなく）
    adv(e, Tb + 441000 + 10);
    assert.deepEqual(e.events, ['play', 'ended']);
    assert.equal(e.mixer.state, 'stopped'); assert.equal(e.mixer.positionFrames(), 0);
  }
});

// F4 で期待を書き換えた: 切り替えの途中に来た 2 つ目の選びは、重ねて始めずに待つ（前: 交差して打ち切り、伸縮ノードは鳴らなかった）。途中が終わった所で 1 回だけ切り替える
test('[C6→C7] 切り替えの途中でさらに速さを替える（100% → 0.5 → 100%）: 2 つ目は pending で待ち、新しい音源は作らない。途中が終わった所で 1 回だけ戻し、音は途切れない・倍にならない', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play();
  adv(e, LEAD + 4000);
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(0.5);
  const Tb1 = F0 + LS;
  adv(e, F0 + 3000);
  assert.equal(e.mixer.setSpeed(1), Mixer.SPEED_RESULT.PENDING);
  assert.equal(e.ctx.sources.length, 1, '新しい音源はまだ作らない（重ねない）');
  assert.equal(e.ctx.sources[0].stopFrame, Tb1, '古い音源の止める時刻は 1 つ目の切り替えのまま');
  assert.equal(e.mixer.getSpeed(), 0.5); assert.equal(e.mixer.getWantedSpeed(), 1);
  adv(e, Tb1);
  e.timers.fire();
  assert.equal(e.ctx.sources.length, 2, '途中が終わった所で、1 回だけ戻す');
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.timers.list.length, 0, '待つ時計は残らない');
  const Tb2 = e.T.startFrame;
  adv(e, Tb2 + FADE + 6000);
  // 絞りの最中は音が 2 つの足し算なので、絞りの前と後で比べる（途中が終わった所の前後。区間の記録が残る範囲）
  assertSoundIsPosition(e, Tb1 + FADE + 5, Tb2 - FADE - 2, '伸縮の間');
  assertSoundIsPosition(e, Tb2 + FADE + 5, Tb2 + FADE + 6000, '戻した後。途切れず倍にならない');
  assert.deepEqual(e.events, ['play']);
  assert.equal(e.mixer.state, 'playing');
  assert.equal(e.mixer.getSpeed(), 1);
});

test('[E2] 切り替えの途中（100% → 伸縮）で一時停止: 古い音源も伸縮の予定も、止める時刻までに絞って止まる。止めた後は無音・位置は固定', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play();
  adv(e, LEAD + 4000);
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(0.5);
  const Tb = F0 + LS;
  adv(e, Tb - 5000);
  const F1 = e.ctx.frame;
  assert.equal(e.mixer.pause(), true);
  const Z = F1 + Math.max(LEAD, FADE);
  assert.ok(Z < Tb);
  const src = e.ctx.sources[0];
  assert.equal(src.stopFrame, Z, '古い音源は Z で止まる');
  const sg = src.outs[0].dest;
  assert.equal(e.ctx.gainAt(sg, Z - FADE), 1); assert.equal(e.ctx.gainAt(sg, Z), 0);
  assert.deepEqual(lastSched(e), { output: Z / SR, active: false });
  const p = e.mixer.positionFrames();
  assert.ok(Math.abs(p - (Z - LEAD)) <= 1, '位置は止めた時刻の 100% の位置');
  adv(e, Tb + FADE + 6000);
  assertSilent(e, Z, Tb + FADE + 6000, '止めた後');
  assert.equal(e.mixer.positionFrames(), p);
  assert.equal(e.mixer.state, 'paused');
  assert.deepEqual(e.events, ['play', 'pause']);
  // 再開は伸縮の道（速さは 0.5 のまま）
  e.mixer.play();
  assert.equal(e.ctx.sources.length, 1);
  assert.equal(lastSched(e).input, p / SR);
});

test('[F2] 切り替えの途中（伸縮 → 100%）で一時停止: 新しい音源が始まる前なら始まらないまま止まる。止めた後は無音・位置は固定', async () => {
  const e = await mk({ frames: 441000 });
  playAt(e, 1.25);
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(1);
  const Tb = F0 + Math.max(LEAD, FADE);
  adv(e, F0 + 200);
  const F1 = e.ctx.frame;
  assert.equal(e.mixer.pause(), true);
  const Z = F1 + Math.max(LEAD, FADE);
  const neu = e.ctx.sources[0];
  assert.ok(neu.stopFrame <= neu.startFrame || neu.stopFrame === Z, '新しい音源は Z までに止まる');
  adv(e, Tb + FADE + 6000);
  assertSilent(e, Z + FADE + 1, Tb + FADE + 6000, '止めた後');
  const p = e.mixer.positionFrames();
  adv(e, Tb + FADE + 9000);
  assert.equal(e.mixer.positionFrames(), p);
  assert.equal(e.mixer.state, 'paused');
});

test('[E4] 切り替えの途中（100% → 伸縮）でシーク: 目標へ飛ぶ（伸縮の道のシーク）。古い音源は予定どおり先に止まる。シーク後は目標から', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play();
  adv(e, LEAD + 4000);
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(1.5);
  const Tb = F0 + LS;
  adv(e, F0 + 2000);
  const F1 = e.ctx.frame;
  e.mixer.seek(300000);
  const S = F1 + LS;
  assert.ok(S >= Tb);
  assert.equal(e.mixer.positionFrames(), 300000);
  adv(e, S + FADE + 3000);
  assert.equal(e.ctx.sources[0].stopFrame, Tb);
  assertSoundIsPosition(e, S + FADE, S + FADE + 3000, 'シーク後');
  assert.deepEqual(e.events, ['play']);
  assert.equal(e.mixer.state, 'playing');
});

test('[F4] 切り替えの途中（伸縮 → 100%）でシーク: 100% の道のシーク。新しい音源（絞って入る途中）は絞って止め、目標から新しい音源。伸縮は鳴らない', async () => {
  const e = await mk({ frames: 441000 });
  playAt(e, 0.75);
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(1);
  const Tb = F0 + Math.max(LEAD, FADE);
  adv(e, F0 + 300);
  const F1 = e.ctx.frame;
  e.mixer.seek(250000);
  const f = F1 + LEAD;
  assert.equal(e.ctx.sources.length, 2);
  assert.equal(e.ctx.sources[0].stopFrame, f);
  assert.equal(e.ctx.sources[1].startFrame, f);
  assert.equal(Math.round(e.ctx.sources[1].offsetSec * SR), 250000);
  assert.equal(e.ctx.sources[1].outs[0].dest, e.mixer._splitter, 'シークの音源は直につながる（100% の道）');
  adv(e, f + 5000);
  assertSoundIsPosition(e, f + 1, f + 5000, 'シーク後');
  assert.deepEqual(e.events, ['play']);
});

// ---------------- 曲の終わり ----------------

test('[D8] 曲の終わり（伸縮の道、全部の速さ）: 終わりの時刻までは終わらず、時刻の時計が着いたら ended を 1 回・stopped・位置 0・ゲート 0・伸縮ノード停止。見張りは再掛けと後始末が要る', async () => {
  for (const r of RATES) {
    const e = await mk();
    e.mixer.setSpeed(r);
    e.mixer.play();
    const S = LS;
    const end = S + cdiv(N, r);
    assert.equal(e.timers.list.length, 1);
    assert.ok(Math.abs(e.timers.list[0].ms - (end / SR) * 1000) < 1e-6, '見張りの待ち ' + e.timers.list[0].ms);
    adv(e, end - 1);
    assert.equal(e.mixer.positionFrames() > 0, true);
    assert.deepEqual(e.events, ['play'], '終わりの 1 フレーム前は、まだ終わらない');
    e.timers.fire();                                           // 早く起きた時計: 終わっていなければ掛け直す
    assert.equal(e.timers.list.length, 1);
    assert.deepEqual(e.events, ['play']);
    adv(e, end);
    e.timers.fire();
    assert.deepEqual(e.events, ['play', 'ended']);
    assert.equal(e.mixer.state, 'stopped');
    assert.equal(e.mixer.positionFrames(), 0);
    assert.equal(e.timers.list.length, 0);
    const g = e.mixer.stretchParts().gate;
    assert.equal(e.ctx.gainAt(g, end), 0);
    assert.deepEqual(lastSched(e), { output: end / SR, active: false });
    adv(e, end + 3000);
    assertSilent(e, end, end + 3000, '終わった後');
    assert.equal(e.mixer.positionFrames(), 0);
    assert.deepEqual(e.events, ['play', 'ended'], '2 回目は出ない');
  }
});

test('[D8] 位置を聞いた時にも終わりを見る（時計より先に着いた場合）。ended は 1 回だけで、見張りは止まる', async () => {
  const e = await mk();
  e.mixer.setSpeed(1.5);
  e.mixer.play();
  const end = LS + cdiv(N, 1.5);
  adv(e, end);
  assert.equal(e.mixer.positionFrames(), 0);
  assert.equal(e.mixer.positionSeconds(), 0);
  assert.deepEqual(e.events, ['play', 'ended']);
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.state, 'stopped');
  e.mixer.positionFrames();
  assert.deepEqual(e.events, ['play', 'ended']);
});

test('[D8] 終わりの直前に速さを替えると、終わりの時刻が替わり、見張りも掛け直される。終わりの直前の一時停止は終わりとして扱う', async () => {
  const e = await mk();
  e.mixer.setSpeed(0.5);
  e.mixer.play();
  const S = LS;
  adv(e, S + FADE + 60000);                                    // 0.5 倍で位置 ≒ 30000 + 331
  const F0 = e.ctx.frame;
  e.mixer.setSpeed(1.5);
  const S2 = F0 + LS;
  const P = Math.floor(0.5 * (S2 - S));
  const end = S2 + cdiv(N - P, 1.5);
  assert.equal(e.timers.list.length, 1);
  assert.ok(Math.abs(e.timers.list[0].ms - ((end / SR - e.ctx.currentTime) * 1000)) < 1.0, '新しい終わりに合う（入力の位置の 1 フレームぶんの誤差を許す）');
  adv(e, end + 2);
  e.mixer.positionFrames();
  assert.deepEqual(e.events, ['play', 'ended']);
  // 終わりの直前の一時停止
  const e2 = await mk();
  e2.mixer.setSpeed(1.5);
  e2.mixer.play();
  const Fn = LS + FADE + Math.floor((N - 1000) / 1.5);
  adv(e2, Fn);
  assert.equal(e2.mixer.pause(), true);
  assert.deepEqual(e2.events, ['play', 'ended']);
  assert.equal(e2.mixer.state, 'stopped'); assert.equal(e2.mixer.positionFrames(), 0);
  assert.equal(e2.timers.list.length, 0);
});

// ---------------- 音量とミュート ----------------

test('[D9] 伸縮の道でも、パートの音量・ミュート・全体の音量は伸縮ノードの後ろで、すぐ効く。経路は 4 パート各 2 本（ゲート → splitter → merger → パート → 全体 → 出口）', async () => {
  const e = await mk();
  playAt(e, 1.25);
  const paths = e.ctx.pathsToOut(e.node);
  assert.equal(paths.length, 8);
  const gate = e.mixer.stretchParts().gate;
  for (const p of paths) {
    assert.equal(p[1], gate); assert.equal(p[2], e.mixer._splitter); assert.equal(p[3].kind, 'merger');
    assert.ok(e.mixer._gains.includes(p[4])); assert.equal(p[5], e.mixer._master); assert.equal(p[6].kind, 'destination');
  }
  const cases = [[1, 1, 1, 1, 1], [1, 0, 0.5, 1, 0.8], [0, 0, 0, 1, 1], [0.25, 1, 0, 0.5, 2]];
  for (const [a, b, c, d, master] of cases) {
    e.mixer.setGain(0, a); e.mixer.setGain(1, b); e.mixer.setGain(2, c); e.mixer.setGain(3, d); e.mixer.setMasterGain(master);
    const F = e.ctx.frame;
    adv(e, F + 20);
    for (let f = F; f < F + 20; f++) {
      const n = soundN(e, f);
      assert.notEqual(n, null);
      assert.ok(Math.abs(n - posAt(e, f)) <= 1, '音量 ' + [a, b, c, d, master] + ' でも音の位置は同じ');
    }
  }
  // ミュートした 4 本が全部 0 なら無音
  for (let p = 0; p < 4; p++) e.mixer.setGain(p, 0);
  const F = e.ctx.frame; adv(e, F + 10);
  assertSilent(e, F, F + 10, '全部ミュート');
  e.mixer.setGain(0, 1); e.mixer.setMasterGain(1);
  const F2 = e.ctx.frame; adv(e, F2 + 10);
  assertSoundIsPosition(e, F2, F2 + 10, '戻す');
});

// ---------------- 状態 A・C: 100% の道は今のまま ----------------

// 同じ操作列を流して、出口・音源の予定・知らせ・位置の記録を取る
function runPlain(e) {
  const rec = [];
  const m = e.mixer;
  const snap = (tag) => rec.push([tag, m.state, m.positionFrames(), e.ctx.frame]);
  m.setGain(1, 0.5); m.setMasterGain(0.7);
  m.play(); snap('play'); adv(e, 3000); snap('a');
  m.setGain(2, 0); m.seek(30000); adv(e, 9000); snap('seek');
  m.pause(); adv(e, 12000); snap('pause');
  m.play(); adv(e, 14000); m.seek(N - 500); adv(e, 20000); snap('end');
  m.play(); adv(e, 21000); m.stop(); adv(e, 22000); snap('stop');
  return rec;
}

test('[A][C] 100% の道: 口の無い混ぜ器と、用意の済んだ混ぜ器（setSpeed(1) を混ぜた同じ操作列）で、出口・音源の予定・知らせ・位置が全部同じ。伸縮の部品へは何も呼ばない', async () => {
  const a = await mk({ noFactory: true });
  const b = await mk();
  const ra = runPlain(a);
  // b は、操作の合間に速さ 100% の入口を呼ぶ（何も起きない事の確認）
  b.mixer.setSpeed(1);
  const rb = runPlain(b);
  b.mixer.setSpeed(1);
  assert.deepEqual(rb, ra);
  assert.deepEqual(b.events, a.events);
  assert.deepEqual(b.ctx.out.L, a.ctx.out.L);
  assert.deepEqual(b.ctx.out.R, a.ctx.out.R);
  const view = (e) => e.ctx.sources.map((s) => [s.startFrame, s.offsetSec, s.stopFrame, s.startCalls, s.stopCalls, s.outs.map((o) => o.dest.kind)]);
  assert.deepEqual(view(b), view(a));
  for (let i = 0; i < 5; i++) assert.deepEqual(b.ctx.gainNodes[i].history, a.ctx.gainNodes[i].history, 'GainNode ' + i);
  assert.equal(b.ctx.gainNodes.length, a.ctx.gainNodes.length + 1, '増えたのは、用意が作ったゲート 1 つだけ');
  assert.equal(b.node.calls.schedule.length, 0);
  assert.equal(b.mixer.stretchParts().gate.events.length, 0);
  assert.equal(b.timers.list.length, 0);
  assert.ok(view(b).every((v) => v[5].length <= 1));
});

test('[C1][C2][C4] 100% の道の再生・一時停止・シークは、絞りを使わない（音源は直につながる・GainNode を足さない）', async () => {
  const e = await mk();
  const gains = e.ctx.gainNodes.length;
  e.mixer.play(); adv(e, LEAD + 100);
  e.mixer.seek(20000); adv(e, LEAD + 3000);
  e.mixer.pause();
  assert.equal(e.ctx.gainNodes.length, gains);
  for (const s of e.ctx.sources) assert.ok(s.outs.length === 0 || s.outs[0].dest === e.mixer._splitter);
});

// ---------------- 曲を替える・捨てる時の、道の切り替えの持ち物の後片付け ----------------

test('[曲替え] 切り替えの途中（止める予定の古い音源が残っている）で clear・setSource しても、古い音源は今すぐ止まり、見張りは止まり、次の再生は直につながる 100% の道で、終わりも出ない', async () => {
  for (const how of ['clear', 'setSource']) {
    const e = await mk({ frames: 441000 });
    e.mixer.play(); adv(e, LEAD + 4000);
    e.mixer.setSpeed(0.5);
    const old = e.ctx.sources[0];
    assert.ok(old.stopFrame > e.ctx.frame);
    if (how === 'clear') e.mixer.clear();
    else e.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
    assert.equal(e.timers.list.length, 0);
    assert.equal(e.mixer.getSpeed(), 1);
    assert.equal(old.outs.length, 0, '古い音源は外れる');
    adv(e, e.ctx.frame + 20000);
    assert.equal(e.events.includes('ended'), false, 'ended は出ない');
    if (how === 'setSource') {
      e.mixer.play();
      const s = e.ctx.sources[e.ctx.sources.length - 1];
      assert.equal(s.outs[0].dest, e.mixer._splitter, '新しい曲の音源は直につながる');
    }
  }
});

test('[曲替え] 伸縮の道から 100% に戻って来た後の曲替えでも、音源の GainNode が残って次の曲に混ざらない', async () => {
  const e = await mk({ frames: 441000 });
  playAt(e, 1.5);
  e.mixer.setSpeed(1);
  adv(e, e.ctx.frame + 4000);
  e.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  e.mixer.play();
  const s = e.ctx.sources[e.ctx.sources.length - 1];
  assert.equal(s.outs[0].dest, e.mixer._splitter);
  assert.equal(e.mixer.getSpeed(), 1);
});

// ---------------- 入口の形 ----------------

test('[位置] どの速さでも、位置を聞く口（positionFrames・positionSeconds）・状態・frames は今と同じ形で答える', async () => {
  const e = await mk();
  playAt(e, 0.75);
  const f = e.mixer.positionFrames();
  assert.equal(typeof f, 'number');
  assert.equal(e.mixer.positionSeconds(), f / SR);
  assert.equal(e.mixer.state, 'playing');
  assert.equal(e.mixer.frames, N);
  assert.equal(e.mixer.sampleRate, SR);
  assert.equal(e.mixer.getSpeed(), 0.75);
  e.mixer.stop();
  assert.equal(e.mixer.state, 'stopped'); assert.equal(e.mixer.positionFrames(), 0);
  assert.deepEqual(e.events, ['play', 'stop']);
});

test('[停止] stop（伸縮の道）: 絞ってから止める。位置 0・無音・見張りは止まる。速さは保たれる', async () => {
  const e = await mk();
  playAt(e, 1.25);
  const F0 = e.ctx.frame;
  e.mixer.stop();
  const g = e.mixer.stretchParts().gate;
  assert.equal(e.ctx.gainAt(g, F0), 1); assert.equal(e.ctx.gainAt(g, F0 + FADE), 0);
  assert.deepEqual(lastSched(e), { output: (F0 + FADE) / SR, active: false });
  assertSmooth(g, e.ctx, F0, F0 + FADE, '停止の絞り');
  adv(e, F0 + FADE + 3000);
  assertSilent(e, F0 + FADE, F0 + FADE + 3000, '停止後');
  assert.equal(e.mixer.positionFrames(), 0);
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.getSpeed(), 1.25);
});

// ---------------- P2-3 F2: 止める予定の音源を全部つかむ・交差の和 ----------------

// 前の曲の音源が 1 本も鳴っていない・つながっていない（止める予定が今より先の物が残っていない）
// 全部の音源が、今以前に止まる。持ち物（_dying・_tail）は空で、今すぐ外されている（_src だった音源は、止めた知らせ onended で外れるので、つながりは見ない）
function assertNoOldSources(e, label, wasSrc) {
  assert.ok(e.ctx.sources.length > 0, label + ': 試験の前提: 音源がある');
  assert.equal(e.mixer._dying.length + e.mixer._tail.length, 0, label + ': 持ち物が空');
  for (const s of e.ctx.sources) {
    assert.ok(s.stopFrame !== null && s.stopFrame <= e.ctx.frame, label + ': 止める時刻が今以前 ' + s.stopFrame + ' vs ' + e.ctx.frame);
    if (s !== wasSrc) assert.equal(s.outs.length, 0, label + ': つながっていない');
  }
}
const OTHER_SONG = () => ({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });

for (const how of ['clear', 'setSource']) {
  test('[F2-1] 伸縮 → 100% の開始直後に一時停止 → 止める予定の時刻より前に ' + how + ': 前の曲の音源は 1 本も残らない', async () => {
    const e = await mk({ frames: 441000 });
    playAt(e, 1.5);
    e.mixer.setSpeed(1);
    adv(e, e.ctx.frame + 10);
    assert.equal(e.mixer.pause(), true);
    const live = e.ctx.sources.filter((s) => s.stopFrame !== null && s.stopFrame > e.ctx.frame);
    assert.ok(live.length > 0, '試験の前提: 止める予定が先にある音源が在る');
    if (how === 'clear') e.mixer.clear(); else e.mixer.setSource(OTHER_SONG());
    assertNoOldSources(e, how);
  });
}

test('[F2-1] 100% の側で seek の直後に setSource: 前の曲の音源は 1 本も残らない', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play(); adv(e, LEAD + 4000);
  e.mixer.seek(200000);
  const old = e.ctx.sources[0];
  assert.ok(old.stopFrame > e.ctx.frame, '試験の前提: 止める予定が先にある');
  const cur = e.mixer._src;
  e.mixer.setSource(OTHER_SONG());
  assert.equal(old.outs.length, 0, '止める予定を持っていた古い音源は、今すぐ外れる');
  assertNoOldSources(e, 'seek→setSource', cur);
});

test('[F2-1] 100% の側で pause の直後に setSource: 前の曲の音源は 1 本も残らない（止める予定が先にある時）', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play(); adv(e, LEAD + 4000);
  e.mixer.pause();
  const old = e.ctx.sources[0];
  assert.ok(old.stopFrame > e.ctx.frame, '試験の前提: 止める予定が先にある');
  e.mixer.setSource(OTHER_SONG());
  assertNoOldSources(e, 'pause→setSource');
});

test('[F2-1] stop の直後に setSource: 前の曲の音源は 1 本も残らない（100% の側・伸縮→100% の途中の両方）', async () => {
  const a = await mk({ frames: 441000 });
  a.mixer.play(); adv(a, LEAD + 4000);
  const curA = a.mixer._src;
  a.mixer.stop();
  a.mixer.setSource(OTHER_SONG());
  assertNoOldSources(a, '100% の stop', curA);
  const b = await mk({ frames: 441000 });
  playAt(b, 1.5);
  b.mixer.setSpeed(1);
  adv(b, b.ctx.frame + 10);
  b.mixer.stop();
  assert.ok(b.ctx.sources.some((s) => s.stopFrame !== null && s.stopFrame > b.ctx.frame), '試験の前提: 止める予定が先にある');
  b.mixer.setSource(OTHER_SONG());
  assertNoOldSources(b, '伸縮→100% の stop');
});

test('[F2-1] 止める予定の音源が自然に止まった後は、持ち物から外れる（_tail が溜まらない）', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play(); adv(e, LEAD + 4000);
  e.mixer.pause();
  assert.equal(e.mixer._tail.length, 1);
  adv(e, e.ctx.frame + 20000);
  assert.equal(e.mixer._tail.length, 0);
});

// 100% → 伸縮の切り替え（予定の時刻 Tb）の途中で 100% へ戻し、古い音源の止める時刻 Tb が、新しい入り（Tb2 〜 Tb2 + FADE）の前・中・後のどれでも、和が 1
for (const kind of ['前', '中', '後']) {
  test('[F2-2] 100% → 伸縮の予定のすぐ前に 100% へ戻す（古い音源の止める時刻が入りの ' + kind + '）: 古い音源と新しい音源のゲインの和が、交差の区間の全部で 1', async () => {
    const e = await mk({ frames: 441000 });
    e.mixer.play(); adv(e, LEAD + 4000);
    const F0 = e.ctx.frame;
    e.mixer.setSpeed(0.5);
    const Tb = F0 + LS;
    const M = Math.max(LEAD, FADE);
    const F1 = kind === '前' ? Tb - M + 100 : kind === '中' ? Tb - M - Math.floor(FADE / 2) : Tb - M - FADE - 500;
    assert.ok(F1 > F0 && F1 < Tb, '試験の前提: 戻す時刻が予定より前');
    adv(e, F1);
    // F4 で期待を書き換えた: 途中に来た 100% への戻しは、交差で打ち切らずに待つ（前: 古い音源を新しい入りと交差させた）。前・中・後のどの位置でも、
    // 古い音源は予定どおり Tb で止まり、新しい音源は途中が終わった所（Tb）でだけ作る。止める予定の音源は終始 1 本
    assert.equal(e.mixer.setSpeed(1), Mixer.SPEED_RESULT.PENDING);
    assert.equal(e.ctx.sources.length, 1, '新しい音源は作らない');
    const old = e.ctx.sources[0];
    assert.equal(old.stopFrame, Tb, '古い音源の止める時刻は替えない');
    assert.equal(e.ctx.gainAt(old.outs[0].dest, Tb), 0, '古い音源は止まる時刻までに絞り切っている');
    adv(e, Tb);
    e.timers.fire();
    assert.equal(e.ctx.sources.length, 2, '途中が終わった所で 1 回だけ戻す');
    const Tb2 = e.T.startFrame;
    assert.ok(Tb2 >= Tb);
    assert.equal(e.ctx.sources.filter((s) => s.stopFrame !== null && s.stopFrame > e.ctx.frame).length, 0, '止める予定の音源は残っていない');
    adv(e, Tb2 + FADE + 6000);
    assertSoundIsPosition(e, Tb2 + FADE + 5, Tb2 + FADE + 6000, '戻した後。途切れず倍にならない');
  });
}
