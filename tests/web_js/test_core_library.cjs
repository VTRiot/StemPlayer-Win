// 「分離済みの曲」の窓の操作（P2-6a-4b）の窓なしの試験。app/web/ui_core.js（本物。変異試験は STEMPLAYER_CORE_PATH で差し替える）を、
// core_support.cjs の模型（配信口・読み込み・音の部品・時計）で動かす。pytest（tests/test_web_library_core.py）から回す。
// 受け入れ条件 U1〜U6 の操作の分（開く・消す・確かめの段・理由・取り直し）と、計画 X7（A を挟まずに曲が替わる時の画面の動き）。
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('./core_support.cjs');
const { boot, st, Core } = S;

const ID_A = 'a'.repeat(64);
const ID_B = 'b'.repeat(64);
const ID_C = 'c'.repeat(64);
const KEY_A = '1'.repeat(64);
const KEY_B = '2'.repeat(64);
const KEY_C = '3'.repeat(64);
const row = (o) => Object.assign({ id: ID_A, key: KEY_A, title: 'Song A', seconds: 225, bytes: 310e6, valid: true, stale: false,
                                   unexpected: false, song_exists: true, mtime_ns: 1 }, o || {});
const listing = (items, o) => Object.assign({ items, count: items.length, total_bytes: items.reduce((a, r) => a + r.bytes, 0),
                                              warn_bytes: 6e9, warn: false, tags_pending: false, failed: false }, o || {});
const ROWS = () => [row({ id: ID_A, key: KEY_A, title: 'Song A' }), row({ id: ID_B, key: KEY_B, title: 'Song B' })];
const REFUSED = { accepted: false, reason: null, sent: false };
// 断られる（頼みを出さない）はずの操作の返り値を見る。頼みが出てしまった時は、返事が来ないので、待たずに 'PENDING' として落とす（変異で試験が止まらないように）
const refusal = (h, p) => Promise.race([p, h.settle().then(() => 'PENDING')]);

const gets = (h) => h.net.pending('api/library');
const getsAll = (h) => h.net.all('api/library');
async function answerList(h, obj) {
  const q = gets(h);
  assert.equal(q.length, 1, 'GET api/library の未返事が ' + q.length + ' 件');
  assert.equal(q[0].method, 'GET');
  assert.equal(q[0].body, null, '一覧を取る頼みは本文なし');
  q[0].reply(obj); await h.settle();
}
async function atSelect() {
  const h = await boot();
  await h.poll(st('A', { select_id: 0, name: null }));
  return h;
}
// 窓を開いて、一覧の返事まで進める
async function openWin(h, listObj) {
  assert.equal(h.core.openLibrary(), true);
  await h.settle();
  await answerList(h, listObj === undefined ? listing(ROWS()) : listObj);
}
// 鍵（指紋）つきで、メイン画面まで進める
async function goMainKey(h, job, key) {
  const mem = { key, prefs: {}, song: null };
  await h.poll(st('D', { job, memory: mem }));
  const call = h.loader.calls.filter((x) => x.job === job && !x.settled)[0];
  assert.ok(call, '読み込みが始まっていない');
  call.ok(S.fakeLoaded()); await h.settle();
  await h.replyPost('api/load_report');
  await h.poll(st('R', { job, memory: mem }));
  assert.equal(h.view().screen, 'main');
}
const lib = (h) => h.view().library;
const rowOf = (h, id) => lib(h).items.filter((r) => r.id === id)[0];
const delPosts = (h) => h.posts('api/library_delete');
const openPosts = (h) => h.posts('api/library_open');

test('W3: 取り直しの間隔の既定が config/default.toml の [web] と同じ（札付きの【仮置き】）', () => {
  assert.equal(Core.DEFAULTS.libraryTagPollSec, S.cfg().library_tag_poll_sec);
  assert.ok(Core.DEFAULTS.libraryTagPollSec > 0);
});

test('U1 窓: 開くと窓が開き、一覧を取り（GET）、返事で行が出る。窓が開いている間は開くボタンは押せない。閉じると閉じる', async () => {
  const h = await atSelect();
  assert.deepEqual(h.view().library, { open: false });
  assert.equal(h.view().canLibraryOpen, true);
  assert.equal(h.core.openLibrary(), true);
  await h.settle();
  let l = lib(h);
  assert.equal(l.open, true); assert.equal(l.loading, true); assert.deepEqual(l.items, []);
  assert.equal(h.view().canLibraryOpen, false, '窓が開いている間は押せない');
  assert.equal(h.core.openLibrary(), false);
  assert.equal(getsAll(h).length, 1, '二重に開いても取るのは 1 回');
  await answerList(h, listing(ROWS(), { warn: true }));
  l = lib(h);
  assert.equal(l.loading, false); assert.equal(l.failed, false);
  assert.deepEqual(l.items.map((r) => r.id), [ID_A, ID_B]);
  assert.equal(l.count, 2); assert.equal(l.totalBytes, 620e6); assert.equal(l.warn, true); assert.equal(l.warnBytes, 6e9);
  assert.equal(l.busy, false); assert.equal(l.note, null); assert.equal(l.confirm, null); assert.equal(l.canClose, true);
  const a = rowOf(h, ID_A);
  assert.deepEqual(a, { id: ID_A, key: KEY_A, title: 'Song A', seconds: 225, bytes: 310e6, valid: true, stale: false, current: false,
                        canOpen: true, canDelete: true, deleteBlock: null, artist: null, folder: null });
  assert.equal(h.core.closeLibrary(), true);
  assert.deepEqual(h.view().library, { open: false });
  assert.equal(h.view().canLibraryOpen, true);
  assert.equal(h.core.closeLibrary(), false);
});

test('U1 窓を開けるのは選ぶ画面・メイン画面だけ（待ち画面・致命・通信できない・まだ返事が無い間は開かない）', async () => {
  const h = await boot();
  assert.equal(h.view().canLibraryOpen, false, '返事が来る前');
  assert.equal(h.core.openLibrary(), false);
  assert.equal(getsAll(h).length, 0);
  for (const s of [st('B', { job: 2 }), st('C', { job: 2 }), st('D', { job: 3 }), st('G')]) {
    await h.poll(s);
    assert.equal(h.view().canLibraryOpen, false, s.state);
    assert.equal(h.core.openLibrary(), false, s.state);
  }
  assert.equal(getsAll(h).length, 0, '開けない時は何も取らない');
  for (const s of [st('A', { select_id: 0, name: null }), st('S')]) {
    await h.poll(s);
    assert.equal(h.view().canLibraryOpen, true, s.state);
  }
  await h.goMain(5);
  assert.equal(h.view().canLibraryOpen, true, 'メイン画面');
  await h.poll(st('R', { job: 6 }));
  assert.equal(h.view().screen, 'wait');
  assert.equal(h.view().canLibraryOpen, false, '読み込み中の待ち画面');
});

test('U1 窓を開き直すと前の一覧は見せない。閉じた後に来た返事・古い頼みの返事は捨てる', async () => {
  const h = await atSelect();
  await openWin(h);
  h.core.closeLibrary();
  assert.equal(h.core.openLibrary(), true); await h.settle();
  assert.equal(lib(h).loading, true); assert.deepEqual(lib(h).items, [], '前の一覧は見せない');
  await answerList(h, listing([row({ id: ID_C, key: KEY_C, title: 'C' })]));
  assert.deepEqual(lib(h).items.map((r) => r.id), [ID_C]);
  // 返事が来る前に閉じて開き直すと、古い頼みの返事は捨てる（新しい頼みの返事だけ使う）
  h.core.closeLibrary();
  h.core.openLibrary(); await h.settle();
  h.core.closeLibrary();
  h.core.openLibrary(); await h.settle();
  const q = gets(h);
  assert.equal(q.length, 2, '出した頼みは 2 つ（閉じても止めない）');
  q[0].reply(listing([row({ id: ID_A })])); await h.settle();
  assert.equal(lib(h).loading, true, '古い頼みの返事では、まだ読み込み中のまま');
  assert.deepEqual(lib(h).items, []);
  q[1].reply(listing([row({ id: ID_C, key: KEY_C })])); await h.settle();
  assert.deepEqual(lib(h).items.map((r) => r.id), [ID_C]);
  // 閉じた後に来た返事は、窓を開き直さない
  h.core.closeLibrary();
  h.core.openLibrary(); await h.settle();
  const late = gets(h)[0];
  h.core.closeLibrary();
  late.reply(listing(ROWS())); await h.settle();
  assert.deepEqual(h.view().library, { open: false });
});

test('U1 一覧が取れない（failed・形が悪い・500・つながらない）は「一覧が出せない」。もう一度開ける', async () => {
  for (const how of ['failed', 'shape', 'http', 'network', 'badjson']) {
    const h = await atSelect();
    assert.equal(h.core.openLibrary(), true); await h.settle();
    const q = gets(h)[0];
    if (how === 'failed') q.reply({ items: [], count: 0, total_bytes: 0, warn_bytes: 0, warn: false, tags_pending: false, failed: true });
    else if (how === 'shape') q.reply({ nothing: 1 });
    else if (how === 'http') q.reply({}, 500);
    else if (how === 'network') q.fail();
    else q.badJson();
    await h.settle();
    const l = lib(h);
    assert.equal(l.open, true, how); assert.equal(l.failed, true, how); assert.equal(l.loading, false, how);
    assert.deepEqual(l.items, [], how); assert.equal(l.count, 0, how); assert.equal(l.warn, false, how);
    assert.equal(l.canClose, true, how);
    h.core.closeLibrary();
    assert.equal(h.core.openLibrary(), true, how); await h.settle();
    assert.equal(lib(h).loading, true, how);
    await answerList(h, listing(ROWS()));
    assert.equal(lib(h).failed, false, how);
    assert.equal(lib(h).items.length, 2, how);
  }
});

test('U1 行の形: id の無い行は出さない・名前が空は null・数の悪い値は既定に', async () => {
  const h = await atSelect();
  await openWin(h, { items: [row({ id: ID_A, title: '' }), { key: KEY_B }, null, row({ id: ID_B, key: 5, seconds: -1, bytes: 'x', valid: 1, stale: 'yes' })],
                     count: 2, total_bytes: 'x', warn_bytes: -3, warn: 'yes', tags_pending: 'yes' });
  const l = lib(h);
  assert.deepEqual(l.items.map((r) => r.id), [ID_A, ID_B]);
  assert.equal(rowOf(h, ID_A).title, null);
  const b = rowOf(h, ID_B);
  assert.equal(b.key, null); assert.equal(b.seconds, null); assert.equal(b.bytes, 0); assert.equal(b.valid, false); assert.equal(b.stale, false);
  assert.equal(l.totalBytes, 310e6, '数でない合計は、行の大きさの和'); assert.equal(l.warn, false); assert.equal(l.warnBytes, 0);
});

test('U 曲名が後ろで読まれている間（tags_pending）は決まった間隔で取り直し、偽になったらやめる。閉じるとやめる', async () => {
  const h = await atSelect();
  const ms = h.cfg.library_tag_poll_sec * 1000;
  await openWin(h, listing([row({ title: null })], { tags_pending: true }));
  assert.equal(rowOf(h, ID_A).title, null);
  const keep = async () => { if (h.net.pending('api/state').length === 1) await h.answer(st('A', { select_id: 0, name: null })); };
  await h.advance(ms - 1); await keep();
  assert.equal(gets(h).length, 0, '間隔より前には取らない');
  await h.advance(1);
  assert.equal(gets(h).length, 1, '間隔が来たら取り直す');
  await answerList(h, listing([row({ title: 'Real Name' })], { tags_pending: true }));
  assert.equal(rowOf(h, ID_A).title, 'Real Name', '曲名が替わる');
  await keep();
  await h.advance(ms); await keep();
  await answerList(h, listing([row({ title: 'Real Name' })], { tags_pending: false }));
  assert.equal(getsAll(h).length, 3);
  await h.advance(ms * 5); await keep();
  assert.equal(getsAll(h).length, 3, '偽になったら、もう取り直さない');
  // 閉じると、次の予約は出ない
  h.core.closeLibrary();
  h.core.openLibrary(); await h.settle();
  await answerList(h, listing([row()], { tags_pending: true }));
  const before = getsAll(h).length;
  h.core.closeLibrary();
  await keep();
  await h.advance(ms * 3); await keep();
  assert.equal(getsAll(h).length, before, '閉じた後は取らない');
});

test('U 結果あり（R）に入った時・別の番号の R になった時は一覧を取り直す。同じ R の間・窓が閉じている時は取らない', async () => {
  const h = await atSelect();
  await openWin(h);
  assert.equal(getsAll(h).length, 1);
  await h.poll(st('R', { job: 9 }));
  assert.equal(gets(h).length, 1, 'R に入った');
  await answerList(h, listing(ROWS().concat([row({ id: ID_C, key: KEY_C, title: 'New' })])));
  assert.equal(lib(h).items.length, 3);
  await h.poll(st('R', { job: 9 }));
  assert.equal(gets(h).length, 0, '同じ R の間は取らない');
  await h.poll(st('R', { job: 10 }));
  assert.equal(gets(h).length, 1, '別の番号の R');
  await answerList(h, listing(ROWS()));
  h.core.closeLibrary();
  const n = getsAll(h).length;
  await h.poll(st('R', { job: 11 }));
  assert.equal(getsAll(h).length, n, '窓が閉じている間は取らない');
});

test('U 同じ窓で一覧の頼みが重なったら、最後に出した頼みの返事だけ使う（遅れて来た古い返事で、新しい一覧を戻さない）', async () => {
  const h = await atSelect();
  await openWin(h);
  await h.poll(st('R', { job: 9 }));
  await h.poll(st('R', { job: 10 }));
  const q = gets(h);
  assert.equal(q.length, 2);
  q[1].reply(listing([row({ id: ID_C, key: KEY_C, title: 'Newest' })])); await h.settle();
  assert.deepEqual(lib(h).items.map((r) => r.id), [ID_C]);
  q[0].reply(listing(ROWS())); await h.settle();
  assert.deepEqual(lib(h).items.map((r) => r.id), [ID_C], '古い頼みの返事は捨てる');
});

test('U2 開く: 本文は名前だけ。返事の待ち中は二重に出さず、受け付けられたら窓が閉じて曲が替わる（鳴らさない）', async () => {
  const h = await atSelect();
  await openWin(h);
  const r0 = await refusal(h, h.core.libraryOpenSong('nope'));
  assert.deepEqual(r0, REFUSED, '一覧に無い名前は送らない');
  assert.equal(openPosts(h).length, 0);
  const p = h.core.libraryOpenSong(ID_B);
  await h.settle();
  assert.equal(openPosts(h).length, 1);
  assert.deepEqual(openPosts(h)[0].body, { name: ID_B }, '本文は名前だけ（パス・曲名を送らない）');
  assert.equal(openPosts(h)[0].path, 'api/library_open');
  const l = lib(h);
  assert.equal(l.busy, true); assert.equal(l.canClose, false);
  assert.ok(l.items.every((r) => r.canOpen === false && r.canDelete === false), '返事待ちの間は全部の行が押せない');
  assert.equal(h.core.closeLibrary(), false, '返事待ちの間は閉じられない');
  assert.deepEqual(await refusal(h, h.core.libraryOpenSong(ID_A)), REFUSED, '返事待ちの間は 2 つ目を出さない');
  assert.equal(openPosts(h).length, 1);
  await h.replyPost('api/library_open', { accepted: true, reason: null });
  assert.deepEqual(await p, { accepted: true, reason: null, sent: true });
  assert.deepEqual(h.view().library, { open: false }, '受け付けられたら窓が閉じる');
  assert.equal(getsAll(h).length, 1, '開いた後は一覧を取り直さない（窓が閉じている）');
  await h.poll(st('D', { job: 7 }));
  assert.equal(h.view().screen, 'wait'); assert.equal(h.view().waitKind, 'loading');
  assert.deepEqual(h.loader.calls.map((c) => c.job), [7]);
  h.loader.calls[0].ok(S.fakeLoaded()); await h.settle();
  await h.replyPost('api/load_report');
  await h.poll(st('R', { job: 7 }));
  assert.equal(h.view().screen, 'main'); assert.equal(h.view().transport, 'stopped');
  assert.ok(h.mixers.every((m) => !m.calls.some((c) => c[0] === 'play')), '開いても鳴らさない');
});

test('U2 開くが断られる（state・not_found・invalid・つながらない・500）: 窓は開いたまま、理由の名前を上の 1 行に出し、一覧を取り直す', async () => {
  const h = await atSelect();
  await openWin(h, listing(ROWS().concat([row({ id: ID_C, key: KEY_C, valid: false })])));
  assert.deepEqual(await refusal(h, h.core.libraryOpenSong(ID_C)), REFUSED, '壊れた結果は開けない（送らない）');
  assert.equal(openPosts(h).length, 0);
  for (const [reply, want] of [[{ accepted: false, reason: 'state' }, 'state'], [{ accepted: false, reason: 'not_found' }, 'not_found'],
                               [{ accepted: false, reason: 'invalid' }, 'invalid'], [{ accepted: false, reason: null }, 'request_failed'],
                               ['http', 'request_failed'], ['network', 'request_failed']]) {
    const p = h.core.libraryOpenSong(ID_A); await h.settle();
    const q = h.net.pending('api/library_open')[0];
    if (reply === 'http') q.reply({}, 500); else if (reply === 'network') q.fail(); else q.reply(reply);
    await h.settle();
    const res = await p;
    assert.equal(res.accepted, false);
    assert.equal(lib(h).open, true, '窓は開いたまま');
    assert.equal(lib(h).note, want);
    assert.equal(gets(h).length, 1, '断られたら一覧を取り直す');
    assert.equal(lib(h).busy, false, '返事の後は押せる');
    await answerList(h, listing(ROWS().concat([row({ id: ID_C, key: KEY_C, valid: false })])));
  }
  // 理由の文は、状態が替わったら消える
  assert.equal(lib(h).note, 'request_failed');
  await h.poll(st('S'));
  assert.equal(lib(h).note, null);
  // 次の操作でも消える
  const p = h.core.libraryOpenSong(ID_A); await h.settle();
  await h.replyPost('api/library_open', { accepted: false, reason: 'state' });
  await p; await answerList(h, listing(ROWS()));
  assert.equal(lib(h).note, 'state');
  assert.equal(h.core.libraryAskDelete(ID_B), true);
  assert.equal(lib(h).note, null, '次の操作で理由の文は消える');
});

test('X7 R からの曲替え: A を挟まずに R→D になっても、前の音を離し、画面は待ち→メインと進む（選ぶ画面を通らない）', async () => {
  const h = await boot();
  const screens = [];
  h.core.subscribe(() => { const s = h.view().screen; if (screens[screens.length - 1] !== s) screens.push(s); });
  await h.goMain(5);
  h.core.setGain('vocals', 0.4); h.core.toggleMute('drums');
  assert.equal(h.view().gains.vocals, 0.4);
  const clears = () => h.mixers[0].calls.filter((c) => c[0] === 'clear').length;
  const c0 = clears();
  await h.poll(st('D', { job: 6 }));
  assert.equal(h.view().screen, 'wait'); assert.equal(h.view().waitKind, 'loading');
  assert.equal(h.view().transport, 'empty', '前の音は離している');
  assert.ok(clears() > c0, '音の入れ物を空にした');
  assert.equal(h.view().gains.vocals, 1, '別の曲へ移ると 100% に戻る');
  assert.equal(h.view().muted.drums, false);
  assert.deepEqual(h.loader.calls.map((c) => c.job), [5, 6]);
  h.loader.calls[1].ok(S.fakeLoaded()); await h.settle();
  await h.replyPost('api/load_report');
  await h.poll(st('R', { job: 6 }));
  assert.equal(h.view().screen, 'main'); assert.equal(h.view().job, 6);
  assert.ok(!screens.includes('select'), '選ぶ画面を通っていない: ' + screens.join(','));
  assert.equal(screens[screens.length - 1], 'main');
});

test('X7 D→D（読み込み中に別の番号の D）: 前の読み込みを捨てて、新しい番号を読む。前の番号の完了は親へ返さない', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 6 }));
  const first = h.loader.calls[0];
  await h.poll(st('D', { job: 7 }));
  assert.equal(first.signal.aborted, true, '前の読み込みは中止');
  assert.deepEqual(h.loader.calls.map((c) => c.job), [6, 7]);
  assert.equal(h.posts('api/load_report').length, 0);
  h.loader.calls[1].ok(S.fakeLoaded()); await h.settle();
  assert.deepEqual(h.posts('api/load_report').map((r) => r.body), [{ job: 7, ok: true, message: null }]);
  await h.replyPost('api/load_report');
  await h.poll(st('R', { job: 7 }));
  assert.equal(h.view().screen, 'main'); assert.equal(h.view().job, 7);
});

test('U3 消す: ［消す］は確かめの段へ進むだけ。確かめの［消す］で初めて頼みが飛ぶ。本文は id と key だけ。やめるでは飛ばない', async () => {
  const h = await atSelect();
  await openWin(h);
  assert.deepEqual(await refusal(h, h.core.libraryConfirmDelete()), REFUSED, '確かめの段を通らずには飛ばない');
  assert.equal(delPosts(h).length, 0);
  assert.equal(h.core.libraryAskDelete(ID_B), true);
  await h.settle();
  assert.equal(delPosts(h).length, 0, '確かめの段へ進んだだけでは飛ばない');
  assert.deepEqual(lib(h).confirm, { id: ID_B, title: 'Song B', bytes: 310e6, canConfirm: true, canCancel: true });
  assert.equal(h.core.libraryAskDelete(ID_A), false, '確かめの段の間は、ほかの行を確かめに出せない');
  assert.equal(h.core.libraryCancelDelete(), true);
  assert.equal(lib(h).confirm, null);
  assert.equal(h.core.libraryCancelDelete(), false);
  assert.deepEqual(await refusal(h, h.core.libraryConfirmDelete()), REFUSED, 'やめた後は飛ばない');
  assert.equal(delPosts(h).length, 0);
  assert.equal(h.core.libraryAskDelete('nope'), false, '一覧に無い名前は確かめに出さない');
  assert.equal(h.core.libraryAskDelete(ID_B), true);
  const p = h.core.libraryConfirmDelete(); await h.settle();
  assert.equal(delPosts(h).length, 1);
  const post = delPosts(h)[0];
  assert.equal(post.path, 'api/library_delete');
  assert.deepEqual(post.body, { id: ID_B, key: KEY_B }, '本文は id と key だけ（パス・名前・大きさを送らない）');
  assert.deepEqual(Object.keys(post.body).sort(), ['id', 'key']);
  // 返事を待つ間は二重に飛ばさない
  const l = lib(h);
  assert.equal(l.busy, true); assert.equal(l.confirm.canConfirm, false); assert.equal(l.confirm.canCancel, false); assert.equal(l.canClose, false);
  assert.deepEqual(await refusal(h, h.core.libraryConfirmDelete()), REFUSED);
  assert.equal(h.core.libraryCancelDelete(), false);
  assert.equal(h.core.closeLibrary(), false);
  assert.equal(delPosts(h).length, 1, '二重に飛ばない');
  assert.equal(h.net.pending('api/library_delete').length, 1);
  await h.replyPost('api/library_delete', { accepted: true, reason: null, bytes: 310e6, files: 5 });
  assert.deepEqual(await p, { accepted: true, reason: null, sent: true });
  assert.equal(lib(h).confirm, null); assert.equal(lib(h).note, null);
  assert.equal(gets(h).length, 1, '返事の後に一覧を取り直す');
  assert.equal(lib(h).busy, false);
  await answerList(h, listing([row({ id: ID_A, key: KEY_A })]));
  assert.deepEqual(lib(h).items.map((r) => r.id), [ID_A]);
  assert.equal(delPosts(h).length, 1, 'もう飛ばない');
});

test('U3 壊れた結果は key が null のまま送る。消すが断られたら理由の名前を上の 1 行に出し、確かめの段をやめ、一覧を取り直す', async () => {
  const h = await atSelect();
  await openWin(h, listing([row({ id: ID_C, key: null, valid: false, title: null }), row({ id: ID_B, key: KEY_B })]));
  assert.equal(h.core.libraryAskDelete(ID_C), true);
  assert.equal(lib(h).confirm.title, null);
  h.core.libraryConfirmDelete(); await h.settle();
  assert.deepEqual(delPosts(h)[0].body, { id: ID_C, key: null });
  await h.replyPost('api/library_delete', { accepted: true, reason: null, bytes: 1, files: 1 });
  await answerList(h, listing([row({ id: ID_B, key: KEY_B })]));
  let n = 1;
  for (const [reply, want] of [[{ accepted: false, reason: 'key_mismatch' }, 'key_mismatch'], [{ accepted: false, reason: 'partial', left: ['a.wav'] }, 'partial'],
                               [{ accepted: false, reason: 'unexpected_content' }, 'unexpected_content'], [{ accepted: false, reason: 'busy' }, 'busy'],
                               [{ accepted: false, reason: null }, 'request_failed'], ['http', 'request_failed'], ['network', 'request_failed']]) {
    assert.equal(h.core.libraryAskDelete(ID_B), true);
    h.core.libraryConfirmDelete(); await h.settle();
    n++;
    const q = h.net.pending('api/library_delete')[0];
    if (reply === 'http') q.reply({}, 500); else if (reply === 'network') q.fail(); else q.reply(reply);
    await h.settle();
    assert.equal(delPosts(h).length, n);
    assert.equal(lib(h).confirm, null, want);
    assert.equal(lib(h).note, want);
    assert.equal(gets(h).length, 1, '断られても一覧を取り直す: ' + want);
    await answerList(h, listing([row({ id: ID_B, key: KEY_B })]));
  }
});

test('U4 いま開いている曲と同じ曲の結果は消せない（同じ指紋の古い結果も）。別の曲の結果は消せる。開くは押せる', async () => {
  const h = await boot();
  await goMainKey(h, 5, KEY_A.toUpperCase());      // 親が返す鍵が大文字でも、小文字へそろえて比べる
  await openWin(h, listing([row({ id: ID_A, key: KEY_A }), row({ id: ID_C, key: KEY_A, stale: true }), row({ id: ID_B, key: KEY_B })]));
  const a = rowOf(h, ID_A); const c = rowOf(h, ID_C); const b = rowOf(h, ID_B);
  assert.equal(a.current, true); assert.equal(a.deleteBlock, 'in_use'); assert.equal(a.canDelete, false); assert.equal(a.canOpen, true);
  assert.equal(c.current, true, '同じ曲の古い結果も'); assert.equal(c.deleteBlock, 'in_use'); assert.equal(c.canDelete, false);
  assert.equal(c.stale, true);
  assert.equal(b.current, false); assert.equal(b.deleteBlock, null); assert.equal(b.canDelete, true);
  assert.equal(lib(h).note, null, '親が忙しくない間は、窓の上の 1 行は出さない');
  assert.equal(h.core.libraryAskDelete(ID_A), false); assert.equal(h.core.libraryAskDelete(ID_C), false);
  assert.equal(lib(h).confirm, null);
  assert.equal(h.core.libraryAskDelete(ID_B), true);
  h.core.libraryConfirmDelete(); await h.settle();
  assert.deepEqual(delPosts(h).map((r) => r.body), [{ id: ID_B, key: KEY_B }]);
  await h.replyPost('api/library_delete', { accepted: true, reason: null, bytes: 1, files: 1 });
  await answerList(h, listing([row({ id: ID_A, key: KEY_A }), row({ id: ID_C, key: KEY_A, stale: true })]));
  assert.deepEqual(lib(h).items.map((r) => r.id), [ID_A, ID_C]);
});

test('U4 親が in_use で断ったら、理由の名前を上の 1 行に出す（鍵が分からず current と決められなかった時）', async () => {
  const h = await atSelect();
  await openWin(h);
  assert.equal(h.core.libraryAskDelete(ID_A), true);
  h.core.libraryConfirmDelete(); await h.settle();
  await h.replyPost('api/library_delete', { accepted: false, reason: 'in_use' });
  assert.equal(lib(h).note, 'in_use'); assert.equal(lib(h).confirm, null);
  await answerList(h, listing(ROWS()));
});

test('U5 親が忙しい（B・C・D・G）間は、行ごとに理由を並べず、窓の上の 1 行（note=busy）で言い、全部の行を押せなくする。戻れば直る', async () => {
  const h = await boot();
  await goMainKey(h, 5, KEY_A);
  await openWin(h, listing([row({ id: ID_A, key: KEY_A }), row({ id: ID_B, key: KEY_B })]));
  assert.equal(lib(h).busy, false);
  for (const s of [st('B', { job: 6 }), st('C', { job: 6 }), st('D', { job: 6 }), st('G')]) {
    await h.poll(s);
    const l = lib(h);
    assert.equal(l.open, true, s.state + ': 窓は開いたまま');
    assert.equal(l.busy, true, s.state); assert.equal(l.note, 'busy', s.state);
    assert.ok(l.items.every((r) => r.canOpen === false && r.canDelete === false), s.state);
    assert.ok(l.items.every((r) => r.deleteBlock === null || r.deleteBlock === 'in_use'), s.state + ': 行ごとの理由は in_use だけ');
    assert.ok(!l.items.some((r) => r.deleteBlock === 'busy'), s.state);
    assert.equal(l.canClose, true, s.state + ': 閉じられる');
    assert.equal(h.core.libraryAskDelete(ID_B), false, s.state);
    assert.deepEqual(await refusal(h, h.core.libraryOpenSong(ID_B)), REFUSED, s.state);
  }
  assert.equal(openPosts(h).length, 0); assert.equal(delPosts(h).length, 0);
  await h.poll(st('S'));
  assert.equal(lib(h).busy, false); assert.equal(lib(h).note, null);
  assert.equal(rowOf(h, ID_B).canDelete, true); assert.equal(rowOf(h, ID_B).canOpen, true);
});

test('U5 確かめの段の間に親が忙しくなったら、確かめの［消す］は押せず飛ばない。戻れば飛ばせる', async () => {
  const h = await atSelect();
  await openWin(h);
  assert.equal(h.core.libraryAskDelete(ID_B), true);
  await h.poll(st('B', { job: 4 }));
  assert.equal(lib(h).confirm.canConfirm, false); assert.equal(lib(h).confirm.canCancel, true);
  assert.deepEqual(await refusal(h, h.core.libraryConfirmDelete()), REFUSED);
  assert.equal(delPosts(h).length, 0);
  await h.poll(st('A', { select_id: 0, name: null }));
  assert.equal(lib(h).confirm.canConfirm, true);
  h.core.libraryConfirmDelete(); await h.settle();
  assert.equal(delPosts(h).length, 1);
  await h.replyPost('api/library_delete', { accepted: true, reason: null, bytes: 1, files: 1 });
  await answerList(h, listing([row()]));
});

test('U3 確かめの段の相手が、取り直した一覧から消えた・指紋が替わった時は、確かめの段をやめて理由を出す（消す頼みは飛ばさない）', async () => {
  for (const [after, want] of [[[row({ id: ID_A, key: KEY_A })], 'not_found'], [[row({ id: ID_A, key: KEY_A }), row({ id: ID_B, key: KEY_C })], 'key_mismatch']]) {
    const h = await atSelect();
    await openWin(h, listing(ROWS(), { tags_pending: true }));
    assert.equal(h.core.libraryAskDelete(ID_B), true);
    await h.advance(h.cfg.library_tag_poll_sec * 1000);
    if (h.net.pending('api/state').length === 1) await h.answer(st('A', { select_id: 0, name: null }));
    await answerList(h, listing(after));
    assert.equal(lib(h).confirm, null, want); assert.equal(lib(h).note, want);
    assert.deepEqual(await refusal(h, h.core.libraryConfirmDelete()), REFUSED);
    assert.equal(delPosts(h).length, 0);
  }
});

test('U6 通信が切れたら窓は残さない。つながり直しても、窓は勝手に出てこない', async () => {
  const h = await atSelect();
  await openWin(h);
  h.core.libraryAskDelete(ID_B);
  for (let i = 0; i < h.failLimit; i++) await h.failOne('network');
  assert.equal(h.view().screen, 'offline');
  assert.deepEqual(h.view().library, { open: false });
  assert.equal(h.view().canLibraryOpen, false);
  assert.equal(h.core.openLibrary(), false);
  await h.poll(st('A', { select_id: 0, name: null }));
  assert.equal(h.view().screen, 'select');
  assert.deepEqual(h.view().library, { open: false }, 'つながり直しても、窓も確かめの段も戻らない');
  assert.equal(h.view().canLibraryOpen, true);
  assert.equal(h.core.openLibrary(), true); await h.settle();
  assert.equal(lib(h).confirm, null);
  await answerList(h, listing(ROWS()));
});

test('U 窓の見せる物は、画面（ui.js）が約束した形をそのまま持つ（鍵の名前と型）', async () => {
  const h = await atSelect();
  await openWin(h, listing(ROWS()));
  assert.deepEqual(Object.keys(lib(h)).sort(), ['busy', 'canClose', 'confirm', 'count', 'failed', 'items', 'loading', 'note', 'open', 'query', 'shown', 'totalBytes', 'warn', 'warnBytes']);
  assert.deepEqual(Object.keys(rowOf(h, ID_A)).sort(), ['artist', 'bytes', 'canDelete', 'canOpen', 'current', 'deleteBlock', 'folder', 'id', 'key', 'seconds', 'stale', 'title', 'valid']);
  h.core.libraryAskDelete(ID_A);
  assert.deepEqual(Object.keys(lib(h).confirm).sort(), ['bytes', 'canCancel', 'canConfirm', 'id', 'title']);
  const Ui = require('../../app/web/ui.js');
  for (const name of Object.values(Ui.LIBRARY_CORE_API)) assert.equal(typeof h.core[name], 'function', name);
  for (const name of ['busy', 'in_use', 'request_failed', 'key_mismatch', 'not_found', 'state', 'partial', 'unexpected_content']) {
    assert.ok(Object.prototype.hasOwnProperty.call(Ui.LIBRARY_REASON_KEYS, name), '画面が知らない理由の名前: ' + name);
  }
});
