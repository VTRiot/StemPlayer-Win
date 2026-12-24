// mixer.js - 8 チャンネルの入れ物を、1 つの音源の部品から鳴らす（M3-B2）。
//
// 作りは P1・P2 で実機確認した配線に、全体の音量の部品を 1 つ足した物。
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

  // ---- 再生の速さ（P2-3）の数 ----
  // 速さ r = 1 は「100% の道」（今の AudioBufferSourceNode の道）。r != 1 は「伸縮の道」（伸縮ノードを通る道）。
  // 速さの上下・絞り・待ちの長さは、ここ 1 か所に置く（後の段が設定から渡せる形。Transport の第 3 引数で上書きする）。
  // fadeSec / tailSec / stretchLeadSec / leadMarginSec は config/default.toml の [web] speed_fade_sec・speed_tail_sec・speed_lead_sec・
  // speed_lead_margin_sec と同じ値（試験が突き合わせる）。minRate / maxRate は、画面の段（U1）が設定の幅と突き合わせる。
  const SPEED_UNITY = 1;
  const SPEED_DEFAULTS = Object.freeze({
    minRate: 0.5,          // 【仮置き】速さの下限（50〜150%）。見直しの合図: 使う人が聞いて遅い側が使えなければ狭める
    maxRate: 1.5,          // 【仮置き】速さの上限（同上）
    fadeSec: 0.015,        // 【仮置き】止める・シーク・道の切り替えで音を絞る長さ。見直しの合図: 窓の中の段差・耳で「ぷつ」が残る
    tailSec: 0.08,         // 【仮置き】伸縮ノードを止めた後の鳴り残し（S0 の実測 約 65 ms）が終わるまでの待ち。見直しの合図: 鳴り残しがこれを超える
    stretchLeadSec: 0.2,   // 【仮置き】伸縮の道の開始・再開・シーク・切り替えの先読み（部品の遅れ 0.12〜0.15 秒より長く）。見直しの合図: 窓の中の測定で縮められる
    leadMarginSec: 0.03,   // 【仮置き】部品の遅れ（latency()）に足す余裕。speedLeadSec() が使う。見直しの合図: 設定を替えて遅れが動く
  });
  // 秒を整数フレームへ丸める時の、浮動小数の誤差の逃がし（ceil の前に引く）。物理の下限でなく、計算誤差の幅（フレームの 1e-9）
  const FRAME_EPS = 1e-9;

  // ---- 区間と繰り返し（P2-4）の数 ----
  // 値は Transport の speedOpts.sectionMinSec で上書きできる。config/default.toml の [web] section_min_sec への移しは段 A4 が行い、試験が突き合わせる
  const SECTION_DEFAULTS = Object.freeze({
    sectionMinSec: 0.5,    // 【仮置き】区間（A と B の間）の最小の長さ（秒）。根拠: 戻りの周期が部品の処理の区切り（約 3 ms）・窓（約 120 ms）より十分長く、練習の 1 小節にも足りる。見直しの合図: 「短い所を繰り返したい」と言われる／部品の戻りの前後の混ざる長さが最小の長さに近い
  });

  // 伸縮の道の先読み（秒）。設定の値と、部品の遅れ + 余裕の大きい方（遅れより先に予定しないと、移り変わりが柔らかくなる）
  function speedLeadSec(latencySec, opts) {
    const o = Object.assign({}, SPEED_DEFAULTS, opts || {});
    if (typeof latencySec !== 'number' || !Number.isFinite(latencySec) || latencySec < 0) throw new RangeError('latencySec');
    return Math.max(o.stretchLeadSec, latencySec + o.leadMarginSec);
  }

  // ---- 伸縮の道の用意（P2-3 M2a）の数 ----
  // 用意 = 伸縮の部品を作り、ゲートを通して ChannelSplitter へつなぎ、曲の音（8 本）を区切って部品へ渡す事。速さを初めて使う時に呼ぶ（曲を開いただけでは用意しない）。
  // 値は opts.stretchPrep で上書きできる（画面の段・試験が渡す）。
  const STRETCH_NODE_OPTIONS = Object.freeze({ numberOfInputs: 1, numberOfOutputs: 1 });  // outputChannelCount は TOTAL_CHANNELS 本（作る時に足す）
  const STRETCH_PREP_DEFAULTS = Object.freeze({
    // 部品へ 1 回で渡す曲の長さ（秒）。null = 区切らず、曲の全部を 1 回で渡す（製品の既定）。
    // 【根拠】本物の部品（SignalsmithStretch.js）で実測（2026-12-21）: 2 回以上に分けて渡すと、再生中に部品の処理が投げて止まる（processorerror）。
    //   15 秒の音を 10 秒区切りで渡すと故障・同じ音を 1 回で渡すと動く・202 秒を 1 回で渡しても動く（用意は約 0.1 秒）。部品のファイルは変えない決まりなので、渡し方の側で避ける。
    //   数を渡す口は、試験が処理の順を確かめるために残してある。製品では数にしない
    chunkSec: null,
    timeoutSec: 60,        // 【仮置き】用意の時間の上限（秒）。config/default.toml の [web] speed_prep_timeout_sec と同じ値（試験が突き合わせる）。超えたら用意の失敗と同じ扱い。見直しの合図: 長い曲の用意が上限に当たる
    configure: Object.freeze({ blockMs: 120, intervalMs: 30, splitComputation: true }),  // 【仮置き】部品の処理の設定。splitComputation は試して決めた（窓の中の試し W1: 音の途切れ cheaper より少ない）。blockMs・intervalMs は W1 で動かした値
  });
  // 用意の状態。UNAVAILABLE = 部品を作る口が渡されていない（速さは使えない）。IDLE = まだ用意していない
  const SPEED_PREP = Object.freeze({ UNAVAILABLE: 'unavailable', IDLE: 'idle', PREPARING: 'preparing', READY: 'ready', FAILED: 'failed' });
  // prepareSpeed() が返す約束の中身。上の状態に加えて 'stale'（用意の途中で曲が替わった）・'empty'（入れ物が無い）
  const PREP_STALE = 'stale';
  const PREP_EMPTY = 'empty';

  // setSpeed() の返り値。APPLIED = 速さがその値になった（同じ値で何もしない時も）。
  // PENDING = 待っている（伸縮の道を用意している間・用意が済んでいて切り替えの途中の間。済んだ時に、その時点で最後に選ばれた速さになる。それまでは今の速さのまま）。
  // UNAVAILABLE = 速さは使えない（口が無い／用意の失敗でやり直しを使い切った／切り替えの途中の故障。切り替えの途中の故障は、やり直しが残っていても UNAVAILABLE で、やり直せるかは speedInfo().canRetry）。
  // NOT_READY = 入れ物が無く、100% 以外を選んだ（速さは今のまま。入れ物が無くて 100% は APPLIED）
  const SPEED_RESULT = Object.freeze({ APPLIED: 'applied', PENDING: 'pending', UNAVAILABLE: 'unavailable', NOT_READY: 'not_ready' });
  // 用意か故障の後、同じ曲の間にやり直せる回数（つまみをもう一度動かした時に 1 回だけ。自動では繰り返さない）
  const SPEED_RETRY_MAX = 1;
  // 製品の入口: 大域に読み込まれた伸縮の部品（SignalsmithStretch）と、AudioWorklet があれば、それで部品を作る口を作る。無ければ null（速さは使えない）
  function defaultCreateStretch(ctx) {
    const g = typeof globalThis !== 'undefined' ? globalThis : null;
    const S = g && g.SignalsmithStretch;
    if (typeof S !== 'function') return null;
    if (!ctx || !ctx.audioWorklet || typeof ctx.audioWorklet.addModule !== 'function') return null;
    return function (c, options) { return S(c, options); };
  }
  // 伸縮の道の終わりを見張る待ちの下限（ミリ秒）。0 の待ちを繰り返して回り続けないための、計算の下限（時計の細かい食い違いの逃がし）
  const END_CHECK_MIN_MS = 1;
  const MS_PER_SEC = 1000;   // 秒 → ミリ秒（単位の換算。真の定数）
  // 終わりの見張りの既定の時計（試験が opts.timer で差し替える）。待っているだけで画面や試験の終了を止めないよう、node では unref する
  const DEFAULT_TIMER = Object.freeze({
    set(fn, ms) { const h = setTimeout(fn, ms); if (h && typeof h.unref === 'function') h.unref(); return h; },
    clear(h) { clearTimeout(h); },
  });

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
  //
  // 速さ（P2-3）。位置の式は「区間」{ pos(P0), startFrame(S), rate(r) } で決まる: 位置(F) = P0 + r * max(0, F - S)（終わりで頭打ち）。
  // 速さを替える・道を替える・シークする時は、先の時刻 S' を決めて新しい区間を始める。S' までは前の区間（earlier）が位置を答える（表示が先に飛ばない）。
  // r = 1（100% の道）の時の戻り値・位置・状態は、速さを足す前と同じ（試験が、足す前の写しと突き合わせる）。
  // 伸縮の道（r != 1）の戻り値には cmds（命令の列）が付く。StemMixer が順に実行する。時刻は全部、整数フレーム:
  //   { op:'stretchSchedule', atFrame, input, rate, active } 伸縮ノードの予定。input = 入力（曲）の位置（フレーム）
  //   { op:'gate', f0, f1, v1 }   ゲート（伸縮ノードの後ろの GainNode）を f0 の値のまま保ち、f1 までに v1 へ直線で替える。f0 = f1 なら f0 で即 v1
  //   { op:'srcFade', which:'old'|'new', f0, f1, v1, v0? } 100% の道の音源の出口の絞り。old = 今鳴っている音源、new = 道の切り替えで始める音源。
  //                                v0 があれば、その音源は作った時から v0（new は 0 で始め、f0 から上げる）
  //   { op:'sourceStop', atFrame } 100% の道の音源を atFrame に止める（道の切り替え）
  //
  // 区間と繰り返し（P2-4）。戻り先 loop = { a, b }（整数フレーム。曲の中の位置・速さ 100% の物差し）または null。
  //   望む戻り先（_wantedLoop）: 区間が有効（A と B が両方あり、B − A ≥ 最小の長さ）なら { A, B }（繰り返しの入・切は音に効かない）。
  //   無効で繰り返しが入なら { 0, total }。それ以外は null。this.loop = 今の区間の音が実際に持つ戻り先（鳴っていない間は望む戻り先と同じ）。
  //   位置の式は区間ごとの閉じた式の後に折りたたむ（_fold）: p < b ならそのまま、p ≥ b なら a + (p − a) mod (b − a)。周ごとに足し引きしない。
  //   戻り先がある区間は曲の終わりに着かない（endFrame は null）。戻るのは音の部品（100% の道は音源の loop、伸縮の道は予定の loopStart・loopEnd）で、
  //   Transport は戻る時刻を予定しない。stretchSchedule 命令には、戻り先があれば loop: { a, b } が付く（無ければ項目なし。受け手は、項目が無い時に
  //   loopStart・loopEnd を 0・0 と明示して部品へ渡す: 部品は書かなかった項目を前の予定から引き継ぐため）。
  //   100% の道の始め直しを返す返り（play・seek・to_direct・section）にも、戻り先があれば loop: { a, b } が付く。
  class Transport {
    // speedOpts: SPEED_DEFAULTS の上書き（fadeSec・tailSec・stretchLeadSec・minRate・maxRate）と、試験用の forceStretchAtUnity
    // （true なら r = 1 でも伸縮の道を通る。製品の操作からは届かない）
    constructor(sampleRate, leadSec, speedOpts) {
      if (!(sampleRate > 0)) throw new RangeError('sampleRate');
      if (!(leadSec >= 0)) throw new RangeError('leadSec');
      const s = Object.assign({}, SPEED_DEFAULTS, speedOpts || {});
      if (!(s.fadeSec >= 0)) throw new RangeError('fadeSec');
      if (!(s.tailSec >= 0)) throw new RangeError('tailSec');
      if (!(s.stretchLeadSec >= 0)) throw new RangeError('stretchLeadSec');
      if (!(s.minRate > 0) || !(s.maxRate >= s.minRate)) throw new RangeError('minRate・maxRate');
      this.sampleRate = sampleRate;
      this.leadFrames = Math.ceil(leadSec * sampleRate);
      this.fadeFrames = Math.ceil(s.fadeSec * sampleRate);
      this.tailFrames = Math.ceil(s.tailSec * sampleRate);
      this.stretchLeadFrames = Math.ceil(s.stretchLeadSec * sampleRate);
      this.minRate = s.minRate;
      this.maxRate = s.maxRate;
      this.forceStretch = !!s.forceStretchAtUnity;
      const minSec = speedOpts && speedOpts.sectionMinSec !== undefined ? speedOpts.sectionMinSec : SECTION_DEFAULTS.sectionMinSec;
      if (!(minSec > 0)) throw new RangeError('sectionMinSec');
      this.sectionMinFrames = Math.max(1, Math.ceil(minSec * sampleRate - FRAME_EPS));   // 区間の最小の長さ（フレーム）
      this.repeat = false;   // 1 曲の繰り返しの入・切（好み。load・clear でも残る）
      this.markA = null;     // 区間の A・B（整数フレーム。曲の中の位置）。両方あって最小の長さ以上離れていれば区間が有効
      this.markB = null;
      this.loop = null;      // 今の区間の音が持つ戻り先（上の説明）
      this.loopDirty = false;  // 鳴っていて切り替えの途中に、印・繰り返しを替えた（音の側は途中の後に 1 回合わせる）。鳴っていて切り替えの途中の間だけ真
      this.state = STATE.EMPTY;
      this.total = 0;
      this.endPos = 0;       // 鳴らす区間の終わりの位置（フレーム）。いまは曲の長さ。終わりはここ 1 か所で決める（後で区間の繰り返しが替える所）
      this.pos = 0;          // stopped・paused の位置。playing では、今の区間の始めの位置（startFrame の時点の位置）
      this.startFrame = 0;   // playing: 今の区間が始まる ctx のフレーム
      this.rate = SPEED_UNITY;  // 今の速さ（止まっている間に替えた値も入る）
      this.stretch = false;  // playing: 今の区間が伸縮の道か
      this.earlier = [];     // 今の区間より前の区間 [{ pos, startFrame, rate, stretch }]（始まりの順）。今の区間が始まるまでの間の表示と、止める時の道の判定に使う
      this.quietUntil = 0;   // 伸縮ノードを止めた後の鳴り残しが終わる ctx のフレーム。伸縮の道の再開・切り替えはこれより後
    }

    _nowFrame(nowSec) { return Math.round(nowSec * this.sampleRate); }
    _sec(frame) { return frame / this.sampleRate; }
    _wantStretch(rate) { return this.forceStretch || rate !== SPEED_UNITY; }
    // 伸縮の道を始める・続ける時の、いちばん早い開始フレーム。先読みと絞りの長さの大きい方（絞りの始めが今より前にならない）と、鳴り残しの後
    _stretchStartFrame(F) { return Math.max(F + Math.max(this.stretchLeadFrames, this.fadeFrames), this.quietUntil); }
    // 伸縮の道で止める・切り替える時の、止める先のフレーム。100% の道の先読み（leadFrames）と絞りの長さの大きい方
    _stopFrame(F) { return F + Math.max(this.leadFrames, this.fadeFrames); }

    // 文脈のフレーム F での位置（フレーム。小数あり。終わりで頭打ち）。
    // 今の区間が始まる前は、F の時点で始まっている最後の前の区間の続き。どれも始まっていなければ、いちばん前の区間の始めの位置
    // 区間ごとに、その区間の戻り先（loop）で折りたたむ（_fold）。戻り先が無い区間は、今までと同じ頭打ち
    _rawPosAt(F) {
      let p; let loop;
      if (F >= this.startFrame) { p = this.pos + this.rate * (F - this.startFrame); loop = this.loop; }
      else {
        let s = null;
        for (const e of this.earlier) if (e.startFrame <= F) s = e;
        if (s) { p = s.pos + s.rate * (F - s.startFrame); loop = s.loop; }
        else if (this.earlier.length) { p = this.earlier[0].pos; loop = this.earlier[0].loop; }
        else { p = this.pos; loop = this.loop; }
      }
      return this._fold(p, loop);
    }

    // 位置 p（フレーム。小数あり）を戻り先で折りたたむ。戻り先が無ければ曲の終わりで頭打ち。
    // 戻り先があれば、b より前はそのまま（a より前から入った時も、b まで鳴ってから a へ戻る）、b 以上は a 〜 b の中へ巻き戻す（閉じた式。累積しない）
    _fold(p, loop) {
      if (!loop) return Math.min(this.endPos, p);
      if (p < loop.b) return p;
      const len = loop.b - loop.a;
      return loop.a + ((p - loop.a) % len);
    }

    _loopCopy() { return this.loop ? { a: this.loop.a, b: this.loop.b } : null; }
    _sameLoop(x, y) { return x === y || (!!x && !!y && x.a === y.a && x.b === y.b); }

    // 有効な区間 { a, b }。A と B が両方あり、B − A が最小の長さ以上の時だけ。無ければ null
    _section() {
      if (this.markA === null || this.markB === null) return null;
      return this.markB - this.markA >= this.sectionMinFrames ? { a: this.markA, b: this.markB } : null;
    }

    // 望む戻り先（クラスの上の説明）。区間が有効なら繰り返しの入・切は効かない
    _wantedLoop() {
      const s = this._section();
      if (s) return s;
      if (this.repeat && this.total > 0) return { a: 0, b: this.total };
      return null;
    }

    // 鳴っていない状態へ入る時・鳴っていない間: 戻り先を望む状態へ合わせ、位置が有効な区間の B 以上なら A にする（不変 I1: 区間が有効で鳴っていない間、位置 < B）
    _syncStopped() {
      this.loop = this._wantedLoop(); this.loopDirty = false;
      const s = this._section();
      if (s && this.pos >= s.b) this.pos = s.a;
    }

    // F の時点で、伸縮ノードが鳴っている・鳴る予定か（今の区間が伸縮の道、または今の区間が始まるまで鳴り続ける前の区間が伸縮の道）
    _stretchInvolvedAt(F) {
      if (this.state !== STATE.PLAYING) return false;
      if (this.stretch) return true;
      for (let i = 0; i < this.earlier.length; i++) {
        const nextStart = i + 1 < this.earlier.length ? this.earlier[i + 1].startFrame : this.startFrame;
        if (this.earlier[i].stretch && nextStart > F) return true;
      }
      return false;
    }

    // 新しい区間（startFrame・pos）を始める。今の区間が新しい区間より前に始まるなら、それは前の区間として残る（新しい区間が始まるまで鳴る）。
    // 同じ時刻か後に始まる予定なら、鳴らずに置き換わる。F より前に終わった前の区間は捨てる。
    _beginSection(F, startFrame, pos) {
      if (this.startFrame < startFrame) {
        this.earlier.push({ pos: this.pos, startFrame: this.startFrame, rate: this.rate, stretch: this.stretch, loop: this.loop });
      }
      this.pos = pos;
      this.startFrame = startFrame;
      while (this.earlier.length && this.earlier[0].startFrame <= F && this._nextStart(0) <= F) this.earlier.shift();
    }

    _nextStart(i) { return i + 1 < this.earlier.length ? this.earlier[i + 1].startFrame : this.startFrame; }

    _gate(f0, f1, v1) { return { op: 'gate', f0, f1, v1 }; }
    // 戻り先がある区間の予定には loop: { a, b } を付ける（無ければ項目なし。受け手が 0・0 を明示する）
    _sched(atFrame, input, rate, active) {
      const c = { op: 'stretchSchedule', atFrame, input, rate, active };
      if (this.loop) c.loop = this._loopCopy();
      return c;
    }
    // 伸縮の道を止める命令（絞ってから止める）。z = 止めるフレーム
    _stretchStopCmds(z) { return [this._gate(z - this.fadeFrames, z, 0), { op: 'stretchSchedule', atFrame: z, active: false }]; }

    load(totalFrames) {
      if (!Number.isInteger(totalFrames) || totalFrames <= 0) throw new RangeError('totalFrames');
      this.total = totalFrames; this.endPos = totalFrames; this.pos = 0; this.state = STATE.STOPPED;
      this.rate = SPEED_UNITY; this.stretch = false; this.earlier = [];
      this.markA = null; this.markB = null;   // 別の曲を開くと、区間は消える。繰り返しの入・切は残る
      this._syncStopped();
    }

    clear() {
      this.total = 0; this.endPos = 0; this.pos = 0; this.state = STATE.EMPTY;
      this.rate = SPEED_UNITY; this.stretch = false; this.earlier = [];
      this.markA = null; this.markB = null;
      this._syncStopped();
    }

    // 今の位置（フレーム）。playing は「今の区間の始めの位置 ＋ 速さ × 時計の進み」。始まる前の間は始めた位置（切り替えの途中は前の区間の続き）。終わりを超えない。
    positionAt(nowSec) {
      if (this.state === STATE.EMPTY) return 0;
      if (this.state !== STATE.PLAYING) return this.pos;
      return this._rawPosAt(this._nowFrame(nowSec));
    }

    // 再生（または再開）。playing なら null（何もしない）。empty は投げる。
    // 100% の道の返り: { whenSec, offsetFrame } = 音源をこの時刻に、入れ物のこの位置から始める
    // 伸縮の道の返り: { path:'stretch', whenSec, offsetFrame, cmds }（音源は作らない。whenSec・offsetFrame は区間の始めの時刻と位置）
    play(nowSec) {
      if (this.state === STATE.EMPTY) throw new MixerError('no_source', '入れ物が無い');
      if (this.state === STATE.PLAYING) return null;
      const F = this._nowFrame(nowSec);
      this.earlier = [];
      this.loop = this._wantedLoop(); this.loopDirty = false;
      if (this._wantStretch(this.rate)) {
        const S = this._stretchStartFrame(F);
        this.startFrame = S; this.stretch = true; this.state = STATE.PLAYING;
        return {
          path: 'stretch', whenSec: this._sec(S), offsetFrame: this.pos,
          cmds: [this._sched(S, this.pos, this.rate, true), this._gate(S, S + this.fadeFrames, 1)],
        };
      }
      this.startFrame = F + this.leadFrames;
      this.stretch = false;
      this.state = STATE.PLAYING;
      return this._withLoop({ whenSec: this._sec(this.startFrame), offsetFrame: this.pos });
    }

    // 100% の道の始め直しの返りに、戻り先があれば loop を付ける（無ければ今までと同じ形）
    _withLoop(plan) {
      if (this.loop) plan.loop = this._loopCopy();
      return plan;
    }

    // 一時停止。playing でなければ null。返り: { stopSec, ended } = 100% の音源をこの時刻に止める。位置は止まる所で決まる。
    // 伸縮の道が関わる時は cmds も付く（絞ってから止める。止めた後の鳴り残しが終わるまで quietUntil を進める）
    pause(nowSec) {
      if (this.state !== STATE.PLAYING) return null;
      const F = this._nowFrame(nowSec);
      const stretchy = this._stretchInvolvedAt(F);
      const stopFrame = stretchy ? this._stopFrame(F) : F + this.leadFrames;
      const reached = this._rawPosAt(stopFrame);
      const plan = { stopSec: this._sec(stopFrame), ended: false };
      if (stretchy) {
        plan.cmds = this._stretchStopCmds(stopFrame);
        this.quietUntil = Math.max(this.quietUntil, stopFrame + this.tailFrames);
      }
      this.earlier = [];
      if (reached >= this.endPos) {
        // 止める時刻の前に、曲の終わりまで鳴り切る。終わりとして扱う（位置 0・stopped）。戻り先がある間は、折りたたんだ位置が endPos 未満なので、ここへ来ない
        this.pos = 0; this.state = STATE.STOPPED; this._syncStopped();
        plan.ended = true;
        return plan;
      }
      this.pos = Math.floor(reached);
      this.state = STATE.PAUSED;
      this._syncStopped();
      return plan;
    }

    // 位置を替える。empty は投げる。範囲は [0, total-1] に収める。
    // 返り: playing だったら { switchSec, offsetFrame }（古い音源をこの時刻に止め、新しい音源を同じ時刻に始める）。
    //       伸縮の道なら { path:'stretch', switchSec, offsetFrame, cmds }（ゲートを絞る → 予定を替える → 上げる。音源は作らない）。
    //       それ以外は null（位置だけ替わる）。
    seek(frame, nowSec) {
      if (this.state === STATE.EMPTY) throw new MixerError('no_source', '入れ物が無い');
      if (typeof frame !== 'number' || !Number.isFinite(frame)) throw new TypeError('位置は有限の数');
      let target = Math.max(0, Math.floor(frame));
      // 区間が有効な間、B 以上へのシークは A（鳴っていても止まっていても同じ）。A より前はそのまま通す。
      // 曲の端へ丸める前に比べる（B が曲の終わりちょうどの時、丸めた後では B 以上にならない）
      const sec = this._section();
      if (sec && target >= sec.b) target = sec.a;
      target = Math.min(this.total - 1, target);
      if (this.state !== STATE.PLAYING) { this.pos = target; this._syncStopped(); return null; }
      const F = this._nowFrame(nowSec);
      this.earlier = [];
      this.loop = this._wantedLoop(); this.loopDirty = false;
      if (this.stretch) {
        const S = this._stretchStartFrame(F);
        this.startFrame = S; this.pos = target;
        return {
          path: 'stretch', switchSec: this._sec(S), offsetFrame: target,
          cmds: [
            this._gate(S - this.fadeFrames, S, 0),
            this._sched(S, target, this.rate, true),
            this._gate(S, S + this.fadeFrames, 1),
          ],
        };
      }
      this.startFrame = F + this.leadFrames;
      this.pos = target;
      return this._withLoop({ switchSec: this._sec(this.startFrame), offsetFrame: target });
    }

    // 速さを替える。r は [minRate, maxRate]（外は RangeError・数でなければ TypeError）。empty は投げる（play・seek と同じ）。
    // 止まっている間・同じ速さ: 速さだけ替わる（null）。
    // 鳴っている間: 道が同じ（伸縮 → 伸縮）なら { kind:'rate', cmds }（先の時刻から新しい速さ。位置は連続）。
    //   100% → 伸縮: { kind:'to_stretch', switchSec, cmds }（100% の音源を絞って止め、伸縮ノードを始める）
    //   伸縮 → 100%: { kind:'to_direct', whenSec, offsetFrame, cmds }（ゲートを絞って伸縮ノードを止め、100% の音源をこの位置から始める）
    // 伸縮の道の準備ができているか（部品が使えるか）は、StemMixer が見る（ここは位置と命令の計算だけ）。
    setRate(r, nowSec) {
      if (typeof r !== 'number' || !Number.isFinite(r)) throw new TypeError('速さは有限の数');
      if (r < this.minRate || r > this.maxRate) throw new RangeError('速さは ' + this.minRate + '〜' + this.maxRate + ' の範囲');
      if (this.state === STATE.EMPTY) throw new MixerError('no_source', '入れ物が無い');
      if (r === this.rate) return null;
      if (this.state !== STATE.PLAYING) { this.rate = r; return null; }
      const F = this._nowFrame(nowSec);
      const toStretch = this._wantStretch(r);
      if (this.stretch && toStretch) {
        const S = this._stretchStartFrame(F);
        const P = Math.floor(this._rawPosAt(S));
        this._beginSection(F, S, P);
        this.rate = r;
        return { kind: 'rate', cmds: [this._sched(S, P, r, true)] };
      }
      if (this.stretch) {
        const Tb = this._stopFrame(F);
        const P = Math.floor(this._rawPosAt(Tb));
        this._beginSection(F, Tb, P);
        this.rate = r; this.stretch = false;
        this.quietUntil = Math.max(this.quietUntil, Tb + this.tailFrames);
        return this._withLoop({
          kind: 'to_direct', whenSec: this._sec(Tb), offsetFrame: P,
          cmds: [
            this._gate(Tb - this.fadeFrames, Tb, 0),
            { op: 'stretchSchedule', atFrame: Tb, active: false },
            { op: 'srcFade', which: 'new', f0: Tb, f1: Tb + this.fadeFrames, v1: 1, v0: 0 },
          ],
        });
      }
      const Tb = this._stretchStartFrame(F);
      const P = Math.floor(this._rawPosAt(Tb));
      this._beginSection(F, Tb, P);
      this.rate = r; this.stretch = true;
      return {
        kind: 'to_stretch', switchSec: this._sec(Tb),
        cmds: [
          { op: 'srcFade', which: 'old', f0: Tb - this.fadeFrames, f1: Tb, v1: 0 },
          { op: 'sourceStop', atFrame: Tb },
          this._sched(Tb, P, r, true),
          this._gate(Tb, Tb + this.fadeFrames, 1),
        ],
      };
    }

    // 切り替え（再生開始・シークを含む）の途中か（P2-3 F4）: 鳴っていて、今の区間がまだ始まっていない（前の区間の音が止まり切る前）。
    // 今の区間が始まる時刻（startFrame）に、前の区間の音は止まり切る（切り替えの計画は全部そう組んである）
    switching(nowSec) {
      return this.state === STATE.PLAYING && this._nowFrame(nowSec) < this.startFrame;
    }

    // 今の区間が曲の終わり（endPos）へ着く ctx のフレーム。playing でなければ null
    // 戻り先がある区間は、曲の終わりに着かない（null）
    endFrame() {
      if (this.state !== STATE.PLAYING || this.loop) return null;
      const remain = Math.max(0, this.endPos - this.pos);
      return this.startFrame + Math.ceil(remain / this.rate - FRAME_EPS);
    }

    // 伸縮の道の終わりの判定（伸縮ノードは終わりを知らせないので、時刻から出す）。100% の道は音源の終わりの知らせ（ended()）。
    // 伸縮の道で、終わりの時刻に着いていれば、stopped・位置 0 にして { cmds }（ゲートを即 0・伸縮ノードを止める）を返す。着いていなければ null
    checkEnd(nowSec) {
      if (this.state !== STATE.PLAYING || !this.stretch) return null;
      const F = this._nowFrame(nowSec);
      const end = this.endFrame();
      if (end === null || F < end) return null;
      const cmds = this._hardSilenceCmds(F);
      this.quietUntil = Math.max(this.quietUntil, F + this.tailFrames);
      this.ended();
      return { cmds };
    }

    _hardSilenceCmds(F) {
      return [this._gate(F, F, 0), { op: 'stretchSchedule', atFrame: F, active: false }];
    }

    // 曲を替える・入れ物を捨てる前に呼ぶ: 伸縮ノードが関わっていれば、今すぐ黙らせる命令（ゲート 0・予定を止める）。関わっていなければ []。状態は替えない
    quiesceCommands(nowSec) {
      const F = this._nowFrame(nowSec);
      return this._stretchInvolvedAt(F) ? this._hardSilenceCmds(F) : [];
    }

    // 伸縮ノードが関わっているか（鳴っていて、今の区間か切り替えの途中の前の区間が伸縮の道）
    stretchInvolved(nowSec) { return this._stretchInvolvedAt(this._nowFrame(nowSec)); }

    // 伸縮の道の先読みを替える（部品の遅れが分かった後。speedLeadSec の値を渡す）
    setStretchLeadSec(sec) {
      if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) throw new RangeError('stretchLeadSec');
      this.stretchLeadFrames = Math.ceil(sec * this.sampleRate);
    }

    // 曲の終わりまで鳴り切った（100% の音源の終わりの知らせ）。stopped・位置 0 になる。playing でなければ false
    ended() {
      if (this.state !== STATE.PLAYING) return false;
      this.state = STATE.STOPPED; this.pos = 0; this.earlier = []; this._syncStopped(); return true;
    }

    // 止める（位置 0）。empty は何もしない（false）。伸縮の道が関わっていれば、止める命令は stopPlan が返す
    stop() {
      if (this.state === STATE.EMPTY) return false;
      this.state = STATE.STOPPED; this.pos = 0; this.earlier = []; this._syncStopped(); return true;
    }

    // stop() に、伸縮の道の絞り・止める命令を付けた版。返り: { changed, cmds }（cmds は伸縮ノードが関わっていた時だけ。絞ってから止める）
    stopPlan(nowSec) {
      if (this.state === STATE.EMPTY) return { changed: false, cmds: [] };
      const F = this._nowFrame(nowSec);
      let cmds = [];
      if (this._stretchInvolvedAt(F)) {
        const z = F + this.fadeFrames;
        cmds = [this._gate(F, z, 0), { op: 'stretchSchedule', atFrame: z, active: false }];
        this.quietUntil = Math.max(this.quietUntil, z + this.tailFrames);
      }
      this.stop();
      return { changed: true, cmds };
    }

    // 伸縮の部品が壊れた時の、その場の一時停止（P2-3 F1）。playing でなければ null。
    // 位置は、壊れた時に画面が示していた位置（_rawPosAt(今)。シーク・再生開始の直後なら、その目標・始めた位置）。速さは 100%・道は 100% の道へ。
    // 曲の終わりに着いていれば、終わりとして扱う（pause と同じ。位置 0・stopped）。返り: { ended }
    faultPause(nowSec) {
      if (this.state !== STATE.PLAYING) return null;
      const F = this._nowFrame(nowSec);
      const reached = this._rawPosAt(F);
      this.earlier = []; this.stretch = false; this.rate = SPEED_UNITY;
      this.quietUntil = Math.max(this.quietUntil, F + this.tailFrames);
      if (reached >= this.endPos) { this.pos = 0; this.state = STATE.STOPPED; this._syncStopped(); return { ended: true }; }
      this.pos = Math.floor(reached); this.state = STATE.PAUSED; this._syncStopped();
      return { ended: false };
    }

    // ---- 区間と繰り返し（P2-4）の操作 ----
    // 鳴っている時の返り: 音の側を合わせる必要があれば { kind:'section', path:'direct'|'stretch', switchSec, offsetFrame, [loop], [cmds] }（今の位置から、新しい戻り先を持つ区間を
    //   先の時刻 switchSec に始める。100% の道は、古い音源を switchSec に止め、新しい音源を switchSec に offsetFrame から始める（loop があれば付ける）。
    //   伸縮の道は、cmds（予定 1 つ）を実行する。ゲートは動かさない）。要らなければ null。
    // 鳴っていて切り替えの途中（switching）の時は null を返し、loopDirty を真にする。途中が終わったら settleLoop(nowSec) を呼ぶ（1 回だけ合わせる）。
    // 鳴っていない時は null（位置が有効な区間の B 以上なら A に直る）。

    // 1 曲の繰り返しの入・切。入・切は empty でも覚える（曲を開いたら効く）
    setRepeat(on, nowSec) {
      this.repeat = !!on;
      return this._realign(nowSec);
    }

    // 「いまの位置を A にする」。frame = いまの位置（positionAt の値。整数に丸める）。B があって B − A が最小の長さ未満なら B を消す（後から置いた A を受ける）
    setMarkA(frame, nowSec) {
      const p = this._markFrame(frame);
      this.markA = p;
      if (this.markB !== null && this.markB - p < this.sectionMinFrames) this.markB = null;
      return this._realign(nowSec);
    }

    // 「いまの位置を B にする」。A があって B − A が最小の長さ未満なら A を消す
    setMarkB(frame, nowSec) {
      const p = this._markFrame(frame);
      this.markB = p;
      if (this.markA !== null && p - this.markA < this.sectionMinFrames) this.markA = null;
      return this._realign(nowSec);
    }

    // 区間を消す（A・B を両方消す。繰り返しの入・切は変えない）
    clearSection(nowSec) {
      this.markA = null; this.markB = null;
      return this._realign(nowSec);
    }

    _markFrame(frame) {
      if (this.state === STATE.EMPTY) throw new MixerError('no_source', '入れ物が無い');
      if (typeof frame !== 'number' || !Number.isFinite(frame)) throw new TypeError('位置は有限の数');
      return Math.min(this.total, Math.max(0, Math.floor(frame)));
    }

    // 印・繰り返しの今の状態（画面の芯が描く）。valid = 区間が有効。a・b は印（無ければ null）
    sectionInfo() {
      return { a: this.markA, b: this.markB, valid: !!this._section(), repeat: this.repeat, minFrames: this.sectionMinFrames };
    }

    // 切り替えの途中に替えた印・繰り返しを、途中が終わった後に 1 回だけ音の側へ合わせる。loopDirty が偽なら null
    settleLoop(nowSec) {
      if (!this.loopDirty) return null;
      return this._realign(nowSec);
    }

    // 望む戻り先と、今の区間の音が持つ戻り先を比べて、合わせる
    _realign(nowSec) {
      if (this.state !== STATE.PLAYING) { this._syncStopped(); return null; }
      const want = this._wantedLoop();
      if (this._sameLoop(want, this.loop)) { this.loopDirty = false; return null; }
      if (this.switching(nowSec)) { this.loopDirty = true; return null; }
      return this._restartSection(want, nowSec);
    }

    // setRate と同じ型: 先の時刻 S の位置 P から、新しい戻り先を持つ区間を始める。画面の位置は途切れない（S までは前の区間の続き）。
    // P が新しい戻り先の b 以上なら a（「B 以上は A」を 1 つの決まりにする）。a より前はそのまま
    _restartSection(want, nowSec) {
      const F = this._nowFrame(nowSec);
      const stretch = this.stretch;
      const S = stretch ? this._stretchStartFrame(F) : F + this.leadFrames;
      let P = Math.floor(this._rawPosAt(S));
      if (want && P >= want.b) P = want.a;
      this._beginSection(F, S, P);
      this.loop = want ? { a: want.a, b: want.b } : null; this.loopDirty = false;
      if (stretch) return { kind: 'section', path: 'stretch', switchSec: this._sec(S), offsetFrame: P, cmds: [this._sched(S, P, this.rate, true)] };
      return this._withLoop({ kind: 'section', path: 'direct', switchSec: this._sec(S), offsetFrame: P });
    }
  }

  Transport.SECTION_DEFAULTS = SECTION_DEFAULTS;

  // ---- Web Audio の層 ----
  class StemMixer {
    // サンプルレートは WAV から決まる（読み込みの返りの sampleRate）。ここに数を直書きしない。
    static createContext(sampleRate) { return new AudioContext({ sampleRate }); }

    // opts.destination : 出口の部品（省略で ctx.destination）。M4 は写し取りの部品を渡す
    // opts.startLeadSec: 省略で DEFAULTS.startLeadSec
    // opts.onStateChange(state, reason): 状態が替わるたびに呼ぶ。reason は 'play'・'pause'・'ended'・'source'・'clear'・'stop'、
    //   と、伸縮の道の用意が済んだ・失敗した時の 'speed_ready'・'speed_failed'（state は Transport の状態のまま）
    // 伸縮の道（P2-3）の入口（どれも省略できる。省略した時の動きは、足す前と同じ）:
    // opts.createStretch(ctx, options) : 伸縮の部品を作る口（部品を返す・または返す約束）。製品は大域の SignalsmithStretch、試験は模型の工場。渡されない時は、大域の SignalsmithStretch と AudioWorklet が在ればそれを使う（無ければ速さは使えない）。関数でない物が渡された時、速さは使えない
    // opts.speedOpts   : Transport の速さの設定の上書き（SPEED_DEFAULTS と同じ名前。試験用の forceStretchAtUnity もここ）
    // opts.stretchPrep : 用意の設定の上書き { chunkSec, configure }（STRETCH_PREP_DEFAULTS）
    // opts.yieldTurn() : 用意で区切りの間に譲る口（約束を返す）。省略で setTimeout(0)。試験が、処理の順を制御するために渡す
    // opts.onSpeedChange(reason, info): 速さの表示が替わる時に呼ぶ（reason は 'preparing'・'ready'・'changed'・'failed'。info は speedInfo()）。省略できる
    // opts.timer       : { set(fn, ms) → 印, clear(印) }。伸縮の道の終わりを見張る時計。省略で setTimeout。試験が、時刻を制御するために渡す
    // opts.prepTimer   : 同じ形。伸縮の道の用意の時間の上限（stretchPrep.timeoutSec）を数える時計。省略で setTimeout。試験が渡す
    constructor(ctx, opts) {
      const o = opts || {};
      this.ctx = ctx;
      this.transport = new Transport(ctx.sampleRate, o.startLeadSec === undefined ? DEFAULTS.startLeadSec : o.startLeadSec, o.speedOpts);
      this.onStateChange = o.onStateChange || null;
      // 渡されなければ製品の部品（大域の SignalsmithStretch）。渡された物が関数でなければ「使えない」
      this._createStretch = typeof o.createStretch === 'function' ? o.createStretch : (o.createStretch === undefined ? defaultCreateStretch(ctx) : null);
      this._onSpeedChange = typeof o.onSpeedChange === 'function' ? o.onSpeedChange : null;
      this._shownRate = SPEED_UNITY;    // 画面へ知らせた速さ（切り替えの途中で故障して戻った時に、見えなかった変化を知らせない）
      this._wantedRate = SPEED_UNITY;   // 最後に選ばれた速さ（用意の間は、予定した速さ（transport.rate）と違ってよい）
      this._retries = 0;                // この曲での、用意のやり直しの回数
      this._prepOpts = Object.assign({}, STRETCH_PREP_DEFAULTS, o.stretchPrep || {});
      this._yieldTurn = typeof o.yieldTurn === 'function' ? o.yieldTurn : function () { return new Promise(function (resolve) { setTimeout(resolve, 0); }); };
      // 用意の持ち物。_prepGen は、曲を替える・捨てる・用意の試行を始める・用意を途中で打ち切る（時間の上限・用意中の故障）たびに増える番号（古い試行の結果を捨てる印）。
      // _stretchNode・_stretchGate は M2b が使うつなぎの部品（つなぐ前・失敗した後・曲を替えた後は null。用意の途中でも、つないだ後は入っている）
      if (this._prepOpts.chunkSec !== null && (!(this._prepOpts.chunkSec > 0) || !Number.isFinite(this._prepOpts.chunkSec))) throw new RangeError('stretchPrep.chunkSec');
      this._speedOpts = o.speedOpts || null;
      this._prepGen = 0;
      this._prepState = this._createStretch ? SPEED_PREP.IDLE : SPEED_PREP.UNAVAILABLE;
      this._prepPromise = null;
      this._prepResolve = null;
      this._prepError = null;
      if (!(this._prepOpts.timeoutSec > 0) || !Number.isFinite(this._prepOpts.timeoutSec)) throw new RangeError('stretchPrep.timeoutSec');
      this._prepTimer = o.prepTimer || DEFAULT_TIMER;   // 用意の時間の上限を数える時計（終わりの見張りの時計とは別。試験が差し替える）
      this._prepTimerHandle = null;
      this._stretchNode = null;
      this._stretchGate = null;
      this._buffer = null;
      this._src = null;
      // 道の切り替えの時だけ使う物（100% のままなら、どれも作られない・触られない）:
      //   _srcGain = いまの音源（_src）と ChannelSplitter の間に挟んだ GainNode（絞りに使う）。_dying = 止める予定を持つ古い音源 [{ src, gain, stopFrame }]
      //   _timer = 伸縮の道の終わりを見張る時計。_endTimer = 待っている最中の印
      this._srcGain = null;
      this._dying = [];
      // _tail = 止める時刻が先にある音源のうち、_dying に入らない物（_retireCurrent や 100% の側の止め方が _src から外した物）[{ src, gain }]。
      //   止まるまで持っておき、曲替え・閉じる・故障の一時停止で今すぐ止めて外す（_dying とは別: _dying の有無は、止め方の道を選ぶ条件に使われているため）
      this._tail = [];
      this._timer = o.timer || DEFAULT_TIMER;
      this._endTimer = null;   // 終わりの見張りと、切り替えの途中の待ちを、1 本の時計で兼ねる（_armEnd）
      // 切り替えの途中に来た速さの選び（最後の 1 つ。null = 待っていない）。途中が終わったら 1 回だけ切り替える（_settleSwitch）
      this._pendingRate = null;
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
    // 伸縮の道は終わりの知らせが無いので、ここでも終わりの時刻を見る（100% の道では何もしない）
    positionFrames() { this._checkEnd(); return this.transport.positionAt(this.ctx.currentTime); }
    positionSeconds() { return this.positionFrames() / this.ctx.sampleRate; }

    _emit(reason) { if (this.onStateChange) this.onStateChange(this.transport.state, reason); }

    // 止まっていない音源があれば、at の時刻に止めて外す（at が無ければ今すぐ）
    _retire(src, atSec) {
      if (!src) return;
      src.onended = () => { try { src.disconnect(); } catch (e) { /* もう外れている */ } };
      try { if (atSec === undefined) src.stop(); else src.stop(atSec); } catch (e) { /* 始まる前でも止められる。二重の停止は無視 */ }
    }

    // fadeInFrom: 数を渡すと、音源の出口に GainNode を挟み、その値（0）から始める（伸縮の道から 100% の道へ戻る時の、音源の入口の絞り）。省略なら今までどおり、直につなぐ
    // loop: { a, b }（整数フレーム）を渡すと、音源に loop・loopStart・loopEnd（秒）を付ける（Transport の返りの loop）。省略・null なら loop には触らない（今まで通り）
    _startSource(whenSec, offsetFrame, fadeInFrom, loop) {
      const src = this.ctx.createBufferSource();
      src.buffer = this._buffer;
      if (loop) { src.loop = true; src.loopStart = loop.a / this.ctx.sampleRate; src.loopEnd = loop.b / this.ctx.sampleRate; }
      let gain = null;
      if (fadeInFrom === undefined) src.connect(this._splitter);
      else { gain = this._makeSwitchGain(fadeInFrom); src.connect(gain); gain.connect(this._splitter); }
      src.onended = () => {
        try { src.disconnect(); } catch (e) { /* もう外れている */ }
        if (gain) { try { gain.disconnect(); } catch (e) { /* もう外れている */ } }
        // 今の音源が自然に鳴り切ったときだけ、終わりとして扱う（止めた・替えた音源の知らせは無視）
        if (this._src === src && this.transport.ended()) { this._src = null; this._srcGain = null; this._settleSwitch(); this._emit('ended'); }
      };
      src.start(whenSec, offsetFrame / this.ctx.sampleRate);
      this._src = src;
      this._srcGain = gain;
    }

    // ---- 伸縮の道（P2-3 M2b-1）: Transport が返す命令の列を、実際の部品に当てる ----
    // 道の切り替えの時だけ、音源と ChannelSplitter の間に挟む GainNode（8 チャンネルを保つ設定。8 本が 2 本へ混ぜ落とされない）
    _makeSwitchGain(v) {
      const g = this.ctx.createGain();
      g.channelCount = TOTAL_CHANNELS; g.channelCountMode = 'explicit'; g.channelInterpretation = 'discrete';
      if (v !== 1) g.gain.value = v;
      return g;
    }

    // いまの音源（_src）の出口を GainNode 越しにする（まだなら、つなぎ替える。同じ turn の中のつなぎ替えなので音は途切れない）
    _ensureSrcGain() {
      if (!this._src) return null;
      if (this._srcGain) return this._srcGain;
      const g = this._makeSwitchGain(1);
      try { this._src.disconnect(this._splitter); } catch (e) { /* もう外れている */ }
      this._src.connect(g); g.connect(this._splitter);
      this._srcGain = g;
      return g;
    }

    // 部品のパラメータを「f0 の値を保ち、f1 までに v1 へ直線」で替える（f0 = f1 なら f0 で即 v1）。f0 が今より前なら、今から
    _rampParam(param, f0, f1, v1) {
      const sr = this.ctx.sampleRate;
      const now = Math.round(this.ctx.currentTime * sr);
      const a = Math.max(f0, now); const b = Math.max(f1, a);
      param.cancelAndHoldAtTime(a / sr);
      if (b > a) param.linearRampToValueAtTime(v1, b / sr); else param.setValueAtTime(v1, a / sr);
    }

    // 命令の列を、配列の順に当てる（命令を当てる所は、ここ 1 か所）。時刻は整数フレーム。入力の位置は秒へ直して部品へ渡す
    // 伸縮の部品への命令が投げたら、残りの命令は当てきってから、_speedFault へ渡す（伸縮が音に関わっていれば、その場で一時停止）。quiet = true は、曲を替える前に黙らせる時: 投げても何もしない
    _applyCmds(cmds, quiet) {
      const sr = this.ctx.sampleRate;
      const parts = this.stretchParts();
      let fault = null;
      for (const c of cmds) {
        if (c.op === 'stretchSchedule') {
          if (!parts) continue;
          try {
            // 鳴らす予定には、戻り先を必ず明示する（部品は書かなかった項目を前の予定から引き継ぐので、戻り無しは 0・0 と書いて前の戻りを消す）
            if (c.active) parts.node.schedule({ output: c.atFrame / sr, active: true, input: c.input / sr, rate: c.rate, loopStart: c.loop ? c.loop.a / sr : 0, loopEnd: c.loop ? c.loop.b / sr : 0 });
            else parts.node.schedule({ output: c.atFrame / sr, active: false });
          } catch (e) { if (!fault) fault = e; }
        } else if (c.op === 'gate') {
          if (parts) { try { this._rampParam(parts.gate.gain, c.f0, c.f1, c.v1); } catch (e) { if (!fault) fault = e; } }
        } else if (c.op === 'srcFade') {
          // old = いま鳴っている音源（出口を GainNode 越しにして絞る）。new = 道の切り替えで始めた音源（作った時から GainNode 越し）
          const g = c.which === 'old' ? this._ensureSrcGain() : this._srcGain;
          if (g) this._rampParam(g.gain, c.f0, c.f1, c.v1);
        } else if (c.op === 'sourceStop') {
          this._retireToStop(c.atFrame);
        }
      }
      if (fault && !quiet) this._speedFault(fault);
    }

    // 知らせの口が投げても、呼んだ側の作業は変えない（故障の後始末・用意の後の切り替えは、知らせの出来で止めない）
    _emitSafe(reason) { try { this._emit(reason); } catch (e) { /* 知らせの失敗 */ } }

    // 速さの表示が替わる知らせ（opts.onSpeedChange(reason, speedInfo())）。reason: 'preparing'（用意を始めた）・'ready'（使える）・'changed'（切り替えを予定した速さが替わった。音が替わる時刻より先でよい）・'failed'（使えない）。投げても続ける
    // 知らせ（onStateChange・onSpeedChange）を受けた側は、その場（同期）で、このミキサーの操作（setSource・clear・setSpeed・play・pause・stop・seek）を呼ばない決まり。
    // 画面（ui_core.js）は、知らせを受けたら状態を読み直して描くだけ。知らせの先から操作したい時は、次の区切り（setTimeout など）へ送る
    _speedNote(reason) {
      if (!this._onSpeedChange) return;
      try { this._onSpeedChange(reason, this.speedInfo()); } catch (e) { /* 知らせの失敗 */ }
    }

    // Transport が返した速さの切り替えの計画を当てる（100% → 伸縮・伸縮 → 100%・伸縮 → 伸縮）。速さを替える全部の入口がこれを通る
    _applyRatePlan(plan) {
      if (!plan) return;
      if (plan.kind === 'to_direct') {
        // 止める予定がこの入りより後に残っている古い 100% の音源があれば、入りの終わりまでに絞って止める（止める時刻の前倒し）。
        // 切り替えの途中の選びは待たせるので（_switchTo）、速さの選びからここへ来る時には、古い音源はもう止まっている
        const fadeIn = plan.cmds.find((c) => c.op === 'srcFade' && c.which === 'new');
        this._cutDying(fadeIn.f1, fadeIn.f0);
        this._startSource(plan.whenSec, plan.offsetFrame, fadeIn.v0, plan.loop);
      }
      this._applyCmds(plan.cmds);
    }

    // 用意が済んでいる時に、速さを r にする。投げない（部品が投げたら _speedFault が片付けて UNAVAILABLE を返す）
    // 切り替えの途中なら、重ねて始めずに最後に選ばれた速さを覚えて PENDING（途中が終わった所で _settleSwitch が 1 回だけ切り替える）。用意が済んだ時の切り替えもここを通る
    _switchTo(r) {
      const t = this.transport;
      if (t.switching(this.ctx.currentTime)) {
        this._pendingRate = r;
        this._armEnd();
        return SPEED_RESULT.PENDING;
      }
      this._pendingRate = null;
      try {
        this._applyRatePlan(t.setRate(r, this.ctx.currentTime));
      } catch (e) {
        this._speedFault(e);
        return SPEED_RESULT.UNAVAILABLE;
      }
      if (this._prepState !== SPEED_PREP.READY) return SPEED_RESULT.UNAVAILABLE;   // 命令を当てる途中で故障が見つかり、もう 100% へ戻っている
      this._armEnd();
      if (t.rate !== this._shownRate) { this._shownRate = t.rate; this._speedNote('changed'); }
      return SPEED_RESULT.APPLIED;
    }

    // 伸縮の部品の故障（P2-3 F1。入口は命令が投げた・processorerror・終わりを見る所のどれでも、終わりの状態は次の 2 つのどちらか 1 つ）。
    //   - 伸縮が音に関わっている（鳴っていて、今の区間か切り替えの途中の前の区間が伸縮の道。再生開始・シークの命令の途中を含む）:
    //     その場で一時停止する。全部の音（いまの音源・止める予定の古い音源・伸縮の部品）を今すぐ黙らせて外す。位置は壊れた時に画面が示していた位置、速さは 100%
    //   - 関わっていない（止まっている・一時停止中・100% の定常）: 部品だけを外す。再生の状態と位置は変えない
    // どちらも 'failed'（速さは使えない）。部品はもう信用しないので、命令は当てずに（つなぎの部品を外して）黙らせる。2 回目の知らせは何もしない
    _speedFault(err) {
      const node = this._stretchNode; const gate = this._stretchGate;
      if (!node && !gate) return;   // もう片付いている（2 回目の知らせ）
      this._stretchNode = null; this._stretchGate = null;
      this._pendingRate = null;   // 待っていた切り替えは捨てる（速さは 100%）
      this._prepState = SPEED_PREP.FAILED;
      this._prepError = err;
      this._prepPromise = null;
      this._prepResolve = null;
      this._wantedRate = SPEED_UNITY;
      const t = this.transport;
      const now = this.ctx.currentTime;
      let paused = null;
      if (t.stretchInvolved(now)) {
        this._silenceAllSources();
        paused = t.faultPause(now);
      } else if (t.state !== STATE.PLAYING) {
        t.rate = SPEED_UNITY;   // 止まっている間に選ばれていた速さは使えなくなった（再生中は、100% の定常なので既に 1）
      }
      this._disposeStretchParts(node, gate);
      try { this._armEnd(); } catch (e) { /* 時計が使えなくても続ける */ }
      if (t.rate !== this._shownRate) { this._shownRate = t.rate; this._speedNote('changed'); }
      if (paused && paused.ended) this._emitSafe('ended');
      this._emitSafe('speed_failed');   // 一時停止した時は、状態 paused（曲の終わりなら stopped）でこの知らせが 1 回出る
      this._speedNote('failed');
    }

    // 故障の一時停止: 鳴っている音源と止める予定の古い音源の全部を、今すぐ止めて外す
    _silenceAllSources() {
      this._dropSwitchState();
      const src = this._src;
      this._src = null;
      if (src) {
        this._retire(src);
        try { src.disconnect(); } catch (e) { /* もう外れている */ }
      }
    }

    // 曲を替える・入れ物を捨てる前: 伸縮の部品が鳴っていれば、今すぐ黙らせる（ゲート 0・予定を止める）。投げても続ける
    _silenceStretch() {
      if (!this.stretchParts()) return;
      try { this._applyCmds(this.transport.quiesceCommands(this.ctx.currentTime), true); } catch (e) { /* 捨てる側 */ }
    }

    // いまの音源を atFrame に止める予定にして、_src から外す（止まるまで _dying に残す。一時停止・曲替えで、まだ鳴っていれば切れる）
    _retireToStop(atFrame) {
      const src = this._src; const gain = this._srcGain;
      this._src = null; this._srcGain = null;
      if (!src) return;
      this._retire(src, atFrame / this.ctx.sampleRate);
      const rec = { src, gain, stopFrame: atFrame };
      this._dying.push(rec);
      src.onended = () => {
        try { src.disconnect(); } catch (e) { /* もう外れている */ }
        if (gain) { try { gain.disconnect(); } catch (e) { /* もう外れている */ } }
        this._dying = this._dying.filter((r) => r !== rec);
      };
    }

    // 止める時刻が先にある音源を外して、止まるまで _tail に持つ（止まったら外れる）。atSec が無い（今すぐ止める）なら、持たない
    _retireTail(src, gain, atSec) {
      if (!src) return;
      this._retire(src, atSec);
      if (atSec === undefined) return;
      const rec = { src, gain };
      this._tail.push(rec);
      src.onended = () => {
        try { src.disconnect(); } catch (e) { /* もう外れている */ }
        if (gain) { try { gain.disconnect(); } catch (e) { /* もう外れている */ } }
        this._tail = this._tail.filter((r) => r !== rec);
      };
    }

    // 止める予定が stopFrame より後の古い音源を、stopFrame までに絞って止める（絞りの始めは fadeFrom。省略で stopFrame の絞りの長さ前）
    // 切り替えの途中に来た速さの選びは待たせる（_switchTo。F4）ので、100% へ戻る入口が来る時には、前の切り替えの古い音源はもう止まっている（交差の相手は伸縮のゲートの絞りだけ）。
    // ここで古い音源に当たるのは、一時停止・停止・シークが切り替えの途中に来た時
    _cutDying(stopFrame, fadeFrom) {
      const sr = this.ctx.sampleRate;
      for (const rec of this._dying) {
        if (rec.stopFrame <= stopFrame) continue;
        if (rec.gain) this._rampParam(rec.gain.gain, fadeFrom === undefined ? stopFrame - this.transport.fadeFrames : fadeFrom, stopFrame, 0);
        try { rec.src.stop(stopFrame / sr); } catch (e) { /* 二重の停止は無視 */ }
        rec.stopFrame = stopFrame;
      }
    }

    // いまの音源（_src）を stopFrame に止める。GainNode 越しなら絞ってから（fadeFrom から）止める。_src から外す。GainNode は、音源が止まったら外す
    _retireCurrent(stopFrame, fadeFrom) {
      const src = this._src; const gain = this._srcGain;
      this._src = null; this._srcGain = null;
      if (!src) return;
      if (gain) {
        this._rampParam(gain.gain, fadeFrom === undefined ? stopFrame - this.transport.fadeFrames : fadeFrom, stopFrame, 0);
      }
      this._retireTail(src, gain, stopFrame / this.ctx.sampleRate);   // 止まるまで _tail に持つ（曲替え・閉じるで今すぐ止める）
    }

    // 曲を替える・入れ物を捨てる時の、道の切り替えの持ち物の後片付け（この段が作った物だけ。伸縮の部品そのものを黙らせるのは、次の段の仕事）。
    // 止める予定の古い音源は今すぐ止め、GainNode は外し、終わりの見張りは止める
    _dropSwitchState() {
      this._pendingRate = null;   // 曲替え・閉じる・故障: 待っていた切り替えは捨てる
      if (this._endTimer !== null) { this._timer.clear(this._endTimer); this._endTimer = null; }
      for (const rec of this._dying) {
        try { rec.src.stop(); } catch (e) { /* 二重の停止は無視 */ }
        try { rec.src.disconnect(); } catch (e) { /* もう外れている */ }
        if (rec.gain) { try { rec.gain.disconnect(); } catch (e) { /* もう外れている */ } }
      }
      this._dying = [];
      for (const rec of this._tail) {
        try { rec.src.stop(); } catch (e) { /* 二重の停止は無視 */ }
        try { rec.src.disconnect(); } catch (e) { /* もう外れている */ }
        if (rec.gain) { try { rec.gain.disconnect(); } catch (e) { /* もう外れている */ } }
      }
      this._tail = [];
      if (this._srcGain) { try { this._srcGain.disconnect(); } catch (e) { /* もう外れている */ } }
      this._srcGain = null;
    }

    // 伸縮の道の終わりの見張り（伸縮ノードは終わりを知らせない）。時刻になったら _checkEnd を呼ぶ。再生の中身が替わるたびに掛け直す
    // 切り替えの途中に来た速さの選びも、ここで 1 本の時計に載せる（途中の終わりの時刻）。再生の中身が替わる入口は全部ここを通るので、
    // 一時停止・停止・曲の終わりで途中が無くなった時の、待っていた切り替えの片付け（_settleSwitch）もここで行う
    _armEnd() {
      // 時刻は 1 回だけ読み、待ちの片付けと時計の掛け方に同じ値を使う（2 回読むと、その間に途中の終わりをまたいだ時に、待ちが消費されず時計も掛からない）
      const now = this.ctx.currentTime;
      this._settleSwitch(now);
      if (this._endTimer !== null) { this._timer.clear(this._endTimer); this._endTimer = null; }
      const t = this.transport;
      if (t.state !== STATE.PLAYING) return;
      const sr = this.ctx.sampleRate;
      let ms = null;
      if (t.stretch) { const e = t.endFrame(); if (e !== null) ms = (e / sr - now) * 1000; }   // 戻り先がある間は終わりに着かない（null）ので、終わりの時計は掛けない
      if (this._pendingRate !== null || t.loopDirty) {   // 待ち（速さ・区間）が残っている＝ now の時点で途中。途中の終わりに時計を掛ける
        const w = (t.startFrame / sr - now) * 1000;
        ms = ms === null ? w : Math.min(ms, w);
      }
      if (ms === null) return;
      ms = Math.max(END_CHECK_MIN_MS, ms);
      this._endTimer = this._timer.set(() => {
        this._endTimer = null;
        this._checkEnd();
        this._armEnd();
      }, ms);
    }

    // 待っている切り替えがあり、切り替えの途中でなくなっていたら、1 回だけ切り替える（止まっていれば、速さだけ最後に選ばれた値にする）。待っていなければ何もしない
    // nowSec: 呼び手が読んだ時刻（省略なら、ここで読む）
    // 区間の待ち（Transport の loopDirty）が先、速さの待ちが後（区間の始め直しで、また途中になる。速さは、その途中が終わった所で 1 回だけ切り替わる）
    _settleSwitch(nowSec) {
      const now = nowSec === undefined ? this.ctx.currentTime : nowSec;
      const t = this.transport;
      if (t.loopDirty && !t.switching(now)) {
        const plan = t.settleLoop(now);
        if (plan) this._applySection(plan);
      }
      const r = this._pendingRate;
      if (r === null || t.switching(now)) return;
      this._pendingRate = null;
      if (this.stretchParts()) this._switchTo(r);
    }

    // 伸縮の道が、曲の終わりの時刻に着いていれば、止めて 'ended' を 1 回出す。着いていなければ何もしない（false）
    _checkEnd() {
      const plan = this.transport.checkEnd(this.ctx.currentTime);
      if (!plan) return false;
      this._applyCmds(plan.cmds);
      this._settleSwitch();
      if (this._endTimer !== null) { this._timer.clear(this._endTimer); this._endTimer = null; }
      this._emit('ended');
      return true;
    }

    // 読み込みの返り（{ buffer, frames, sampleRate }）を入れる。鳴っていたら止める。状態は stopped・位置 0。
    // 音量の値は引き継ぐ。サンプルレートが文脈と違えば投げる（呼び手が文脈を作り直す）。
    setSource(loaded) {
      if (!loaded || !loaded.buffer) throw new TypeError('loaded.buffer が要る');
      if (loaded.sampleRate !== this.ctx.sampleRate) {
        throw new MixerError('rate_mismatch', '文脈 ' + this.ctx.sampleRate + ' と入れ物 ' + loaded.sampleRate + ' が違う');
      }
      if (loaded.buffer.numberOfChannels !== TOTAL_CHANNELS) throw new MixerError('bad_channels', '入れ物が 8 チャンネルでない');
      this._silenceStretch();   // 伸縮の部品が鳴っていれば、外す前に黙らせる（検査を通った後だけ）
      this._dropSwitchState();
      const old = this._src;
      this._src = null;
      this._retire(old);
      this._resetSpeedPrep();   // 検査を通った後でだけ（投げた時は、用意の途中の物に触らない）。前の曲の用意は、ここで捨てる
      this._buffer = loaded.buffer;
      this.transport.load(loaded.frames);
      this._emit('source');
    }

    // 入れ物を捨てる（empty へ）。鳴っていたら止める。サンプルレートが変わって作り直す時も、呼び手（ui_core）が先にこれを呼ぶ
    clear() {
      this._silenceStretch();
      this._dropSwitchState();
      const old = this._src;
      this._src = null;
      this._retire(old);
      this._resetSpeedPrep();
      this._buffer = null;
      this.transport.clear();
      this._emit('clear');
    }

    // ---- 伸縮の道の用意（P2-3 M2a）----
    // 速さを使えるか（部品を作る口が渡されているか）
    get speedSupported() { return this._createStretch !== null; }
    // 用意の状態: 'unavailable'（口が無い）・'idle'（まだ）・'preparing'（用意中）・'ready'（済み）・'failed'（失敗）。曲を替えると、口が在れば 'idle' に戻る
    get speedPrepState() { return this._prepState; }
    // 用意が失敗した時の例外（失敗でなければ null）
    get speedPrepError() { return this._prepError; }
    // M2b が使う、つなぎの部品 { node: 伸縮の部品, gate: 8 チャンネルのゲート（GainNode）}。部品をつなぐ前・失敗した後・曲を替えた後は null。用意の途中でも、つないだ後は部品を返す（用意の間は速さが 1 のままなので、鳴らす命令は出ない）。
    // 配線: node → gate → ChannelSplitter（ここから後ろは 100% の道と同じ）。ゲートの値は 0 から始まる（鳴らすのは M2b の命令）
    stretchParts() {
      return this._stretchNode && this._stretchGate ? { node: this._stretchNode, gate: this._stretchGate } : null;
    }

    // 部品を捨てる（失敗しても続ける。もう外れている・片方しか作っていない時のため）
    _disposeStretchParts(node, gate) {
      if (node) {
        try { const r = node.dropBuffers(); if (r && typeof r.catch === 'function') r.catch(function () { /* 捨てる側。結果は要らない */ }); } catch (e) { /* 捨てる側 */ }
        try { if (gate) node.disconnect(gate); else node.disconnect(); } catch (e) { /* もう外れている */ }
      }
      if (gate) { try { gate.disconnect(this._splitter); } catch (e) { /* もう外れている */ } }
    }

    // 曲を替える・捨てる時: 用意した物と用意中の作業を捨てる（世代の印を進める。用意中の作業は、次に目を覚ました所で止まる）
    _resetSpeedPrep() {
      this._prepGen++;
      this._clearPrepTimer();
      // 前に返した prepareSpeed() の約束は、用意の各待ち（工場・configure・latency・addBuffers）が返らなくても、ここで 'stale' で終わらせる（F3 [6]）
      const pending = this._prepResolve;
      this._prepResolve = null;
      if (pending) pending(PREP_STALE);
      const node = this._stretchNode; const gate = this._stretchGate;
      this._stretchNode = null; this._stretchGate = null;
      this._disposeStretchParts(node, gate);
      this._prepPromise = null;
      this._prepError = null;
      this._wantedRate = SPEED_UNITY;   // 新しい曲は、いつもの速さ・用意のやり直しも数え直し
      this._shownRate = SPEED_UNITY;
      this._retries = 0;
      if (this._createStretch) this._prepState = SPEED_PREP.IDLE;
    }

    // 伸縮の道を用意する（速さを初めて使う時に呼ぶ。曲を開いただけでは呼ばれない）。返す約束は、次のどれかで終わる（投げない）:
    //   'ready' 済み／'failed' 失敗／'unavailable' 口が無い／'empty' 入れ物が無い／'stale' 用意の途中で曲が替わった（捨てた）
    // 用意の間は、100% の道（再生・一時停止・シーク・音量）は触らない。用意が済む・失敗すると onStateChange(state, 'speed_ready' | 'speed_failed') を 1 回出す。区間・繰り返しの口（setRepeat・setMarkA・setMarkB・clearSection）の後は onStateChange(state, 'section') を 1 回出す（画面が sectionInfo() を読み直す）。
    // 済んだ時に、選ばれている速さ（setSpeed が覚えた値）がいまの速さと違えば、そこで切り替える（鳴っていれば、100% の道から伸縮の道へ）。直に呼んだだけなら、選ばれた速さは 100% のままなので切り替えない。
    // 用意中に呼ばれたら同じ約束を返す。済んだ・失敗した後は、その結果をすぐ返す（ここを直に呼んでも、失敗はその曲の間は繰り返さない。やり直しは、setSpeed が別の値で呼ばれた時の 1 回だけ。曲を替えると、また用意できる）
    prepareSpeed() {
      if (!this._createStretch) return Promise.resolve(SPEED_PREP.UNAVAILABLE);
      if (this.transport.state === STATE.EMPTY) return Promise.resolve(PREP_EMPTY);
      if (this._prepState === SPEED_PREP.PREPARING) return this._prepPromise;
      if (this._prepState === SPEED_PREP.READY) return Promise.resolve(SPEED_PREP.READY);
      if (this._prepState === SPEED_PREP.FAILED) return Promise.resolve(SPEED_PREP.FAILED);
      this._prepState = SPEED_PREP.PREPARING;
      this._prepError = null;
      // 用意の作業（_runPrep）と、時間の上限の見張りを競わせる。部品の処理が途中で止まって約束が返らなくても、上限で失敗として終わる
      // 試行ごとに新しい世代を使う（知らせの先でやり直された時に、古い試行の後始末が新しい試行の時計・状態・知らせに触らないため。F3 [7]）
      const gen = ++this._prepGen;
      const run = this._runPrep(gen);
      this._prepPromise = new Promise((resolve) => {
        this._prepResolve = resolve;   // 用意中の processorerror が、約束を今すぐ終わらせる口
        this._prepTimerHandle = this._prepTimer.set(() => {
          this._prepTimerHandle = null;
          resolve(this._prepTimedOut(gen));
        }, this._prepOpts.timeoutSec * MS_PER_SEC);
        run.then((outcome) => { if (gen === this._prepGen) this._clearPrepTimer(); resolve(outcome); });
      });
      return this._prepPromise;
    }

    _clearPrepTimer() {
      if (this._prepTimerHandle === null) return;
      try { this._prepTimer.clear(this._prepTimerHandle); } catch (e) { /* 時計が使えなくても続ける */ }
      this._prepTimerHandle = null;
    }

    // 時間の上限に着いた時。まだ同じ曲の同じ用意が続いていれば、用意の失敗と同じ扱いにする（100% のまま鳴り続け、使えない。やり直しは 1 回）。
    // 用意の作業は世代を進めて古くし、次に目を覚ました所で自分の持ち物を片付けて終わらせる
    _prepTimedOut(gen) { return this._prepAbort(gen, new Error('prep_timeout')); }

    // 用意の途中の失敗（時間の上限・用意中の部品の processorerror）。同じ曲の同じ用意が続いていれば、用意の失敗と同じ扱いにして FAILED を返す。そうでなければ PREP_STALE
    _prepAbort(gen, err) {
      if (gen !== this._prepGen || this._prepState !== SPEED_PREP.PREPARING) return PREP_STALE;
      const mine = ++this._prepGen;
      this._clearPrepTimer();
      const node = this._stretchNode; const gate = this._stretchGate;
      this._stretchNode = null; this._stretchGate = null;
      this._disposeStretchParts(node, gate);
      this._prepState = SPEED_PREP.FAILED;
      this._prepError = err;
      this._wantedRate = this.transport.rate;   // 選ばれた速さにはならない（100% のまま鳴り続ける）
      this._emitSafe('speed_failed');
      // 最初の知らせの先で曲替え・やり直しが起きていたら、続きの知らせは出さない（新しい状態を付けない）
      if (mine === this._prepGen) this._speedNote('failed');
      return SPEED_PREP.FAILED;
    }

    async _runPrep(gen) {
      const ctx = this.ctx;
      const buffer = this._buffer;
      const po = this._prepOpts;
      const current = () => gen === this._prepGen;
      let node = null; let gate = null;
      // 自分の持ち物だけを片付けて、古い用意として終わる（新しい曲の用意の部品には触らない）
      const bail = () => { this._disposeStretchParts(node, gate); return PREP_STALE; };
      let outcome;
      try {
        await Promise.resolve();   // 呼んだ側へ戻ってから始める（失敗の知らせも、呼びの中では出ない）
        node = await this._createStretch(ctx, Object.assign({}, STRETCH_NODE_OPTIONS, { outputChannelCount: [TOTAL_CHANNELS] }));
        if (!current()) return bail();
        // ゲート: 8 チャンネルを 2 本へ混ぜ落とさない設定。値 0 から始める（鳴らさない）。つなぐのは ChannelSplitter の手前
        gate = ctx.createGain();
        gate.channelCount = TOTAL_CHANNELS; gate.channelCountMode = 'explicit'; gate.channelInterpretation = 'discrete';
        gate.gain.value = 0;
        node.connect(gate);
        gate.connect(this._splitter);
        this._stretchNode = node; this._stretchGate = gate;
        // 部品の処理が壊れた時（外した部品・前の曲の部品の知らせは見ない）:
        //   用意中なら、用意の失敗にする（後から用意の処理が成功で返っても使えるにしない。時間切れも待たない。100% の再生には触らない）
        //   用意済みなら、_speedFault（伸縮が音に関わっていれば、その場で一時停止）
        try {
          node.onprocessorerror = () => {
            if (this._stretchNode !== node) return;
            if (this._prepState === SPEED_PREP.PREPARING) {
              const r = this._prepAbort(gen, new Error('processorerror'));
              const resolve = this._prepResolve;
              this._prepResolve = null;
              if (r === SPEED_PREP.FAILED && resolve) resolve(r);   // 失敗の知らせは _prepAbort が 1 回出す
            } else if (this._prepState === SPEED_PREP.READY) this._speedFault(new Error('processorerror'));
          };
        } catch (e) { /* 設定できない部品でも続ける */ }
        await node.configure(Object.assign({}, po.configure));
        if (!current()) return bail();
        // 部品の遅れが分かったら、伸縮の道の先読みを替える（遅れより先に予定する。T1 の setStretchLeadSec）
        const latency = typeof node.latency === 'function' ? await node.latency() : null;
        if (!current()) return bail();
        if (typeof latency === 'number' && Number.isFinite(latency) && latency >= 0) {
          this.transport.setStretchLeadSec(speedLeadSec(latency, this._speedOpts));
        }
        // 曲の音を区切って渡す。区切りごとに譲って（画面を止めない）、曲が替わっていたら止める
        const total = buffer.length;
        const chunkFrames = Math.max(1, po.chunkSec === null ? total : Math.ceil(po.chunkSec * ctx.sampleRate));   // null は、曲の全部を 1 回で（STRETCH_PREP_DEFAULTS の注記）
        for (let a = 0; a < total; a += chunkFrames) {
          await this._yieldTurn();
          if (!current()) return bail();
          const b = Math.min(total, a + chunkFrames);
          const arrays = [];
          for (let c = 0; c < TOTAL_CHANNELS; c++) arrays.push(buffer.getChannelData(c).slice(a, b));
          // 複写した配列を転送する（所有権が部品へ移る。曲の音そのもの（buffer）は 100% の道のために残る）
          await node.addBuffers(arrays, arrays.map((x) => x.buffer));
          if (!current()) return bail();
        }
        this._prepState = SPEED_PREP.READY;
        outcome = SPEED_PREP.READY;
      } catch (e) {
        if (!current()) return bail();
        this._disposeStretchParts(node, gate);
        if (this._stretchNode === node) this._stretchNode = null;
        if (this._stretchGate === gate) this._stretchGate = null;
        this._prepState = SPEED_PREP.FAILED;
        this._prepError = e;
        this._wantedRate = this.transport.rate;   // 選ばれた速さにはならない（100% のまま鳴り続ける）
        outcome = SPEED_PREP.FAILED;
      }
      // 結果が決まった。時間の見張りはここで外し（知らせの先でやり直された時に、新しい試行の時計を巻き込まない）、
      // 知らせの先で曲替え・やり直しが起きたら（世代が替わったら）、続きの知らせも切り替えも出さない
      this._clearPrepTimer();
      // 呼んだ側の知らせが投げても、用意の結果は変えない（約束は投げない）
      this._emitSafe(outcome === SPEED_PREP.READY ? 'speed_ready' : 'speed_failed');
      if (!current()) return outcome;
      this._speedNote(outcome === SPEED_PREP.READY ? 'ready' : 'failed');
      // 済んだ時点で最後に選ばれていた速さが、いまの速さと違えば切り替える（用意の間に 100% へ戻されていれば、何もしない）。知らせの先で曲が替わっていれば、しない
      if (outcome === SPEED_PREP.READY && current() && this.transport.state !== STATE.EMPTY && this.stretchParts() && this._wantedRate !== this.transport.rate) {
        this._switchTo(this._wantedRate);
      }
      return outcome;
    }

    // 再生（stopped・paused から）。playing なら false。empty は MixerError(no_source)。
    // 文脈が止まっていれば resume を要求する（待たない。止まっている間は currentTime が進まないので、位置は狂わない）
    play() {
      const plan = this.transport.play(this.ctx.currentTime);
      if (!plan) return false;
      if (this.ctx.state !== 'running' && typeof this.ctx.resume === 'function') this.ctx.resume();
      if (plan.path === 'stretch') {
        this._applyCmds(plan.cmds);   // 伸縮の道は音源を作らない（伸縮の部品が曲の音を持っている）
        // 命令が投げたら _speedFault が、始めた位置で一時停止にした（知らせも出した）。再生は始まっていない
        if (this.transport.state !== STATE.PLAYING) return true;
      } else this._startSource(plan.whenSec, plan.offsetFrame, undefined, plan.loop);
      this._armEnd();
      this._emit('play');
      return true;
    }

    // 一時停止。playing でなければ false。伸縮の道が関わる時（切り替えの途中を含む）は、絞ってから止める。100% の道だけなら、今までと同じ止め方
    pause() {
      const plan = this.transport.pause(this.ctx.currentTime);
      if (!plan) return false;
      const stopFrame = Math.round(plan.stopSec * this.ctx.sampleRate);
      if (plan.cmds) this._applyCmds(plan.cmds);
      if (this._srcGain || this._dying.length) {
        this._cutDying(stopFrame);
        this._retireCurrent(stopFrame);
      } else {
        const old = this._src;
        this._src = null;
        this._retireTail(old, null, plan.stopSec);
      }
      this._armEnd();
      this._emit(plan.ended ? 'ended' : 'pause');
      return true;
    }

    // 止める（位置 0・stopped）。empty なら false。stopped でも位置を 0 に戻す。伸縮の道が関わる時は、絞ってから止める
    stop() {
      if (this.transport.state === STATE.EMPTY) return false;
      const plan = this.transport.stopPlan(this.ctx.currentTime);
      this._applyCmds(plan.cmds);
      if (this._srcGain || this._dying.length) {
        const z = Math.round(this.ctx.currentTime * this.ctx.sampleRate) + this.transport.fadeFrames;
        this._cutDying(z);
        this._retireCurrent(z);
      } else {
        const old = this._src;
        this._src = null;
        this._retire(old);
      }
      this._armEnd();
      this._emit('stop');
      return true;
    }

    // ---- 再生の速さ（P2-3） ----
    // 切り替えを予定した速さ（1 = 100%）。setRate の時点で替わり、音が替わる時刻より先でよい（speedInfo().rate も同じ意味）
    getSpeed() { return this.transport.rate; }

    // 速さを替える。r は [minRate, maxRate]（数でなければ TypeError・範囲外は RangeError）。
    // 返り値（状態の表）:
    //   入れ物が無い: 100% なら APPLIED・100% 以外は NOT_READY（速さは今のまま）。
    //   部品を作る口が無い: 100% なら APPLIED・100% 以外は UNAVAILABLE（選ばれた速さは変えない）。
    //   どの用意の状態でも、いまの速さ（切り替えを予定した速さ）と同じ値を選んだら APPLIED（用意の間に 100% へ戻す時を含む）。下の行は、違う値を選んだ時。
    //   用意がまだ（IDLE）・失敗の後でやり直しが残っている: 用意を自動で始めて（prepareSpeed を呼ぶ）PENDING。用意中も PENDING。
    //   用意が済んでいて、切り替え（再生開始・シークを含む）の途中: 重ねて始めずに覚えて PENDING（途中が終わった所で 1 回だけ切り替える。F4）。
    //   失敗の後でやり直しを使い切った: UNAVAILABLE（選ばれた速さは今の速さへ戻す）。
    //   用意が済んでいる: 替わった（同じ値で何もしない時を含む）なら APPLIED。切り替えの途中の故障は、やり直しが残っていても UNAVAILABLE（canRetry で分かる）。
    // 用意は呼び手でなく、ここが自動で始める。
    // 止まっている間は速さだけ替わり、次の再生から使われる。鳴っている間は、位置を飛ばさずに先の時刻から新しい速さで鳴る（100% との行き来は、絞って入れ替える）
    setSpeed(r) {
      const t = this.transport;
      if (typeof r !== 'number' || !Number.isFinite(r)) throw new TypeError('速さは有限の数');
      if (r < t.minRate || r > t.maxRate) throw new RangeError('速さは ' + t.minRate + '〜' + t.maxRate + ' の範囲');
      if (t.state === STATE.EMPTY) return r === t.rate ? SPEED_RESULT.APPLIED : SPEED_RESULT.NOT_READY;
      // 部品を作る口が無く、100% 以外を選んだ: 選ばれた速さは変えずに使えないと返す（F3 [9]）
      if (this._prepState === SPEED_PREP.UNAVAILABLE && r !== t.rate) return SPEED_RESULT.UNAVAILABLE;
      this._wantedRate = r;   // 用意の間に何度替えても、済んだ時に切り替わるのは最後に選んだ速さ
      if (r === t.rate) { this._pendingRate = null; return SPEED_RESULT.APPLIED; }   // 切り替えの途中で、進行中の速さへ戻された: 待っていた別の選びは要らない
      if (this._prepState === SPEED_PREP.FAILED) {
        // 失敗の後は、つまみをもう一度動かした時に限り、同じ曲の間に SPEED_RETRY_MAX 回だけやり直す（自動では繰り返さない）
        if (this._retries >= SPEED_RETRY_MAX) { this._wantedRate = t.rate; return SPEED_RESULT.UNAVAILABLE; }
        this._retries++;
        this._prepState = SPEED_PREP.IDLE;
        this._prepError = null;
      }
      if (this._prepState === SPEED_PREP.IDLE) {
        this.prepareSpeed();   // 約束は投げない。結果は知らせ（speed_ready・speed_failed）と状態で分かる
        this._speedNote('preparing');
        return SPEED_RESULT.PENDING;
      }
      if (this._prepState === SPEED_PREP.PREPARING) return SPEED_RESULT.PENDING;
      if (!this.stretchParts()) return SPEED_RESULT.NOT_READY;
      return this._switchTo(r);
    }

    // 最後に選ばれた速さ（用意の間と、用意が済んでいて切り替えの途中の間は、getSpeed（切り替えを予定した速さ）と違ってよい。済むと getSpeed がこれになる）
    getWantedSpeed() { return this._wantedRate; }

    // 画面が速さの表示を作るための 1 まとめ: { rate: 切り替えを予定した速さ（予定した時点で替わる。音が替わる時刻より先でよい）, wanted: 選ばれている速さ,
    //   prep: 'idle'（まだ）| 'preparing'（用意中）| 'ready'（使える）| 'unavailable'（使えない）, canRetry: 使えないが、つまみをもう一度動かせばやり直す }
    speedInfo() {
      const s = this._prepState;
      const prep = s === SPEED_PREP.IDLE ? 'idle' : s === SPEED_PREP.PREPARING ? 'preparing' : s === SPEED_PREP.READY ? 'ready' : 'unavailable';
      return { rate: this.transport.rate, wanted: this._wantedRate, prep, canRetry: s === SPEED_PREP.FAILED && this._retries < SPEED_RETRY_MAX };
    }

    // 位置を替える。playing ならそのまま鳴り続けて新しい位置へ（古い音源と新しい音源を同じ時刻で入れ替える）。
    // stopped・paused なら位置だけ替わる。empty は MixerError(no_source)。範囲外は端に収める。
    seek(frame) {
      const plan = this.transport.seek(frame, this.ctx.currentTime);
      if (plan && plan.path === 'stretch') {
        this._applyCmds(plan.cmds);   // 絞る → 予定を替える → 上げる（音源は作らない）
      } else if (plan) {
        if (this._srcGain || this._dying.length) {
          const f = Math.round(plan.switchSec * this.ctx.sampleRate);
          this._cutDying(f);
          this._retireCurrent(f);
        } else {
          const old = this._src;
          this._src = null;
          this._retireTail(old, null, plan.switchSec);
        }
        this._startSource(plan.switchSec, plan.offsetFrame, undefined, plan.loop);
      }
      this._armEnd();
    }

    // ---- 区間と繰り返し（P2-4） ----
    // 1 曲の繰り返しの入・切。入れ物が無くても覚える（曲を開いたら効く）
    setRepeat(on) { this._sectionOp(this.transport.setRepeat(on, this.ctx.currentTime)); }
    // いまの位置を A / B にする。入れ物が無ければ MixerError(no_source)
    setMarkA() { this._sectionOp(this.transport.setMarkA(this.positionFrames(), this.ctx.currentTime)); }
    setMarkB() { this._sectionOp(this.transport.setMarkB(this.positionFrames(), this.ctx.currentTime)); }
    // 覚えていた区間を、A・B の位置（フレーム）で置く。曲を載せた直後の、止まっている時に使う（鳴っている時の音の合わせはしない）。
    // 整数でない・曲の外・最小の長さより短い時は、何も置かずに false
    setSection(a, b) {
      const tp = this.transport;
      if (tp.state !== STATE.STOPPED || !Number.isInteger(a) || !Number.isInteger(b)
          || a < 0 || b > tp.total || b - a < tp.sectionMinFrames) return false;
      tp.setMarkA(a, this.ctx.currentTime);
      this._sectionOp(tp.setMarkB(b, this.ctx.currentTime));
      return true;
    }
    // 区間を消す（繰り返しの入・切は変えない）
    clearSection() { this._sectionOp(this.transport.clearSection(this.ctx.currentTime)); }
    // { a, b, valid, repeat, minFrames }（Transport.sectionInfo の写し）
    sectionInfo() { return this.transport.sectionInfo(); }

    // Transport が返した区間の計画を当てる（null なら音には何もしない）。当てた後、画面が描き直せるよう onStateChange(state, 'section') を 1 回出す。
    // 知らせを受けた側は、その場でミキサーを操作しない決まり（P2-3）
    _sectionOp(plan) {
      if (plan) this._applySection(plan);
      else if (this.transport.loopDirty) this._armEnd();   // 切り替えの途中: 途中の終わりに時計を掛ける
      this._emitSafe('section');
    }

    // 100% の道は seek の 100% の枝と同じ入れ替え（古い音源を switchSec に止め、新しい音源を同じ時刻に offsetFrame から。戻り先があれば loop を付ける）。伸縮の道は cmds（ゲートは動かさない）
    _applySection(plan) {
      if (plan.path === 'stretch') {
        this._applyCmds(plan.cmds);
      } else {
        if (this._srcGain || this._dying.length) {
          const f = Math.round(plan.switchSec * this.ctx.sampleRate);
          this._cutDying(f);
          this._retireCurrent(f);
        } else {
          const old = this._src;
          this._src = null;
          this._retireTail(old, null, plan.switchSec);
        }
        this._startSource(plan.switchSec, plan.offsetFrame, undefined, plan.loop);
      }
      this._armEnd();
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
  StemMixer.SPEED_DEFAULTS = SPEED_DEFAULTS;
  StemMixer.SPEED_UNITY = SPEED_UNITY;
  StemMixer.speedLeadSec = speedLeadSec;
  StemMixer.STRETCH_PREP_DEFAULTS = STRETCH_PREP_DEFAULTS;
  StemMixer.SPEED_PREP = SPEED_PREP;
  StemMixer.SPEED_RESULT = SPEED_RESULT;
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
