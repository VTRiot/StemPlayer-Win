// 「分離済みの曲」の窓の、見える物の窓なしの試験（P2-6a-4a）。画面の側（ui.js・index.html）だけを見る。
// 芯は、本物の芯の getView() に library と canLibraryOpen を足した物を返す模型（操作の口は、呼ばれた名前と引数を記録するだけ）。
// 次の段（6a-4b）が、この「見せる物」の形と口の名前（Ui.LIBRARY_CORE_API）で、本物の芯を作る。
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, bootUi, cs } = require('./ui_support.cjs');

const T = (key) => { assert.ok(typeof CATALOG[key] === 'string' && CATALOG[key].length > 0, '辞書に ' + key + ' が無い'); return CATALOG[key]; };
const fill = (key, vals) => T(key).replace(/\{(\w+)\}/g, (m, k) => { assert.ok(k in vals, key + ' の差し込み ' + k); return vals[k]; });

test('F6 main controls have short labels and the long accessible names', () => {
  const labels = { '分離済みの曲': ['分離済み', '開く'], 'Separated songs': ['Separated', 'Open'] };
  const longLibrary = T('library.open');
  const [shortLibrary, shortOpen] = labels[longLibrary];
  const els = parseHtml(HTML);
  for (const [id, short, long] of [
    ['btn-library-main', shortLibrary, longLibrary],
    ['btn-open-other', shortOpen, T('page.open_other')],
  ]) {
    const text = new RegExp('<button id="' + id + '"[^>]*>([^<]*)</button>').exec(HTML);
    assert.equal(text?.[1], short, id);
    assert.equal(els[id].getAttribute('title'), long, id);
    assert.equal(els[id].getAttribute('aria-label'), long, id);
  }
});

test('F6 Open on the main screen still invokes Select Song', async t => {
  const h = await bootUi();
  t.after(() => { h.ui.destroy(); h.core.dispose(); });
  await h.goMain(1);
  assert.equal(h.els['btn-open-other'].click(), true);
  await h.settle();
  assert.equal(h.posts('api/pick').length, 1);
  await h.replyPost('api/pick');
});

const ID_A = 'a'.repeat(64);
const ID_B = 'b'.repeat(64);
const ID_C = 'c'.repeat(64);
const item = (o) => Object.assign({ id: ID_A, key: 'f'.repeat(64), title: 'Song A', seconds: 225, bytes: 310e6, valid: true, stale: false, current: false,
                                    canOpen: true, canDelete: true, deleteBlock: null }, o || {});
const lib = (o) => Object.assign({ open: true, loading: false, failed: false, count: 0, totalBytes: 0, warn: false, warnBytes: 6e9, canClose: true,
                                   busy: false, note: null, confirm: null, items: [] }, o || {});

// 本物の芯（選ぶ画面まで進めた物）の getView() に library・canLibraryOpen を足す
async function bootLib(toMain) {
  const h = await cs.boot({ texts: CATALOG });
  const els = parseHtml(HTML);
  const doc = { getElementById: (id) => els[id] || null, createElement: (tag) => new FakeEl('', tag, {}) };
  const extra = { canLibraryOpen: true, library: null };
  const calls = [];
  const core = { getView: () => Object.assign({}, h.core.getView(), extra), getPosition: () => h.core.getPosition(), subscribe: (fn) => h.core.subscribe(fn) };
  Object.values(Ui.LIBRARY_CORE_API).forEach((n) => { core[n] = (arg) => { calls.push([n, arg]); }; });
  const raf = new FakeRaf();
  const ui = Ui.createUi({ document: doc, core, StemCore: cs.Core, raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  if (toMain) await h.goMain(5); else await h.poll(cs.st('A', { select_id: 0, name: null }));
  ui.render();
  const x = {
    h, els, calls, extra, ui,
    set(o) { Object.assign(extra, o); ui.render(); },
    setLib(o) { extra.library = lib(o); ui.render(); },
    rows: () => els['library-list'].children,
    visible: () => Object.keys(els).filter((id) => id.startsWith('screen-') && !els[id].hidden),
    stop() { ui.destroy(); h.core.dispose(); },
  };
  return x;
}
const part = (li, cls) => li.descendants().filter((n) => n.className.split(' ').includes(cls));
const one = (li, cls) => { const p = part(li, cls); assert.equal(p.length, 1, cls + ' が ' + p.length + ' 個'); return p[0]; };

test('L-U1 骨組み: 5 つの section は screens の中・柱は空で隠れた aside・section は 5 つのまま・窓は最初は閉じている', () => {
  const ids = Array.from(HTML.matchAll(/\sid="([^"]+)"/g)).map((m) => m[1]);
  assert.equal(new Set(ids).size, ids.length, 'id が重なっている');
  Object.values(Ui.IDS).forEach((i) => assert.ok(ids.includes(i), i));
  const body = /<div id="app-body"[^>]*>([\s\S]*?)<!-- 書き出しの窓/.exec(HTML);
  assert.ok(body, 'app-body が無い');
  const side = /<aside id="side"([^>]*)>[\s\S]*?<\/aside>/.exec(body[1]);   // 中身は P2-6b 段 4a で入った
  assert.ok(side && /\shidden(\s|$)/.test(side[1]), '柱は、はじめは隠れている');
  const screens = /<div id="screens"[^>]*>([\s\S]*)<\/div>\s*<\/div>\s*$/.exec(body[1]);
  assert.ok(screens, 'screens が無い');
  const secs = Array.from(screens[1].matchAll(/<section id="([^"]+)"/g)).map((m) => m[1]);
  assert.deepEqual(secs, ['screen-connecting', 'screen-message', 'screen-select', 'screen-wait', 'screen-main']);
  assert.ok(!/<section/.test(body[1].slice(0, body[1].indexOf('<div id="screens"'))), '柱は section にしない');
  assert.ok(HTML.indexOf('id="notice"') < HTML.indexOf('id="app-body"'), '帯は app-body の前');
  assert.ok(!Object.values(Ui.SECTION_OF).includes('side') && !Object.values(Ui.SECTION_OF).includes('app-body'));
  const dlg = /<div id="library-dialog"([^>]*)>/.exec(HTML);
  assert.ok(dlg && /\shidden(\s|$)/.test(dlg[1]) && /role="dialog"/.test(dlg[1]), '窓は最初は隠れていて、role=dialog');
  assert.ok(HTML.indexOf('id="library-dialog"') > HTML.indexOf('id="screens"'), '窓は app-body の外');
  // 開くボタンは、選ぶ画面とメイン画面の両方に（どちらも最初は押せない）
  const selectSec = /<section id="screen-select"[\s\S]*?<\/section>/.exec(HTML)[0];
  const mainSec = /<section id="screen-main"[\s\S]*?<\/section>/.exec(HTML)[0];
  assert.ok(/<button id="btn-library-select"[^>]*\sdisabled[^>]*data-icon="library"/.test(selectSec), '選ぶ画面');
  assert.ok(/<button id="btn-library-main"[^>]*\sdisabled[^>]*data-icon="library"/.test(mainSec), 'メイン画面');
  const cut = selectSec.indexOf('分離済みの曲の窓を開く（選ぶ画面）');
  assert.ok(cut > 0 && selectSec.indexOf('id="select-busy"') < cut, '開くボタンの注釈は、ドロップの箱の後');
  assert.ok(selectSec.indexOf('id="btn-library-select"') > cut, 'ドロップの箱の外（箱は曲のファイルを落とす所）');
});

test('L-U2 理由の名前の表: 開く・消すの全部の名前が辞書に在り、知らない名前・名前の無い時は「分からない」の文', async () => {
  assert.deepEqual(Object.keys(Ui.LIBRARY_REASON_KEYS).sort(), ['bad_id', 'bad_key', 'bad_request', 'busy', 'in_use', 'invalid', 'key_mismatch',
    'link_failed', 'not_found', 'not_plain', 'partial', 'request_failed', 'state', 'unexpected_content']);
  Object.values(Ui.LIBRARY_REASON_KEYS).concat([Ui.LIBRARY_REASON_UNKNOWN]).forEach((k) => T(k));
  assert.deepEqual(Object.keys(Ui.LIBRARY_CORE_API).sort(), ['askDelete', 'cancelDelete', 'close', 'confirmDelete', 'open', 'openSong', 'search']);
  const x = await bootLib();
  for (const [name, key] of [['in_use', 'library.reason_in_use'], ['partial', 'library.reason_partial'], ['state', 'library.reason_state'],
    ['weird_new_name', Ui.LIBRARY_REASON_UNKNOWN], ['constructor', Ui.LIBRARY_REASON_UNKNOWN]]) {
    x.setLib({ note: name });
    assert.equal(x.els['library-message'].hidden, false, name);
    assert.equal(x.els['library-message'].textContent, T(key), name);
  }
  x.setLib({ note: null });
  assert.equal(x.els['library-message'].hidden, true);
  assert.equal(x.els['library-message'].textContent, '');
  x.stop();
});

test('L-U3 窓を開くボタン: 選ぶ画面・メイン画面の両方。押せる時だけ押せて、押すと芯の openLibrary が 1 回。窓は library.open の時だけ見える', async () => {
  const x = await bootLib();
  assert.deepEqual(x.visible(), ['screen-select']);
  assert.equal(x.els['btn-library-select'].disabled, false);
  assert.equal(x.els['library-dialog'].hidden, true);
  assert.equal(x.els['btn-library-select'].click(), true);
  assert.deepEqual(x.calls, [['openLibrary', undefined]]);
  x.set({ canLibraryOpen: false });
  assert.equal(x.els['btn-library-select'].disabled, true);
  assert.equal(x.els['btn-library-select'].click(), false);
  assert.equal(x.calls.length, 1);
  x.set({ canLibraryOpen: true });
  x.setLib({});
  assert.equal(x.els['library-dialog'].hidden, false);
  x.set({ library: lib({ open: false }) });
  assert.equal(x.els['library-dialog'].hidden, true);
  x.stop();
  const m = await bootLib(true);
  assert.deepEqual(m.visible(), ['screen-main']);
  assert.equal(m.els['btn-library-main'].disabled, false);
  assert.equal(m.els['btn-library-main'].click(), true);
  assert.deepEqual(m.calls, [['openLibrary', undefined]]);
  m.set({ canLibraryOpen: false });
  assert.equal(m.els['btn-library-main'].disabled, true);
  m.stop();
});

// 段 6a-4b で芯が library を出すようになったので、期待を替えた（前は「芯が出さない間は押せない」を見ていた）
test('L-U4 本物の芯と組むと、曲なしの画面で窓は最初は閉じていて、ボタンは押せて、押しても落ちない', async () => {
  const h = await bootUi();
  await h.poll(cs.st('A', { select_id: 0, name: null }));
  assert.equal(h.els['library-dialog'].hidden, true);
  assert.equal(h.els['btn-library-select'].disabled, false);
  assert.equal(h.els['btn-library-select'].click(), true);
  h.ui.destroy(); h.core.dispose();
});

test('L-U5 行の中身: 名前・長さ・大きさ・［開く］［消す］。名前が無ければ決まった文・長さが無ければ --:--・並びは渡された順', async () => {
  const x = await bootLib();
  x.setLib({ count: 3, totalBytes: 930e6, items: [
    item({ id: ID_A, title: 'Song A', seconds: 225, bytes: 310e6 }),
    item({ id: ID_B, title: null, seconds: null, bytes: 1500000 }),
    item({ id: ID_C, title: '<img src=x onerror=alert(1)>', seconds: 59.9, bytes: 620e6 }),
  ] });
  const rows = x.rows();
  assert.equal(rows.length, 3);
  assert.deepEqual(rows.map((r) => r.getAttribute('data-id')), [ID_A, ID_B, ID_C]);
  const name = (r) => one(r, 'library-name').textContent;
  const meta = (r) => one(r, 'library-meta-text').textContent;
  assert.equal(name(rows[0]), 'Song A');
  assert.equal(meta(rows[0]), fill('library.row_meta', { length: '3:45', size: fill('library.size_mb', { mb: '310' }) }));
  assert.equal(name(rows[1]), T('library.untitled'));
  assert.equal(meta(rows[1]), fill('library.row_meta', { length: T('library.row_unknown_length'), size: fill('library.size_mb', { mb: '2' }) }));
  assert.equal(name(rows[2]), '<img src=x onerror=alert(1)>');
  assert.equal(one(rows[2], 'library-name').children.length, 0, '名前は字として入れる（要素にしない）');
  assert.equal(meta(rows[2]), fill('library.row_meta', { length: '0:59', size: fill('library.size_mb', { mb: '620' }) }));
  const open = one(rows[0], 'library-open');
  const del = one(rows[0], 'library-delete');
  assert.equal(open.textContent, T('library.open_song'));
  assert.equal(del.textContent, T('library.delete_song'));
  assert.equal(open.getAttribute('data-icon'), 'open-song');
  assert.equal(del.getAttribute('data-icon'), 'trash');
  assert.equal(open.getAttribute('aria-label'), fill('library.open_song_aria', { name: 'Song A' }));
  assert.equal(del.getAttribute('aria-label'), fill('library.delete_song_aria', { name: 'Song A' }));
  assert.equal(one(rows[1], 'library-open').getAttribute('aria-label'), fill('library.open_song_aria', { name: T('library.untitled') }));
  assert.equal(open.disabled, false);
  assert.equal(del.disabled, false);
  assert.equal(part(rows[0], 'library-badge').length, 0, '印は付かない');
  assert.equal(part(rows[0], 'library-row-note').length, 0);
  x.stop();
});

test('L-U6 印と押せる・押せない: 壊れた結果は［開く］が押せず［消す］は押せる／古い結果の印／いま開いている曲は［消す］が押せず理由の文', async () => {
  const x = await bootLib();
  x.setLib({ count: 4, items: [
    item({ id: ID_A, key: null, valid: false, title: null, canOpen: true }),
    item({ id: ID_B, stale: true }),
    item({ id: ID_C, current: true, canDelete: false, deleteBlock: 'in_use' }),
    item({ id: 'd'.repeat(64), canOpen: false, canDelete: false, deleteBlock: 'busy' }),
  ] });
  const [broken, stale, current, busyRow] = x.rows();
  const kinds = (r) => part(r, 'library-badge').map((b) => [b.getAttribute('data-kind'), b.textContent]);
  assert.deepEqual(kinds(broken), [['broken', T('library.badge_broken')]]);
  assert.equal(broken.getAttribute('data-valid'), 'false');
  assert.equal(one(broken, 'library-open').disabled, true, '壊れた結果は、芯が canOpen を真にしても開けない');
  assert.equal(one(broken, 'library-open').click(), false);
  assert.equal(one(broken, 'library-delete').disabled, false);
  assert.deepEqual(kinds(stale), [['stale', T('library.badge_stale')]]);
  assert.equal(stale.getAttribute('data-stale'), 'true');
  assert.equal(one(stale, 'library-open').disabled, false);
  assert.equal(one(stale, 'library-delete').disabled, false);
  assert.deepEqual(kinds(current), [['current', T('library.badge_current')]]);
  assert.equal(current.getAttribute('data-current'), 'true');
  assert.equal(one(current, 'library-delete').disabled, true);
  assert.equal(one(current, 'library-delete').click(), false);
  assert.equal(one(current, 'library-row-note').textContent, T('library.reason_in_use'));
  assert.equal(one(busyRow, 'library-open').disabled, true);
  assert.equal(one(busyRow, 'library-delete').disabled, true);
  assert.equal(one(busyRow, 'library-row-note').textContent, T('library.reason_busy'));
  // 芯が canDelete を真にしても、消せない理由が付いていれば押せない（画面の側の守り）
  x.setLib({ count: 1, items: [item({ canDelete: true, deleteBlock: 'in_use' })] });
  assert.equal(one(x.rows()[0], 'library-delete').disabled, true);
  assert.deepEqual(x.calls, []);
  x.stop();
});

test('L-U7 押した事の渡し方: ［開く］は libraryOpenSong(id)・［消す］は libraryAskDelete(id) だけ（確かめの前に消す口は呼ばない）', async () => {
  const x = await bootLib();
  x.setLib({ count: 2, items: [item({ id: ID_A }), item({ id: ID_B, title: 'B' })] });
  one(x.rows()[1], 'library-open').click();
  one(x.rows()[0], 'library-delete').click();
  assert.deepEqual(x.calls, [['libraryOpenSong', ID_B], ['libraryAskDelete', ID_A]]);
  x.stop();
});

test('L-U8 確かめの段: 何を消すか（名前・大きさ）と「元の曲は消えません。覚えた音量と位置は残ります」。一覧の段は隠れる。［消す］［やめる］が芯の口へ', async () => {
  const x = await bootLib();
  x.setLib({ count: 1, items: [item()] });
  assert.equal(x.els['library-list-stage'].hidden, false);
  assert.equal(x.els['library-confirm-stage'].hidden, true);
  x.setLib({ count: 1, items: [item()], confirm: { id: ID_A, title: 'Song A', bytes: 310e6, canConfirm: true, canCancel: true } });
  assert.equal(x.els['library-list-stage'].hidden, true);
  assert.equal(x.els['library-confirm-stage'].hidden, false);
  assert.equal(x.els['library-confirm-text'].textContent, fill('library.confirm_text', { name: 'Song A', size: fill('library.size_mb', { mb: '310' }) }));
  assert.ok(x.els['library-confirm-text'].textContent.includes('Song A') && x.els['library-confirm-text'].textContent.includes('310'));
  assert.ok(/<p id="library-confirm-keep"[^>]*>([^<]*)<\/p>/.test(HTML));
  assert.equal(/<p id="library-confirm-keep"[^>]*>([^<]*)<\/p>/.exec(HTML)[1], T('library.confirm_keep'), '元の曲は消えない・覚えた音量と位置は残る、の文');
  assert.ok(/元の曲のファイルは消えません。覚えた音量と位置は残ります。|original song file is not deleted/.test(T('library.confirm_keep')));
  assert.equal(/<button id="library-confirm-delete"[^>]*>([^<]*)<\/button>/.exec(HTML)[1], T('library.confirm_delete'));
  assert.equal(/<button id="library-confirm-cancel"[^>]*>([^<]*)<\/button>/.exec(HTML)[1], T('library.confirm_cancel'));
  x.els['library-confirm-delete'].click();
  x.els['library-confirm-cancel'].click();
  assert.deepEqual(x.calls, [['libraryConfirmDelete', undefined], ['libraryCancelDelete', undefined]]);
  x.setLib({ confirm: { id: ID_A, title: null, bytes: 1200e6, canConfirm: false, canCancel: false } });
  assert.equal(x.els['library-confirm-delete'].disabled, true);
  assert.equal(x.els['library-confirm-cancel'].disabled, true);
  assert.equal(x.els['library-confirm-delete'].click(), false);
  assert.equal(x.els['library-confirm-text'].textContent, fill('library.confirm_text', { name: T('library.untitled'), size: fill('library.size_gb', { gb: '1.2' }) }));
  assert.equal(x.calls.length, 2);
  // 断られた時の文は、確かめの段にも出る
  x.setLib({ confirm: { id: ID_A, title: 'Song A', bytes: 310e6, canConfirm: true, canCancel: true }, note: 'key_mismatch' });
  assert.equal(x.els['library-message'].hidden, false);
  assert.equal(x.els['library-message'].textContent, T('library.reason_key_mismatch'));
  x.stop();
});

test('L-U9 合計と注意: 合計は常に（曲の数・大きさ）。超えた時だけ注意の文（上限の大きさ入り）。何も消す口は呼ばない', async () => {
  const x = await bootLib();
  x.setLib({ count: 12, totalBytes: 3.72e9, warn: false, warnBytes: 6e9, items: [item()] });
  assert.equal(x.els['library-total'].hidden, false);
  assert.equal(x.els['library-total'].textContent, fill('library.total', { count: '12', size: fill('library.size_gb', { gb: '3.7' }) }));
  assert.equal(x.els['library-warn'].hidden, true);
  assert.equal(x.els['library-warn'].textContent, '');
  x.setLib({ count: 20, totalBytes: 6.2e9, warn: true, warnBytes: 6e9, items: [item()] });
  assert.equal(x.els['library-total'].textContent, fill('library.total', { count: '20', size: fill('library.size_gb', { gb: '6.2' }) }));
  assert.equal(x.els['library-warn'].hidden, false);
  assert.equal(x.els['library-warn'].textContent, fill('library.warn', { limit: fill('library.size_gb', { gb: '6' }) }));
  assert.ok(/消え|deleted/.test(x.els['library-warn'].textContent) && x.els['library-warn'].textContent.includes('6 GB'));
  x.setLib({ count: 1, totalBytes: 310e6, items: [item()] });
  assert.equal(x.els['library-total'].textContent, fill('library.total', { count: '1', size: fill('library.size_mb', { mb: '310' }) }));
  assert.deepEqual(x.calls, []);
  x.stop();
});

test('L-U10 空・読み込み中・一覧が出せない: それぞれの文。一覧が出せない時は合計も注意も出さない', async () => {
  const x = await bootLib();
  x.setLib({ items: [] });
  assert.equal(x.els['library-empty'].hidden, false);
  assert.equal(x.els['library-empty'].textContent, T('library.empty'));
  assert.equal(x.rows().length, 0);
  x.setLib({ items: [], loading: true });
  assert.equal(x.els['library-empty'].textContent, T('library.loading'));
  x.setLib({ items: [], failed: true, warn: true });
  assert.equal(x.els['library-empty'].textContent, T('library.list_failed'));
  assert.equal(x.els['library-total'].hidden, true);
  assert.equal(x.els['library-warn'].hidden, true);
  x.setLib({ count: 1, items: [item()] });
  assert.equal(x.els['library-empty'].hidden, true);
  assert.equal(x.els['library-empty'].textContent, '');
  x.stop();
});

test('L-U11 頼みの返事を待つ間（busy）は、全部の行の［開く］［消す］が押せない。閉じるは canClose の値のまま。閉じる→芯の closeLibrary', async () => {
  const x = await bootLib();
  x.setLib({ count: 2, items: [item({ id: ID_A }), item({ id: ID_B })], busy: true });
  x.rows().forEach((r) => { assert.equal(one(r, 'library-open').disabled, true); assert.equal(one(r, 'library-delete').disabled, true); });
  x.setLib({ count: 2, items: [item({ id: ID_A }), item({ id: ID_B })], busy: false });
  x.rows().forEach((r) => { assert.equal(one(r, 'library-open').disabled, false); assert.equal(one(r, 'library-delete').disabled, false); });
  x.setLib({ canClose: false });
  assert.equal(x.els['library-close'].disabled, true);
  assert.equal(x.els['library-close'].click(), false);
  x.setLib({ canClose: true });
  assert.equal(x.els['library-close'].click(), true);
  assert.deepEqual(x.calls, [['closeLibrary', undefined]]);
  x.stop();
});

test('L-U12 行は、見せる物が変わった時だけ作り直す（押している最中にボタンが入れ替わらない）。窓を閉じて開くと作り直す', async () => {
  const x = await bootLib();
  const v = { count: 1, items: [item()] };
  x.setLib(v);
  const first = x.rows()[0];
  x.setLib(v);
  x.ui.render();
  assert.equal(x.rows()[0], first, '同じ見せる物では、同じ行のまま');
  x.setLib({ count: 1, items: [item({ canDelete: false, deleteBlock: 'in_use' })] });
  assert.notEqual(x.rows()[0], first);
  x.set({ library: lib({ open: false }) });
  x.setLib({ count: 1, items: [item({ canDelete: false, deleteBlock: 'in_use' })] });
  assert.equal(x.rows().length, 1);
  x.stop();
});

test('L-U13 窓の字は辞書の文: 窓の見出し・ボタン・閉じる、が index.html の印のまま辞書の鍵（直書きが無い）。新しい鍵に「控え」「キャッシュ」「cache」が無い', () => {
  const dlg = /<div id="library-dialog"[\s\S]*?<script/.exec(HTML)[0];
  for (const k of ['library.title', 'library.close', 'library.confirm_keep', 'library.confirm_delete', 'library.confirm_cancel']) T(k);
  assert.ok(/data-i18n="library\.title"/.test(dlg) && /data-i18n="library\.close"/.test(dlg));
  Object.keys(CATALOG).filter((k) => k.startsWith('library.')).forEach((k) => {
    assert.ok(!/控え|キャッシュ|cache/i.test(CATALOG[k]), k + ': ' + CATALOG[k]);
  });
});
