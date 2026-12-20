// 窓なしの試験の道具（M3-B2）。app/web/loader.js・mixer.js を node で読み、Web Audio の模型の上で動かす。
//
// 模型の前提（実機の Web Audio と同じとは限らない。実機の確認は M4 の自己試験と M3-B4）:
//   - 予定した開始・停止は、秒 × サンプルレートを四捨五入したフレームちょうどで起きる（P2 の実測と合う）
//   - 音源の終わり（バッファの終わり・予定の停止）で onended が 1 回呼ばれる
//   - GainNode の値は、替えたフレームから効く
//   - 同じ出どころ・相手・番号の connect は 1 本のまま（実機と同じ）。GainNode は channelCount・channelCountMode・
//     channelInterpretation を持ち、左右を 1 つにまとめる設定（数が 1 になる設定）なら、出口でも左右が同じ値になる
// 決まった数は、pytest が環境変数 STEMPLAYER_WEB_CFG（JSON）で渡す（config/default.toml から）。
'use strict';

const path = require('node:path');

const WEB = path.resolve(__dirname, '..', '..', 'app', 'web');
const Loader = require(path.join(WEB, 'loader.js'));
const Mixer = require(path.join(WEB, 'mixer.js'));

function cfg() {
  const raw = process.env.STEMPLAYER_WEB_CFG;
  if (!raw) throw new Error('STEMPLAYER_WEB_CFG が無い（pytest から回す）');
  return JSON.parse(raw);
}

const RAMP_SCALE = 1048576; // 2**20。plan §4-2 の素材: 左 = (n+1)/2^20 × 2^-(p+1)、右 = 左/32
const RIGHT_RATIO = 32;

function rampValue(n, p) { return Math.fround((n + 1) / RAMP_SCALE * Math.pow(2, -(p + 1))); }

// ---- WAV を作る ----
// opts: { frames, sampleRate, format(3|1|0xFFFE), channels, bits, gen(n,ch)->値, extraChunkBytes, truncateBy, declaredExtra }
function makeWav(o) {
  const format = o.format === undefined ? 3 : o.format;
  const channels = o.channels === undefined ? 2 : o.channels;
  const bits = o.bits === undefined ? 32 : o.bits;
  const bytesPer = bits / 8;
  const dataSize = o.frames * channels * bytesPer;
  const ext = format === 0xFFFE;
  const fmtSize = ext ? 40 : 16;
  const extra = o.extraChunkBytes || 0; // 奇数なら、パディングが 1 バイト入る（データの位置が 4 の倍数でなくなる）
  const extraTotal = extra ? 8 + extra + (extra % 2) : 0;
  const total = 12 + 8 + fmtSize + extraTotal + 8 + dataSize;
  const buf = Buffer.alloc(total);
  let p = 0;
  buf.write('RIFF', p); p += 4; buf.writeUInt32LE(total - 8, p); p += 4; buf.write('WAVE', p); p += 4;
  buf.write('fmt ', p); p += 4; buf.writeUInt32LE(fmtSize, p); p += 4;
  buf.writeUInt16LE(format, p); buf.writeUInt16LE(channels, p + 2); buf.writeUInt32LE(o.sampleRate, p + 4);
  buf.writeUInt32LE(o.sampleRate * channels * bytesPer, p + 8); buf.writeUInt16LE(channels * bytesPer, p + 12);
  buf.writeUInt16LE(bits, p + 14);
  if (ext) { buf.writeUInt16LE(22, p + 16); buf.writeUInt16LE(bits, p + 18); buf.writeUInt16LE(3, p + 24); }
  p += fmtSize;
  if (extra) { buf.write('LIST', p); p += 4; buf.writeUInt32LE(extra, p); p += 4; p += extra + (extra % 2); }
  // trimData: データを実際に k バイト短くして、宣言も同じだけ短くする（宣言と実体は合っているが、フレームの整数倍でない）
  const trim = o.trimData || 0;
  buf.write('data', p); p += 4; buf.writeUInt32LE(dataSize - trim + (o.declaredExtra || 0), p); p += 4;
  const gen = o.gen || (() => 0);
  for (let n = 0; n < o.frames; n++) {
    for (let c = 0; c < channels; c++) {
      if (bits === 32 && format !== 1) buf.writeFloatLE(gen(n, c), p);
      else if (bits === 16) buf.writeInt16LE(Math.round(gen(n, c) * 32767), p);
      p += bytesPer;
    }
  }
  const cut = (o.truncateBy || 0) + trim;
  const out = cut ? buf.subarray(0, total - cut) : buf;
  return out.buffer.slice(out.byteOffset, out.byteOffset + out.byteLength);
}

// パート p の曲（ramp）。左 = rampValue、右 = 左/32
function rampWav(p, frames, sampleRate, extraOpts) {
  return makeWav(Object.assign({ frames, sampleRate,
    gen: (n, c) => (c === 0 ? rampValue(n, p) : rampValue(n, p) / RIGHT_RATIO) }, extraOpts || {}));
}

// ---- 入れ物の模型（getChannelData を持つ 8 チャンネル）----
class FakeBuffer {
  constructor(frames, sampleRate, channels) {
    this.length = frames; this.sampleRate = sampleRate; this.numberOfChannels = channels;
    this.data = []; for (let c = 0; c < channels; c++) this.data.push(new Float32Array(frames));
  }
  getChannelData(c) { return this.data[c]; }
}
const makeBuffer8 = (frames, sampleRate) => new FakeBuffer(frames, sampleRate, Loader.TOTAL_CHANNELS);

// 4 本の ramp の入れ物を直に作る（loader を通さない）
function rampBuffer(frames, sampleRate) {
  const b = makeBuffer8(frames, sampleRate);
  for (let p = 0; p < 4; p++) {
    for (let n = 0; n < frames; n++) {
      b.data[2 * p][n] = rampValue(n, p);
      b.data[2 * p + 1][n] = rampValue(n, p) / RIGHT_RATIO;
    }
  }
  return b;
}

// ---- Web Audio の模型 ----
class FakeNode {
  constructor(kind, extra) { this.kind = kind; this.outs = []; Object.assign(this, extra || {}); }
  // 同じ出どころ・同じ相手・同じ番号の接続は重ねて数えない（実機の Web Audio と同じ。繰り返しても 1 本のまま）。
  // 相手・番号のどれかが違えば別の接続として足す
  connect(dest, output, input) {
    const out = output || 0; const inp = input || 0;
    if (!this.outs.some((o) => o.dest === dest && o.output === out && o.input === inp)) this.outs.push({ dest, output: out, input: inp });
    return dest;
  }
  // 引数なしは全部外す。渡したら、その相手への接続だけを外す（つながっていない相手なら、実機と同じく投げる）
  disconnect(dest) {
    if (dest === undefined) { this.outs = []; this.disconnected = true; return; }
    if (!this.outs.some((o) => o.dest === dest)) throw new Error('InvalidAccessError: つながっていない相手');
    this.outs = this.outs.filter((o) => o.dest !== dest);
    this.disconnected = true;
  }
}

class FakeCtx {
  constructor(sampleRate) {
    this.sampleRate = sampleRate; this.frame = 0; this.state = 'running';
    this.destination = new FakeNode('destination');
    this.sources = []; this.gainNodes = []; this.resumeCalls = 0;
    this.out = { L: [], R: [] };
  }
  get currentTime() { return this.frame / this.sampleRate; }
  resume() { this.resumeCalls++; this.state = 'running'; return Promise.resolve(); }
  createChannelSplitter(n) { return new FakeNode('splitter', { n }); }
  createChannelMerger(n) { return new FakeNode('merger', { n }); }
  createGain() {
    const g = new FakeNode('gain', { history: [{ frame: 0, v: 1 }] });
    // GainNode の既定は channelCount 2・'max'・'speakers'。実機と同じく、範囲外の値は投げる（設定すると _renderFrame が左右の混ぜ方に使う）
    let channelCount = 2; let channelCountMode = 'max'; let channelInterpretation = 'speakers';
    Object.defineProperty(g, 'channelCount', { get() { return channelCount; }, set(v) {
      if (!Number.isInteger(v) || v < 1) throw new Error('NotSupportedError: channelCount');
      channelCount = v; } });
    Object.defineProperty(g, 'channelCountMode', { get() { return channelCountMode; }, set(v) {
      if (!['max', 'clamped-max', 'explicit'].includes(v)) throw new Error('channelCountMode が不正'); channelCountMode = v; } });
    Object.defineProperty(g, 'channelInterpretation', { get() { return channelInterpretation; }, set(v) {
      if (!['speakers', 'discrete'].includes(v)) throw new Error('channelInterpretation が不正'); channelInterpretation = v; } });
    const ctx = this;
    let value = 1;
    g.gain = { get value() { return value; }, set value(v) { value = v; g.history.push({ frame: ctx.frame, v }); } };
    this.gainNodes.push(g);
    return g;
  }
  createBufferSource() {
    const s = new FakeNode('source', { buffer: null, onended: null, startFrame: null, offsetSec: 0, stopFrame: null,
                                       startCalls: 0, stopCalls: 0, endedFired: false });
    const ctx = this;
    s.start = (when, offsetSec) => {
      s.startCalls++; s.startFrame = Math.round((when || 0) * ctx.sampleRate); s.offsetSec = offsetSec || 0;
    };
    s.stop = (when) => {
      s.stopCalls++;
      s.stopFrame = when === undefined ? ctx.frame : Math.round(when * ctx.sampleRate);
    };
    this.sources.push(s);
    return s;
  }
  get log() { return this.sources; }

  // 1 フレームぶんの出口の値（接続の記録を、出口へ届く経路を全部たどって足す。二重につながれば 2 倍に出る。
  // 部品の値はそのフレームの値を、経路の上の部品ごとに掛ける。チャンネルは splitter の出力番号と merger の入力番号で決まる）
  _renderFrame(f) {
    let L = 0; let R = 0;
    const gainAt = (g) => { let gv = 1; for (const h of g.history) if (h.frame <= f) gv = h.v; return gv; };
    // 部品の入口で、ステレオの入力を部品のチャンネル数へ混ぜ、出口（ステレオ）へ戻した値。実機の決まり（Web Audio の混ぜ方）:
    //   数は 'explicit' なら channelCount、'clamped-max' なら min(入力 2, channelCount)、'max' なら入力の 2。
    //   数が 1 なら、'speakers' は左右の平均（mono = (L+R)/2）、'discrete' は左だけを残す。1 チャンネルは出口側で左右へ同じ値で広がる。
    //   数が 2 以上なら、左右はそのまま（2 を超える数の上げ下げは、元に戻るので同じ）
    const mixIn = (g, l, r) => {
      const inCh = 2;
      const n = g.channelCountMode === 'explicit' ? g.channelCount
        : g.channelCountMode === 'clamped-max' ? Math.min(inCh, g.channelCount) : inCh;
      if (n !== 1) return [l, r];
      const m = g.channelInterpretation === 'discrete' ? l : (l + r) / 2;
      return [m, m];
    };
    // node から出口まで、届く経路ごとに [L, R] を足す。gain は通るたびに値を掛ける。深さ 8 を超えたら輪とみなして投げる
    const walk = (node, l, r, depth) => {
      if (depth > 8) throw new Error('模型: 経路が深すぎる（輪になっている）');
      for (const o of node.outs) {
        const d = o.dest;
        if (d.kind === 'destination' || d.kind === 'capture') { L += l; R += r; }
        else if (d.kind === 'gain') {
          const gv = gainAt(d);
          const [ml, mr] = mixIn(d, l, r);
          walk(d, ml * gv, mr * gv, depth + 1);
        }
      }
    };
    for (const src of this.sources) {
      if (src.startFrame === null || f < src.startFrame) continue;
      if (src.stopFrame !== null && f >= src.stopFrame) continue;
      const idx = Math.round(src.offsetSec * this.sampleRate) + (f - src.startFrame);
      if (idx >= src.buffer.length) continue;
      if (!src.outs.length) continue; // 外された音源は鳴らない
      // 音源 → splitter の出力 i = バッファのチャンネル i
      for (const o1 of src.outs) {
        if (o1.dest.kind !== 'splitter') continue;
        for (const o2 of o1.dest.outs) { // splitter の出力 o2.output → merger の入力 o2.input（0 = 左・1 = 右）
          if (o2.dest.kind !== 'merger') continue;
          const v = src.buffer.getChannelData(o2.output)[idx];
          walk(o2.dest, o2.input === 0 ? v : 0, o2.input === 0 ? 0 : v, 0);
        }
      }
    }
    return [L, R];
  }

  // node から出口（destination・capture）へ届く経路の一覧（部品の並び）。配線を直に見る試験が使う
  pathsToOut(node) {
    const paths = [];
    const walk = (n, trail) => {
      if (trail.length > 8) throw new Error('模型: 経路が深すぎる（輪になっている）');
      for (const o of n.outs) {
        const d = o.dest;
        if (d.kind === 'destination' || d.kind === 'capture') paths.push(trail.concat([d]));
        else if (d.kind === 'gain') walk(d, trail.concat([d]));
      }
    };
    walk(node, [node]);
    return paths;
  }

  // 時計をこのフレームまで進めて、出口の値を記録する。終わった音源の onended を呼ぶ
  advanceTo(target) {
    while (this.frame < target) {
      const f = this.frame;
      const [L, R] = this._renderFrame(f);
      this.out.L.push(L); this.out.R.push(R);
      this.frame = f + 1;
      for (const src of this.sources) {
        if (src.endedFired || src.startFrame === null) continue;
        let endFrame = null;
        const natural = src.startFrame + Math.max(0, src.buffer.length - Math.round(src.offsetSec * this.sampleRate));
        endFrame = src.stopFrame !== null ? Math.min(src.stopFrame, natural) : natural;
        if (this.frame >= endFrame) { src.endedFired = true; if (src.onended) src.onended(); }
      }
    }
  }
  advanceSec(sec) { this.advanceTo(this.frame + Math.round(sec * this.sampleRate)); }
}

// 出口の記録から、n（サンプルの番号）を読む。K は、そのフレームでの「各パートの音量 × 2^-(p+1)」の和
function kOf(gains) { return gains.reduce((a, g, p) => a + g * Math.pow(2, -(p + 1)), 0); }
function decodeN(L, K) { return Math.round(L / K * RAMP_SCALE - 1); }

module.exports = { Loader, Mixer, cfg, RAMP_SCALE, RIGHT_RATIO, rampValue, makeWav, rampWav, FakeBuffer, makeBuffer8,
                   rampBuffer, FakeNode, FakeCtx, kOf, decodeN };
