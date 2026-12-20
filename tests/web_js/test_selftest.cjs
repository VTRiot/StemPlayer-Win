// app/web/selftest.js の窓なしの試験（M4-B2a）。
// 判定の式（写し取った値 → 合格／不合格／測れなかった）と、流れ（runSelfTest）を、Web Audio の模型の上で当てる。
// 実機の出口の数値は、窓つきの自己試験（ away-gate で流す）が測る。ここで確かめるのは「式が正しい値で合格し、
// ずれた値・K の違う値・途切れた値で不合格になり、測れない場面で測れなかったになる」こと。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { Loader, Mixer, rampWav, makeWav, FakeNode, FakeCtx, RAMP_SCALE, RIGHT_RATIO } = require('./support.cjs');
const ST = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'selftest.js'));

const SR = 44100;
const ALL = [1, 1, 1, 1];
const K_ALL = ST.kOf(ALL);
const MIN_RUN = Math.ceil(ST.DEFAULTS.minRunSec * SR);
const BLOCK = 128;
const up = (n) => Math.ceil(n / BLOCK) * BLOCK; // 128 の倍数へ（写し取りは 128 ずつ）

// ---- 写し取りの組み立て（式は計画 §4-2: 左 = (n+1)/2^20 × K、右 = 左/32）----
function build(parts) {
  let total = 0;
  for (const p of parts) total += p.len;
  const L = new Float32Array(total);
  const R = new Float32Array(total);
  let j = 0;
  for (const p of parts) {
    for (let i = 0; i < p.len; i++, j++) {
      if (p.zero) continue;
      const v = Math.fround((p.from + i + 1) / RAMP_SCALE * p.K);
      L[j] = v;
      R[j] = p.rightSame ? v : Math.fround(v / RIGHT_RATIO);
    }
  }
  return { L, R };
}
function toChunks(parts, opts) {
  const { L, R } = build(parts);
  const chunks = [];
  let f = 1000;
  for (let o = 0; o < L.length; o += BLOCK) {
    chunks.push({ f, n: (opts && opts.n) || 2, L: L.slice(o, o + BLOCK), R: R.slice(o, o + BLOCK) });
    f += BLOCK;
    if (opts && opts.breakAt === chunks.length) f += BLOCK;
  }
  return chunks;
}
const flatOf = (parts, opts) => ST.flatten(toChunks(parts, opts));
const ramp = (from, len, K) => ({ from, len: up(len), K: K === undefined ? K_ALL : K });
const zero = (len) => ({ zero: true, len: up(len) });
const J = { cands: ST.CANDS, rampScale: RAMP_SCALE, rightDiv: RIGHT_RATIO, minRun: MIN_RUN };

test('K の式: 7 段の K が計画 §4-2 の値と同じ（独立に書いた値と突き合わせる）', () => {
  assert.deepEqual(ST.STAGES.map(ST.kOf), [0.9375, 0.5, 0.25, 0.125, 0.0625, 0.6875, 0.9375]);
  for (let i = 0; i + 1 < ST.STAGES.length; i++) assert.notEqual(ST.kOf(ST.STAGES[i]), ST.kOf(ST.STAGES[i + 1]));
});

test('flatten: 断片をつなぐ・番号の飛びを数える・空は空', () => {
  const f = flatOf([ramp(0, 512)]);
  assert.equal(f.chunkCount, 4);
  assert.equal(f.L.length, 512);
  assert.equal(f.frameBreaks, 0);
  assert.equal(flatOf([ramp(0, 512)], { breakAt: 2 }).frameBreaks, 1);
  const e = ST.flatten([]);
  assert.equal(e.chunkCount, 0);
  assert.ok(ST.captureProblem(e));
});

test('readSegments: K と番号 n が 1 ずつ進む区間として読む（K が変わる・番号が飛ぶ所で割れる）', () => {
  const f = flatOf([zero(256), ramp(0, 512), ramp(5000, 512), ramp(5512, 256, 0.5)]);
  const r = ST.readSegments(f, ST.CANDS, RAMP_SCALE, RIGHT_RATIO);
  assert.equal(r.badR, 0);
  assert.equal(r.unexplained, 0);
  assert.deepEqual(r.segs.map((s) => [s.K, s.first, s.len]), [[0, null, 256], [K_ALL, 0, 512], [K_ALL, 5000, 512], [0.5, 5512, 256]]);
});

test('readSegments: 1 サンプルだけからは決めない（K 違いで値が同じでも、次のサンプルで見分ける）', () => {
  // K=0.9375 の n=7 の値は 8/2^20×0.9375。K=0.5 では n が整数にならないので候補から外れるが、
  // 連続した 2 つ目以降で別の K と取り違えないことを、長い区間で確かめる
  const r = ST.readSegments(flatOf([ramp(1000, 1024)]), ST.CANDS, RAMP_SCALE, RIGHT_RATIO);
  assert.equal(r.segs.length, 1);
  assert.equal(r.segs[0].K, K_ALL);
  assert.equal(r.segs[0].first, 1000);
});

// ---- S1-1・S1-4・S1-6: 無音のあと、最初に出る番号 ----
test('judgeStart: 正しい値で合格', () => {
  const res = ST.judgeStart(flatOf([zero(2560), ramp(0, 6000)]), Object.assign({ expectedN: 0, expectedK: K_ALL }, J));
  assert.equal(res.status, 'ok');
  assert.equal(res.dev, 0);
});

test('judgeStart: 1 サンプルずれた値（±1）で不合格', () => {
  for (const d of [1, -1]) {
    const first = 12345 + d;
    const res = ST.judgeStart(flatOf([zero(2560), ramp(first, 6000)]), Object.assign({ expectedN: 12345, expectedK: K_ALL }, J));
    assert.equal(res.status, 'fail', 'd=' + d);
    assert.ok(res.dev >= 1);
  }
});

test('judgeStart: K が違う値で不合格（1 本だけ鳴らす狙いなのに 4 本同時の K）', () => {
  const res = ST.judgeStart(flatOf([zero(2560), ramp(100, 6000, K_ALL)]), Object.assign({ expectedN: 100, expectedK: 0.5 }, J));
  assert.equal(res.status, 'fail');
  assert.match(res.notes.join(' '), /K/);
});

test('judgeStart: 途切れ（途中に無音）で不合格', () => {
  const res = ST.judgeStart(flatOf([zero(2560), ramp(0, 6000), zero(128), ramp(6000, 6000)]), Object.assign({ expectedN: 0, expectedK: K_ALL }, J));
  assert.equal(res.status, 'fail');
});

test('judgeStart: 番号が戻る（二重）で不合格', () => {
  const res = ST.judgeStart(flatOf([zero(2560), ramp(0, 6000), ramp(5900, 6000)]), Object.assign({ expectedN: 0, expectedK: K_ALL }, J));
  assert.equal(res.status, 'fail');
});

test('judgeStart: 左右の入れ替わり（右が左の 1/32 でない）で不合格', () => {
  const res = ST.judgeStart(flatOf([zero(2560), Object.assign(ramp(0, 6000), { rightSame: true })]), Object.assign({ expectedN: 0, expectedK: K_ALL }, J));
  assert.equal(res.status, 'fail');
  assert.match(res.notes.join(' '), /左右/);
});

test('judgeStart: 区間が短すぎる（minRun 未満）は不合格・音が出ていない（全部 0）も不合格', () => {
  assert.equal(ST.judgeStart(flatOf([zero(2560), ramp(0, 512)]), Object.assign({ expectedN: 0, expectedK: K_ALL }, J)).status, 'fail');
  assert.equal(ST.judgeStart(flatOf([zero(6000)]), Object.assign({ expectedN: 0, expectedK: K_ALL }, J)).status, 'fail');
});

test('judgeStart: シーク直後の位置が狙いと違う・再生の前の無音が短いと不合格', () => {
  const f = () => flatOf([zero(2560), ramp(1000, 6000)]);
  const base = Object.assign({ expectedN: 1000, expectedK: K_ALL }, J);
  assert.equal(ST.judgeStart(f(), Object.assign({ minLeadSilence: 2000, posAfterSeek: { actual: 1000, expected: 1000 } }, base)).status, 'ok');
  assert.equal(ST.judgeStart(f(), Object.assign({ posAfterSeek: { actual: 1001, expected: 1000 } }, base)).status, 'fail');
  assert.equal(ST.judgeStart(f(), Object.assign({ minLeadSilence: 9999 }, base)).status, 'fail');
});

test('judge*: 写し取りが空・欠け・入力が 1 チャンネルなら「測れなかった」（合格にも不合格にもしない）', () => {
  const o = Object.assign({ expectedN: 0, expectedK: K_ALL, expectedKs: [K_ALL], posA: 0, posB: 0, minTail: 1, pos: 0, state: 'stopped', lastN: 1 }, J);
  const bads = [ST.flatten([]), flatOf([ramp(0, 1024)], { breakAt: 3 }), flatOf([ramp(0, 1024)], { n: 1 })];
  for (const f of bads) {
    for (const fn of [ST.judgeStart, ST.judgeSeekPlaying, ST.judgeGains, ST.judgePause, ST.judgeEnd]) {
      const res = fn(f, o);
      assert.equal(res.status, 'unmeasured', fn.name);
      assert.equal(res.dev, null);
    }
  }
});

// ---- S1-5: 再生したままシーク ----
test('judgeSeekPlaying: 古い区間のあと隙間なく狙いの番号から始まれば合格、±1 ・隙間・K 違いは不合格', () => {
  const o = Object.assign({ expectedN: 44100, expectedK: K_ALL }, J);
  const mk = (first, gap) => flatOf([ramp(5000, 2300)].concat(gap ? [zero(128)] : [], [ramp(first, 6000)]));
  assert.equal(ST.judgeSeekPlaying(mk(44100), o).status, 'ok');
  assert.equal(ST.judgeSeekPlaying(mk(44101), o).status, 'fail');
  assert.equal(ST.judgeSeekPlaying(mk(44099), o).status, 'fail');
  assert.equal(ST.judgeSeekPlaying(mk(44100, true), o).status, 'fail');
  assert.equal(ST.judgeSeekPlaying(flatOf([ramp(5000, 2300), ramp(44100, 6000, 0.5)]), o).status, 'fail');
  assert.equal(ST.judgeSeekPlaying(flatOf([ramp(5000, 6000)]), o).status, 'fail'); // 切り替えが見えない
  assert.equal(ST.judgeSeekPlaying(flatOf([ramp(44100, 6000)]), o).status, 'fail'); // 古い区間が無い（区間が 1 個だけ）
  assert.equal(ST.judgeSeekPlaying(flatOf([ramp(5000, 2300), ramp(44100, 6000), ramp(1, 6000)]), o).status, 'fail'); // 区間が 3 個
});

// ---- S1-2: 音量 7 段 ----
test('judgeGains: 7 段で K が狙いどおり・境目で n が 1 ずつ進めば合格。1 サンプル飛ぶ・戻る・K 違い・段が足りないは不合格', () => {
  const ks = ST.STAGES.map(ST.kOf);
  const o = Object.assign({ expectedKs: ks }, J);
  const stages = (skipAt, wrongK, drop) => {
    const parts = [];
    let n = 3000;
    ks.forEach((K, i) => {
      if (drop === i) return;
      if (skipAt === i) n += 1;
      parts.push(ramp(n, 2560, wrongK === i ? 0.6875 : K));
      n += up(2560);
    });
    return flatOf(parts);
  };
  assert.equal(ST.judgeGains(stages(), o).status, 'ok');
  assert.equal(ST.judgeGains(stages(3), o).status, 'fail'); // 3 段目の頭で 1 サンプル飛ぶ
  assert.equal(ST.judgeGains(stages(-1, 1), o).status, 'fail');
  assert.equal(ST.judgeGains(stages(-1, -1, 4), o).status, 'fail');
  const back = flatOf([ramp(3000, 2560, ks[0]), ramp(5559, 2560, ks[1])]); // 1 戻る
  assert.equal(ST.judgeGains(back, Object.assign({}, o, { expectedKs: ks.slice(0, 2) })).status, 'fail');
});

// ---- S1-3: 一時停止 ----
test('judgePause: 最後に出た番号 + 1 が「今の位置」・止めている間は無音で位置が動かなければ合格', () => {
  const f = () => flatOf([ramp(10, 2560), zero(30000)]);
  const lastN = 10 + up(2560) - 1;
  const o = Object.assign({ minTail: 20000 }, J);
  assert.equal(ST.judgePause(f(), Object.assign({ posA: lastN + 1, posB: lastN + 1 }, o)).status, 'ok');
  assert.equal(ST.judgePause(f(), Object.assign({ posA: lastN + 2, posB: lastN + 2 }, o)).status, 'fail'); // 1 ずれ
  assert.equal(ST.judgePause(f(), Object.assign({ posA: lastN, posB: lastN }, o)).status, 'fail');
  assert.equal(ST.judgePause(f(), Object.assign({ posA: lastN + 1, posB: lastN + 2 }, o)).status, 'fail'); // 止めている間に動いた
  const run = up(2560) + up(30000);
  assert.equal(ST.judgePause(flatOf([ramp(10, 2560), ramp(10 + up(2560), 30000)]), Object.assign({ posA: 10 + run, posB: 10 + run }, o)).status, 'fail'); // 止まらない（位置は合っていて、止まらないことだけが違反）
  assert.equal(ST.judgePause(flatOf([ramp(10, 2560), zero(2560)]), Object.assign({ posA: lastN + 1, posB: lastN + 1 }, o)).status, 'fail'); // 無音が短い
});

// ---- S1-7: 終わりまで ----
test('judgeEnd: 最後の番号が最後のサンプル・その後は無音・位置 0・停止で合格', () => {
  const total = 882000;
  const startN = total - SR;
  const len = SR + (BLOCK - (SR % BLOCK)) % BLOCK; // 128 の倍数に切り上げると終わりを超えるので、番号を後ろ合わせにする
  const first = total - len;
  const f = (lastShift) => flatOf([zero(2560), ramp(first + lastShift, len), zero(4608)]);
  const o = Object.assign({ expectedN: first, expectedK: K_ALL, lastN: total - 1, pos: 0, state: 'stopped', minTail: 2000 }, J);
  assert.equal(ST.judgeEnd(f(0), o).status, 'ok');
  assert.equal(ST.judgeEnd(f(1), Object.assign({}, o, { expectedN: first + 1 })).status, 'fail'); // 最後が 1 つ先
  assert.equal(ST.judgeEnd(f(0), Object.assign({}, o, { pos: 5 })).status, 'fail');
  assert.equal(ST.judgeEnd(f(0), Object.assign({}, o, { state: 'paused' })).status, 'fail');
  assert.equal(ST.judgeEnd(flatOf([ramp(first, len)]), o).status, 'fail'); // 終わりの後が無音でない
  assert.ok(startN > 0);
});

// ---- まとめ ----
test('aggregate: 不合格が 1 つでもあれば不合格・無くて測れなかったがあれば測れなかった・全部 ok のときだけ合格', () => {
  const ok = { status: 'ok', dev: 0, notes: [] };
  const bad = { status: 'fail', dev: 2, notes: ['x'] };
  const un = { status: 'unmeasured', dev: null, notes: ['y'] };
  const a = ST.aggregate('S1-4', [{ label: 'a', res: ok }, { label: 'b', res: ok }]);
  assert.deepEqual([a.verdict, a.value, a.line], ['合格', 0, 0]);
  const b = ST.aggregate('S1-4', [{ label: 'a', res: ok }, { label: 'b', res: bad }, { label: 'c', res: un }]);
  assert.deepEqual([b.verdict, b.value], ['不合格', 2]);
  const c = ST.aggregate('S1-4', [{ label: 'a', res: ok }, { label: 'c', res: un }]);
  assert.deepEqual([c.verdict, c.value], ['測れなかった', null]);
  assert.equal(ST.aggregate('S1-4', []).verdict, '測れなかった');
  assert.ok(ST.aggregate('S1-4', [{ label: 'a', res: { status: 'fail', dev: 1, notes: ['x'.repeat(2000)] } }]).detail.length <= 400);
});

// ---- 写し取りの部品の本体（AudioWorklet の中で動く文）----
test('CAPTURE_SOURCE: arm の間だけ 128 ずつ写し取り、disarm で返して空にする。出力は触らない', () => {
  let registered = null;
  let currentFrame = 0;
  globalThis.currentFrame = 0;
  class AudioWorkletProcessor { constructor() { this.port = { onmessage: null, sent: [], postMessage(m) { this.sent.push(m); } }; } }
  const run = new Function('AudioWorkletProcessor', 'registerProcessor', ST.CAPTURE_SOURCE);
  run(AudioWorkletProcessor, (name, cls) => { registered = { name, cls }; });
  assert.equal(registered.name, ST.CAPTURE_PROCESSOR_NAME);
  const p = new registered.cls();
  const blk = (v) => [[new Float32Array(BLOCK).fill(v), new Float32Array(BLOCK).fill(v / 32)]];
  globalThis.currentFrame = 128; p.process(blk(1)); // まだ構えていない
  p.port.onmessage({ data: 'arm' });
  globalThis.currentFrame = 256; assert.equal(p.process(blk(2)), true);
  globalThis.currentFrame = 384; p.process(blk(3));
  p.port.onmessage({ data: 'disarm' });
  const sent = p.port.sent[0].chunks;
  assert.deepEqual(sent.map((c) => [c.f, c.n, c.L[0], c.R[0]]), [[256, 2, 2, 2 / 32], [384, 2, 3, 3 / 32]]);
  globalThis.currentFrame = 512; p.process(blk(4));
  p.port.onmessage({ data: 'arm' }); p.port.onmessage({ data: 'disarm' });
  assert.deepEqual(p.port.sent[1].chunks, []);
  delete globalThis.currentFrame;
  void currentFrame;
});

// ---- 流れ: 模型の上で全体を回す ----
const FRAMES = 441001;
function fakeFetchFactory(frames, failPart) {
  const store = new Map();
  Loader.PARTS.forEach((name, p) => store.set('stems/1/' + name + '.wav', rampWav(p, frames, SR)));
  return async (url) => {
    const key = url.replace(/^.*selftest\/syn\//, '');
    if (key === 'stems/1/meta.json') return { status: 200, ok: true, json: async () => ({ samples: frames }) };
    if (failPart && key === 'stems/1/' + failPart + '.wav') return { status: 404, ok: false };
    const wav = store.get(key);
    if (!wav) return { status: 404, ok: false };
    return { status: 200, ok: true, arrayBuffer: async () => wav };
  };
}

// ---- S2 の素材の模型: 指定の曲の 4 本（小さい）・元の曲の区間（mix_cut）・Python が渡す抜き取り ----
const REAL_FRAMES = 20000;
const CUT_START = 5000;
const CUT_FRAMES = 4410;
const PICKS = [0, 1, 4999, 5000, 12345, REAL_FRAMES - 1];
// 隣り合うサンプルの差が大きい（実際の曲と同じく、1 サンプルのずれが見える）ように、決まった乱数を混ぜる
const hash = (n, p, c) => (Math.imul(n * 4 + p * 2 + c + 1, 2654435761) >>> 0) / 4294967296 - 0.5;
const songVal = (p, n, c) => Math.fround(0.1 * hash(n, p, c) + 0.02 * Math.sin(0.003 * n * (p + 1) + c + p));
function songSum(n, c) { let s = 0; for (let p = 0; p < 4; p++) s += songVal(p, n, c); return Math.fround(s); }
// opts: { mixShift(元の曲の側のずらし), mixScale, noMix, realFail(パート名), meta?, corruptPick(1 点の値を変える) }
function songInfo(opts) {
  const o = opts || {};
  const real = {};
  Loader.PARTS.forEach((name, p) => {
    real[name] = { frames: REAL_FRAMES, bytes: 0, subtype: 'FLOAT',
                   samples: PICKS.map((i) => ({ i, l: songVal(p, i, 0), r: songVal(p, i, 1) })) };
  });
  if (o.corruptPick) real.bass.samples[2].l = real.bass.samples[2].l + 0.001;
  if (o.realError) real.other = { error: 'ファイルが読めない' };
  return { mix_cut: 'selftest/mix_cut.wav', cut_start: CUT_START, cut_frames: CUT_FRAMES, real };
}
function fullFetch(opts) {
  const o = opts || {};
  const syn = fakeFetchFactory(FRAMES);
  const wavs = new Map();
  Loader.PARTS.forEach((name, p) => wavs.set('stems/1/' + name + '.wav', makeWav({ frames: REAL_FRAMES, sampleRate: SR, gen: (n, c) => songVal(p, n, c) })));
  const shift = o.mixShift || 0;
  const scale = o.mixScale || 1;
  const mix = makeWav({ frames: CUT_FRAMES, sampleRate: SR, gen: (n, c) => Math.fround(songSum(CUT_START + n + shift, c) * scale) });
  return async (url) => {
    if (/selftest\/syn\//.test(url)) return syn(url);
    if (/selftest\/mix_cut\.wav$/.test(url)) return o.noMix ? { status: 404, ok: false } : { status: 200, ok: true, arrayBuffer: async () => mix };
    const key = url.replace(/^.*selftest\/real\//, '');
    if (key === 'stems/1/meta.json') return { status: 200, ok: true, json: async () => ({ samples: REAL_FRAMES }) };
    if (o.realFail && key === 'stems/1/' + o.realFail + '.wav') return { status: 404, ok: false };
    const w = wavs.get(key);
    return w ? { status: 200, ok: true, arrayBuffer: async () => w } : { status: 404, ok: false };
  };
}

function makeEnv(over) {
  const o = over || {};
  const ctxHolder = {};
  const info = Object.assign({ job: 1, items: ST.ITEM_IDS, bases: { real: 'selftest/real/', syn: 'selftest/syn/' }, syn_frames: FRAMES,
                 ramp_scale: RAMP_SCALE, right_div: RIGHT_RATIO, report: 'api/selftest_report' }, songInfo(o.song), o.infoPatch || {});
  const env = {
    Loader, Mixer: o.Mixer || Mixer, info, base: '/tok/', fetchFn: o.fetchFn || fullFetch(o.song),
    makeBuffer: Loader.TOTAL_CHANNELS && ((frames, rate) => new (require('./support.cjs').FakeBuffer)(frames, rate, Loader.TOTAL_CHANNELS)),
    createContext: (rate) => { const c = new FakeCtx(rate); if (o.ctxState) { c.state = o.ctxState; c.resume = () => Promise.resolve(); } ctxHolder.ctx = c; return c; },
    createCapture: async (ctx) => {
      if (o.captureFails) throw new Error('addModule が失敗');
      let start = 0;
      return {
        node: new FakeNode('capture'),
        arm: () => { start = ctx.frame; },
        disarm: () => {
          const chunks = [];
          for (let f = start; f + BLOCK <= ctx.frame; f += BLOCK) {
            chunks.push({ f, n: 2, L: Float32Array.from(ctx.out.L.slice(f, f + BLOCK)), R: Float32Array.from(ctx.out.R.slice(f, f + BLOCK)) });
          }
          return Promise.resolve(o.emptyCapture ? [] : chunks);
        },
      };
    },
    sleep: o.sleep || ((ms) => { ctxHolder.ctx.advanceSec(ms / 1000); return Promise.resolve(); }),
    now: () => Date.now(),
    setTimer: (fn, ms) => setTimeout(fn, ms),
    clearTimer: (h) => clearTimeout(h),
    cfg: Object.assign({ seekPlayTargets: [12345, 44100, 100003], seekPausedTargets: [1, 100003, 300000] }, o.cfg || {}),
  };
  return { env, ctxHolder };
}

const byId = (r) => Object.fromEntries(r.items.map((i) => [i.id, i]));

test('runSelfTest（模型）: 正しい部品・正しい素材なら 10 項目すべて合格。合格には値と線がある。読み込み時間が info に入る', async () => {
  const { env } = makeEnv();
  const r = await ST.runSelfTest(env);
  assert.deepEqual(r.items.map((i) => i.id), ST.ITEM_IDS);
  const m = byId(r);
  for (const id of ST.ITEM_IDS) assert.equal(m[id].verdict, '合格', id + ' ' + m[id].detail);
  for (const i of r.items) if (i.verdict === '合格') { assert.notEqual(i.value, null); assert.notEqual(i.line, null); }
  assert.equal(m['S2-1'].value, 0);
  assert.ok(m['S2-2'].value <= ST.DEFAULTS.s2Tolerance && m['S2-2'].line === ST.DEFAULTS.s2Tolerance, 'S2-2 ' + m['S2-2'].detail);
  assert.ok(m['S2-3'].value > ST.DEFAULTS.s2ShiftFloor && m['S2-3'].line === ST.DEFAULTS.s2ShiftFloor, 'S2-3 ' + m['S2-3'].detail);
  assert.equal(typeof r.info.syn_load_ms, 'number');
  assert.equal(typeof r.info.real_load_ms, 'number');
  assert.equal(JSON.stringify(r).includes('NaN'), false);
});

test('runSelfTest（模型）: S2 の入力の違いごとの判定（足し戻しが合わない・元の曲が 1 サンプルずれ・抜き取りが違う・素材が欠ける）', async () => {
  const run = async (over) => byId(await ST.runSelfTest(makeEnv(over).env));
  // 元の曲の側が 1 サンプルずれている: 位置が合わないので S2-2 は不合格
  let m = await run({ song: { mixShift: 1 } });
  assert.equal(m['S2-2'].verdict, '不合格', m['S2-2'].detail);
  assert.equal(m['S2-1'].verdict, '合格');
  // S2-3 は前後 2 通りのずらしの両方で差が出ることを求める。出口と元の曲が 1 ずれていると、片方向のずらしで一致してしまうので不合格（S2-2 も落ちている）
  assert.equal(m['S2-3'].verdict, '不合格', m['S2-3'].detail);
  // 足し戻しが合わない（元の曲が 1% 大きい）
  m = await run({ song: { mixScale: 1.01 } });
  assert.equal(m['S2-2'].verdict, '不合格');
  assert.ok(m['S2-2'].value > ST.DEFAULTS.s2Tolerance);
  // 読み込んだ値が Python の抜き取りと違う
  m = await run({ song: { corruptPick: true } });
  assert.equal(m['S2-1'].verdict, '不合格');
  assert.equal(m['S2-1'].value, 1);
  assert.equal(m['S2-2'].verdict, '合格');
  // 抜き取りが作れなかった
  m = await run({ song: { realError: true } });
  assert.equal(m['S2-1'].verdict, '測れなかった');
  assert.match(m['S2-1'].detail, /抜き取り/);
  // 元の曲が無い（404）
  m = await run({ song: { noMix: true } });
  assert.equal(m['S2-1'].verdict, '合格');
  for (const id of ['S2-2', 'S2-3']) { assert.equal(m[id].verdict, '測れなかった', id); assert.equal(m[id].value, null); assert.match(m[id].detail, /mix_cut/); }
  // 4 本の 1 本が 404: S2 の 3 項目とも測れなかった。S1 は影響を受けない
  const r = await ST.runSelfTest(makeEnv({ song: { realFail: 'bass' } }).env);
  m = byId(r);
  for (const id of ST.ITEM_IDS.slice(7)) { assert.equal(m[id].verdict, '測れなかった', id); assert.match(m[id].detail, /読み込み/); }
  for (const id of ST.ITEM_IDS.slice(0, 7)) assert.equal(m[id].verdict, '合格', id);
  assert.equal(typeof r.info.real_load_error, 'string');
  assert.equal(r.info.real_load_ms, undefined);
  // info に比べる区間が無い
  m = await run({ infoPatch: { cut_frames: 0 } });
  for (const id of ['S2-2', 'S2-3']) assert.equal(m[id].verdict, '測れなかった', id);
  // 再生の始まりが 1 サンプル遅れる部品: S2-2 が不合格
  class LateMixer extends Mixer {
    _startSource(whenSec, offsetFrame) { super._startSource(whenSec, offsetFrame + 1); }
  }
  m = await run({ Mixer: LateMixer });
  assert.equal(m['S2-2'].verdict, '不合格', m['S2-2'].detail);
});

test('runSelfTest（模型）: S2 の途中で時間切れになると、その項目と残りが「測れなかった」になり、合格に化けない', async () => {
  let holder;
  const marginSec = 0.9; // S2-2 の待ちだけ 1000 ms になる（比べる区間 0.1 秒 + 0.9 秒）。S1 の待ちには無い長さ
  const made = makeEnv({ cfg: { itemTimeoutSec: 0.05, s2MarginSec: marginSec }, sleep: (ms) => {
    if (Math.round(ms) === 1000) return new Promise(() => {});
    holder.ctx.advanceSec(ms / 1000); return Promise.resolve();
  } });
  holder = made.ctxHolder;
  const m = byId(await ST.runSelfTest(made.env));
  assert.equal(m['S2-1'].verdict, '合格');
  assert.equal(m['S2-2'].verdict, '測れなかった');
  assert.match(m['S2-2'].detail, /時間切れ/);
  assert.equal(m['S2-3'].verdict, '測れなかった');
  assert.match(m['S2-3'].detail, /時間切れ/);
});

// ---- S2 の判定（純粋な関数）----
function lcg(seed) { let s = seed >>> 0; return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return (s / 4294967296) - 0.5; }; }
function makeRef(n, seed) {
  const r = lcg(seed || 7);
  const samples = new Float32Array(n * 2);
  for (let i = 0; i < samples.length; i++) { let v = r(); if (v === 0) v = 0.25; samples[i] = v; }
  return { frames: n, sampleRate: SR, samples };
}
// ref の前に lead の無音、後ろに tail の無音を付けた出口。mod(L, R) で値を替えられる
function makeOut(ref, lead, tail, mod) {
  const total = lead + ref.frames + tail;
  const L = new Float32Array(total);
  const R = new Float32Array(total);
  for (let i = 0; i < ref.frames; i++) { L[lead + i] = ref.samples[2 * i]; R[lead + i] = ref.samples[2 * i + 1]; }
  if (mod) mod(L, R, lead);
  return { L, R, firstFrame: 0, frameBreaks: 0, chunkCount: total / 128, minInputChannels: 2 };
}
const O = { tol: ST.DEFAULTS.s2Tolerance, floor: ST.DEFAULTS.s2ShiftFloor, posAfterSeek: 100, expectedPos: 100 };
const judge2 = (flat, ref, o) => { const m = ST.measureCut(flat, ref); return [ST.judgeS22(m, Object.assign({}, O, o)), ST.judgeS23(m, O)]; };

test('S2 判定: 出口が元の曲と一致なら S2-2・S2-3 とも合格（値は 0 の差と、ずらしたときの大きい差）', () => {
  const ref = makeRef(2000);
  const [a, b] = judge2(makeOut(ref, 300, 400), ref);
  assert.equal(a.verdict, '合格'); assert.equal(a.value, 0); assert.equal(a.line, O.tol);
  assert.equal(b.verdict, '合格'); assert.ok(b.value > O.floor); assert.equal(b.line, O.floor);
});

test('S2-2 判定: 許容ちょうどは合格・わずかに超えると不合格（線は設定の値）', () => {
  const ref = makeRef(2000);
  const tol = 0.0001; // float32 で表せる大きさの線で、境目を試す
  const at = (d) => judge2(makeOut(ref, 300, 400, (L, R, lead) => { L[lead + 1000] = Math.fround(ref.samples[2000] + d); }), ref, { tol })[0];
  const pass = at(tol * 0.5);
  assert.equal(pass.verdict, '合格');
  assert.ok(pass.value > 0 && pass.value <= tol);
  const fail = at(tol * 2);
  assert.equal(fail.verdict, '不合格');
  assert.ok(fail.value > tol);
  // 右チャンネルだけの差も見る
  const r2 = judge2(makeOut(ref, 300, 400, (L, R, lead) => { R[lead + 500] = Math.fround(R[lead + 500] + tol * 2); }), ref, { tol })[0];
  assert.equal(r2.verdict, '不合格');
});

test('S2-2 判定: 出口が 1 サンプルずれていると不合格（頭の位置を合わせても、中身が 1 つずれる）', () => {
  const ref = makeRef(2000);
  const shifted = { frames: ref.frames, sampleRate: SR, samples: ref.samples.slice(2) }; // 出口が元の曲の 1 サンプル先から始まる形
  const flat = makeOut(shifted, 300, 400);
  const [a] = judge2(flat, ref);
  assert.equal(a.verdict, '不合格');
  assert.ok(a.value > O.floor);
});

test('S2-3 判定: ずれが見分けられない素材（一定の値）は、S2-2 が合格でも S2-3 は不合格', () => {
  const n = 2000;
  const samples = new Float32Array(n * 2).fill(0.25);
  const ref = { frames: n, sampleRate: SR, samples };
  const [a, b] = judge2(makeOut(ref, 300, 400), ref);
  assert.equal(a.verdict, '合格');
  assert.equal(b.verdict, '不合格');
  assert.equal(b.value, 0);
  assert.match(b.detail, /見分けられない/);
});

test('S2 判定: 測れない・不合格の入力は合格にならない（無音の出口・元の曲が無音・写し取りが足りない・空・NaN・位置のずれ）', () => {
  const ref = makeRef(2000);
  // 出口がすべて 0
  let [a, b] = judge2(makeOut(ref, 300, 400, (L, R) => { L.fill(0); R.fill(0); }), ref);
  assert.equal(a.verdict, '不合格'); assert.equal(b.verdict, '不合格');
  // 元の曲の比べる区間がすべて 0
  const zero = { frames: 2000, sampleRate: SR, samples: new Float32Array(4000) };
  [a, b] = judge2(makeOut(ref, 300, 400), zero);
  assert.equal(a.verdict, '測れなかった'); assert.equal(b.verdict, '測れなかった'); assert.equal(a.value, null);
  // 写し取りが短い（区間の終わりまで届かない）
  [a, b] = judge2(makeOut(ref, 300, -500), ref);
  assert.equal(a.verdict, '測れなかった'); assert.equal(b.verdict, '測れなかった'); assert.match(a.detail, /足りない/);
  // 写し取りが空・欠け・1 チャンネル
  const empty = { L: new Float32Array(0), R: new Float32Array(0), chunkCount: 0, frameBreaks: 0, minInputChannels: 0 };
  [a, b] = judge2(empty, ref);
  assert.equal(a.verdict, '測れなかった'); assert.equal(b.verdict, '測れなかった');
  [a] = judge2(Object.assign(makeOut(ref, 300, 400), { frameBreaks: 2 }), ref);
  assert.equal(a.verdict, '測れなかった');
  [a] = judge2(Object.assign(makeOut(ref, 300, 400), { minInputChannels: 1 }), ref);
  assert.equal(a.verdict, '測れなかった');
  // 元の曲が空
  [a, b] = judge2(makeOut(ref, 300, 400), { frames: 0, sampleRate: SR, samples: new Float32Array(0) });
  assert.equal(a.verdict, '測れなかった');
  // NaN が混じる: 不合格で、値は JSON にできる有限の数
  [a, b] = judge2(makeOut(ref, 300, 400, (L, R, lead) => { L[lead + 700] = NaN; }), ref);
  assert.equal(a.verdict, '不合格');
  assert.ok(Number.isFinite(a.value));
  assert.equal(b.verdict, '不合格');
  assert.equal(JSON.stringify([a, b]).includes('null'), false);
  // 出口の頭が欠けた（最初の音が、元の曲の最初の音より早い）
  const refLate = { frames: 2000, sampleRate: SR, samples: ref.samples.slice() };
  refLate.samples.fill(0, 0, 4); // 元の曲の最初の音は 3 つ目のフレームから
  [a, b] = judge2(makeOut(ref, 0, 400), refLate); // 出口は 0 番目から音がある
  assert.equal(a.verdict, '不合格');
  assert.match(a.detail, /頭が欠けた/);
  assert.equal(b.verdict, '不合格');
  // 「今の位置」が狙いと違う
  [a] = judge2(makeOut(ref, 300, 400), ref, { posAfterSeek: 101 });
  assert.equal(a.verdict, '不合格');
  assert.match(a.detail, /今の位置/);
});

test('S2-1 判定: 全部一致で合格・1 点違えば不合格・長さが違えば不合格・抜き取りが欠ける・空・曲の外は測れなかった／不合格', () => {
  const frames = 100;
  const buf = new (require('./support.cjs').FakeBuffer)(frames, SR, 8);
  const parts = ST.PARTS;
  for (let c = 0; c < 8; c++) for (let i = 0; i < frames; i++) buf.data[c][i] = Math.fround((c + 1) * 0.001 + i * 0.0001);
  const loaded = { buffer: buf, frames, sampleRate: SR };
  const mk = (over) => {
    const real = {};
    parts.forEach((n, p) => { real[n] = { frames, samples: [0, 7, 99].map((i) => ({ i, l: buf.data[2 * p][i], r: buf.data[2 * p + 1][i] })) }; });
    return Object.assign(real, over || {});
  };
  let r = ST.judgeSamples(loaded, mk(), parts);
  assert.equal(r.res.status, 'ok'); assert.equal(r.checked, 12);
  const bad = mk(); bad.drums.samples[1] = Object.assign({}, bad.drums.samples[1], { r: bad.drums.samples[1].r + 1e-7 });
  r = ST.judgeSamples(loaded, bad, parts);
  assert.equal(r.res.status, 'fail'); assert.equal(r.res.dev, 1);
  r = ST.judgeSamples(loaded, mk({ bass: { frames: frames + 1, samples: mk().bass.samples } }), parts);
  assert.equal(r.res.status, 'fail');
  r = ST.judgeSamples(loaded, mk({ other: { frames, samples: [] } }), parts);
  assert.equal(r.res.status, 'unmeasured');
  const miss = mk(); delete miss.vocals;
  assert.equal(ST.judgeSamples(loaded, miss, parts).res.status, 'unmeasured');
  assert.equal(ST.judgeSamples(loaded, undefined, parts).res.status, 'unmeasured');
  r = ST.judgeSamples(loaded, mk({ other: { frames, samples: [{ i: 100, l: 0, r: 0 }] } }), parts);
  assert.equal(r.res.status, 'fail');
});

test('runSelfTest（模型）: 再生の開始が 1 サンプル遅れる部品なら、S1-1・S1-4・S1-5・S1-6・S1-7 が不合格になる（式が検出する）', async () => {
  class LateMixer extends Mixer {
    _startSource(whenSec, offsetFrame) { super._startSource(whenSec, offsetFrame + 1); }
  }
  const { env } = makeEnv({ Mixer: LateMixer });
  const m = byId(await ST.runSelfTest(env));
  for (const id of ['S1-1', 'S1-4', 'S1-5', 'S1-6', 'S1-7']) assert.equal(m[id].verdict, '不合格', id + ' ' + m[id].detail);
});

test('runSelfTest（模型）: 1 本だけ左右が逆に出る部品を、単独の場合が見つける（4 本足した値では見逃す形）', async () => {
  // パート 1（drums）のゲインを GainNode の値でなく別の K で出す部品: setGain(1) が半分の値しか効かない
  class HalfDrums extends Mixer {
    setGain(part, v) { super.setGain(part, (part === 1 || part === 'drums') ? v / 2 : v); }
  }
  const { env } = makeEnv({ Mixer: HalfDrums });
  const m = byId(await ST.runSelfTest(env));
  assert.equal(m['S1-2'].verdict, '不合格');
  assert.equal(m['S1-4'].verdict, '不合格');
});

test('runSelfTest（模型）: 読み込みの失敗（1 本が 404）は全項目「測れなかった」', async () => {
  const { env } = makeEnv({ fetchFn: fakeFetchFactory(FRAMES, 'bass') });
  const r = await ST.runSelfTest(env);
  assert.equal(r.items.length, 10);
  for (const i of r.items) { assert.equal(i.verdict, '測れなかった'); assert.match(i.detail, /読み込み/); }
});

test('runSelfTest（模型）: 写し取りの部品が作れない・文脈が動かない・写し取りが空は、測れなかった（合格にしない）', async () => {
  for (const [over, re] of [[{ captureFails: true }, /準備に失敗/], [{ ctxState: 'suspended', cfg: { ctxResumeWaitSec: 0.001 } }, /動き出さなかった/]]) {
    const r = await ST.runSelfTest(makeEnv(over).env);
    for (const i of r.items) { assert.equal(i.verdict, '測れなかった'); assert.match(i.detail, re); }
  }
  const r = await ST.runSelfTest(makeEnv({ emptyCapture: true }).env);
  const m = byId(r);
  for (const id of ST.ITEM_IDS.slice(0, 7)) assert.equal(m[id].verdict, '測れなかった', id);
  for (const id of ['S2-2', 'S2-3']) assert.equal(m[id].verdict, '測れなかった', id);
  // S2-1 は写し取りを使わない（読み込んだ数値の照合）ので、写し取りが空でも合否が出る。それ以外に合格は無い
  assert.deepEqual(r.items.filter((i) => i.verdict === '合格').map((i) => i.id), ['S2-1']);
});

test('runSelfTest（模型）: 時間切れ（待ちが終わらない）は「測れなかった」で、残りも止まる', async () => {
  let calls = 0;
  let holder;
  const made = makeEnv({ cfg: { itemTimeoutSec: 0.05 }, sleep: (ms) => { calls++; if (calls > 3) return new Promise(() => {}); holder.ctx.advanceSec(ms / 1000); return Promise.resolve(); } });
  holder = made.ctxHolder;
  const r = await ST.runSelfTest(made.env);
  assert.equal(r.items.length, 10);
  assert.equal(r.items.some((i) => i.verdict === '合格' && i.id !== 'S1-1'), false);
  const t = byId(r);
  assert.match(t['S1-2'].detail, /時間切れ/);
  assert.equal(t['S1-3'].verdict, '測れなかった');
  assert.match(t['S1-3'].detail, /時間切れ/);
});

test('runSelfTest（模型）: 時間切れで止めた項目は、返した後に待ちが明けても、ミキサーを触らない（送った後は何も鳴らさない）', async () => {
  const pending = [];
  let calls = 0;
  let holder;
  let afterReturn = false;
  let touchedAfter = 0;
  class Spy extends Mixer {
    play() { if (afterReturn) touchedAfter++; return super.play(); }
    pause() { if (afterReturn) touchedAfter++; return super.pause(); }
    seek(f) { if (afterReturn) touchedAfter++; return super.seek(f); }
    setGain(p, v) { if (afterReturn) touchedAfter++; return super.setGain(p, v); }
  }
  const made = makeEnv({ Mixer: Spy, cfg: { itemTimeoutSec: 0.05 }, sleep: (ms) => {
    calls++;
    if (calls > 3) return new Promise((resolve) => pending.push(resolve));
    holder.ctx.advanceSec(ms / 1000); return Promise.resolve();
  } });
  holder = made.ctxHolder;
  await ST.runSelfTest(made.env);
  afterReturn = true;
  assert.ok(pending.length > 0, '待ちが止まっていない（試験の前提が崩れた）');
  for (const r of pending) r();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(touchedAfter, 0);
});

test('runSelfTest（模型）: 終わりの知らせが来ない部品は S1-7 を「測れなかった」にする', async () => {
  class NeverEnds extends Mixer {
    constructor(ctx, opts) { super(ctx, Object.assign({}, opts, { onStateChange: (s, r) => { if (r !== 'ended' && opts.onStateChange) opts.onStateChange(s, r); } })); }
  }
  const { env } = makeEnv({ Mixer: NeverEnds });
  const m = byId(await ST.runSelfTest(env));
  assert.equal(m['S1-7'].verdict, '測れなかった');
  assert.match(m['S1-7'].detail, /終わりの知らせ/);
  assert.equal(m['S1-6'].verdict, '合格');
});

test('runSelfTest（模型）: 送る形は Python の受け口の決まりどおり（番号・語・value・line。合格は null なし）', async () => {
  const r = await ST.runSelfTest(makeEnv().env);
  const body = JSON.parse(JSON.stringify(r));
  assert.equal(new Set(body.items.map((i) => i.id)).size, 10);
  for (const i of body.items) {
    assert.ok(['合格', '不合格', '測れなかった'].includes(i.verdict));
    if (i.verdict === '合格') assert.ok(i.value !== null && i.line !== null);
    assert.ok(JSON.stringify(i).length < 1000);
  }
  assert.ok(JSON.stringify(body).length < 65536);
});

test('pageBase: ページの URL から合言葉までを取る', () => {
  assert.equal(ST.pageBase('/abcDEF123/app/selftest.html'), '/abcDEF123/');
  assert.equal(ST.pageBase('/'), '/');
});

// ---- M4-B2c: 欠けの記録（判定は変えない。info.capture_breaks に中身を残す）----
test('欠けの記録: flatten が先頭から 8 個まで {index, prev_f, f, delta} を返す。判定の数（frameBreaks）は全数のまま', () => {
  const none = flatOf([ramp(0, 512)]);
  assert.deepEqual(none.breaks, []);
  const one = flatOf([ramp(0, 512)], { breakAt: 2 });
  assert.equal(one.frameBreaks, 1);
  assert.deepEqual(one.breaks, [{ index: 2, prev_f: 1000 + BLOCK, f: 1000 + 3 * BLOCK, delta: 2 * BLOCK }]);
  const chunks = toChunks([ramp(0, 128 * 12)]);
  chunks.forEach((c, i) => { c.f = 5000 + i * 2 * BLOCK; c.p = 100 + i; }); // 毎回飛ぶ（11 回）
  const many = ST.flatten(chunks);
  assert.equal(many.frameBreaks, 11);
  assert.equal(many.breaks.length, 8);
  assert.deepEqual(many.breaks[0], { index: 1, prev_f: 5000, f: 5000 + 2 * BLOCK, delta: 2 * BLOCK, prev_p: 100, p: 101 });
  assert.equal(many.firstP, 100);
  assert.equal(many.firstFrame, 5000);
});

test('欠けの記録: CAPTURE_SOURCE は断片に process の通し番号 p を付ける（構えていない間も数える）', () => {
  let registered = null;
  globalThis.currentFrame = 0;
  class AudioWorkletProcessor { constructor() { this.port = { onmessage: null, sent: [], postMessage(m) { this.sent.push(m); } }; } }
  new Function('AudioWorkletProcessor', 'registerProcessor', ST.CAPTURE_SOURCE)(AudioWorkletProcessor, (n, c) => { registered = c; });
  const p = new registered();
  const blk = [[new Float32Array(BLOCK), new Float32Array(BLOCK)]];
  p.process(blk); p.process(blk);
  p.port.onmessage({ data: 'arm' });
  p.process(blk); p.process(blk);
  p.port.onmessage({ data: 'disarm' });
  assert.deepEqual(p.port.sent[0].chunks.map((c) => c.p), [2, 3]);
  delete globalThis.currentFrame;
});

// 写し取りの 2 番目の断片を落とす（番号が飛ぶ）部品の模型
function breakingEnv(over) {
  const made = makeEnv(over);
  const orig = made.env.createCapture;
  made.env.createCapture = async (ctx) => {
    const cap = await orig(ctx);
    const dis = cap.disarm;
    cap.disarm = async () => { const ch = await dis(); if (ch.length > 2) ch.splice(1, 1); return ch; };
    return cap;
  };
  return made;
}

test('欠けの記録: 欠けが無ければ info.capture_breaks は空の配列。欠けがあっても判定は従来どおり（測れなかった）', async () => {
  const r = await ST.runSelfTest(makeEnv().env);
  assert.deepEqual(r.info.capture_breaks, []);
  assert.equal(r.info.capture_breaks_dropped, undefined);
  const b = await ST.runSelfTest(breakingEnv().env);
  assert.equal(byId(b)['S1-1'].verdict, '測れなかった');
  assert.match(byId(b)['S1-1'].detail, /欠け/);
});

test('欠けの記録: 欠けのあった写し取りごとに 項目・測定の名前・断片の数・先頭の f・欠けの中身 が入る。JSON にできる', async () => {
  const r = await ST.runSelfTest(breakingEnv().env);
  const cb = r.info.capture_breaks;
  assert.ok(cb.length > 0);
  const s11 = cb.find((e) => e.item === 'S1-1');
  assert.equal(s11.name, '停止から再生');
  assert.ok(s11.chunks > 2);
  assert.equal(typeof s11.first_f, 'number');
  assert.equal(s11.break_count, 1);
  assert.equal(s11.breaks.length, 1);
  const b0 = s11.breaks[0];
  assert.equal(b0.index, 1);
  assert.equal(b0.f, b0.prev_f + b0.delta);
  assert.equal(b0.delta, 2 * BLOCK); // 正しい値は 128、1 つ落ちたので 256
  const s15 = cb.filter((e) => e.item === 'S1-5').map((e) => e.name);
  assert.ok(s15.includes('bass単独→12345'), s15.join(','));
  assert.equal(JSON.stringify(r).includes('NaN'), false);
});

test('欠けの記録: capture_breaks は 40 件まで。超えた分は capture_breaks_dropped に数だけ', async () => {
  const r = await ST.runSelfTest(breakingEnv({ cfg: { seekPlayTargets: [12345, 44100, 100003, 200000] } }).env);
  assert.equal(r.info.capture_breaks.length, 40);
  assert.ok(r.info.capture_breaks_dropped >= 1, String(r.info.capture_breaks_dropped));
});

// ---- M4-B2d: 印の重なり（f が 1 回だけ古いまま）は欠けに数えず、位置を直して測定を続ける ----
// 実機の記録（S1-5 vocals単独→12345、110 断片）: index 18 で f が前と同じ（幅 0）、index 19 で +256。p は 1 ずつ
function realRecordChunks(mutate) {
  const chunks = toChunks([ramp(0, 128 * 24)]);
  chunks.forEach((c, i) => {
    c.f = i <= 17 ? 265600 + 128 * i : 268032 + 128 * (i - 19);
    if (i === 18) c.f = 267776;
    c.p = 2075 + i;
  });
  if (mutate) mutate(chunks);
  return chunks;
}

test('印の重なり: 実機の記録（f が 1 回古い・p は 1 ずつ）は欠けに数えず、音は順番どおり並ぶ', () => {
  const chunks = realRecordChunks();
  assert.equal(chunks[17].f, 267776);
  assert.equal(chunks[18].f, 267776);
  assert.equal(chunks[19].f, 268032);
  const flat = ST.flatten(chunks);
  assert.equal(flat.frameBreaks, 0);
  assert.deepEqual(flat.breaks, []);
  assert.deepEqual(flat.stampRepeats, [{ index: 18, f: 267776, p: 2093, run: 1 }]);
  assert.equal(ST.captureProblem(flat), null);
  const want = build([ramp(0, 128 * 24)]);
  assert.deepEqual(Array.from(flat.L), Array.from(want.L));
  assert.deepEqual(Array.from(flat.R), Array.from(want.R));
});

test('印の重なり: 認めない形は今までどおり欠け（p の飛び・p 無し・+256 の単独・最後の幅 0・幅 0 のあとが +256 でない・ほかの幅）', () => {
  const cases = {
    'p が飛ぶ': (ch) => { for (let i = 18; i < ch.length; i++) ch[i].p += 1; },
    'p が c+1 で飛ぶ': (ch) => { for (let i = 19; i < ch.length; i++) ch[i].p += 1; },
    'p が無い（古い形）': (ch) => { ch.forEach((c) => { delete c.p; }); },
    'p が c-1 に無い': (ch) => { delete ch[17].p; },
    '+256 だけが単独': (ch) => { ch.forEach((c, i) => { c.f = 265600 + 128 * i + (i >= 18 ? 128 : 0); }); },
    '幅 0 が最後の断片': (ch) => { ch.length = 19; },
    '幅 0 のあとが +256 でない': (ch) => { for (let i = 19; i < ch.length; i++) ch[i].f -= 128; },
    'ほかの幅（+384）': (ch) => { ch[18].f = ch[17].f + 384; for (let i = 19; i < ch.length; i++) ch[i].f = ch[18].f + 128 * (i - 18); },
  };
  for (const [name, mutate] of Object.entries(cases)) {
    const flat = ST.flatten(realRecordChunks(mutate));
    assert.ok(flat.frameBreaks > 0, name + ': 欠けに数えられていない');
    assert.deepEqual(flat.stampRepeats, [], name + ': 重なりと認めてしまった');
    assert.match(ST.captureProblem(flat), /欠け/, name);
  }
});

// 2 番目の断片の f を 1 つ前と同じにする（幅 0・次は +256 になる）部品の模型。p は 1 ずつ振る
function repeatingEnv(over) {
  const made = makeEnv(over);
  const orig = made.env.createCapture;
  made.env.createCapture = async (ctx) => {
    const cap = await orig(ctx);
    const dis = cap.disarm;
    cap.disarm = async () => {
      const ch = await dis();
      ch.forEach((c, i) => { c.p = 500 + i; });
      if (ch.length > 3) ch[2].f = ch[1].f;
      return ch;
    };
    return cap;
  };
  return made;
}

test('印の重なり: info.capture_stamp_repeats に {item, name, index, f, p} が入り、欠けの記録は空のまま。判定は合格のまま', async () => {
  const r = await ST.runSelfTest(repeatingEnv().env);
  assert.deepEqual(r.info.capture_breaks, []);
  const rep = r.info.capture_stamp_repeats;
  assert.ok(rep.length > 0);
  const s11 = rep.find((e) => e.item === 'S1-1');
  assert.equal(s11.name, '停止から再生');
  assert.equal(s11.index, 2);
  assert.equal(typeof s11.f, 'number');
  assert.equal(s11.p, 502);
  assert.deepEqual(Object.keys(s11).sort(), ['f', 'index', 'item', 'name', 'p', 'run']);
  assert.equal(byId(r)['S1-1'].verdict, '合格');
  assert.equal(JSON.stringify(r).includes('NaN'), false);
  assert.equal(r.info.capture_stamp_repeats_dropped, undefined);
  const none = await ST.runSelfTest(makeEnv().env);
  assert.deepEqual(none.info.capture_stamp_repeats, []);
});

test('印の重なり: capture_stamp_repeats は 40 件まで。超えた分は capture_stamp_repeats_dropped に数だけ', async () => {
  const r = await ST.runSelfTest(repeatingEnv({ cfg: { seekPlayTargets: [12345, 44100, 100003, 200000] } }).env);
  assert.equal(r.info.capture_stamp_repeats.length, 40);
  assert.ok(r.info.capture_stamp_repeats_dropped >= 1, String(r.info.capture_stamp_repeats_dropped));
});

// ---- M4-B2e: 古い印が k 回続く形（k は上限 STAMP_REPEAT_RUN_MAX まで） ----
// 断片 s から s+k-1 までの f を s-1 の f に揃える。s+k 以降は元の並び（s-1 の f + 128×(k+1)）。p は 1 ずつ
const RUN_X = 100000;
function runChunks(s, k, mutate, n) {
  const chunks = toChunks([ramp(0, 128 * (n || 24))]);
  chunks.forEach((c, i) => {
    c.f = RUN_X + 128 * ((i >= s && i < s + k) ? s - 1 : i);
    c.p = 3000 + i;
  });
  if (mutate) mutate(chunks);
  return chunks;
}

test('印の重なり k 回: 実機の記録（S1-6 index 54-56・k=2）は欠けに数えず、1 件（run: 2）になる', () => {
  const N = 60;
  const chunks = toChunks([ramp(0, 128 * N)]);
  chunks.forEach((c, i) => {
    c.p = 6178 + i;
    c.f = i <= 53 ? 797568 - 128 * (53 - i) : (i <= 55 ? 797568 : 797952 + 128 * (i - 56));
  });
  assert.equal(chunks[54].p, 6232);
  assert.equal(chunks[56].f - chunks[55].f, 384);
  const flat = ST.flatten(chunks);
  assert.equal(flat.frameBreaks, 0);
  assert.deepEqual(flat.breaks, []);
  assert.deepEqual(flat.stampRepeats, [{ index: 54, f: 797568, p: 6232, run: 2 }]);
  assert.equal(ST.captureProblem(flat), null);
  const want = build([ramp(0, 128 * N)]);
  assert.deepEqual(Array.from(flat.L), Array.from(want.L));
  assert.deepEqual(Array.from(flat.R), Array.from(want.R));
});

test('印の重なり k 回: k=1〜上限は認め（位置は c-1 の f + 128×1, ×2 …）、上限+1 は欠け', () => {
  assert.equal(ST.STAMP_REPEAT_RUN_MAX, 4);
  for (let k = 1; k <= ST.STAMP_REPEAT_RUN_MAX; k++) {
    const flat = ST.flatten(runChunks(6, k));
    assert.equal(flat.frameBreaks, 0, 'k=' + k);
    assert.deepEqual(flat.stampRepeats, [{ index: 6, f: RUN_X + 128 * 5, p: 3006, run: k }], 'k=' + k);
    assert.equal(ST.captureProblem(flat), null);
    const want = build([ramp(0, 128 * 24)]);
    assert.deepEqual(Array.from(flat.L), Array.from(want.L), 'k=' + k);
  }
  const over = ST.flatten(runChunks(6, ST.STAMP_REPEAT_RUN_MAX + 1));
  assert.ok(over.frameBreaks > 0);
  assert.deepEqual(over.stampRepeats, []);
  assert.match(ST.captureProblem(over), /欠け/);
});

test('印の重なり k 回: 認めない形は欠け（p の飛び・p 無し・戻りの幅が違う・続きが最後まで・続きの途中で f が別の値）', () => {
  const cases = {
    '続きの途中で p が飛ぶ': (ch) => { for (let i = 8; i < ch.length; i++) ch[i].p += 1; },
    'p が戻り側で飛ぶ': (ch) => { for (let i = 9; i < ch.length; i++) ch[i].p += 1; },
    'p が無い': (ch) => { ch.forEach((c) => { delete c.p; }); },
    '続きの 1 個の p が無い': (ch) => { delete ch[7].p; },
    '戻りの幅が違う（128×k）': (ch) => { for (let i = 9; i < ch.length; i++) ch[i].f -= 128; },
    '戻りの幅が違う（128×(k+2)）': (ch) => { for (let i = 9; i < ch.length; i++) ch[i].f += 128; },
    '続きが最後の断片まで続く': (ch) => { ch.length = 9; },
    '続きの途中で f が別の値': (ch) => { ch[8].f = RUN_X + 12345; },
  };
  for (const [name, mutate] of Object.entries(cases)) {
    const flat = ST.flatten(runChunks(7, 2, mutate));
    assert.ok(flat.frameBreaks > 0, name + ': 欠けに数えられていない');
    assert.deepEqual(flat.stampRepeats, [], name + ': 重なりと認めてしまった');
    assert.match(ST.captureProblem(flat), /欠け/, name);
  }
});

test('印の重なり k 回: info.capture_stamp_repeats は 1 回の出来事で 1 件（run に k）。k=1 は run: 1', async () => {
  const mk = (k) => {
    const made = makeEnv();
    const orig = made.env.createCapture;
    made.env.createCapture = async (ctx) => {
      const cap = await orig(ctx);
      const dis = cap.disarm;
      cap.disarm = async () => {
        const ch = await dis();
        ch.forEach((c, i) => { c.p = 500 + i; });
        if (ch.length > 3 + k) for (let j = 0; j < k; j++) ch[2 + j].f = ch[1].f;
        return ch;
      };
      return cap;
    };
    return made;
  };
  for (const k of [1, 3]) {
    const r = await ST.runSelfTest(mk(k).env);
    assert.deepEqual(r.info.capture_breaks, [], 'k=' + k);
    const s11 = r.info.capture_stamp_repeats.find((e) => e.item === 'S1-1');
    assert.equal(s11.run, k);
    assert.equal(s11.index, 2);
    assert.equal(s11.p, 502);
    assert.equal(r.info.capture_stamp_repeats.filter((e) => e.item === 'S1-1').length, 1);
    assert.equal(byId(r)['S1-1'].verdict, '合格');
  }
});
