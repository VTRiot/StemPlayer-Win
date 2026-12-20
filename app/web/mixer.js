// mixer.js - 8 チャンネルの入れ物を、1 つの音源の部品から鳴らす（M3-B2）。
//
// 作りは tools/probe_webview/web/probe.js（P1・P2 で実機確認済み）に、全体の音量の部品を 1 つ足した物。
// 実機で確かめたのは、全体の音量の部品を足す前の配線（音源 → ChannelSplitter → ChannelMerger → パートの GainNode → 出口）。
// 値 1 の全体の音量の部品を通した音が元の音と一致するかは、実機の自己試験で確かめる（まだ確かめていない）:
//   音源（AudioBufferSourceNode 1 つ）→ ChannelSplitter(8) → パートごとに ChannelMerger(2) → GainNode → 全体の音量の GainNode（1 つ）→ 出口
// 4 本が 1 つの音源から出るので、パートどうしはずれようが無い。上限の処理（音を潰す処理）は入れない。
// 音量は GainNode の値を直に替える（なめらかにする処理は入れない。H12）。
//
// 2 つの層に分けてある（窓なしで試験できるように）:
//   Transport  : 位置・状態・予定の時刻の計算だけ（Web Audio を使わない純粋な計算）
//   StemMixer  : Transport の指示を Web Audio の部品へ実行する薄い層
//
// 時刻は「サンプルの番号（整数）」で決め、秒への変換は f / sampleRate の 1 回だけにする。
// 開始・停止は ctx.currentTime より startLeadSec 先に予定する（P2: 予定した開始は予定のフレームちょうどで始まった。
// 「今すぐ」の開始は 128 サンプルの区切りに揃うので、位置が決まらない）。
//
// 入口（M3-B3 の画面と M4 の自己試験が使う）:
//   const ctx = StemMixer.createContext(loaded.sampleRate);          // 読み込みの返りのサンプルレートで作る
//   const mixer = new StemMixer(ctx, { destination, startLeadSec, onStateChange });
//   mixer.setSource(loaded);  mixer.play(); mixer.pause(); mixer.seek(frame); mixer.setGain(part, v);
//   mixer.positionFrames()  mixer.state  mixer.clear()
// destination を省略すると ctx.destination。M4 の自己試験は、写し取りの部品（AudioWorkletNode）を渡す。
'use strict';

(function (root, factory) {
  if (typeof module === 'object' && module && module.exports) module.exports = factory();
  else root.StemMixer = factory();
})(typeof self !== 'undefined' ? self : globalThis, function () {
  // 結果のフォルダの並びと同じ（loader.js の PARTS と同じ。試験が突き合わせる）。パート p の左右 = チャンネル 2p・2p+1
  const PARTS = ['vocals', 'drums', 'bass', 'other'];
  const CHANNELS_PER_PART = 2;
  const TOTAL_CHANNELS = PARTS.length * CHANNELS_PER_PART;

  // 音量の範囲。1 = 元の音量（4 パートが全部 1・ミュートなし・全体の音量 1 で、元の曲と同じ音になる）。上限の処理は入れないので、パートの音量は 1 を超えさせない。
  const GAIN_MIN = 0;
  const GAIN_MAX = 1;

  // 全体の音量（マスター）の範囲。1 = 全体の音量を掛けない音（100%）。2 = 2 倍（+6 dB。上限 200% の範囲で、絞った分を大きく聞ける）。
  // 【仮置き】上限 2。根拠: 使う人は「100% 以上」とだけ言った。見直しの合図: 足りないと言われたら上げる。
  // 1 を超えると音が割れることがある。割れを抑える部品（圧縮・リミッター）は挟まない（100% 以下の音を変えないため）。
  const MASTER_MIN = 0;
  const MASTER_MAX = 2;
  const MASTER_UNITY = 1;

  // 【仮置き】開始・停止を ctx.currentTime のどれだけ先に予定するか（秒）。
  // 根拠: P2 で 0.05（シーク）と 0.1（開始）の予定が、予定のフレームちょうどで始まった。
  // 長いほど、押してから鳴るまで遅れる。config/default.toml の [web] start_lead_sec と同じ値（試験が突き合わせる）。
  // 見直しの合図: M4 の自己試験・使う人の確認で、一時停止・シークの反応の遅れが気になる、または位置が 1 サンプルでもずれる。
  const DEFAULTS = Object.freeze({ startLeadSec: 0.05 });

  const STATE = Object.freeze({ EMPTY: 'empty', STOPPED: 'stopped', PLAYING: 'playing', PAUSED: 'paused' });

  class MixerError extends Error {
    constructor(code, message) { super(message); this.name = 'MixerError'; this.code = code; }
  }

  function clampGain(v) {
    if (typeof v !== 'number' || !Number.isFinite(v)) throw new TypeError('音量は有限の数');
    return Math.min(GAIN_MAX, Math.max(GAIN_MIN, v));
  }

  function clampMaster(v) {
    if (typeof v !== 'number' || !Number.isFinite(v)) throw new TypeError('全体の音量は有限の数');
    return Math.min(MASTER_MAX, Math.max(MASTER_MIN, v));
  }

  function partIndex(part) {
    const i = typeof part === 'number' ? part : PARTS.indexOf(part);
    if (!Number.isInteger(i) || i < 0 || i >= PARTS.length) throw new RangeError('パートが不正: ' + String(part));
    return i;
  }

  // ---- 純粋な計算の層 ----
  // 状態: empty（入れ物なし）/ stopped / playing / paused。曲の終わりに着いたら stopped（位置 0）になる。
  // 時刻の引数 nowSec は ctx.currentTime。返す when 等は「秒」だが、必ず整数フレーム / sampleRate。
  class Transport {
    constructor(sampleRate, leadSec) {
      if (!(sampleRate > 0)) throw new RangeError('sampleRate');
      if (!(leadSec >= 0)) throw new RangeError('leadSec');
      this.sampleRate = sampleRate;
      this.leadFrames = Math.ceil(leadSec * sampleRate);
      this.state = STATE.EMPTY;
      this.total = 0;
      this.pos = 0;          // stopped・paused の位置。playing では、始めた位置（startFrame の時点の位置）
      this.startFrame = 0;   // playing: 音が始まる ctx のフレーム
    }

    _nowFrame(nowSec) { return Math.round(nowSec * this.sampleRate); }
    _sec(frame) { return frame / this.sampleRate; }

    load(totalFrames) {
      if (!Number.isInteger(totalFrames) || totalFrames <= 0) throw new RangeError('totalFrames');
      this.total = totalFrames; this.pos = 0; this.state = STATE.STOPPED;
    }

    clear() { this.total = 0; this.pos = 0; this.state = STATE.EMPTY; }

    // 今の位置（フレーム）。playing は「始めた位置 ＋ 時計の進み」。始まる前の間は始めた位置。終わりを超えない。
    positionAt(nowSec) {
      if (this.state === STATE.EMPTY) return 0;
      if (this.state !== STATE.PLAYING) return this.pos;
      const elapsed = this._nowFrame(nowSec) - this.startFrame;
      return Math.min(this.total, this.pos + Math.max(0, elapsed));
    }

    // 再生（または再開）。playing なら null（何もしない）。empty は投げる。
    // 返り: { whenSec, offsetFrame } = 音源をこの時刻に、入れ物のこの位置から始める
    play(nowSec) {
      if (this.state === STATE.EMPTY) throw new MixerError('no_source', '入れ物が無い');
      if (this.state === STATE.PLAYING) return null;
      this.startFrame = this._nowFrame(nowSec) + this.leadFrames;
      this.state = STATE.PLAYING;
      return { whenSec: this._sec(this.startFrame), offsetFrame: this.pos };
    }

    // 一時停止。playing でなければ null。返り: { stopSec } = 音源をこの時刻に止める。位置は止まる所で決まる
    pause(nowSec) {
      if (this.state !== STATE.PLAYING) return null;
      const stopFrame = this._nowFrame(nowSec) + this.leadFrames;
      const reached = this.pos + Math.max(0, stopFrame - this.startFrame);
      if (reached >= this.total) {
        // 止める時刻の前に、曲の終わりまで鳴り切る。終わりとして扱う（位置 0・stopped）
        this.pos = 0; this.state = STATE.STOPPED;
        return { stopSec: this._sec(stopFrame), ended: true };
      }
      this.pos = reached;
      this.state = STATE.PAUSED;
      return { stopSec: this._sec(stopFrame), ended: false };
    }

    // 位置を替える。empty は投げる。範囲は [0, total-1] に収める。
    // 返り: playing だったら { switchSec, offsetFrame }（古い音源をこの時刻に止め、新しい音源を同じ時刻に始める）。
    //       それ以外は null（位置だけ替わる）。
    seek(frame, nowSec) {
      if (this.state === STATE.EMPTY) throw new MixerError('no_source', '入れ物が無い');
      if (typeof frame !== 'number' || !Number.isFinite(frame)) throw new TypeError('位置は有限の数');
      const target = Math.min(this.total - 1, Math.max(0, Math.floor(frame)));
      if (this.state !== STATE.PLAYING) { this.pos = target; return null; }
      this.startFrame = this._nowFrame(nowSec) + this.leadFrames;
      this.pos = target;
      return { switchSec: this._sec(this.startFrame), offsetFrame: target };
    }

    // 曲の終わりまで鳴り切った（音源の終わりの知らせ）。stopped・位置 0 になる。playing でなければ false
    ended() {
      if (this.state !== STATE.PLAYING) return false;
      this.state = STATE.STOPPED; this.pos = 0; return true;
    }

    // 止める（位置 0）。empty は何もしない（false）
    stop() {
      if (this.state === STATE.EMPTY) return false;
      this.state = STATE.STOPPED; this.pos = 0; return true;
    }
  }

  // ---- Web Audio の層 ----
  class StemMixer {
    // サンプルレートは WAV から決まる（読み込みの返りの sampleRate）。ここに数を直書きしない。
    static createContext(sampleRate) { return new AudioContext({ sampleRate }); }

    // opts.destination : 出口の部品（省略で ctx.destination）。M4 は写し取りの部品を渡す
    // opts.startLeadSec: 省略で DEFAULTS.startLeadSec
    // opts.onStateChange(state, reason): 状態が替わるたびに呼ぶ。reason は 'play'・'pause'・'ended'・'source'・'clear'・'stop'
    constructor(ctx, opts) {
      const o = opts || {};
      this.ctx = ctx;
      this.transport = new Transport(ctx.sampleRate, o.startLeadSec === undefined ? DEFAULTS.startLeadSec : o.startLeadSec);
      this.onStateChange = o.onStateChange || null;
      this._buffer = null;
      this._src = null;
      this._gainValues = PARTS.map(() => GAIN_MAX);
      this._masterValue = MASTER_UNITY;

      const dest = o.destination || ctx.destination;
      this._dest = dest;
      // 全体の音量の部品は、作る時にはじめから挟む（値 1）。4 本のパートの音量の部品はすべてここへつなぎ、出口へつながるのはこの部品だけ。
      // 配線はこの後、替えない（setMasterGain は値を替えるだけ）。つなぎ替えの途中の半端な状態を作りごと無くすため。
      this._splitter = ctx.createChannelSplitter(TOTAL_CHANNELS);
      this._gains = [];
      for (let p = 0; p < PARTS.length; p++) {
        const merger = ctx.createChannelMerger(CHANNELS_PER_PART);
        this._splitter.connect(merger, CHANNELS_PER_PART * p, 0);
        this._splitter.connect(merger, CHANNELS_PER_PART * p + 1, 1);
        const gain = ctx.createGain();
        gain.gain.value = this._gainValues[p];
        merger.connect(gain);
        this._gains.push(gain);
      }
      this._master = ctx.createGain();
      this._master.gain.value = this._masterValue;
      this._master.connect(dest);
      for (const gain of this._gains) gain.connect(this._master);
    }

    get state() { return this.transport.state; }
    get frames() { return this.transport.total; }
    get sampleRate() { return this.ctx.sampleRate; }

    // 今の位置（フレーム）。止まっている間は変わらない。出力の遅れ（outputLatency）は引かない（M4 が測る）
    positionFrames() { return this.transport.positionAt(this.ctx.currentTime); }
    positionSeconds() { return this.positionFrames() / this.ctx.sampleRate; }

    _emit(reason) { if (this.onStateChange) this.onStateChange(this.transport.state, reason); }

    // 止まっていない音源があれば、at の時刻に止めて外す（at が無ければ今すぐ）
    _retire(src, atSec) {
      if (!src) return;
      src.onended = () => { try { src.disconnect(); } catch (e) { /* もう外れている */ } };
      try { if (atSec === undefined) src.stop(); else src.stop(atSec); } catch (e) { /* 始まる前でも止められる。二重の停止は無視 */ }
    }

    _startSource(whenSec, offsetFrame) {
      const src = this.ctx.createBufferSource();
      src.buffer = this._buffer;
      src.connect(this._splitter);
      src.onended = () => {
        try { src.disconnect(); } catch (e) { /* もう外れている */ }
        // 今の音源が自然に鳴り切ったときだけ、終わりとして扱う（止めた・替えた音源の知らせは無視）
        if (this._src === src && this.transport.ended()) { this._src = null; this._emit('ended'); }
      };
      src.start(whenSec, offsetFrame / this.ctx.sampleRate);
      this._src = src;
    }

    // 読み込みの返り（{ buffer, frames, sampleRate }）を入れる。鳴っていたら止める。状態は stopped・位置 0。
    // 音量の値は引き継ぐ。サンプルレートが文脈と違えば投げる（呼び手が文脈を作り直す）。
    setSource(loaded) {
      if (!loaded || !loaded.buffer) throw new TypeError('loaded.buffer が要る');
      if (loaded.sampleRate !== this.ctx.sampleRate) {
        throw new MixerError('rate_mismatch', '文脈 ' + this.ctx.sampleRate + ' と入れ物 ' + loaded.sampleRate + ' が違う');
      }
      if (loaded.buffer.numberOfChannels !== TOTAL_CHANNELS) throw new MixerError('bad_channels', '入れ物が 8 チャンネルでない');
      const old = this._src;
      this._src = null;
      this._retire(old);
      this._buffer = loaded.buffer;
      this.transport.load(loaded.frames);
      this._emit('source');
    }

    // 入れ物を捨てる（empty へ）。鳴っていたら止める
    clear() {
      const old = this._src;
      this._src = null;
      this._retire(old);
      this._buffer = null;
      this.transport.clear();
      this._emit('clear');
    }

    // 再生（stopped・paused から）。playing なら false。empty は MixerError(no_source)。
    // 文脈が止まっていれば resume を要求する（待たない。止まっている間は currentTime が進まないので、位置は狂わない）
    play() {
      const plan = this.transport.play(this.ctx.currentTime);
      if (!plan) return false;
      if (this.ctx.state !== 'running' && typeof this.ctx.resume === 'function') this.ctx.resume();
      this._startSource(plan.whenSec, plan.offsetFrame);
      this._emit('play');
      return true;
    }

    // 一時停止。playing でなければ false
    pause() {
      const plan = this.transport.pause(this.ctx.currentTime);
      if (!plan) return false;
      const old = this._src;
      this._src = null;
      this._retire(old, plan.stopSec);
      this._emit(plan.ended ? 'ended' : 'pause');
      return true;
    }

    // 止める（位置 0・stopped）。empty なら false。stopped でも位置を 0 に戻す
    stop() {
      if (this.transport.state === STATE.EMPTY) return false;
      this.transport.stop();
      const old = this._src;
      this._src = null;
      this._retire(old);
      this._emit('stop');
      return true;
    }

    // 位置を替える。playing ならそのまま鳴り続けて新しい位置へ（古い音源と新しい音源を同じ時刻で入れ替える）。
    // stopped・paused なら位置だけ替わる。empty は MixerError(no_source)。範囲外は端に収める。
    seek(frame) {
      const plan = this.transport.seek(frame, this.ctx.currentTime);
      if (plan) {
        const old = this._src;
        this._retire(old, plan.switchSec);
        this._src = null;
        this._startSource(plan.switchSec, plan.offsetFrame);
      }
    }

    seekSeconds(sec) { this.seek(sec * this.ctx.sampleRate); }

    // パート（名前か 0〜3）の音量を直に替える。どの状態でも効く（入れ物が無くても値は覚える）。範囲外は [0, 1] に収める。
    setGain(part, value) {
      const p = partIndex(part);
      const v = clampGain(value);
      this._gainValues[p] = v;
      this._gains[p].gain.value = v;
    }

    getGains() { return this._gainValues.slice(); }

    // 全体の音量（0〜2・既定 1）。4 パートの音量の後（出口の手前）に掛かる。パートの音量の値は変えない。範囲外は [0, 2] に収める。
    // 全体の音量の部品（作る時からある）の値を替えるだけで、配線は替えない。値を入れてから覚える（入れるのに失敗したら覚えない）。
    setMasterGain(value) {
      const v = clampMaster(value);
      this._master.gain.value = v;
      this._masterValue = v;
    }

    getMasterGain() { return this._masterValue; }
  }

  StemMixer.PARTS = PARTS;
  StemMixer.STATE = STATE;
  StemMixer.DEFAULTS = DEFAULTS;
  StemMixer.GAIN_MIN = GAIN_MIN;
  StemMixer.GAIN_MAX = GAIN_MAX;
  StemMixer.MASTER_MIN = MASTER_MIN;
  StemMixer.MASTER_MAX = MASTER_MAX;
  StemMixer.MASTER_UNITY = MASTER_UNITY;
  StemMixer.MixerError = MixerError;
  StemMixer.Transport = Transport;
  StemMixer.clampGain = clampGain;
  return StemMixer;
});
