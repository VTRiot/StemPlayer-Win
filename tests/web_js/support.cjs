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
    this.stretches = [];                                   // 伸び縮みの模型（FakeStretchNode）。作ると自分で入る
    this.audioWorklet = { modules: [], addModule(url) { this.modules.push(url); return Promise.resolve(); } };
    this.out = { L: [], R: [] };
  }
  get currentTime() { return this.frame / this.sampleRate; }
  resume() { this.resumeCalls++; this.state = 'running'; return Promise.resolve(); }
  createChannelSplitter(n) { return new FakeNode('splitter', { n }); }
  createChannelMerger(n) { return new FakeNode('merger', { n }); }
  // `new AudioWorkletNode(ctx, name, options)` の形（模型は何も処理しない。port へ送った物を記録するだけ）
  createAudioWorkletNode(name, options) {
    return new FakeNode('worklet', { name, options, port: { messages: [], postMessage(m) { this.messages.push(m); } } });
  }
  frameOf(t) {
    if (typeof t !== 'number' || !Number.isFinite(t) || t < 0) throw new RangeError('模型: 時刻は 0 以上の数');
    return Math.round(t * this.sampleRate);
  }
  // GainNode の、フレーム f での値。自動化（setValueAtTime・linearRampToValueAtTime など）が無ければ、`value` の代入の履歴（既存どおり）。
  // 自動化があれば Web Audio の決まり: 最初の予定より前は履歴、予定の時刻以後は直前の予定の値、次の予定が ramp ならそこへ直線
  gainAt(g, f) {
    if (!g.events.length) { let gv = 1; for (const h of g.history) if (h.frame <= f) gv = h.v; return gv; }
    const ev = g.events;
    let i = -1;
    for (let k = 0; k < ev.length; k++) { if (ev[k].frame <= f) i = k; else break; }
    if (i < 0) { let gv = 1; for (const h of g.history) if (h.frame <= f) gv = h.v; return gv; }
    const next = ev[i + 1];
    if (next && next.type === 'ramp') {
      const f0 = ev[i].frame; const v0 = ev[i].v;
      return v0 + (next.v - v0) * (f - f0) / (next.frame - f0);
    }
    return ev[i].v;
  }
  createGain() {
    const g = new FakeNode('gain', { history: [{ frame: 0, v: 1 }], events: [] });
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
    // 予定を時刻順に入れる（同じ時刻は後から入れた物が後ろ）
    const addEvent = (ev) => {
      let k = g.events.length;
      while (k > 0 && g.events[k - 1].frame > ev.frame) k--;
      g.events.splice(k, 0, ev);
    };
    // 予定が 1 つも無いときに ramp を足すと、Web Audio は「呼んだ時刻の今の値」から始める（仕様）。その始点を足す
    const ensureStart = () => { if (!g.events.length) addEvent({ type: 'set', frame: ctx.frame, v: ctx.gainAt(g, ctx.frame) }); };
    g.gain = {
      // 自動化が無い間は、代入した値（既存どおり）。予定がある間は、今の時刻での値。代入は「今の時刻に setValueAtTime」と同じ
      get value() { return g.events.length ? ctx.gainAt(g, ctx.frame) : value; },
      set value(v) { value = v; g.history.push({ frame: ctx.frame, v }); if (g.events.length) addEvent({ type: 'set', frame: ctx.frame, v }); },
      setValueAtTime(v, t) { const frame = ctx.frameOf(t); ensureStart(); addEvent({ type: 'set', frame, v }); return g.gain; },
      linearRampToValueAtTime(v, t) { const frame = ctx.frameOf(t); ensureStart(); addEvent({ type: 'ramp', frame, v }); return g.gain; },
      cancelScheduledValues(t) { const frame = ctx.frameOf(t); g.events = g.events.filter((e) => e.frame < frame); return g.gain; },
      // t より後の予定を消し、t の時点の値を持ち続ける（途中までの ramp は、そこで止まって値が残る）
      cancelAndHoldAtTime(t) {
        const frame = ctx.frameOf(t);
        const held = ctx.gainAt(g, frame);
        const after = g.events.filter((e) => e.frame > frame);
        g.events = g.events.filter((e) => e.frame <= frame);
        // t をまたぐ ramp は、t までで切って（同じ傾きのまま t で held に着く）、以後は held を持ち続ける。そうでなければ t に held を置く
        addEvent({ type: after.length && after[0].type === 'ramp' ? 'ramp' : 'set', frame, v: held });
        return g.gain;
      },
    };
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
    // （P2-4 A1）繰り返し。loop・loopStart・loopEnd（秒）は Web Audio と同じ名前。loop が偽の間は、足す前と同じ動き。
    // loop が真なら、入力の位置が loopEnd（0 ならバッファの終わり）に着いたら loopStart へ戻る（整数フレーム・速さ 1。閉じた式）。
    // loop の音源は、バッファの終わりで終わらない（onended は止めた時だけ）。理想の動きで、本物の区切りごとの判定ではない
    s.loop = false; s.loopStart = 0; s.loopEnd = 0;
    // フレーム f で出る入れ物の位置（始まっていなければ null）。試験が読む
    s.inputFrameAt = (f) => {
      if (s.startFrame === null || f < s.startFrame) return null;
      let idx = Math.round(s.offsetSec * ctx.sampleRate) + (f - s.startFrame);
      if (s.loop) {
        const len = s.buffer.length;
        const le = s.loopEnd > 0 ? Math.min(len, Math.round(s.loopEnd * ctx.sampleRate)) : len;
        const ls = Math.min(Math.round(s.loopStart * ctx.sampleRate), le);
        if (le > ls && idx >= le) idx = ls + ((idx - ls) % (le - ls));
      }
      return idx;
    };
    this.sources.push(s);
    return s;
  }
  get log() { return this.sources; }

  // 1 フレームぶんの出口の値（接続の記録を、出口へ届く経路を全部たどって足す。二重につながれば 2 倍に出る。
  // 部品の値はそのフレームの値を、経路の上の部品ごとに掛ける。チャンネルは splitter の出力番号と merger の入力番号で決まる）
  _renderFrame(f) {
    let L = 0; let R = 0;
    const gainAt = (g) => this.gainAt(g, f);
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
    // 8 チャンネルの束（vec: チャンネル番号 → 値）が node から出ていく。間に GainNode があれば 8 本とも同じ値を掛ける
    // （その GainNode が 8 本を保つ設定のときだけ。8 本が 2 本などへ混ぜ落とされる設定なら、実機の音と違うので投げる）。
    // splitter に着いたら、出力 i の値 = vec(i)。それが merger の入力（0 = 左・1 = 右）へ行く（ここから先は 2 チャンネルの経路 walk）
    const check8 = (g) => {
      const n = g.channelCountMode === 'explicit' ? g.channelCount
        : g.channelCountMode === 'clamped-max' ? Math.min(8, g.channelCount) : 8;
      if (n !== 8) throw new Error(`模型: 8 チャンネルの経路の GainNode が ${n} チャンネルに混ぜ落とされる設定（channelCount ${g.channelCount}・${g.channelCountMode}）`);
    };
    const walk8 = (node, vec, depth) => {
      if (depth > 8) throw new Error('模型: 経路が深すぎる（輪になっている）');
      for (const o of node.outs) {
        const d = o.dest;
        if (d.kind === 'gain') { check8(d); const gv = gainAt(d); walk8(d, (c) => vec(c) * gv, depth + 1); }
        else if (d.kind === 'splitter') {
          for (const o2 of d.outs) { // splitter の出力 o2.output → merger の入力 o2.input（0 = 左・1 = 右）
            if (o2.dest.kind !== 'merger') continue;
            const v = vec(o2.output);
            walk(o2.dest, o2.input === 0 ? v : 0, o2.input === 0 ? 0 : v, 0);
          }
        }
      }
    };
    for (const src of this.sources) {
      if (src.startFrame === null || f < src.startFrame) continue;
      if (src.stopFrame !== null && f >= src.stopFrame) continue;
      const idx = src.inputFrameAt(f);
      if (idx >= src.buffer.length) continue;
      if (!src.outs.length) continue; // 外された音源は鳴らない
      // 音源 → splitter の出力 i = バッファのチャンネル i（間に 8 チャンネルの GainNode が挟まっていてもよい）
      walk8(src, (c) => src.buffer.getChannelData(c)[idx], 0);
    }
    // 伸び縮みの模型 → （ゲート）→ splitter。鳴っていない間は何も足さない
    for (const st of this.stretches) {
      if (!st.outs.length || !st._soundingAt(f)) continue;
      walk8(st, (c) => st._sample(c, f), 0);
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
        else if (d.kind === 'gain' || d.kind === 'splitter' || d.kind === 'merger') walk(d, trail.concat([d]));
      }
    };
    walk(node, [node]);
    return paths;
  }
  // （P2-3 M1）splitter・merger も通る。伸び縮みの模型（や音源）から出口まで: …→ゲート→splitter→merger→パートの音量→全体の音量→出口。
  // 経路は「つなぎ 1 本」ごとに 1 つ数える（splitter の出力 2 つが同じ merger の入力 0・1 へ行くので、1 パートで 2 経路）

  // 時計をこのフレームまで進めて、出口の値を記録する。終わった音源の onended を呼ぶ
  advanceTo(target) {
    while (this.frame < target) {
      const f = this.frame;
      const [L, R] = this._renderFrame(f);
      this.out.L.push(L); this.out.R.push(R);
      this.frame = f + 1;
      for (const src of this.sources) {
        if (src.endedFired || src.startFrame === null) continue;
        if (this.frame >= this._sourceEndFrame(src)) { src.endedFired = true; if (src.onended) src.onended(); }
      }
    }
  }
  // 音源が終わるフレーム（止める予定・バッファの終わりの早い方。繰り返す音源は、止める予定だけ。無ければ Infinity）
  _sourceEndFrame(src) {
    const natural = src.loop ? Infinity : src.startFrame + Math.max(0, src.buffer.length - Math.round(src.offsetSec * this.sampleRate));
    return src.stopFrame !== null ? Math.min(src.stopFrame, natural) : natural;
  }
  // （P2-4 A1）時計を描かずに target まで進める（100 周の試験用）。出口の記録（out）には足さない（その区間の値は無い）。
  // 終わる音源（止める予定が過ぎた・バッファの終わりに着いた）の onended は、advanceTo と同じく 1 回呼ぶ。繰り返す音源は止めるまで終わらない。
  // 値を読む試験は、skipTo の後に短い区間だけ advanceTo で描く（その前の out は飛ばした分だけ短い）
  skipTo(target) {
    if (target <= this.frame) return;
    this.frame = target;
    for (const src of this.sources) {
      if (src.endedFired || src.startFrame === null) continue;
      if (this.frame >= this._sourceEndFrame(src)) { src.endedFired = true; if (src.onended) src.onended(); }
    }
  }
  advanceSec(sec) { this.advanceTo(this.frame + Math.round(sec * this.sampleRate)); }
}

// ---- 伸び縮みの部品（Signalsmith Stretch）の模型（P2-3 M1）----
// 本物の API の形（Signalsmith Stretch の配布物の README）: schedule・start・stop・addBuffers・dropBuffers・latency・configure。
// 音は「理想の写し」: 予定の時刻から、入力の位置の音を、速さに応じた歩幅でそのまま出す（位相・音質・本物の遅れの補正は模型に無い。
// 本物の音は窓の中の自己試験が測る）。模型の約束（本物と違いうる所）:
//   - 予定の `output`（秒）は、文脈のフレームに四捨五入して効く（音源の start と同じ）。それより先の予定は消える（README の決まり）
//   - 予定で書かなかった項目（active・input・rate）は、その時刻の状態を引き継ぐ（input は、その時刻までに進んだ位置）
//   - `addBuffers(arrays, transfer)`: 本物と同じく、transfer を渡すと所有権が移る（呼んだ側の ArrayBuffer は空になる＝複写されない）。
//     渡さなければ複写される。チャンネル数・長さが合わなければ投げる
//   - 停止（active:false）の後の鳴り残しは、既定で無し。本物は約 65 ms 鳴る（S0）ので、opts.tailSec で再現できる
const STRETCH_LATENCY_SEC = 0.12; // S0 の実測（node の偽の環境）。本物は configure の設定で 0.12〜0.15 秒に動く。試験は latencySec で替える

class FakeStretchNode extends FakeNode {
  constructor(ctx, opts) {
    const o = opts || {};
    const oc = o.options && o.options.outputChannelCount;
    super('stretch', {});
    this.ctx = ctx;
    this.channels = (oc && oc[0]) || o.channels || 2;
    this.latencySec = o.latencySec === undefined ? STRETCH_LATENCY_SEC : o.latencySec;
    this.tailFrames = Math.round((o.tailSec || 0) * ctx.sampleRate);
    this.createOptions = o.options || null;             // 作る時に渡された AudioWorkletNode のオプション
    this.calls = { schedule: [], addBuffers: [], dropBuffers: [], configure: [] };
    this._segs = [];                                    // 予定: { atFrame, active, inputSec, rate }（atFrame の昇順）
    this._chunks = [];                                  // 入力: { start, len, arrays }（start は入力のフレーム）
    this._len = 0;
    this._dropped = 0;                                  // dropBuffers(秒) で捨てた所まで（入力のフレーム）
    if (ctx.stretches) ctx.stretches.push(this);
  }

  // フレーム f での予定の状態: { seg, ghost }。seg が鳴っている区間、ghost は停止の後の鳴り残し（直前の鳴っていた区間）
  _stateAt(f) {
    let k = -1;
    for (let i = 0; i < this._segs.length; i++) { if (this._segs[i].atFrame <= f) k = i; else break; }
    if (k < 0) return { seg: null, ghost: null };
    const seg = this._segs[k];
    if (seg.active) return { seg, ghost: null };
    const prev = this._segs[k - 1];
    if (this.tailFrames > 0 && prev && prev.active && f < seg.atFrame + this.tailFrames) return { seg: null, ghost: prev };
    return { seg: null, ghost: null };
  }
  _soundingAt(f) { const s = this._stateAt(f); return !!(s.seg || s.ghost); }
  // フレーム f で出る入力のフレーム番号（鳴っていなければ null）
  _inputFrameAt(f) {
    const s = this._stateAt(f);
    const seg = s.seg || s.ghost;
    if (!seg) return null;
    return Math.round(this._foldedFrames(seg, f));
  }
  // （P2-4 A1）区間 seg の、フレーム f での入力の位置（フレーム。小数あり）。戻り（loopStart・loopEnd。秒）があれば、
  // 入力の位置が loopEnd 以上になった分を loopStart〜loopEnd の中へ巻き戻す（理想の閉じた式。本物は処理の区切りごとに長さちょうどを引く）。戻りが無ければ、足す前と同じ式
  _foldedFrames(seg, f) {
    const sr = this.ctx.sampleRate;
    const x = seg.inputSec * sr + seg.rate * (f - seg.atFrame);
    const ls = seg.loopStartSec * sr; const le = seg.loopEndSec * sr;
    if (le - ls > 0 && x >= le) return ls + ((x - ls) % (le - ls));
    return x;
  }
  _value(c, idx) {
    if (idx < this._dropped) return 0;
    for (const ch of this._chunks) if (idx >= ch.start && idx < ch.start + ch.len) return ch.arrays[c][idx - ch.start];
    return 0; // 入力の外（まだ足していない所・終わりの先）は無音
  }
  _sample(c, f) {
    const idx = this._inputFrameAt(f);
    return idx === null ? 0 : this._value(c, idx);
  }
  // 試験が読む: フレーム f の「入力の位置（秒）」。鳴っていなければ null
  inputTimeAt(f) { const idx = this._inputFrameAt(f); return idx === null ? null : idx / this.ctx.sampleRate; }

  schedule(o) {
    const sr = this.ctx.sampleRate;
    const p = o || {};
    this.calls.schedule.push(Object.assign({}, p));
    const frame = p.output === undefined ? this.ctx.frame : this.ctx.frameOf(p.output);
    this._segs = this._segs.filter((s) => s.atFrame < frame);                 // その時刻以後の予定は消える
    const prev = this._segs[this._segs.length - 1] || { atFrame: frame, active: false, inputSec: 0, rate: 1, loopStartSec: 0, loopEndSec: 0 };
    const prevLoops = prev.loopEndSec - prev.loopStartSec > 0;
    const carried = prevLoops ? this._foldedFrames(prev, frame) / sr                 // 引き継ぐ入力の位置（秒）。戻りがあれば折りたたんだ位置
      : prev.inputSec + prev.rate * (frame - prev.atFrame) / sr;
    this._segs.push({
      atFrame: frame,
      active: p.active === undefined ? prev.active : !!p.active,
      inputSec: p.input === undefined ? carried : p.input,
      rate: p.rate === undefined ? prev.rate : p.rate,
      // 本物と同じく、書かなかった戻りの項目は前の予定から引き継ぐ（書いたら上書き。0・0 = 戻り無し）
      loopStartSec: p.loopStart === undefined ? prev.loopStartSec : p.loopStart,
      loopEndSec: p.loopEnd === undefined ? prev.loopEndSec : p.loopEnd,
    });
  }
  start(when) { this.schedule({ output: when, active: true }); }
  stop(when) { this.schedule({ output: when, active: false }); }
  latency() { return this.latencySec; }
  configure(o) { this.calls.configure.push(Object.assign({}, o)); }

  addBuffers(arrays, transfer) {
    if (!Array.isArray(arrays) || arrays.length !== this.channels) throw new Error(`模型: addBuffers のチャンネル数が ${this.channels} でない`);
    const len = arrays[0].length;
    if (!arrays.every((a) => a instanceof Float32Array && a.length === len)) throw new Error('模型: addBuffers の配列が Float32Array で同じ長さではない');
    this.calls.addBuffers.push({ channels: arrays.length, length: len, transferred: !!transfer });
    // 本物は postMessage で送る。transfer を渡せば所有権が移り（呼んだ側は空になる）、渡さなければ複写される
    const owned = structuredClone(arrays, transfer ? { transfer } : undefined);
    this._chunks.push({ start: this._len, len, arrays: owned });
    this._len += len;
    return Promise.resolve(this._len / this.ctx.sampleRate);
  }
  dropBuffers(toSeconds) {
    this.calls.dropBuffers.push(toSeconds === undefined ? null : toSeconds);
    if (toSeconds === undefined) { this._chunks = []; this._len = 0; this._dropped = 0; return undefined; }
    this._dropped = Math.max(this._dropped, Math.round(toSeconds * this.ctx.sampleRate));
    return Promise.resolve({ start: this._dropped / this.ctx.sampleRate, end: this._len / this.ctx.sampleRate });
  }
}

// `createStretch(ctx, options)` の模型（StemMixer へ渡す物）。作った物を nodes に残す。failWith を入れると、作る時に拒否する
function makeStretchFactory(opts) {
  const fac = {
    nodes: [], calls: [], failWith: null, opts: opts || {},
    create(ctx, options) {
      fac.calls.push({ ctx, options });
      if (fac.failWith) return Promise.reject(fac.failWith);
      const node = new FakeStretchNode(ctx, Object.assign({}, fac.opts, { options }));
      fac.nodes.push(node);
      return Promise.resolve(node);
    },
  };
  return fac;
}

// 出口の記録から、n（サンプルの番号）を読む。K は、そのフレームでの「各パートの音量 × 2^-(p+1)」の和
function kOf(gains) { return gains.reduce((a, g, p) => a + g * Math.pow(2, -(p + 1)), 0); }
function decodeN(L, K) { return Math.round(L / K * RAMP_SCALE - 1); }

module.exports = { Loader, Mixer, cfg, RAMP_SCALE, RIGHT_RATIO, rampValue, makeWav, rampWav, FakeBuffer, makeBuffer8,
                   rampBuffer, FakeNode, FakeCtx, kOf, decodeN, FakeStretchNode, makeStretchFactory, STRETCH_LATENCY_SEC };
