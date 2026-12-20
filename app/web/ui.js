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
    waitTitle: 'wait-title', waitText: 'wait-text', waitPercent: 'wait-percent', waitBar: 'wait-bar', waitBarFill: 'wait-bar-fill',
    waitElapsed: 'wait-elapsed', waitRemaining: 'wait-remaining', btnCancel: 'btn-cancel',
    mainTitle: 'main-title', mainError: 'main-error', btnOpenOther: 'btn-open-other', btnPlay: 'btn-play', seek: 'seek', timePos: 'time-pos', timeDur: 'time-dur',
    // 書き出し（P2-2）: メイン画面のボタンと鍵の印・窓の部品（窓の部品は index.html に固定で置いてある。ここは字と hidden だけを書き換える）
    btnExport: 'btn-export', exportLock: 'export-lock', exportDialog: 'export-dialog', exportSong: 'export-song', exportMixMaster: 'export-mix-master',
    exportDest: 'export-dest', exportPick: 'export-pick', exportMessage: 'export-message', exportProgress: 'export-progress',
    exportBar: 'export-bar', exportBarFill: 'export-bar-fill', exportPercent: 'export-percent', exportResult: 'export-result',
    exportResultText: 'export-result-text', exportResultPath: 'export-result-path', exportResultClipped: 'export-result-clipped',
    exportStart: 'export-start', exportCancel: 'export-cancel', exportClose: 'export-close', exportReveal: 'export-reveal',
    // 選ぶ画面の「動いています」の印（曲を選ぶ・分離を始める頼みの返事を待つ間だけ出る）
    selectBusy: 'select-busy',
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
  const gainId = function (part) { return 'gain-' + part; };
  const muteId = function (part) { return 'mute-' + part; };
  const gainLabelId = function (part) { return 'gain-label-' + part; };
  const MASTER_IDS = Object.freeze({ input: 'gain-master', label: 'gain-label-master' });

  // 秒を「m:ss」に（60 は時間の単位。真の定数）
  function formatTime(sec) {
    const s = Math.max(0, Math.floor(Number.isFinite(sec) ? sec : 0));
    const ss = String(s % 60);
    return Math.floor(s / 60) + ':' + (ss.length < 2 ? '0' + ss : ss);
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
        gains[p].mute.disabled = !v.canPlay;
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
    }

    // 書き出しの窓。値は getView() のものだけ（押せるかは芯の can*）。理由の文の持ち主は芯（頼みと窓に結び付け、状態が変わったら消す。
    // v.exportNote は理由の名前）。ここは名前から辞書の文を引くだけ。押せない時の理由の文は、いまの芯の値から毎回導く
    // （古い文が残らない）: 口が閉じている・形式の食い違い・別の曲の回が走っている・保存する場所が未選択
    function renderExport(v) {
      setHidden(el.exportLock, !v.exportLocked);
      el.btnExport.disabled = !v.canExportOpen;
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

    function render() {
      if (destroyed) return;
      const v = core.getView();
      const wanted = SECTION_OF[v.screen];
      SECTION_IDS.forEach(function (id) { setHidden(sections[id], id !== wanted); });
      setHidden(el.notice, !v.notice);
      setText(el.notice, v.notice || '');
      lastScreen = v.screen;
      // 起動画面（connecting）の文は index.html が持つ（最初の描画から見えるように）。ここでは書き換えない
      if (v.screen === 'offline' || v.screen === 'fatal') setText(el.messageText, v.message || '');
      else if (v.screen === 'wait') renderWait(v);
      else if (v.screen === 'select') renderSelect(v);
      else if (v.screen === 'main') renderMain(v);
      renderExport(v);
      if (v.screen === 'main') {
        renderPosition();
        if (rafId === null) rafId = raf(tick);
      } else if (rafId !== null) { caf(rafId); rafId = null; }
    }

    // ---- ボタン・スライダー → 芯の入口 ----
    const offs = [];
    function on(node, type, fn) { node.addEventListener(type, fn); offs.push(function () { node.removeEventListener(type, fn); }); }
    function swallow(p) { if (p && typeof p.catch === 'function') p.catch(function () { /* 失敗は芯が view に出す */ }); }

    on(el.btnPick, 'click', function () { swallow(core.pickSong()); });
    on(el.btnOpenOther, 'click', function () { swallow(core.pickSong()); });
    on(el.btnStart, 'click', function () { swallow(core.startSeparation()); });
    on(el.btnCancel, 'click', function () { swallow(core.cancelSeparation()); });
    on(el.btnPlay, 'click', function () { core.togglePlay(); });
    // 書き出し。断られた理由・理由の無い失敗は、芯が窓と頼みに結び付けて持つ（view.exportNote）。ここは押された事を渡すだけ
    on(el.btnExport, 'click', function () { core.openExport(); });
    on(el.exportClose, 'click', function () { core.closeExport(); });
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
    return { core: core, ui: ui };
  }

  return { createUi: createUi, boot: boot, readCatalog: readCatalog, baseFromPathname: baseFromPathname, formatTime: formatTime,
           SECTION_OF: SECTION_OF, IDS: IDS, gainId: gainId, gainLabelId: gainLabelId,
           muteId: muteId, MASTER_IDS: MASTER_IDS, exportMixId: exportMixId, exportFormatId: exportFormatId,
           EXPORT_REASON_KEYS: EXPORT_REASON_KEYS, EXPORT_REASON_UNKNOWN: EXPORT_REASON_UNKNOWN };
});
