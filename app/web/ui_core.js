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
//   - 分離済みの曲の窓（P2-6a-4b）: GET api/library で一覧を取り（窓を開いた時・開く／消すの返事の後・結果あり（R）に入った時・曲名が後ろで読まれている間）、
//     POST api/library_open（開く。分離は起こさない）・api/library_delete（消す。確かめの段を通った 1 件だけ。本文は id と key だけ）を送る。
//     画面へは getView() の canLibraryOpen と library を出す。開いた曲は、今の「別のジョブが来たら前の音を離して読み込む」道に乗る（鳴らさない）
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
    // 保存した位置の復元で、曲の終わりのこの秒数より手前までなら、その位置へ。以降は頭から（P2-5）。【仮置き】3 秒
    // （config/default.toml の [web] memory_end_margin_sec と同じ。tests/test_memory_parity.py が突き合わせる）
    memoryEndMarginSec: 3,
    // 鳴らしている間の位置の保存の間隔（秒）。【仮置き】5 秒。[web] memory_position_interval_sec と同じ
    memoryPositionIntervalSec: 5,
    // つまみを動かし続ける間の、保存のまとめる待ち（秒）。【仮置き】0.5 秒。[web] memory_debounce_sec と同じ
    memoryDebounceSec: 0.5,
    // 「分離済みの曲」の窓を開いている間、曲名（タグ）が後ろで読まれている限り、一覧を取り直す間隔（秒）。【仮置き】1 秒
    // （config/default.toml の [web] library_tag_poll_sec と同じ。tests/test_web_library_core.py が突き合わせる）
    libraryTagPollSec: 1,
  });
  const PARTS = Object.freeze(['vocals', 'drums', 'bass', 'other']);
  // 繰り返しの 4 状態（切・リピート・単曲・ランダム。押すたびにこの順で回る。app/memory.py の REPEAT_MODES と同じ）
  const REPEAT_MODES = Object.freeze(['off', 'all', 'one', 'shuffle']);
  const [REPEAT_OFF, , REPEAT_ONE] = REPEAT_MODES;

  // 親の好みから、繰り返しの状態を読む: repeat_mode が在ればそれ。無ければ、古い保存の repeat（真 = 単曲・偽 = 切）。どちらも無ければ undefined
  function readRepeatMode(prefs) {
    if (prefs.repeat_mode !== undefined) return prefs.repeat_mode;
    if (prefs.repeat === undefined) return undefined;
    return prefs.repeat ? REPEAT_ONE : REPEAT_OFF;
  }

  // 保存する好みの形。repeat を残すのは、古い版の道具が読んだ時に、単曲だけは同じに読めるようにするため
  function repeatPrefs(master, mode) {
    return { master, repeat: mode === REPEAT_ONE, repeat_mode: mode };
  }

  // 全体の音量の範囲と既定（mixer.js の MASTER_MIN・MASTER_MAX・MASTER_UNITY と同じ。試験が突き合わせる）。1 = 100%
  const MASTER = Object.freeze({ min: 0, max: 2, unity: 1 });
  // 再生の速さの範囲と既定（mixer.js の SPEED_DEFAULTS の minRate・maxRate と、config/default.toml の [web] speed_min_percent・speed_max_percent と同じ。
  // 試験が突き合わせる）。1 = 100%。step は刻み（speed_step_percent / 100）。画面のつまみの min・max・step（index.html）も同じ値
  const SPEED = Object.freeze({ min: 0.5, max: 1.5, unity: 1, step: 0.05 });
  // 速さの用意の状態（mixer.js の speedInfo().prep）。画面が文とつまみの押せるかを決める
  const SPEED_PREP = Object.freeze({ IDLE: 'idle', PREPARING: 'preparing', READY: 'ready', UNAVAILABLE: 'unavailable' });
  const SPEED_PREP_VALUES = Object.freeze(Object.keys(SPEED_PREP).map(function (k) { return SPEED_PREP[k]; }));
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
  const REASON_UNSAVED = 'unsaved';   // 開く: 保存していない並びがあるので、親が断った
  // 使う人が保存の窓を閉じた（選ばなかった）。last_pick にこの理由が出ても、文は出さない（Python の側の名前: app/exporter.py）
  const REASON_DIALOG_CANCELLED = 'dialog_cancelled';
  // 機能の口の返事が欠けている・形が悪い時の既定: 開いている扱い（表示だけ。断るのは Python の側）
  const FEATURE_DEFAULT_OPEN = true;

  // ---- 分離済みの曲の窓（P2-6a-4b）。親の口（GET api/library・POST api/library_open・api/library_delete）と、
  // 画面（ui.js）へ出す物（getView の canLibraryOpen・library）の扱い ----
  // 開く・消すを親が受ける状態（app/jobs.py の open_cached・delete_guard と同じ。B・C・D・G は親が断る）。真の定数
  const LIBRARY_STATES = 'ASR';
  // 親が忙しい（上の状態でない）間、窓の上の 1 行に出す理由の名前（行ごとには出さない）
  const LIBRARY_REASON_BUSY = 'busy';
  // いま開いている曲と同じ曲の結果を消せない理由の名前（行ごとに出す）
  const LIBRARY_BLOCK_IN_USE = 'in_use';
  // 頼みの種類（pendingKinds の名前）。同じ種類の頼みは、返事が来るまで二重に出さない
  const KIND_LIBRARY_OPEN = 'library_open';
  const KIND_LIBRARY_DELETE = 'library_delete';
  const KIND_SETTINGS_PICK = 'settings_pick';

  // 親の GET api/library の返事を、画面が使う形にする。形が悪ければ null（画面は「一覧が出せない」にする）。
  // 行は、id（結果のフォルダの名前）が文字列の物だけ使う（操作できない行は出さない）。返事のパスは、元の曲の在るフォルダ（folder）だけ
  function normalizeLibrary(raw) {
    if (!raw || typeof raw !== 'object' || !Array.isArray(raw.items)) return null;
    const failed = raw.failed === true;
    const items = failed ? [] : raw.items.filter(function (r) { return r && typeof r === 'object' && typeof r.id === 'string' && r.id !== ''; }).map(function (r) {
      return {
        id: r.id,
        key: typeof r.key === 'string' ? r.key : null,
        title: typeof r.title === 'string' && r.title !== '' ? r.title : null,
        artist: typeof r.artist === 'string' && r.artist !== '' ? r.artist : null,
        album: typeof r.album === 'string' && r.album !== '' ? r.album : null,
        folder: typeof r.folder === 'string' && r.folder !== '' ? r.folder : null,
        seconds: typeof r.seconds === 'number' && Number.isFinite(r.seconds) && r.seconds >= 0 ? r.seconds : null,
        bytes: typeof r.bytes === 'number' && Number.isFinite(r.bytes) && r.bytes >= 0 ? r.bytes : 0,
        valid: r.valid === true,
        stale: r.stale === true,
      };
    }).map(function (r) { return { ...r, fields: searchFields(r) }; });
    const num = function (v, dflt) { return typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : dflt; };
    return {
      failed: failed,
      items: items,
      count: failed ? 0 : num(raw.count, items.length),
      totalBytes: failed ? 0 : num(raw.total_bytes, items.reduce(function (a, r) { return a + r.bytes; }, 0)),
      warn: !failed && raw.warn === true,
      warnBytes: num(raw.warn_bytes, 0),
      tagsPending: !failed && raw.tags_pending === true,
    };
  }

  // 分離済みの曲の検索。比べる字は、NFKC → 小文字 → カタカナをひらがなへ、の順で揃える。
  // カタカナ（ァ〜ヶ・ヽヾ）とひらがなは、Unicode の上で同じ並びで、この差だけ離れている（文字の表による定数）
  const KATAKANA_RE = /[ァ-ヶヽヾ]/g;
  const KATAKANA_TO_HIRAGANA = 0x60;
  function foldSearch(text) {
    return text.normalize('NFKC').toLowerCase().replace(KATAKANA_RE, function (c) { return String.fromCharCode(c.charCodeAt(0) - KATAKANA_TO_HIRAGANA); });
  }
  // 検索に使う字は、一覧を受け取った時に 1 回だけ揃える（打つたびに全部の曲を揃え直さない）
  function searchFields(row) {
    return [row.title, row.artist, row.album, row.folder].filter(function (f) { return typeof f === 'string'; }).map(foldSearch);
  }
  // 空白（全角を含む）で区切った言葉の全部が、題名・アーティスト・アルバム・フォルダのどれかに含まれる行だけを残す
  function searchFilter(query) {
    const words = foldSearch(query).split(/\s+/).filter(function (w) { return w !== ''; });
    return function (row) {
      return words.every(function (w) { return row.fields.some(function (f) { return f.indexOf(w) >= 0; }); });
    };
  }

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

  // ---- 保存と復元（P2-5）----
  // 親の返事の memory を確かめる。形が悪い項目だけ捨てる（全体は捨てない）。返すのは常に { key, prefs, song }（memory が辞書でなければ null）
  //   key: 小文字の 64 桁 16 進 | null ／ prefs: { master?: 0〜MASTER.max の数, repeat?: 真偽, repeat_mode?: 繰り返しの状態 } ／ song: { gains?, muted?, position_frame?, section?, seq? } | null
  function isFiniteNum(v) { return typeof v === 'number' && Number.isFinite(v); }
  function normalizeMemory(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    const key = typeof raw.key === 'string' && /^[0-9a-fA-F]{64}$/.test(raw.key) ? raw.key.toLowerCase() : null;
    // prefs が無い・辞書でない（好みを読めなかった返事）は null。有効な空の辞書（好みをまだ覚えていない）は {} で、別に扱う
    let prefs = null;
    if (raw.prefs && typeof raw.prefs === 'object' && !Array.isArray(raw.prefs)) {
      prefs = {};
      if (isFiniteNum(raw.prefs.master) && raw.prefs.master >= MASTER.min && raw.prefs.master <= MASTER.max) prefs.master = raw.prefs.master;
      if (typeof raw.prefs.repeat === 'boolean') prefs.repeat = raw.prefs.repeat;
      if (REPEAT_MODES.includes(raw.prefs.repeat_mode)) prefs.repeat_mode = raw.prefs.repeat_mode;
    }
    let song = null;
    if (raw.song && typeof raw.song === 'object' && !Array.isArray(raw.song)) {
      song = {};
      const rg = raw.song.gains;
      if (rg && typeof rg === 'object' && !Array.isArray(rg)) {
        const out = {};
        PARTS.forEach(function (p) { if (isFiniteNum(rg[p]) && rg[p] >= 0 && rg[p] <= 1) out[p] = rg[p]; });
        if (Object.keys(out).length > 0) song.gains = out;
      }
      const rm = raw.song.muted;
      if (rm && typeof rm === 'object' && !Array.isArray(rm)) {
        const out = {};
        PARTS.forEach(function (p) { if (typeof rm[p] === 'boolean') out[p] = rm[p]; });
        if (Object.keys(out).length > 0) song.muted = out;
      }
      if (isInt(raw.song.position_frame)) song.position_frame = raw.song.position_frame;
      if (isInt(raw.song.seq)) song.seq = raw.song.seq;
      const rs = raw.song.section;
      if (rs && typeof rs === 'object' && isInt(rs.start_frame) && isInt(rs.end_frame)
          && rs.start_frame >= 0 && rs.end_frame > rs.start_frame) {
        song.section = { start_frame: rs.start_frame, end_frame: rs.end_frame };
      }
    }
    return { key: key, prefs: prefs, song: song };
  }

  // 保存した位置（フレーム）→ 曲を開いた時の位置。整数でない・負・曲の長さ以上 → 0。曲の終わりの marginSec 秒手前以降 → 0
  // （閾値ちょうどは 0、1 フレーム手前はその位置）。純粋な関数。
  // 曲を開く時には、いまは使わない（041: 開いた時は 0 秒から）。位置の保存の仕組みと一緒に、片付けは別の件
  function restoreFrame(saved, totalFrames, sampleRate, marginSec) {
    if (typeof saved !== 'number' || !Number.isInteger(saved) || saved < 0) return 0;
    if (typeof totalFrames !== 'number' || !Number.isInteger(totalFrames) || totalFrames <= 0) return 0;
    if (saved >= totalFrames) return 0;
    const m = isFiniteNum(marginSec) && marginSec >= 0 && isFiniteNum(sampleRate) && sampleRate > 0 ? Math.round(marginSec * sampleRate) : 0;
    return saved >= totalFrames - m ? 0 : saved;
  }

  function normalizePlaylist(raw) {
    if (!raw || !isInt(raw.rev) || !isInt(raw.max) || raw.max < 1 || !Array.isArray(raw.items)) return null;
    const items = [];
    for (const item of raw.items) {
      if (!item || typeof item.key !== 'string' || !item.key || typeof item.title !== 'string' ||
          !['ready', 'needs_split', 'missing'].includes(item.status)) return null;
      items.push({ key: item.key, title: item.title || null, status: item.status });
    }
    const failed = raw.failed === true;
    return { rev: raw.rev, max: raw.max, failed, items: failed ? [] : items };
  }

  // まとめて足した結果の 6 つの数（親の D1 と同じ名前）
  const PICK_COUNTS = ['added', 'duplicate', 'unsupported', 'unreadable', 'full', 'over_batch'];
  function isPickReply(raw) { return !!raw && typeof raw.accepted === 'boolean'; }
  // 画面に知らせる結果にする（isPickReply を通った物だけ渡す）。自分でやめた時は null（何も知らせない）
  function pickOutcome(raw) {
    const reason = strOrNull(raw.reason);
    if (reason === REASON_DIALOG_CANCELLED) return null;
    const out = { accepted: raw.accepted, reason: !raw.accepted && reason === null ? REASON_REQUEST_FAILED : reason };
    PICK_COUNTS.forEach(function (name) { out[name] = isInt(raw[name]) ? raw[name] : 0; });
    return out;
  }
  // 形の悪い last_pick は無い物として扱う（状態の返事は捨てない）
  function normalizeLastPick(raw) { return isPickReply(raw) && isInt(raw.n) ? raw : null; }

  // 一覧のファイルの知らせ（状態の playlist.file。032 の D3）。形が悪い・無い時は null（状態の返事は捨てない）
  const FILE_OPS = ['save', 'open'];
  function normalizeFileLast(raw) {
    if (raw === null) return null;
    if (!raw || !isInt(raw.n) || !FILE_OPS.includes(raw.op) || typeof raw.accepted !== 'boolean' ||
        !(raw.reason === null || typeof raw.reason === 'string')) return undefined;
    return { n: raw.n, op: raw.op, accepted: raw.accepted, reason: raw.reason };
  }
  function normalizePlaylistFile(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    if (!(raw.name === null || typeof raw.name === 'string') || typeof raw.dirty !== 'boolean') return null;
    const last = normalizeFileLast(raw.last);
    return last === undefined ? null : { name: raw.name, dirty: raw.dirty, last };
  }

  function normalizePlaylistNav(raw) {
    if (!raw || !isInt(raw.rev) || !raw.nav) return null;
    const nav = {};
    for (const mode of REPEAT_MODES) {
      const row = raw.nav[mode];
      if (!row || typeof row.next !== 'boolean' || typeof row.prev !== 'boolean') return null;
      nav[mode] = { next: row.next, prev: row.prev };
    }
    return { rev: raw.rev, failed: raw.failed === true, nav };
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
    const sourceKind = data.source_kind;
    return { state: st, job, select_id: sel, name: strOrNull(data.name), error: strOrNull(data.error),
             source_kind: sourceKind === 'original' || sourceKind === 'stems' ? sourceKind : null,
             notice: strOrNull(data.notice), progress: prog,
             features: normalizeFeatures(data.features), export: exp,
             memory: data.memory === undefined ? null : normalizeMemory(data.memory),
             playlistRev: data.playlist && isInt(data.playlist.rev) ? data.playlist.rev : null,
             playlistSeq: data.playlist && Number.isInteger(data.playlist.seq) ? data.playlist.seq : null,
             playlistPicking: !!data.playlist && data.playlist.picking === true,
             playlistLastPick: data.playlist ? normalizeLastPick(data.playlist.last_pick) : null,
             playlistFile: data.playlist ? normalizePlaylistFile(data.playlist.file) : null,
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
    let playOriginalNote = null;
    function isOriginal() { return latest !== null && latest.source_kind === 'original'; }
    let failCount = 0;
    let offline = false;
    let epoch = 0;              // POST の始まりと終わりで増える。問い合わせの前後で変わったら、その返事は古い
    let postInFlight = 0;
    const pendingKinds = new Set();
    const playlistGoKind = 'playlist_go';
    const playlistSelectKind = 'playlist_select';
    let playlistNote = null;
    let playlistList = null;
    let playlistNav = null;
    let playlistAppliedAt = null;
    let playlistIntake = null;
    let playlistRetry = false;
    // ---- 列の編集（P2-6b 段 3c-2）----
    const playlistEditKind = 'playlist_edit';
    const playlistPickKind = 'playlist_pick';
    const playlistFileKind = 'playlist_file';
    let fileRequest = null;     // 保存・開くの頼み: { op, n, unknown }。null でない間は busy（結果が決まるまで）
    let askDiscard = false;     // 親が「保存していない並びがある」と断った。画面が捨ててよいかを聞く
    let fileNote = null;        // 保存・開くが断られた理由: { op, reason }
    let fileSaved = null;       // 保存が受かった直後の名前
    // 読める返事の後、次の状態を当てるまで真。返事より前に出した問い合わせは epoch の違いで捨てられるので、次に当たるのは返事の後の問い合わせ。
    // この間は、古い dirty・列・last.n で開く・保存・まとめて足すを始めさせず、古い picking も「足しています」に使わない
    let fileSettling = false;
    let editNote = null;        // { op, reason }
    let editRequest = null;     // 返事待ちの編集: { discard }。discard は「知らせを置かない」
    let editDoneCount = 0;      // 終わった編集の POST の数。組を出した時の値で「POST の後に出した組か」を見分ける
    let editWait = false;       // 編集の後の待ち（新しい並びが当たるまで、古い並びで位置を数えない）
    let pickWatch = null;       // まとめて足す頼み: { n, replied, unknown, discard }。null でない間は picking
    let pickResult = null;
    let advanceMark = null;
    let advanceWaiting = null;
    let advanceReq = null;      // 出した進む頼みの札。印とは別に持つ（読み込みの失敗で印が消えても、open の返事で進み待ちを始める）。ほかの開く頼み・捨てるで消す
    let endedTimer = null;
    let endedRequest = false;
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
    // 1 曲の繰り返しの入・切（好み）。持ち主は芯。部品を作り直す時に渡し直し、曲を替えても残す（部品が無い間も替えられる）。
    // 区間（A・B）は曲のもの: 持ち主は部品（sectionInfo()）で、芯は写しを持たない（読んで描くだけ）
    let repeatMode = REPEAT_OFF;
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
    // 保存と復元（P2-5）
    const memoryEndMarginSec = isFiniteNum(cfg.memoryEndMarginSec) && cfg.memoryEndMarginSec >= 0 ? cfg.memoryEndMarginSec : DEFAULTS.memoryEndMarginSec;
    let playableKey = null;     // いま鳴らせる曲の鍵（復元を当て終えた時に覚える。曲を離れると外す）。段 D の保存が使う。無ければ曲の保存は出さない
    let restoring = false;      // 復元で値を当てている最中（部品の知らせ transport:seek などを、利用者の操作と取り違えないための印）
    let prefsSettled = false;   // 起動して最初の、形の正しい状態の返事の好み（全体の音量・繰り返し）を処理し終えた
    // 利用者が自分で替えた好み（公開の setMasterGain・setRepeat が立てる。復元は内部の口を通るので立てない）。立っていたら、好みの復元は当てない
    const prefsTouched = { master: false, repeat: false };
    // 保存を送る係（P2-5 段 D）。送り先は request を直に使う（post は epoch を進めて状態の返事を捨てさせるので通さない）
    const memoryDebounceSec = isFiniteNum(cfg.memoryDebounceSec) && cfg.memoryDebounceSec >= 0 ? cfg.memoryDebounceSec : DEFAULTS.memoryDebounceSec;
    const memoryPositionIntervalSec = isFiniteNum(cfg.memoryPositionIntervalSec) && cfg.memoryPositionIntervalSec > 0
      ? cfg.memoryPositionIntervalSec : DEFAULTS.memoryPositionIntervalSec;
    let memDebounceTimer = null;     // まとめる待ち（S1）
    let memIntervalTimer = null;     // 鳴らしている間の連鎖（S3）
    let memBuilding = false;         // 送る中身を組んでいる最中（部品の読みが知らせを返す入れ子を避ける）
    let memBusy = false;             // 送っている最中（次は送り終わってから、順に）
    let memWarned = false;
    // 曲の覚え（曲の鍵ごと）。この窓が決めた値と、親がまだ受け取ったと答えていない変更を、窓が生きている間ここに持つ。
    // memory.json に書くのはこの窓だけなので、ここに在る値は親の返事より新しい
    //   鍵 → { mix: { gains, muted }, pos, section: undefined（この窓では触っていない）| null（消した）| { start_frame, end_frame },
    //          songUnacked: 音量・ミュート・位置が未確認, sectionUnacked: 区間が未確認 }
    const songMemo = new Map();
    let opened = null;               // いま鳴らせる曲の、変わったかを比べる元 { mix, pos }（開いた時に当てた値。変わるたびに進める）
    const memQueue = [];             // 送る順を待つ曲の鍵（重ねて置かない）。中身は、送る時に songMemo から組む
    let queuedPrefs = null;          // まだ送っていない好み
    let lastSentPrefs = null;        // 好みの、前に送った（または親が持つ）中身の JSON 文字列
    // 保存の頼みに付ける順 [窓の名前, 通し番号]。時間切れで見限った頼みが、後の頼みより遅れて親で書かれるのを、親が番号で断る
    const memWindow = String(Date.now());
    let memOrder = 0;
    let memRetryTimer = null;        // 曲の保存が失敗した後の、送り直しの待ち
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
    // 「選んだ区間だけを書き出す」の選び（P2-4 B2）。窓に結び付く: 窓を開いた時に、区間が有効なら入・無ければ切（openExport）。
    // 窓を閉じる・捨てると切に戻る（dropExportDialog）。窓を開いている間に区間が有効でなくなったら、syncExportSection が切に戻す。
    // 切にした後は、同じ窓の中で勝手に入へ戻さない
    let exportSectionOn = false;

    // 分離済みの曲の窓（P2-6a-4b）
    let libDlg = null;          // 窓が開いている間: { id, loaded, failed, items, count, totalBytes, warn, warnBytes, tagsPending }。窓を開くたびに作り直す（前の一覧は見せない）
    let libDlgCount = 0;
    let libFetchSeq = 0;        // 一覧を取る頼みの番号。最後に出した頼みの返事だけ使う（窓を閉じる・開き直すと増える＝出ている頼みの返事は捨てる）
    let libTagTimer = null;     // 曲名が後ろで読まれている間の、一覧の取り直しの予約
    let libConfirm = null;      // 消す前の確かめの段: { id, key, title, bytes }（一覧の行から写した物。消す頼みは、ここの id と key だけを送る）
    let libNote = null;         // 断られた理由: { reason, sig }。sig は置いた時の親の状態（状態か番号が替わったら消える）

    // 設定の窓（既定のフォルダ）。開いている間: { id, loaded, failed, settings, picking, note, seq }。seq より古い取得の返事は捨てる
    let setDlg = null;
    let setDlgCount = 0;

    function emit(reason) {
      subs.forEach(function (fn) { try { fn(reason); } catch (e) { warn('subscriber', e); } });
    }

    // ---- 通信 ----
    // 1 件の要求。時間切れ・つながらない・200 でない・JSON でない、を kind で返す（reject しない）
    function request(url, init, timeoutMs, expectedStatus) {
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
        if (timeoutMs > 0) {   // 0 は上限なし（人がフォルダを選ぶ間は、いつまでかかるか分からない）
          tid = timers.setTimeout(function () {
            timedOut = true;
            try { ac.abort(); } catch (e) { /* 無視 */ }
            finish({ kind: 'timeout' });
          }, timeoutMs);
        }
        let p;
        try {
          p = Promise.resolve(fetchFn(url, Object.assign({ cache: 'no-store', signal: ac.signal }, init)));
        } catch (e) { finish({ kind: 'network' }); return; }
        p.then(function (res) {
          if (settled) return undefined;
          if (!res || !res.ok || (expectedStatus !== undefined && res.status !== expectedStatus)) {
            finish({ kind: 'http', status: res ? res.status : null });
            return undefined;
          }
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
        dropLibrary();            // 分離済みの曲の窓も同じ
        setDlg = null;            // 設定の窓も同じ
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
          if (wasOffline) playlistRetry = true;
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
                                    body: JSON.stringify(body) }, kind === KIND_SETTINGS_PICK ? 0 : cfg.postTimeoutSec * 1000,
                     kind === 'play_original' || kind === playlistPickKind ? 200 : undefined).then(function (r) {
        postInFlight--;
        epoch++;
        const accepted = r.kind === 'ok' && !!r.data && r.data.accepted === true;
        let result = accepted;
        if (wantReason) {
          const sent = r.kind === 'ok' && !!r.data;
          result = { accepted: accepted, sent: sent, reason: sent ? strOrNull(r.data.reason) : null };
          // 2 つ目の引数: 親の返事（HTTP の応答）が届いたか。読めない返事・200 でない返事も「届いた」（時間切れ・つながらないだけが「届かない」）
          if (onEnd && !disposed) onEnd(result, { replied: r.kind === 'ok' || r.kind === 'http' || r.kind === 'bad_json' }, r.data);
        }
        if (kind) pendingKinds.delete(kind);
        if (!disposed) { emit('post'); schedulePoll(0); }
        return result;
      });
    }

    // ---- 保存と復元（P2-5 段 D）: 音量・ミュート・位置・好みを、親の api/memory_save へ送る ----
    // いま鳴らせる曲の、音量・ミュートと位置。位置は部品の positionFrames()（曲の中の位置。速さは送らない）。
    // 読めなかった時（口が無い・例外・数でない）は undefined（親は、載っていない項目の前の値を残す。頭へ戻った事にしない）
    function readSong() {
      const g = {}; const m = {};
      PARTS.forEach(function (p) { g[p] = gains[p]; m[p] = muted[p]; });
      let pos = null;
      try { pos = typeof mixer.positionFrames === 'function' ? mixer.positionFrames() : null; } catch (err) { warn('memory_position', err); }
      return { mix: { gains: g, muted: m }, pos: isFiniteNum(pos) ? Math.max(0, Math.round(pos)) : undefined };
    }
    // 前に比べた値から変わったか。位置は、両方に在る時だけ比べる
    function songChanged(cur) {
      return JSON.stringify(cur.mix) !== JSON.stringify(opened.mix)
        || (cur.pos !== undefined && opened.pos !== undefined && cur.pos !== opened.pos);
    }
    // いまの曲の覚えを、いまの値にする（覚えが無ければ作る）。変わっていれば未確認にして、比べる元も進める
    function updateMemo(cur) {
      let rec = songMemo.get(playableKey);
      if (!rec) { rec = { section: undefined, songUnacked: false, sectionUnacked: false }; songMemo.set(playableKey, rec); }
      // 位置が今だけ読めない時は、まだ受け取られていない位置を引き継ぐ
      if (cur.pos !== undefined || !rec.songUnacked) rec.pos = cur.pos;
      rec.mix = cur.mix;
      if (songChanged(cur)) rec.songUnacked = true;
      opened = { mix: cur.mix, pos: cur.pos !== undefined ? cur.pos : opened.pos };
      return rec;
    }
    // いま鳴らせる曲の値が変わっていれば、覚えに取る（読み込み中・復元の前の既定の値で、別の曲の記録を上書きしない）。
    // 位置の項目が片方に無い（その時だけ読めなかった）事を、曲の値の変化と取り違えない（触っていない曲に、既定の値の記録を作らない）
    function captureSong() {
      if (memBuilding || playableKey === null || !mixer || holdsJob === null) return;
      memBuilding = true;
      try {
        const cur = readSong();
        if (opened.pos === undefined) opened.pos = cur.pos;   // 開いた時に読めなかった位置は、最初に読めた値を元にする（送らない）
        if (!songChanged(cur)) return;
        updateMemo(cur);
        queueSong(playableKey);
      } finally { memBuilding = false; }
    }
    // 好みの分は、起動して最初の好みを処理し終えた後だけ。前に送った中身と同じ物は送らない
    function capturePrefs() {
      if (!prefsSettled) return;
      const prefs = repeatPrefs(master, repeatMode);
      const j = JSON.stringify(prefs);
      if (lastSentPrefs !== j) { lastSentPrefs = j; queuedPrefs = prefs; }
    }
    function prefsJson() { return JSON.stringify(repeatPrefs(master, repeatMode)); }
    function isUnacked(rec) { return rec.songUnacked || rec.sectionUnacked; }
    function queueSong(key) { if (!memQueue.includes(key)) memQueue.push(key); }
    // 保存の機会ごと: 未確認の残っている曲を全部（前に失敗した分も）順に並べて、送る
    function sendUnacked() {
      songMemo.forEach(function (rec, key) { if (isUnacked(rec)) queueSong(key); });
      pumpMemory();
    }
    // 失敗した曲の分は、次の保存の機会が無くても、間を置いて送り直す
    function armMemoryRetry() {
      if (disposed || memRetryTimer !== null) return;
      memRetryTimer = timers.setTimeout(function () { memRetryTimer = null; sendUnacked(); }, memoryPositionIntervalSec * 1000);
    }
    // 受け取られた。載せた値がいまの最新と同じ項目だけを確認済みにする（古い値の受け取りでは、最新の値は未確認のまま）
    function ackSong(key, song) {
      const rec = songMemo.get(key);
      if (JSON.stringify([song.gains, song.muted]) === JSON.stringify([rec.mix.gains, rec.mix.muted])
          && song.position_frame === rec.pos) rec.songUnacked = false;
      if (song.section !== undefined && JSON.stringify(song.section) === JSON.stringify(rec.section)) rec.sectionUnacked = false;
    }
    function pumpMemory() {
      if (memBusy || disposed) return;
      let key = null; let rec = null;
      while (rec === null && memQueue.length) {
        key = memQueue.shift();
        if (isUnacked(songMemo.get(key))) rec = songMemo.get(key);
      }
      const prefs = queuedPrefs;
      if (rec === null && !prefs) return;
      queuedPrefs = null;
      memBusy = true;
      const e = {};                    // 頼みの本文
      if (rec !== null) {
        e.key = key;
        e.song = { gains: rec.mix.gains, muted: rec.mix.muted };
        if (rec.pos !== undefined) e.song.position_frame = Math.max(0, Math.round(rec.pos));
        // 区間は、未確認の間だけ、いつも最新の値を載せる（null = 覚えを消す）
        if (rec.sectionUnacked) e.song.section = rec.section;
      }
      if (prefs) e.prefs = prefs;
      e.order = [memWindow, ++memOrder];
      request(base + 'api/memory_save', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                          body: JSON.stringify(e) }, cfg.postTimeoutSec * 1000).then(function (r) {
        memBusy = false;
        if (disposed) return;
        if (r.kind === 'ok' && r.data && r.data.accepted === true) {
          if (e.song) ackSong(e.key, e.song);
        } else {
          // 失敗は画面に出さない。曲の分は未確認のまま残して送り直す。好みは、次の保存の機会に同じ中身を送れるようにする
          if (e.song) armMemoryRetry();
          if (prefs && lastSentPrefs === JSON.stringify(prefs)) lastSentPrefs = null;
          if (!memWarned) { memWarned = true; warn('memory_save', r.kind); }
        }
        pumpMemory();
      });
    }
    // 待たずに今の値を 1 回（S2・S3・pagehide の入口）。復元の最中は何もしない
    function flushMemory() {
      if (disposed || restoring) return;
      if (memDebounceTimer !== null) { timers.clearTimeout(memDebounceTimer); memDebounceTimer = null; }
      captureSong();
      capturePrefs();
      sendUnacked();
    }
    // 利用者の操作の後（S1）: 続けて来る間は待ち直し、止まって memoryDebounceSec 後に 1 回
    function scheduleMemory() {
      if (disposed || restoring) return;
      if (memDebounceTimer !== null) timers.clearTimeout(memDebounceTimer);
      memDebounceTimer = timers.setTimeout(function () { memDebounceTimer = null; flushMemory(); }, memoryDebounceSec * 1000);
    }
    // 鳴らしている間の連鎖（S3）。止まれば止める
    function stopMemoryChain() {
      if (memIntervalTimer !== null) { timers.clearTimeout(memIntervalTimer); memIntervalTimer = null; }
    }
    function armMemoryChain() {
      if (disposed || memIntervalTimer !== null) return;
      memIntervalTimer = timers.setTimeout(function () {
        memIntervalTimer = null;
        if (disposed || !mixer || mixer.state !== 'playing') return;
        flushMemory();
        armMemoryChain();
      }, memoryPositionIntervalSec * 1000);
    }
    // 部品の知らせを受けた時（S2・S3）。ここでは部品を読むだけで、操作しない
    function onTransportForMemory(state, reason) {
      if (disposed || restoring) return;
      if (state === 'playing' && playableKey !== null) armMemoryChain(); else stopMemoryChain();
      if (reason === 'pause' || reason === 'ended' || reason === 'stop') flushMemory();
    }
    // 曲を離れる時（S4）: いまの値を古い曲の鍵で 1 回送り、待ちと連鎖を消してから鍵を外す。
    // 呼ぶのは、4 パートを 100% へ戻す前・部品の clear の前（戻した値・clear の知らせの値を、古い曲の鍵へ書かない）
    function leaveMemory() {
      if (playableKey !== null) flushMemory();
      stopMemoryChain();
      playableKey = null;
    }

    // ---- 親の状態に合わせる（返事を受けるたびに 1 か所で行う）----
    function abortLoading() {
      if (loading) { const l = loading; loading = null; try { l.ac.abort(); } catch (e) { /* 無視 */ } }
    }
    function releaseSound() {
      leaveMemory();   // 先に: 100% へ戻す前・clear の前に、いまの値を古い曲の鍵で送る（抱-2）
      if (mixer && holdsJob !== null) { try { mixer.clear(); } catch (e) { warn('clear', e); } }
      const held = holdsJob !== null;   // 曲を鳴らせる状態から離れる時だけ、パートの音量を戻す
      holdsJob = null; reportedJob = null; duration = 0;
      playableKey = null;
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
      exportSectionOn = false;
    }
    // 区間の選びが入のまま、区間が有効でなくなった（消した・片方だけになった・曲が替わった）時は、切に戻す。
    // 入のまま範囲なしで全部を書き出す事が起きないようにする。戻った時は true（呼ぶ側が知らせる）
    function syncExportSection() {
      if (!exportSectionOn) return false;
      if (exportDialog !== null && sectionView(true).valid) return false;
      exportSectionOn = false;
      return true;
    }
    // 理由の文を置く。見分けは、置いた時のいまの状態（latest）。その後に状態が変わったら消す。
    // rebase が真（保存の窓の頼みの返事から置く文）: 頼み自身が last_pick の n を増やすので、次に届く状態で 1 回だけ、n の基準を取り直す
    function setExportNote(reason, rebase) {
      exportNote = { reason: reason, dialogId: exportDialog ? exportDialog.id : null,
                     base: exportSigBase(latest), pick: exportSigPick(latest), rebase: rebase === true };
    }

    // 起動して最初に届いた、形の正しい返事の好みを、利用者がまだ触っていない項目だけ当てる（R2）。1 回だけ。
    // 当てるのは内部の口（prefsTouched を立てない・emit しない）。部品が無ければ値だけ覚え、次に作る部品へ渡る
    function settlePrefs(s) {
      if (prefsSettled) return;
      // 返事に memory が無い・形が悪い（親が古い・壊れた返事）間は、処理し終えた事にしない。
      // 親の好みを読めていないのに、画面の既定の値を好みとして送って、親が持つ値を上書きしないため（好みの保存は prefsSettled の後だけ）
      if (!s.memory || !s.memory.prefs) return;
      prefsSettled = true;
      const pf = s.memory.prefs;
      // 親が持つ好み（無い項目は既定）を、「前に送った中身」の土台にする。当てた値と同じなら送らない。
      // 起動の前に利用者が触っていて親の値と違うなら、ここから保存の予約を出す
      const savedMode = readRepeatMode(pf);
      lastSentPrefs = JSON.stringify(repeatPrefs(
        pf.master !== undefined ? pf.master : MASTER.unity, savedMode ?? REPEAT_OFF));
      if (pf.master !== undefined && !prefsTouched.master) {
        master = pf.master;
        if (mixer) { try { mixer.setMasterGain(masterAmp(master)); } catch (e) { warn('master', e); } }
      }
      if (savedMode !== undefined && !prefsTouched.repeat && savedMode !== repeatMode) {
        repeatMode = savedMode;
        applyMixerRepeat();
      }
      if (prefsJson() !== lastSentPrefs) scheduleMemory();
    }

    // ---- 分離済みの曲の窓（P2-6a-4b）----
    function libSig() { return latest ? latest.state + ':' + String(latest.job) : ''; }
    // 親が開く・消すを受けない状態（B・C・D・G）か、親の状態がまだ分からない
    function libParentBusy() { return !latest || offline || LIBRARY_STATES.indexOf(latest.state) < 0; }
    function libPending() { return pendingKinds.has(KIND_LIBRARY_OPEN) || pendingKinds.has(KIND_LIBRARY_DELETE); }
    // いま開いている曲（親が D・R の曲）の指紋（meta.source.sha256。小文字）。分からなければ null
    function libPlayingKey() {
      if (!latest || (latest.state !== 'R' && latest.state !== 'D') || !latest.memory || typeof latest.memory.key !== 'string') return null;
      return latest.memory.key.toLowerCase();
    }
    function setLibNote(reason) { libNote = { reason: reason, sig: libSig() }; }
    function stopLibTag() { if (libTagTimer !== null) { timers.clearTimeout(libTagTimer); libTagTimer = null; } }
    // 窓を捨てる（出ている一覧の頼みの返事も、番号を進めて捨てる）
    function dropLibrary() {
      stopLibTag();
      libFetchSeq++;
      libDlg = null;
      libConfirm = null;
      libNote = null;
    }
    // 返事の一覧を窓へ当てる。確かめの段の相手が一覧から消えた・指紋が替わったら、確かめの段をやめる。
    // 曲名が後ろで読まれている間（tags_pending）は、決まった間隔で取り直す
    function applyLibrary(lib) {
      const d = libDlg;
      d.loaded = true;
      if (lib === null) { d.failed = true; d.items = []; d.count = 0; d.totalBytes = 0; d.warn = false; d.warnBytes = 0; d.tagsPending = false; }
      else { d.failed = lib.failed; d.items = lib.items; d.count = lib.count; d.totalBytes = lib.totalBytes; d.warn = lib.warn; d.warnBytes = lib.warnBytes; d.tagsPending = lib.tagsPending; }
      if (libConfirm !== null) {
        const c = libConfirm;
        const row = d.items.filter(function (it) { return it.id === c.id; })[0];
        if (!row || row.key !== c.key) { setLibNote(!row ? 'not_found' : 'key_mismatch'); libConfirm = null; }
      }
      if (d.tagsPending && !d.failed) {
        libTagTimer = timers.setTimeout(function () { libTagTimer = null; refreshLibrary(); }, cfg.libraryTagPollSec * 1000);
      }
    }
    // 一覧を取り直す（窓が開いている間だけ）。返事は、最後に出した頼みの分だけ使う
    function refreshLibrary() {
      if (libDlg === null || disposed) return;
      stopLibTag();
      const dlgId = libDlg.id;
      const seq = ++libFetchSeq;
      request(base + 'api/library', { method: 'GET' }, cfg.postTimeoutSec * 1000).then(function (r) {
        if (disposed || libDlg === null || libDlg.id !== dlgId || libFetchSeq !== seq) return;
        applyLibrary(r.kind === 'ok' ? normalizeLibrary(r.data) : null);
        emit('library');
      });
    }
    // 検索で残る行。消す確かめの相手は、後から曲の情報が替わっても隠さない
    function visibleLibraryRows() {
      const match = searchFilter(libDlg.query);
      return libDlg.items.filter(function (it) { return match(it) || (libConfirm !== null && it.id === libConfirm.id); });
    }
    // 画面へ出す物（getView の canLibraryOpen と library）
    function libraryView(screen) {
      const canLibraryOpen = !offline && !!latest && libDlg === null && setDlg === null && (screen === 'select' || screen === 'main');
      if (libDlg === null || offline || !latest) return { canLibraryOpen: canLibraryOpen, library: { open: false } };
      const parentBusy = libParentBusy();
      const pending = libPending();
      const busy = parentBusy || pending;
      const playing = libPlayingKey();
      const viewRow = function (it) {
        const current = playing !== null && typeof it.key === 'string' && it.key.toLowerCase() === playing;
        return { id: it.id, key: it.key, title: it.title, artist: it.artist, folder: it.folder, seconds: it.seconds, bytes: it.bytes, valid: it.valid, stale: it.stale,
                 current: current, canOpen: !busy, canDelete: !busy && !current, deleteBlock: current ? LIBRARY_BLOCK_IN_USE : null };
      };
      let confirm = null;
      if (libConfirm !== null) {
        const c = libConfirm;
        const row = libDlg.items.filter(function (it) { return it.id === c.id; }).map(viewRow)[0];
        confirm = { id: c.id, title: c.title, bytes: c.bytes, canConfirm: !!row && row.key === c.key && row.canDelete && row.deleteBlock === null, canCancel: !pending };
      }
      const note = parentBusy ? LIBRARY_REASON_BUSY : (libNote !== null && libNote.sig === libSig() ? libNote.reason : null);
      const d = libDlg;
      const items = visibleLibraryRows().map(viewRow);
      return {
        canLibraryOpen: canLibraryOpen,
        library: { open: true, loading: !d.loaded, failed: d.failed, count: d.count, totalBytes: d.totalBytes, warn: d.warn, warnBytes: d.warnBytes,
                   canClose: !pending, busy: busy, note: note, confirm: confirm, items: items,
                   query: d.query, shown: items.length },
      };
    }

    // ---- 列の取り込み（P2-6b 段 3c-1）----
    function samePlaylistTime(a, b) {
      return a !== null && b !== null && a.state === b.state && a.job === b.job;
    }

    function samePlaylistSeq(applied, current) {
      return current.playlistSeq === null || applied.playlistSeq === current.playlistSeq;
    }

    async function updatePlaylist(s) {
      if (disposed) return;
      if (s.playlistRev === null) {
        playlistList = null;
        playlistNav = null;
        playlistAppliedAt = null;
        playlistRetry = false;
        // 次の組を重ねず、旧い親からの返事が列を復活させないようにする。
        if (playlistIntake) playlistIntake.discard = true;
        return;
      }
      if (playlistIntake) {
        if (!samePlaylistTime(playlistIntake.startedAt, s)) playlistIntake.timeChanged = true;
        return;
      }
      if (playlistList && playlistList.rev === s.playlistRev &&
          samePlaylistTime(playlistAppliedAt, s) && samePlaylistSeq(playlistAppliedAt, s) &&
          !playlistRetry && !editWait) return;   // 編集の後の待ちの間は、使える列が当たるまで取り直す

      const intake = { discard: false, startedAt: s, timeChanged: false, editDone: editDoneCount };
      playlistIntake = intake;
      // 印を下ろした直後も、古い行き先は新しい組が当たるまで使えない。
      if (playlistRetry) playlistNav = null;
      playlistRetry = false;
      const timeoutMs = cfg.postTimeoutSec * 1000;
      const [listReply, navReply] = await Promise.all([
        request(base + 'api/playlist', { method: 'GET' }, timeoutMs, 200),
        request(base + 'api/playlist_nav', { method: 'GET' }, timeoutMs, 200),
      ]);
      playlistIntake = null;
      if (disposed || intake.discard) return;

      const list = listReply.kind === 'ok' ? normalizePlaylist(listReply.data) : null;
      const nav = navReply.kind === 'ok' ? normalizePlaylistNav(navReply.data) : null;
      const matching = list !== null && nav !== null && list.rev === nav.rev;
      if (list !== null) playlistList = list;
      // 編集の後の待ちは、編集の POST が終わった後に出した組の、使える列でだけ下ろす
      // （failed の列では下ろさない。取り直しの印は立てない: 印は、正常に取れた行き先まで使えなくするため）
      if (list !== null && !list.failed && intake.editDone === editDoneCount) editWait = false;
      playlistAppliedAt = s;
      playlistNav = matching && !nav.failed && !intake.timeChanged ? nav.nav : null;
      if (!matching || intake.timeChanged) playlistRetry = true;
      emit('playlist');
    }

    function playlistView() {
      const available = latest !== null && latest.playlistRev !== null;
      const list = available ? playlistList : null;
      const canSelect = canSendPlaylistSelect();
      const playingKey = libPlayingKey();
      const items = list ? list.items.map(function (item) {
        return { ...item, current: item.key.toLowerCase() === playingKey,
                 canOpen: canSelect && item.status !== 'missing' };
      }) : [];
      return { available, loaded: list !== null, failed: list !== null && list.failed,
               max: list ? list.max : null, count: items.length, items };
    }

    // ---- 列の編集の見え方と、まとめて足す頼みの段（P2-6b 段 3c-2）----
    // 状態の返事を当てるたびに見る。返事の前（POST の返事待ち）の状態では、まとめて足す結果を決めない
    function applyPlaylistEdit(s) {
      if (s.playlistRev === null) {
        fileRequest = null;   // 後の返事は置かない（post の返事は、今の頼みと違えば捨てる）
        clearFileOutcome();
        // 親が列を知らせない: 知らせと結果を捨てる。返事待ちの頼みには、後の返事を置かない印を付ける
        editNote = null;
        pickResult = null;
        if (editRequest) editRequest.discard = true;
        if (pickWatch && pickWatch.replied) pickWatch = null;
        else if (pickWatch) pickWatch.discard = true;
        return;
      }
      applyFileWatch(s);
      if (!pickWatch || !pickWatch.replied) return;
      if (pickWatch.unknown) {
        const last = s.playlistLastPick;
        if (last && last.n > pickWatch.n) pickResult = pickOutcome(last);
        else if (s.playlistPicking) return;
        else pickResult = pickOutcome({ accepted: false, reason: REASON_REQUEST_FAILED });
      }
      pickWatch = null;
    }

    // ---- 一覧の保存と開く（033）----
    function settleFile(op, accepted, reason, name) {
      fileRequest = null;
      if (accepted) { if (op === 'save') fileSaved = name; }
      else if (op === 'open' && reason === REASON_UNSAVED) askDiscard = true;
      else if (reason !== REASON_DIALOG_CANCELLED) fileNote = { op, reason: reason || REASON_REQUEST_FAILED };
    }

    // 読める返事が無かった頼み: 状態の file.last で、頼みより後の同じ op の結果を待つ。選び中でなくなっても無ければ失敗
    function applyFileWatch(s) {
      if (!fileRequest || !fileRequest.unknown) return;
      const file = s.playlistFile;
      const last = file ? file.last : null;
      if (last && last.n > fileRequest.n && last.op === fileRequest.op) settleFile(fileRequest.op, last.accepted, last.reason, file.name);
      else if (!s.playlistPicking) settleFile(fileRequest.op, false, REASON_REQUEST_FAILED, null);
    }

    function playlistFileView() {
      const file = latest !== null && latest.playlistRev !== null ? latest.playlistFile : null;
      const canOpen = !!file && canPickPlaylist();
      return {
        available: !!file,
        name: file ? file.name : null,
        dirty: file ? file.dirty : false,
        canOpen,
        canSave: canOpen && playlistList !== null && !playlistList.failed && playlistList.items.length > 0,
        busy: fileRequest !== null,
        note: fileNote ? { ...fileNote } : null,
        saved: fileSaved,
        // 状態の版の並びが画面に届いてから聞く（届く前に聞くと、答えが古い並びの物になり、同じ事をもう一度聞く）
        askDiscard: askDiscard && !!file && playlistList !== null && playlistList.rev === latest.playlistRev,
        waiting: fileRequest !== null && fileRequest.unknown,
      };
    }

    function clearFileOutcome() {
      fileNote = null;
      fileSaved = null;
      askDiscard = false;
    }

    function sendFileRequest(op, path, body) {
      const last = latest.playlistFile.last;
      const watch = { op, n: last ? last.n : 0, unknown: false };
      fileRequest = watch;
      clearFileOutcome();
      // 前の知らせを残すと、同じ場所に出る今回の結果（保存できた・できなかった）が隠れる
      editNote = null;
      pickResult = null;
      playlistNote = null;
      if (editRequest) editRequest.discard = true;   // 返事待ちの編集の断りが、後から同じ場所に出ないように
      const sent = post(playlistFileKind, path, body, true, function (result, reply, data) {
        if (fileRequest !== watch) return;
        if (result.sent && typeof data.accepted === 'boolean') {
          fileSettling = true;
          settleFile(op, data.accepted, strOrNull(data.reason), strOrNull(data.name));
        } else watch.unknown = true;
      });
      schedulePoll(0);
      return sent;
    }

    function playlistSaveFile(saveAs) {
      if (!playlistFileView().canSave) return libraryRefusal();
      return sendFileRequest('save', 'api/playlist_save', { as: saveAs === true });
    }

    // keys: 使う人が「保存せずに開く」と答えた時の、聞いた時に見えていた並びの鍵。無ければ添えない（親が断って聞き直す）
    function playlistOpenFile(keys) {
      if (!playlistFileView().canOpen) return libraryRefusal();
      const body = Array.isArray(keys) ? { discard_keys: keys.slice() } : {};
      return sendFileRequest('open', 'api/playlist_open', body);
    }

    // 「保存せずに開くか」に、やめると答えた
    function playlistKeep() {
      if (!askDiscard) return false;
      askDiscard = false;
      emit('playlist');
      return true;
    }

    function canEditPlaylist() {
      return !disposed && !offline && latest !== null && latest.playlistRev !== null && playlistList !== null &&
        !playlistList.failed && playlistList.rev === latest.playlistRev && editRequest === null && !editWait;
    }

    function inPlaylist(key) {
      const lower = key.toLowerCase();
      return playlistList !== null && playlistList.items.some(function (item) { return item.key.toLowerCase() === lower; });
    }

    // 分離済みの曲の窓の、今足せる行（窓の行の順）
    function addableLibraryRows() {
      if (!canEditPlaylist() || libDlg === null || libConfirm !== null || libPending()) return [];
      return visibleLibraryRows().filter(function (entry) {
        return entry.valid && typeof entry.key === 'string' && !inPlaylist(entry.key);
      });
    }

    function canPickPlaylist() {
      if (disposed || offline || latest === null || latest.playlistRev === null) return false;
      // 書き出しの保存の窓の判定は、exportView の picking と同じ
      const exportPicking = pendingKinds.has('export_pick') || exportPickSettling || !!(latest.export && latest.export.picking);
      return pickWatch === null && fileRequest === null && !fileSettling && !latest.playlistPicking && !pendingKinds.has('pick') && !exportPicking;
    }

    function playlistEditView() {
      if (latest === null || latest.playlistRev === null) {
        return { canEdit: false, busy: false, note: null, canPick: false, picking: false, pickResult: null,
                 libraryAddable: [], libraryInList: [] };
      }
      const ids = function (rows) { return rows.map(function (entry) { return entry.id; }); };
      const listed = libDlg === null ? [] : libDlg.items.filter(function (entry) {
        return typeof entry.key === 'string' && inPlaylist(entry.key);
      });
      return {
        canEdit: canEditPlaylist(),
        busy: editRequest !== null || editWait,
        note: editNote ? { ...editNote } : null,
        canPick: canPickPlaylist(),
        picking: fileRequest === null && !fileSettling && (pickWatch !== null || latest.playlistPicking),
        pickResult: pickResult ? { ...pickResult } : null,
        libraryAddable: ids(addableLibraryRows()),
        libraryInList: ids(listed),
      };
    }

    function applyState(s) {
      const prev = latest;
      latest = s;
      fileSettling = false;
      applyPlaylistEdit(s);
      updatePlaylist(s);
      if (advanceWaiting && s.job !== null && s.job !== advanceWaiting.job) advanceWaiting = null;
      if (s.state !== 'S' || (prev && prev.select_id !== s.select_id)) playOriginalNote = null;
      settlePrefs(s);
      // 結果のある曲（R）に入った（または別の番号の R になった）時、窓が開いていれば一覧を取り直す（新しい結果が出来ている）
      if (libDlg !== null && s.state === 'R' && (!prev || prev.state !== 'R' || prev.job !== s.job)) refreshLibrary();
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
        if (!loading && holdsJob !== s.job && handledJob !== s.job) startLoad(s.job, s.state === 'D', s.memory, s.source_kind);
      } else {
        abortLoading();
        releaseSound();
        handledJob = null;
        localError = null;
      }
    }

    function startLoad(job, report, memory, sourceKind) {
      const ctx = { job: job, ac: new ACtor(), report: report, memory: memory || null, sourceKind };
      loading = ctx;
      handledJob = job;
      localError = null;
      if (mixer) { try { mixer.clear(); } catch (e) { warn('clear', e); } }   // H32: 前の入れ物への参照を、読み込みの前に捨てる
      if (sourceKind === 'original') forceFullMix();
      let p;
      try {
        const method = sourceKind === 'original' ? 'loadOriginal' : 'loadStems';
        p = Promise.resolve(loader[method]({ base: base, job: job, signal: ctx.ac.signal,
                                            fetchFn: opt.fetchFn }));
      } catch (e) { p = Promise.reject(e); }
      p.then(function (loaded) { onLoaded(ctx, loaded); }, function (err) { onLoadFailed(ctx, err); });
    }

    function ensureMixer(sampleRate) {
      if (mixer && mixerRate === sampleRate) return;
      if (mixer) { try { mixer.clear(); } catch (e) { warn('clear', e); } }
      const made = createMixer(sampleRate, { onStateChange: function (state, reason) {
        if (mixer === made) {
          // 区間の選び（書き出し）は、部品の知らせのたびに確かめる（有効→無効→有効が間に挟まっても、入のままに戻らない）
          const reverted = syncExportSection();
          try { onTransportForMemory(state, reason); } catch (e) { warn('memory', e); }   // 読むだけ（部品は操作しない）
          if (reason === 'ended') schedulePlaylistEnd();
          emit('transport:' + reason);
          if (reverted) emit('export');
        }
      }, onSpeedChange: function (reason) {
        if (mixer === made) emit('speed:' + reason);
      } });
      // パートの音量と全体の音量を渡し終えてから、「今の部品」として覚える。途中で投げたら覚えない
      // （壊れた配線の部品を、次の同じサンプルレートの曲で使い回さない）
      PARTS.forEach(function (p) { made.setGain(p, effectiveGain(p)); });
      made.setMasterGain(masterAmp(master));
      // 繰り返しは、入の時だけ渡す（新しい部品の既定は切）
      if (repeatMode === REPEAT_ONE) made.setRepeat(true);
      mixer = made;
      mixerRate = sampleRate;
    }

    function failLoad(ctx, message) {
      advanceMark = null;
      if (loading === ctx) loading = null;
      if (ctx.report) post(null, 'api/load_report', { job: ctx.job, ok: false, message: message });
      else { localError = message; emit('load'); }
    }

    // 曲を開いた時に、保存の 4 パートの音量・ミュート・区間を当てる（R1）。mixer.setSource の後・load_report を返す前・止めたまま（play は呼ばない）。
    // 使う記録: 最新の返事が同じ曲（job）の物なら、その memory（無い・鍵なしなら、復元しない）。最新の返事が別の job・まだ無い時だけ、読み込みを始めた時の物。
    // 鍵が 2 つの間で食い違ったら、どちらも使わない。
    // 在る項目だけ当てる（欠けた項目は今の動きのまま）。ここでの失敗は読み込みを失敗にしない。
    // 当てている間は restoring が真: 部品の知らせ（transport:seek など）はこの間に出る（保存の入口は restoring を見て、復元の値を送らない）
    function applyLoadedGain(part) {
      try { mixer.setGain(part, effectiveGain(part)); } catch (e) { warn('restore_gain', e); }
    }

    // 覚えた区間を置いて、位置を A にする（鳴らし始めない）。置けない値・部品に口が無い・失敗は、区間なしで 0 秒のまま
    function applyLoadedSection(section) {
      try {
        if (typeof mixer.setSection !== 'function' || !mixer.setSection(section.start_frame, section.end_frame)) return;
        mixer.seek(section.start_frame);
      } catch (e) { warn('restore_section', e); }
    }

    // 親の記録に、この窓が決めた値（songMemo）を重ねて当てる。
    // ctx.skipSection: 自動送りで移った時は区間を当てない（当てると、その曲の区間から出られない）。覚えは消さない
    function restoreSong(ctx, loaded) {
      playableKey = null;
      const now = latest && latest.job === ctx.job ? latest.memory : ctx.memory;
      if (!now || !now.key) return;
      if (ctx.memory && ctx.memory.key && ctx.memory.key !== now.key) return;
      restoring = true;
      try {
        const mine = songMemo.get(now.key);
        const song = mine ? mine.mix : now.song;
        const section = mine && mine.section !== undefined ? mine.section : now.song && now.song.section;
        // 戻すのは音量・ミュート・区間。再生位置は、覚えがあっても戻さない（曲を開いた時は 0 秒から。区間があれば A）
        if (song) {
          const touched = {};
          if (song.gains) PARTS.forEach(function (p) { if (song.gains[p] !== undefined) { gains[p] = song.gains[p]; touched[p] = true; } });
          if (song.muted) PARTS.forEach(function (p) { if (song.muted[p] !== undefined) { muted[p] = song.muted[p]; touched[p] = true; } });
          PARTS.forEach(function (p) {
            if (!touched[p]) return;
            applyLoadedGain(p);
          });
        }
        if (section && !ctx.skipSection) applyLoadedSection(section);
        playableKey = now.key;
        // 当てた値（記録が無い曲は、既定の値）を、比べる元にする。復元した値そのものを送り直さず、触っていない曲の記録を作らない
        opened = readSong();
      } finally { restoring = false; }
    }

    // 元の曲のままの結果: 4 パートを 100%・ミュート無しにし、音の部品が在れば渡す（前の値が何でも）。
    // 呼ぶのは、読み込みを始める時（選ぶ画面で動かしたつまみの値を、読み込みの間・失敗の後に残さない）と、載せた直後
    function forceFullMix() {
      PARTS.forEach(function (p) {
        gains[p] = PART_FULL;
        muted[p] = false;
        if (mixer) applyLoadedGain(p);
      });
    }

    function applyLoadedMix(ctx, loaded) {
      if (ctx.sourceKind === 'original') {
        playableKey = null;
        forceFullMix();
        return;
      }
      restoreSong(ctx, loaded);
    }

    function playlistLoadMark(job) {
      return advanceMark && advanceMark.fromJob !== job ? advanceMark : null;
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
      const mark = playlistLoadMark(ctx.job);
      ctx.skipSection = !!mark && mark.ended;
      applyLoadedMix(ctx, loaded);
      duration = loaded.frames / loaded.sampleRate;
      holdsJob = ctx.job;
      reportedJob = ctx.job;
      loading = null;
      // 親は控え（分離済みの印の元）を保存し終えてから、この返事を返す。返事の後に列を取り直す（R が控えの保存より先に見えるため）
      if (ctx.report) post(null, 'api/load_report', { job: ctx.job, ok: true, message: null }).then(function () { if (!disposed) playlistRetry = true; });
      playlistNote = null;
      emit('load');
      if (mark && advanceMark === mark) {
        advanceMark = null;
        if (mark.autoplay && !disposed && holdsJob === ctx.job && latest.job === ctx.job) playLoadedMixer();
      }
    }

    async function onLoadFailed(ctx, err) {
      if (disposed || loading !== ctx) return;
      const kind = err && typeof err.kind === 'string' ? err.kind : 'other';
      if (ctx.ac.signal.aborted || kind === 'cancelled' || (err && err.isCancelled)) {
        if (loading === ctx) loading = null;
        return;
      }
      advanceMark = null;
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

    // 速さの見え方。音の部品の speedInfo() をその場で読む（曲を替える・clear の後は、部品の側が 100%・idle に戻っている）。
    // speedInfo を持たない部品は「使えない」扱い。つまみが押せるのは、メイン画面で、使えない（やり直しも無い）のでない時
    function speedView(onMain) {
      let info = null;
      if (onMain && mixer && holdsJob !== null && typeof mixer.speedInfo === 'function') {
        try { info = mixer.speedInfo(); } catch (e) { warn('speedInfo', e); }
      }
      const known = !!info && typeof info.wanted === 'number' && Number.isFinite(info.wanted);
      const prep = known && SPEED_PREP_VALUES.indexOf(info.prep) >= 0 ? info.prep : SPEED_PREP.UNAVAILABLE;
      const wanted = known ? Math.min(SPEED.max, Math.max(SPEED.min, info.wanted)) : SPEED.unity;
      const rate = known && typeof info.rate === 'number' && Number.isFinite(info.rate) ? info.rate : SPEED.unity;
      const canRetry = known && info.canRetry === true;
      const canUse = onMain && known && (prep !== SPEED_PREP.UNAVAILABLE || canRetry);
      return { wanted: wanted, rate: rate, prep: onMain ? prep : SPEED_PREP.IDLE, canRetry: canRetry,
               can: canUse, canReset: canUse && wanted !== SPEED.unity };
    }

    // 区間の見え方。部品の sectionInfo() をその場で読む（曲を替える・clear の後は、部品の側が印を消している）。メイン画面で、音の入れ物がある間だけ読む。
    // kind: 'none'（印なし）｜'a_only'（A だけ）｜'b_only'（B だけ）｜'valid'（有効な区間）｜'invalid'（両方あるが有効でない。部品の決まりでは起きない。守りとして区別する）
    function sectionView(onMain) {
      let info = null;
      if (onMain && mixer && holdsJob !== null && typeof mixer.sectionInfo === 'function') {
        try { info = mixer.sectionInfo(); } catch (e) { warn('sectionInfo', e); }
      }
      const known = !!info && typeof info === 'object' && isInt(mixerRate) && mixerRate > 0;
      const aF = known && isInt(info.a) ? info.a : null;
      const bF = known && isInt(info.b) ? info.b : null;
      const valid = known && info.valid === true && aF !== null && bF !== null;
      const minFrames = known && isInt(info.minFrames) ? info.minFrames : null;
      const secOf = function (f) { return f === null ? null : f / mixerRate; };
      const posOf = function (f) { return f === null || !(duration > 0) ? null : Math.min(1, Math.max(0, f / mixerRate / duration)); };
      const kind = valid ? 'valid' : (aF !== null && bF !== null) ? 'invalid' : aF !== null ? 'a_only' : bF !== null ? 'b_only' : 'none';
      return {
        known: known, kind: kind, valid: valid,
        a: secOf(aF), b: secOf(bF), aPos: posOf(aF), bPos: posOf(bF),
        minSec: minFrames === null ? null : minFrames / mixerRate,
        span: known ? { startFrame: aF, endFrame: bF, sampleRate: mixerRate, valid: valid } : null,
      };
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
      const original = isOriginal();
      const originalPending = pendingKinds.has('play_original');
      const canStart = active && st === 'S' && isInt(s.select_id) && !pendingKinds.has('start') && !originalPending;
      const viewGains = Object.assign({}, gains);
      const viewMuted = Object.assign({}, muted);
      if (original) PARTS.forEach(function (p) { viewGains[p] = PART_FULL; viewMuted[p] = false; });
      // 区間の選び（書き出し）が入のまま区間が有効でなくなっていたら、読む前に切へ戻す（知らせを取り逃した時の最後の守り。知らせは出さない: 描き直しの最中）
      syncExportSection();
      const sp = speedView(screen === 'main');
      const sec = sectionView(screen === 'main');
      const ex = exportView(screen === 'main' && active && !original, sec);
      const canMark = screen === 'main' && !!mixer;     // 再生が押せる時だけ（canPlay と同じ決まり）
      const lv = libraryView(screen);
      const setv = settingsView(screen);
      const nav = playlistNav && !playlistRetry && playlistList.rev === s.playlistRev &&
        samePlaylistTime(playlistAppliedAt, s) && samePlaylistSeq(playlistAppliedAt, s) && canSendPlaylistGo()
        ? playlistNav[repeatMode] : null;
      return {
        canLibraryOpen: lv.canLibraryOpen,   // 「分離済みの曲」の窓を開くボタンが押せる（選ぶ画面・メイン画面。窓が閉じている時）
        library: lv.library,                 // 窓の見せる物。閉じている間は { open: false }
        canSettingsOpen: setv.canSettingsOpen,
        settings: setv.settings,             // 設定の窓の見せる物。閉じている間は { open: false }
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
        canStart: canStart,
        canPlayOriginal: canStart,
        canBackToSelect: screen === 'main' && active && original && !pendingKinds.has('reselect'),
        playOriginalNote: playOriginalNote,
        sourceKind: s ? s.source_kind : null,
        canMix: !original,
        exportBlock: original ? 'no_stems' : null,
        canCancel: active && st === 'B' && !pendingKinds.has('cancel'),
        playlistBusy: playlistPending(),
        playlistNote: playlistNote,
        playlist: playlistView(),
        playlistEdit: playlistEditView(),
        playlistFile: playlistFileView(),
        canPlaylistNext: nav !== null && nav.next,
        canPlaylistPrev: nav !== null && nav.prev,
        canPlay: screen === 'main' && !!mixer,
        transport: mixer && holdsJob !== null ? mixer.state : 'empty',
        duration: screen === 'main' ? duration : 0,
        gains: viewGains,
        muted: viewMuted,
        master: master,
        speed: sp.wanted,               // 選んだ速さ（1 = 100%）。つまみの値はこれ（準備中でも選んだ値のまま）
        speedRate: sp.rate,             // 切り替えを予定した速さ（予定した時点で替わる。音が替わる時刻より先でよい）
        speedPrep: sp.prep,             // 'idle'（まだ）｜'preparing'（準備中）｜'ready'（使える）｜'unavailable'（使えない）
        speedCanRetry: sp.canRetry,     // 使えないが、つまみをもう一度動かせば 1 回だけやり直す
        canSpeed: sp.can,               // つまみが押せる
        canSpeedReset: sp.canReset,     // 100% に戻すボタンが押せる
        repeat: repeatMode === REPEAT_ONE,                 // 1 曲の繰り返しの入・切（好み。部品が無くても、曲を替えても残る）
        repeatMode: repeatMode,
        repeatActive: repeatMode !== REPEAT_OFF && !sec.valid,   // 区間が有効な間は区間が優先
        canRepeat: true,                // 入・切は、曲が無くても替えられる（好み。曲を開いたら効く）
        sectionKind: sec.kind,          // 'none'｜'a_only'｜'b_only'｜'valid'｜'invalid'（有効でない時の見え方を決める）
        sectionValid: sec.valid,        // 区間が有効（A・B の両方があり、最小の長さ以上）
        sectionA: sec.a,                // A の位置（秒。無ければ null）
        sectionB: sec.b,                // B の位置（秒。無ければ null）
        sectionAPos: sec.aPos,          // バーの上の A の位置（曲の長さに対する割合 0〜1。無ければ null）
        sectionBPos: sec.bPos,          // 同 B
        sectionMinSec: sec.minSec,      // 区間の最小の長さ（秒。部品が答えない間は null）
        sectionSpan: sec.span,          // 書き出しが読む物: { startFrame, endFrame, sampleRate, valid }（フレームは無ければ null）。メイン画面の外・部品が答えない間は null
        canMarkA: canMark,              // 「いまの位置を A にする」が押せる
        canMarkB: canMark,              // 同 B
        canSectionClear: canMark && sec.kind !== 'none',   // 「区間を消す」が押せる（画面に印が無い時は押せない）
        busy: postInFlight > 0,
        // 曲を選ぶ・分離を始める頼みの返事を待つ間（選ぶ画面のまま、状態が変わるまでの間）。画面が「動いています」の印を出す
        selectBusy: active && (pendingKinds.has('pick') || pendingKinds.has('start') || originalPending),
        features: ex.features,
        exportLocked: ex.locked,
        exportLockReason: ex.lockReason,
        exportDialog: ex.dialog,
        exportFormat: exportFormat,
        exportMix: ex.mix,
        exportSection: ex.sectionOn,                // 「選んだ区間だけを書き出す」が入（窓を開いている間だけ。区間が有効な間だけ入でいられる）
        exportSectionRange: ex.sectionRange,        // 窓に出す、いまの区間の { start, end, length }（秒）。区間が有効でない・窓が閉じている間は null
        canExportSection: ex.canSection,            // 選びを入・切できる（窓が開いていて、区間が有効で、書き出し・保存の窓・始めの途中でない時）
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
    function exportView(mainActive, sec) {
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
        sectionOn: dialog && sec.valid && exportSectionOn,
        sectionRange: dialog && sec.valid ? { start: sec.a, end: sec.b, length: sec.b - sec.a } : null,
        canSection: idleFree && sec.valid,
        state: { seq: raw.seq, status: shown.status, progress: shown.progress,
                 destination: dest ? { name: dest.name, format: dest.format } : null,
                 result: shown.result ? { path: shown.result.path, clipped: shown.result.clipped } : null,
                 error: shown.error, reason: shown.reason },
        starting: starting,
        picking: picking,
        otherRunning: foreignRunning,
        note: dialog && exportNote && exportDialog && exportNote.dialogId === exportDialog.id ? exportNote.reason : null,
        canOpen: mainActive && !locked && exportDialog === null && setDlg === null,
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
    function playlistPending() {
      return pendingKinds.has(playlistGoKind) || pendingKinds.has(playlistSelectKind);
    }

    function currentSongJob() {
      return latest && latest.state === 'R' && latest.job === holdsJob ? holdsJob : null;
    }

    function clearAdvance() {
      advanceMark = null;
      advanceWaiting = null;
      advanceReq = null;
    }

    function schedulePlaylistEnd() {
      const job = currentSongJob();
      if (disposed || job === null || endedTimer !== null || endedRequest) return;
      endedTimer = timers.setTimeout(function () {
        endedTimer = null;
        if (disposed || repeatMode === REPEAT_ONE || currentSongJob() !== job ||
            playlistPending() || advanceWaiting) return;
        requestAdvance(job, 'next', 'ended');
      }, 0);
    }

    function requestAdvance(job, dir, from) {
      // 出発元は、頼みの本文の job と同じ（R で読み込み中に押した時、元の曲の読み込みが印を使わないため）
      const mark = {
        fromJob: job,
        ended: from === 'ended',     // 自動送り（覚えた区間を当てない）
        autoplay: from === 'ended' || !!(mixer && mixer.state === 'playing'),
      };
      const req = {};
      advanceReq = req;
      advanceMark = mark;
      endedRequest = from === 'ended';
      playlistNote = null;
      return post(playlistGoKind, 'api/playlist_go', { job, dir, from, mode: repeatMode }, true,
        function (result, reply, data) {
          playlistRetry = true;
          endedRequest = false;
          if (!result.sent) return;
          if (!result.accepted) {
            if (advanceMark === mark) advanceMark = null;
            if (!['end', 'state', 'job_mismatch'].includes(result.reason)) {
              playlistNote = result.reason === null ? REASON_REQUEST_FAILED : result.reason;
            }
          } else if (advanceReq === req && data.action === 'open') {
            if (latest.job === null || latest.job === job) advanceWaiting = { job };
          } else if (advanceMark === mark && data.action === 'same') {
            advanceMark = null;
            if (mark.fromJob !== null && currentSongJob() === mark.fromJob && mixer) {
              // 同じ曲（一覧が 1 曲）: 画面に有効な区間があれば A、無ければ頭へ
              // （秒に直してから戻すと、切り捨てで A の 1 フレーム手前になる事があるので、フレームのまま渡す）
              const span = getView().sectionSpan;
              seekBy(function () { mixer.seek(span && span.valid ? span.startFrame : 0); });
              if (mark.autoplay && !disposed && currentSongJob() === mark.fromJob) play();
            }
          }
        });
    }

    function canSendPlaylistSelect() {
      return !disposed && !libParentBusy() && !playlistPending();
    }

    function canSendPlaylistGo() {
      return canSendPlaylistSelect() && !advanceWaiting;
    }

    function playlistButton(dir) {
      if (!canSendPlaylistGo()) return libraryRefusal();
      return requestAdvance(latest.state === 'R' ? latest.job : null, dir, 'button');
    }

    function playlistNext() { return playlistButton('next'); }
    function playlistPrev() { return playlistButton('prev'); }

    function playlistSelect(key) {
      if (!canSendPlaylistSelect() || typeof key !== 'string') return libraryRefusal();
      clearAdvance();
      playlistNote = null;
      return post(playlistSelectKind, 'api/playlist_select', { key }, true, function (result) {
        playlistRetry = true;
        if (result.sent && !result.accepted && result.reason !== 'state') {
          playlistNote = result.reason === null ? REASON_REQUEST_FAILED : result.reason;
        }
      });
    }

    // ---- 列の編集（P2-6b 段 3c-2）。鳴っている曲・進み待ち・分離済みの曲の窓には触らない ----
    function editPlaylist(op, path, body) {
      const request_ = { discard: false };
      editRequest = request_;
      editNote = null;
      clearFileOutcome();
      return post(playlistEditKind, path, body, true, function (result, reply, data) {
        editRequest = null;
        editDoneCount++;
        editWait = true;
        playlistRetry = true;
        if (!request_.discard && !result.accepted) {
          // accepted が真偽でない返事は「読めない返事」。中の理由を、親の断りとして見せない
          const refusedByParent = result.sent && data.accepted === false && result.reason !== null;
          editNote = { op, reason: refusedByParent ? result.reason : REASON_REQUEST_FAILED };
        }
      });
    }

    function playlistAdd(id) {
      const target = addableLibraryRows().find(function (entry) { return entry.id === id; });
      if (!target) return libraryRefusal();
      return editPlaylist('add', 'api/playlist_add', { id: target.id, key: target.key });
    }

    function playlistRemove(key) {
      if (!canEditPlaylist() || !playlistList.items.some(function (item) { return item.key === key; })) return libraryRefusal();
      return editPlaylist('remove', 'api/playlist_remove', { key });
    }

    // 行き先は、呼ばれた時の、当てた列の中の位置から数える
    function playlistMoveBy(key, step) {
      if (!canEditPlaylist() || (step !== -1 && step !== 1)) return libraryRefusal();
      const from = playlistList.items.findIndex(function (item) { return item.key === key; });
      const to = from + step;
      if (from < 0 || to < 0 || to >= playlistList.items.length) return libraryRefusal();
      return editPlaylist('move', 'api/playlist_move', { key, to });
    }

    function playlistPick() {
      if (!canPickPlaylist()) return libraryRefusal();
      const watch = { n: latest.playlistLastPick ? latest.playlistLastPick.n : 0, replied: false, unknown: false, discard: false };
      pickWatch = watch;
      pickResult = null;
      clearFileOutcome();
      const sent = post(playlistPickKind, 'api/playlist_pick', {}, true, function (result, reply, data) {
        watch.replied = true;     // この後の、次の状態の返事を当てるまでは picking のまま
        if (watch.discard) return;
        // 12 秒で切れるなど、読める返事が無い時は、親の状態の last_pick を待つ
        if (result.sent && isPickReply(data)) pickResult = pickOutcome(data);
        else watch.unknown = true;
      });
      // この頼みは、窓を閉じるまで何分も返らない事がある。次の間隔を待たずに状態を見て、窓が開いた事と、足している途中の列を取り込む
      schedulePoll(0);
      return sent;
    }

    function playlistDismiss() {
      if (editNote === null && pickResult === null && playlistNote === null && fileNote === null && fileSaved === null && !askDiscard) return false;
      clearFileOutcome();
      editNote = null;
      pickResult = null;
      playlistNote = null;       // 「開けなかった」の文も、同じ所に出るので一緒に消す
      emit('playlist');
      return true;
    }

    function pickSong() {
      const v = getView();
      if (!v.canPick) return Promise.resolve(false);
      playOriginalNote = null;
      clearAdvance();
      return post('pick', 'api/pick', {});
    }
    function startSeparation() {
      const v = getView();
      if (!v.canStart) return Promise.resolve(false);
      playOriginalNote = null;
      clearAdvance();
      return post('start', 'api/start', { select_id: latest.select_id });          // H3: 選曲の番号
    }
    function playOriginal() {
      if (!getView().canPlayOriginal) return Promise.resolve(false);
      const selectId = latest.select_id;
      playOriginalNote = null;
      clearAdvance();
      return post('play_original', 'api/play_original', { select_id: selectId }, true, function (result, reply) {
        if (latest.state !== 'S' || latest.select_id !== selectId || result.accepted || !reply.replied) return;
        playOriginalNote = result.reason === null ? REASON_REQUEST_FAILED : result.reason;
      });
    }
    function backToSelect() {
      if (!getView().canBackToSelect) return Promise.resolve(false);
      clearAdvance();
      return post('reselect', 'api/reselect', { job: latest.job }, true);
    }
    function cancelSeparation() {
      const v = getView();
      if (!v.canCancel) return Promise.resolve(false);
      return post('cancel', 'api/cancel', { job: latest.job });                    // H3: ジョブの番号
    }

    // ---- 分離済みの曲の窓（P2-6a-4b）の操作 ----
    // 窓を開き、一覧を取る。選ぶ画面・メイン画面で、窓が閉じている時だけ。押せない時は false
    function openLibrary() {
      if (!getView().canLibraryOpen) return false;
      dropLibrary();
      libDlg = { id: ++libDlgCount, loaded: false, failed: false, items: [], count: 0, totalBytes: 0, warn: false, warnBytes: 0, tagsPending: false, query: '' };
      emit('library');
      refreshLibrary();
      return true;
    }
    // 窓を閉じる。開く・消すの頼みの返事を待つ間は閉じられず false
    function closeLibrary() {
      if (libDlg === null || !getView().library.canClose) return false;
      dropLibrary();
      emit('library');
      return true;
    }
    // 返り: Promise<{ accepted, reason, sent }>（書き出しと同じ形）。断る時（POST しない）は reason が null・sent が false
    // 検索の言葉。窓が閉じている間と、消す確かめの間は変えない
    function setLibraryQuery(text) {
      if (libDlg === null || libConfirm !== null || typeof text !== 'string') return false;
      libDlg.query = text;
      emit('library');
      return true;
    }
    function libraryRefusal() { return Promise.resolve({ accepted: false, reason: null, sent: false }); }
    // 行の［開く］。分離は起こさない（親の open_cached）。受け付けられたら窓を閉じ、あとは状態の返事（D）が来て、
    // 今の「別のジョブが来たら前の音を離して読み込む」道（applyState → releaseSound → startLoad）に乗る。鳴らさない
    function libraryOpenSong(id) {
      const v = getView().library;
      const row = v.open && v.confirm === null ? v.items.filter(function (it) { return it.id === id; })[0] : undefined;
      if (!row || !row.canOpen || !row.valid) return libraryRefusal();
      libNote = null;
      const dlgId = libDlg.id;
      clearAdvance();
      return post(KIND_LIBRARY_OPEN, 'api/library_open', { name: row.id }, true, function (result) {
        if (libDlg === null || libDlg.id !== dlgId) return;
        if (result.accepted) { dropLibrary(); return; }
        setLibNote(result.sent && result.reason ? result.reason : REASON_REQUEST_FAILED);
        refreshLibrary();
      });
    }
    // 行の［消す］。確かめの段へ進むだけ（消す頼みは出さない）。いま開いている曲と同じ曲の結果・親が忙しい間は進めない
    function libraryAskDelete(id) {
      const v = getView().library;
      if (!v.open || v.confirm !== null) return false;
      const row = v.items.filter(function (it) { return it.id === id; })[0];
      if (!row || !row.canDelete || row.deleteBlock !== null) return false;
      libNote = null;
      libConfirm = { id: row.id, key: row.key, title: row.title, bytes: row.bytes };
      emit('library');
      return true;
    }
    function libraryCancelDelete() {
      if (libConfirm === null || libPending()) return false;
      libConfirm = null;
      emit('library');
      return true;
    }
    // 消した行を一覧から外す（取り直した一覧が着くまでの間に、もう無い曲を開く・足す頼みを出させない）
    function dropLibraryRow(id) {
      const gone = libDlg.items.filter(function (it) { return it.id === id; });
      libDlg.items = libDlg.items.filter(function (it) { return it.id !== id; });
      libDlg.count = Math.max(0, libDlg.count - gone.length);
      libDlg.totalBytes = Math.max(0, gone.reduce(function (sum, it) { return sum - it.bytes; }, libDlg.totalBytes));
    }
    // 確かめの段の［消す］。消す頼みが出るのは、ここだけ（確かめの段を通った 1 件ぶん）。本文は id と key だけ（パス・名前を送らない）。
    // 返事を待つ間は二重に出さない（pendingKinds で canConfirm が偽になる）。断られたら理由の名前を窓の上の 1 行に出し、一覧を取り直す
    function libraryConfirmDelete() {
      const v = getView().library;
      if (!v.open || v.confirm === null || v.confirm.canConfirm !== true) return libraryRefusal();
      const c = libConfirm;
      const dlgId = libDlg.id;
      return post(KIND_LIBRARY_DELETE, 'api/library_delete', { id: c.id, key: c.key }, true, function (result) {
        playlistRetry = true;
        if (libDlg === null || libDlg.id !== dlgId) return;
        libConfirm = null;
        if (result.accepted) { libNote = null; dropLibraryRow(c.id); }
        else setLibNote(result.sent && result.reason ? result.reason : REASON_REQUEST_FAILED);
        refreshLibrary();
      });
    }

    // ---- 設定の窓（既定のフォルダ）----
    function normalizeSettings(data) {
      const one = function (v) {
        if (!v || typeof v !== 'object' || (v.path !== null && typeof v.path !== 'string')) return null;
        return { path: v.path, found: v.found === true };
      };
      if (!data || typeof data !== 'object') return null;
      const music = one(data.music_dir);
      const exp = one(data.export_dir);
      return music && exp ? { music_dir: music, export_dir: exp } : null;
    }
    function settingsView(screen) {
      const canOpen = !offline && !!latest && setDlg === null && libDlg === null && exportDialog === null && ['select', 'main'].indexOf(screen) >= 0;
      if (setDlg === null || offline || screen === 'fatal') return { canSettingsOpen: canOpen, settings: { open: false } };
      const d = setDlg;
      return { canSettingsOpen: canOpen,
               settings: { open: true, loaded: d.loaded, failed: d.failed, values: d.settings, canChange: !d.picking, canClose: !d.picking, note: d.note } };
    }
    function openSettings() {
      if (!getView().canSettingsOpen) return false;
      const dlg = { id: ++setDlgCount, loaded: false, failed: false, settings: null, picking: false, note: null, seq: 0 };
      setDlg = dlg;
      emit('settings');
      loadSettings(dlg);
      return true;
    }
    function loadSettings(dlg) {
      const seq = dlg.seq;
      request(base + 'api/settings', { method: 'GET' }, cfg.postTimeoutSec * 1000).then(function (r) {
        if (disposed || setDlg !== dlg || dlg.seq !== seq) return;
        const got = r.kind === 'ok' ? normalizeSettings(r.data) : null;
        dlg.loaded = true;
        dlg.failed = got === null;
        dlg.settings = got;
        emit('settings');
      });
    }
    // 窓を閉じる。フォルダを選んでいる間は閉じられず false
    function closeSettings() {
      if (setDlg === null || setDlg.picking) return false;
      setDlg = null;
      emit('settings');
      return true;
    }
    // フォルダを選ぶ窓を親に出させる。パスは送らない（選んだ物を親が保存する）
    function settingsPick(key) {
      const dlg = setDlg;
      if (dlg === null || dlg.picking || (key !== 'music_dir' && key !== 'export_dir')) return Promise.resolve(false);
      dlg.picking = true;
      dlg.note = null;
      dlg.seq++;
      return post(KIND_SETTINGS_PICK, 'api/settings_pick', { key: key }, true, function (result, replyKind, data) {
        if (setDlg !== dlg) return;
        dlg.picking = false;
        const got = data ? normalizeSettings(data.settings) : null;
        if (got) { dlg.settings = got; dlg.loaded = true; dlg.failed = false; }
        // やめたのは使う人が知っているので、何も言わない
        dlg.note = result.accepted || result.reason === REASON_DIALOG_CANCELLED ? null : (result.reason || REASON_REQUEST_FAILED);
        // 返事が途切れた時は、保存されたかどうか分からない。古い値を見せ続けないよう、今の値を取り直す
        if (!got) loadSettings(dlg);
      });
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
      exportSectionOn = sectionView(true).valid;   // 区間を置いた人は、その区間が欲しい。入にするのは、窓を開くこの 1 回だけ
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
    // 「選んだ区間だけを書き出す」の入・切。真偽以外は投げる（開発者向け）。押せない時（窓が閉じている・区間が有効でない・途中）は変えず、今の値を返す
    function setExportSection(on) {
      if (typeof on !== 'boolean') throw new TypeError('setExportSection needs a boolean');
      if (!getView().canExportSection) return getView().exportSection;
      if (exportSectionOn !== on) { exportSectionOn = on; exportNote = null; emit('export'); }
      return exportSectionOn;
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
      const body = { job: latest.job, format: exportFormat, mix: mix };
      // 区間だけの選びが入で、押した時点の区間が有効なら、その範囲（フレームの整数 3 つ）を載せる。切なら載せない（今と同じ形）
      const v = getView();
      const span = v.sectionSpan;
      if (v.exportSection && span && span.valid === true && isInt(span.startFrame) && isInt(span.endFrame) && isInt(span.sampleRate)) {
        body.range = { start: span.startFrame, end: span.endFrame, rate: span.sampleRate };
      }
      return exportRequest('export_start', 'api/export_start', body);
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
    function playLoadedMixer() {
      try { return mixer.play(); } catch (e) { warn('playback', e); return false; }
    }
    function play() { return getView().canPlay ? playLoadedMixer() : false; }
    function pause() { return playbackGuard(function () { return mixer.pause(); }); }
    function togglePlay() {
      return playbackGuard(function () { return mixer.state === 'playing' ? mixer.pause() : mixer.play(); });
    }
    function seekBy(move) {
      return playbackGuard(function () { move(); scheduleMemory(); emit('seek'); return true; });
    }
    function seekSeconds(sec) { return seekBy(function () { mixer.seekSeconds(sec); }); }
    // 区間と繰り返し（P2-4）。印の持ち主は部品。部品は操作の後に onStateChange(…, 'section') を出し、芯はそれを 'transport:section' として知らせる
    // （画面が getView() を読み直す。知らせの先から、その場で部品を操作しない）。置く・消すは、再生が押せない時（曲が無い・読み込み中・分離中）は何もしない
    // 利用者が A・B・Clear を押した曲は、その時の区間を覚える（区間だけを変えた時も保存する）。
    // 有効な区間はその位置、そうでなければ（消した・片方だけ）null = 覚えを消す。部品が読めない時は覚えを変えない
    function ownSection() {
      if (playableKey !== null) {
        let info = null;
        try { info = mixer.sectionInfo(); } catch (err) { warn('memory_section', err); }
        if (info) {
          const section = info.valid === true ? { start_frame: info.a, end_frame: info.b } : null;
          const before = songMemo.get(playableKey);
          if (!before || JSON.stringify(before.section) !== JSON.stringify(section)) {
            const rec = updateMemo(readSong());
            rec.section = section;
            rec.sectionUnacked = true;
          }
        }
      }
      scheduleMemory();
    }
    function markA() { return playbackGuard(function () { mixer.setMarkA(); ownSection(); return true; }); }
    function markB() { return playbackGuard(function () { mixer.setMarkB(); ownSection(); return true; }); }
    function clearSection() {
      if (!getView().canSectionClear) return false;
      try { mixer.clearSection(); } catch (e) { warn('section', e); return false; }
      ownSection();
      return true;
    }
    function applyMixerRepeat() {
      if (mixer) { try { mixer.setRepeat(repeatMode === REPEAT_ONE); } catch (e) { warn('repeat', e); } }
    }
    function setRepeatMode(mode) {
      if (!REPEAT_MODES.includes(mode)) throw new TypeError('invalid repeat mode');
      repeatMode = mode;
      prefsTouched.repeat = true;
      applyMixerRepeat();
      scheduleMemory();
      emit('repeat');
      return repeatMode;
    }
    function cycleRepeat() {
      const index = REPEAT_MODES.indexOf(repeatMode);
      return setRepeatMode(REPEAT_MODES[(index + 1) % REPEAT_MODES.length]);
    }
    function setRepeat(on) {
      if (typeof on !== 'boolean') throw new TypeError('repeat must be a boolean');
      return setRepeatMode(on ? REPEAT_ONE : REPEAT_OFF) === REPEAT_ONE;
    }
    function toggleRepeat() { return setRepeat(repeatMode !== REPEAT_ONE); }
    function setGain(part, value) {
      if (PARTS.indexOf(part) < 0) throw new RangeError('パートが不正: ' + part);
      if (typeof value !== 'number' || !Number.isFinite(value)) throw new TypeError('音量は数');
      if (isOriginal()) return false;
      const v = Math.min(1, Math.max(0, value));
      gains[part] = v;
      muted[part] = false;      // ミュート中にスライダーを動かしたら、ミュートを外してその音量で鳴らす（聞きたいから動かした）
      if (mixer) mixer.setGain(part, partAmp(v));
      scheduleMemory();
      emit('gain');
      return v;
    }
    // 全体の音量（0〜2）。パートの音量・ミュートの値は変えない。部品が無い間も値は覚え、次に作る部品へ渡す
    function setMasterGain(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) throw new TypeError('全体の音量は数');
      const v = Math.min(MASTER.max, Math.max(MASTER.min, value));
      master = v;
      prefsTouched.master = true;
      if (mixer) mixer.setMasterGain(masterAmp(v));
      scheduleMemory();
      emit('gain');
      return v;
    }
    // 再生の速さ（1 = 100%。SPEED.min〜SPEED.max に収める）。つまみが押せる時（view.canSpeed）だけ音の部品へ渡す。
    // 返すのは音の部品の返事（'applied'・'pending'・'unavailable'・'not_ready'）。渡せない時・部品が投げた時は false。書き出しは速さを見ない（送る物に入れない）
    function setSpeed(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) throw new TypeError('speed must be a finite number');
      const v = Math.min(SPEED.max, Math.max(SPEED.min, value));
      if (!getView().canSpeed) return false;
      let result = false;
      try { result = mixer.setSpeed(v); } catch (e) { warn('speed', e); }
      emit('speed');
      return result;
    }
    // ミュートの切り替え。押すと 0、もう一度押すと押す前の音量。メイン画面（音の入れ物がある間）だけ受け付ける
    function toggleMute(part) {
      if (PARTS.indexOf(part) < 0) throw new RangeError('パートが不正: ' + part);
      if (isOriginal()) return false;
      if (!getView().canPlay) return false;
      muted[part] = !muted[part];
      try { mixer.setGain(part, effectiveGain(part)); } catch (e) { warn('mute', e); }
      scheduleMemory();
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
      clearAdvance();
      if (endedTimer !== null) { timers.clearTimeout(endedTimer); endedTimer = null; }
      if (pollTimer !== null) { timers.clearTimeout(pollTimer); pollTimer = null; }
      if (memDebounceTimer !== null) { timers.clearTimeout(memDebounceTimer); memDebounceTimer = null; }
      stopLibTag();
      stopMemoryChain();
      if (memRetryTimer !== null) { timers.clearTimeout(memRetryTimer); memRetryTimer = null; }
      memQueue.length = 0;
      abortLoading();
      activeACs.forEach(function (ac) { try { ac.abort(); } catch (e) { /* 無視 */ } });
      activeACs.clear();
      subs.clear();
    }

    // 復元で値を当てている最中か（抱-1）。部品の知らせの中で読み、真なら利用者の操作ではない
    function isRestoring() { return restoring; }
    return { run: run, dispose: dispose, subscribe: subscribe, getView: getView, getPosition: getPosition, isRestoring: isRestoring, flushMemory: flushMemory,
             pickSong: pickSong, startSeparation: startSeparation, cancelSeparation: cancelSeparation,
             playOriginal: playOriginal, backToSelect: backToSelect,
             playlistNext: playlistNext, playlistPrev: playlistPrev, playlistSelect: playlistSelect,
             playlistAdd: playlistAdd, playlistRemove: playlistRemove, playlistMoveBy: playlistMoveBy,
             playlistPick: playlistPick, playlistDismiss: playlistDismiss,
             playlistSaveFile: playlistSaveFile, playlistOpenFile: playlistOpenFile, playlistKeep: playlistKeep,
             play: play, pause: pause, togglePlay: togglePlay, seekSeconds: seekSeconds, setGain: setGain, toggleMute: toggleMute, setMasterGain: setMasterGain,
             setSpeed: setSpeed,
             markA: markA, markB: markB, clearSection: clearSection, setRepeat: setRepeat, toggleRepeat: toggleRepeat,
             setRepeatMode: setRepeatMode, cycleRepeat: cycleRepeat,
             openExport: openExport, closeExport: closeExport, setExportFormat: setExportFormat, setExportSection: setExportSection, exportPick: exportPick,
             exportStart: exportStart, exportCancel: exportCancel, exportReveal: exportReveal,
             openSettings: openSettings, closeSettings: closeSettings, settingsPick: settingsPick,
             openLibrary: openLibrary, closeLibrary: closeLibrary, setLibraryQuery: setLibraryQuery, libraryOpenSong: libraryOpenSong, libraryAskDelete: libraryAskDelete,
             libraryConfirmDelete: libraryConfirmDelete, libraryCancelDelete: libraryCancelDelete,
             refresh: function () { return enqueueQuery(); } };
  }

  return { create: create, DEFAULTS: DEFAULTS, PARTS: PARTS, MASTER: MASTER, SPEED: SPEED, SPEED_PREP: SPEED_PREP, KEYS: KEYS, LOAD_KEYS: LOAD_KEYS, text: text, messageForKind: messageForKind,
           normalize: normalize, restoreFrame: restoreFrame, EXPORT_FORMATS: EXPORT_FORMATS, EXPORT_STATUSES: EXPORT_STATUSES, FEATURE_EXPORT: FEATURE_EXPORT,
           REASON_LOCKED: REASON_LOCKED, REASON_REQUEST_FAILED: REASON_REQUEST_FAILED,
           REASON_DIALOG_CANCELLED: REASON_DIALOG_CANCELLED };
});
