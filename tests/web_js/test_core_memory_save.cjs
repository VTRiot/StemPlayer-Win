// 音量と再生位置の保存（P2-5 段 D）の窓なしの試験。ui_core.js を node で読み、模型の親・部品・時計で動かす（pytest から回す）。
// 受け入れ条件 4（頼みの回数と中身）・11 の芯側・抱-2（別の曲の値が付かない）・抱-3（区間・速さは送らない）。
// core_support.cjs は書き換えない。模型の部品に足りない seek(frame)・positionFrames は、ここで足す（test_core_memory.cjs と同じ）。
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('./core_support.cjs');
const { boot, st, Core, settle } = S;

const RATE = 44100;
const FRAMES = RATE * 100;
const KEY_A = 'a'.repeat(64);
const KEY_B = 'b'.repeat(64);
const SAVE = 'api/memory_save';
const PARTS = ['vocals', 'drums', 'bass', 'other'];

function loadedOf() { return { buffer: {}, frames: FRAMES, sampleRate: RATE, meta: {} }; }
function mem(song, key, prefs) { return { key: key === undefined ? KEY_A : key, prefs: prefs || {}, song: song === undefined ? null : song }; }
const ONE = { vocals: 1, drums: 1, bass: 1, other: 1 };
const songOf = (gains) => ({ gains: Object.assign({}, ONE, gains || {}), muted: { vocals: false, drums: false, bass: false, other: false }, position_frame: 0 });

async function bootSave(o) {
  const ref = {};
  const h = await boot(Object.assign({
    onMixerMade: (m) => {
      m.seek = (f) => { m._c('seek', f); m.pos = f / m.rate; m._emit('seek'); };
      m.positionFrames = () => Math.round(m.pos * m.rate);
    },
  }, o || {}));
  ref.h = h;
  return h;
}
async function open(h, job, memory, loaded) {
  const extra = { job };
  if (memory !== undefined) extra.memory = memory;
  await h.poll(st('D', extra));
  const call = h.loader.calls.filter((x) => x.job === job && !x.settled)[0];
  assert.ok(call, '読み込みが始まっていない');
  call.ok(loaded || loadedOf()); await settle();
  await h.replyPost('api/load_report');
  await h.poll(st('R', extra));
}
// 親の返事（状態の問い合わせ）に答えながら ms 進める（答えないと問い合わせの時間切れで「通信できません」になる）
async function run(h, job, ms) {
  const n = Math.ceil(ms / h.pollMs);
  for (let i = 0; i < n; i++) await h.poll(st('R', { job }));
}
// 保存の頼みに、出ている物を全部「受けた」と答える（1 件ずつ順に送る作りなので、続けて出る物にも答える）
async function ack(h) {
  for (let i = 0; i < 40; i++) {
    const q = h.net.pending(SAVE);
    if (!q.length) return;
    q.forEach((r) => r.reply({ accepted: true }));
    await settle();
  }
  throw new Error('保存の頼みが終わらない');
}
// 通し番号（order）は、どの頼みにも付く。順の確かめは test_core_memory_unsaved.cjs が見るので、ここでは外して比べる
const sent = (h) => h.posts(SAVE).map((r) => { const { order, ...body } = r.body; assert.equal(order.length, 2); return body; });
const lastMixer = (h) => h.mixers[h.mixers.length - 1];

// ---------- 条件 4 ----------
test('つまみを 10 回続けて動かす → 待ちの後に頼みは 1 回、中身は最後の値', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  for (let i = 0; i < 10; i++) { h.core.setGain('vocals', 0.9 - i * 0.05); await h.advance(50); }
  assert.equal(sent(h).length, 0, '待ちの間に送った');
  await h.advance(400);
  assert.equal(sent(h).length, 0, '待ちが終わる前に送った');
  await h.advance(200);
  const b = sent(h);
  assert.equal(b.length, 1);
  assert.deepEqual(b[0], { key: KEY_A, song: songOf({ vocals: 0.9 - 9 * 0.05 }) });
  assert.equal(h.net.pending('api/state').length <= 1, true);
});

test('値を変えた時の保存は post を通さない（epoch を進めず、状態の返事を捨てさせない）', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  h.core.setGain('vocals', 0.5);
  await h.advance(600);
  assert.equal(sent(h).length, 1);
  // 送っている間に出ている状態の問い合わせの返事は、捨てられない（post なら epoch が進み、その返事が古い扱いで捨てられる）
  await h.advance(h.pollMs);
  assert.equal(h.net.pending('api/state').length, 1);
  await h.core.setGain('drums', 0.5);
  await h.advance(600);
  await h.answer(st('R', { job: 1, name: 'renamed' }));
  assert.equal(h.view().name, 'renamed', '保存の送りが状態の返事を捨てさせた');
});

test('送り中に別の曲へ替わっても、順と中身が保たれる（X の値が、Y の値にまとめられて消えない）', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  h.core.setGain('vocals', 0.4); await h.advance(600);          // 1 件目が送り中（まだ答えない）
  h.core.setGain('drums', 0.3); await h.advance(600);           // 2 件目: 列に待つ
  await open(h, 2, mem(null, KEY_B));                           // 曲を離れる（X の分が列に入る）
  h.core.setGain('vocals', 0.5); h.core.flushMemory();          // Y の分も列に入る
  await ack(h);
  const b = sent(h);
  assert.deepEqual(b.map((x) => x.key), [KEY_A, KEY_A, KEY_B], JSON.stringify(b));
  assert.equal(b[0].song.gains.vocals, 0.4);
  assert.equal(b[1].song.gains.drums, 0.3);
  assert.equal(b[2].song.gains.vocals, 0.5);
  assert.equal(b[2].song.gains.drums, 1);
});

test('一時停止で待たずに 1 回／鳴らしている間は間隔ごと・止まると出ない／同じ中身は 2 回送らない', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  const m = lastMixer(h);
  h.core.seekSeconds(12);                       // 待ちの予約が出る
  assert.equal(h.core.play(), true);
  await h.advance(0);
  assert.equal(h.core.pause(), true);           // 待たずに 1 回（待ちの予約は消える）
  await settle();
  assert.equal(sent(h).length, 1);
  assert.equal(sent(h)[0].song.position_frame, 12 * RATE);
  await ack(h);
  await h.advance(700);                          // 消えた予約は出ない
  assert.equal(sent(h).length, 1);

  // 鳴らしている間: 5 秒ごと（位置が動いた時だけ。同じ中身は送らない）
  h.core.play(); await settle();
  await run(h, 1, 4750);
  assert.equal(sent(h).length, 1, '間隔の前に送った');
  m.pos = 20;
  await run(h, 1, 500);
  assert.equal(sent(h).length, 2);
  assert.equal(sent(h)[1].song.position_frame, 20 * RATE);
  await ack(h);
  await run(h, 1, 5000);                         // 位置が同じ → 送らない
  assert.equal(sent(h).length, 2, '同じ中身を送った');
  m.pos = 31;
  await run(h, 1, 5000);
  assert.equal(sent(h).length, 3);
  await ack(h);
  // 止まる（一時停止）→ その場で 1 回、その後は連鎖が止まって出ない
  m.pos = 33;
  h.core.pause(); await settle();
  assert.equal(sent(h).length, 4);
  assert.equal(sent(h)[3].song.position_frame, 33 * RATE);
  await ack(h);
  m.pos = 40;
  await run(h, 1, 12000);
  assert.equal(sent(h).length, 4, '止まった後に間隔の保存が出た');
});

test('同じ値を 2 度動かしても、頼みは 1 回', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  h.core.setGain('bass', 0.3); await h.advance(600); await ack(h);
  h.core.setGain('bass', 0.31); h.core.setGain('bass', 0.3); await h.advance(600); await ack(h);
  assert.equal(sent(h).length, 1);
});

test('送っている最中に次が来たら、送り終わった後に最新の値で 1 回（頼みを重ねない）', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  h.core.setGain('vocals', 0.4); await h.advance(600);
  assert.equal(h.net.pending(SAVE).length, 1);
  h.core.setGain('vocals', 0.3); await h.advance(600);
  h.core.setGain('vocals', 0.2); await h.advance(600);
  assert.equal(h.net.pending(SAVE).length, 1, '送っている最中に重ねて送った');
  await ack(h);
  const b = sent(h);
  assert.equal(b.length, 2);
  assert.equal(b[0].song.gains.vocals, 0.4);
  assert.equal(b[1].song.gains.vocals, 0.2);
});

test('全体の音量・繰り返しは、曲が無くても利用者が替えたら送る（替えるまで送らない）', async () => {
  const h = await bootSave();
  await h.poll(st('A', { memory: { key: null, prefs: { master: 0.8, repeat: false }, song: null } }));
  await h.advance(700);
  assert.equal(sent(h).length, 0, '触る前に送った');
  assert.equal(h.view().master, 0.8);
  h.core.setMasterGain(1.5); await h.advance(600);
  assert.deepEqual(sent(h), [{ prefs: { master: 1.5, repeat: false, repeat_mode: 'off' } }]);
  await ack(h);
  h.core.setRepeat(true); await h.advance(600);
  assert.deepEqual(sent(h)[1], { prefs: { master: 1.5, repeat: true, repeat_mode: 'one' } });
});

test('最初の返事より前に触った好みは、返事の後で（親の値と違えば）送る。それまで送らない', async () => {
  const h = await bootSave();
  h.core.setMasterGain(1.7);
  await h.advance(700);
  assert.equal(sent(h).length, 0, '好みを受ける前に送った');
  await h.poll(st('A', { memory: { key: null, prefs: { master: 0.8 }, song: null } }));
  await h.advance(600);
  assert.deepEqual(sent(h), [{ prefs: { master: 1.7, repeat: false, repeat_mode: 'off' } }]);
});

// ---------- 抱-2（致命）: 別の曲の値が付かない ----------
function saved(sentList, key) { return sentList.filter((b) => b.key === key && b.song); }
const allOne = (b) => PARTS.every((p) => b.song.gains[p] === 1 && b.song.muted[p] === false);

test('抱-2 a: 曲 X で音量を変え、待ちの間に曲 Y へ替える → X の鍵に変えた値が 1 回・100% の値はどの鍵にも届かない', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  h.core.setGain('drums', 0.2);
  h.core.toggleMute('bass');                      // ミュートも
  await h.advance(100);                           // 待ちの途中
  await open(h, 2, mem(null, KEY_B));            // 曲 Y へ（releaseSound が 4 パートを 100% へ戻す）
  await ack(h);
  await run(h, 2, 2000);
  await ack(h);
  const all = sent(h);
  const x = saved(all, KEY_A);
  assert.equal(x.length, 1, JSON.stringify(all));
  assert.equal(x[0].song.gains.drums, 0.2);
  assert.equal(x[0].song.muted.bass, true);
  assert.equal(all.filter((b) => b.song && allOne(b)).length, 0, '100% へ戻した値が届いた: ' + JSON.stringify(all));
  assert.equal(saved(all, KEY_B).length, 0, 'Y の鍵に届いた');
  assert.equal(all.length, 1);
});

test('抱-2 b: Y を読んでいる間（復元の前）は、何も届かない', async () => {
  const h = await bootSave();
  await open(h, 1, mem({ gains: { vocals: 0.6 } }, KEY_A));
  await h.poll(st('D', { job: 2, memory: mem(null, KEY_B) }));   // Y の読み込みが始まる（まだ終わらない）
  h.core.setGain('vocals', 0.1);                  // 読んでいる間に触る
  await ack(h);
  const n0 = sent(h).length;                     // 曲を離れる時の X の 1 回は在ってよい
  await run(h, 2, 3000).catch(() => {});         // 返事は D のまま来ない形でも、時間だけ進める
  await ack(h);
  const after = sent(h).slice(n0);
  assert.equal(after.length, 0, '読んでいる間に届いた: ' + JSON.stringify(after));
  assert.equal(saved(sent(h), KEY_B).length, 0);
});

test('抱-2 c: Y の復元の後、利用者が触るまで、Y の鍵に何も届かない（復元した値を送り直さない）。触れば Y の鍵に 1 回', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  await open(h, 2, mem({ gains: { vocals: 0.3, drums: 0.8, bass: 1, other: 1 }, muted: { other: true }, position_frame: 441000 }, KEY_B));
  assert.equal(h.view().gains.vocals, 0.3);
  await run(h, 2, 12000);
  await ack(h);
  assert.equal(saved(sent(h), KEY_B).length, 0, '復元した値を送り直した: ' + JSON.stringify(sent(h)));
  h.core.setGain('drums', 0.5); await h.advance(600);
  await ack(h);
  const y = saved(sent(h), KEY_B);
  assert.equal(y.length, 1);
  assert.equal(y[0].song.gains.vocals, 0.3);      // 復元した値のうえに、触った分だけ
  assert.equal(y[0].song.gains.drums, 0.5);
  assert.equal(y[0].song.muted.other, true);
  assert.equal(y[0].song.position_frame, 0);
});

test('抱-2 d: 鍵が無い曲（memory.key が null）では、曲の保存は届かず、好みだけ届く', async () => {
  const h = await bootSave();
  await open(h, 1, { key: null, prefs: {}, song: null });
  h.core.setGain('vocals', 0.2); h.core.toggleMute('drums'); h.core.seekSeconds(5);
  await h.advance(700); await ack(h);
  assert.equal(sent(h).length, 0, '鍵が無いのに曲の保存を送った');
  h.core.play(); await run(h, 1, 6000); h.core.pause(); await settle(); await ack(h);
  assert.equal(sent(h).length, 0);
  h.core.setMasterGain(0.5); await h.advance(600); await ack(h);
  assert.deepEqual(sent(h), [{ prefs: { master: 0.5, repeat: false, repeat_mode: 'off' } }]);
});

test('抱-2 e: 曲を閉じた後は、曲の保存が届かない（閉じる時の 1 回だけ）', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  h.core.setGain('vocals', 0.4);
  await h.poll(st('A'));                          // 曲を閉じる（選ぶ画面へ）
  await ack(h);
  assert.equal(saved(sent(h), KEY_A).length, 1);
  assert.equal(saved(sent(h), KEY_A)[0].song.gains.vocals, 0.4);
  h.core.setGain('vocals', 0.9);                  // 曲が無い時に触っても
  h.core.toggleMute('drums');
  await h.advance(700); await ack(h);
  await h.advance(12000).catch(() => {});
  assert.equal(sent(h).length, 1, JSON.stringify(sent(h)));
});

test('抱-2 f: 曲を替える時、clear の知らせ（stop など）でも 100% や位置 0 が古い鍵に付かない', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  const m = lastMixer(h);
  const origClear = m.clear.bind(m);
  m.clear = () => { origClear(); m.state = 'stopped'; m._emit('stop'); };   // clear が stop を知らせる部品
  h.core.seekSeconds(30); h.core.setGain('other', 0.25);
  await open(h, 2, mem(null, KEY_B));
  await ack(h);
  const x = saved(sent(h), KEY_A);
  assert.equal(x.length, 1, JSON.stringify(sent(h)));
  assert.equal(x[0].song.position_frame, 30 * RATE);
  assert.equal(x[0].song.gains.other, 0.25);
});

test('曲を替えて戻る（X → Y → X）: X の記録の続きを、前の値と比べて送る', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  h.core.setGain('vocals', 0.5); await h.advance(600); await ack(h);
  await open(h, 2, mem(null, KEY_B));
  await ack(h);
  await open(h, 3, mem({ gains: { vocals: 0.5, drums: 1, bass: 1, other: 1 } }, KEY_A));
  await run(h, 3, 6000); await ack(h);
  assert.equal(saved(sent(h), KEY_A).length, 1, JSON.stringify(sent(h)));   // 復元した値は送り直さない
  assert.equal(saved(sent(h), KEY_B).length, 0);
});

// ---------- 条件 11 の芯側 ----------
for (const mode of ['network', 'timeout', 'rejected', 'http500', 'badjson']) {
  test('保存の送りが失敗（' + mode + '）しても、操作が動き、画面に文が出ず、warn は 1 回', async () => {
    const h = await bootSave();
    await open(h, 1, mem(null));
    const v0 = h.view();
    h.core.setGain('vocals', 0.4); await h.advance(600);
    const q = h.net.pending(SAVE);
    assert.equal(q.length, 1);
    if (mode === 'network') q[0].fail();
    else if (mode === 'rejected') q[0].reply({ accepted: false });
    else if (mode === 'http500') q[0].reply({}, 500);
    else if (mode === 'badjson') q[0].badJson();
    else await run(h, 1, h.postMs + 500);
    await settle();
    // 失敗した中身は、また送れる（前に送った覚えを外してある）: 触らずに今の値をもう 1 回出すと、同じ中身がまた出る
    h.core.flushMemory(); await settle();
    const again = h.net.pending(SAVE).filter((r) => r.body.song && r.body.song.gains.vocals === 0.4 && r.body.song.gains.drums === 1);
    assert.equal(again.length, 1, '失敗した中身を送り直せない');
    again[0].reply({ accepted: true }); await settle();
    // 操作は今までどおり動く
    assert.equal(h.core.play(), true);
    assert.equal(h.core.pause(), true);
    h.core.setGain('drums', 0.7);
    assert.equal(h.view().gains.drums, 0.7);
    const v1 = h.view();
    const same = (v) => Object.assign({}, v, { gains: null, muted: null, transport: null });   // 音量・再生の形は操作で替わる。残りは同じ（文・押せるかも）
    assert.deepEqual(same(v1), same(v0));
    assert.equal(v1.message, null);
    assert.equal(v1.error, null);
    assert.equal(v1.notice, null);
    assert.equal(h.warns.filter((w) => w[0] === 'memory_save').length, 1);
    // 失敗した中身は、また送れる（覚えを外してある）
    await h.advance(600);
    const pending = h.net.pending(SAVE);
    assert.ok(pending.length >= 1);
    for (let i = 0; i < 6; i++) { h.net.pending(SAVE).forEach((r) => r.reply({ accepted: true })); await settle(); }
    assert.equal(h.warns.filter((w) => w[0] === 'memory_save').length, 1, 'warn が 2 回以上');
    assert.ok(sent(h).some((b) => b.song && b.song.gains.vocals === 0.4 && b.song.gains.drums === 0.7));
  });
}

// ---------- 抱-3 ----------
test('抱-3: 区間が在る・速さを変えても、送る位置は positionFrames() の値。区間は A と B の位置で載り、速さの項目は無い', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  const m = lastMixer(h);
  m.pos = 10; h.core.markA(); m.pos = 20; h.core.markB();
  assert.ok(h.core.getView().section || true);
  m.positionFrames = () => 777777;
  m.setSpeed = () => 'applied'; m.speed = 0.75;
  h.core.setGain('vocals', 0.6); await h.advance(600);
  const b = sent(h);
  assert.equal(b.length, 1);
  assert.equal(b[0].song.position_frame, 777777);
  assert.deepEqual(Object.keys(b[0]).sort(), ['key', 'song']);
  assert.deepEqual(Object.keys(b[0].song).sort(), ['gains', 'muted', 'position_frame', 'section']);
  assert.deepEqual(b[0].song.section, { start_frame: 10 * RATE, end_frame: 20 * RATE });
  assert.equal(JSON.stringify(b[0]).includes('speed'), false);
});

// ---------- 守りの確認 ----------
// 最初の返事に memory が無い間は、好みを送らない（親の好みを読めていないのに、画面の既定の値で上書きしない）。
// memory の在る返事が届いてから、好みを当て、利用者が替えた分だけ送る
test('memory が無い返事の間は、好みを触っても送らない。memory の在る返事の後で、親の値と違う分だけ送る', async () => {
  const h = await bootSave();
  await h.poll(st('A', {}));                      // 形は正しいが、memory の無い返事（古い親・壊れた返事）
  h.core.setMasterGain(1.5);
  await h.poll(st('A', {}));
  await h.advance(700);
  assert.equal(sent(h).length, 0, 'memory が無い間は、好みを送らない');
  await h.poll(st('A', { memory: { key: null, prefs: { repeat: true }, song: null } }));
  await h.advance(700);
  // 利用者が触った master は画面の値・触っていない repeat は親の値（true）のまま（既定の false で上書きしない）
  assert.deepEqual(sent(h), [{ prefs: { master: 1.5, repeat: true, repeat_mode: 'one' } }]);
  assert.equal(h.view().repeat, true);
});

// 位置が読めない時は、位置の項目を載せない（0 として送って、前の位置を消さない）
test('positionFrames() が数を返さない・投げる時、送る曲の分に position_frame が無い（音量は送る）', async () => {
  const h = await bootSave();
  await open(h, 1, mem({ position_frame: 44100 }, KEY_A));
  lastMixer(h).positionFrames = () => NaN;
  h.core.setGain('vocals', 0.4);
  await h.advance(700);
  const a = saved(sent(h), KEY_A);
  assert.equal(a.length, 1, JSON.stringify(sent(h)));
  assert.equal('position_frame' in a[0].song, false);
  assert.equal(a[0].song.gains.vocals, 0.4);
  await ack(h);
  lastMixer(h).positionFrames = () => { throw new Error('boom'); };
  h.core.setGain('vocals', 0.6);
  await h.advance(700);
  const b = saved(sent(h), KEY_A);
  assert.equal(b.length, 2, JSON.stringify(sent(h)));
  assert.equal('position_frame' in b[1].song, false);
});

// memory は在るが prefs が読めない（無い・null・配列）返事でも、好みを処理し終えた事にしない
test('prefs が読めない返事の間は、好みを送らない。読める返事の後で、親の値を当て、触った分だけ送る', async () => {
  for (const bad of [undefined, null, [], 'x', 5]) {
    const h = await bootSave();
    const m = { key: null, song: null };
    if (bad !== undefined) m.prefs = bad;
    await h.poll(st('A', { memory: m }));
    h.core.setMasterGain(1.5);
    await h.poll(st('A', { memory: m }));
    await h.advance(700);
    assert.equal(sent(h).length, 0, 'prefs が読めない間に送った: ' + JSON.stringify(bad));
    await h.poll(st('A', { memory: { key: null, prefs: { repeat: true }, song: null } }));
    await h.advance(700);
    assert.deepEqual(sent(h), [{ prefs: { master: 1.5, repeat: true, repeat_mode: 'one' } }], JSON.stringify(bad));
  }
});

// 送り待ちの頼みを、位置の読めなかった新しい頼みでまとめても、読めていた位置を消さない
test('送っている最中に、位置つきの頼みが待ち、その後に位置の読めない頼みが来る → 待ちの頼みは、前の位置を持ったまま送られる', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null, KEY_A));
  const mx = lastMixer(h);
  h.core.setGain('vocals', 0.9); await h.advance(700);       // 1 件目が出て、返事待ち（送っている最中）
  assert.equal(sent(h).length, 1);
  mx.pos = 12;                                                // 位置 12 秒
  h.core.setGain('vocals', 0.8); await h.advance(700);       // 2 件目は待ち行列へ（位置つき）
  mx.positionFrames = () => NaN;                              // 位置が読めなくなる
  h.core.setGain('vocals', 0.7); await h.advance(700);       // 3 件目は、2 件目とまとめられる
  await ack(h);
  const a = saved(sent(h), KEY_A);
  assert.equal(a.length, 2, JSON.stringify(sent(h)));
  assert.equal(a[1].song.gains.vocals, 0.7);
  assert.equal(a[1].song.position_frame, 12 * RATE, '読めていた位置が消えた');
});

// 位置が読めるか・読めないかが、復元の直後と保存の時で替わっただけでは、触っていない曲の値を送らない
// （位置の項目の有無の違いを、曲の値の変化と取り違えて、記録の無い曲に既定の値の記録を作らない）
for (const [name, atRestore, atLeave] of [
  ['復元の直後は読めない → 離れる時は読める', () => NaN, null],
  ['復元の直後は読める → 離れる時は読めない', null, () => NaN],
  ['復元の直後は読める → 離れる時は投げる', null, () => { throw new Error('boom'); }],
]) {
  test(name + '。触っていない曲を開いて、別の曲へ替えても、どの鍵にも曲の値が届かない', async () => {
    const h = await boot({
      onMixerMade: (m) => {
        m.seek = (f) => { m._c('seek', f); m.pos = f / m.rate; m._emit('seek'); };
        m.positionFrames = atRestore || (() => Math.round(m.pos * m.rate));
      },
    });
    await open(h, 1, mem(null, KEY_A));
    const mx = lastMixer(h);
    mx.positionFrames = atLeave || (() => Math.round(mx.pos * mx.rate));
    await open(h, 2, mem(null, KEY_B));
    await ack(h);
    await run(h, 2, 1500);
    await ack(h);
    assert.deepEqual(sent(h).filter((b) => b.song), [], JSON.stringify(sent(h)));
  });
}

test('flushMemory（pagehide の入口）: 待たずに今の値を 1 回。曲が無い時は何も送らない', async () => {
  const h = await bootSave();
  h.core.flushMemory(); await settle();
  assert.equal(sent(h).length, 0);
  await open(h, 1, mem(null));
  h.core.setGain('vocals', 0.45);
  h.core.flushMemory(); await settle();
  assert.equal(sent(h).length, 1);
  assert.equal(sent(h)[0].song.gains.vocals, 0.45);
});

test('dispose で待ち・連鎖が止まり、その後は何も送らない', async () => {
  const h = await bootSave();
  await open(h, 1, mem(null));
  h.core.play(); await settle();
  h.core.setGain('vocals', 0.45);
  h.core.dispose();
  assert.equal(h.timers.list.length, 0, '残ったタイマー: ' + h.timers.list.length);
  await h.advance(20000).catch(() => {});
  assert.equal(sent(h).length, 0);
});

test('音量を復元して頭から開くだけでは、保存の予約が出ない', async () => {
  const h = await bootSave();
  await open(h, 1, mem({ gains: { vocals: 0.5, drums: 1, bass: 1, other: 1 }, position_frame: 441000 }, KEY_A));
  assert.equal(h.core.getPosition().seconds, 0);
  await h.advance(700);
  assert.equal(sent(h).length, 0);
});
