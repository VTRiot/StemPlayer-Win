// mixer.js の Transport（位置・状態・予定の時刻の計算。Web Audio を使わない）の、区間と繰り返し（P2-4 段 A1）の試験。窓なし。
// 受け入れ条件: a-2（位置の計算）・a-3（100 周）・a-4（シーク）・a-5（Transport の表）・a-7（使っていない時は変わらない）・a-10（変異。この試験の外で確かめる）。
// 時刻は試験が渡す。期待値は実装の式を写さず、整数と有理数（速さ = n/d）で別に出す。
// 状態の表（段 A1）の 1 マスごとに、下の試験が当たる。試験の題の頭: [A5-<行>-<状態>]・[A5-置き方-…]・[A2-…]・[A3-…]・[A4-…]・[I1/I2-…]
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg, FakeCtx, FakeBuffer, FakeStretchNode } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const Transport = Mixer.Transport;
const TOTAL = 441000;                                         // 曲の長さ（10 秒）。区間の置き方・折りたたみを当てるための長さ
const MIN = Math.ceil(Transport.SECTION_DEFAULTS.sectionMinSec * SR);   // 区間の最小の長さ（フレーム）。実装の式を写さず、秒 × レートの切り上げで別に出す
const LAPS = 100;                                             // 受け入れ条件 a-3 の周回数

const sec = (f) => f / SR;
function mk(total, extra) {
  const t = new Transport(SR, C.start_lead_sec, Object.assign({ fadeSec: C.speed_fade_sec, tailSec: C.speed_tail_sec, stretchLeadSec: C.speed_lead_sec }, extra || {}));
  t.load(total === undefined ? TOTAL : total);
  return t;
}

// 速さ: [n, d]。1/1 は 100% の道、他は伸縮の道
const RATES = [[1, 1], [4, 5], [5, 4]];
const isStretch = (r) => r[0] !== r[1];
const rname = (r) => (isStretch(r) ? 'r=' + r[0] + '/' + r[1] + '(伸縮)' : 'r=1(100%)');

// 再生を始める。返り: { plan, S（区間の始まるフレーム）, now（始まった後の、切り替えの途中でない時刻・秒）}
function startPlay(t, r) {
  if (isStretch(r)) t.setRate(r[0] / r[1]);
  const plan = t.play(0);
  const S = Math.round(plan.whenSec * SR);
  const now = sec(S + 1000);
  assert.equal(t.switching(now), false, '始まった後は、切り替えの途中でない');
  return { plan, S, now };
}

// 操作の返り plan が音の側の始め直しなら、その先の時刻の後（切り替えの途中でない時刻）へ now を進める。連続する操作が「途中」に当たらないように
function adv(now, plan) { return plan && plan.switchSec !== undefined ? sec(Math.round(plan.switchSec * SR) + 1000) : now; }

// 期待値（有理数）: 位置 P0 から、速さ n/d で elapsed フレーム経った時の、戻り先 [a, b) での位置。整数だけで出す
function expFold(P0, n, d, elapsed, a, b) {
  const N = P0 * d + n * elapsed;           // 位置 × d
  if (N < b * d) return N / d;
  return (a * d + ((N - a * d) % ((b - a) * d))) / d;
}
const near = (x, y, tol, msg) => assert.ok(Math.abs(x - y) <= tol, (msg || '') + ' 期待 ' + y + ' 実際 ' + x);

// ---- a-2: 位置の計算 ----
for (const r of RATES) {
  test('[A2-' + rname(r) + '] 区間が有効な時、位置は閉じた式で折りたたまれる（B で A へ戻る）。始まる前は始めた位置', () => {
    const A = 20000; const B = A + MIN + 3000;
    const t = mk();
    t.setMarkA(A, 0); t.setMarkB(B, 0);
    const P0 = A + 100;
    t.seek(P0, 0);
    const { S } = startPlay(t, r);
    for (let F = 0; F < S; F += 997) near(t.positionAt(sec(F)), P0, 0, '始まる前 F=' + F);
    for (const el of [0, 1, 7, 1000, 20000, 33333, 100000, 250000, 777777, 2000001]) {
      near(t.positionAt(sec(S + el)), expFold(P0, r[0], r[1], el, A, B), 1e-6, 'el=' + el);
    }
    // 区間の前から入る（A より前から始める）: B まで鳴ってから A へ戻る
    const t2 = mk(); t2.setMarkA(A, 0); t2.setMarkB(B, 0);
    const Q0 = 1000; t2.seek(Q0, 0);
    const s2 = startPlay(t2, r);
    for (const el of [0, 5000, 100000, 600000, 1500000]) {
      near(t2.positionAt(sec(s2.S + el)), expFold(Q0, r[0], r[1], el, A, B), 1e-6, 'A 前から el=' + el);
    }
  });
}

// ---- a-3: 100 周後も、音の位置＝表示の位置（模型の音源・部品の入力位置と比べる）----
function buildModel(plan, r, total) {
  const ctx = new FakeCtx(SR);
  if (!isStretch(r)) {
    const src = ctx.createBufferSource();
    src.buffer = new FakeBuffer(total, SR, 2);
    if (plan.loop) { src.loop = true; src.loopStart = plan.loop.a / SR; src.loopEnd = plan.loop.b / SR; }
    src.start(plan.whenSec, plan.offsetFrame / SR);
    return { ctx, src, at: (F) => src.inputFrameAt(F) };
  }
  const node = new FakeStretchNode(ctx, {});
  applyStretchCmds(node, plan.cmds);
  return { ctx, node, at: (F) => { const s = node.inputTimeAt(F); return s === null ? null : s * SR; } };
}
// 段 A2 がする写し: 予定の命令を部品へ。loop が無ければ 0・0 を明示する（部品は、書かなかった項目を前の予定から引き継ぐため）
function applyStretchCmds(node, cmds, opts) {
  for (const c of cmds) {
    if (c.op !== 'stretchSchedule') continue;
    const o = { output: c.atFrame / SR, active: c.active };
    if (c.input !== undefined) { o.input = c.input / SR; o.rate = c.rate; }
    if (!(opts && opts.omitLoopZero) || c.loop) { o.loopStart = c.loop ? c.loop.a / SR : 0; o.loopEnd = c.loop ? c.loop.b / SR : 0; }
    node.schedule(o);
  }
}

for (const r of RATES) {
  test('[A3-' + rname(r) + '] 区間の繰り返しを ' + LAPS + ' 周重ねた後も、表示の位置＝音の位置（模型の入力位置）＝別に出した期待', () => {
    const A = 12345; const B = A + MIN;                      // 最小の長さの区間（周が最も多く重なる）
    const t = mk();
    t.setMarkA(A, 0); t.setMarkB(B, 0);
    t.seek(A + 5000, 0);
    const { plan, S } = startPlay(t, r);
    assert.deepEqual(plan.loop || (plan.cmds && plan.cmds[0].loop), { a: A, b: B }, '始まりの計画に戻り先が載る');
    const m = buildModel(plan, r, TOTAL);
    let ended = 0;
    if (m.src) m.src.onended = () => { ended++; };
    // 100 周目の中（周の長さ = (B − A) / 速さ）を何点か
    const lap = (B - A) * r[1] / r[0];
    const frames = [];
    for (const k of [1, 2, 3, 50, LAPS - 1, LAPS]) for (const off of [0, 1, 4999, Math.floor(lap / 2)]) frames.push(S + Math.round(k * lap) + off);
    frames.sort((x, y) => x - y);
    for (const F of frames) {
      m.ctx.skipTo(F);
      const shown = t.positionAt(sec(F));
      const model = m.at(F);
      const exp = expFold(A + 5000, r[0], r[1], F - S, A, B);
      assert.ok(shown >= A && shown < B, '位置は区間の中 F=' + F + ' ' + shown);
      near(shown, exp, 1e-6, '表示と期待 F=' + F);
      near(shown, model, 1, '表示と模型の入力位置 F=' + F);
    }
    assert.equal(ended, 0, '繰り返す音源は終わらない（onended が出ない）');
  });
}

// ---- a-4: シーク ----
for (const state of ['stopped', 'playing-100%', 'playing-伸縮']) {
  test('[A4-' + state + '] 区間が有効な間、B 以上へのシークは A。A より前・区間の中は通る。A だけ・B だけでは通る', () => {
    const A = 20000; const B = A + MIN + 777;
    const t = mk();
    let now = 0;
    const go = () => {
      if (state === 'stopped') return;
      const p = startPlay(t, state === 'playing-伸縮' ? RATES[1] : RATES[0]); now = p.now;
    };
    // 区間の印が A だけ・B だけ・両方の 3 通りで、同じシーク列を当てる
    const seekTo = (target) => { const plan = t.seek(target, now); return { plan, pos: state === 'stopped' ? t.positionAt(now) : plan.offsetFrame }; };
    go();
    // B だけ: 通る
    t.setMarkB(B, now);
    assert.equal(seekTo(B + 100).pos, B + 100, 'B だけ: B 以上へも通る');
    t.clearSection(now);
    t.setMarkA(A, now);
    assert.equal(seekTo(B + 100).pos, B + 100, 'A だけ: 通る');
    // 両方
    t.setMarkB(B, now);
    assert.equal(t.sectionInfo().valid, true);
    assert.equal(seekTo(B).pos, A, 'B ちょうど → A');
    assert.equal(seekTo(B + 100).pos, A, 'B 以上 → A');
    assert.equal(seekTo(TOTAL - 1).pos, A, '曲の終わり近く → A');
    assert.equal(seekTo(TOTAL + 5000).pos, A, '曲の長さを超える値（収められてから B 以上）→ A');
    assert.equal(seekTo(B - 1).pos, B - 1, 'B の手前は通る');
    assert.equal(seekTo(A).pos, A);
    assert.equal(seekTo(A - 1000).pos, A - 1000, 'A より前は通る（区間へ入っていく）');
    assert.equal(seekTo(0).pos, 0);
    if (state !== 'stopped') {
      // 鳴っている時の計画にも戻り先が載る
      const plan = t.seek(B + 100, now);
      const loop = plan.loop || (plan.cmds && plan.cmds.find((c) => c.op === 'stretchSchedule').loop);
      assert.deepEqual(loop, { a: A, b: B });
    }
  });
}

test('[A4-端] B が曲の終わり（total）の区間: 曲の終わり近くへのシークは B 未満なので通る。A が 0 の区間も有効', () => {
  const t = mk();
  t.setMarkA(0, 0); t.setMarkB(TOTAL, 0);
  assert.equal(t.sectionInfo().valid, true);
  t.seek(TOTAL - 1, 0);
  assert.equal(t.positionAt(0), TOTAL - 1);
});

// ---- a-5: 状態の表（4-1 の 8 行 × 再生の状態）----
const MARK_A = 20000; const MARK_B = MARK_A + MIN + 5000;
const ROWS = [
  { repeat: false, marks: 'なし', want: null },
  { repeat: false, marks: 'Aだけ', want: null },
  { repeat: false, marks: 'Bだけ', want: null },
  { repeat: false, marks: '有効', want: { a: MARK_A, b: MARK_B } },
  { repeat: true, marks: 'なし', want: { a: 0, b: TOTAL } },
  { repeat: true, marks: 'Aだけ', want: { a: 0, b: TOTAL } },
  { repeat: true, marks: 'Bだけ', want: { a: 0, b: TOTAL } },
  { repeat: true, marks: '有効', want: { a: MARK_A, b: MARK_B } },
];
function applyMarks(t, marks, now) {
  if (marks === 'Aだけ' || marks === '有効') now = adv(now, t.setMarkA(MARK_A, now));
  if (marks === 'Bだけ' || marks === '有効') now = adv(now, t.setMarkB(MARK_B, now));
  return now;
}
const STATES = [['stopped', null], ['playing-100%', RATES[0]], ['playing-伸縮', RATES[1]]];
for (const [ri, row] of ROWS.entries()) {
  for (const [sname, r] of STATES) {
    for (const order of ['繰り返し→印', '印→繰り返し']) {
      test('[A5-行' + (ri + 1) + '-' + sname + '] 繰り返し' + (row.repeat ? '入' : '切') + '・区間' + row.marks + '（' + order + '）: 戻り先・位置・終わり', () => {
        const t = mk();
        t.seek(MARK_A + 100, 0);                       // 始めの位置は区間の中（印は後から置く）
        let now = 0;
        if (r) now = startPlay(t, r).now;
        if (order === '繰り返し→印') { now = adv(now, t.setRepeat(row.repeat, now)); now = applyMarks(t, row.marks, now); }
        else { now = applyMarks(t, row.marks, now); now = adv(now, t.setRepeat(row.repeat, now)); }
        assert.deepEqual(t.loop, row.want, '戻り先');
        assert.equal(t.loopDirty, false);
        const info = t.sectionInfo();
        assert.equal(info.repeat, row.repeat);
        assert.equal(info.valid, row.marks === '有効');
        assert.equal(info.a, row.marks === 'Aだけ' || row.marks === '有効' ? MARK_A : null);
        assert.equal(info.b, row.marks === 'Bだけ' || row.marks === '有効' ? MARK_B : null);
        if (!r) {
          assert.ok(t.positionAt(0) < (row.want ? row.want.b : TOTAL + 1), '止まっている間、位置は B 未満');
          return;
        }
        // 鳴っている: ずっと先の位置。戻り先があれば [a, b) の中、無ければ曲の終わりで頭打ち。終わりに着くのは、戻り先が無い時だけ
        const far = sec(t.startFrame + 40 * TOTAL);
        const p = t.positionAt(far);
        if (row.want) {
          assert.ok(p >= row.want.a && p < row.want.b, '戻り先の中 ' + p);
          assert.equal(t.endFrame(), null, '戻り先がある間は曲の終わりに着かない');
          assert.equal(t.checkEnd(far), null);
          assert.equal(t.state, 'playing');
        } else {
          assert.equal(p, TOTAL, '戻り先が無ければ、今までどおり曲の終わりで頭打ち');
          assert.equal(typeof t.endFrame(), 'number');
        }
      });
    }
  }
}
test('[A5-行1〜8-空] 入れ物が無い時: 繰り返しの入・切は覚える（曲を開いたら効く）。印は置けない。clearSection は何もしない', () => {
  const t = new Transport(SR, C.start_lead_sec, {});
  assert.equal(t.setRepeat(true, 0), null);
  assert.equal(t.loop, null, '入れ物が無い間は戻り先なし');
  assert.equal(t.sectionInfo().repeat, true);
  assert.throws(() => t.setMarkA(10, 0), (e) => e.code === 'no_source');
  assert.throws(() => t.setMarkB(10, 0), (e) => e.code === 'no_source');
  assert.equal(t.clearSection(0), null);
  t.load(TOTAL);
  assert.deepEqual(t.loop, { a: 0, b: TOTAL }, '曲を開いたら、繰り返しが効く');
  t.clear();
  assert.equal(t.loop, null);
  assert.equal(t.sectionInfo().repeat, true, 'clear でも繰り返しの入・切は残る');
});

// 区間の置き方（計画 3-3）
const PLACE = [
  ['A→B（ちょうど最小の長さ）', [['A', 1000], ['B', 1000 + MIN]], { a: 1000, b: 1000 + MIN, valid: true }],
  ['A→B（最小の長さに 1 足りない）→ A を消す', [['A', 1000], ['B', 1000 + MIN - 1]], { a: null, b: 1000 + MIN - 1, valid: false }],
  ['B→A（ちょうど最小の長さ）', [['B', 50000], ['A', 50000 - MIN]], { a: 50000 - MIN, b: 50000, valid: true }],
  ['B→A（最小の長さに 1 足りない）→ B を消す', [['B', 50000], ['A', 50000 - MIN + 1]], { a: 50000 - MIN + 1, b: null, valid: false }],
  ['B→A（A が B より後ろ）→ B を消す', [['B', 50000], ['A', 50001]], { a: 50001, b: null, valid: false }],
  ['A→B（B が A より前）→ A を消す', [['A', 50000], ['B', 49999]], { a: null, b: 49999, valid: false }],
  ['曲の頭と終わり', [['A', 0], ['B', TOTAL]], { a: 0, b: TOTAL, valid: true }],
  ['曲の終わりへ A、頭へ B（行き過ぎは収める）', [['A', TOTAL + 9999], ['B', -5]], { a: null, b: 0, valid: false }],
  ['A だけ', [['A', 777]], { a: 777, b: null, valid: false }],
  ['B だけ', [['B', 777]], { a: null, b: 777, valid: false }],
  ['有効な区間へ、B の手前 1 に A を置き直す → B を消す', [['A', 1000], ['B', 1000 + MIN + 10], ['A', 1000 + MIN + 9]], { a: 1000 + MIN + 9, b: null, valid: false }],
  ['有効な区間の A を、さらに前へ置き直す（有効のまま）', [['A', 5000], ['B', 5000 + MIN], ['A', 100]], { a: 100, b: 5000 + MIN, valid: true }],
  ['有効な区間を消す', [['A', 1000], ['B', 1000 + MIN], ['X', 0]], { a: null, b: null, valid: false }],
];
for (const [name, ops, want] of PLACE) {
  for (const [sname, r] of STATES) {
    test('[A5-置き方-' + sname + '] ' + name, () => {
      const t = mk();
      let now = 0;
      if (r) now = startPlay(t, r).now;
      for (const [k, p] of ops) {
        now = adv(now, k === 'A' ? t.setMarkA(p, now) : k === 'B' ? t.setMarkB(p, now) : t.clearSection(now));
      }
      const info = t.sectionInfo();
      assert.equal(info.a, want.a); assert.equal(info.b, want.b); assert.equal(info.valid, want.valid);
      assert.deepEqual(t.loop, want.valid ? { a: want.a, b: want.b } : null, '有効な区間だけが戻り先になる（繰り返し切）');
      assert.equal(t.sectionInfo().repeat, false, '区間を消しても繰り返しの入・切は変わらない');
    });
  }
}
test('[A5-置き方-clear] 区間を消しても、繰り返しの入・切は変わらない（入のまま）', () => {
  const t = mk();
  t.setRepeat(true, 0); t.setMarkA(1000, 0); t.setMarkB(1000 + MIN, 0);
  assert.deepEqual(t.loop, { a: 1000, b: 1000 + MIN });
  t.clearSection(0);
  assert.equal(t.sectionInfo().repeat, true);
  assert.deepEqual(t.loop, { a: 0, b: TOTAL });
});

// ---- 再起動型（鳴っている時に、印・繰り返しを替える）----
for (const r of RATES.slice(0, 2)) {
  test('[A5-再起動-' + rname(r) + '] 鳴っている時に区間を置く: 先の時刻から新しい戻り先の区間。画面の位置は途切れず、B 以上にいたら A から', () => {
    const t = mk();
    t.seek(70000, 0);
    const { S, now } = startPlay(t, r);
    const nowF = Math.round(now * SR);
    const A = 10000; const B = A + MIN;                  // 今の位置（約 70000）は、新しい B より後ろ
    assert.equal(t.setMarkA(A, now), null, 'A だけでは戻り先は替わらない（音に触らない）');
    assert.equal(t.loop, null);
    const old = (F) => 70000 + (r[0] / r[1]) * (F - S);   // 古い区間（戻り先なし）の位置
    const plan = t.setMarkB(B, now);
    assert.equal(plan.kind, 'section');
    assert.equal(plan.path, isStretch(r) ? 'stretch' : 'direct');
    const S2 = Math.round(plan.switchSec * SR);
    assert.ok(S2 > nowF, '先の時刻から');
    assert.equal(S2, isStretch(r) ? Math.max(nowF + Math.max(Math.ceil(C.speed_lead_sec * SR), Math.ceil(C.speed_fade_sec * SR)), t.quietUntil) : nowF + Math.ceil(C.start_lead_sec * SR));
    assert.equal(plan.offsetFrame, A, '今の位置は新しい B より後ろ → A から');
    if (isStretch(r)) {
      assert.equal(plan.cmds.length, 1, '予定 1 つだけ（ゲートは動かさない）');
      assert.deepEqual(plan.cmds[0], { op: 'stretchSchedule', atFrame: S2, input: A, rate: r[0] / r[1], active: true, loop: { a: A, b: B } });
    } else {
      assert.deepEqual(plan.loop, { a: A, b: B });
    }
    assert.deepEqual(t.loop, { a: A, b: B });
    // 画面の位置: S2 の前は、古い区間の続き（途切れず飛ばない）。S2 から新しい区間
    near(t.positionAt(sec(S2 - 1)), old(S2 - 1), 1e-6, 'S2 の前は古い区間');
    near(t.positionAt(sec(S2)), A, 1e-6, 'S2 で A');
    near(t.positionAt(sec(S2 + 123456)), expFold(A, r[0], r[1], 123456, A, B), 1e-6, 'S2 の後は新しい区間');
  });
  test('[A5-再起動-' + rname(r) + '-戻り先を替える] 戻り先の古い区間は、新しい区間が始まるまで、その戻り先で位置を答える', () => {
    const A1 = 10000; const B1 = A1 + MIN;
    const t = mk();
    t.setMarkA(A1, 0); t.setMarkB(B1, 0); t.seek(A1 + 10, 0);
    const { S, now } = startPlay(t, r);
    const nowF = Math.round(now * SR);
    // 古い区間が何周かした後に、B だけを遠くへ替える（A は同じ。戻り先が { A1, B1 } → { A1, B2 }）。S2 までは、古い戻り先で折りたたむ
    const later = nowF + 3 * Math.ceil(MIN * r[1] / r[0]);
    const B2 = B1 + 100000;
    const plan = t.setMarkB(B2, sec(later));
    assert.equal(plan.kind, 'section');
    assert.deepEqual(t.loop, { a: A1, b: B2 });
    const S2 = Math.round(plan.switchSec * SR);
    for (const F of [later, later + 1, S2 - 1]) {
      near(t.positionAt(sec(F)), expFold(A1 + 10, r[0], r[1], F - S, A1, B1), 1e-6, '古い戻り先で F=' + F);
    }
    const P = Math.floor(expFold(A1 + 10, r[0], r[1], S2 - S, A1, B1));
    assert.equal(plan.offsetFrame, P, '始める位置は S2 の時点の位置（古い戻り先で折りたたんだ値）');
    near(t.positionAt(sec(S2)), P, 1e-6, 'S2 で新しい区間の始めの位置');
    near(t.positionAt(sec(S2 + 300000)), expFold(P, r[0], r[1], 300000, A1, B2), 1e-6, 'S2 の後は新しい戻り先');
  });
}
test('[A5-再起動-繰り返し切り替え] 区間が有効な間の繰り返し入・切は音に効かない（null・戻り先も同じ）。区間が無ければ入で { 0, total }', () => {
  const t = mk();
  let { now } = startPlay(t, RATES[0]);
  const p = t.setRepeat(true, now); now = adv(now, p);
  assert.equal(p.kind, 'section'); assert.deepEqual(p.loop, { a: 0, b: TOTAL });
  assert.equal(t.setMarkA(1000, now), null, 'A だけでは、戻り先は { 0, total } のまま');
  const p2 = t.setMarkB(1000 + MIN, now); now = adv(now, p2);
  assert.equal(p2.kind, 'section'); assert.deepEqual(p2.loop, { a: 1000, b: 1000 + MIN });
  assert.equal(t.setRepeat(false, now), null, '区間が有効な間は、切にしても音は替わらない');
  assert.equal(t.setRepeat(true, now), null);
  const p3 = t.clearSection(now); now = adv(now, p3);
  assert.deepEqual(p3.loop, { a: 0, b: TOTAL }, '区間を消すと、繰り返し入の { 0, total } へ');
  const p4 = t.setRepeat(false, now);
  assert.equal(p4.kind, 'section'); assert.equal(p4.loop, undefined, '戻り先なしの始め直しには loop の項目が無い');
  assert.equal(t.loop, null);
});

// ---- 切り替えの途中（loopDirty）----
for (const r of RATES.slice(0, 2)) {
  test('[A5-途中-' + rname(r) + '] 切り替えの途中に替えた印・繰り返しは、音に触らず（null・loopDirty）、途中が終わった後に settleLoop が 1 回だけ合わせる', () => {
    const t = mk();
    if (isStretch(r)) t.setRate(r[0] / r[1]);
    const plan = t.play(0);
    const S = Math.round(plan.whenSec * SR);
    const during = sec(S - 1);
    assert.equal(t.switching(during), true);
    assert.equal(t.setMarkA(1000, during), null);
    assert.equal(t.setMarkB(1000 + MIN, during), null);
    assert.equal(t.loopDirty, true);
    assert.equal(t.loop, null, '音の側の戻り先は、まだ今のまま');
    assert.equal(t.sectionInfo().valid, true, '印はすぐ替わる');
    near(t.positionAt(during), 0, 0, '待っている間の位置は今の戻り先で出る');
    assert.equal(t.settleLoop(during), null, '途中の間は合わせない');
    const after = sec(S + 10);
    const p = t.settleLoop(after);
    assert.equal(p.kind, 'section');
    assert.equal(t.loopDirty, false);
    assert.deepEqual(t.loop, { a: 1000, b: 1000 + MIN });
    assert.equal(t.settleLoop(after), null, '1 回だけ');
  });
}
test('[A5-途中-戻す] 途中に替えて、同じ望む戻り先へ戻したら、loopDirty は偽になる（合わせる物が無い）', () => {
  const t = mk();
  const plan = t.play(0); const S = Math.round(plan.whenSec * SR);
  const during = sec(S - 1);
  t.setRepeat(true, during); assert.equal(t.loopDirty, true);
  t.setRepeat(false, during); assert.equal(t.loopDirty, false);
  assert.equal(t.settleLoop(sec(S + 10)), null);
});
test('[I2-途中→止める] loopDirty が真のまま pause / stop / seek / ended を通ったら、戻り先は望む状態に揃い、loopDirty は偽（2 つの道）', () => {
  for (const op of ['pause', 'stop', 'seek', 'ended']) {
    const t = mk();
    const plan = t.play(0); const S = Math.round(plan.whenSec * SR);
    const during = sec(S - 1);
    t.setMarkA(1000, during); t.setMarkB(1000 + MIN, during);
    assert.equal(t.loopDirty, true, op);
    if (op === 'pause') t.pause(during);
    else if (op === 'stop') t.stopPlan(during);
    else if (op === 'seek') t.seek(500, during);
    else t.ended();
    assert.equal(t.loopDirty, false, op);
    assert.deepEqual(t.loop, { a: 1000, b: 1000 + MIN }, op + ': 戻り先は望む状態');
  }
});

// ---- I1: 区間が有効で鳴っていない間、位置 < B ----
test('[I1-止まっている] 止まっている間に区間を置いて、位置が B 以上なら A にする。区間を消した後は動かさない。シークも B 以上は A', () => {
  const t = mk();
  t.seek(100000, 0);
  t.setMarkA(10000, 0);
  assert.equal(t.positionAt(0), 100000, 'A だけでは動かさない');
  t.setMarkB(10000 + MIN, 0);
  assert.equal(t.positionAt(0), 10000, '有効になって、位置が B 以上 → A');
  t.clearSection(0);
  assert.equal(t.positionAt(0), 10000);
  t.seek(100000, 0);
  assert.equal(t.positionAt(0), 100000);
});
test('[I1-一時停止] 区間が有効な間に鳴らして、何周もした後に一時停止: 曲の終わりではなく paused、位置は区間の中。2 つの道・繰り返し入だけでも同じ', () => {
  for (const [name, setup, lo, hi] of [
    ['区間', (t) => { t.setMarkA(20000, 0); t.setMarkB(20000 + MIN, 0); }, 20000, 20000 + MIN],
    ['繰り返し入', (t) => { t.setRepeat(true, 0); t.seek(TOTAL - 1000, 0); }, 0, TOTAL],
  ]) {
    for (const r of RATES) {
      const t = mk(); setup(t);
      const { S } = startPlay(t, r);
      const nowF = S + 40 * TOTAL;
      const res = t.pause(sec(nowF));
      assert.equal(res.ended, false, name + ' ' + rname(r));
      assert.equal(t.state, 'paused');
      const p = t.positionAt(0);
      assert.ok(p >= (name === '区間' ? lo : 0) && p < hi, name + ' ' + rname(r) + ' 位置 ' + p);
    }
  }
  // 比べる: 戻り先が無ければ、今までどおり曲の終わりで ended
  const t = mk(); t.seek(TOTAL - 1000, 0);
  const { S } = startPlay(t, RATES[0]);
  assert.equal(t.pause(sec(S + 40 * TOTAL)).ended, true);
});
test('[I1-故障] 伸縮の道で、戻り先がある間に部品が壊れたら、曲の終わりではなく paused。位置は折りたたんだ値。印・繰り返しは残る', () => {
  const t = mk(); t.setMarkA(20000, 0); t.setMarkB(20000 + MIN, 0); t.setRepeat(true, 0);
  const { S } = startPlay(t, RATES[1]);
  const F = S + 40 * TOTAL;
  const res = t.faultPause(sec(F));
  assert.deepEqual(res, { ended: false });
  assert.equal(t.state, 'paused');
  const p = t.positionAt(0);
  assert.ok(p >= 20000 && p < 20000 + MIN, '区間の中 ' + p);
  assert.equal(t.sectionInfo().valid, true);
  assert.equal(t.sectionInfo().repeat, true);
  assert.equal(t.rate, 1);
});

// ---- 命令の形（段 A2 が使う）----
test('[A5-命令] 伸縮の予定には、戻り先があれば loop が付く（play・seek・同じ道の速さ替え・100%→伸縮）。無ければ項目が無い（足す前と同じ形）。到る所で 100%→伸縮→100% の返りも', () => {
  const A = 20000; const B = A + MIN;
  // 戻り先なし: 項目なし
  const n = mk();
  n.setRate(0.8);
  const pn = n.play(0);
  assert.equal('loop' in pn.cmds[0], false);
  assert.equal(Object.keys(pn.cmds[0]).sort().join(), 'active,atFrame,input,op,rate');
  // あり
  const t = mk(); t.setMarkA(A, 0); t.setMarkB(B, 0); t.seek(A + 5, 0);
  const pl = t.play(0);
  assert.equal(pl.loop.a, A); assert.equal(pl.loop.b, B);
  assert.deepEqual(Object.keys(pl).sort(), ['loop', 'offsetFrame', 'whenSec']);
  const now = sec(Math.round(pl.whenSec * SR) + 1000);
  // 100% → 伸縮
  const ts = t.setRate(0.8, now);
  assert.equal(ts.kind, 'to_stretch');
  const sched = ts.cmds.find((c) => c.op === 'stretchSchedule');
  assert.deepEqual(sched.loop, { a: A, b: B });
  const swF = Math.round(ts.switchSec * SR);
  const now2 = sec(swF + 1000);
  // 伸縮 → 伸縮
  const tr = t.setRate(1.25, now2);
  assert.equal(tr.kind, 'rate');
  assert.deepEqual(tr.cmds[0].loop, { a: A, b: B });
  const sw2 = Math.round(tr.cmds[0].atFrame);
  // 伸縮の seek
  const sk = t.seek(A + 50, sec(sw2 + 1000));
  assert.deepEqual(sk.cmds.find((c) => c.op === 'stretchSchedule').loop, { a: A, b: B });
  // 伸縮 → 100%
  const sw3 = Math.round(sk.switchSec * SR);
  const td = t.setRate(1, sec(sw3 + 1000));
  assert.equal(td.kind, 'to_direct');
  assert.deepEqual(td.loop, { a: A, b: B }, '100% の道の新しい音源にも戻り先が付く');
});
test('[A3-部品] 戻り先を消す予定は、loop 項目なし。段 A2 の写し（0・0 を明示）で、部品の位置は戻らず先へ進む。0・0 を書かなければ前の戻りが残る（本物と同じ引き継ぎの模型）', () => {
  for (const explicit of [true, false]) {
    const A = 20000; const B = A + MIN;
    const t = mk(); t.setMarkA(A, 0); t.setMarkB(B, 0); t.seek(A + 5, 0);
    t.setRate(0.8);
    const pl = t.play(0);
    const ctx = new FakeCtx(SR);
    const node = new FakeStretchNode(ctx, {});
    applyStretchCmds(node, pl.cmds);
    const S = Math.round(pl.cmds[0].atFrame);
    const now = sec(S + 1000);
    const plan = t.clearSection(now);
    assert.equal(plan.kind, 'section');
    assert.equal('loop' in plan.cmds[0], false, '戻り先なし');
    applyStretchCmds(node, plan.cmds, { omitLoopZero: !explicit });
    const S2 = plan.cmds[0].atFrame;
    const F = S2 + 5 * MIN;                                    // 十分先（区間が有効なら何周もする所）
    const shown = t.positionAt(sec(F));
    const model = node.inputTimeAt(F) * SR;
    if (explicit) near(model, shown, 1, '戻りが無くなり、表示と同じ');
    else assert.ok(Math.abs(model - shown) > MIN / 2, '0・0 を書かないと、前の戻りが残って表示とずれる（引き継ぎの模型）');
  }
});

// ---- 終わり ----
test('[A5-終わり] 戻り先がある間、伸縮の道は曲の終わりに着かない（endFrame は null・checkEnd は何もしない）。戻り先が無い時は数を返す', () => {
  const t = mk(); t.setRepeat(true, 0); t.setRate(0.8);
  const { S } = startPlay(t, [4, 5]);
  assert.equal(t.endFrame(), null);
  assert.equal(t.checkEnd(sec(S + 100 * TOTAL)), null);
  assert.equal(t.state, 'playing');
  t.setRepeat(false, sec(S + 1000));
  const t2 = mk(); t2.setRate(0.8);
  startPlay(t2, [4, 5]);
  assert.equal(typeof t2.endFrame(), 'number');
});

// ---- a-6 の一部（Transport の分）: 曲替え・閉じる ----
test('[A6-Transport] load で区間は消え、繰り返しの入・切は残る。clear も同じ。戻り先・loopDirty は揃う', () => {
  const t = mk();
  t.setRepeat(true, 0); t.setMarkA(1000, 0); t.setMarkB(1000 + MIN, 0);
  t.load(300000);
  assert.deepEqual(t.sectionInfo(), { a: null, b: null, valid: false, repeat: true, minFrames: MIN });
  assert.deepEqual(t.loop, { a: 0, b: 300000 }, '新しい曲の長さ');
  t.setMarkA(1000, 0); t.setMarkB(1000 + MIN, 0);
  t.clear();
  assert.deepEqual(t.sectionInfo(), { a: null, b: null, valid: false, repeat: true, minFrames: MIN });
  assert.equal(t.loop, null); assert.equal(t.loopDirty, false);
});

// ---- 数字（最小の長さ）----
test('[数字] 最小の長さは speedOpts.sectionMinSec で替えられる（0 以下は投げる）。既定は 0.5 秒の切り上げ', () => {
  assert.equal(mk().sectionInfo().minFrames, Math.ceil(0.5 * SR));
  assert.equal(mk(TOTAL, { sectionMinSec: 0.1 }).sectionInfo().minFrames, Math.ceil(0.1 * SR));
  for (const bad of [0, -1, NaN]) assert.throws(() => mk(TOTAL, { sectionMinSec: bad }), RangeError);
});

// ---- a-7（足す前と同じ形）----
test('[a-7] 繰り返し・区間を使っていない時の返りは、足す前と同じ形（loop の項目が無い）', () => {
  const t = mk();
  const p = t.play(0);
  assert.deepEqual(Object.keys(p).sort(), ['offsetFrame', 'whenSec']);
  const s = t.seek(5000, 0.5);
  assert.deepEqual(Object.keys(s).sort(), ['offsetFrame', 'switchSec']);
  assert.equal(t.loop, null); assert.equal(t.loopDirty, false);
});

// B が曲の終わりちょうど（B === total）の時も、B 以上へのシークは A。
// 前は、比べる前に目標を total − 1 へ丸めていたので、seek(total) が total − 1 になり、A へ戻らなかった
for (const r of RATES) {
  test('[A4-B=total][' + rname(r) + '] B が曲の終わりちょうどの時も、B 以上へのシークは A（止まっている時・鳴っている時）。区間が無い時の端への丸めは今までどおり', () => {
    const A = 44100;
    const t = mk();
    t.setMarkA(A, 0); t.setMarkB(TOTAL, 0);
    assert.deepEqual([t.sectionInfo().a, t.sectionInfo().b, t.sectionInfo().valid], [A, TOTAL, true]);
    t.seek(TOTAL, 0);
    assert.equal(t.positionAt(0), A, '止まっている時: seek(total) は A');
    t.seek(TOTAL + 12345, 0);
    assert.equal(t.positionAt(0), A, '止まっている時: 曲の長さを超える目標も A');
    t.seek(TOTAL - 1, 0);
    assert.equal(t.positionAt(0), TOTAL - 1, 'B より前（total − 1）は、そのまま通る');
    t.seek(A + 10, 0);
    const { now } = startPlay(t, r);
    const plan = t.seek(TOTAL, now);
    assert.equal(plan.offsetFrame, A, '鳴っている時: seek(total) は A から始め直す');
    // 区間が無い時は、今までどおり total − 1 へ丸める
    const u = mk();
    u.seek(TOTAL, 0);
    assert.equal(u.positionAt(0), TOTAL - 1);
    u.setMarkB(TOTAL, 0);   // B だけ（区間は有効でない）
    u.seek(TOTAL + 5, 0);
    assert.equal(u.positionAt(0), TOTAL - 1);
  });
}
