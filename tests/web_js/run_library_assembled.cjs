// 「分離済みの曲」の窓（P2-6a 段 4b）の「組んだ通し」の台本。pytest（tests/test_library_assembled.py）から、node_guard の入口で起こす。
// 本物: ui_core.js（STEMPLAYER_CORE_PATH で差し替え可）・ui.js（STEMPLAYER_UI_PATH で差し替え可）・index.html（配信口が辞書を入れた物）・
//       node の本物の fetch（親へ 127.0.0.1 の本物の HTTP）・本物の時計。ui.js が getView().library から描いた行を、この台本が読んで押す。
// 模型: 模型の DOM（ui_support.cjs の parseHtml・FakeEl・FakeRaf）・音の部品（FakeMixer）・読み込み（置いた WAV の frames・sampleRate を返すだけ）。窓も音も出さない。
// 親との同期は、ファイル: 段ごとに out/snap_<段>.json を書き、gate が真なら out/go_<段> が置かれるまで待つ。out/abort が置かれたら終わる。
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const U = require('./ui_support.cjs');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs } = U;
const { Core, FakeMixer } = cs;

const sc = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const calls = [];          // 部品が受けた呼び出し
const warns = [];
const reqs = [];           // api/library_open・api/library_delete の { route, req, status, res }（返事が届いた順）
let curStep = 'start';

const out = (name) => path.join(sc.out, name);
function write(name, obj) {
  const tmp = out(name + '.tmp');
  fs.writeFileSync(tmp, JSON.stringify(obj));
  fs.renameSync(tmp, out(name));
}
let core = null;
let ui = null;
function bye(code) { try { if (ui) ui.destroy(); if (core) core.dispose(); } catch (e) { /* 終わるだけ */ } process.exit(code); }
const aborted = () => fs.existsSync(out('abort'));
async function until(pred, what) {
  const t0 = Date.now();
  for (;;) {
    if (pred()) return;
    if (aborted()) bye(4);
    if (Date.now() - t0 > sc.waitLimitSec * 1000) {
      write('snap_' + curStep + '.json', { error: 'timeout: ' + what, warns, reqs, calls, view: viewInfo() });
      bye(2);
    }
    await sleep(sc.pollMs);
  }
}

async function loggedFetch(url, init) {
  const res = await globalThis.fetch(url, init);
  const rel = url.startsWith(sc.base) ? url.slice(sc.base.length) : url;
  if (rel === 'api/library_open' || rel === 'api/library_delete') {
    res.clone().text().then((t) => {
      let body = null;
      try { body = JSON.parse(t); } catch (e) { /* 形が悪い返事は null のまま */ }
      reqs.push({ route: rel, req: init && init.body ? JSON.parse(init.body) : null, status: res.status, res: body });
    });
  }
  return res;
}

const loader = { loadStems() { return Promise.resolve({ buffer: {}, frames: sc.frames, sampleRate: sc.rate, meta: {} }); } };
function createMixer(rate, mopts) {
  const m = new FakeMixer(rate, mopts, []);
  const origC = m._c.bind(m);
  m._c = (n, ...a) => { origC(n, ...a); calls.push([n, ...a]); };
  m.seek = (f) => { m._c('seek', f); m.pos = f / m.rate; m._emit('seek'); };
  m.positionFrames = () => Math.round(m.pos * m.rate);
  return m;
}

const els = parseHtml(HTML);
const doc = { getElementById: (id) => els[id] || null, createElement: (tag) => new FakeEl('', tag, {}) };
const raf = new FakeRaf();
core = Core.create({
  base: sc.base, loader, createMixer, config: sc.config, texts: CATALOG, fetchFn: loggedFetch,
  onWarn: (...a) => warns.push(a.map((x) => (x && x.message) || String(x))),
});
ui = Ui.createUi({ document: doc, core, StemCore: Core, raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });

// ---- 画面（ui.js が描いた要素）を読む道具 ----
const rowEls = () => els['library-list'].children;
const part = (li, cls) => li.descendants().filter((n) => n.className.split(' ').includes(cls));
function rowInfo(li) {
  const one = (cls) => { const p = part(li, cls); return p.length === 1 ? p[0] : null; };
  const open = one('library-open');
  const del = one('library-delete');
  const note = one('library-row-note');
  const name = one('library-name');
  return {
    id: li.getAttribute('data-id'), name: name ? name.textContent : null,
    openDisabled: open ? open.disabled : null, deleteDisabled: del ? del.disabled : null,
    note: note ? note.textContent : null, badges: part(li, 'library-badge').map((b) => b.getAttribute('data-kind')),
  };
}
const rowById = (id) => rowEls().filter((li) => li.getAttribute('data-id') === id)[0];
function viewInfo() {
  const v = core.getView();
  const l = v.library;
  return {
    screen: v.screen, job: v.job, name: v.name, state: v.state, transport: v.transport, canPlay: v.canPlay, canLibraryOpen: v.canLibraryOpen,
    library: l && l.open ? { open: true, loading: l.loading, busy: l.busy, note: l.note, count: l.count, ids: l.items.map((i) => i.id),
                              confirm: l.confirm ? { id: l.confirm.id, canConfirm: l.confirm.canConfirm } : null } : { open: false },
  };
}
function screenInfo() {
  return {
    dialogHidden: els['library-dialog'].hidden, listStageHidden: els['library-list-stage'].hidden, confirmStageHidden: els['library-confirm-stage'].hidden,
    confirmText: els['library-confirm-text'].textContent, message: els['library-message'].hidden ? null : els['library-message'].textContent,
    rows: rowEls().map(rowInfo), visibleScreens: Object.keys(els).filter((id) => id.startsWith('screen-') && !els[id].hidden),
  };
}
// 窓が開き、一覧が来て、ui.js が全部の行を描き終えた
const listReady = (n) => { const l = core.getView().library; return l.open && !l.loading && l.items.length >= n && rowEls().length === l.items.length; };

const STEPS = {
  async s1_list() {
    await until(() => core.getView().canLibraryOpen && !els['btn-library-select'].disabled, '親の最初の状態が来ず、窓を開くボタンが押せない');
    const ret = els['btn-library-select'].click();      // 画面のボタンを押す（芯の口を直に呼ばない）
    await until(() => listReady(sc.minRows), '窓が開いて ' + sc.minRows + ' 行以上が描かれない');
    return { ret };
  },
  async s2_open() {
    const li = rowById(sc.ids.a);
    const ok = part(li, 'library-open')[0].click();
    await until(() => { const v = core.getView(); return v.screen === 'main' && v.job !== null && v.canPlay; }, '曲が開かない（メイン画面にならない）');
    return { clicked: ok };
  },
  async s3_reopen() {
    await until(() => !els['btn-library-main'].disabled, '窓を開くボタン（メイン画面）が押せない');
    const ret = els['btn-library-main'].click();
    await until(() => listReady(sc.minRows), '開き直した窓に行が描かれない');
    return { ret };
  },
  async s4_ask() {
    const direct = await core.libraryConfirmDelete();               // 確かめの段を通らずに［消す］を送ろうとする
    const curClick = part(rowById(sc.ids.a), 'library-delete')[0].click();   // 開いている曲の［消す］
    await sleep(sc.quietMs);
    const askClick = part(rowById(sc.ids.b), 'library-delete')[0].click();   // 別の曲の［消す］は、確かめの段へ進むだけ
    await sleep(sc.quietMs);       // 確かめの段が出たか・消す頼みが出ていないか、は親の側が snap で見る（待ちで決めない）
    return { direct, curClick, askClick };
  },
  async s5_cancel() {
    const ok = els['library-confirm-cancel'].click();
    await sleep(sc.quietMs);
    return { clicked: ok };
  },
  async s6_delete() {
    const asked = part(rowById(sc.ids.b), 'library-delete')[0].click();
    await sleep(sc.quietMs);
    const ok = els['library-confirm-delete'].click();
    // 消す頼みの返事が届いて、窓が落ち着くまで。返事が「断り」なら行は残るので、その場合は行の消えるのを待たない
    const replied = () => reqs.some((r) => r.route === 'api/library_delete');
    await until(() => { const l = core.getView().library; return replied() && l.open && !l.busy && els['library-confirm-stage'].hidden; }, '消す頼みの返事・窓の落ち着きが来ない');
    const accepted = reqs.some((r) => r.route === 'api/library_delete' && r.res && r.res.accepted === true);
    if (accepted) await until(() => !rowById(sc.ids.b), '消した行が一覧から消えない');
    await sleep(sc.quietMs);
    return { asked, clicked: ok };
  },
};

async function main() {
  core.run();
  for (const step of sc.steps) {
    curStep = step.name;
    const callStart = calls.length;
    const extra = await STEPS[step.name]();
    write('snap_' + step.name + '.json', {
      step: step.name, extra, view: viewInfo(), screen: screenInfo(), calls: calls.slice(callStart), allCalls: calls.slice(),
      reqs: reqs.slice(), warns: warns.slice(),
    });
    if (step.gate) await until(() => fs.existsSync(out('go_' + step.name)), 'go_' + step.name + ' が来ない');
  }
  ui.destroy();
  core.dispose();
  write('done', { ok: true });
  process.exit(0);
}

setTimeout(() => { write('deadline', { step: curStep }); process.exit(3); }, sc.deadlineSec * 1000);
main().catch((e) => { try { write('snap_' + curStep + '.json', { error: 'crash: ' + (e && e.stack || e) }); } catch (x) { /* 無視 */ } process.exit(5); });
