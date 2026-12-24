// StemPlayer の画面（M3-B3b）。芯（ui_core.js）の getView()・getPosition() を見て描き、
// ボタンとスライダーを芯の入口へつなぐだけ。状態の判断・通信・時間切れの決まりは、ここに書かない（芯が持つ）。
//
// ブラウザでは globalThis.StemUi（読み込んだ時に自分で起動する）。node では require で読み、
// createUi({ document, core, StemCore, raf, caf }) に模型を渡して試験する。
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else { root.StemUi = api; api.boot(root); }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  // 芯の screen と、出す部分の id。どの screen でも出るのは 1 つだけ
  const SECTION_OF = Object.freeze({
    connecting: 'screen-connecting',
    select: 'screen-select',
    wait: 'screen-wait',
    main: 'screen-main',
    fatal: 'screen-message',
    offline: 'screen-message',
  });
  const SECTION_IDS = Object.freeze(Array.from(new Set(Object.keys(SECTION_OF).map(function (k) { return SECTION_OF[k]; }))));

  // 画面の部品の id（index.html と食い違わないことを試験が見る）
  const IDS = Object.freeze({
    notice: 'notice',
    connectingText: 'connecting-text',
    messageText: 'message-text',
    selectName: 'select-name', selectError: 'select-error', btnPick: 'btn-pick', btnStart: 'btn-start', dropZone: 'drop-zone',
    btnPlayOriginal: 'btn-play-original', selectOriginalNote: 'select-original-note',
    mainOriginalBadge: 'main-original-badge', tracksNote: 'tracks-note', btnSplitNow: 'btn-split-now',
    waitTitle: 'wait-title', waitText: 'wait-text', waitPercent: 'wait-percent', waitBar: 'wait-bar', waitBarFill: 'wait-bar-fill',
    waitElapsed: 'wait-elapsed', waitRemaining: 'wait-remaining', btnCancel: 'btn-cancel',
    mainTitle: 'main-title', mainError: 'main-error', btnOpenOther: 'btn-open-other', btnPlay: 'btn-play', btnPrev: 'btn-prev', btnNext: 'btn-next', seek: 'seek', timePos: 'time-pos', timeDur: 'time-dur',
    // 書き出し（P2-2）: メイン画面のボタンと鍵の印・窓の部品（窓の部品は index.html に固定で置いてある。ここは字と hidden だけを書き換える）
    btnExport: 'btn-export', exportLock: 'export-lock', exportDialog: 'export-dialog', exportSong: 'export-song', exportMixMaster: 'export-mix-master',
    exportDest: 'export-dest', exportPick: 'export-pick', exportMessage: 'export-message', exportProgress: 'export-progress',
    exportBar: 'export-bar', exportBarFill: 'export-bar-fill', exportPercent: 'export-percent', exportResult: 'export-result',
    exportResultText: 'export-result-text', exportResultPath: 'export-result-path', exportResultClipped: 'export-result-clipped',
    exportSection: 'export-section', exportSectionInfo: 'export-section-info', exportSectionNote: 'export-section-note',
    exportStart: 'export-start', exportCancel: 'export-cancel', exportClose: 'export-close', exportReveal: 'export-reveal',
    // 既定のフォルダの設定の窓: 開く歯車（選ぶ画面・メイン画面）と、窓の部品
    btnSettingsSelect: 'btn-settings-select', btnSettingsMain: 'btn-settings-main', settingsDialog: 'settings-dialog',
    settingsMusicPath: 'settings-music-path', settingsMusicChange: 'settings-music-change', settingsMusicMissing: 'settings-music-missing',
    settingsExportPath: 'settings-export-path', settingsExportChange: 'settings-export-change', settingsExportMissing: 'settings-export-missing',
    settingsMessage: 'settings-message', settingsClose: 'settings-close',
    // 選ぶ画面の「動いています」の印（曲を選ぶ・分離を始める頼みの返事を待つ間だけ出る）
    selectBusy: 'select-busy',
    // 分離済みの曲の窓（P2-6a-4a）: 開くボタン（選ぶ画面・メイン画面）と、窓の枠。曲の行（li）だけは、ここから作る（id は付けない）
    btnLibrarySelect: 'btn-library-select', btnLibraryMain: 'btn-library-main', libraryDialog: 'library-dialog', libraryMessage: 'library-message',
    librarySearch: 'library-search', libraryCount: 'library-count',
    libraryListStage: 'library-list-stage', libraryTotal: 'library-total', libraryWarn: 'library-warn', libraryEmpty: 'library-empty',
    libraryList: 'library-list', libraryClose: 'library-close',
    libraryConfirmStage: 'library-confirm-stage', libraryConfirmText: 'library-confirm-text',
    libraryConfirmDelete: 'library-confirm-delete', libraryConfirmCancel: 'library-confirm-cancel',
    // 左の柱の曲の一覧（P2-6b 段 4a）: 柱・文・下のボタン。曲の行（li）だけは、ここから作る
    appBody: 'app-body', side: 'side', playlistMessage: 'playlist-message', playlistResult: 'playlist-result', playlistDismiss: 'playlist-dismiss',
    playlistEmpty: 'playlist-empty', playlistList: 'playlist-list', playlistUp: 'playlist-up', playlistDown: 'playlist-down',
    playlistRemove: 'playlist-remove', playlistPicking: 'playlist-picking', playlistPick: 'playlist-pick',
    // 一覧のファイルの名前・開く・保存と、置き換える前の確かめ
    playlistFile: 'playlist-file', playlistFiles: 'playlist-files', playlistOpenFile: 'playlist-open-file',
    playlistSave: 'playlist-save', playlistSaveAs: 'playlist-save-as', playlistConfirm: 'playlist-confirm',
    playlistConfirmText: 'playlist-confirm-text', playlistConfirmOpen: 'playlist-confirm-open', playlistConfirmCancel: 'playlist-confirm-cancel',
  });
  const exportMixId = function (part) { return 'export-mix-' + part; };
  const exportFormatId = function (fmt) { return 'export-fmt-' + fmt; };

  // 書き出しが断られた・やめた理由の名前（親が返す reason・やめた理由）→ 辞書の鍵。引用符つきの鍵を並べる（つなぎ合わせない）。
  // 知らない名前・名前が無いときは EXPORT_REASON_UNKNOWN の文
  const EXPORT_REASON_KEYS = Object.freeze({
    locked: 'export.reason_locked',
    unknown_feature: 'export.reason_unknown_feature',
    busy: 'export.reason_busy',
    no_destination: 'export.reason_no_destination',
    format_mismatch: 'export.reason_format_mismatch',
    dest_is_source: 'export.reason_dest_is_source',
    dest_exists: 'export.reason_dest_exists',
    dest_in_managed_dir: 'export.reason_dest_in_managed_dir',
    request_failed: 'export.reason_request_failed',
    pick_failed: 'export.reason_pick_failed',
    file_missing: 'export.reason_file_missing',
    open_failed: 'export.reason_open_failed',
    dialog_cancelled: 'export.reason_dialog_cancelled',
    job_mismatch: 'export.reason_job_mismatch',
    no_result: 'export.reason_no_result',
    bad_request: 'export.reason_bad_request',
    song_changed: 'export.reason_song_changed',
    closing: 'export.reason_closing',
    user: 'export.reason_user',
  });
  const EXPORT_REASON_UNKNOWN = 'export.reason_unknown';
  const EXPORT_REASON_LOCKED = 'locked';
  const EXPORT_REASON_NO_DESTINATION = 'no_destination';
  const EXPORT_REASON_FORMAT_MISMATCH = 'format_mismatch';
  const EXPORT_REASON_BUSY = 'busy';
  function exportReasonKey(name) {
    return typeof name === 'string' && Object.prototype.hasOwnProperty.call(EXPORT_REASON_KEYS, name) ? EXPORT_REASON_KEYS[name] : EXPORT_REASON_UNKNOWN;
  }
  // 設定の窓の失敗の理由（親が返す reason）→ 辞書の鍵。知らない名前は SETTINGS_REASON_UNKNOWN
  const SETTINGS_REASON_KEYS = Object.freeze({
    write_failed: 'settings.reason_write_failed',
    pick_failed: 'settings.reason_pick_failed',
    in_managed_dir: 'settings.reason_in_managed_dir',
    busy: 'settings.reason_busy',
    closing: 'settings.reason_closing',
  });
  const SETTINGS_REASON_UNKNOWN = 'settings.reason_failed';
  // 分離済みの曲の窓が断られた・失敗した理由の名前（開く: state・bad_id・not_found・invalid・link_failed・bad_request／
  // 消す: busy・in_use・key_mismatch・bad_id・bad_key・not_found・not_plain・unexpected_content・partial・bad_request／
  // 頼みが届かなかった時の request_failed）→ 辞書の鍵。引用符つきの鍵を並べる（つなぎ合わせない）。知らない名前は LIBRARY_REASON_UNKNOWN
  const LIBRARY_REASON_KEYS = Object.freeze({
    state: 'library.reason_state',
    bad_id: 'library.reason_bad_id',
    bad_key: 'library.reason_bad_key',
    bad_request: 'library.reason_bad_request',
    not_found: 'library.reason_not_found',
    invalid: 'library.reason_invalid',
    link_failed: 'library.reason_link_failed',
    busy: 'library.reason_busy',
    in_use: 'library.reason_in_use',
    key_mismatch: 'library.reason_key_mismatch',
    not_plain: 'library.reason_not_plain',
    unexpected_content: 'library.reason_unexpected_content',
    partial: 'library.reason_partial',
    request_failed: 'library.reason_request_failed',
  });
  const LIBRARY_REASON_UNKNOWN = 'library.reason_unknown';
  function libraryReasonKey(name) {
    return typeof name === 'string' && Object.prototype.hasOwnProperty.call(LIBRARY_REASON_KEYS, name) ? LIBRARY_REASON_KEYS[name] : LIBRARY_REASON_UNKNOWN;
  }
  // 画面が芯へ渡す口の名前（芯の側は 6a-4b が、この名前で作る）。押された事を、行の id（結果のフォルダの名前）とともに渡すだけ
  const LIBRARY_CORE_API = Object.freeze({
    open: 'openLibrary', close: 'closeLibrary', openSong: 'libraryOpenSong', askDelete: 'libraryAskDelete',
    confirmDelete: 'libraryConfirmDelete', cancelDelete: 'libraryCancelDelete', search: 'setLibraryQuery',
  });
  // 曲の一覧の断られた理由の名前 → 辞書の鍵。分離済みの曲の窓の表とは、同じ名前でも文が違うので、別に持つ。知らない名前は PLAYLIST_REASON_UNKNOWN
  const PLAYLIST_REASON_KEYS = Object.freeze({
    duplicate: 'playlist.reason_duplicate',
    full: 'playlist.reason_full',
    missing: 'playlist.reason_missing',
    not_found: 'playlist.reason_changed',
    key_mismatch: 'playlist.reason_changed',
    out_of_range: 'playlist.reason_changed',
    invalid: 'playlist.reason_unreadable',
    not_audio: 'playlist.reason_unreadable',
    decode_failed: 'playlist.reason_unreadable',
    write_failed: 'playlist.reason_write_failed',
    busy: 'playlist.reason_busy',
    no_dialog: 'playlist.reason_no_dialog',
  });
  const PLAYLIST_REASON_UNKNOWN = 'playlist.reason_failed';
  // 一覧の保存・開くが断られた理由の名前 → 辞書の鍵（同じ名前でも、足す・外すの時とは文が違う物があるので別に持つ）
  const FILE_REASON_KEYS = Object.freeze({
    empty: 'playlist.reason_empty',
    bad_file: 'playlist.reason_bad_file',
    write_failed: 'playlist.reason_save_failed',
    no_dialog: 'playlist.reason_no_dialog',
    busy: 'playlist.reason_busy',
  });
  function fileReasonKey(name) {
    return typeof name === 'string' && Object.prototype.hasOwnProperty.call(FILE_REASON_KEYS, name) ? FILE_REASON_KEYS[name] : PLAYLIST_REASON_UNKNOWN;
  }
  function playlistReasonKey(name) {
    return typeof name === 'string' && Object.prototype.hasOwnProperty.call(PLAYLIST_REASON_KEYS, name) ? PLAYLIST_REASON_KEYS[name] : PLAYLIST_REASON_UNKNOWN;
  }
  // まとめて足した結果の、足せなかった数（この順に、1 以上の物だけ 1 行ずつ出す）
  const PICK_SKIP_KEYS = Object.freeze([
    ['duplicate', 'playlist.result_duplicate'],
    ['unsupported', 'playlist.result_unsupported'],
    ['unreadable', 'playlist.result_unreadable'],
    ['full', 'playlist.result_full'],
    ['over_batch', 'playlist.result_over_batch'],
  ]);
  // 行の状態の印の文（ready は字を出さず、読み上げと title に使う）
  const PLAYLIST_STATUS_KEYS = Object.freeze({
    ready: 'playlist.status_ready',
    needs_split: 'playlist.status_needs_split',
    missing: 'playlist.status_missing',
  });
  // 柱を出す画面
  const SIDE_SCREENS = Object.freeze(['select', 'wait', 'main']);
  // 日本語の変換の途中のキーに、ブラウザが入れる番号（isComposing が立たない環境があるため。真の定数）
  const IME_KEY_CODE = 229;
  // 大きさの単位（バイト → MB・GB。10 の累乗。設定の library_warn_gb と同じ数え方。真の定数）
  const BYTES_PER_MB = 1e6;
  const BYTES_PER_GB = 1e9;
  const GB_DECIMALS = 10;   // GB は小数 1 桁まで（10 倍して丸める）
  const gainId = function (part) { return 'gain-' + part; };
  const muteId = function (part) { return 'mute-' + part; };
  const gainLabelId = function (part) { return 'gain-label-' + part; };
  const MASTER_IDS = Object.freeze({ input: 'gain-master', label: 'gain-label-master' });
  // 再生の速さ（P2-3）: つまみ・選んだ %（用意の間も、選んだ値を出す。音が替わるのは用意が済んだ後）・一言（準備中など）・100% に戻すボタン
  const SPEED_IDS = Object.freeze({ input: 'speed', label: 'speed-label', note: 'speed-note', reset: 'speed-reset' });
  // 区間（A・B）の印と、置くボタン（P2-4 A4）。marks=印の層・band=帯・flagA／flagB=札・note=有効でない時の一言・markA／markB／clear=ボタン
  const SPAN_IDS = Object.freeze({ marks: 'section-marks', band: 'section-band', flagA: 'section-flag-a', flagB: 'section-flag-b',
                                   note: 'section-note', markA: 'section-mark-a', markB: 'section-mark-b', clear: 'section-clear' });
  // 繰り返しのボタン・その字・効かない時の一言
  const REPEAT_IDS = Object.freeze({ toggle: 'repeat-toggle', name: 'repeat-name', note: 'repeat-note' });
  // 繰り返しの 4 状態の見え方（芯の repeatMode → 入の印・絵・字の鍵）。知らない値は切と同じに見せる
  const REPEAT_LOOKS = Object.freeze({
    off: Object.freeze({ on: 'false', icon: 'repeat', key: 'page.repeat_off' }),
    all: Object.freeze({ on: 'true', icon: 'repeat', key: 'page.repeat_all' }),
    one: Object.freeze({ on: 'true', icon: 'repeat-one', key: 'page.repeat_one' }),
    shuffle: Object.freeze({ on: 'true', icon: 'shuffle', key: 'page.repeat_shuffle' }),
  });

  // 秒を「m:ss」に（60 は時間の単位。真の定数）
  function formatTime(sec) {
    const s = Math.max(0, Math.floor(Number.isFinite(sec) ? sec : 0));
    const ss = String(s % 60);
    return Math.floor(s / 60) + ':' + (ss.length < 2 ? '0' + ss : ss);
  }

  // 秒を「m:ss.s」に（10 分の 1 秒まで。切り捨て＝実際より先の時刻を出さない）。書き出す区間の始め・終わり・長さに使う
  // （区間の最小の長さは 1 秒より短いので、「m:ss」では長さが 0:00 になり、違う区間が同じ表示になる）。
  // TENTHS は 1 秒を 10 に割る数（真の定数）。TIME_EPS は、0.1 秒きざみの値を 10 倍した時の浮動小数の欠け（9.7 × 10 = 96.99…）の逃がし
  const TENTHS = 10;
  const TIME_EPS = 1e-9;
  function formatTimeFine(sec) {
    const t = Math.max(0, Math.floor((Number.isFinite(sec) ? sec : 0) * TENTHS + TIME_EPS));
    const s = Math.floor(t / TENTHS);
    const ss = String(s % 60);
    return Math.floor(s / 60) + ':' + (ss.length < 2 ? '0' + ss : ss) + '.' + (t % TENTHS);
  }

  // 入口の URL の道筋（/<合言葉>/app/index.html）から、芯へ渡す base（/<合言葉>/）を作る
  function baseFromPathname(pathname) {
    const m = /^(.*\/)app\/[^/]*$/.exec(String(pathname));
    if (!m) throw new Error('入口の URL の形が違う: ' + pathname);
    return m[1];
  }

  // index.html に埋まった辞書（<script type="application/json" id="i18n-catalog">）を読む。問い合わせは増やさない。
  // script が無い・JSON が壊れている・形が違うときは {} を返す（画面は動き、文の所に鍵の名前が出る）。理由は warn で知らせる
  function readCatalog(doc, warn) {
    try {
      const node = doc.getElementById('i18n-catalog');
      if (!node) { warn('i18n_catalog_missing'); return {}; }
      const obj = JSON.parse(node.textContent);
      if (obj !== null && typeof obj === 'object' && !Array.isArray(obj)) return obj;
      warn('i18n_catalog_bad_shape');
    } catch (e) {
      warn('i18n_catalog_unreadable', e);
    }
    return {};
  }

  function createUi(deps) {
    const doc = deps.document;
    const core = deps.core;
    const SC = deps.StemCore;
    const PARTS = SC.PARTS;
    const warn = deps.onWarn || function () {};
    // 辞書（鍵 → 文）。渡されなければ、index.html に埋まった物を読む。無い・壊れているときは、文の所に鍵の名前が出る
    const texts = deps.texts || readCatalog(doc, warn);
    const missingSeen = new Set();
    const tr = function (key, values) {
      return SC.text(texts, key, values, function (k) { if (!missingSeen.has(k)) { missingSeen.add(k); warn('i18n_missing', k); } });
    };
    const raf = deps.raf;
    const caf = deps.caf;

    const byId = function (id) {
      const el = doc.getElementById(id);
      if (!el) throw new Error('index.html に id が無い: ' + id);
      return el;
    };
    const el = {};
    Object.keys(IDS).forEach(function (k) { el[k] = byId(IDS[k]); });
    const sections = {};
    SECTION_IDS.forEach(function (id) { sections[id] = byId(id); });
    const gains = {};
    PARTS.forEach(function (p) { gains[p] = { input: byId(gainId(p)), label: byId(gainLabelId(p)), mute: byId(muteId(p)) }; });
    const master = { input: byId(MASTER_IDS.input), label: byId(MASTER_IDS.label) };
    const speed = { input: byId(SPEED_IDS.input), label: byId(SPEED_IDS.label), note: byId(SPEED_IDS.note), reset: byId(SPEED_IDS.reset) };
    const span = {};
    Object.keys(SPAN_IDS).forEach(function (k) { span[k] = byId(SPAN_IDS[k]); });
    const rep = {};
    Object.keys(REPEAT_IDS).forEach(function (k) { rep[k] = byId(REPEAT_IDS[k]); });
    const exportMix = {};
    PARTS.forEach(function (p) { exportMix[p] = byId(exportMixId(p)); });
    const exportFormatButtons = {};
    SC.EXPORT_FORMATS.forEach(function (f) { exportFormatButtons[f] = byId(exportFormatId(f)); });

    let seeking = false;       // シークの棒を掴んでいる間は、位置の表示で上書きしない
    let rafId = null;
    let lastScreen = null;
    let destroyed = false;

    function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
    function setHidden(node, hidden) { if (node.hidden !== hidden) node.hidden = hidden; }

    const PERCENT = 100;       // 1 = 100%（% の単位。真の定数）
    function percentText(g) { return Math.round(g * PERCENT) + '%'; }

    function renderWait(v) {
      setText(el.waitTitle, v.name || '');
      const p = v.progress;
      let text;
      if (v.waitKind === 'cancelling') text = tr('progress.cancel');
      else if (p && typeof p.text === 'string') text = p.text;
      else text = tr('progress.load');
      setText(el.waitText, text);
      // 割合が無い（null）・まだ 0（用意している間・最初の区切りが済む前）の間は、割合を出さない。0% の止まった帯は、動いていないように見える
      const rawBar = p && typeof p.bar === 'number' ? p.bar : null;
      const bar = rawBar !== null && rawBar > 0 ? rawBar : null;
      setHidden(el.waitPercent, bar === null);
      if (bar !== null) setText(el.waitPercent, percentText(bar));
      // 棒: 割合が無いときは「動いている」見た目（indeterminate）にして、止まって見えないようにする
      el.waitBar.setAttribute('data-indeterminate', bar === null ? 'true' : 'false');
      el.waitBarFill.style.width = bar === null ? '' : percentText(bar);
      const elapsed = p && typeof p.elapsed_text === 'string' ? p.elapsed_text : null;
      const remaining = p && typeof p.remaining_text === 'string' ? p.remaining_text : null;
      setHidden(el.waitElapsed, elapsed === null);
      if (elapsed !== null) setText(el.waitElapsed, elapsed);
      setHidden(el.waitRemaining, remaining === null);
      if (remaining !== null) setText(el.waitRemaining, remaining);
      el.btnCancel.disabled = !v.canCancel;
      setHidden(el.btnCancel, v.waitKind !== 'separating');
    }

    function renderSelect(v) {
      const hasName = !!v.name;   // 曲を選んだ後だけ名前が来る（芯が返す値のまま）
      setHidden(el.selectName, !hasName);
      setText(el.selectName, hasName ? v.name : '');
      setHidden(el.selectError, !v.error);
      setText(el.selectError, v.error || '');
      el.btnPick.disabled = !v.canPick;
      el.btnStart.disabled = !v.canStart;
      setHidden(el.btnStart, !hasName);
      el.btnPlayOriginal.disabled = !v.canPlayOriginal;
      setHidden(el.btnPlayOriginal, !hasName);
      // 押した返事を待つ間（状態が変わるまで）は、固まっていない印を出す。ボタンは芯の can* で押せなくなっている
      setHidden(el.selectBusy, v.selectBusy !== true);
    }

    function renderMain(v) {
      setText(el.mainTitle, v.name || '');
      // 前の曲を鳴らしたまま断られたとき（MP3 でないファイルなど）の原因文。ふだんは隠れていて、配置を動かさない
      setHidden(el.mainError, !v.error);
      setText(el.mainError, v.error || '');
      el.btnOpenOther.disabled = !v.canPick;
      el.btnPlay.disabled = !v.canPlay;
      const playing = v.transport === 'playing';
      el.btnPlay.setAttribute('data-playing', playing ? 'true' : 'false');
      const playLabel = playing ? tr('page.pause') : tr('page.play');
      el.btnPlay.setAttribute('aria-label', playLabel);
      setText(el.btnPlay, playLabel);
      el.seek.disabled = !v.canPlay;
      if (String(el.seek.max) !== String(v.duration)) el.seek.max = String(v.duration);
      setText(el.timeDur, formatTime(v.duration));
      PARTS.forEach(function (p) {
        const g = v.gains[p];
        const max = Number(gains[p].input.max);
        const want = String(g * max);
        if (Number(gains[p].input.value) !== g * max) gains[p].input.value = want;
        setText(gains[p].label, percentText(g));
        // ミュート: スライダーと % は「戻る先の音量」のまま。ボタンの押された状態と見た目（data-muted）で、消えていると示す
        const m = v.muted[p] === true;
        gains[p].input.disabled = !v.canMix;
        gains[p].mute.disabled = !v.canMix || !v.canPlay;
        gains[p].mute.setAttribute('aria-pressed', m ? 'true' : 'false');
        gains[p].mute.setAttribute('data-muted', m ? 'true' : 'false');
        gains[p].input.setAttribute('data-muted', m ? 'true' : 'false');
      });
      // 全体の音量: スライダーの値は % の数（0〜200）。% の単位 100 は真の定数（percentText と同じ）
      master.input.disabled = !v.canPlay;
      if (Number(master.input.value) !== v.master * PERCENT) master.input.value = String(v.master * PERCENT);
      setText(master.label, percentText(v.master));
      // 100% を超えた側（音を持ち上げている側）は、帯のその部分とつまみの色を替える。位置は 0〜1 の割合で CSS へ渡す
      const mMax = Number(master.input.max);
      master.input.setAttribute('data-boost', v.master * PERCENT > PERCENT ? 'true' : 'false');
      if (mMax > 0 && master.input.style && typeof master.input.style.setProperty === 'function') {
        master.input.style.setProperty('--fill', String(v.master * PERCENT / mMax));
        master.input.style.setProperty('--unity', String(PERCENT / mMax));
      }
      renderSpeed(v);
      renderSection(v);
      renderSongNav(v);
      renderRepeat(v);
    }

    // 区間（A・B）の印。値は getView() の物だけ（位置は 0〜1 の割合。% にして、印の層の幅に対する left・width に書く）。
    // 札は、置いてある方だけ出す（片方だけでも出す）。帯と「有効」の見え方は、区間が有効（sectionKind が 'valid'）の時だけ。それ以外の札は薄い
    function pctOf(pos) {
      return typeof pos === 'number' && Number.isFinite(pos) ? String(Math.min(1, Math.max(0, pos)) * PERCENT) + '%' : null;
    }
    function setStyle(node, name, value) { if (node.style[name] !== value) node.style[name] = value; }
    function renderSection(v) {
      const kind = v.sectionKind;
      const aPct = pctOf(v.sectionAPos);
      const bPct = pctOf(v.sectionBPos);
      const showA = kind !== 'none' && aPct !== null;
      const showB = kind !== 'none' && bPct !== null;
      const valid = kind === 'valid' && showA && showB;
      span.marks.setAttribute('data-kind', typeof kind === 'string' ? kind : 'none');
      setHidden(span.flagA, !showA);
      setHidden(span.flagB, !showB);
      if (showA) setStyle(span.flagA, 'left', aPct);
      if (showB) setStyle(span.flagB, 'left', bPct);
      span.flagA.setAttribute('data-dim', valid ? 'false' : 'true');
      span.flagB.setAttribute('data-dim', valid ? 'false' : 'true');
      setHidden(span.band, !valid);
      if (valid) {
        setStyle(span.band, 'left', aPct);
        setStyle(span.band, 'width', String(Math.max(0, Math.min(1, v.sectionBPos) - Math.max(0, Math.min(1, v.sectionAPos))) * PERCENT) + '%');
      }
      span.markA.disabled = !v.canMarkA;
      span.markB.disabled = !v.canMarkB;
      span.clear.disabled = !v.canSectionClear;
      let note = '';
      if (kind === 'a_only') note = tr('page.section_need_b');
      else if (kind === 'b_only') note = tr('page.section_need_a');
      else if (kind === 'invalid') note = tr('page.section_too_short', { sec: v.sectionMinSec === null ? '' : v.sectionMinSec });
      else if (valid) note = tr('page.section_playing');
      setText(span.note, note);
    }

    // 前の曲・次の曲: 曲の一覧が在る時だけ出す。押せるか（一覧の端・返事待ち・繰り返しの状態）は芯の can* が決める
    function renderSongNav(v) {
      const listed = !!v.playlist && v.playlist.available === true;
      setHidden(el.btnPrev, !listed);
      setHidden(el.btnNext, !listed);
      el.btnPrev.disabled = v.canPlaylistPrev !== true;
      el.btnNext.disabled = v.canPlaylistNext !== true;
    }

    // 繰り返し: 状態は絵と字で分かる。切以外でも、区間が有効な間は音に効かない（薄くして、一言で知らせる）
    function renderRepeat(v) {
      const mode = Object.prototype.hasOwnProperty.call(REPEAT_LOOKS, v.repeatMode) ? v.repeatMode : 'off';
      const look = REPEAT_LOOKS[mode];
      const label = tr(look.key);
      const name = tr('page.repeat_aria', { mode: label });
      rep.toggle.disabled = !v.canRepeat;
      setAttr(rep.toggle, 'data-mode', mode);
      setAttr(rep.toggle, 'data-on', look.on);
      setAttr(rep.toggle, 'data-icon', look.icon);
      setAttr(rep.toggle, 'data-active', v.repeatActive ? 'true' : 'false');
      setAttr(rep.toggle, 'aria-label', name);
      setAttr(rep.toggle, 'title', name);
      setText(rep.name, label);
      setText(rep.note, mode !== 'off' && !v.repeatActive ? tr('page.repeat_overridden') : '');
    }

    // 再生の速さ: つまみの値は「選んだ速さ」（準備中でも選んだ値のまま）。% の数（つまみの min〜max）。100% から外れている間は橙
    function renderSpeed(v) {
      const pct = Math.round(v.speed * PERCENT);
      speed.input.disabled = !v.canSpeed;
      if (Number(speed.input.value) !== pct) speed.input.value = String(pct);
      setText(speed.label, percentText(v.speed));
      speed.input.setAttribute('data-off-unity', pct !== PERCENT ? 'true' : 'false');
      const sMin = Number(speed.input.min);
      const sSpan = Number(speed.input.max) - sMin;
      if (sSpan > 0 && speed.input.style && typeof speed.input.style.setProperty === 'function') {
        speed.input.style.setProperty('--fill', String((pct - sMin) / sSpan));
        speed.input.style.setProperty('--unity', String((PERCENT - sMin) / sSpan));
      }
      speed.reset.disabled = !v.canSpeedReset;
      let note = '';
      if (v.speedPrep === SC.SPEED_PREP.PREPARING) note = tr('page.speed_preparing');
      else if (v.speedPrep === SC.SPEED_PREP.UNAVAILABLE) note = tr(v.speedCanRetry ? 'page.speed_retry' : 'page.speed_unavailable');
      setText(speed.note, note);
    }

    // 書き出しの窓。値は getView() のものだけ（押せるかは芯の can*）。理由の文の持ち主は芯（頼みと窓に結び付け、状態が変わったら消す。
    // v.exportNote は理由の名前）。ここは名前から辞書の文を引くだけ。押せない時の理由の文は、いまの芯の値から毎回導く
    // （古い文が残らない）: 口が閉じている・形式の食い違い・別の曲の回が走っている・保存する場所が未選択
    // ---- 設定の窓（値は getView().settings の物だけ）----
    function renderSettingsRow(s, value, pathEl, changeEl, missingEl, notSetKey) {
      let text = '';
      if (value) text = value.path === null ? tr(notSetKey) : value.path;
      else if (!s.failed) text = tr('settings.loading');
      setText(pathEl, text);
      setHidden(missingEl, !(value && value.path !== null && !value.found));
      changeEl.disabled = !s.canChange;
    }
    function renderSettings(v) {
      const canOpen = v.canSettingsOpen === true;
      el.btnSettingsSelect.disabled = !canOpen;
      el.btnSettingsMain.disabled = !canOpen;
      const s = v.settings;
      const open = !!s && s.open === true;
      setHidden(el.settingsDialog, !open);
      if (!open) return;
      const values = s.values || {};
      renderSettingsRow(s, values.music_dir, el.settingsMusicPath, el.settingsMusicChange, el.settingsMusicMissing, 'settings.not_set_music');
      renderSettingsRow(s, values.export_dir, el.settingsExportPath, el.settingsExportChange, el.settingsExportMissing, 'settings.not_set_export');
      let message = '';
      if (s.note !== null) message = tr(Object.prototype.hasOwnProperty.call(SETTINGS_REASON_KEYS, s.note) ? SETTINGS_REASON_KEYS[s.note] : SETTINGS_REASON_UNKNOWN);
      else if (s.failed) message = tr('settings.load_failed');
      setHidden(el.settingsMessage, message === '');
      setText(el.settingsMessage, message);
      el.settingsClose.disabled = !s.canClose;
    }

    function renderExport(v) {
      setHidden(el.exportLock, !v.exportLocked);
      el.btnExport.disabled = !v.canExportOpen;
      if (v.exportBlock === 'no_stems' && v.screen === 'main') {
        el.btnExport.setAttribute('title', tr('page.export_no_stems'));
      } else if (el.btnExport.getAttribute('title') !== null) {
        el.btnExport.removeAttribute('title');
      }
      const open = v.exportDialog === true;
      setHidden(el.exportDialog, !open);
      if (!open) return;
      const st = v.exportState;
      const running = st.status === 'running';
      setText(el.exportSong, v.name || '');
      const mix = v.exportMix;
      PARTS.forEach(function (p) {
        setText(exportMix[p], mix ? (mix.muted[p] === true ? tr('page.export_mix_muted') : percentText(mix.gains[p])) : '');
      });
      setText(el.exportMixMaster, mix ? percentText(mix.master) : '');
      SC.EXPORT_FORMATS.forEach(function (f) {
        exportFormatButtons[f].setAttribute('aria-pressed', f === v.exportFormat ? 'true' : 'false');
        exportFormatButtons[f].disabled = running || v.exportStarting || v.exportPicking;
      });
      // 区間だけを書き出す選び: 区間が有効な時だけ押せる。入・切は aria-pressed と data-on の両方。有効でない時は理由の一言、有効な時は始め・終わり・長さ
      const secOn = v.exportSection === true;
      el.exportSection.disabled = !v.canExportSection;
      el.exportSection.setAttribute('aria-pressed', secOn ? 'true' : 'false');
      el.exportSection.setAttribute('data-on', secOn ? 'true' : 'false');
      el.exportSectionInfo.setAttribute('data-on', secOn ? 'true' : 'false');
      const rng = v.exportSectionRange;
      setText(el.exportSectionInfo, rng ? tr('page.export_section_info', { start: formatTimeFine(rng.start), end: formatTimeFine(rng.end), length: formatTimeFine(rng.length) }) : '');
      setText(el.exportSectionNote, rng ? '' : tr('page.export_section_need'));
      const dest = st.destination;
      setText(el.exportDest, dest ? dest.name : tr('page.export_dest_empty'));
      el.exportDest.setAttribute('data-empty', dest ? 'false' : 'true');
      el.exportPick.disabled = !v.canExportPick;

      // 進み具合の帯（割合が無いときは「動いている」見た目）
      setHidden(el.exportProgress, !running);
      const bar = typeof st.progress === 'number' ? st.progress : null;
      el.exportBar.setAttribute('data-indeterminate', bar === null ? 'true' : 'false');
      el.exportBarFill.style.width = bar === null ? '' : percentText(bar);
      setHidden(el.exportPercent, bar === null);
      if (bar !== null) setText(el.exportPercent, percentText(bar));

      // 結果の行（出来た・失敗・やめた）
      let kind = 'none';
      let resultText = '';
      if (st.status === 'done') { kind = 'done'; resultText = tr('export.done'); }
      else if (st.status === 'failed') { kind = 'failed'; resultText = st.error || tr('export.unexpected'); }
      else if (st.status === 'cancelled') { kind = 'cancelled'; resultText = tr(exportReasonKey(st.reason)); }
      setHidden(el.exportResult, kind === 'none');
      el.exportResult.setAttribute('data-kind', kind);
      setText(el.exportResultText, resultText);
      const done = kind === 'done' && st.result ? st.result : null;
      setHidden(el.exportResultPath, done === null);
      setText(el.exportResultPath, done ? done.path : '');
      setHidden(el.exportResultClipped, done === null || done.clipped !== true);
      setText(el.exportResultClipped, done && done.clipped === true ? tr('export.done_clipped') : '');

      // 押せない・断られた理由の 1 行。書き出している間は、やめるの失敗だけ。それ以外は、いまの状態の理由（口が閉じている）>
      // 断られた理由（芯が窓と頼みに結び付けた物）> 形式の食い違い > 別の曲の回が走っている > 場所が未選択。
      // 保存の窓・始めるの途中は、案内を出さない（返事が来れば、状態が決める）
      let noteName = null;
      let noteKind = 'error';
      if (running) {
        noteName = v.exportNote;
      } else if (v.exportLocked) {
        noteName = v.exportLockReason || EXPORT_REASON_LOCKED;
      } else if (v.exportNote) {
        noteName = v.exportNote;
      } else if (!v.exportPicking && !v.exportStarting) {
        if (dest && dest.format !== v.exportFormat) noteName = EXPORT_REASON_FORMAT_MISMATCH;
        else if (v.exportOtherRunning) noteName = EXPORT_REASON_BUSY;
        else if (!dest) { noteName = EXPORT_REASON_NO_DESTINATION; noteKind = 'hint'; }
      }
      setHidden(el.exportMessage, noteName === null);
      el.exportMessage.setAttribute('data-kind', noteKind);
      setText(el.exportMessage, noteName === null ? '' : tr(exportReasonKey(noteName)));

      // 出来た時だけ出る「フォルダを開く」（開く相手は親が覚えている出来たファイル。画面はパスを送らない）
      setHidden(el.exportReveal, kind !== 'done');
      el.exportReveal.disabled = !v.canExportReveal;
      el.exportStart.disabled = !v.canExportStart;
      // 出来た後は、始めるを隠し、閉じるを「OK」1 つにする（もう一度書き出すなら、開き直す。開き直した窓は前の回を見せない）
      setHidden(el.exportStart, running || kind === 'done');
      el.exportCancel.disabled = !v.canExportCancel;
      setHidden(el.exportCancel, !running);
      setText(el.exportClose, tr(kind === 'done' ? 'page.export_ok' : 'page.export_close'));
      el.exportClose.disabled = !v.canExportClose;
      setHidden(el.exportClose, running);
    }

    // ---- 分離済みの曲の窓（P2-6a-4a）----
    // 値は getView().library の物だけ。形（芯が出す。無ければ窓は閉じている物として扱う）:
    //   { open, loading, failed, count, totalBytes, warn, warnBytes, canClose, busy, note, confirm,
    //     items: [{ id, key, title, seconds, bytes, valid, stale, current, canOpen, canDelete, deleteBlock }] }
    //   note = 断られた理由の名前 or null ／ confirm = null or { id, title, bytes, canConfirm, canCancel } ／
    //   deleteBlock = null か 'in_use'・'busy'（消せない理由の名前）。title / seconds は null がある
    // 押せるか: 開く = canOpen かつ valid ／ 消す = canDelete かつ deleteBlock が無い（どちらも、窓が頼みの返事を待つ間（busy）は押せない）
    // 行（li）は、見せる物が変わった時だけ作り直す（押している最中に、押したボタンが入れ替わって押しが消えるのを避ける）
    let librarySig = null;
    let libraryWasOpen = false;
    function callCore(name, arg) {
      const f = core[name];
      if (typeof f === 'function') swallow(f.call(core, arg));
    }
    function sizeText(bytes) {
      const b = typeof bytes === 'number' && Number.isFinite(bytes) && bytes > 0 ? bytes : 0;
      if (b >= BYTES_PER_GB) return tr('library.size_gb', { gb: String(Math.round(b / BYTES_PER_GB * GB_DECIMALS) / GB_DECIMALS) });
      return tr('library.size_mb', { mb: String(Math.round(b / BYTES_PER_MB)) });
    }
    function songName(title) { return typeof title === 'string' && title !== '' ? title : tr('library.untitled'); }
    function libraryNode(tag, cls, text) {
      const n = doc.createElement(tag);
      if (cls) n.className = cls;
      if (text !== undefined) n.textContent = text;
      return n;
    }
    function libraryButton(cls, icon, label, aria, disabled, onClick) {
      const b = libraryNode('button', 'btn ' + cls, label);
      b.setAttribute('type', 'button');
      b.setAttribute('data-icon', icon);
      b.setAttribute('aria-label', aria);
      b.disabled = disabled;
      b.addEventListener('click', onClick);
      return b;
    }
    // add は、曲の一覧が使える時だけ { addable, listed }（行の id の配列）。使えない時は null（行は今のまま）
    function libraryRow(item, busy, add) {
      const valid = item.valid === true;
      const name = songName(item.title);
      const li = libraryNode('li', 'library-row');
      li.setAttribute('data-id', String(item.id));
      li.setAttribute('data-valid', valid ? 'true' : 'false');
      li.setAttribute('data-stale', item.stale === true ? 'true' : 'false');
      li.setAttribute('data-current', item.current === true ? 'true' : 'false');
      li.appendChild(libraryNode('span', 'library-name', name));
      if (typeof item.artist === 'string' && item.artist !== '') {
        li.setAttribute('data-artist', 'true');
        li.appendChild(libraryNode('span', 'library-artist', item.artist));
      }
      if (typeof item.folder === 'string' && item.folder !== '') li.setAttribute('title', item.folder);
      const meta = libraryNode('span', 'library-meta');
      const sec = item.seconds;
      const length = typeof sec === 'number' && Number.isFinite(sec) && sec >= 0 ? formatTime(sec) : tr('library.row_unknown_length');
      meta.appendChild(libraryNode('span', 'library-meta-text', tr('library.row_meta', { length: length, size: sizeText(item.bytes) })));
      const badge = function (kind, key) {
        const s = libraryNode('span', 'library-badge', tr(key));
        s.setAttribute('data-kind', kind);
        meta.appendChild(s);
      };
      if (!valid) badge('broken', 'library.badge_broken');
      if (item.stale === true) badge('stale', 'library.badge_stale');
      if (item.current === true) badge('current', 'library.badge_current');
      const id = item.id;
      if (add !== null && add.listed.includes(id)) badge('listed', 'playlist.badge_listed');
      li.appendChild(meta);
      li.appendChild(libraryButton('library-open', 'open-song', tr('library.open_song'), tr('library.open_song_aria', { name: name }),
        busy || item.canOpen !== true || !valid, function () { callCore(LIBRARY_CORE_API.openSong, id); }));
      if (add !== null) {
        li.setAttribute('data-add', 'true');
        li.appendChild(libraryButton('library-add', 'playlist', tr('playlist.add'), tr('playlist.add_aria', { name: name }),
          !add.addable.includes(id), function () { callCore('playlistAdd', id); }));
      }
      const block = typeof item.deleteBlock === 'string' ? item.deleteBlock : null;
      li.appendChild(libraryButton('library-delete', 'trash', tr('library.delete_song'), tr('library.delete_song_aria', { name: name }),
        busy || item.canDelete !== true || block !== null, function () { callCore(LIBRARY_CORE_API.askDelete, id); }));
      if (block !== null) li.appendChild(libraryNode('p', 'library-row-note', tr(libraryReasonKey(block))));
      return li;
    }
    function renderLibrary(v, pl) {
      const canOpen = v.canLibraryOpen === true;
      el.btnLibrarySelect.disabled = !canOpen;
      el.btnLibraryMain.disabled = !canOpen;
      const lib = v.library !== null && typeof v.library === 'object' ? v.library : null;
      const open = lib !== null && lib.open === true;
      setHidden(el.libraryDialog, !open);
      if (!open) { librarySig = null; libraryWasOpen = false; return; }
      const failed = lib.failed === true;
      const busy = lib.busy === true;
      const items = Array.isArray(lib.items) ? lib.items : [];
      const conf = lib.confirm !== null && typeof lib.confirm === 'object' ? lib.confirm : null;
      // 上の 1 行（断られた理由・失敗）。どちらの段でも出る
      const note = typeof lib.note === 'string' && lib.note !== '' ? lib.note : null;
      // 一覧に足すのが断られた理由は、柱が窓の後ろに隠れて読めないので、ここに出す（窓の知らせが在れば、そちら）
      const addNote = pl.edit !== null && pl.edit.note && pl.edit.note.op === 'add' ? pl.edit.note : null;
      let noteText = null;
      if (note !== null) noteText = tr(libraryReasonKey(note));
      else if (addNote !== null) noteText = tr(playlistReasonKey(addNote.reason));
      setHidden(el.libraryMessage, noteText === null);
      setText(el.libraryMessage, noteText === null ? '' : noteText);
      // 2 段: 一覧の段と、消す前の確かめの段
      setHidden(el.libraryListStage, conf !== null);
      setHidden(el.libraryConfirmStage, conf === null);
      if (conf !== null) {
        setText(el.libraryConfirmText, tr('library.confirm_text', { name: songName(conf.title), size: sizeText(conf.bytes) }));
        el.libraryConfirmDelete.disabled = conf.canConfirm !== true;
        el.libraryConfirmCancel.disabled = conf.canCancel !== true;
      }
      // 合計（失敗の時は出さない）・注意（知らせるだけ。何も消さない）・空の時／読み込み中／失敗の文
      setHidden(el.libraryTotal, failed);
      setText(el.libraryTotal, failed ? '' : tr('library.total', { count: String(typeof lib.count === 'number' ? lib.count : items.length), size: sizeText(lib.totalBytes) }));
      const warn = lib.warn === true && !failed;
      setHidden(el.libraryWarn, !warn);
      setText(el.libraryWarn, warn ? tr('library.warn', { limit: sizeText(lib.warnBytes) }) : '');
      const total = typeof lib.count === 'number' ? lib.count : items.length;
      const query = typeof lib.query === 'string' ? lib.query : '';
      const shown = typeof lib.shown === 'number' ? lib.shown : items.length;
      const searching = query.trim() !== '' && !failed && total > 0;
      // 読み込み中も出しておく（窓を開いてすぐ打てるように）。曲が無い・一覧が出せない時だけ隠す
      setHidden(el.librarySearch, failed || (lib.loading !== true && total === 0));
      setText(el.libraryCount, searching ? tr('library.search_count', { shown: String(shown), count: String(total) }) : '');
      let status = '';
      if (failed) status = tr('library.list_failed');
      else if (lib.loading === true) status = tr('library.loading');
      else if (searching && shown === 0) status = tr('library.search_none', { query: query });
      else if (items.length === 0) status = tr('library.empty');
      setHidden(el.libraryEmpty, status === '');
      setText(el.libraryEmpty, status);
      el.libraryClose.disabled = lib.canClose !== true;
      // 行
      // 曲の一覧が 0 曲の間は、行に「一覧に足す」を出さない（最初の 1 曲を選ぶ人が、「開く」と迷わないように）
      const add = pl.edit === null || pl.list.items.length === 0 ? null : { addable: pl.edit.libraryAddable || [], listed: pl.edit.libraryInList || [] };
      const sig = JSON.stringify([busy, add !== null, items.map(function (it) {
        return [it.id, it.title, it.artist, it.folder, it.seconds, it.bytes, it.valid, it.stale, it.current, it.canOpen, it.canDelete, it.deleteBlock,
                add !== null && add.addable.includes(it.id), add !== null && add.listed.includes(it.id)];
      })]);
      if (sig !== librarySig) {
        librarySig = sig;
        // 行を作り直すと、押そうとしていたボタンの焦点が外れる。同じ行の同じボタンへ戻し、その行が無ければ検索の欄へ
        const active = doc.activeElement;
        const inList = !!active && el.libraryList.contains(active);
        const activeId = inList && active.parentElement ? active.parentElement.getAttribute('data-id') : null;   // ボタンは行の直下
        const activeClass = inList ? active.className : null;
        el.libraryList.replaceChildren.apply(el.libraryList, items.map(function (it) { return libraryRow(it, busy, add); }));
        if (inList) {
          const row = Array.from(el.libraryList.children).filter(function (li) { return li.getAttribute('data-id') === activeId; })[0];
          const same = row ? Array.from(row.children).filter(function (b) { return b.className === activeClass && !b.disabled; })[0] : null;
          (same || el.librarySearch).focus({ preventScroll: true });   // 見ている所を動かさない
        }
      }
      // 検索の欄の中身を書くのは、窓が開いた時だけ（打っている途中・日本語の変換の途中には、書き戻さない）
      if (!libraryWasOpen) {
        libraryWasOpen = true;
        el.librarySearch.value = query;
        if (typeof el.librarySearch.focus === 'function') el.librarySearch.focus();
      }
    }

    // ---- 左の柱の曲の一覧（P2-6b 段 4a）----
    // 値は getView() の playlist・playlistEdit・playlistNote と library.open だけ。画面が自分で持つのは「選んだ行」だけ（鍵で覚える。
    // 並べ替えても同じ曲が選ばれたまま）
    let selectedKey = null;
    // 選んだ行が、前に在った位置。動いた時と、列が一度消えて戻った時（GONE）だけ、見える所まで動かす。押して選んだ直後は動かさない
    const NOT_SHOWN_YET = -1;
    const GONE = -2;
    let selectedIndex = NOT_SHOWN_YET;
    let lastPressedKey = null;    // 続けて押す時の、1 回目に当たった曲
    let nameClick = null;         // 曲名が受けた押し（柱へ上がって来た時に、曲名の外の押しと見分ける）
    let playlistOrder = '';
    let confirming = false;       // 開く前の確かめの組を出している
    let confirmKeys = null;       // 組が出た時に見えていた並びの鍵（見えていなければ null）
    const playlistRows = new Map();   // 鍵 → 行の部品

    // 使える時は { list, edit }。どちらかが無い・使えない時は、両方 null
    function playlistState(v) {
      const list = v.playlist !== null && typeof v.playlist === 'object' ? v.playlist : null;
      const edit = v.playlistEdit !== null && typeof v.playlistEdit === 'object' ? v.playlistEdit : null;
      if (list === null || edit === null || list.available !== true) return { list: null, edit: null };
      return { list: list, edit: edit };
    }

    function setAttr(node, name, value) { if (node.getAttribute(name) !== value) node.setAttribute(name, value); }

    // 行は曲（鍵）ごとに 1 つ作り、並び・曲名・状態が替わっても使い回す（押している途中に、押した物が別の物に入れ替わらない）
    function playlistRow(key) {
      const li = libraryNode('li', 'playlist-row');
      li.setAttribute('data-key', key);
      const open = libraryButton('playlist-open', 'play', '', '', true, function () { if (!destroyed) swallow(core.playlistSelect(key)); });
      const pick = libraryNode('button', 'playlist-name', '');
      pick.setAttribute('type', 'button');
      // 1 回押すのは選ぶだけ（曲は開かない）。続けて 2 回で開く
      pick.addEventListener('click', function (e) {
        if (destroyed) return;
        // 続けて押した 2 回目が、間に並びが替わって別の曲に当たった時は、選びを替えない
        if (e && e.detail >= 2 && key !== lastPressedKey) return;
        lastPressedKey = key;
        nameClick = e;
        selectedKey = key;
        selectedIndex = NOT_SHOWN_YET;
        renderPlaylist(core.getView());
      });
      // 1 回目と違う曲に当たった続けての 2 回押しでは、開かない
      pick.addEventListener('dblclick', function () { if (!destroyed && key === lastPressedKey) swallow(core.playlistSelect(key)); });
      const mark = libraryNode('span', 'playlist-status');
      li.appendChild(open);
      li.appendChild(pick);
      li.appendChild(mark);
      return { li: li, open: open, pick: pick, mark: mark };
    }
    function fillPlaylistRow(r, item) {
      const name = songName(item.title);
      setAttr(r.li, 'data-status', item.status);
      setAttr(r.open, 'aria-label', tr('playlist.open_aria', { name: name }));
      setText(r.pick, name);
      setAttr(r.pick, 'title', name);
      // 知らない状態には字を出さない（「見つかりません」などの違う事を言わない）
      const text = Object.prototype.hasOwnProperty.call(PLAYLIST_STATUS_KEYS, item.status) ? tr(PLAYLIST_STATUS_KEYS[item.status]) : '';
      const ready = item.status === 'ready';
      setAttr(r.mark, 'data-kind', item.status);
      setText(r.mark, ready ? '' : text);
      [['role', 'img'], ['aria-label', text], ['title', text]].forEach(function (pair) {
        if (ready) setAttr(r.mark, pair[0], pair[1]);
        else if (r.mark.getAttribute(pair[0]) !== null) r.mark.removeAttribute(pair[0]);
      });
    }

    function pickResultText(result) {
      const lines = [];
      const added = function () { lines.push(tr('playlist.result_added', { count: String(result.added) })); };
      if (result.accepted === true) {
        if (result.added >= 1) added();
        else lines.push(tr('playlist.result_none'));
      } else {
        lines.push(tr(playlistReasonKey(result.reason)));
        if (result.added >= 1) added();
      }
      PICK_SKIP_KEYS.forEach(function (pair) {
        if (result[pair[0]] >= 1) lines.push(tr(pair[1], { count: String(result[pair[0]]) }));
      });
      return lines.join('\n');
    }

    function setLine(node, text) {
      setHidden(node, text === null);
      setText(node, text === null ? '' : text);
    }

    function focusInConfirm() {
      const active = doc.activeElement;
      return !!active && el.playlistConfirm.contains(active);
    }
    // ［開く］が押せて見えている時だけ戻す（押せない・隠れている時は、どこへも移さない）
    function focusOpenFile() {
      if (el.side.hidden || el.playlistFiles.hidden || el.playlistOpenFile.disabled) return false;
      el.playlistOpenFile.focus({ preventScroll: true });
      return true;
    }
    function closeConfirm() {
      const inside = focusInConfirm();
      confirming = false;
      core.playlistKeep();      // 親に聞かれて出した組なら、その聞かれ中も終える
      render();
      return inside && focusOpenFile();
    }

    // 一覧の名前・開く・保存・確かめの組
    function renderFiles(F, available, count, keys) {
      const name = available && typeof F.name === 'string' ? F.name : null;
      const label = name === null ? null : tr(F.dirty ? 'playlist.file_name_changed' : 'playlist.file_name', { name: name });
      setLine(el.playlistFile, label);
      if (label !== null) setAttr(el.playlistFile, 'title', label);
      setHidden(el.playlistFiles, !available);
      setHidden(el.playlistSaveAs, name === null);
      // 親が「保存していない」と断った時（askDiscard）は、画面の dirty と曲の数は古いだけかもしれないので見ない
      const asking = available && F.askDiscard === true;
      if (confirming && !(!el.side.hidden && available && F.dirty === true && F.canOpen === true && count > 0)) confirming = false;
      const show = asking ? !el.side.hidden && F.canOpen === true : confirming;
      const focusBack = !show && !el.playlistConfirm.hidden && focusInConfirm();   // 組が出ていた時だけ見る
      // 親に聞かれて組が出る時だけ、焦点を［やめる］へ。ほかの操作に移っていれば動かさない（［開く］を押せなくする前に見る）
      const active = doc.activeElement;
      const takeFocus = asking && show && el.playlistConfirm.hidden &&
        (!active || active === doc.body || active === el.playlistOpenFile);
      if (show) setText(el.playlistConfirmText, tr('playlist.confirm_text'));
      if (show && el.playlistConfirm.hidden) confirmKeys = keys;   // 出ている間に並びが替わっても、控えは替えない
      setHidden(el.playlistConfirm, !show);
      const canSave = available && F.canSave === true;
      el.playlistSave.disabled = !canSave;
      el.playlistSaveAs.disabled = !canSave;
      el.playlistOpenFile.disabled = confirming || asking || !(available && F.canOpen === true);
      if (focusBack) focusOpenFile();
      if (takeFocus) el.playlistConfirmCancel.focus({ preventScroll: true });
    }

    function renderPlaylist(v) {
      const pl = playlistState(v);
      const P = pl.list;
      const E = pl.edit;
      setHidden(el.side, P === null || !SIDE_SCREENS.includes(v.screen));
      const items = P !== null && Array.isArray(P.items) ? P.items : [];
      // 選んだ行の後始末: 列が使えない・使える列にその曲が無い時に消す（失敗・読み込み前の間は覚えたまま）
      if (P === null || (P.loaded === true && P.failed !== true && !items.some(function (it) { return it.key === selectedKey; }))) {
        selectedKey = null;
        selectedIndex = NOT_SHOWN_YET;
      }

      const order = items.map(function (it) { return it.key; }).join();
      if (order !== playlistOrder) {
        playlistOrder = order;
        const kept = new Set(items.map(function (it) { return it.key; }));
        Array.from(playlistRows.keys()).forEach(function (key) { if (!kept.has(key)) playlistRows.delete(key); });
        items.forEach(function (it) { if (!playlistRows.has(it.key)) playlistRows.set(it.key, playlistRow(it.key)); });
        const active = doc.activeElement;
        el.playlistList.replaceChildren.apply(el.playlistList, items.map(function (it) { return playlistRows.get(it.key).li; }));
        // 並べ直すと、行の中の焦点が外れるので戻す（一覧から消えた行なら、何もしない）
        if (active && active !== doc.activeElement && el.playlistList.contains(active)) active.focus({ preventScroll: true });
      }
      items.forEach(function (it) {
        const r = playlistRows.get(it.key);
        const selected = it.key === selectedKey ? 'true' : 'false';
        fillPlaylistRow(r, it);
        setAttr(r.li, 'data-current', it.current === true ? 'true' : 'false');
        setAttr(r.li, 'data-selected', selected);
        setAttr(r.pick, 'aria-pressed', selected);
        if (r.open.disabled !== (it.canOpen !== true)) r.open.disabled = it.canOpen !== true;
      });
      const index = items.findIndex(function (it) { return it.key === selectedKey; });
      if (index >= 0) {
        const row = playlistRows.get(selectedKey).li;
        if (selectedIndex !== NOT_SHOWN_YET && index !== selectedIndex && typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest' });
        selectedIndex = index;
      } else if (selectedKey !== null) selectedIndex = GONE;

      const canEdit = E !== null && E.canEdit === true && index >= 0;
      el.playlistUp.disabled = !canEdit || index === 0;
      el.playlistDown.disabled = !canEdit || index === items.length - 1;
      el.playlistRemove.disabled = !canEdit;
      el.playlistPick.disabled = !(E !== null && E.canPick === true);
      setHidden(el.playlistPicking, !(E !== null && E.picking === true));

      const F = P !== null && v.playlistFile ? v.playlistFile : null;
      const visible = P !== null && P.loaded === true && P.failed !== true && items.length > 0;
      renderFiles(F, F !== null && F.available === true, items.length, visible ? items.map(function (it) { return it.key; }) : null);

      let empty = null;
      if (P !== null) {
        if (P.failed === true) empty = tr('playlist.list_failed');
        else if (P.loaded !== true) empty = tr('playlist.loading');
        else if (P.count === 0) empty = tr('playlist.empty');
      }
      setLine(el.playlistEmpty, empty);

      // 断られた理由: 編集の知らせ（足すのが断られ、分離済みの曲の窓が開いている時は、窓の側に出す）> 一覧の保存・開く > 曲を開くのが断られた理由
      const note = E !== null && E.note ? E.note : null;
      const libraryOpen = !!v.library && v.library.open === true;
      let message = null;
      if (note !== null && !(note.op === 'add' && libraryOpen)) message = tr(playlistReasonKey(note.reason));
      else if (F !== null && F.note) message = tr(fileReasonKey(F.note.reason));
      else if (typeof v.playlistNote === 'string' && v.playlistNote !== '') message = tr(playlistReasonKey(v.playlistNote));
      setLine(el.playlistMessage, message);
      const result = E !== null && E.pickResult ? E.pickResult : null;
      const saved = F !== null && typeof F.saved === 'string' ? F.saved : null;
      let resultText = null;
      if (result !== null) resultText = pickResultText(result);
      else if (saved !== null) resultText = tr('playlist.saved', { name: saved });
      else if (F !== null && F.waiting === true) resultText = tr('playlist.file_waiting');
      setLine(el.playlistResult, resultText);
      setHidden(el.playlistDismiss, note === null && result === null && message === null && !(F !== null && F.note) && saved === null);
    }

    function moveSelected(delta) {
      if (selectedKey !== null) swallow(core.playlistMoveBy(selectedKey, delta));
    }

    function renderPosition() {
      const pos = core.getPosition();
      if (!seeking) {
        if (Number(el.seek.value) !== pos.seconds) el.seek.value = String(pos.seconds);
        setText(el.timePos, formatTime(pos.seconds));
      }
    }

    function tick() {
      rafId = null;
      if (destroyed || lastScreen !== 'main') return;
      renderPosition();
      rafId = raf(tick);
    }

    // 押した返事を待つ間だけ押せなくなるボタンの焦点。押せなくなるとブラウザが焦点を外し、また押せるようになっても戻さないので、続けて押せるようにここで戻す。
    // 戻すのは、キーボードで押した後、使う人がほかに何も触らずに待っていた時だけ（キーかポインターの入力が 1 つでも在れば忘れる）
    let waitingFocus = null;
    function forgetFocus() { waitingFocus = null; }
    function restoreFocus() {
      if (waitingFocus === null) return;
      const now = doc.activeElement;
      if (now && now !== doc.body && now !== waitingFocus) { forgetFocus(); return; }
      if (waitingFocus.disabled) return;
      if (now !== waitingFocus) waitingFocus.focus({ preventScroll: true });
      // 隠れていて受けられなかった時は、覚えたまま次の描画で試す
      if (doc.activeElement === waitingFocus) forgetFocus();
    }

    function render() {
      if (destroyed) return;
      const v = core.getView();
      const wanted = SECTION_OF[v.screen];
      SECTION_IDS.forEach(function (id) { setHidden(sections[id], id !== wanted); });
      const original = v.screen === 'main' && v.sourceKind === 'original';
      sections[SECTION_OF.main].setAttribute('data-mix', original ? 'off' : 'on');
      setHidden(el.mainOriginalBadge, !original);
      setHidden(el.tracksNote, !original);
      setHidden(el.btnSplitNow, !original);
      el.btnSplitNow.disabled = !original || !v.canBackToSelect;
      // つまみの押せる・押せないは、どの画面でも芯の canMix から書く（メイン画面を出た後に、前の曲の押せない見え方を残さない）
      PARTS.forEach(function (p) { gains[p].input.disabled = !v.canMix; });

      const reason = v.playOriginalNote;
      setHidden(el.selectOriginalNote, reason === null);
      let note = '';
      if (reason === 'busy') note = tr('page.play_original_busy');
      else if (['not_audio', 'decode_failed', 'invalid'].includes(reason)) note = tr('page.play_original_unreadable');
      else if (reason !== null) note = tr('page.play_original_failed');
      setText(el.selectOriginalNote, note);
      setHidden(el.notice, !v.notice);
      setText(el.notice, v.notice || '');
      lastScreen = v.screen;
      // 起動画面（connecting）の文は index.html が持つ（最初の描画から見えるように）。ここでは書き換えない
      if (v.screen === 'offline' || v.screen === 'fatal') setText(el.messageText, v.message || '');
      else if (v.screen === 'wait') renderWait(v);
      else if (v.screen === 'select') renderSelect(v);
      else if (v.screen === 'main') renderMain(v);
      renderExport(v);
      renderSettings(v);
      renderPlaylist(v);
      renderLibrary(v, playlistState(v));
      // 重ねた窓が開いている間は、後ろの全部（柱を含む）を操作できなくする（Tab キーで、見えにくい所の曲を動かせてしまうため）
      const covered = !el.libraryDialog.hidden || !el.exportDialog.hidden || !el.settingsDialog.hidden;
      if (el.appBody.inert !== covered) el.appBody.inert = covered;
      restoreFocus();
      if (v.screen === 'main') {
        renderPosition();
        if (rafId === null) rafId = raf(tick);
      } else if (rafId !== null) { caf(rafId); rafId = null; }
    }

    // ---- ボタン・スライダー → 芯の入口 ----
    const offs = [];
    function on(node, type, fn) { node.addEventListener(type, fn); offs.push(function () { node.removeEventListener(type, fn); }); }
    function swallow(p) { if (p && typeof p.catch === 'function') p.catch(function () { /* 失敗は芯が view に出す */ }); }

    // 続けて押すボタン（返事を待つ間だけ押せなくなる物）。キーボードで押した時（detail が 0）は、待った後に焦点を戻す
    function onRepeatable(node, press) {
      on(node, 'click', function (e) {
        waitingFocus = !(e && e.detail > 0) && doc.activeElement === node ? node : null;
        press();
      });
      // Enter を押したままだと、焦点が戻った所で次の 1 回まで効いてしまう
      on(node, 'keydown', function (e) { if (e.repeat && e.key === 'Enter') e.preventDefault(); });
    }
    // ---- Esc は、いちばん手前に出ている物のキャンセル系のボタンを 1 回押したのと同じ ----
    // 変換の途中の Esc は、変換の取り消しに任せる
    function isEscape(e) { return !!e && e.key === 'Escape' && !e.isComposing && e.keyCode !== IME_KEY_CODE; }
    // 手前の物から順に並べる: [重ねて出る物, キャンセル系のボタン（見えている最初の 1 つを使う）]
    const ESCAPE_TARGETS = [
      [el.libraryDialog, [el.libraryConfirmCancel, el.libraryClose]],
      [el.exportDialog, [el.exportCancel, el.exportClose]],
      [el.settingsDialog, [el.settingsClose]],
      [el.playlistConfirm, [el.playlistConfirmCancel]],
    ];
    // ボタン自身が隠れていなくても、段や柱ごと隠れていれば押せないので、親もたどる
    function shown(node) {
      for (let n = node; n; n = n.parentElement) if (n.hidden) return false;
      return true;
    }
    function pressCancel(e) {
      // defaultPrevented は、検索欄が字を消すのに使った Esc。同じ 1 回で窓まで閉じない
      if (!isEscape(e) || e.repeat || e.defaultPrevented) return;
      const top = ESCAPE_TARGETS.find(function (t) { return shown(t[0]); });
      if (!top) return;
      const button = top[1].find(shown);
      // 手前の物が押せない時は、下の物へ効かせない
      if (!button || button.disabled) return;
      e.preventDefault();
      // マウスで押した時と焦点の戻り方を揃える
      button.focus({ preventScroll: true });
      button.click();
    }
    if (typeof doc.addEventListener === 'function') {
      on(doc, 'keydown', function (e) { if (!e.repeat) forgetFocus(); });
      on(doc, 'keydown', pressCancel);
      on(doc, 'pointerdown', forgetFocus);
    }

    on(el.btnPick, 'click', function () { swallow(core.pickSong()); });
    on(el.btnOpenOther, 'click', function () { swallow(core.pickSong()); });
    on(el.btnStart, 'click', function () { swallow(core.startSeparation()); });
    on(el.btnPlayOriginal, 'click', function () { swallow(core.playOriginal()); });
    on(el.btnSplitNow, 'click', function () { swallow(core.backToSelect()); });
    on(el.btnCancel, 'click', function () { swallow(core.cancelSeparation()); });
    on(el.btnPlay, 'click', function () { core.togglePlay(); });
    // 書き出し。断られた理由・理由の無い失敗は、芯が窓と頼みに結び付けて持つ（view.exportNote）。ここは押された事を渡すだけ
    on(el.btnExport, 'click', function () { core.openExport(); });
    on(el.exportClose, 'click', function () { core.closeExport(); });
    // 設定の窓。閉じたら、押した歯車へ焦点を戻す（後ろが操作できるようになった後で）
    let settingsOpener = null;
    [el.btnSettingsSelect, el.btnSettingsMain].forEach(function (gear) {
      on(gear, 'click', function () {
        if (!core.openSettings()) return;
        settingsOpener = gear;
        if (typeof el.settingsClose.focus === 'function') el.settingsClose.focus();
      });
    });
    on(el.settingsClose, 'click', function () {
      if (core.closeSettings() && settingsOpener && typeof settingsOpener.focus === 'function') settingsOpener.focus({ preventScroll: true });
    });
    onRepeatable(el.settingsMusicChange, function () { swallow(core.settingsPick('music_dir')); });
    onRepeatable(el.settingsExportChange, function () { swallow(core.settingsPick('export_dir')); });
    // 分離済みの曲の窓。押された事を芯へ渡すだけ（芯の口は LIBRARY_CORE_API の名前。行のボタンは行を作る所で結ぶ）
    on(el.btnLibrarySelect, 'click', function () { callCore(LIBRARY_CORE_API.open); });
    on(el.btnLibraryMain, 'click', function () { callCore(LIBRARY_CORE_API.open); });
    on(el.libraryClose, 'click', function () { callCore(LIBRARY_CORE_API.close); });
    on(el.librarySearch, 'input', function () { callCore(LIBRARY_CORE_API.search, el.librarySearch.value); });
    // Esc は、字が在れば消すだけ
    on(el.librarySearch, 'keydown', function (e) {
      if (!isEscape(e) || el.librarySearch.value === '') return;
      if (e.preventDefault) e.preventDefault();
      if (e.repeat) return;   // 押したままでは消さない（preventDefault は、検索欄が自分で字を消すのも止める）
      el.librarySearch.value = '';
      callCore(LIBRARY_CORE_API.search, '');
    });
    on(el.libraryConfirmDelete, 'click', function () { callCore(LIBRARY_CORE_API.confirmDelete); });
    on(el.libraryConfirmCancel, 'click', function () { callCore(LIBRARY_CORE_API.cancelDelete); });
    // 左の柱の曲の一覧。行のボタンは行を作る所で結ぶ
    // 1 回目が曲名の外なら、前に押した曲を忘れる（間に一覧がずれて、2 回目だけが曲名に当たった時に、開かないため）
    on(el.side, 'click', function (e) { if (e !== nameClick && !(e && e.detail >= 2)) lastPressedKey = null; });
    onRepeatable(el.playlistUp, function () { moveSelected(-1); });
    onRepeatable(el.playlistDown, function () { moveSelected(1); });
    onRepeatable(el.playlistRemove, function () { if (selectedKey !== null) swallow(core.playlistRemove(selectedKey)); });
    on(el.playlistPick, 'click', function () { swallow(core.playlistPick()); });
    on(el.playlistDismiss, 'click', function () { swallow(core.playlistDismiss()); });
    onRepeatable(el.playlistSave, function () { swallow(core.playlistSaveFile(false)); });
    onRepeatable(el.playlistSaveAs, function () { swallow(core.playlistSaveFile(true)); });
    onRepeatable(el.playlistOpenFile, function () {
      const v = core.getView();
      const F = v.playlistFile;
      // 保存していない曲が在れば、置き換える前に 1 回だけ確かめる
      if (F && F.dirty === true && v.playlist && v.playlist.items.length > 0) {
        forgetFocus();
        confirming = true;
        render();
        if (confirming) el.playlistConfirmCancel.focus();
      } else swallow(core.playlistOpenFile());
    });
    on(el.playlistConfirmOpen, 'click', function (e) {
      const keys = confirmKeys;     // closeConfirm の描き直しより前に読む
      // キーボードで押した時は、頼みの間だけ押せなくなる［開く］へ、後で焦点を戻す
      if (closeConfirm() && !(e && e.detail > 0)) waitingFocus = el.playlistOpenFile;
      swallow(keys === null ? core.playlistOpenFile() : core.playlistOpenFile(keys));
    });
    on(el.playlistConfirmCancel, 'click', function () { closeConfirm(); });
    // 確かめの組は、押したままのキーでは押さない（［開く］を押した Enter が続いて、出た組がすぐ消えないように）
    [el.playlistConfirmOpen, el.playlistConfirmCancel].forEach(function (node) {
      on(node, 'keydown', function (e) { if (e.repeat && (e.key === 'Enter' || e.key === ' ')) e.preventDefault(); });
    });
    on(el.exportSection, 'click', function () { core.setExportSection(core.getView().exportSection !== true); });
    on(el.exportPick, 'click', function () { swallow(core.exportPick()); });
    on(el.exportStart, 'click', function () { swallow(core.exportStart()); });
    on(el.exportCancel, 'click', function () { swallow(core.exportCancel()); });
    on(el.exportReveal, 'click', function () { swallow(core.exportReveal()); });
    SC.EXPORT_FORMATS.forEach(function (f) {
      on(exportFormatButtons[f], 'click', function () { core.setExportFormat(f); });
    });
    PARTS.forEach(function (p) {
      on(gains[p].input, 'input', function () {
        const inp = gains[p].input;
        core.setGain(p, Number(inp.value) / Number(inp.max));
      });
      on(gains[p].mute, 'click', function () { core.toggleMute(p); });
    });
    on(master.input, 'input', function () { core.setMasterGain(Number(master.input.value) / PERCENT); });
    on(speed.input, 'input', function () { core.setSpeed(Number(speed.input.value) / PERCENT); });
    on(speed.reset, 'click', function () { core.setSpeed(SC.SPEED.unity); });
    // 区間と繰り返し（P2-4 A4）。押せない時の守りは芯（canMark* ・ canSectionClear）と disabled
    on(span.markA, 'click', function () { core.markA(); });
    on(span.markB, 'click', function () { core.markB(); });
    on(span.clear, 'click', function () { core.clearSection(); });
    on(rep.toggle, 'click', function () { core.cycleRepeat(); });
    onRepeatable(el.btnPrev, function () { swallow(core.playlistPrev()); });
    onRepeatable(el.btnNext, function () { swallow(core.playlistNext()); });
    on(el.seek, 'input', function () { seeking = true; setText(el.timePos, formatTime(Number(el.seek.value))); });
    on(el.seek, 'change', function () { seeking = false; core.seekSeconds(Number(el.seek.value)); });
    // ドロップを受ける場所: 見た目だけ。フルパスを受けて選曲へ渡すのは窓の側（M3-B4）
    on(el.dropZone, 'dragenter', function (e) { if (e && e.preventDefault) e.preventDefault(); el.dropZone.setAttribute('data-over', 'true'); });
    on(el.dropZone, 'dragover', function (e) { if (e && e.preventDefault) e.preventDefault(); el.dropZone.setAttribute('data-over', 'true'); });
    on(el.dropZone, 'dragleave', function () { el.dropZone.setAttribute('data-over', 'false'); });
    on(el.dropZone, 'drop', function (e) { if (e && e.preventDefault) e.preventDefault(); el.dropZone.setAttribute('data-over', 'false'); });

    const unsub = core.subscribe(function () { render(); });
    render();

    function destroy() {
      destroyed = true;
      unsub();
      if (rafId !== null) { caf(rafId); rafId = null; }
      offs.forEach(function (f) { f(); });
    }
    return { render: render, destroy: destroy };
  }

  function boot(root) {
    if (!root.document || !root.StemCore) return null;
    // 辞書の不備（埋め込みが無い・壊れている・鍵が無い）を知らせる出来事は、画面の道具（console）へ出すだけ。親への問い合わせは増やさず、
    // その出来事は app_events.jsonl に入らない（入るのは、親の Python が気付いた分）。ただし、文の所に出た鍵の名前は、画面に出た文を
    // 写す既存の記録（load_report の message など）に入る事がある。辞書は埋め込みを 1 回読み、同じ中身を芯と画面へ渡す
    const warn = function () { if (root.console && typeof root.console.warn === 'function') root.console.warn.apply(root.console, arguments); };
    const texts = readCatalog(root.document, warn);
    const core = root.StemCore.create({ base: baseFromPathname(root.location.pathname), texts: texts, onWarn: warn });
    const ui = createUi({
      document: root.document, core: core, StemCore: root.StemCore, texts: texts, onWarn: warn,
      raf: root.requestAnimationFrame.bind(root), caf: root.cancelAnimationFrame.bind(root),
    });
    core.run();
    // 窓を閉じる時の「ついでの 1 回」（S5。効くとは約束しない。保存の本体は値を替えた時・一時停止・間隔ごとの保存）。送る所は芯が持つ
    if (typeof root.addEventListener === 'function') root.addEventListener('pagehide', function () { core.flushMemory(); });
    return { core: core, ui: ui };
  }

  return { createUi: createUi, boot: boot, readCatalog: readCatalog, baseFromPathname: baseFromPathname, formatTime: formatTime, formatTimeFine: formatTimeFine,
           SECTION_OF: SECTION_OF, IDS: IDS, gainId: gainId, gainLabelId: gainLabelId,
           muteId: muteId, MASTER_IDS: MASTER_IDS, SPEED_IDS: SPEED_IDS, SPAN_IDS: SPAN_IDS, REPEAT_IDS: REPEAT_IDS, exportMixId: exportMixId, exportFormatId: exportFormatId,
           EXPORT_REASON_KEYS: EXPORT_REASON_KEYS, EXPORT_REASON_UNKNOWN: EXPORT_REASON_UNKNOWN,
           LIBRARY_REASON_KEYS: LIBRARY_REASON_KEYS, LIBRARY_REASON_UNKNOWN: LIBRARY_REASON_UNKNOWN, LIBRARY_CORE_API: LIBRARY_CORE_API };
});
