// mixer.js の StemMixer の、切り替えの途中に来た速さの選びを重ねない所（P2-3 段 F4）の窓なしの試験。
// 「途中」＝切り替え（または再生開始・シーク）を予定してから、前の区間の音が止まり切り、新しい区間が鳴り始めるまで。
// 時刻は試験が決める（ctx.advanceTo）。待つ時計も試験が握り、予定の時刻（due）が来たら試験が鳴らす。待ち時間に頼らない。
// 「止める予定の 100% の音源」＝止める時刻が今より先で、まだ止まっていない音源（_dying と _tail の中身に当たる）。
// 題の頭の F4-n は、受け入れ条件の番号。状態の表（段 F4）の入口ごとに題の頭の記号が当たる。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, rampBuffer, FakeCtx, makeStretchFactory, kOf, decodeN } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const LEAD = Math.ceil(C.start_lead_sec * SR);
const FADE = Math.ceil(C.speed_fade_sec * SR);
const R = Mixer.SPEED_RESULT;
const MS = (ms) => Math.round(ms * SR / 1000);

function makeTimers(ctx) {
  const t = { list: [], n: 0 };
  t.set = (fn, ms) => { const id = ++t.n; t.list.push({ id, fn, ms, due: ctx.frame + ms * SR / 1000 }); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  return t;
}

async function mk(extra) {
  const x = extra || {};
  const ctx = new FakeCtx(SR);
  const fac = makeStretchFactory(x.facOpts);
  const events = []; const notes = [];
  const timers = makeTimers(ctx);
  const opts = {
    onStateChange: (s, r) => events.push(r), onSpeedChange: (r, info) => notes.push(r + ':' + info.rate),
    yieldTurn: () => Promise.resolve(), stretchPrep: { chunkSec: 0.5 }, timer: timers,
  };
  if (!x.noFactory) opts.createStretch = fac.create;
  const mixer = new Mixer(ctx, opts);
  const frames = x.frames || N;
  mixer.setSource({ buffer: rampBuffer(frames, SR), frames, sampleRate: SR });
  assert.equal(await mixer.prepareSpeed(), 'ready');
  events.length = 0; notes.length = 0;
  return { ctx, fac, mixer, events, notes, timers, T: mixer.transport, node: fac.nodes[0], frames, maxDying: 0 };
}

const adv = (e, f) => e.ctx.advanceTo(f);
const posAt = (e, F) => e.T.positionAt(F / SR);
const dyingCount = (e) => e.ctx.sources.filter((s) => s.stopFrame !== null && s.stopFrame > e.ctx.frame && !s.endedFired).length;
const changedCount = (e) => e.notes.filter((n) => n.startsWith('changed:')).length;

function fireDue(e) {
  for (;;) {
    const x = e.timers.list.find((t) => t.due <= e.ctx.frame + 1e-9);
    if (!x) return;
    e.timers.list = e.timers.list.filter((t) => t !== x);
    x.fn();
  }
}
function track(e) { e.maxDying = Math.max(e.maxDying, dyingCount(e)); assert.ok(dyingCount(e) <= 1, '止める予定の 100% の音源は多くても 1 本 F=' + e.ctx.frame + ' 本数=' + dyingCount(e)); }
// 目標のフレームまで、小刻みに進めながら、待つ時計の予定が来たら鳴らし、止める予定の音源の本数を数える
function run(e, target) {
  while (e.ctx.frame < target) { adv(e, Math.min(target, e.ctx.frame + 50)); fireDue(e); track(e); }
}
function soundN(e, F) {
  const L = e.ctx.out.L[F];
  if (!(L > 0)) return null;
  return decodeN(L, kOf(e.mixer.getGains()) * e.mixer.getMasterGain());
}
function assertSoundIsPosition(e, f0, f1, label) {
  for (let F = f0; F < f1; F++) {
    const n = soundN(e, F);
    assert.notEqual(n, null, label + ': 音が出ている F=' + F);
    assert.ok(Math.abs(n - posAt(e, F)) <= 1, label + ': 音の位置 ' + n + ' = 表示の位置 ' + posAt(e, F) + ' F=' + F);
  }
}
// 100% で再生が始まって落ち着いた所（用意は済み）
async function playing(extra) {
  const e = await mk(extra);
  e.mixer.play();
  adv(e, LEAD + 4000);
  return e;
}
// 最初の切り替え（100% → 0.5）を予定した所。途中に入っている。返り: 途中の終わり（区間の始め）
function startSwitch(e, r) {
  assert.equal(e.mixer.setSpeed(r === undefined ? 0.5 : r), R.APPLIED);
  assert.equal(e.T.switching(e.ctx.currentTime), true, '試験の前提: 途中に入っている');
  return e.T.startFrame;
}

test('[F4-1] 100%→80%→100%→80%→100% を 0・10・12・14 ミリ秒で選ぶ: 止める予定の音源は多くても 1 本。最後は 100%', async () => {
  const e = await playing({ frames: 441000 });
  const t0 = e.ctx.frame;
  const rs = [[0, 0.8], [10, 1], [12, 0.8], [14, 1]];
  for (const [ms, r] of rs) { run(e, t0 + MS(ms)); e.mixer.setSpeed(r); track(e); }
  run(e, t0 + 40000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.T.stretch, false);
  assert.equal(e.mixer.speedInfo().wanted, 1);
  assert.equal(e.timers.list.length, 0, '待つ時計は残らない');
  assert.ok(e.maxDying <= 1);
  assert.equal(e.mixer.state, 'playing');
});

test('[F4-1b] 80% を選んで、途中で 100%→80%→100% と細かく選んでも、止める予定の音源は多くても 1 本。重なりの組（2 本）が出ない', async () => {
  const e = await playing({ frames: 441000 });
  const t0 = e.ctx.frame;
  for (const [ms, r] of [[0, 0.8], [3, 1], [6, 0.8], [9, 1], [12, 0.8], [15, 1], [18, 0.8], [21, 1]]) { run(e, t0 + MS(ms)); e.mixer.setSpeed(r); track(e); }
  run(e, t0 + 40000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.ok(e.maxDying <= 1);
});

test('[F4-2] つまみの引きずり（16 ミリ秒ごとに 110→105→100→95→100→105→100）: 止める予定の音源は多くても 1 本。最後の値になり、切り替えの回数は選んだ回数より少ない', async () => {
  const e = await playing({ frames: 441000 });
  const t0 = e.ctx.frame;
  const seq = [1.1, 1.05, 1, 0.95, 1, 1.05, 1];
  seq.forEach((r, i) => { run(e, t0 + MS(16 * i)); e.mixer.setSpeed(r); track(e); });
  run(e, t0 + 60000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.speedInfo().wanted, 1);
  assert.ok(changedCount(e) < seq.length, '切り替えの回数 ' + changedCount(e) + ' < 選んだ回数 ' + seq.length);
  assert.equal(e.timers.list.length, 0);
  assert.ok(e.maxDying <= 1);
});

test('[F4-3] 途中に来た setSpeed は pending。speedInfo は wanted が最後に選んだ値・rate が進行中の値・prep は ready。進行中の値へ戻す選びは applied で、待ちを捨てる', async () => {
  const e = await playing({ frames: 441000 });
  startSwitch(e);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  let info = e.mixer.speedInfo();
  assert.equal(info.rate, 0.5); assert.equal(info.wanted, 0.75); assert.equal(info.prep, 'ready');
  assert.equal(e.mixer.setSpeed(1.25), R.PENDING);
  assert.equal(e.mixer.speedInfo().wanted, 1.25);
  // 進行中の値（0.5）へ戻した: applied（今のまま）。待っていた 1.25 は捨てる
  assert.equal(e.mixer.setSpeed(0.5), R.APPLIED);
  info = e.mixer.speedInfo();
  assert.equal(info.rate, 0.5); assert.equal(info.wanted, 0.5);
  const n = e.ctx.sources.length;
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 0.5, '待っていた選びは捨てたので、途中が終わっても切り替えない');
  assert.equal(e.T.stretch, true);
  assert.equal(e.ctx.sources.length, n);
  assert.equal(changedCount(e), 1, 'changed は最初の切り替えの 1 回だけ');
});

test('[F4-3b] 途中が終わった所で、待っていた速さへ 1 回だけ切り替わる（changed もその時に 1 回）。途中でなければ今までどおり直ちに切り替える', async () => {
  const e = await playing({ frames: 441000 });
  const S = startSwitch(e);
  assert.equal(changedCount(e), 1);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  assert.equal(changedCount(e), 1, '待っている間は changed を出さない');
  run(e, S - 1);
  assert.equal(e.mixer.getSpeed(), 0.5);
  run(e, S + 1);
  assert.equal(e.mixer.getSpeed(), 0.75);
  assert.equal(changedCount(e), 2);
  run(e, e.T.startFrame + FADE + 3000);
  assert.equal(e.timers.list.length, 1, '残るのは伸縮の道の終わりの見張りだけ（待ちの時計は無い）');
  assert.equal(e.timers.list[0].due > e.ctx.frame + MS(1000), true, '見張りの予定は曲の終わりの方（待ちの予定ではない）');
  // 途中が終わった後の選びは、待たずに直ちに切り替える
  assert.equal(e.mixer.setSpeed(1.25), R.APPLIED);
  assert.equal(e.mixer.getSpeed(), 1.25);
});

test('[F4-5] 待っていた切り替えの前後で、音の位置と表示の位置が連続（伸縮 → 伸縮・100% → 伸縮 → 100%）', async () => {
  {
    const e = await playing({ frames: 441000 });
    const F0 = e.ctx.frame;
    const S1 = startSwitch(e);
    run(e, F0 + 2000);
    e.mixer.setSpeed(0.75);
    run(e, S1 + 1);   // 途中が終わり、0.75 へ
    const S2 = e.T.startFrame;
    run(e, S2 + FADE + 6000);
    assert.equal(e.mixer.getSpeed(), 0.75);
    // 表示の位置は、区間の記録が残る範囲（最初の切り替えが済んだ後）で比べる。待っていた切り替えの前後（S2）をまたぐ
    assertSoundIsPosition(e, S1 + FADE + 5, S2 + FADE + 6000, '伸縮 → 伸縮');
  }
  {
    const e = await playing({ frames: 441000 });
    const F0 = e.ctx.frame;
    const S1 = startSwitch(e);
    run(e, F0 + 2000);
    e.mixer.setSpeed(1);          // 待つ。途中が終わると 0.5 へ切り替わり、すぐ 100% へ戻る
    run(e, S1 + 1);
    assert.equal(e.mixer.getSpeed(), 1);
    const S2 = e.T.startFrame;
    run(e, S2 + FADE + 6000);
    assert.equal(e.T.stretch, false);
    // 絞りの最中（ゲートの絞り・新しい音源の入り）は、音が 2 つの足し算で位置を 1 つに読めないので外し、絞りの前と後で比べる
    assertSoundIsPosition(e, S1 + FADE + 5, S2 - FADE - 2, '100% → 伸縮（絞りの前）');
    assertSoundIsPosition(e, S2 + FADE + 5, S2 + FADE + 6000, '伸縮 → 100%（絞りの後。位置は連続）');
  }
});

test('[F4-6] 再生開始・シークの途中も「途中」: 先読みの間の setSpeed は待ち、始まった所で切り替える。止まっている間・途中でない時は今と同じ', async () => {
  const e = await mk({ frames: 441000 });
  assert.equal(e.mixer.setSpeed(0.5), R.APPLIED, '止まっている間は直ちに速さだけ替わる');
  assert.equal(e.timers.list.length, 0);
  e.mixer.setSpeed(1);
  e.mixer.play();
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING, '再生開始の先読みの間は待つ');
  assert.equal(e.mixer.getSpeed(), 1); assert.equal(e.mixer.speedInfo().wanted, 0.5);
  run(e, e.T.startFrame + 1);
  assert.equal(e.mixer.getSpeed(), 0.5);
  run(e, e.T.startFrame + FADE + 3000);
  // シークの途中
  e.mixer.seek(100000);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  run(e, e.T.startFrame + 1);
  assert.equal(e.mixer.getSpeed(), 0.75);
  run(e, e.T.startFrame + FADE + 3000);
  assert.equal(e.timers.list.length > 0, true, '伸縮の道の終わりの見張りは残る（待ちは無い）');
});

test('[F4-4a] 途中に一時停止が来た: 待つ時計が残らず、停止の後の速さは最後に選んだ値（changed は 1 回追加）', async () => {
  const e = await playing({ frames: 441000 });
  startSwitch(e);
  e.mixer.setSpeed(0.75);
  assert.equal(e.mixer.pause(), true);
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.speedInfo().rate, 0.75);
  assert.equal(e.mixer.state, 'paused');
  assert.equal(changedCount(e), 2);
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 0.75);
  // 再開は 0.75 の伸縮の道
  e.mixer.play();
  assert.equal(e.T.stretch, true); assert.equal(e.T.rate, 0.75);
});

test('[F4-4b] 途中に停止が来た: 待つ時計が残らず、停止の後の速さは最後に選んだ値', async () => {
  const e = await playing({ frames: 441000 });
  startSwitch(e);
  e.mixer.setSpeed(1.25);
  assert.equal(e.mixer.stop(), true);
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.speedInfo().rate, 1.25);
  assert.equal(e.mixer.state, 'stopped');
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 1.25);
});

test('[F4-4c] 途中に曲の終わり（100% の音源が鳴り切る）が来た: 待つ時計が残らず、止まった状態で速さが最後に選んだ値になる', async () => {
  const e = await playing({ frames: 100003 });
  e.mixer.seek(100003 - 50);               // シークの途中（先読みの間）。新しい音源は残り 50 フレームだけ鳴る
  assert.equal(e.T.switching(e.ctx.currentTime), true);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  adv(e, e.T.startFrame + 100);            // 待つ時計は鳴らさない（遅れても片付くこと）。音源の終わりの知らせが先に来る
  assert.equal(e.mixer.state, 'stopped');
  assert.ok(e.events.indexOf('ended') >= 0);
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.speedInfo().rate, 0.75);
  assert.equal(e.mixer.positionFrames(), 0);
});

test('[F4-4d] 途中に曲の終わり（伸縮の道の終わりの見張り）が来た: 待つ時計が残らず、止まった状態で速さが最後に選んだ値になる。ended は 1 回', async () => {
  const e = await mk({ frames: 100003 });
  e.mixer.setSpeed(0.5);
  e.mixer.play();
  run(e, e.T.startFrame + FADE + 2000);
  e.mixer.seek(100003 - 50);               // 伸縮の道のシーク: 先読みの途中
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  const S = e.T.startFrame;
  run(e, S + 1);                           // 途中が終わる。0.75 への切り替えが始まる（位置は終わりの近く）
  assert.equal(e.mixer.getSpeed(), 0.75);
  assert.equal(e.mixer.setSpeed(1.25), R.PENDING);
  run(e, e.T.startFrame + 4000);
  assert.equal(e.mixer.state, 'stopped');
  assert.equal(e.events.filter((x) => x === 'ended').length, 1);
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.speedInfo().rate, 1.25);
});

test('[F4-4e] 途中に故障の一時停止（processorerror）が来た: 待つ時計が残らず、速さは 100%・使えない。その後、待っていた切り替えは起きない', async () => {
  const e = await playing({ frames: 441000 });
  startSwitch(e);
  e.mixer.setSpeed(0.75);
  e.node.onprocessorerror();
  assert.equal(e.timers.list.length, 0);
  const info = e.mixer.speedInfo();
  assert.equal(info.rate, 1); assert.equal(info.wanted, 1); assert.equal(info.prep, 'unavailable');
  assert.equal(e.mixer.state, 'paused');
  const n = e.ctx.sources.length; const sc = e.node.calls.schedule.length;
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.ctx.sources.length, n);
  assert.equal(e.node.calls.schedule.length, sc);
});

test('[F4-4f] 再生開始の途中（100% の道）に故障が来ても、待っていた切り替えは捨てる（速さは 100%）', async () => {
  const e = await mk({ frames: 441000 });
  e.mixer.play();
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  e.node.onprocessorerror();
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.getSpeed(), 1);
  run(e, e.ctx.frame + 20000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.node.calls.schedule.length, 0);
});

test('[F4-4g] 途中に曲替えが来た: 待つ時計が残らず、新しい曲は 100%。待っていた切り替えは新しい曲に起きない', async () => {
  const e = await playing({ frames: 441000 });
  startSwitch(e);
  e.mixer.setSpeed(0.75);
  e.mixer.setSource({ buffer: rampBuffer(441000, SR), frames: 441000, sampleRate: SR });
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.mixer.speedInfo().wanted, 1);
  const n = e.ctx.sources.length;
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.ctx.sources.length, n);
  // 新しい曲の用意が済んで再生しても、前の曲で待っていた選びは出てこない
  assert.equal(await e.mixer.prepareSpeed(), 'ready');
  e.mixer.play();
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.T.stretch, false);
  assert.equal(e.mixer.speedInfo().wanted, 1);
});

test('[F4-4h] 途中に閉じる（clear）が来た: 待つ時計が残らない。待っていた切り替えは捨てる', async () => {
  const e = await playing({ frames: 441000 });
  startSwitch(e);
  e.mixer.setSpeed(0.75);
  e.mixer.clear();
  assert.equal(e.timers.list.length, 0);
  assert.equal(e.mixer.getSpeed(), 1);
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 1);
  // 次の曲を入れて再生しても、待っていた選びは出てこない
  e.mixer.setSource({ buffer: rampBuffer(441000, SR), frames: 441000, sampleRate: SR });
  e.mixer.play();
  run(e, e.ctx.frame + 30000);
  assert.equal(e.mixer.getSpeed(), 1);
  assert.equal(e.T.stretch, false);
});

test('[F4-4j] 途中が終わった後・待つ時計が鳴る前に、新しい選びが来た: 古い待ちは捨て、新しい選びだけが 1 回効く（時計が遅れても古い選びは出てこない）', async () => {
  const e = await playing({ frames: 441000 });
  const S = startSwitch(e);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  adv(e, S + 5);                              // 途中は終わったが、待つ時計はまだ鳴らさない
  assert.equal(e.timers.list.length, 1);
  assert.equal(e.mixer.setSpeed(1.25), R.APPLIED, '途中ではないので、直ちに切り替える');
  assert.equal(e.mixer.getSpeed(), 1.25);
  const n = e.ctx.sources.length; const sc = e.node.calls.schedule.length;
  fireDue(e);                                 // 遅れて時計が鳴っても、古い 0.75 は出てこない
  run(e, e.ctx.frame + 20000);
  assert.equal(e.mixer.getSpeed(), 1.25);
  assert.equal(e.ctx.sources.length, n);
  assert.equal(e.node.calls.schedule.length, sc, '古い選びの切り替えは起きない');
  assert.equal(e.mixer.speedInfo().wanted, 1.25);
});

test('[F4-4k] 途中に曲の終わりが来て、時計が鳴らないまま位置を聞かれた（_checkEnd の入口）: その場で止まり、速さは最後に選んだ値、待つ時計は無い', async () => {
  const e = await mk({ frames: 100003 });
  e.mixer.setSpeed(0.5);
  e.mixer.play();
  run(e, e.T.startFrame + FADE + 2000);
  e.mixer.seek(100003 - 50);
  assert.equal(e.mixer.setSpeed(0.75), R.PENDING);
  run(e, e.T.startFrame + 1);
  assert.equal(e.mixer.getSpeed(), 0.75);
  assert.equal(e.mixer.setSpeed(1.25), R.PENDING);
  adv(e, e.T.startFrame + 4000);              // 時計は鳴らさない
  assert.equal(e.mixer.positionFrames(), 0, '位置を聞くと、終わりを見つけて止まる');
  assert.equal(e.mixer.state, 'stopped');
  assert.equal(e.mixer.speedInfo().rate, 1.25);
  assert.equal(e.timers.list.length, 0);
});

test('[F4-4i] 用意の間（preparing）に済んだ切り替えが、再生開始の途中だった: 途中が終わるまで待ってから 1 回だけ切り替える', async () => {
  const e = await mk({ frames: 441000 });
  // 新しい曲（用意はまだ）で再生してから、つまみを動かす → 用意が済む時が、まだ再生開始の途中
  e.mixer.setSource({ buffer: rampBuffer(441000, SR), frames: 441000, sampleRate: SR });
  e.mixer.play();
  assert.equal(e.mixer.setSpeed(0.5), R.PENDING);
  assert.equal(await e.mixer.prepareSpeed(), 'ready');
  assert.equal(e.T.switching(e.ctx.currentTime), true, '試験の前提: 用意が済んだ時は、まだ再生開始の途中');
  assert.equal(e.mixer.getSpeed(), 1, '途中なので、まだ切り替えない');
  run(e, e.T.startFrame + 1);
  assert.equal(e.mixer.getSpeed(), 0.5);
  assert.equal(changedCount(e), 1);
});

// 待ちを載せる所（_armEnd）が時刻を 2 回読み、その間に途中の終わりをまたぐと、待ちが消費されず、時計も掛からなかった。
// 時刻の読みの k 回目から先を「途中の終わりの後」にして、どの読みでまたいでも、最後に選んだ速さになる事を見る
for (const k of [1, 2, 3, 4, 5, 6, 7, 8]) {
  test('[F4-8] 途中の終わりを、時刻の読みの ' + k + ' 回目でまたいでも、最後に選んだ速さになる（待ちが残らない）', async () => {
    const e = await mk({ frames: 441000 });
    e.mixer.play();
    run(e, e.T.startFrame + 2000);
    assert.equal(e.mixer.setSpeed(0.8), R.APPLIED);
    const B = e.T.startFrame;   // 途中の終わり
    adv(e, B - 2); fireDue(e);
    assert.equal(e.T.switching(e.ctx.currentTime), true, '試験の前提: まだ途中');
    let n = 0;
    Object.defineProperty(e.ctx, 'currentTime', { configurable: true, get() { n++; return (n >= k ? B + 1 : e.ctx.frame) / SR; } });
    e.mixer.setSpeed(0.7);
    delete e.ctx.currentTime;   // 元の読み（frame / sampleRate）へ戻す
    adv(e, B + 1);
    run(e, B + 1 + MS(300));
    assert.equal(e.mixer.getSpeed(), 0.7, '最後に選んだ速さ');
    assert.equal(e.mixer.speedInfo().wanted, 0.7);
    assert.equal(e.mixer._pendingRate, null, '待ちは残らない');
  });
}
