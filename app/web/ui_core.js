// 画面の側の状態と通信の決まり（M3-B3a）。画面の見た目（DOM）には触らない。
//
// やること:
//   - 親（Python の側）へ状態を 1 件ずつ問い合わせ、返事から「どの画面を出すか」を決める（選ぶ・待ち・メイン・原因文）
//   - D（読み込み中）になったら、音の部品で 4 本を 1 度だけ読み込み、済んだと親へ返す。曲が替わったら捨てる
//   - 「分離」には選曲の番号、「中止」「読み込みが済んだ／失敗した」にはジョブの番号を付ける
//   - 再生・一時停止・シーク・ミュートは、音の入れ物がある間（メイン画面）だけ受け付ける。
//     パートの音量と全体の音量は、どの画面でも値を覚え、音の部品があれば、すぐ渡す（無ければ、次に作る部品へ渡す）
//   - 書き出し（P2-2）: 状態の返事の features（機能の口）と export（書き出しの状態）を読んで getView() に出し、
//     窓の開閉・保存の窓・始める・やめる・フォルダを開くの 4 つの POST（api/export_pick・export_start・export_cancel・export_reveal）を送る。
//     混ぜ方（曲線を通した倍率）は Python の側が作る。ここは、聞いているのと同じ位置・ミュート・全体の位置を送るだけ
//
// 外から渡せる物（試験は模型を渡す）: fetchFn・loader（StemLoader）・createMixer・timers・AbortController。
// 画面に出す文は辞書（鍵 → 文。index.html に埋まった物）から引く。辞書は texts で渡す（芯は DOM を持たないので読まない）。無ければ鍵の名前が出る。
// 数（時間切れ・回数・問い合わせの間隔）は DEFAULTS。config/default.toml の [web] と同じ値で、試験が突き合わせる。
//
// ブラウザでは globalThis.StemCore、node では require で読む。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.StemCore = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  // config/default.toml の [web] state_timeout_sec・state_fail_limit・post_timeout_sec・poll_interval_sec と同じ（秒・回）
  const DEFAULTS = Object.freeze({
    stateTimeoutSec: 2,
    stateFailLimit: 4,
    postTimeoutSec: 12,
    pollIntervalSec: 0.25,
    gainCurvePower: 2,   // config/default.toml の [web] gain_curve_power と同じ（スライダーの位置 → 波の倍率の曲線の乗数）
  });
  const PARTS = Object.freeze(['vocals', 'drums', 'bass', 'other']);
  // 全体の音量の範囲と既定（mixer.js の MASTER_MIN・MASTER_MAX・MASTER_UNITY と同じ。試験が突き合わせる）。1 = 100%
  const MASTER = Object.freeze({ min: 0, max: 2, unity: 1 });
  const STATES = 'ASBCDRG';
  const NEEDS_JOB = 'BCDR';

  // ---- 書き出し（P2-2）。Python の側の約束（計画 2-2 節）と同じ名前。試験が突き合わせる ----
  // 形式: stemcore/mixdown.py の FORMAT_MP3・FORMAT_WAV。最初の物は、画面を始めた時の選び（画面の選びで、Python の値ではない）。
  // その後は、前に選んだ形式を覚える（窓を閉じて開き直しても、曲が替わっても変わらない。通信が切れても変わらない）
  const EXPORT_FORMATS = Object.freeze(['mp3', 'wav']);
  // 書き出しの状態: app/exporter.py の snapshot() の status
  const EXPORT_STATUSES = Object.freeze(['idle', 'running', 'done', 'failed', 'cancelled']);
  const EXPORT_RUNNING = 'running';
  const EXPORT_DONE = 'done';
  const EXPORT_IDLE = 'idle';
  // 機能の名前: app/features.py の EXPORT。閉じている時の理由の名前: REASON_LOCKED
  const FEATURE_EXPORT = 'export';
  const REASON_LOCKED = 'locked';
  // 親の返事に理由が無い失敗（HTTP 500・時間切れ・つながらない・理由なしの断り）に、芯が付ける名前。文は画面が辞書から引く（芯は文を持たない）
  const REASON_REQUEST_FAILED = 'request_failed';
  // 使う人が保存の窓を閉じた（選ばなかった）。last_pick にこの理由が出ても、文は出さない（Python の側の名前: app/exporter.py）
  const REASON_DIALOG_CANCELLED = 'dialog_cancelled';
  // 機能の口の返事が欠けている・形が悪い時の既定: 開いている扱い（表示だけ。断るのは Python の側）
  const FEATURE_DEFAULT_OPEN = true;

  // 画面に出す文の鍵（言語の辞書の鍵）。鍵は文字列として直に書く（つなぎ合わせない。点検の試験が拾えるように）。
  // 文そのものは辞書にあり、create の texts（鍵 → 文。index.html に埋まった辞書）から引く
  const KEYS = Object.freeze({
    offline: 'screen.offline',
    fatal: 'job.stuck',
    cancelling: 'progress.cancel',
    loading: 'progress.load',
  });
  // 読み込みの失敗の kind ごとの鍵の対応表（kind は loader の LoadError.kind。表に無い kind は other）
  const LOAD_KEYS = Object.freeze({
    not_found: 'screen.load_not_found',
    http: 'screen.load_http',
    network: 'screen.load_network',
    bad_data: 'screen.load_bad_data',
    other: 'screen.load_other',
  });

  // 辞書の文を引く。{名前} を values で差し込む（無い名前は {名前} のまま）。
  // 鍵が無い・texts が読めないときは、鍵の名前を返す（画面は動く）。onMissing(key) は、鍵が無いことを知らせる（任意）
  // Python の stemcore/i18n.py の t() との、同じ所・違う所（Python の t() の説明にも同じ内容がある）:
  //   同じ: 鍵が無ければ鍵の名前を返す／values の余分な値は使わない／差し込んだ値の中の {…} は、もう一度は展開しない
  //         （1 回の走査で置き換える）／波括弧の規則（半角小文字で始まり、小文字・数字・_ が続く名前だけが差し込みの印）
  //   違う（1）: 差し込む値が無いとき、どちらも {名前} をそのまま残すが、知らせるのは Python だけ（i18n_value_missing）。
  //             ここでは、どこにも知らせない。鍵が無い事は、onMissing 経由で画面の開発用の出力（console）にだけ出る（親の記録へは送らない）
  //   違う（2）: 値を字にする規則。ここは String(値)、Python は str(値)。真偽（true／True）・無い値（null／None）・
  //             整数値の小数（2／2.0）は出る字が違う。いまの画面は、値を差し込む文を引いていない
  function text(texts, key, values, onMissing) {
    const has = texts !== null && typeof texts === 'object' && Object.prototype.hasOwnProperty.call(texts, key)
      && typeof texts[key] === 'string';
    if (!has) {
      if (typeof onMissing === 'function') onMissing(key);
      return key;
    }
    const vals = values || {};
    return texts[key].replace(/\{([a-z][a-z0-9_]*)\}/g, function (m, n) {
      return Object.prototype.hasOwnProperty.call(vals, n) ? String(vals[n]) : m;
    });
  }

  // 読み込みの失敗の kind から、画面に出す原因文を作る（LoadError.message は記録向けなので出さない）
  function messageForKind(texts, kind, onMissing) {
    const key = Object.prototype.hasOwnProperty.call(LOAD_KEYS, kind) ? LOAD_KEYS[kind] : LOAD_KEYS.other;
    return text(texts, key, undefined, onMissing);
  }

  function isInt(v) { return typeof v === 'number' && Number.isInteger(v) && v >= 0; }
  function strOrNull(v) { return typeof v === 'string' ? v : null; }

  // 機能の口の返事 features: { 名前: { open, reason } }。欠けた・形の悪い名前は「開いている」扱い（表示だけ。入口で断るのは Python）
  function normalizeFeatures(raw) {
    const out = {};
    out[FEATURE_EXPORT] = { open: FEATURE_DEFAULT_OPEN, reason: null };
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return out;
    const e = raw[FEATURE_EXPORT];
    if (e && typeof e === 'object' && !Array.isArray(e) && typeof e.open === 'boolean') {
      out[FEATURE_EXPORT] = { open: e.open, reason: strOrNull(e.reason) };
    }
    return out;
  }

  // 書き出しの状態 export の形を確かめる。形が悪ければ null（状態の返事の全体は捨てない。呼ぶ側が 1 回だけ warn する）
  function normalizeExport(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    if (EXPORT_STATUSES.indexOf(raw.status) < 0 || !isInt(raw.seq)) return null;
    const job = raw.job === undefined ? null : raw.job;
    if (job !== null && !isInt(job)) return null;
    let destination = raw.destination === undefined ? null : raw.destination;
    if (destination !== null) {
      if (!destination || typeof destination !== 'object' || Array.isArray(destination)) return null;
      if (typeof destination.name !== 'string' || EXPORT_FORMATS.indexOf(destination.format) < 0) return null;
      destination = { name: destination.name, format: destination.format };
    }
    let progress = raw.progress === undefined ? null : raw.progress;
    if (progress !== null) {
      if (typeof progress !== 'number' || !Number.isFinite(progress)) return null;
      progress = Math.min(1, Math.max(0, progress));
    }
    let result = raw.result === undefined ? null : raw.result;
    if (result !== null) {
      if (!result || typeof result !== 'object' || Array.isArray(result)) return null;
      if (typeof result.path !== 'string' || typeof result.clipped !== 'boolean') return null;
      result = { path: result.path, clipped: result.clipped };
    }
    // picking: 保存の窓が親で開いている間は真。欠けていれば偽（古い親は返さない）。真偽でない値は形が悪い
    const picking = raw.picking === undefined ? false : raw.picking;
    if (typeof picking !== 'boolean') return null;
    // last_pick: 直近の保存の窓の結果。undefined は「読めない」（欠けている＝古い親／job が無い＝古い形。どちらも読まない）。
    // null（まだ 1 回も無い）か { n, job, accepted, reason }。job はその回の曲の番号（整数。閉じた後の古い窓の結果は null もありうる）。
    // 形が悪ければ、ほかの項目と同じく export 全体が形の悪い物
    let lastPick = raw.last_pick;
    if (lastPick !== undefined && lastPick !== null) {
      if (typeof lastPick !== 'object' || Array.isArray(lastPick)) return null;
      if (!isInt(lastPick.n) || typeof lastPick.accepted !== 'boolean') return null;
      if (lastPick.reason !== null && typeof lastPick.reason !== 'string') return null;
      if (lastPick.job === undefined) lastPick = undefined;
      else if (lastPick.job !== null && !isInt(lastPick.job)) return null;
      else lastPick = { n: lastPick.n, job: lastPick.job, accepted: lastPick.accepted, reason: lastPick.reason };
    }
    return { seq: raw.seq, status: raw.status, job, destination, progress, result,
             error: strOrNull(raw.error), reason: strOrNull(raw.reason), picking, lastPick };
  }
  const EXPORT_IDLE_STATE = Object.freeze({ seq: 0, status: EXPORT_IDLE, job: null, destination: null, progress: null,
                                            result: null, error: null, reason: null, picking: false, lastPick: undefined });
  // 親の返事の書き出しの状態が、いまの曲（R の同じ番号）の物か。番号が無い（null）・違う物は、いまの曲の物ではない
  function exportIsMine(s) {
    return !!s && s.state === 'R' && s.export !== null && s.export.job !== null && s.export.job === s.job;
  }
  // 保存先の見分け（番号・形式・名前）。無ければ空の文字
  function destKey(e) { return e && e.destination ? String(e.job) + '|' + e.destination.format + '|' + e.destination.name : ''; }
  // 断られた理由の文を「結び付ける」状態の見分け。これが変わったら、理由の文は古い。2 つの部分に分ける:
  //   exportSigBase: 曲・書き出しの回・保存先・口（親の「選び中」は含めない。保存の窓の頼みが断られた直後に、選び中が真から偽へ
  //     替わるのは頼みの結果であって、文を消す理由ではない）
  //   exportSigPick: 直近の保存の窓の結果の通し番号と曲（last_pick の n・job）。読めない（undefined）・まだ無い（null）も区別する。
  //     保存の窓の頼み自身が n を 1 増やす（予約の後の断り）ので、頼みの返事から置いた文は、次の状態で 1 回だけ基準を取り直す（note.rebase）
  function exportSigBase(s) {
    if (!s) return '';
    const e = s.export || EXPORT_IDLE_STATE;
    const f = s.features[FEATURE_EXPORT];
    // 書き出しの番号: 未結び（null）といまの曲の番号は同じ物として見る。保存の窓の頼み自身が、親の予約で null から曲の番号へ変える
    // （曲を開いて最初の「選ぶ」）。それは文を消す理由ではない。別の曲の番号は、そのまま違いとして残る
    const ej = e.job === null || e.job === s.job ? 'mine' : e.job;
    return JSON.stringify([s.state, s.job, e.seq, e.status, ej, destKey(e), f.open, f.reason]);
  }
  function exportSigPick(s) {
    const e = s && s.export ? s.export : EXPORT_IDLE_STATE;
    const lp = e.lastPick;
    return JSON.stringify(lp === undefined ? 'u' : (lp === null ? 'n' : [lp.n, lp.job]));
  }

  // 親の返事を確かめて、使う項目だけにする。形が違えば null（失敗に数える）
  function normalize(data) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    const st = data.state;
    if (typeof st !== 'string' || st.length !== 1 || STATES.indexOf(st) < 0) return null;
    const job = data.job === undefined ? null : data.job;
    if (job !== null && !isInt(job)) return null;
    if (NEEDS_JOB.indexOf(st) >= 0 && job === null) return null;
    const sel = data.select_id === undefined ? null : data.select_id;
    if (sel !== null && !isInt(sel)) return null;
    const prog = data.progress && typeof data.progress === 'object' ? data.progress : null;
    // 書き出しの 2 項目は、欠けても形が悪くても状態の返事を捨てない（古い親・形の悪い項目で、画面全体を通信できないにしない）
    const exp = data.export === undefined ? null : normalizeExport(data.export);
    return { state: st, job, select_id: sel, name: strOrNull(data.name), error: strOrNull(data.error),
             notice: strOrNull(data.notice), progress: prog,
             features: normalizeFeatures(data.features), export: exp,
             exportMalformed: data.export !== undefined && exp === null };
  }

  function defaultCreateMixer(sampleRate, mopts) {
    const ctx = root_().StemMixer.createContext(sampleRate);
    return new (root_().StemMixer)(ctx, mopts);
  }
  function root_() { return typeof globalThis !== 'undefined' ? globalThis : {}; }

  function create(options) {
    const opt = options || {};
    const cfg = Object.assign({}, DEFAULTS, opt.config || {});
    const base = opt.base;
    if (typeof base !== 'string' || base.charAt(base.length - 1) !== '/') throw new TypeError('base は末尾が / の文字列');
    const g = root_();
    const fetchFn = opt.fetchFn || function () { return g.fetch.apply(g, arguments); };
    const loader = opt.loader || g.StemLoader;
    const createMixer = opt.createMixer || defaultCreateMixer;
    const timers = opt.timers || {
      setTimeout: function (f, ms) { return g.setTimeout(f, ms); },
      clearTimeout: function (id) { return g.clearTimeout(id); },
    };
    const ACtor = opt.AbortController || g.AbortController;
    const warn = opt.onWarn || function () {};
    // 辞書（鍵 → 文）。無い・壊れているときは、文の所に鍵の名前が出る。足りない鍵は 1 回だけ warn で知らせる
    const texts = opt.texts && typeof opt.texts === 'object' ? opt.texts : {};
    const missingSeen = new Set();
    function onMissing(key) { if (!missingSeen.has(key)) { missingSeen.add(key); warn('i18n_missing', key); } }
    function msg(name) { return text(texts, KEYS[name], undefined, onMissing); }
    function kindMsg(kind) { return messageForKind(texts, kind, onMissing); }
    if (!loader || typeof loader.loadStems !== 'function') throw new TypeError('loader.loadStems が無い');

    let running = false;
    let disposed = false;
    let latest = null;          // 親の最新の返事（形を確かめた物）
    let failCount = 0;
    let offline = false;
    let epoch = 0;              // POST の始まりと終わりで増える。問い合わせの前後で変わったら、その返事は古い
    let postInFlight = 0;
    const pendingKinds = new Set();
    let pollTimer = null;
    let queue = Promise.resolve();
    const activeACs = new Set();
    let mixer = null;
    let mixerRate = null;
    let holdsJob = null;        // 音の入れ物に入っているジョブの番号
    let loading = null;         // 読み込み中: { job, ac, report }
    let handledJob = null;      // 読み込みを始めたジョブの番号（1 度だけ読むため）
    let reportedJob = null;     // 「読み込みが済んだ」を親へ返した（返した）ジョブの番号
    let localError = null;      // 親が R のまま読み込めなかったときの原因文（親には返せない）
    let duration = 0;
    const PART_FULL = 1;        // パートの音量の 100%（位置 1 = 倍率 1。4 本を足すと元の曲に戻る位置。真の定数）
    const gains = {};
    PARTS.forEach(function (p) { gains[p] = PART_FULL; });
    const muted = {};           // パートごとのミュート。gains はミュート前の音量のまま残し、音の部品へ渡す値だけ 0 にする
    PARTS.forEach(function (p) { muted[p] = false; });
    // スライダーの位置（0〜1）→ 音の部品へ渡す倍率。画面が覚える値・表示する値は位置のまま、音の部品へ渡す直前にだけ曲線を通す。
    // 乗数が数でない・有限でない（NaN・正負の無限）・0 以下のときは、画面の側の既定（DEFAULTS.gainCurvePower）へ戻す。位置 0 は 0、位置 1 は 1（4 本を足すと元の曲に戻る）
    const curvePower = (typeof cfg.gainCurvePower === 'number' && Number.isFinite(cfg.gainCurvePower) && cfg.gainCurvePower > 0)
      ? cfg.gainCurvePower : DEFAULTS.gainCurvePower;
    function partAmp(pos) { return Math.pow(pos, curvePower); }
    // 全体の音量: 100% 以下は同じ曲線。100% を超える側は位置そのまま（200% で 2 倍。音の部品の上限と割れを避ける）。100% で両側がつながる
    function masterAmp(pos) { return pos <= MASTER.unity ? partAmp(pos) : pos; }
    function effectiveGain(p) { return muted[p] ? 0 : partAmp(gains[p]); }   // 音の部品へ渡す倍率（位置ではない）
    let master = MASTER.unity;  // 全体の音量（位置）。4 パートの音量とミュートの後に掛かる。曲を替えても残す
    const subs = new Set();
    // 書き出し（P2-2）: 窓（ダイアログ）の開閉・選んだ形式・始めた直後の待ち・形の悪い返事の知らせ済み
    let exportDialog = null;          // 窓が開いている間: { job, seqAtOpen, id }。seqAtOpen より後に始めた回の結果だけ見せる。id は窓を開くたびに増える
    let exportDialogCount = 0;
    let exportFormat = EXPORT_FORMATS[0];
    // 保存の窓・始める の POST が終わった後（結果が何でも）、その後に届く新しい状態の返事が来るまで、押せない
    // （親がもう置いた保存先・始めた回が、画面の状態にまだ無いため）。印は post の終わりで、通知（emit）の前に立てる
    let exportPickSettling = false;
    let exportStartSettling = false;
    // 断られた理由の文: { reason, dialogId, base, pick, rebase }。base・pick は置いた時の状態の見分け（exportSigBase・exportSigPick）。
    // 見分けが変わった・窓が替わった・次の操作を出した・形式を替えた、で消す
    let exportNote = null;
    // 返事が届かなかった（時間切れ・つながらない）保存の窓・始めるの結果は、状態の返事で見分ける: { kind, dialogId, destKey, seq, pickN }
    // （pickN: 保存の窓の頼みを出した時の last_pick の n。読めない親は null）
    let exportWatch = null;
    let exportShapeWarned = false;

    function emit(reason) {
      subs.forEach(function (fn) { try { fn(reason); } catch (e) { warn('subscriber', e); } });
    }

    // ---- 通信 ----
    // 1 件の要求。時間切れ・つながらない・200 でない・JSON でない、を kind で返す（reject しない）
    function request(url, init, timeoutMs) {
      return new Promise(function (resolve) {
        const ac = new ACtor();
        activeACs.add(ac);
        let settled = false;
        let timedOut = false;
        let tid = null;
        function finish(r) {
          if (settled) return;
          settled = true;
          timers.clearTimeout(tid);
          activeACs.delete(ac);
          resolve(r);
        }
        tid = timers.setTimeout(function () {
          timedOut = true;
          try { ac.abort(); } catch (e) { /* 無視 */ }
          finish({ kind: 'timeout' });
        }, timeoutMs);
        let p;
        try {
          p = Promise.resolve(fetchFn(url, Object.assign({ cache: 'no-store', signal: ac.signal }, init)));
        } catch (e) { finish({ kind: 'network' }); return; }
        p.then(function (res) {
          if (settled) return undefined;
          if (!res || !res.ok) { finish({ kind: 'http', status: res ? res.status : null }); return undefined; }
          return Promise.resolve().then(function () { return res.json(); }).then(
            function (data) { finish({ kind: 'ok', data: data }); },
            function () { finish({ kind: 'bad_json' }); });
        }, function () { finish({ kind: timedOut ? 'timeout' : 'network' }); });
      });
    }

    function schedulePoll(delayMs) {
      if (pollTimer !== null) { timers.clearTimeout(pollTimer); pollTimer = null; }
      if (disposed || !running) return;
      pollTimer = timers.setTimeout(function () { pollTimer = null; enqueueQuery(); },
        delayMs === undefined ? cfg.pollIntervalSec * 1000 : delayMs);
    }

    function countFailure() {
      failCount++;
      if (failCount >= cfg.stateFailLimit && !offline) {
        offline = true;
        if (mixer && (mixer.state === 'playing' || mixer.state === 'paused')) {
          try { mixer.stop(); } catch (e) { warn('stop', e); }
        }
        dropExportDialog();       // 親と通信できない間、書き出しの窓は残さない
        exportPickSettling = false;
        exportStartSettling = false;
        emit('offline');
      }
    }

    // 問い合わせ 1 件。返り: { s }（適用した）／{ stale: true }（古い返事を捨てた）／{ fail: true }
    async function doQuery() {
      if (disposed) return { fail: true };
      const startEpoch = epoch;
      const startPost = postInFlight > 0;
      const r = await request(base + 'api/state', { method: 'GET' }, cfg.stateTimeoutSec * 1000);
      if (disposed) return { fail: true };
      const tainted = startPost || postInFlight > 0 || epoch !== startEpoch;
      let out;
      if (r.kind === 'ok') {
        const s = normalize(r.data);
        if (!s) { countFailure(); out = { fail: true }; }
        else {
          failCount = 0;
          const wasOffline = offline;
          offline = false;
          if (epoch !== startEpoch) {
            // 問い合わせの途中で POST が始まった／終わった: 返事は POST の前の状態かもしれない。画面へ使わず、すぐ問い合わせ直す
            if (wasOffline) emit('online');
            schedulePoll(0);
            return { stale: true };
          }
          applyState(s);
          out = { s: s };
        }
      } else if (r.kind === 'timeout' && tainted) {
        // H26: POST の返事を待っている間の時間切れは、数えない（親が錠を持って返事をしないことがある）
        out = { fail: true };
      } else {
        countFailure();
        out = { fail: true };
      }
      emit('state');
      schedulePoll();
      return out;
    }

    function enqueueQuery() {
      const p = queue.then(doQuery, doQuery).catch(function (e) { warn('query', e); return { fail: true }; });
      queue = p;
      return p;
    }

    // 今の状態を、新しく問い合わせて返す（古い返事は捨てて 3 回まで）。取れなければ null
    async function freshState() {
      for (let i = 0; i < 3; i++) {
        const r = await enqueueQuery();
        if (disposed) return null;
        if (r.s) return r.s;
        if (!r.stale) return null;
      }
      return null;
    }

    // wantReason が真のとき（書き出しの経路）は { accepted, reason, sent } を返す。reason は親が返した決まった名前（無ければ null）、
    // sent は「親の返事が届いた（200 の JSON）」。偽のとき（古い経路）は従来どおり accepted の真偽だけを返す
    // onEnd(結果)（書き出しの経路だけ）は、返事を受けた時に、通知（emit）の前に同じ手番で呼ぶ。「始めた直後」の待ちの印を、
    // 一度も立っていない見え方を通知しないために立てる
    function post(kind, path, body, wantReason, onEnd) {
      epoch++;
      postInFlight++;
      if (kind) pendingKinds.add(kind);
      emit('post');
      return request(base + path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                    body: JSON.stringify(body) }, cfg.postTimeoutSec * 1000).then(function (r) {
        postInFlight--;
        epoch++;
        const accepted = r.kind === 'ok' && !!r.data && r.data.accepted === true;
        let result = accepted;
        if (wantReason) {
          const sent = r.kind === 'ok' && !!r.data;
          result = { accepted: accepted, sent: sent, reason: sent ? strOrNull(r.data.reason) : null };
          // 2 つ目の引数: 親の返事（HTTP の応答）が届いたか。読めない返事・200 でない返事も「届いた」（時間切れ・つながらないだけが「届かない」）
          if (onEnd && !disposed) onEnd(result, { replied: r.kind === 'ok' || r.kind === 'http' || r.kind === 'bad_json' });
        }
        if (kind) pendingKinds.delete(kind);
        if (!disposed) { emit('post'); schedulePoll(0); }
        return result;
      });
    }

    // ---- 親の状態に合わせる（返事を受けるたびに 1 か所で行う）----
    function abortLoading() {
      if (loading) { const l = loading; loading = null; try { l.ac.abort(); } catch (e) { /* 無視 */ } }
    }
    function releaseSound() {
      if (mixer && holdsJob !== null) { try { mixer.clear(); } catch (e) { warn('clear', e); } }
      const held = holdsJob !== null;   // 曲を鳴らせる状態から離れる時だけ、パートの音量を戻す
      holdsJob = null; reportedJob = null; duration = 0;
      // 別の曲へ移ると、ミュートは全部外れ、4 パートの音量は 100% に戻る（全体の音量は残す）。
      // 音の部品を使い回す（同じサンプルレート）ときは、部品の音量も画面に合わせて戻す
      // （戻さないと、画面は「100%・ミュートなし」なのに部品は前の値のまま鳴る）
      const wasMuted = PARTS.some(function (p) { return muted[p] || (held && gains[p] !== PART_FULL); });
      PARTS.forEach(function (p) { muted[p] = false; if (held) gains[p] = PART_FULL; });
      if (wasMuted && mixer) {
        PARTS.forEach(function (p) { try { mixer.setGain(p, effectiveGain(p)); } catch (e) { warn('unmute', e); } });
      }
    }

    // 書き出しの窓を捨てる（窓に結び付いた理由の文・返事待ちの見張りも、一緒に捨てる）
    function dropExportDialog() {
      exportDialog = null;
      exportNote = null;
      exportWatch = null;
    }
    // 理由の文を置く。見分けは、置いた時のいまの状態（latest）。その後に状態が変わったら消す。
    // rebase が真（保存の窓の頼みの返事から置く文）: 頼み自身が last_pick の n を増やすので、次に届く状態で 1 回だけ、n の基準を取り直す
    function setExportNote(reason, rebase) {
      exportNote = { reason: reason, dialogId: exportDialog ? exportDialog.id : null,
                     base: exportSigBase(latest), pick: exportSigPick(latest), rebase: rebase === true };
    }

    function applyState(s) {
      latest = s;
      // 書き出しの窓は、結果のある曲（R の同じ番号）の間だけ。曲が替わる・R でなくなると閉じる（書き出しの取り消しは親の側）
      if (exportDialog && !(s.state === 'R' && s.job === exportDialog.job)) dropExportDialog();
      // 新しい返事が届いた（古い返事は doQuery が捨てている）ので、保存の窓・始めるの POST が終わった後の待ちは終わり
      if (!pendingKinds.has('export_start')) exportStartSettling = false;
      if (!pendingKinds.has('export_pick')) exportPickSettling = false;
      // 返事が届かなかった保存の窓・始めるは、状態の返事で結果を見分ける（出来ていれば何も出さない。出来ていなければ、決まった文）
      if (exportWatch) {
        const w = exportWatch;
        const e = s.export || EXPORT_IDLE_STATE;
        if (!exportDialog || exportDialog.id !== w.dialogId) exportWatch = null;
        else if (w.kind === 'pick' && w.pickN !== null) {
          // 親が last_pick を返す親（頼みを出した時にも読めた）: 見張りが終わるのは、その窓の曲の回で n が頼みの時より増えた時だけ。
          // 選び中が偽でも・n が増えていなくても・読めない形でも・別の曲や番号なしの結果でも、終えない
          // （予約の前の状態が先に届く・別の窓の遅れた結果を、自分の頼みの結果と取り違えないため）
          const lp = e.lastPick;
          if (lp && lp.n > w.pickN && lp.job === exportDialog.job) {
            exportWatch = null;
            if (!lp.accepted && lp.reason !== REASON_DIALOG_CANCELLED) setExportNote(lp.reason || REASON_REQUEST_FAILED);
          }
        } else if (w.kind === 'pick' ? !e.picking : true) {
          // 古い親（頼みを出した時に last_pick が読めなかった）と、始める: 今までの見立て（選び中が終わって／次の状態で、変わっていなければ決まった文）
          exportWatch = null;
          const unchanged = w.kind === 'pick' ? destKey(e) === w.destKey : e.seq === w.seq;
          if (unchanged) setExportNote(REASON_REQUEST_FAILED);
        }
      }
      // 理由の文は、状態の見分けが変わったら消す（置いた時の見分けと比べる）。頼みの返事から置いた文は、n の基準を 1 回だけ取り直す
      if (exportNote) {
        if (exportNote.base !== exportSigBase(s)) exportNote = null;
        else if (exportNote.rebase) { exportNote.pick = exportSigPick(s); exportNote.rebase = false; }
        else if (exportNote.pick !== exportSigPick(s)) exportNote = null;
      }
      if (s.exportMalformed && !exportShapeWarned) { exportShapeWarned = true; warn('export_shape', null); }
      if (s.state === 'D' || s.state === 'R') {
        if (loading && loading.job !== s.job) abortLoading();
        if (holdsJob !== null && holdsJob !== s.job) releaseSound();
        if (!loading && holdsJob !== s.job && handledJob !== s.job) startLoad(s.job, s.state === 'D');
      } else {
        abortLoading();
        releaseSound();
        handledJob = null;
        localError = null;
      }
    }

    function startLoad(job, report) {
      const ctx = { job: job, ac: new ACtor(), report: report };
      loading = ctx;
      handledJob = job;
      localError = null;
      if (mixer) { try { mixer.clear(); } catch (e) { warn('clear', e); } }   // H32: 前の入れ物への参照を、読み込みの前に捨てる
      let p;
      try {
        p = Promise.resolve(loader.loadStems({ base: base, job: job, signal: ctx.ac.signal,
                                               fetchFn: opt.fetchFn }));
      } catch (e) { p = Promise.reject(e); }
      p.then(function (loaded) { onLoaded(ctx, loaded); }, function (err) { onLoadFailed(ctx, err); });
    }

    function ensureMixer(sampleRate) {
      if (mixer && mixerRate === sampleRate) return;
      if (mixer) { try { mixer.clear(); } catch (e) { warn('clear', e); } }
      const made = createMixer(sampleRate, { onStateChange: function (state, reason) {
        if (mixer === made) emit('transport:' + reason);
      } });
      // パートの音量と全体の音量を渡し終えてから、「今の部品」として覚える。途中で投げたら覚えない
      // （壊れた配線の部品を、次の同じサンプルレートの曲で使い回さない）
      PARTS.forEach(function (p) { made.setGain(p, effectiveGain(p)); });
      made.setMasterGain(masterAmp(master));
      mixer = made;
      mixerRate = sampleRate;
    }

    function failLoad(ctx, message) {
      if (loading === ctx) loading = null;
      if (ctx.report) post(null, 'api/load_report', { job: ctx.job, ok: false, message: message });
      else { localError = message; emit('load'); }
    }

    function onLoaded(ctx, loaded) {
      if (disposed || loading !== ctx || ctx.ac.signal.aborted) return;     // 捨てた読み込み。親へ何も返さない
      try {
        ensureMixer(loaded.sampleRate);
        mixer.setSource(loaded);
      } catch (e) {
        warn('setSource', e);
        failLoad(ctx, kindMsg('other'));
        return;
      }
      duration = loaded.frames / loaded.sampleRate;
      holdsJob = ctx.job;
      reportedJob = ctx.job;
      loading = null;
      if (ctx.report) post(null, 'api/load_report', { job: ctx.job, ok: true, message: null });
      emit('load');
    }

    async function onLoadFailed(ctx, err) {
      if (disposed || loading !== ctx) return;
      const kind = err && typeof err.kind === 'string' ? err.kind : 'other';
      if (ctx.ac.signal.aborted || kind === 'cancelled' || (err && err.isCancelled)) {
        if (loading === ctx) loading = null;
        return;
      }
      if (kind === 'not_found') {
        // H27: 親へすぐ返さず、状態を問い合わせ直す。まだ同じジョブで待っているなら失敗を返し、そうでなければ捨てる
        const fresh = await freshState();
        if (disposed || loading !== ctx) return;
        const expect = ctx.report ? 'D' : 'R';
        if (!fresh) {
          // 状態が取れなかった: 捨てるだけだと handledJob が残り、同じジョブでは二度と読み込まない（R では上限が無く固まる）。
          // 番号を空けて、次に同じジョブの状態が届いた時（問い合わせの間隔に乗る）に読み込みをやり直せるようにする
          loading = null;
          if (handledJob === ctx.job) handledJob = null;
        } else if (fresh.state === expect && fresh.job === ctx.job) failLoad(ctx, kindMsg('not_found'));
        else loading = null;
        return;
      }
      failLoad(ctx, kindMsg(kind));
    }

    // ---- 今の見え方 ----
    function isReady() {
      return !!latest && !offline && latest.state === 'R' && holdsJob === latest.job && reportedJob === latest.job && !loading;
    }

    function getView() {
      const s = latest;
      let screen;
      let waitKind = null;
      let message = null;
      if (offline) { screen = 'offline'; message = msg('offline'); }
      else if (!s) screen = 'connecting';
      else if (s.state === 'A' || s.state === 'S') screen = 'select';
      else if (s.state === 'G') { screen = 'fatal'; message = msg('fatal'); }
      else if (s.state === 'R') {
        if (isReady()) screen = 'main';
        else if (localError && !loading) screen = 'select';
        else { screen = 'wait'; waitKind = 'loading'; }
      } else {
        screen = 'wait';
        waitKind = s.state === 'B' ? 'separating' : s.state === 'C' ? 'cancelling' : 'loading';
      }
      const active = !offline && !!s;
      const st = s ? s.state : null;
      const ex = exportView(screen === 'main' && active);
      return {
        screen: screen,
        waitKind: waitKind,
        state: st,
        job: s ? s.job : null,
        selectId: s ? s.select_id : null,
        name: s ? s.name : null,
        error: screen === 'select' && localError ? localError : (s ? s.error : null),
        notice: s ? s.notice : null,
        progress: s && (st === 'B' || st === 'C' || st === 'D') ? s.progress : null,
        message: message,
        canPick: active && (st === 'A' || st === 'S' || st === 'R') && !pendingKinds.has('pick'),
        canStart: active && st === 'S' && isInt(s.select_id) && !pendingKinds.has('start'),
        canCancel: active && st === 'B' && !pendingKinds.has('cancel'),
        canPlay: screen === 'main' && !!mixer,
        transport: mixer && holdsJob !== null ? mixer.state : 'empty',
        duration: screen === 'main' ? duration : 0,
        gains: Object.assign({}, gains),
        muted: Object.assign({}, muted),
        master: master,
        busy: postInFlight > 0,
        // 曲を選ぶ・分離を始める頼みの返事を待つ間（選ぶ画面のまま、状態が変わるまでの間）。画面が「動いています」の印を出す
        selectBusy: active && (pendingKinds.has('pick') || pendingKinds.has('start')),
        features: ex.features,
        exportLocked: ex.locked,
        exportLockReason: ex.lockReason,
        exportDialog: ex.dialog,
        exportFormat: exportFormat,
        exportMix: ex.mix,
        exportState: ex.state,
        exportStarting: ex.starting,
        exportPicking: ex.picking,
        exportOtherRunning: ex.otherRunning,
        exportNote: ex.note,
        canExportOpen: ex.canOpen,
        canExportPick: ex.canPick,
        canExportStart: ex.canStart,
        canExportCancel: ex.canCancel,
        canExportClose: ex.canClose,
        canExportReveal: ex.canReveal,
      };
    }

    // ---- 書き出しの見え方 ----
    // 画面が見る書き出しの状態。結果（出来た・失敗・やめた）は、窓を開いた後に始めた回の分だけ見せる（seq）。
    // 窓が閉じている間は、終わった回の結果は見せない（走っている回は常に見せる）。保存先は親の返事のまま
    // 見え方の表（組: 窓 開く／閉じる × 状態 idle・running・done・failed・cancelled × 番号 同じ／違う／無い × 親の選び中 あり／なし
    //   × 待ち 無し・選び中・選んだ後の状態待ち・始めた後の状態待ち・始めの返事待ち × 口 開く／閉じる × 通信 つながる／切れ）:
    //   - 保存先・進み具合・結果・理由は、番号が「いまの曲と同じ」の回の物だけ見せる（違う・無い回は、何も無い idle と同じ）
    //   - 押せない物: 窓が閉じている間は、開く以外すべて。「選ぶ」「始める」は、口が閉じている・保存の窓の途中（自分の POST・
    //     選んだ後の状態待ち・親の選び中）・始めの途中（POST・状態待ち）・走っている回が在る（同じ曲でも別の曲でも）間は押せない。
    //     「始める」は加えて、保存先が無い・形式が違う時。「閉じる」は、走っている（同じ曲の）回・選び・始めの途中は押せない
    //   - 「やめる」は、同じ曲の走っている回の間だけ（口は通さない）。別の曲の回は止めない（POST は番号を送らないため）
    //   - 通信が切れた間は、窓そのものが無い（上の表のどの組でも、開く・選ぶ・始める・閉じるは全部押せない）
    //   - 見張り中（返事が届かなかった保存の窓）も、次の状態が届けば押せる・閉じられる（待ちの印は外れる）。見張りは文を出すためだけに残る
    //   - 理由の文は、窓と、置いた時の状態の見分け（exportSigBase ＋ last_pick の n・job）に結び付く。見分けが変われば消える。
    //     頼みの返事から置いた保存の窓の文は、頼み自身が n を増やすので、次の状態で n の基準を 1 回だけ取り直す（note.rebase）
    function exportView(mainActive) {
      const feat = latest ? latest.features : normalizeFeatures(null);
      const fe = feat[FEATURE_EXPORT];
      const rawAll = latest && latest.export ? latest.export : EXPORT_IDLE_STATE;
      const mine = exportIsMine(latest);
      const running = mine && rawAll.status === EXPORT_RUNNING;
      const foreignRunning = !mine && rawAll.status === EXPORT_RUNNING;
      const raw = mine ? rawAll : Object.assign({}, EXPORT_IDLE_STATE, { seq: rawAll.seq });
      const visible = running || (exportDialog !== null && raw.seq > exportDialog.seqAtOpen);
      const shown = visible ? raw : Object.assign({}, raw, { status: EXPORT_IDLE, progress: null, result: null,
                                                           error: null, reason: null });
      const dialog = mainActive && exportDialog !== null;
      const pend = function (k) { return pendingKinds.has(k); };
      const dest = shown.destination;
      const locked = !fe.open;
      const picking = pend('export_pick') || exportPickSettling || rawAll.picking;
      const starting = pend('export_start') || exportStartSettling;
      const idleFree = dialog && !locked && !running && !foreignRunning && !picking && !starting;
      return {
        features: { export: { open: fe.open, reason: fe.reason } },
        locked: locked,
        lockReason: locked ? (fe.reason || REASON_LOCKED) : null,
        dialog: dialog,
        mix: dialog ? { gains: Object.assign({}, gains), muted: Object.assign({}, muted), master: master } : null,
        state: { seq: raw.seq, status: shown.status, progress: shown.progress,
                 destination: dest ? { name: dest.name, format: dest.format } : null,
                 result: shown.result ? { path: shown.result.path, clipped: shown.result.clipped } : null,
                 error: shown.error, reason: shown.reason },
        starting: starting,
        picking: picking,
        otherRunning: foreignRunning,
        note: dialog && exportNote && exportDialog && exportNote.dialogId === exportDialog.id ? exportNote.reason : null,
        canOpen: mainActive && !locked && exportDialog === null,
        canPick: idleFree,
        canStart: idleFree && !!dest && dest.format === exportFormat,
        // やめるのは機能の口を通さない（閉じた後でも、同じ曲の走っている回は止められる）
        canCancel: !offline && !!latest && running && !pend('export_cancel'),
        canClose: dialog && !running && !picking && !starting,
        // 出来た回の結果が見えている間だけ。開く相手は親が覚えている出来たファイルで、画面はパスを送らない（番号だけ）
        canReveal: dialog && !locked && shown.status === EXPORT_DONE && !!shown.result && !pend('export_reveal'),
      };
    }

    // ---- ボタンから呼ぶ操作 ----
    function pickSong() {
      const v = getView();
      if (!v.canPick) return Promise.resolve(false);
      return post('pick', 'api/pick', {});
    }
    function startSeparation() {
      const v = getView();
      if (!v.canStart) return Promise.resolve(false);
      return post('start', 'api/start', { select_id: latest.select_id });          // H3: 選曲の番号
    }
    function cancelSeparation() {
      const v = getView();
      if (!v.canCancel) return Promise.resolve(false);
      return post('cancel', 'api/cancel', { job: latest.job });                    // H3: ジョブの番号
    }

    // ---- 書き出し（P2-2）----
    // 返り: Promise<{ accepted, reason, sent }>。reason は親が返した決まった名前。芯が自分で断る時（POST しない）も同じ形で、
    // 機能の口が閉じていれば reason は 'locked'（親の入口と同じ名前）、それ以外（今は押せない状態）は reason が null・sent が false。
    // 画面の文は、reason の名前から画面が辞書で引く（芯は新しい文を持たない）
    function exportRefusal(reason) { return Promise.resolve({ accepted: false, reason: reason, sent: false }); }
    function exportGate(canKey) {
      const v = getView();
      if (v.exportLocked && canKey !== 'canExportCancel') return exportRefusal(REASON_LOCKED);
      if (!v[canKey]) return exportRefusal(null);
      return null;
    }
    // 窓を開く。メイン画面で、機能が開いている時だけ。閉じている時は開かず、false
    function openExport() {
      if (!getView().canExportOpen) return false;
      const raw = latest && latest.export ? latest.export : EXPORT_IDLE_STATE;
      // 同じ曲の走っている回があれば、その結果も見えるように 1 つ手前の番号を基準にする（別の曲の回は、窓に出さない）
      const seqAtOpen = exportIsMine(latest) && raw.status === EXPORT_RUNNING ? raw.seq - 1 : raw.seq;
      dropExportDialog();
      exportDialog = { job: latest.job, seqAtOpen: seqAtOpen, id: ++exportDialogCount };
      emit('export');
      return true;
    }
    // 窓を閉じる。書き出している間・保存の窓の途中・始めの途中は閉じられず false
    function closeExport() {
      if (!getView().canExportClose) return false;
      dropExportDialog();
      emit('export');
      return true;
    }
    function setExportFormat(fmt) {
      if (EXPORT_FORMATS.indexOf(fmt) < 0) throw new RangeError('unknown export format: ' + String(fmt));   // 開発者向け。画面には出ない（日本語は書かない: test_web_i18n_js）
      exportFormat = fmt;
      exportNote = null;
      emit('export');
      return fmt;
    }
    // 書き出しの 3 つの POST。頼みを出した窓の番号と、出した時の状態を控え、返事（届かなかった場合を含む）を理由の文に結び付ける。
    //   受け付けられた: 文なし。親の理由の名前が在る: その名前。理由が無い失敗（HTTP 500・時間切れ・つながらない・理由なしの断り）:
    //   REASON_REQUEST_FAILED。ただし、保存の窓・始めるの返事が届かなかった（時間切れ・つながらない）時は、状態の返事で結果を見てから決める
    //   （exportWatch。保存の窓は、選んでいる間に時間切れになるのがふつう）。「やめる」の理由なしの断りは、走っている回が無いだけなので文を出さない
    //
    // 理由の文と見張りの表（保存の窓。返事 × 親の last_pick。applyState の見張りと、下の onEnd が、この表のとおり）:
    //   返事が届いた（200 の JSON）: 理由つき → その理由（dialog_cancelled・受けた時は無し）／理由なしの断り → request_failed。
    //     置くのは、頼みを出した時と状態の見分け（exportSigBase）が同じ時だけ（違えば、古い理由なので置かない）
    //   返事が届いたが読めない（HTTP 500・JSON でない）: request_failed（同じく見分けが同じ時だけ）
    //   返事が届かない（時間切れ・つながらない。「後から届く」返事は無い: request が時間切れで確定し、後の返事を捨てる）:
    //     頼みを出した時に last_pick が読めた親 → 見張る。終わるのは「窓の曲（last_pick.job が窓の曲の番号と同じ）の回で n が頼みの時より増えた」時だけ。
    //       終わったら: 受けた・dialog_cancelled → 無し／それ以外の断り → その理由（理由 null は request_failed）。
    //       終わらない組: n が増えていない・last_pick が null・別の曲の job・job が null・last_pick が読めない・選び中が偽（何度届いても終えない）。
    //       この間は文を出さない（予約された頼みか、親へ届かなかった頼みかは、n が増えるまで分からない）。出口: 選び直し・窓を閉じる（見張りを捨てる）
    //     頼みを出した時に読めなかった親（古い・job が無い形）→ 今までの見立て: 選び中が偽になって、保存先が変わっていなければ request_failed
    function exportRequest(kind, path, body) {
      const dlg = exportDialog;
      const dialogId = dlg ? dlg.id : null;
      const before = latest && latest.export ? latest.export : EXPORT_IDLE_STATE;
      const destBefore = destKey(before);
      const seqBefore = before.seq;
      // 保存の窓の頼みを出した時の last_pick の n（親が返さない・まだ無い時: 返さない=null／無い=0）
      const pickNBefore = before.lastPick === undefined ? null : (before.lastPick === null ? 0 : before.lastPick.n);
      // 頼みを出した時の状態の見分け。返事が届いた時に、これが変わっていれば、その返事の理由の文は置かない（古い理由を新しい状態に付けない）
      const baseBefore = exportSigBase(latest);
      exportNote = null;
      exportWatch = null;
      const isPick = kind === 'export_pick';
      const isStart = kind === 'export_start';
      return post(kind, path, body, true, function (r, replyKind) {
        if (isPick) exportPickSettling = true;
        else if (isStart && (r.accepted || !r.sent)) exportStartSettling = true;
        if (r.accepted) return;
        if (dialogId === null || !exportDialog || exportDialog.id !== dialogId) return;
        // 返事が届かなかった（時間切れ・つながらない）保存の窓・始めるは、状態の返事で見る（見張り。状態の読みは applyState）。
        // 保存の窓は、親が last_pick を返す親なら、増えた n の結果だけを待つ（選び中が偽になっただけでは終えない）
        if (!r.sent && isPick && !replyKind.replied) { exportWatch = { kind: 'pick', dialogId: dialogId, destKey: destBefore, seq: seqBefore, pickN: pickNBefore }; return; }
        if (!r.sent && isStart) { exportWatch = { kind: 'start', dialogId: dialogId, destKey: destBefore, seq: seqBefore }; return; }
        // ここから、文をすぐ置く返事: 親の返事が届いた（理由つき・理由なしの断り・読めない返事・HTTP の失敗）、やめるが届かなかった
        if (exportSigBase(latest) !== baseBefore) return;
        // 自分で保存の窓を閉じた事は、使う人が知っている。返事が届いた時も、状態から読む時（上の applyState）と同じく、文を出さない
        if (r.sent && r.reason) { if (r.reason !== REASON_DIALOG_CANCELLED) setExportNote(r.reason, isPick); }
        else if (kind !== 'export_cancel' || !r.sent) setExportNote(REASON_REQUEST_FAILED, isPick);
      });
    }
    // 保存の窓を親に出させる（選ばれた名前は、状態の返事の export.destination に出る）
    function exportPick() {
      const refused = exportGate('canExportPick');
      if (refused) return refused;
      return exportRequest('export_pick', 'api/export_pick', { job: latest.job, format: exportFormat });
    }
    // 書き出しを始める。その時の 4 パートの位置・ミュート・全体の位置を、そのまま送る（曲線は Python の側。画面が鳴らす値と同じ位置）
    function exportStart() {
      const refused = exportGate('canExportStart');
      if (refused) return refused;
      const mix = { gains: Object.assign({}, gains), muted: Object.assign({}, muted), master: master };
      return exportRequest('export_start', 'api/export_start', { job: latest.job, format: exportFormat, mix: mix });
    }
    function exportCancel() {
      const refused = exportGate('canExportCancel');
      if (refused) return refused;
      return exportRequest('export_cancel', 'api/export_cancel', {});
    }
    // 出来たファイルのフォルダを開く（親が、覚えているパスでエクスプローラーを開く）。送るのは曲の番号だけ
    function exportReveal() {
      const refused = exportGate('canExportReveal');
      if (refused) return refused;
      return exportRequest('export_reveal', 'api/export_reveal', { job: latest.job });
    }

    function playbackGuard(fn) {
      if (!getView().canPlay) return false;
      try { return fn(); } catch (e) { warn('playback', e); return false; }
    }
    function play() { return playbackGuard(function () { return mixer.play(); }); }
    function pause() { return playbackGuard(function () { return mixer.pause(); }); }
    function togglePlay() {
      return playbackGuard(function () { return mixer.state === 'playing' ? mixer.pause() : mixer.play(); });
    }
    function seekSeconds(sec) {
      return playbackGuard(function () { mixer.seekSeconds(sec); emit('seek'); return true; });
    }
    function setGain(part, value) {
      if (PARTS.indexOf(part) < 0) throw new RangeError('パートが不正: ' + part);
      if (typeof value !== 'number' || !Number.isFinite(value)) throw new TypeError('音量は数');
      const v = Math.min(1, Math.max(0, value));
      gains[part] = v;
      muted[part] = false;      // ミュート中にスライダーを動かしたら、ミュートを外してその音量で鳴らす（聞きたいから動かした）
      if (mixer) mixer.setGain(part, partAmp(v));
      emit('gain');
      return v;
    }
    // 全体の音量（0〜2）。パートの音量・ミュートの値は変えない。部品が無い間も値は覚え、次に作る部品へ渡す
    function setMasterGain(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) throw new TypeError('全体の音量は数');
      const v = Math.min(MASTER.max, Math.max(MASTER.min, value));
      master = v;
      if (mixer) mixer.setMasterGain(masterAmp(v));
      emit('gain');
      return v;
    }
    // ミュートの切り替え。押すと 0、もう一度押すと押す前の音量。メイン画面（音の入れ物がある間）だけ受け付ける
    function toggleMute(part) {
      if (PARTS.indexOf(part) < 0) throw new RangeError('パートが不正: ' + part);
      if (!getView().canPlay) return false;
      muted[part] = !muted[part];
      try { mixer.setGain(part, effectiveGain(part)); } catch (e) { warn('mute', e); }
      emit('gain');
      return muted[part];
    }
    function getPosition() {
      const ready = getView().canPlay;
      return { seconds: ready ? mixer.positionSeconds() : 0, duration: ready ? duration : 0,
               state: ready ? mixer.state : 'empty' };
    }

    function subscribe(fn) { subs.add(fn); return function () { subs.delete(fn); }; }

    function run() {
      if (running || disposed) return;
      running = true;
      enqueueQuery();
    }

    function dispose() {
      disposed = true;
      running = false;
      if (pollTimer !== null) { timers.clearTimeout(pollTimer); pollTimer = null; }
      abortLoading();
      activeACs.forEach(function (ac) { try { ac.abort(); } catch (e) { /* 無視 */ } });
      activeACs.clear();
      subs.clear();
    }

    return { run: run, dispose: dispose, subscribe: subscribe, getView: getView, getPosition: getPosition,
             pickSong: pickSong, startSeparation: startSeparation, cancelSeparation: cancelSeparation,
             play: play, pause: pause, togglePlay: togglePlay, seekSeconds: seekSeconds, setGain: setGain, toggleMute: toggleMute, setMasterGain: setMasterGain,
             openExport: openExport, closeExport: closeExport, setExportFormat: setExportFormat, exportPick: exportPick,
             exportStart: exportStart, exportCancel: exportCancel, exportReveal: exportReveal,
             refresh: function () { return enqueueQuery(); } };
  }

  return { create: create, DEFAULTS: DEFAULTS, PARTS: PARTS, MASTER: MASTER, KEYS: KEYS, LOAD_KEYS: LOAD_KEYS, text: text, messageForKind: messageForKind,
           normalize: normalize, EXPORT_FORMATS: EXPORT_FORMATS, EXPORT_STATUSES: EXPORT_STATUSES, FEATURE_EXPORT: FEATURE_EXPORT,
           REASON_LOCKED: REASON_LOCKED, REASON_REQUEST_FAILED: REASON_REQUEST_FAILED,
           REASON_DIALOG_CANCELLED: REASON_DIALOG_CANCELLED };
});
