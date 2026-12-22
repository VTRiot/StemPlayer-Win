// loader.js - 結果の 4 本の WAV を取り、8 チャンネルの 1 つの入れ物に詰める（M3-B2）。
//
// 画面の側の部品。親（Python）へは何も送らない。呼び手（ui.js）が、返りの形を見て親へ返す。
// ブラウザでは globalThis.StemLoader、node では module.exports に出る（窓なしの試験が同じファイルを読む）。
//
// 読み込みの入口は loadStems(opts) と loadOriginal(opts)。
// 'use strict' 以外の外部依存・外の URL は無い（配信口の相対 URL だけを使う）。
'use strict';

(function (root, factory) {
  if (typeof module === 'object' && module && module.exports) module.exports = factory();
  else root.StemLoader = factory();
})(typeof self !== 'undefined' ? self : globalThis, function () {
  // 結果のフォルダのファイル名と、入れ物の中の並び。stemcore/stemset.py の STEM_NAMES と同じ（作りの約束。試験が突き合わせる）。
  // パート p の左右 = チャンネル 2p・2p+1。
  const PARTS = ['vocals', 'drums', 'bass', 'other'];
  const META_NAME = 'meta.json';
  const ORIGINAL_NAME = 'original.wav';
  const ORIGINAL_PART = 'other';
  const CHANNELS_PER_PART = 2; // ステレオ
  const TOTAL_CHANNELS = PARTS.length * CHANNELS_PER_PART;

  // WAV の形式の値（RIFF/WAVE の規格上の定数）
  const WAVE_FORMAT_FLOAT = 3;
  const WAVE_FORMAT_EXTENSIBLE = 0xFFFE;
  const BITS_FLOAT32 = 32;
  const BYTES_PER_FRAME = CHANNELS_PER_PART * (BITS_FLOAT32 / 8);

  // 失敗の種類。呼び手が「404 だった」を、ほかの失敗と見分けられる（H27）。
  //   not_found  : 取り出しが 404（別の曲に替わった・時間切れ・状態が D/R でない）。呼び手が親の状態を見直す
  //   http       : 404 以外の、200 でない返事
  //   network    : つながらない・途中で切れた
  //   bad_data   : 中身が壊れている・形式が違う・4 本の長さが合わない・meta.json の長さと合わない
  //   cancelled  : 呼び手が途中で捨てた（signal が中止された）。親へ「失敗」を返してはいけない
  const KIND = Object.freeze({
    NOT_FOUND: 'not_found', HTTP: 'http', NETWORK: 'network', BAD_DATA: 'bad_data', CANCELLED: 'cancelled',
  });

  class LoadError extends Error {
    constructor(kind, message, extra) {
      super(message);
      this.name = 'LoadError';
      this.kind = kind;
      this.status = extra && extra.status !== undefined ? extra.status : null;
      this.part = extra && extra.part !== undefined ? extra.part : null;
    }
    get isNotFound() { return this.kind === KIND.NOT_FOUND; }
    get isCancelled() { return this.kind === KIND.CANCELLED; }
  }

  // ジョブの番号は 10 進の整数だけ（配信口が同じ形だけを受ける）。
  function stemUrl(base, job, name) {
    if (typeof base !== 'string' || !base.endsWith('/')) throw new TypeError('base は "/" で終わる文字列');
    if (!Number.isInteger(job) || job < 0) throw new TypeError('job は 0 以上の整数');
    if (typeof name !== 'string' || !/^[a-z0-9_.]+$/.test(name) || name.includes('..')) {
      throw new TypeError('name が不正');
    }
    return base + 'stems/' + job + '/' + name;
  }

  // WAV（float32・2 チャンネル）を読む。形式の違い・切れた中身は bad_data で投げる。
  function parseWav(ab) {
    const bad = (m) => new LoadError(KIND.BAD_DATA, m);
    if (!(ab instanceof ArrayBuffer)) throw new TypeError('ArrayBuffer が要る');
    if (ab.byteLength < 12) throw bad('WAV が短すぎる');
    const dv = new DataView(ab);
    const tag = (o) => String.fromCharCode(dv.getUint8(o), dv.getUint8(o + 1), dv.getUint8(o + 2), dv.getUint8(o + 3));
    if (tag(0) !== 'RIFF' || tag(8) !== 'WAVE') throw bad('RIFF/WAVE でない');
    let pos = 12;
    let fmt = null;
    let data = null;
    while (pos + 8 <= dv.byteLength) {
      const id = tag(pos);
      const size = dv.getUint32(pos + 4, true);
      const body = pos + 8;
      if (id === 'fmt ') {
        if (body + 16 > dv.byteLength) throw bad('fmt が切れている');
        let format = dv.getUint16(body, true);
        if (format === WAVE_FORMAT_EXTENSIBLE) {
          if (body + 26 > dv.byteLength) throw bad('fmt（拡張）が切れている');
          format = dv.getUint16(body + 24, true);
        }
        fmt = { format, channels: dv.getUint16(body + 2, true), sampleRate: dv.getUint32(body + 4, true),
                bits: dv.getUint16(body + 14, true) };
      } else if (id === 'data') {
        if (size > dv.byteLength - body) throw bad('data が宣言より短い（途中で切れている）');
        data = { offset: body, size };
        break;
      }
      pos = body + size + (size % 2);
    }
    if (!fmt) throw bad('fmt が無い');
    if (!data) throw bad('data が無い');
    if (fmt.format !== WAVE_FORMAT_FLOAT || fmt.bits !== BITS_FLOAT32 || fmt.channels !== CHANNELS_PER_PART) {
      throw bad('形式が違う ' + JSON.stringify(fmt));
    }
    if (!(fmt.sampleRate > 0)) throw bad('サンプルレートが不正');
    if (data.size % BYTES_PER_FRAME !== 0) throw bad('data の大きさがフレームの整数倍でない');
    const frames = data.size / BYTES_PER_FRAME;
    const samples = (data.offset % 4 === 0)
      ? new Float32Array(ab, data.offset, frames * CHANNELS_PER_PART)
      : new Float32Array(ab.slice(data.offset, data.offset + data.size));
    return { sampleRate: fmt.sampleRate, frames, samples, dataOffset: data.offset };
  }

  // 交互に並んだ左右（L R L R ...）を、パート p の左右のチャンネルへ分ける。
  function fillChannels(samples, frames, left, right) {
    if (samples.length !== frames * CHANNELS_PER_PART) throw new RangeError('samples の長さが frames と合わない');
    if (left.length < frames || right.length < frames) throw new RangeError('チャンネルが短い');
    for (let i = 0, j = 0; i < frames; i++, j += CHANNELS_PER_PART) { left[i] = samples[j]; right[i] = samples[j + 1]; }
  }

  function defaultMakeBuffer(frames, sampleRate) {
    return new AudioBuffer({ numberOfChannels: TOTAL_CHANNELS, length: frames, sampleRate });
  }

  function checkAborted(signal, part) {
    if (signal && signal.aborted) throw new LoadError(KIND.CANCELLED, '読み込みを捨てた', { part });
  }

  async function fetchBytes(fetchFn, url, signal, part, asJson) {
    checkAborted(signal);
    let resp;
    try {
      resp = await fetchFn(url, signal ? { signal } : undefined);
    } catch (e) {
      if (signal && signal.aborted) throw new LoadError(KIND.CANCELLED, '読み込みを捨てた', { part });
      throw new LoadError(KIND.NETWORK, '取り出せない: ' + String(e && e.message ? e.message : e), { part });
    }
    if (resp.status === 404) throw new LoadError(KIND.NOT_FOUND, '取り出しが 404: ' + part, { status: 404, part });
    if (!resp.ok) throw new LoadError(KIND.HTTP, '取り出しが ' + resp.status + ': ' + part, { status: resp.status, part });
    try {
      return asJson ? await resp.json() : await resp.arrayBuffer();
    } catch (e) {
      if (signal && signal.aborted) throw new LoadError(KIND.CANCELLED, '読み込みを捨てた', { part });
      // json の解析の失敗は壊れた中身、本体の読み取り中の切れは network
      if (asJson && e instanceof SyntaxError) throw new LoadError(KIND.BAD_DATA, 'meta.json が JSON でない', { part });
      throw new LoadError(KIND.NETWORK, '途中で切れた: ' + String(e && e.message ? e.message : e), { part });
    }
  }

  // 4 本を順に取って 8 チャンネルの 1 つの入れ物に詰める。
  //   opts.base      : 配信口の先頭（"/<合言葉>/"。"/" で終わる）
  //   opts.job       : ジョブの番号（状態の問い合わせの返事の job）
  //   opts.fetchFn   : 省略で globalThis.fetch
  //   opts.makeBuffer: (frames, sampleRate) => 8 チャンネルの入れ物（getChannelData(c) を持つ）。省略で AudioBuffer
  //   opts.signal    : AbortSignal。中止されたら cancelled を投げる（親へ何も返さないのは呼び手の役）
  // 返り: { buffer, frames, sampleRate, meta }。失敗は LoadError（kind で見分ける）。親へは何も送らない。
  async function loadStems(opts) {
    const fetchFn = opts.fetchFn || globalThis.fetch.bind(globalThis);
    const makeBuffer = opts.makeBuffer || defaultMakeBuffer;
    const { base, job, signal } = opts;

    const meta = await fetchBytes(fetchFn, stemUrl(base, job, META_NAME), signal, META_NAME, true);
    if (!meta || !Number.isInteger(meta.samples) || meta.samples <= 0) {
      throw new LoadError(KIND.BAD_DATA, 'meta.json に samples が無い', { part: META_NAME });
    }

    let buffer = null;
    let frames = 0;
    let sampleRate = 0;
    for (let p = 0; p < PARTS.length; p++) {
      const name = PARTS[p];
      const ab = await fetchBytes(fetchFn, stemUrl(base, job, name + '.wav'), signal, name, false);
      checkAborted(signal);
      let wav;
      try {
        wav = parseWav(ab);
      } catch (e) {
        if (e instanceof LoadError) { e.part = name; }
        throw e;
      }
      if (wav.frames !== meta.samples) {
        throw new LoadError(KIND.BAD_DATA, name + ' の長さが meta.json と合わない', { part: name });
      }
      if (buffer === null) {
        frames = wav.frames;
        sampleRate = wav.sampleRate;
        buffer = makeBuffer(frames, sampleRate);
      } else if (wav.frames !== frames || wav.sampleRate !== sampleRate) {
        throw new LoadError(KIND.BAD_DATA, name + ' の長さかサンプルレートが 1 本目と違う', { part: name });
      }
      fillChannels(wav.samples, frames, buffer.getChannelData(CHANNELS_PER_PART * p),
                   buffer.getChannelData(CHANNELS_PER_PART * p + 1));
    }
    // 中止の確認は、各本を取った直後（上の checkAborted）で済んでいる。ここから返すまでは await が無く、割り込まれない
    return { buffer, frames, sampleRate, meta };
  }

  // 元の曲の左右だけを「その他」に入れる。
  async function loadOriginal(opts) {
    const fetchFn = opts.fetchFn || globalThis.fetch.bind(globalThis);
    const makeBuffer = opts.makeBuffer || defaultMakeBuffer;
    const { base, job, signal } = opts;
    const meta = await fetchBytes(fetchFn, stemUrl(base, job, META_NAME), signal, META_NAME, true);
    if (!meta || meta.kind !== 'original' || !Number.isInteger(meta.samples) || meta.samples <= 0) {
      throw new LoadError(KIND.BAD_DATA, 'Invalid original metadata', { part: META_NAME });
    }

    const part = 'original';
    checkAborted(signal, part);   // meta.json を取った後・original.wav を取る前の中止も、part は original
    const ab = await fetchBytes(fetchFn, stemUrl(base, job, ORIGINAL_NAME), signal, part, false);
    checkAborted(signal, part);
    let wav;
    try {
      wav = parseWav(ab);
    } catch (e) {
      if (e instanceof LoadError) { e.part = part; throw e; }
      throw new LoadError(KIND.BAD_DATA, e.message, { part });
    }
    const { frames, sampleRate } = wav;
    if (frames !== meta.samples) {
      throw new LoadError(KIND.BAD_DATA, 'Original length does not match metadata', { part });
    }
    const buffer = makeBuffer(frames, sampleRate);
    const left = PARTS.indexOf(ORIGINAL_PART) * CHANNELS_PER_PART;
    fillChannels(wav.samples, frames, buffer.getChannelData(left), buffer.getChannelData(left + 1));
    return { buffer, frames, sampleRate, meta };
  }

  return { PARTS, META_NAME, TOTAL_CHANNELS, KIND, LoadError, stemUrl, parseWav, fillChannels, loadStems,
           ORIGINAL_NAME, ORIGINAL_PART, loadOriginal };
});
