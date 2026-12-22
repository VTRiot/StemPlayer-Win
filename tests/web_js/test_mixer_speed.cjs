// mixer.js の Transport（位置・状態・予定の時刻の計算。Web Audio を使わない）の、再生の速さ（P2-3 段 T1）の試験。窓なし。
// 時刻は試験が渡す（待ち時間に頼らない）。期待値は、実装の式を写さず、整数と有理数（速さ = n/d。0.5・0.75・1・1.25・1.5 は 2 進で割り切れる）で別に出す。
// 状態の表（段 T1）の 1 マスごとに、下の試験が当たる。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Mixer, cfg } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const LONG = 441000; // 長い所の式を当てるための曲の長さ（10 秒。シークの目標用）
const Transport = Mixer.Transport;

// 設定（config/default.toml の [web]）から。数の直書きはしない
const LEAD = Math.ceil(C.start_lead_sec * SR);
const FADE = Math.ceil(C.speed_fade_sec * SR);
const TAIL = Math.ceil(C.speed_tail_sec * SR);
const LS = Math.ceil(C.speed_lead_sec * SR);
const SPEED = { fadeSec: C.speed_fade_sec, tailSec: C.speed_tail_sec, stretchLeadSec: C.speed_lead_sec };

// 試験で当てる速さ（分数で持つ）
const RATES = [[1, 2], [3, 4], [1, 1], [5, 4], [3, 2]];
const rv = (r) => r[0] / r[1];
const ceilDiv = (a, b) => Math.floor((a + b - 1) / b); // a, b は正の整数

function mk(total, extra, lead) {
  const t = new Transport(SR, lead === undefined ? C.start_lead_sec : lead, Object.assign({}, SPEED, extra || {}));
  t.load(total);
  return t;
}
const at = (t, f) => t.positionAt(f / SR);

// 速さ 1.0 は、製品では 100% の道（direct）。試験用の入口（forceStretchAtUnity）で伸縮の道へも通す
function variants() {
  const out = [];
  for (const r of RATES) {
    out.push({ r, force: false });
    if (r[0] === r[1]) out.push({ r, force: true });
  }
  return out;
}
const isStr = (v) => v.force || v.r[0] !== v.r[1];
const vname = (v) => 'r=' + v.r[0] + '/' + v.r[1] + (v.force ? '(伸縮で 1.0)' : '');
const forceOpts = (v) => (v.force ? { forceStretchAtUnity: true } : {});

// 命令の形の確認: 時刻は整数フレーム・今（F）より前でない
function assertCmdFrames(cmds, F, label) {
  for (const c of cmds) {
    const frames = c.op === 'gate' || c.op === 'srcFade' ? [c.f0, c.f1] : [c.atFrame];
    for (const f of frames) {
      assert.ok(Number.isInteger(f), label + ': 整数フレーム ' + JSON.stringify(c));
      assert.ok(f >= F, label + ': 今より前の時刻に予定していない ' + JSON.stringify(c) + ' F=' + F);
    }
    if (c.op === 'gate' || c.op === 'srcFade') assert.ok(c.f1 >= c.f0, label + ': f1 >= f0');
    if (c.op === 'stretchSchedule' && c.active) assert.ok(Number.isInteger(c.input), label + ': 入力の位置は整数');
  }
}

// ゲート（伸縮ノードの後ろの GainNode）の模型。gate 命令 = f0 の値を保ち、f1 までに v1 へ直線（cancelAndHold + linearRamp）
class GateModel {
  constructor(v) { this.segs = [{ f0: -Infinity, f1: -Infinity, v0: v, v1: v }]; }
  at(f) {
    let s = this.segs[0];
    for (const x of this.segs) if (x.f0 <= f) s = x;
    if (f >= s.f1 || s.f1 === s.f0) return s.v1;
    return s.v0 + (s.v1 - s.v0) * (f - s.f0) / (s.f1 - s.f0);
  }
  apply(cmds, fadeFrames) {
    for (const c of cmds) {
      if (c.op === 'gate') {
        const v0 = this.at(c.f0);
        if (c.f1 > c.f0) {
          const slope = Math.abs(c.v1 - v0) / (c.f1 - c.f0);
          assert.ok(slope <= 1 / fadeFrames + 1e-12, '絞りの傾きが 1 / fade を超えない（段差が無い） ' + JSON.stringify(c) + ' 傾き ' + slope);
        } else {
          assert.equal(v0, c.v1, '即の切り替えは、値が同じ時だけ（段差を作らない） ' + JSON.stringify(c));
        }
        this.segs = this.segs.filter((x) => x.f0 < c.f0);
        this.segs.push({ f0: c.f0, f1: c.f1, v0, v1: c.v1 });
      } else if (c.op === 'stretchSchedule' && c.active === false) {
        assert.ok(Math.abs(this.at(c.atFrame)) < 1e-12, '伸縮ノードを止める時刻には、ゲートは 0 ' + JSON.stringify(c) + ' ゲート ' + this.at(c.atFrame));
      }
    }
  }
}

const sched = (atFrame, input, rate, active) => ({ op: 'stretchSchedule', atFrame, input, rate, active });
const gate = (f0, f1, v1) => ({ op: 'gate', f0, f1, v1 });

// ---- 足す前の Transport の写し（逐語。速さ 100% の動きが変わっていない事の基準）----
class LegacyTransport {
  constructor(sampleRate, leadSec) {
    this.sampleRate = sampleRate;
    this.leadFrames = Math.ceil(leadSec * sampleRate);
    this.state = 'empty'; this.total = 0; this.pos = 0; this.startFrame = 0;
  }
  _nowFrame(nowSec) { return Math.round(nowSec * this.sampleRate); }
  _sec(frame) { return frame / this.sampleRate; }
  load(totalFrames) {
    if (!Number.isInteger(totalFrames) || totalFrames <= 0) throw new RangeError('totalFrames');
    this.total = totalFrames; this.pos = 0; this.state = 'stopped';
  }
  clear() { this.total = 0; this.pos = 0; this.state = 'empty'; }
  positionAt(nowSec) {
    if (this.state === 'empty') return 0;
    if (this.state !== 'playing') return this.pos;
    const elapsed = this._nowFrame(nowSec) - this.startFrame;
    return Math.min(this.total, this.pos + Math.max(0, elapsed));
  }
  play(nowSec) {
    if (this.state === 'empty') throw new Mixer.MixerError('no_source', '入れ物が無い');
    if (this.state === 'playing') return null;
    this.startFrame = this._nowFrame(nowSec) + this.leadFrames;
    this.state = 'playing';
    return { whenSec: this._sec(this.startFrame), offsetFrame: this.pos };
  }
  pause(nowSec) {
    if (this.state !== 'playing') return null;
    const stopFrame = this._nowFrame(nowSec) + this.leadFrames;
    const reached = this.pos + Math.max(0, stopFrame - this.startFrame);
    if (reached >= this.total) { this.pos = 0; this.state = 'stopped'; return { stopSec: this._sec(stopFrame), ended: true }; }
    this.pos = reached; this.state = 'paused';
    return { stopSec: this._sec(stopFrame), ended: false };
  }
  seek(frame, nowSec) {
    if (this.state === 'empty') throw new Mixer.MixerError('no_source', '入れ物が無い');
    if (typeof frame !== 'number' || !Number.isFinite(frame)) throw new TypeError('位置は有限の数');
    const target = Math.min(this.total - 1, Math.max(0, Math.floor(frame)));
    if (this.state !== 'playing') { this.pos = target; return null; }
    this.startFrame = this._nowFrame(nowSec) + this.leadFrames;
    this.pos = target;
    return { switchSec: this._sec(this.startFrame), offsetFrame: target };
  }
  ended() { if (this.state !== 'playing') return false; this.state = 'stopped'; this.pos = 0; return true; }
  stop() { if (this.state === 'empty') return false; this.state = 'stopped'; this.pos = 0; return true; }
}

function prng(seed) {
  let s = seed | 0;
  return () => {
    s = (s + 0x6D2B79F5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function attempt(fn) {
  try { return { ok: fn() }; } catch (e) { return { err: e.constructor.name + ':' + (e.code || '') }; }
}

// ---- 状態の表: 100% の道（速さ 1・伸縮の入口を使わない）は、足す前と同じ ----
test('回帰: 速さ 1 のまま、play・pause・seek・ended・stop・load・clear・位置の戻り値と状態が、足す前の写しと全部同じ（40 通りの乱数列 × 300 手）', () => {
  const totals = [N, 5000, 1, 4097];
  let steps = 0;
  for (let seed = 1; seed <= 40; seed++) {
    const rnd = prng(seed);
    const legacy = new LegacyTransport(SR, C.start_lead_sec);
    const t = new Transport(SR, C.start_lead_sec);
    let now = 0;
    for (let i = 0; i < 300; i++) {
      now += rnd() < 0.1 ? Math.floor(rnd() * 300000) : Math.floor(rnd() * 6000);
      const sec = now / SR;
      const k = Math.floor(rnd() * 11);
      let a; let b; let name;
      if (k === 0) { const tot = totals[Math.floor(rnd() * totals.length)]; name = 'load'; a = attempt(() => legacy.load(tot)); b = attempt(() => t.load(tot)); }
      else if (k === 1) { name = 'clear'; a = attempt(() => legacy.clear()); b = attempt(() => t.clear()); }
      else if (k === 2 || k === 3) { name = 'play'; a = attempt(() => legacy.play(sec)); b = attempt(() => t.play(sec)); }
      else if (k === 4 || k === 5) { name = 'pause'; a = attempt(() => legacy.pause(sec)); b = attempt(() => t.pause(sec)); }
      else if (k === 6 || k === 7) {
        const arg = rnd() < 0.05 ? NaN : (rnd() * (legacy.total + 200)) - 100;
        name = 'seek'; a = attempt(() => legacy.seek(arg, sec)); b = attempt(() => t.seek(arg, sec));
      }
      else if (k === 8) { name = 'ended'; a = attempt(() => legacy.ended()); b = attempt(() => t.ended()); }
      else if (k === 9) { name = 'stop'; a = attempt(() => legacy.stop()); b = attempt(() => t.stop()); }
      else {
        // 速さ 1 を指定しても何も起きない（empty は play・seek と同じく投げる）
        name = 'setRate(1)';
        a = legacy.state === 'empty' ? { err: 'MixerError:no_source' } : { ok: null };
        b = attempt(() => t.setRate(1, sec));
      }
      assert.deepEqual(b, a, 'seed ' + seed + ' 手 ' + i + ' ' + name);
      assert.equal(t.state, legacy.state, name + ' 後の状態');
      assert.equal(t.pos, legacy.pos, name + ' 後の pos');
      assert.equal(t.total, legacy.total);
      if (legacy.state === 'playing') assert.equal(t.startFrame, legacy.startFrame, name + ' 後の startFrame');
      assert.equal(t.positionAt(sec), legacy.positionAt(sec), name + ' 後の位置');
      assert.equal(t.positionAt(sec + 3), legacy.positionAt(sec + 3), name + ' 後の位置（先）');
      assert.equal(t.rate, 1);
      steps++;
    }
  }
  assert.equal(steps, 12000);
});

// ---- 状態の表: 空（入れ物なし）----
test('空: play・seek・setRate は MixerError(no_source)。pause・stop・ended・checkEnd・stopPlan・quiesce・endFrame は何も起こさない。位置は 0', () => {
  const t = new Transport(SR, C.start_lead_sec, SPEED);
  assert.throws(() => t.play(0), (e) => e.code === 'no_source');
  assert.throws(() => t.seek(5, 0), (e) => e.code === 'no_source');
  assert.throws(() => t.setRate(0.5, 0), (e) => e.code === 'no_source');
  assert.equal(t.pause(0), null);
  assert.equal(t.stop(), false);
  assert.equal(t.ended(), false);
  assert.equal(t.checkEnd(0), null);
  assert.deepEqual(t.stopPlan(0), { changed: false, cmds: [] });
  assert.deepEqual(t.quiesceCommands(0), []);
  assert.equal(t.endFrame(), null);
  assert.equal(t.stretchInvolved(0), false);
  assert.equal(at(t, 12345), 0);
});

// ---- 速さの値の検査・定数 ----
test('setRate: 数でなければ TypeError・範囲外は RangeError・範囲の端は通る。定数は凍結されていて、上下の間に 1 が入る', () => {
  const t = mk(N);
  for (const bad of [NaN, Infinity, '1', null, undefined]) assert.throws(() => t.setRate(bad, 0), TypeError);
  const lo = Mixer.SPEED_DEFAULTS.minRate; const hi = Mixer.SPEED_DEFAULTS.maxRate;
  assert.throws(() => t.setRate(lo - 0.01, 0), RangeError);
  assert.throws(() => t.setRate(hi + 0.01, 0), RangeError);
  assert.throws(() => t.setRate(0, 0), RangeError);
  assert.equal(t.setRate(lo, 0), null); assert.equal(t.rate, lo);
  assert.equal(t.setRate(hi, 0), null); assert.equal(t.rate, hi);
  assert.ok(Object.isFrozen(Mixer.SPEED_DEFAULTS));
  assert.ok(lo > 0 && lo <= 1 && hi >= 1);
  assert.equal(Mixer.SPEED_UNITY, 1);
  // 設定の値と JS の既定が同じ（pytest も突き合わせる）
  assert.equal(Mixer.SPEED_DEFAULTS.fadeSec, C.speed_fade_sec);
  assert.equal(Mixer.SPEED_DEFAULTS.tailSec, C.speed_tail_sec);
  assert.equal(Mixer.SPEED_DEFAULTS.stretchLeadSec, C.speed_lead_sec);
  assert.equal(Mixer.SPEED_DEFAULTS.leadMarginSec, C.speed_lead_margin_sec);
  // 試験が使う速さは、幅の中
  for (const r of RATES) { assert.ok(rv(r) >= lo && rv(r) <= hi); }
});

test('Transport の速さの設定の検査: 負の絞り・鳴り残し・先読み、下限 0 以下・上限が下限未満は RangeError。speedLeadSec は先読みと（遅れ + 余裕）の大きい方', () => {
  assert.throws(() => new Transport(SR, 0.05, { fadeSec: -1 }), RangeError);
  assert.throws(() => new Transport(SR, 0.05, { tailSec: -1 }), RangeError);
  assert.throws(() => new Transport(SR, 0.05, { stretchLeadSec: -1 }), RangeError);
  assert.throws(() => new Transport(SR, 0.05, { minRate: 0 }), RangeError);
  assert.throws(() => new Transport(SR, 0.05, { minRate: 1, maxRate: 0.9 }), RangeError);
  const m = C.speed_lead_margin_sec;
  assert.equal(Mixer.speedLeadSec(0), Math.max(C.speed_lead_sec, m));
  assert.equal(Mixer.speedLeadSec(0.15), Math.max(C.speed_lead_sec, 0.15 + m));
  assert.equal(Mixer.speedLeadSec(1), 1 + m, '遅れが大きければ、遅れ + 余裕');
  assert.throws(() => Mixer.speedLeadSec(-0.1), RangeError);
  assert.throws(() => Mixer.speedLeadSec(NaN), RangeError);
  const t = mk(N);
  t.setStretchLeadSec(0.5);
  assert.equal(t.stretchLeadFrames, Math.ceil(0.5 * SR));
  assert.throws(() => t.setStretchLeadSec(-1), RangeError);
});

// ---- 場面 A: 再生して進む（状態の表: 再生 × 止の 2 列、位置を聞く × 鳴の 2 列）----
test('A 再生して進む: 速さ r ∈ {0.5, 0.75, 1.0, 1.25, 1.5}（1.0 は 100% の道と、伸縮の道の両方）× 経過 {0, Ls-1, Ls, Ls+1, 1 秒} × 開始位置 {0, 5000} × 曲 {N, 長い曲}', () => {
  let cells = 0;
  for (const total of [N, LONG]) {
    for (const v of variants()) {
      for (const pos0 of [0, 5000]) {
        const t = mk(total, forceOpts(v));
        assert.equal(t.seek(pos0, 0), null);
        assert.equal(t.setRate(rv(v.r), 0), null, '止まっている間の速さの変更は命令を出さない');
        assert.equal(t.rate, rv(v.r));
        const F0 = 1234;
        const plan = t.play(F0 / SR);
        const S = F0 + (isStr(v) ? Math.max(LS, FADE) : LEAD);
        if (isStr(v)) {
          assert.deepEqual(plan, {
            path: 'stretch', whenSec: S / SR, offsetFrame: pos0,
            cmds: [sched(S, pos0, rv(v.r), true), gate(S, S + FADE, 1)],
          }, vname(v));
          assertCmdFrames(plan.cmds, F0, vname(v));
        } else {
          assert.deepEqual(plan, { whenSec: S / SR, offsetFrame: pos0 }, vname(v));
        }
        assert.equal(at(t, F0 + 1), pos0, '始まる前の間は始めた位置');
        for (const el of [0, LS - 1, LS, LS + 1, SR]) {
          const F = F0 + el;
          const exp = Math.min(total, pos0 + v.r[0] * Math.max(0, F - S) / v.r[1]);
          assert.equal(at(t, F), exp, vname(v) + ' 経過 ' + el);
          cells++;
        }
        assert.equal(t.play((F0 + 5) / SR), null, '鳴っている間の再生は何もしない');
      }
    }
  }
  assert.ok(cells > 0);
});

// ---- 場面 B: 再生中に速さを替える ----
test('B 再生中に速さを替える: (今の速さ → 新しい速さ) 全 20 通り（同じ速さは null）× 時刻 {再生直後・中ほど・終わりの直前} × 伸縮で 1.0 を通す/通さない。道・命令の順・位置の連続・新しい式・終わりの時刻', () => {
  let cells = 0;
  for (const force of [false, true]) {
    for (const from of RATES) {
      for (const to of RATES) {
        for (const when of ['just', 'mid', 'end']) {
          const vFrom = { r: from, force };
          const fromStr = isStr(vFrom);
          const toStr = force || to[0] !== to[1];
          const total = LONG; const pos0 = 20000; const F0 = 10000;
          const t = mk(total, force ? { forceStretchAtUnity: true } : {});
          t.seek(pos0, 0); t.setRate(rv(from), 0);
          const playPlan = t.play(F0 / SR);
          const S = F0 + (fromStr ? Math.max(LS, FADE) : LEAD);
          const old = (F) => Math.min(total, pos0 + from[0] * Math.max(0, F - S) / from[1]);
          const Fc = when === 'just' ? F0 + 1
            : when === 'mid' ? S + 30000
              : S + Math.floor((total - 3000 - pos0) * from[1] / from[0]);
          const label = 'force=' + force + ' ' + from.join('/') + '→' + to.join('/') + ' ' + when;
          const gm = new GateModel(0);
          if (playPlan.cmds) gm.apply(playPlan.cmds, FADE);
          const plan = t.setRate(rv(to), Fc / SR);
          if (from[0] * to[1] === to[0] * from[1]) { assert.equal(plan, null, label + ' 同じ速さは null'); continue; }
          let T; let kind;
          if (fromStr && toStr) { kind = 'rate'; T = Fc + Math.max(LS, FADE); }
          else if (fromStr) { kind = 'to_direct'; T = Fc + Math.max(LEAD, FADE); }
          else { kind = 'to_stretch'; T = Fc + Math.max(LS, FADE); }
          const P = Math.floor(old(T));
          assert.equal(plan.kind, kind, label);
          assertCmdFrames(plan.cmds, Fc, label);
          gm.apply(plan.cmds, FADE);
          const r2 = rv(to);
          if (kind === 'rate') {
            assert.deepEqual(plan, { kind, cmds: [sched(T, P, r2, true)] }, label);
          } else if (kind === 'to_direct') {
            assert.deepEqual(plan, {
              kind, whenSec: T / SR, offsetFrame: P,
              cmds: [gate(T - FADE, T, 0), { op: 'stretchSchedule', atFrame: T, active: false },
                { op: 'srcFade', which: 'new', f0: T, f1: T + FADE, v1: 1, v0: 0 }],
            }, label);
          } else {
            assert.deepEqual(plan, {
              kind, switchSec: T / SR,
              cmds: [{ op: 'srcFade', which: 'old', f0: T - FADE, f1: T, v1: 0 }, { op: 'sourceStop', atFrame: T },
                sched(T, P, r2, true), gate(T, T + FADE, 1)],
            }, label);
          }
          // 切り替えの途中も位置は飛ばない（前の区間の続きを答える）
          for (const F of [Fc, Math.floor((Fc + T) / 2), T - 1]) assert.equal(at(t, F), old(F), label + ' 切り替えの途中 F=' + F);
          // 新しい区間は、ちょうど T から。整数の位置 P + r' × 経過
          for (const F of [T, T + 1, T + 10000, T + 5 * SR]) {
            assert.equal(at(t, F), Math.min(total, P + to[0] * (F - T) / to[1]), label + ' 新しい式 F=' + F);
          }
          assert.equal(t.rate, r2, label);
          assert.equal(t.stretch, toStr, label + ' 道');
          assert.equal(t.endFrame(), T + ceilDiv(Math.max(0, total - P) * to[1], to[0]), label + ' 終わりの時刻');
          cells++;
        }
      }
    }
  }
  assert.equal(cells, 2 * 20 * 3, '全部の組に当てた（速さの組 20 通り × 時刻 3 × 伸縮で 1.0 を通す/通さない 2）');
});

// ---- 場面 C: 一時停止と再開 ----
test('C 一時停止と再開: r ∈ 5 速さ × 一時停止の位置 = floor(Z の位置)・停止の時刻・絞りの命令・再開（直後・鳴り残しの後）。100% の道は足す前と同じ', () => {
  for (const v of variants()) {
    const total = LONG; const pos0 = 5000; const F0 = 1000;
    const t = mk(total, forceOpts(v));
    t.seek(pos0, 0); t.setRate(rv(v.r), 0);
    t.play(F0 / SR);
    const str = isStr(v);
    const S = F0 + (str ? Math.max(LS, FADE) : LEAD);
    const Fp = S + 20000;
    const stopOff = str ? Math.max(LEAD, FADE) : LEAD;
    const Z = Fp + stopOff;
    const expPos = Math.floor(pos0 + v.r[0] * (Z - S) / v.r[1]);
    const plan = t.pause(Fp / SR);
    assert.equal(plan.stopSec, Z / SR, vname(v));
    assert.equal(plan.ended, false);
    if (str) {
      assert.deepEqual(plan.cmds, [gate(Z - FADE, Z, 0), { op: 'stretchSchedule', atFrame: Z, active: false }], vname(v));
      assertCmdFrames(plan.cmds, Fp, vname(v));
      const gm = new GateModel(1); gm.apply(plan.cmds, FADE);
    } else assert.equal(plan.cmds, undefined, '100% の道は絞らない（今のまま）');
    assert.equal(t.state, 'paused');
    assert.equal(at(t, Fp), expPos, vname(v) + ' 一時停止の位置');
    assert.equal(at(t, Fp + 99999), expPos, '止めている間は変わらない');
    assert.equal(t.pause(Fp / SR), null, '止まっていれば何もしない');
    // 再開（止めた直後と、十分後）
    for (const Fr of [Fp, Z + 2 * TAIL + LS]) {
      const t2 = mk(total, forceOpts(v));
      t2.seek(pos0, 0); t2.setRate(rv(v.r), 0); t2.play(F0 / SR); t2.pause(Fp / SR);
      const plan2 = t2.play(Fr / SR);
      if (str) {
        const S2 = Math.max(Fr + Math.max(LS, FADE), Z + TAIL);
        assert.deepEqual(plan2, {
          path: 'stretch', whenSec: S2 / SR, offsetFrame: expPos,
          cmds: [sched(S2, expPos, rv(v.r), true), gate(S2, S2 + FADE, 1)],
        }, vname(v) + ' 再開 Fr=' + Fr);
        assert.equal(at(t2, S2 + 10000), Math.min(total, expPos + v.r[0] * 10000 / v.r[1]));
      } else {
        assert.deepEqual(plan2, { whenSec: (Fr + LEAD) / SR, offsetFrame: expPos });
      }
    }
  }
});

test('C 一時停止: 終わりの前後の境目。終わりに着く計算なら「終わり」扱い（stopped・位置 0・絞りの命令は付く）、1 フレーム手前なら paused で 1 つ手前の位置', () => {
  for (const v of variants()) {
    const total = LONG; const back = 100; const pos0 = total - back; const F0 = 500;
    const str = isStr(v);
    const S = F0 + (str ? Math.max(LS, FADE) : LEAD);
    const stopOff = str ? Math.max(LEAD, FADE) : LEAD;
    const z0 = ceilDiv(back * v.r[1], v.r[0]); // Z - S がこれ以上なら、止める前に終わりへ着く
    for (const [dz, ended] of [[0, true], [-1, false], [5, true]]) {
      const t = mk(total, forceOpts(v));
      t.seek(pos0, 0); t.setRate(rv(v.r), 0); t.play(F0 / SR);
      const Z = S + z0 + dz;
      const Fp = Z - stopOff;
      assert.ok(Fp >= F0);
      const plan = t.pause(Fp / SR);
      assert.equal(plan.ended, ended, vname(v) + ' dz=' + dz);
      if (ended) { assert.equal(t.state, 'stopped'); assert.equal(at(t, Fp), 0); }
      else {
        assert.equal(t.state, 'paused');
        assert.equal(at(t, Fp), pos0 + Math.floor(Math.min(back, (z0 - 1) * v.r[0] / v.r[1])), vname(v));
      }
      assert.equal(!!plan.cmds, str, '伸縮の道は終わりでも絞って止める');
    }
  }
});

// ---- 場面 D: シーク ----
test('D シーク: 速さ r × 停止中・一時停止中・再生中 × 目標 {0・中ほど・末尾・末尾超え・負・小数・非数}。範囲 [0, total-1]。伸縮の再生中は 絞る → 予定 → 上げる の順', () => {
  const targets = [[0, 0], [50000, 50000], [LONG - 1, LONG - 1], [LONG + 999, LONG - 1], [-5, 0], [1234.9, 1234]];
  for (const v of variants()) {
    for (const [arg, exp] of targets) {
      // 止まっている間は位置だけ替わる
      const t = mk(LONG, forceOpts(v));
      t.setRate(rv(v.r), 0);
      assert.equal(t.seek(arg, 0), null);
      assert.equal(at(t, 0), exp);
      assert.equal(t.rate, rv(v.r), 'シークは速さを替えない');
      // 一時停止中（曲の途中で止めてから、目標へ）
      const tp = mk(LONG, forceOpts(v));
      tp.setRate(rv(v.r), 0); tp.seek(7000, 0); tp.play(10 / SR); tp.pause(20000 / SR);
      assert.equal(tp.state, 'paused');
      assert.equal(tp.seek(arg, 30000 / SR), null);
      assert.equal(tp.state, 'paused');
      assert.equal(at(tp, 30000), exp);
      assert.equal(tp.rate, rv(v.r));
      // 再生中
      const t2 = mk(LONG, forceOpts(v));
      t2.setRate(rv(v.r), 0); t2.seek(7000, 0);
      const F0 = 100; t2.play(F0 / SR);
      const Fs = 100000;
      const plan = t2.seek(arg, Fs / SR);
      const str = isStr(v);
      if (str) {
        const S = Fs + Math.max(LS, FADE);
        assert.deepEqual(plan, {
          path: 'stretch', switchSec: S / SR, offsetFrame: exp,
          cmds: [gate(S - FADE, S, 0), sched(S, exp, rv(v.r), true), gate(S, S + FADE, 1)],
        }, vname(v) + ' 目標 ' + arg);
        assertCmdFrames(plan.cmds, Fs, 'seek');
        assert.equal(at(t2, Fs), exp, '押した瞬間に目標を表示する（今と同じ）');
        assert.equal(at(t2, S + 12345), Math.min(LONG, exp + v.r[0] * 12345 / v.r[1]));
      } else {
        const S = Fs + LEAD;
        assert.deepEqual(plan, { switchSec: S / SR, offsetFrame: exp }, vname(v));
        assert.equal(at(t2, S + 12345), Math.min(LONG, exp + 12345));
      }
      assert.equal(t2.state, 'playing');
    }
    for (const bad of [NaN, Infinity, 'x', undefined, null]) {
      const t = mk(N, forceOpts(v)); t.setRate(rv(v.r), 0);
      assert.throws(() => t.seek(bad, 0), TypeError);
    }
  }
});

// ---- 場面 E: 曲の終わり ----
test('E 曲の終わり: 終わりの時刻 = S + ceil((終わり - 位置) / r)。伸縮の道は checkEnd が、その時刻の 1 つ手前では null・時刻で 1 回だけ「終わり」（stopped・位置 0）。100% の道は ended()', () => {
  for (const v of variants()) {
    for (const total of [N, LONG]) {
      for (const remain of [1, 3, 1000, 12345]) {
        const pos0 = total - remain; const F0 = 777;
        const t = mk(total, forceOpts(v));
        t.seek(pos0, 0); t.setRate(rv(v.r), 0); t.play(F0 / SR);
        const str = isStr(v);
        const S = F0 + (str ? Math.max(LS, FADE) : LEAD);
        const E = S + ceilDiv(remain * v.r[1], v.r[0]);
        assert.equal(t.endFrame(), E, vname(v) + ' remain=' + remain);
        assert.equal(at(t, E - 1) <= total, true);
        assert.equal(at(t, E), total, '終わりの時刻に着く');
        assert.equal(at(t, E + 5 * SR), total, '終わりを超えない');
        if (str) {
          assert.equal(t.checkEnd((E - 1) / SR), null);
          assert.equal(t.state, 'playing', '手前ではまだ鳴っている');
          const r = t.checkEnd(E / SR);
          assert.deepEqual(r, { cmds: [gate(E, E, 0), { op: 'stretchSchedule', atFrame: E, active: false }] });
          assert.equal(t.state, 'stopped'); assert.equal(at(t, E), 0);
          assert.equal(t.checkEnd(E / SR), null, '終わりは 1 回だけ');
          assert.equal(t.ended(), false);
          assert.equal(t.endFrame(), null);
        } else {
          assert.equal(t.checkEnd(E / SR), null, '100% の道の終わりは音源の知らせ（checkEnd は見ない）');
          assert.equal(t.state, 'playing');
          assert.equal(t.ended(), true);
          assert.equal(t.state, 'stopped'); assert.equal(t.pos, 0);
        }
      }
    }
  }
});

test('E 曲の終わり: 止まっている間・まだ始まっていない間は checkEnd が null。終わりの直前に速さを替えると、終わりの時刻は替えた先から数え直され、位置は終わりで頭打ち', () => {
  const t = mk(N);
  t.setRate(0.5, 0);
  assert.equal(t.checkEnd(1e6), null, '止まっている');
  assert.equal(t.endFrame(), null);
  t.seek(N - 2, 0); t.play(0);
  assert.equal(t.checkEnd(1 / SR), null, '始まる前');
  // 終わりの 2 フレーム手前で再生中に 1.5 へ。切り替えの先 T では、もう終わりに着いている（位置は終わり）
  const S = Math.max(LS, FADE);
  const Fc = S + 4; // 位置 = N-2 + 0.5*4 = N（着いている）
  const plan = t.setRate(1.5, Fc / SR);
  const T = Fc + Math.max(LS, FADE);
  assert.deepEqual(plan.cmds, [sched(T, N, 1.5, true)]);
  assert.equal(t.endFrame(), T, '残りが 0 なら、先の時刻がそのまま終わり');
  assert.equal(at(t, T + 100), N);
  assert.deepEqual(t.checkEnd(T / SR), { cmds: [gate(T, T, 0), { op: 'stretchSchedule', atFrame: T, active: false }] });
});

// ---- 状態の表: 道が関わる 4 列 × 止める・曲を替える ----
test('stopPlan・quiesceCommands・曲を替える（load・clear）: 伸縮が関わる時だけ命令が出る。load・clear で速さは 1 に戻る（位置 0・区間は捨てる）', () => {
  for (const v of variants()) {
    const str = isStr(v);
    const t = mk(LONG, forceOpts(v));
    t.setRate(rv(v.r), 0);
    // 止まっている間
    assert.deepEqual(t.quiesceCommands(10 / SR), []);
    assert.equal(t.stretchInvolved(10 / SR), false);
    t.play(100 / SR);
    const F = 50000;
    assert.equal(t.stretchInvolved(F / SR), str);
    assert.deepEqual(t.quiesceCommands(F / SR), str ? [gate(F, F, 0), { op: 'stretchSchedule', atFrame: F, active: false }] : []);
    assert.equal(t.state, 'playing', 'quiesce は状態を替えない');
    const sp = t.stopPlan(F / SR);
    assert.equal(sp.changed, true);
    assert.deepEqual(sp.cmds, str ? [gate(F, F + FADE, 0), { op: 'stretchSchedule', atFrame: F + FADE, active: false }] : []);
    assert.equal(t.state, 'stopped'); assert.equal(at(t, F), 0);
    assert.deepEqual(t.stopPlan(F / SR), { changed: true, cmds: [] }, '止まっていても位置 0 に戻す（stop と同じ）');
    // 曲を替える
    t.load(N);
    assert.equal(t.rate, 1); assert.equal(t.stretch, false); assert.equal(t.pos, 0); assert.equal(t.state, 'stopped');
    assert.equal(t.endPos, N);
    t.setRate(rv(v.r), 0);
    t.clear();
    assert.equal(t.rate, 1); assert.equal(t.state, 'empty'); assert.equal(t.endPos, 0);
  }
});

test('stopPlan の後の再開は、絞って止めた後の鳴り残しが終わってから（quietUntil）', () => {
  const t = mk(LONG, { tailSec: 0.5, forceStretchAtUnity: true });
  const TAILb = Math.ceil(0.5 * SR);
  t.play(0);
  const F = 30000;
  t.stopPlan(F / SR);
  const plan = t.play((F + 10) / SR);
  const S = F + FADE + TAILb;
  assert.equal(plan.whenSec, S / SR, '鳴り残しの後まで待つ');
  assert.deepEqual(plan.cmds, [sched(S, 0, 1, true), gate(S, S + FADE, 1)]);
});

// ---- 切り替えの途中で止める（伸縮 → 100% の途中・100% → 伸縮の途中）----
test('切り替えの途中の一時停止・止める: 前の区間が伸縮なら、行き先が 100% の道でも絞って止める命令が付く。切り替えが済めば付かない（100% の道は今のまま）', () => {
  // 伸縮 → 100% の途中（Tb より前）
  const t = mk(LONG);
  t.setRate(0.75, 0); t.seek(10000, 0); t.play(0);
  const Fc = LS + 20000;
  const to = t.setRate(1, Fc / SR);
  const Tb = Fc + Math.max(LEAD, FADE);
  assert.equal(to.whenSec, Tb / SR);
  assert.equal(t.stretch, false);
  assert.equal(t.stretchInvolved((Tb - 1) / SR), true, 'Tb まで伸縮ノードが鳴っている');
  assert.equal(t.stretchInvolved(Tb / SR), false, 'Tb で伸縮ノードは止まる');
  const Fp = Fc + 5;
  const Z = Fp + Math.max(LEAD, FADE);
  const p = t.pause(Fp / SR);
  assert.equal(p.stopSec, Z / SR);
  assert.deepEqual(p.cmds, [gate(Z - FADE, Z, 0), { op: 'stretchSchedule', atFrame: Z, active: false }]);
  assert.equal(t.state, 'paused');
  // 切り替えが済んだ後の一時停止は、100% の道の今のまま（cmds 無し）
  const u = mk(LONG);
  u.setRate(0.75, 0); u.play(0);
  const Fu = LS + 20000;
  u.setRate(1, Fu / SR);
  const Tu = Fu + Math.max(LEAD, FADE);
  const q = u.pause((Tu + 5000) / SR);
  assert.equal(q.cmds, undefined);
  assert.equal(q.stopSec, (Tu + 5000 + LEAD) / SR);
  // 100% → 伸縮の途中（行き先が伸縮）。止めると、まだ鳴っている 100% の音源の止め時刻も stopSec で返る
  const w = mk(LONG);
  w.play(0);
  const Fw = LEAD + 20000;
  const ts = w.setRate(1.25, Fw / SR);
  const Tw = Fw + Math.max(LS, FADE);
  assert.equal(ts.switchSec, Tw / SR);
  const pw = w.pause((Fw + 5) / SR);
  assert.equal(pw.stopSec, (Fw + 5 + Math.max(LEAD, FADE)) / SR);
  assert.ok(pw.cmds, '行き先が伸縮なので絞って止める');
  // stopPlan・quiesce も同じ判定
  const x = mk(LONG);
  x.setRate(0.75, 0); x.play(0);
  x.setRate(1, Fu / SR);
  assert.deepEqual(x.quiesceCommands((Fu + 1) / SR), [gate(Fu + 1, Fu + 1, 0), { op: 'stretchSchedule', atFrame: Fu + 1, active: false }]);
  assert.deepEqual(x.quiesceCommands((Tu + 1) / SR), []);
});

// ---- 場面 F/G の周辺: 鳴り残しの待ち・絞りが先読みより長い設定 ----
test('鳴り残しの待ち（tail が先読みより長い設定）: 一時停止の直後の再開・道の切り替えは quietUntil の後。伸縮 → 100% → 伸縮 の往復も', () => {
  const TAILb = Math.ceil(0.5 * SR);
  const t = mk(LONG, { tailSec: 0.5 });
  t.setRate(0.5, 0); t.seek(5000, 0);
  const F0 = 1000; t.play(F0 / SR);
  const S = F0 + LS;
  const Fp = S + 5000; const Z = Fp + LEAD;
  const p = t.pause(Fp / SR);
  assert.equal(p.stopSec, Z / SR);
  const pos1 = Math.floor(5000 + 0.5 * (Z - S));
  const Fr = Fp + 10;
  const r = t.play(Fr / SR);
  const S2 = Z + TAILb;
  assert.ok(Fr + LS < S2, '鳴り残しが先読みより長い設定になっている');
  assert.equal(r.whenSec, S2 / SR, '再開は鳴り残しの後');
  assert.equal(r.offsetFrame, pos1);
  // 伸縮 → 100%（切り替えの先 Tb で止める → quietUntil = Tb + tail）
  const Fc = S2 + 20000;
  const to = t.setRate(1, Fc / SR);
  const Tb = Fc + Math.max(LEAD, FADE);
  assert.equal(to.kind, 'to_direct'); assert.equal(to.whenSec, Tb / SR);
  // すぐ伸縮へ戻す（切り替えの途中）: 新しい伸縮の開始は Tb の鳴り残しの後
  const Fc2 = Fc + 10;
  const back = t.setRate(0.75, Fc2 / SR);
  const Tb2 = Tb + TAILb;
  assert.ok(Fc2 + LS < Tb2);
  assert.equal(back.kind, 'to_stretch');
  assert.equal(back.switchSec, Tb2 / SR);
  // 100% の区間は Tb から（位置 to.offsetFrame）。Tb2 までの間、位置はその区間の続き。新しい伸縮の区間の入力は Tb2 での位置
  assert.deepEqual(back.cmds[2], sched(Tb2, to.offsetFrame + TAILb, 0.75, true));
  assert.equal(at(t, Tb + 50), to.offsetFrame + 50);
  assert.equal(at(t, Tb2 + 100), to.offsetFrame + TAILb + 0.75 * 100);
});

test('絞りが 100% の道の先読みより長い設定（fade > lead）・先読みが絞りより短い設定: 絞りの始めは今より前にならない。止める先は max(lead, fade)', () => {
  const o = { fadeSec: 0.1, stretchLeadSec: 0.01 };
  const FADEb = Math.ceil(0.1 * SR);
  assert.ok(FADEb > LEAD);
  const t = mk(LONG, Object.assign({ forceStretchAtUnity: true }, o));
  const F0 = 5000;
  const play = t.play(F0 / SR);
  const S = F0 + FADEb; // max(0.01 秒, 絞り)
  assert.equal(play.whenSec, S / SR);
  assertCmdFrames(play.cmds, F0, 'play');
  const Fp = S + 9000;
  const p = t.pause(Fp / SR);
  const Z = Fp + FADEb;
  assert.equal(p.stopSec, Z / SR);
  assert.deepEqual(p.cmds, [gate(Fp, Z, 0), { op: 'stretchSchedule', atFrame: Z, active: false }]);
  assertCmdFrames(p.cmds, Fp, 'pause');
  const t2 = mk(LONG, Object.assign({ forceStretchAtUnity: true }, o));
  t2.play(0);
  const sk = t2.seek(100000, 20000 / SR);
  assertCmdFrames(sk.cmds, 20000, 'seek');
  assert.equal(sk.cmds[0].f0, 20000, '絞りの始めは今ちょうど');
});

// ---- 命令の列の全体の検査（乱数の操作列。絞りの傾き・止める時刻のゲート 0・位置の連続）----
test('乱数の操作列（再生・一時停止・シーク・速さの変更・時間の経過）を 3 つの設定で流す: 命令の時刻は整数で今より前でない・絞りの傾きは 1/fade 以下・伸縮ノードを止める時刻にゲートは 0・速さを替えても位置は前の式の続き', () => {
  const configs = [
    { name: '既定', opts: {} },
    { name: '絞りが長い', opts: { fadeSec: 0.1, stretchLeadSec: 0.01 } },
    { name: '鳴り残しが長い', opts: { tailSec: 0.5 } },
  ];
  let ops = 0;
  for (const cf of configs) {
    const fadeF = Math.ceil((cf.opts.fadeSec || C.speed_fade_sec) * SR);
    for (let seed = 1; seed <= 25; seed++) {
      const rnd = prng(seed * 977);
      const t = mk(LONG, cf.opts);
      const gm = new GateModel(0);
      let now = 100;
      for (let i = 0; i < 80; i++) {
        now += Math.floor(rnd() * 30000);
        const sec = now / SR;
        const k = Math.floor(rnd() * 6);
        let plan = null; const label = cf.name + ' seed ' + seed + ' 手 ' + i;
        const wasPlaying = t.state === 'playing';
        const before = wasPlaying ? at(t, now) : null;
        if (k === 0) plan = t.play(sec);
        else if (k === 1) plan = t.pause(sec);
        else if (k === 2) plan = t.seek(Math.floor(rnd() * LONG), sec);
        else if (k === 3 || k === 4) {
          const r = RATES[Math.floor(rnd() * RATES.length)];
          plan = t.setRate(rv(r), sec);
          if (wasPlaying && plan) {
            assert.equal(at(t, now), before, label + ' 速さを替えた瞬間に位置は飛ばない');
            let last = before;
            for (let F = now; F < now + 3 * LS; F += 997) {
              const p = at(t, F);
              assert.ok(p >= last - 1, label + ' 位置が戻らない F=' + F + ' ' + p + ' < ' + last);
              last = p;
            }
          }
        } else { plan = null; }
        if (plan && plan.cmds) { assertCmdFrames(plan.cmds, now, label); gm.apply(plan.cmds, fadeF); }
        assert.ok(t.state !== 'playing' || t.endFrame() >= t.startFrame);
        ops++;
        if (t.state === 'playing') {
          const e = t.checkEnd((t.endFrame() - 1) / SR);
          assert.equal(e, null, label);
        }
      }
    }
  }
  assert.equal(ops, 3 * 25 * 80);
});

test('命令の中の時刻は整数フレームで、秒への変換（f / sampleRate）が往復で元のフレームに戻る', () => {
  const t = mk(LONG, { forceStretchAtUnity: true });
  for (let now = 0; now < 30000; now += 733) {
    t.state = 'stopped'; t.pos = 0;
    const plan = t.play(now / SR);
    assert.equal(Math.round(plan.whenSec * SR), now + Math.max(LS, FADE));
    assert.ok(Math.abs(plan.whenSec * SR - (now + Math.max(LS, FADE))) < 1e-6);
  }
});

// ---- 後の段が使う入口 ----
test('終わりの位置（endPos）は 1 か所。位置の頭打ち・終わりの判定・一時停止の終わり扱いが、すべてそれを見る（後で区間の繰り返しが替えられる）', () => {
  const t = mk(LONG, { forceStretchAtUnity: true });
  t.endPos = 50000; // 後の段が替える所
  t.seek(40000, 0); t.play(0);
  const S = Math.max(LS, FADE);
  assert.equal(t.endFrame(), S + 10000);
  assert.equal(at(t, S + 50000), 50000, '位置は endPos で頭打ち');
  assert.deepEqual(t.checkEnd((S + 10000) / SR).cmds.length, 2);
  const u = mk(LONG); u.endPos = 50000; u.seek(40000, 0); u.play(0);
  const p = u.pause((LEAD + 20000) / SR); // 止める時刻の位置が endPos を超える
  assert.equal(p.ended, true);
});
