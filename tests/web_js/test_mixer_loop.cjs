// mixer.js の StemMixer が、区間と繰り返し（P2-4）を実際の音（100% の道の音源・伸縮の部品への予定）へ当てる所（段 A2a）の窓なしの試験。
// 模型（FakeCtx・FakeBufferSource の loop・FakeStretchNode の loopStart/loopEnd）の上で、音の位置＝表示の位置を、出口の値から読んで見る。
// 時刻は試験が決める（ctx.advanceTo）。待つ時計も試験が握る。音の位置は rampBuffer の値から一意に読める（decodeN）。期待は実装の式を写さず、整数で別に出す。
// 題の頭: a-1 繰り返し／a-2 区間／A2a-3 鳴っている最中の操作／A2a-4 部品への予定の戻り先の明示／入口。
// 速さ 1 は 100% の道（音源の loop）、0.8・1.2 は伸縮の道（予定の loopStart・loopEnd）。
// この段では見ない物（A2b）: 切り替えの途中に印を替えた時の後追い・曲替え／閉じる／故障／一時停止／停止の後始末。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, rampBuffer, FakeCtx, makeStretchFactory, kOf, decodeN } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const FADE = Math.ceil(C.speed_fade_sec * SR);
const RATES = [1, 0.8, 1.2];
const STRETCH_RATES = [0.8, 1.2];
const rname = (r) => (r === 1 ? '100%の道' : '伸縮の道 r=' + r);

function makeTimers(ctx) {
  const t = { list: [], n: 0 };
  t.set = (fn, ms) => { const id = ++t.n; t.list.push({ id, fn, ms, due: ctx.frame + ms * SR / 1000 }); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  return t;
}

// r = 1 なら 100% の道。それ以外は、用意を済ませて速さを選んだ状態（止まっている）
async function mk(r) {
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory();
  const events = [];
  const timers = makeTimers(ctx);
  const mixer = new Mixer(ctx, {
    onStateChange: (s, why) => events.push(why), yieldTurn: () => Promise.resolve(), stretchPrep: { chunkSec: 0.5 }, timer: timers, createStretch: fac.create,
  });
  mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  assert.equal(await mixer.prepareSpeed(), 'ready');
  events.length = 0;
  if (r !== 1) assert.equal(mixer.setSpeed(r), 'applied');
  return { ctx, fac, mixer, events, timers, T: mixer.transport, node: fac.nodes[0], r };
}

const adv = (e, f) => e.ctx.advanceTo(f);
const posAt = (e, F) => e.T.positionAt(F / SR);
const count = (e, why) => e.events.filter((x) => x === why).length;

function fireDue(e) {
  for (;;) {
    const x = e.timers.list.find((t) => t.due <= e.ctx.frame + 1e-9);
    if (!x) return;
    e.timers.list = e.timers.list.filter((t) => t !== x);
    x.fn();
  }
}
// 目標のフレームまで、小刻みに進めながら、待つ時計の予定が来たら鳴らす
function run(e, target) {
  while (e.ctx.frame < target) { adv(e, Math.min(target, e.ctx.frame + 50)); fireDue(e); }
}
function soundN(e, F) {
  const L = e.ctx.out.L[F];
  if (!(L > 0)) return null;
  return decodeN(L, kOf(e.mixer.getGains()) * e.mixer.getMasterGain());
}
// f0 以上 f1 未満の全フレームで、音の位置＝表示の位置（既存の assertSoundIsPosition と同じ見方・同じ許容 1 フレーム）。
// skipAbove: その位置を 1 フレーム以上越えた所は見ない（曲の終わりの手前で四捨五入が入れ物の外へ出る 1 フレームの穴）
function assertSound(e, f0, f1, label, skipAbove) {
  for (let F = f0; F < f1; F++) {
    const p = posAt(e, F);
    if (skipAbove !== undefined && p > skipAbove - 1) continue;
    const n = soundN(e, F);
    assert.notEqual(n, null, label + ': 音が出ている F=' + F);
    assert.ok(Math.abs(n - p) <= 1, label + ': 音の位置 ' + n + ' = 表示の位置 ' + p + ' F=' + F);
  }
}
// 区間 [a, b) を、止まっている間に置く（位置は 0 へ戻す）
function placeSection(e, a, b) {
  e.mixer.seek(a); e.mixer.setMarkA();
  e.mixer.seek(b); e.mixer.setMarkB();
  e.mixer.seek(0);
  const i = e.mixer.sectionInfo();
  assert.equal(i.a, a); assert.equal(i.b, b); assert.equal(i.valid, true);
}
// 再生を始めて、道の切り替えの絞りが済み、始まりの区間が鳴り始めた後まで進める。返り: 始めの S（音が鳴り始める時刻）
function startPlay(e) {
  assert.equal(e.mixer.play(), true);
  const S = e.T.startFrame;
  run(e, S + (e.r === 1 ? 0 : FADE) + 2000);
  return S;
}
const lastActive = (e) => { const l = e.node.calls.schedule.filter((c) => c.active); return l[l.length - 1]; };
const lastSource = (e) => e.ctx.sources[e.ctx.sources.length - 1];

// ---------------- a-1 繰り返し ----------------

for (const r of RATES) {
  test('[a-1][' + rname(r) + '] 繰り返し入: 曲の終わりを越えて 2 周以上鳴り、ended が出ず、playing のまま。終わりの時計も掛からない', async () => {
    const e = await mk(r);
    e.mixer.setRepeat(true);
    assert.equal(e.mixer.sectionInfo().repeat, true);
    assert.equal(e.mixer.play(), true);
    const S = e.T.startFrame;
    const end = S + Math.ceil(2.4 * N / r) + FADE;
    run(e, end);
    assert.equal(e.mixer.state, 'playing');
    assert.equal(count(e, 'ended'), 0, 'ended は出ない');
    assert.ok(e.ctx.frame - S > 2 * N / r, '2 周以上の時間が経った');
    assert.equal(e.timers.list.length, 0, '終わりの時計は掛からない');
    const p = e.mixer.positionFrames();
    assert.ok(p >= 0 && p < N, '位置は曲の中 ' + p);
    assertSound(e, S + (r === 1 ? 0 : FADE) + 2, e.ctx.frame, 'r=' + r, N);
    if (r === 1) {
      const s = e.ctx.sources.filter((x) => x.loop);
      assert.equal(s.length, 1);
      assert.equal(s[0].loopStart, 0); assert.equal(s[0].loopEnd, N / SR);
      assert.equal(e.ctx.sources.length, 1, '音源は 1 本のまま');
    } else {
      assert.equal(lastActive(e).loopStart, 0); assert.equal(lastActive(e).loopEnd, N / SR);
    }
  });

  test('[a-1][' + rname(r) + '] 繰り返し切（既定）: 今まで通り、曲の終わりで止まり ended が 1 回出る', async () => {
    const e = await mk(r);
    assert.equal(e.mixer.sectionInfo().repeat, false);
    assert.equal(e.mixer.play(), true);
    const S = e.T.startFrame;
    run(e, S + Math.ceil(N / r) + FADE + 3000);
    assert.equal(count(e, 'ended'), 1);
    assert.equal(e.mixer.state, 'stopped');
    assert.equal(e.mixer.positionFrames(), 0);
    assert.equal(e.ctx.sources.filter((x) => x.loop).length, 0, 'loop の音源は作らない');
    if (r !== 1) for (const c of e.node.calls.schedule.filter((x) => x.active)) { assert.equal(c.loopStart, 0); assert.equal(c.loopEnd, 0); }
  });
}

// ---------------- a-2 区間 ----------------

const SEC_A = 20000;
const SEC_B = 50000;

for (const r of RATES) {
  test('[a-2][' + rname(r) + '] 区間が有効: B を越えて 3 周以上鳴らし、音の位置＝表示の位置＝ positionFrames()。B 以上へは出ない。ended は出ない', async () => {
    const e = await mk(r);
    placeSection(e, SEC_A, SEC_B);
    e.mixer.setRepeat(false);   // 区間が有効なら、繰り返しの入・切は効かない（切のまま）
    assert.equal(e.mixer.play(), true);
    const S = e.T.startFrame;
    const lap = Math.ceil((SEC_B - SEC_A) / r);
    const end = S + Math.ceil(SEC_B / r) + 3 * lap + 4000;
    run(e, end);
    assert.equal(e.mixer.state, 'playing');
    assert.equal(count(e, 'ended'), 0);
    assert.equal(e.timers.list.length, 0, '終わりの時計は掛からない');
    assertSound(e, S + (r === 1 ? 0 : FADE) + 2, e.ctx.frame, 'r=' + r);
    const p = e.mixer.positionFrames();
    assert.equal(p, e.T.positionAt(e.ctx.currentTime), 'positionFrames は表示の位置');
    assert.ok(p >= SEC_A && p < SEC_B, '位置は区間の中 ' + p);
    for (let F = S; F < e.ctx.frame; F += 997) assert.ok(posAt(e, F) < SEC_B, '位置は B を越えない F=' + F);
    // 3 周以上（B を 3 回以上通り過ぎた）: 経過した出力の長さで確かめる
    assert.ok((e.ctx.frame - S) * r >= SEC_B + 3 * (SEC_B - SEC_A), '3 周以上');
    if (r === 1) {
      const loops = e.ctx.sources.filter((x) => x.loop);
      assert.equal(loops.length, 1);
      assert.equal(loops[0].loopStart, SEC_A / SR); assert.equal(loops[0].loopEnd, SEC_B / SR);
    } else {
      assert.equal(lastActive(e).loopStart, SEC_A / SR); assert.equal(lastActive(e).loopEnd, SEC_B / SR);
    }
  });
}

// ---------------- A2a-3 鳴っている最中の操作 ----------------

for (const r of RATES) {
  test('[A2a-3][' + rname(r) + '] 鳴っている最中に A・B を置く: 音の側が新しい戻り先に替わり、替わる前後で音の位置＝表示の位置。A だけ・B だけでは音は替わらない', async () => {
    const e = await mk(r);
    const S = startPlay(e);
    const F0 = e.ctx.frame;
    const srcN = e.ctx.sources.length; const schedN = e.node.calls.schedule.length;
    e.mixer.setMarkA();
    const A = e.T.markA;
    assert.equal(count(e, 'section'), 1, '知らせが 1 回');
    assert.equal(e.ctx.sources.length, srcN, 'A だけでは音源を作らない');
    assert.equal(e.node.calls.schedule.length, schedN, 'A だけでは予定を足さない');
    assert.equal(e.mixer.sectionInfo().valid, false);
    run(e, e.ctx.frame + Math.ceil(e.T.sectionMinFrames / r) + 3000);
    e.mixer.setMarkB();
    const B = e.T.markB;
    assert.ok(B - A >= e.T.sectionMinFrames);
    assert.equal(e.mixer.sectionInfo().valid, true);
    assert.equal(count(e, 'section'), 2);
    if (r === 1) {
      assert.equal(e.ctx.sources.length, srcN + 1, '新しい音源');
      assert.equal(lastSource(e).loop, true);
      assert.equal(lastSource(e).loopStart, A / SR); assert.equal(lastSource(e).loopEnd, B / SR);
    } else {
      assert.equal(e.node.calls.schedule.length, schedN + 1, '予定が 1 つ増える');
      assert.equal(lastActive(e).loopStart, A / SR); assert.equal(lastActive(e).loopEnd, B / SR);
    }
    const lap = Math.ceil((B - A) / r);
    run(e, e.ctx.frame + 3 * lap + 6000);
    assert.equal(e.mixer.state, 'playing');
    assert.equal(count(e, 'ended'), 0);
    assertSound(e, F0, e.ctx.frame, 'A・B を置く 替わる前後');
    const p = e.mixer.positionFrames();
    assert.ok(p >= A && p < B, '位置は新しい区間の中 ' + p);
    assert.ok(S > 0);
  });

  test('[A2a-3][' + rname(r) + '] 区間を消す: 戻り先が無くなり、前後で音の位置＝表示の位置。前の戻りは残らない', async () => {
    const e = await mk(r);
    placeSection(e, SEC_A, SEC_B);
    startPlay(e);
    run(e, e.ctx.frame + 3000);
    const F0 = e.ctx.frame;
    const srcN = e.ctx.sources.length;
    const n0 = count(e, 'section');
    e.mixer.clearSection();
    assert.equal(count(e, 'section'), n0 + 1);
    assert.equal(e.mixer.sectionInfo().a, null); assert.equal(e.mixer.sectionInfo().b, null);
    if (r === 1) {
      assert.equal(e.ctx.sources.length, srcN + 1);
      assert.equal(lastSource(e).loop, false, '新しい音源は loop しない');
    } else {
      assert.equal(lastActive(e).loopStart, 0); assert.equal(lastActive(e).loopEnd, 0);
      const seg = e.node._segs[e.node._segs.length - 1];
      assert.equal(seg.loopStartSec, 0); assert.equal(seg.loopEndSec, 0);
    }
    run(e, e.ctx.frame + 9000);
    assertSound(e, F0, e.ctx.frame, '区間を消す 前後');
    assert.equal(count(e, 'ended'), 0);
    assert.equal(e.mixer.state, 'playing');
  });

  test('[A2a-3][' + rname(r) + '] 繰り返しを入れる・切る: 入で終わりを越えて続き（ended なし）、切で今まで通り曲の終わりで止まる。前後で音の位置＝表示の位置', async () => {
    const e = await mk(r);
    startPlay(e);
    const F0 = e.ctx.frame;
    e.mixer.setRepeat(true);
    assert.equal(count(e, 'section'), 1);
    if (r === 1) { assert.equal(lastSource(e).loop, true); assert.equal(lastSource(e).loopStart, 0); assert.equal(lastSource(e).loopEnd, N / SR); }
    else { assert.equal(lastActive(e).loopStart, 0); assert.equal(lastActive(e).loopEnd, N / SR); }
    run(e, F0 + Math.ceil(1.3 * N / r) + 3000);   // 本来なら曲が終わっている時刻を越える
    assert.equal(e.mixer.state, 'playing', '曲の終わりを越えても鳴っている');
    assert.equal(count(e, 'ended'), 0);
    assert.equal(e.timers.list.length, 0);
    assertSound(e, F0, e.ctx.frame, '繰り返しを入れる 前後', N);
    const F1 = e.ctx.frame;
    e.mixer.setRepeat(false);
    assert.equal(count(e, 'section'), 2);
    run(e, F1 + Math.ceil(1.2 * N / r) + 6000);
    assert.equal(count(e, 'ended'), 1, '切にした後は曲の終わりで止まる');
    assert.equal(e.mixer.state, 'stopped');
  });
}

// ---------------- A2a-4 伸縮の部品への予定の戻り先の明示 ----------------

for (const r of STRETCH_RATES) {
  test('[A2a-4][' + rname(r) + '] 部品へ渡した予定の全部（active: true）に loopStart・loopEnd がある。戻り無しは 0・0。区間を消した後に前の戻りが残らない', async () => {
    const e = await mk(r);
    e.mixer.play();                      // 戻り無しで始まる
    run(e, e.T.startFrame + FADE + 2000);
    e.mixer.seek(5000);                  // シーク（戻り無し）
    run(e, e.T.startFrame + FADE + 2000);   // 切り替えの途中を抜けるまで
    e.mixer.setMarkA(); const A = e.T.markA;
    run(e, e.ctx.frame + Math.ceil(e.T.sectionMinFrames / r) + 3000);
    e.mixer.setMarkB(); const B = e.T.markB;
    run(e, e.ctx.frame + 5000);
    assert.equal(lastActive(e).loopStart, A / SR); assert.equal(lastActive(e).loopEnd, B / SR);
    e.mixer.seek(A + 100);               // 区間の中へのシーク（戻り先つき）
    assert.equal(lastActive(e).loopStart, A / SR); assert.equal(lastActive(e).loopEnd, B / SR);
    run(e, e.T.startFrame + FADE + 2000);
    e.mixer.setSpeed(r === 0.8 ? 1.2 : 0.8);   // 速さを替える（区間は同じ）
    run(e, e.T.startFrame + FADE + 2000);
    assert.equal(lastActive(e).loopStart, A / SR); assert.equal(lastActive(e).loopEnd, B / SR);
    e.mixer.clearSection();
    run(e, e.ctx.frame + 5000);
    assert.equal(lastActive(e).loopStart, 0); assert.equal(lastActive(e).loopEnd, 0);
    const seg = e.node._segs[e.node._segs.length - 1];
    assert.equal(seg.loopStartSec, 0); assert.equal(seg.loopEndSec, 0, '部品が持つ今の予定に前の戻りが残らない');
    const actives = e.node.calls.schedule.filter((c) => c.active);
    assert.ok(actives.length >= 6);
    for (const c of actives) {
      assert.equal(typeof c.loopStart, 'number', '全部の予定に loopStart');
      assert.equal(typeof c.loopEnd, 'number', '全部の予定に loopEnd');
    }
  });
}

// ---------------- 入口 ----------------

test('[入口] 入れ物が無い時: 繰り返しは覚える（曲を開いたら効く）・印は no_source。止まっている時の操作は音に触らない', async () => {
  const e = await mk(1);
  e.mixer.clear();
  e.events.length = 0;
  e.mixer.setRepeat(true);
  assert.equal(e.mixer.sectionInfo().repeat, true);
  assert.throws(() => e.mixer.setMarkA(), (x) => x.code === 'no_source');
  assert.throws(() => e.mixer.setMarkB(), (x) => x.code === 'no_source');
  e.mixer.clearSection();
  e.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
  e.events.length = 0;
  const srcN = e.ctx.sources.length;
  e.mixer.seek(SEC_A); e.mixer.setMarkA();
  e.mixer.seek(SEC_B); e.mixer.setMarkB();
  assert.equal(e.ctx.sources.length, srcN, '止まっている間は音源を作らない');
  assert.equal(e.mixer.state, 'stopped');
  assert.ok(count(e, 'section') >= 2);
  assert.equal(e.mixer.sectionInfo().valid, true);
  assert.equal(e.mixer.sectionInfo().repeat, true, '繰り返しの好みは曲を開いても残る');
});

// ================= 段 A2b: 切り替えの途中に替えた印の後追い・後始末 =================
// 題の頭: A2b-1 途中に替えた印が、途中の後に 1 回だけ合う／A2b-2 速さの待ちと区間の待ち／a-6 曲替え・閉じる／a-8 速さの切り替え・一時停止・停止・故障／A2b-9 曲の終わり
const R = Mixer.SPEED_RESULT;
const liveLoops = (e) => e.ctx.sources.filter((s) => s.loop && s.startFrame !== null && !(s.stopFrame !== null && s.stopFrame <= e.ctx.frame));
// 音の側が持つ戻り先（最後に作った音源／最後に鳴らす予定にした予定）。無ければ null
function loopOf(e) {
  if (e.T.stretch) {
    const c = lastActive(e);
    return c.loopEnd > c.loopStart ? { a: Math.round(c.loopStart * SR), b: Math.round(c.loopEnd * SR) } : null;
  }
  const s = lastSource(e);
  return s.loop ? { a: Math.round(s.loopStart * SR), b: Math.round(s.loopEnd * SR) } : null;
}
const addedCount = (e, src0, sch0) => (e.ctx.sources.length - src0) + e.node.calls.schedule.slice(sch0).filter((c) => c.active).length;
// 後始末の確かめ: 戻り続ける音源が無い・止める予定の音源が溜まらない・部品の鳴る予定が無い・待ちの時計が無い・出口が無音
// faulted: 壊れた部品は外されて命令を当てられない（P2-3 F1）ので、部品の予定は見ない（出口が無音である事で見る）
function assertQuiet(e, label, faulted) {
  run(e, e.ctx.frame + 20000);
  assert.equal(liveLoops(e).length, 0, label + ': 戻りを持つ音が鳴っていない');
  assert.equal(e.mixer._dying.length, 0, label + ': _dying が空');
  assert.equal(e.mixer._tail.length, 0, label + ': _tail が空');
  assert.equal(e.timers.list.length, 0, label + ': 待ちの時計が無い');
  if (e.r !== 1 && !faulted) assert.equal(e.node._soundingAt(e.ctx.frame + 10 * SR), false, label + ': 部品の鳴る予定が無い');
  for (let F = e.ctx.frame - 5000; F < e.ctx.frame; F++) assert.ok(!(e.ctx.out.L[F] > 0), label + ': 無音 F=' + F);
}

// ---- A2b-1 切り替えの途中に印・繰り返しを替える ----
const ENTRIES = ['play', 'seek', 'rate'];
const OPS = {
  repeat: { pre: () => {}, pos: 0, op: (e) => e.mixer.setRepeat(true), want: () => ({ a: 0, b: N }) },
  clear: { pre: (e) => placeSection(e, SEC_A, SEC_B), pos: 0, op: (e) => e.mixer.clearSection(), want: () => null },
  markA: { pre: (e) => placeSection(e, SEC_A, SEC_B), pos: 0, op: (e) => e.mixer.setMarkA(), want: (e) => ({ a: e.T.markA, b: SEC_B }) },
  markB: { pre: (e) => { e.mixer.seek(0); e.mixer.setMarkA(); }, pos: 30000, op: (e) => e.mixer.setMarkB(), want: (e) => ({ a: 0, b: e.T.markB }) },
};
function enter(e, entry, pos) {
  e.mixer.seek(pos);
  if (entry === 'play') { assert.equal(e.mixer.play(), true); return; }
  startPlay(e);
  if (entry === 'seek') e.mixer.seek(pos === 0 ? 5000 : 40000);   // 印を置く位置が、前でも後でも最小の長さ以上離れる所へ
  else assert.equal(e.mixer.setSpeed(e.r === 1 ? 0.8 : (e.r === 0.8 ? 1.2 : 0.8)), 'applied');
}

for (const r of RATES) for (const entry of ENTRIES) for (const name of Object.keys(OPS)) {
  test('[A2b-1][' + rname(r) + '][途中=' + entry + '][' + name + '] 途中に替えた印・繰り返しは、途中が終わった所で 1 回だけ合い、その後の音の位置＝表示の位置', async () => {
    const o = OPS[name];
    const e = await mk(r);
    o.pre(e);
    enter(e, entry, o.pos);
    const Sop = e.T.startFrame;
    assert.equal(e.T.switching(e.ctx.currentTime), true, '切り替えの途中');
    const src0 = e.ctx.sources.length; const sch0 = e.node.calls.schedule.length;
    const before = loopOf(e);
    const nSec = count(e, 'section');
    o.op(e);
    if (name === 'markA' || name === 'markB') assert.equal(e.mixer.sectionInfo().valid, true);
    assert.equal(e.T.loopDirty, true, '途中なので待ちが立つ');
    assert.equal(addedCount(e, src0, sch0), 0, '途中の間は音に触らない');
    assert.deepEqual(loopOf(e), before, '途中の間は音の戻り先は替わらない');
    assert.equal(e.timers.list.length, 1, '途中の終わりに時計が掛かる（1 本）');
    assert.equal(count(e, 'section'), nSec + 1);
    run(e, Sop + FADE + 20000);
    const want = o.want(e);
    assert.equal(addedCount(e, src0, sch0), 1, '音の側は 1 回だけ合う');
    assert.equal(e.T.loopDirty, false);
    assert.deepEqual(loopOf(e), want, '音の戻り先＝望む状態');
    assert.deepEqual(e.T.loop, want);
    assert.equal(e.timers.list.length, want === null && e.T.stretch ? 1 : 0, '待ちの時計は残らない（終わりの見張りだけ）');
    assert.equal(e.mixer.state, 'playing');
    assert.equal(count(e, 'ended'), 0);
    assertSound(e, Sop + FADE + 2, e.ctx.frame, name + ' 途中の後', N);
    run(e, e.ctx.frame + 2000);
    assert.equal(addedCount(e, src0, sch0), 1, 'その後は増えない');
  });
}

// 途中の間に、置く→消すを重ねて、望む状態が元と同じになった時は、音に触らず待ちだけが消える
for (const r of RATES) {
  test('[A2b-1][' + rname(r) + '] 途中に繰り返しを入れて切った（望む状態が元と同じ）: 音は 1 回も合わせず、待ちの時計も残らない', async () => {
    const e = await mk(r);
    e.mixer.play();
    const Sop = e.T.startFrame;
    const src0 = e.ctx.sources.length; const sch0 = e.node.calls.schedule.length;
    e.mixer.setRepeat(true); e.mixer.setRepeat(false);
    run(e, Sop + FADE + 20000);
    assert.equal(addedCount(e, src0, sch0), 0);
    assert.equal(e.T.loopDirty, false);
    assert.equal(e.timers.list.length, e.T.stretch ? 1 : 0, '待ちの時計は残らない');
    assert.equal(loopOf(e), null);
  });
}

// ---- A2b-2 速さの待ちと区間の待ちが両方在る ----
for (const r of RATES) for (const fin of RATES.filter((x) => x !== r)) {
  const m = RATES.find((x) => x !== r && x !== fin);
  test('[A2b-2][' + rname(r) + ' → ' + m + ' の途中に 繰り返し入 と 速さ ' + fin + ' の選び] 区間 → 速さ の順で 1 回ずつ当たり、最後の速さ・戻り先は望む状態・待ちの時計は残らない', async () => {
    const e = await mk(r);
    startPlay(e);
    assert.equal(e.mixer.setSpeed(m), 'applied');
    const Sop = e.T.startFrame;
    const src0 = e.ctx.sources.length; const sch0 = e.node.calls.schedule.length;
    e.mixer.setRepeat(true);
    assert.equal(e.mixer.setSpeed(fin), R.PENDING);
    assert.equal(e.T.loopDirty, true);
    assert.equal(addedCount(e, src0, sch0), 0, '途中の間は音に触らない');
    assert.equal(e.timers.list.length, 1, '時計は 1 本（速さの待ちと同じ）');
    run(e, Sop + 3 * FADE + 40000);
    // 新しく始まった物を時刻の順に並べる（100% の音源は速さ 1、部品の予定は rate）
    const items = e.ctx.sources.slice(src0).map((s) => ({ t: s.startFrame, rate: 1, loop: s.loop ? { a: Math.round(s.loopStart * SR), b: Math.round(s.loopEnd * SR) } : null }))
      .concat(e.node.calls.schedule.slice(sch0).filter((c) => c.active).map((c) => ({ t: Math.round(c.output * SR), rate: c.rate, loop: c.loopEnd > c.loopStart ? { a: Math.round(c.loopStart * SR), b: Math.round(c.loopEnd * SR) } : null })))
      .sort((x, y) => x.t - y.t);
    assert.equal(items.length, 2, '区間と速さが 1 回ずつ');
    assert.equal(items[0].rate, m, '先は区間（そのときの速さのまま）');
    assert.deepEqual(items[0].loop, { a: 0, b: N });
    assert.equal(items[1].rate, fin, '後は速さ');
    assert.deepEqual(items[1].loop, { a: 0, b: N }, '速さを替えても戻り先は望む状態');
    assert.ok(items[1].t > items[0].t, '速さは区間の途中が終わった後');
    assert.equal(e.mixer.getSpeed(), fin);
    assert.equal(e.T.rate, fin);
    assert.equal(e.T.loopDirty, false);
    assert.equal(e.timers.list.length, 0, '待ちの時計は残らない');
    assert.equal(count(e, 'ended'), 0);
    assert.equal(e.mixer.state, 'playing');
    assertSound(e, e.ctx.frame - 8000, e.ctx.frame, '最後の状態', N);
  });
}

// ---- a-6 曲替え・閉じる ----
const OTHER_SPEED = (r) => (r === 1 ? 0.8 : (r === 0.8 ? 1.2 : 0.8));
for (const r of RATES) for (const how of ['setSource', 'clear']) for (const st of ['鳴っている', '途中に区間の待ちと速さの待ち', '区間を替えた直後（古い音源が止まる前）']) {
  if (st.startsWith('区間を替えた') && r !== 1) continue;
  test('[a-6][' + rname(r) + '][' + how + '][' + st + '] 区間が消え、音源が全部止まって外れ、部品の予定と待ちの時計が残らない。繰り返しの入は残る', async () => {
    const e = await mk(r);
    placeSection(e, SEC_A, SEC_B);
    e.mixer.setRepeat(true);
    startPlay(e);
    run(e, e.ctx.frame + 3000);
    assert.equal(liveLoops(e).length, r === 1 ? 1 : 0, '戻りを持つ音源が鳴っている（100% の道）');
    if (st.startsWith('区間を替えた')) {
      e.mixer.setMarkA();   // 100% の道の始め直し: 古い音源は、止める予定の時刻まで残る
      assert.ok(e.mixer._tail.length + e.mixer._dying.length >= 1, '古い音源が止める予定を待っている');
    } else if (st !== '鳴っている') {
      assert.equal(e.mixer.setSpeed(OTHER_SPEED(r)), 'applied');
      e.mixer.clearSection();
      assert.equal(e.T.loopDirty, true);
      assert.equal(e.mixer.setSpeed(r === 1 ? 1.2 : 1), R.PENDING);
      assert.equal(e.timers.list.length, 1);
    }
    if (how === 'setSource') e.mixer.setSource({ buffer: rampBuffer(N, SR), frames: N, sampleRate: SR });
    else e.mixer.clear();
    const i = e.mixer.sectionInfo();
    assert.equal(i.a, null); assert.equal(i.b, null); assert.equal(i.valid, false);
    assert.equal(i.repeat, true, '繰り返しの入・切は残る');
    assert.equal(e.T.loopDirty, false);
    assert.equal(e.mixer.state, how === 'setSource' ? 'stopped' : 'empty');
    assert.equal(e.timers.list.length, 0, '待ちの時計が残らない');
    assert.equal(liveLoops(e).length, 0, '今すぐ（止める予定の時刻を待たずに）戻りを持つ音源が全部止まっている');
    const src0 = e.ctx.sources.length; const sch0 = e.node.calls.schedule.length;
    assertQuiet(e, how + '/' + st);
    assert.equal(e.ctx.sources.length, src0, '後から音源を作らない');
    assert.equal(e.node.calls.schedule.length, sch0, '後から予定を足さない（待っていた速さの切り替えは新しい曲に起きない）');
    if (how === 'setSource') {
      // 前の曲の音が混ざらない: 新しい曲を鳴らして、音の位置＝表示の位置（繰り返し入は残っているので戻り先は曲全体）
      if (r !== 1) assert.equal(e.mixer.getSpeed(), 1, '新しい曲は 100%');
      e.r = 1;
      assert.equal(e.mixer.play(), true);
      assert.equal(e.timers.list.length, 0, '前の曲の待ちが新しい曲の再生に時計を掛けない（100% の道・繰り返し入）');
      const S = e.T.startFrame;
      run(e, S + 2000);
      assertSound(e, S + 2, e.ctx.frame, '新しい曲', N);
      assert.equal(loopOf(e) && loopOf(e).b, N);
    }
  });
}

// ---- a-8 区間の中で速さを替える ----
test('[a-8][100% → 80% → 120% → 100%] 区間が有効な時の速さの切り替え: 区間は同じ位置で戻り、音の位置＝表示の位置', async () => {
  const e = await mk(1);
  placeSection(e, SEC_A, SEC_B);
  e.mixer.seek(SEC_A + 500);
  assert.equal(e.mixer.play(), true);
  run(e, e.T.startFrame + 4000);
  for (const to of [0.8, 1.2, 1]) {
    assert.equal(e.mixer.setSpeed(to), 'applied');
    const Sx = e.T.startFrame;
    run(e, Sx + FADE + 3000);
    assert.equal(e.T.rate, to);
    assert.deepEqual(loopOf(e), { a: SEC_A, b: SEC_B }, 'rate=' + to + ' 戻り先は同じ');
    const F0 = e.ctx.frame;
    run(e, F0 + Math.ceil(1.6 * (SEC_B - SEC_A) / to));   // 1 周以上
    assertSound(e, F0, e.ctx.frame, 'rate=' + to, undefined);
    const p = e.mixer.positionFrames();
    assert.ok(p >= SEC_A && p < SEC_B, '位置は区間の中 ' + p);
    assert.equal(count(e, 'ended'), 0);
  }
  assert.equal(liveLoops(e).length, 1);
});

for (const r of RATES) {
  test('[a-8][' + rname(r) + '] 区間が有効な時の 一時停止・再開・停止: 戻りを持つ音・予定・時計が残らず、再開した位置は B 未満', async () => {
    const e = await mk(r);
    placeSection(e, SEC_A, SEC_B);
    e.mixer.seek(SEC_A + 100);
    assert.equal(e.mixer.play(), true);
    run(e, e.T.startFrame + Math.ceil(2.2 * (SEC_B - SEC_A) / r) + 3000);
    e.mixer.pause();
    assert.equal(e.mixer.state, 'paused');
    assertQuiet(e, '一時停止');
    const p = e.mixer.positionFrames();
    assert.ok(p >= SEC_A && p < SEC_B, '止まった位置は折りたたんだ値 ' + p);
    assert.equal(e.mixer.sectionInfo().valid, true, '印は残る');
    assert.equal(e.mixer.play(), true);
    const S = e.T.startFrame;
    run(e, S + (r === 1 ? 0 : FADE) + 2000);
    const F0 = e.ctx.frame;
    run(e, F0 + Math.ceil(1.3 * (SEC_B - SEC_A) / r));
    assertSound(e, F0, e.ctx.frame, '再開後');
    const q = e.mixer.positionFrames();
    assert.ok(q >= SEC_A && q < SEC_B, '再開後の位置 ' + q);
    assert.equal(liveLoops(e).length, r === 1 ? 1 : 0);
    e.mixer.stop();
    assert.equal(e.mixer.state, 'stopped');
    assertQuiet(e, '停止');
    assert.equal(count(e, 'ended'), 0);
    assert.equal(e.mixer.sectionInfo().valid, true, '停止の後も印は残る');
  });
}

for (const r of STRETCH_RATES) {
  test('[a-8][' + rname(r) + '] 故障の一時停止（processorerror の知らせ）: 戻る音・予定・時計が残らず、印と繰り返しの入は残る。再開した位置は B 未満で、100% の道で戻る', async () => {
    const e = await mk(r);
    placeSection(e, SEC_A, SEC_B);
    e.mixer.setRepeat(true);
    e.mixer.seek(SEC_A + 100);
    e.mixer.play();
    run(e, e.T.startFrame + FADE + Math.ceil(1.5 * (SEC_B - SEC_A) / r));
    e.node.onprocessorerror();
    assert.equal(e.mixer.state, 'paused');
    assert.equal(e.mixer.getSpeed(), 1);
    assertQuiet(e, '故障', true);
    const i = e.mixer.sectionInfo();
    assert.equal(i.a, SEC_A); assert.equal(i.b, SEC_B); assert.equal(i.repeat, true);
    const p = e.mixer.positionFrames();
    assert.ok(p >= SEC_A && p < SEC_B, '壊れた時の位置は折りたたんだ値 ' + p);
    e.r = 1;
    assert.equal(e.mixer.play(), true);
    const S = e.T.startFrame;
    run(e, S + 2000);
    assert.deepEqual(loopOf(e), { a: SEC_A, b: SEC_B });
    assertSound(e, S, e.ctx.frame, '故障の後の再開');
  });

  test('[a-8][' + rname(r) + '] 故障の一時停止（命令が投げる形）: 同じく戻る音・予定・時計が残らず、印と繰り返しの入は残る', async () => {
    const e = await mk(r);
    placeSection(e, SEC_A, SEC_B);
    e.mixer.setRepeat(true);
    e.mixer.seek(SEC_A + 100);
    e.mixer.play();
    run(e, e.T.startFrame + FADE + 6000);
    e.node.schedule = () => { throw new Error('壊れた'); };
    e.mixer.seek(SEC_A + 5000);   // 命令が投げる
    assert.equal(e.mixer.state, 'paused');
    assert.equal(e.mixer.getSpeed(), 1);
    assertQuiet(e, '故障（投げる）', true);
    const i = e.mixer.sectionInfo();
    assert.equal(i.a, SEC_A); assert.equal(i.b, SEC_B); assert.equal(i.repeat, true);
    const p = e.mixer.positionFrames();
    assert.ok(p >= SEC_A && p < SEC_B, '位置 ' + p);
  });
}

test('[a-8][途中に区間の待ちと速さの待ちが在る時に故障] 待ちは捨てられ、時計が残らず、その後に音は合わされない', async () => {
  const e = await mk(1);
  placeSection(e, SEC_A, SEC_B);
  startPlay(e);
  assert.equal(e.mixer.setSpeed(0.8), 'applied');
  e.mixer.clearSection();
  assert.equal(e.mixer.setSpeed(1.2), R.PENDING);
  assert.equal(e.T.loopDirty, true);
  e.node.onprocessorerror();
  assert.equal(e.mixer.state, 'paused');
  assert.equal(e.T.loopDirty, false);
  assert.equal(e.timers.list.length, 0);
  assert.equal(liveLoops(e).length, 0, '今すぐ（止める予定の時刻を待たずに）戻りを持つ音源が全部止まっている');
  const src0 = e.ctx.sources.length; const sch0 = e.node.calls.schedule.length;
  run(e, e.ctx.frame + 30000);
  assert.equal(e.ctx.sources.length, src0); assert.equal(e.node.calls.schedule.length, sch0);
  assert.equal(e.mixer.getSpeed(), 1);
  e.r = 1;
  assertQuiet(e, '待ちを捨てた故障', true);
  assert.equal(e.mixer.play(), true);
  assert.equal(e.timers.list.length, 0, '捨てた速さの待ちが、再開に時計を掛けない');
  run(e, e.T.startFrame + 3000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(loopOf(e), null, '再開は 100% の道（区間は消した後）');
});

// ---- A2b-9 曲の終わり（切の時）----
for (const r of RATES) {
  test('[A2b-9][' + rname(r) + '] 繰り返しを入れて切った後の曲の終わり: 止まり、戻りを持つ音・時計が残らない', async () => {
    const e = await mk(r);
    e.mixer.setRepeat(true);
    startPlay(e);
    run(e, e.ctx.frame + Math.ceil(1.2 * N / r));
    e.mixer.setRepeat(false);
    run(e, e.ctx.frame + Math.ceil(1.3 * N / r) + 6000);
    assert.equal(count(e, 'ended'), 1);
    assert.equal(e.mixer.state, 'stopped');
    assertQuiet(e, '曲の終わり');
  });
}
