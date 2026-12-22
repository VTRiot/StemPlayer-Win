// 音量と再生位置の復元（P2-5 段 C）の窓なしの試験。ui_core.js を node で読み、模型の親・部品で動かす（pytest から回す）。
// core_support.cjs は書き換えない: 模型の部品に足りない seek(frame)・positionFrames は、ここで部品の持ち物へ足す。
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('./core_support.cjs');
const { boot, st, Core, settle } = S;

const RATE = 44100;
const FRAMES = RATE * 100;                       // 100 秒の曲（閾値 3 秒より十分長い）
const KEY_A = 'a'.repeat(64);
const KEY_B = 'b'.repeat(64);
const MARGIN_FRAMES = Math.round(Core.DEFAULTS.memoryEndMarginSec * RATE);
const LAST_OK = FRAMES - MARGIN_FRAMES - 1;      // 閾値の 1 フレーム手前
const EDGE = FRAMES - MARGIN_FRAMES;             // 閾値ちょうど

function loadedOf() { return { buffer: {}, frames: FRAMES, sampleRate: RATE, meta: {} }; }
function mem(song, key, prefs) { return { key: key === undefined ? KEY_A : key, prefs: prefs || {}, song: song === undefined ? null : song }; }

// 部品へ seek(frame) を足す。呼ばれた時点の load_report の POST の数も記録する（復元が load_report より前か）
async function bootMem(o) {
  const ref = {};
  const h = await boot(Object.assign({
    onMixerMade: (m) => {
      m.atReport = [];
      const origSetGain = m.setGain.bind(m);
      m.setGain = (p, v) => { m.atReport.push(['setGain', p, ref.h.net.all('api/load_report').length]); origSetGain(p, v); };
      m.seek = (f) => { m._c('seek', f); m.atReport.push(['seek', f, ref.h.net.all('api/load_report').length]); m.pos = f / m.rate; m._emit('seek'); };
      m.positionFrames = () => Math.round(m.pos * m.rate);
    },
  }, o || {}));
  ref.h = h;
  return h;
}

// 曲を開く（D の返事 → 読み込み成功 → load_report に返事 → R）。memory は D の返事に載せる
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
const lastMixer = (h) => h.mixers[h.mixers.length - 1];
// 最後の setSource より後に、部品が受けた呼び出し（復元の分）
function afterSetSource(m) {
  let i = -1;
  m.calls.forEach((c, n) => { if (c[0] === 'setSource') i = n; });
  return m.calls.slice(i + 1);
}

// ---------- 条件 1: 曲を開くと保存の値。自動では鳴らさない。load_report より前 ----------
test('曲を開くと、保存の音量・ミュート・位置になる。play は呼ばれない。load_report より前に当たる', async () => {
  const h = await bootMem();
  await open(h, 1, mem({ gains: { vocals: 0.5, drums: 0.25, bass: 1, other: 0.75 }, muted: { drums: true }, position_frame: 441000, seq: 3 }));
  const v = h.view();
  assert.deepEqual(v.gains, { vocals: 0.5, drums: 0.25, bass: 1, other: 0.75 });
  assert.deepEqual(v.muted, { vocals: false, drums: true, bass: false, other: false });
  assert.equal(v.screen, 'main');
  const m = lastMixer(h);
  const calls = afterSetSource(m);
  assert.ok(!m.calls.some((c) => c[0] === 'play'), 'play が呼ばれた');
  assert.equal(m.state, 'stopped');
  // 部品へ渡った音量（boot の曲線は乗数 1。ミュートは 0）
  assert.equal(m.gains.vocals, 0.5);
  assert.equal(m.gains.drums, 0);
  assert.equal(m.gains.other, 0.75);
  assert.deepEqual(calls.filter((c) => c[0] === 'seek'), [['seek', 441000]]);
  assert.equal(m.positionFrames(), 441000);
  // 復元の呼び出しは、すべて load_report の POST が出る前（0 件の時）
  assert.ok(m.atReport.length >= 5);
  const restoreSide = m.atReport.slice(-5);
  assert.ok(restoreSide.every((e) => e[2] === 0), JSON.stringify(restoreSide));
  assert.equal(h.posts('api/load_report').length, 1);
});

// ---------- 条件 2: 保存なしの親・記録なし ----------
test('memory が無い返事・song が null・鍵なしでは、今の動きのまま（部品への復元の呼び出しが無い）', async () => {
  for (const memory of [undefined, null, 5, 'x', [], mem(null), { key: null, prefs: {}, song: { gains: { vocals: 0.1 } } }, { prefs: {}, song: {} }]) {
    const h = await bootMem();
    await open(h, 1, memory);
    const v = h.view();
    assert.deepEqual(v.gains, { vocals: 1, drums: 1, bass: 1, other: 1 }, JSON.stringify(memory));
    assert.deepEqual(v.muted, { vocals: false, drums: false, bass: false, other: false });
    assert.equal(v.screen, 'main');
    const calls = afterSetSource(lastMixer(h));
    assert.deepEqual(calls, [], JSON.stringify(memory));
    assert.equal(h.warns.length, 0);
  }
});

// ---------- 条件 3: 起動時の好み ----------
test('起動して最初の返事の好み（全体の音量・繰り返し）が当たる。曲なしの状態（A）でも当たる', async () => {
  const h = await bootMem();
  await h.poll(st('A', { memory: mem(null, null, { master: 1.5, repeat: true }) }));
  const v = h.view();
  assert.equal(v.master, 1.5);
  assert.equal(v.repeat, true);
  // 曲を開くと、部品へ渡る（部品を作る時に好みが渡される）
  await open(h, 1, mem(null, KEY_A, { master: 0.2, repeat: false }));   // 2 回目以降の好みは当てない
  assert.equal(h.view().master, 1.5);
  assert.equal(h.view().repeat, true);
  const m = lastMixer(h);
  assert.equal(m.master, 1.5);
  assert.ok(m.calls.some((c) => c[0] === 'setRepeat' && c[1] === true));
});

test('芯を作り直しても、前の保存の好みになる（起動の模型）', async () => {
  const prefs = { master: 0.75, repeat: true };
  const a = await bootMem();
  await a.poll(st('S', { memory: mem(null, null, prefs) }));
  a.core.dispose();
  const b = await bootMem();
  assert.equal(b.view().master, 1);      // 返事が来る前は既定
  await b.poll(st('S', { memory: mem(null, null, prefs) }));
  assert.equal(b.view().master, 0.75);
  assert.equal(b.view().repeat, true);
});

test('利用者が先に触った項目には、好みを当てない（触っていない方だけ当たる）', async () => {
  const h = await bootMem();
  h.core.setMasterGain(0.4);
  await h.poll(st('S', { memory: mem(null, null, { master: 1.5, repeat: true }) }));
  assert.equal(h.view().master, 0.4);
  assert.equal(h.view().repeat, true);
  const g = await bootMem();
  g.core.setRepeat(false);
  await g.poll(st('S', { memory: mem(null, null, { master: 1.5, repeat: true }) }));
  assert.equal(g.view().repeat, false);
  assert.equal(g.view().master, 1.5);
});

test('好みは最初の、形の正しい返事の 1 回だけ。失敗・形の悪い返事は数えない。あとで届いた値は当てない', async () => {
  const h = await bootMem();
  await h.failOne('network');
  await h.failOne({ state: 'Z' });
  assert.equal(h.view().master, 1);
  await h.poll(st('S', { memory: mem(null, null, { master: 1.25 }) }));
  assert.equal(h.view().master, 1.25);
  await h.poll(st('S', { memory: mem(null, null, { master: 0.5, repeat: true }) }));
  assert.equal(h.view().master, 1.25);
  assert.equal(h.view().repeat, false);
});

test('好みの範囲外・型違いは、その項目だけ捨てる', async () => {
  const h = await bootMem();
  await h.poll(st('S', { memory: { key: null, prefs: { master: 5, repeat: 'yes' }, song: null } }));
  assert.equal(h.view().master, 1);
  assert.equal(h.view().repeat, false);
  const g = await bootMem();
  await g.poll(st('S', { memory: { key: null, prefs: { master: 'x', repeat: true }, song: null } }));
  assert.equal(g.view().master, 1);
  assert.equal(g.view().repeat, true);
});

// ---------- 条件 7: 位置の境目 ----------
test('restoreFrame: 閾値ちょうど → 頭、1 フレーム手前 → その位置', () => {
  assert.equal(Core.restoreFrame(EDGE, FRAMES, RATE, 3), 0);
  assert.equal(Core.restoreFrame(LAST_OK, FRAMES, RATE, 3), LAST_OK);
  assert.equal(Core.restoreFrame(EDGE + 1, FRAMES, RATE, 3), 0);
  assert.equal(Core.restoreFrame(0, FRAMES, RATE, 3), 0);
  assert.equal(Core.restoreFrame(1, FRAMES, RATE, 3), 1);
});

test('restoreFrame: 曲の長さ以上・負・小数・文字列・真偽・数でない → 頭', () => {
  for (const bad of [FRAMES, FRAMES + 1, FRAMES * 2, -1, -1000, 1.5, 100.0001, '100', '', true, false, null, undefined, NaN, Infinity, {}, []]) {
    assert.equal(Core.restoreFrame(bad, FRAMES, RATE, 3), 0, String(bad));
  }
  assert.equal(Core.restoreFrame(100, 0, RATE, 3), 0);
  assert.equal(Core.restoreFrame(100, 1.5, RATE, 3), 0);
});

test('位置の境目が、曲を開く流れでも効く（閾値ちょうどは動かさない・1 フレーム手前は動かす）', async () => {
  const at = async (frame) => {
    const h = await bootMem();
    await open(h, 1, mem({ position_frame: frame }));
    return lastMixer(h).calls.filter((c) => c[0] === 'seek').map((c) => c[1]);
  };
  assert.deepEqual(await at(EDGE), []);
  assert.deepEqual(await at(LAST_OK), [LAST_OK]);
  assert.deepEqual(await at(FRAMES), []);
  assert.deepEqual(await at(FRAMES + 5), []);
  assert.deepEqual(await at(0), []);
  // 数でない・負・小数・文字列・真偽は、画面の側の検査で項目ごと捨てる（頭のまま）
  for (const bad of [-1, 1.5, '441000', true, null]) assert.deepEqual(await at(bad), [], String(bad));
});

test('normalize: memory の形の悪い項目だけ捨てる（返事の全体は捨てない）', () => {
  const n = (memory) => Core.normalize({ state: 'A', memory });
  const ok = n({ key: KEY_A.toUpperCase(), prefs: { master: 2, repeat: false }, song: { position_frame: 5, seq: 2 } });
  assert.equal(ok.memory.key, KEY_A);                      // 小文字に揃える
  assert.deepEqual(ok.memory.prefs, { master: 2, repeat: false });
  assert.deepEqual(ok.memory.song, { position_frame: 5, seq: 2 });
  for (const bad of ['5', -1, 1.5, true, null, [], {}]) {
    const r = n({ key: KEY_A, song: { position_frame: bad } });
    assert.notEqual(r, null, '返事の全体を捨てた');
    assert.equal(r.memory.song.position_frame, undefined, String(bad));
  }
  assert.equal(n(undefined).memory, null);
  assert.equal(n('x').memory, null);
  assert.equal(n([]).memory, null);
  assert.notEqual(n(7), null);
});

// ---------- 条件 8: 画面の側 ----------
test('曲が替わって返事の鍵が替わったら、前の曲の記録を当てない。パートの音量は 100% に戻る', async () => {
  const h = await bootMem();
  await open(h, 1, mem({ gains: { vocals: 0.3 }, muted: { bass: true }, position_frame: 1000 }, KEY_A));
  assert.equal(h.view().gains.vocals, 0.3);
  await open(h, 2, mem(null, KEY_B));
  assert.deepEqual(h.view().gains, { vocals: 1, drums: 1, bass: 1, other: 1 });
  assert.deepEqual(h.view().muted, { vocals: false, drums: false, bass: false, other: false });
  assert.equal(lastMixer(h).positionFrames(), 0);
  // 鍵なしの曲にも付かない
  await open(h, 3, mem({ gains: { vocals: 0.1 } }, null));
  assert.equal(h.view().gains.vocals, 1);
});

test('song の項目が一部だけの時は、在る項目だけ当てる。範囲外・型違いの項目は捨てる', async () => {
  const h = await bootMem();
  await open(h, 1, mem({ gains: { bass: 0.3, vocals: 2, drums: 'x', other: -0.1 }, muted: 7 }));
  assert.deepEqual(h.view().gains, { vocals: 1, drums: 1, bass: 0.3, other: 1 });
  const calls = afterSetSource(lastMixer(h));
  assert.deepEqual(calls, [['setGain', 'bass', 0.3]]);
  const g = await bootMem();
  await open(g, 1, mem({ muted: { other: true, vocals: 'no' }, gains: 'x', position_frame: 'x' }));
  assert.deepEqual(g.view().muted, { vocals: false, drums: false, bass: false, other: true });
  assert.deepEqual(afterSetSource(lastMixer(g)), [['setGain', 'other', 0]]);
});

test('鍵が 64 桁の 16 進でない・songが辞書でない時は復元しない', async () => {
  for (const memory of [{ key: 'xyz', prefs: {}, song: { gains: { vocals: 0.1 } } }, { key: KEY_A, prefs: {}, song: 'x' }, { key: KEY_A, prefs: 3, song: [] }]) {
    const h = await bootMem();
    await open(h, 1, memory);
    assert.equal(h.view().gains.vocals, 1);
    assert.deepEqual(afterSetSource(lastMixer(h)), []);
  }
});

test('同じ曲で、読み込み中に届いた最新の返事の記録を使う。鍵が食い違えば当てない', async () => {
  const h = await bootMem();
  await h.poll(st('D', { job: 1, memory: mem({ gains: { vocals: 0.2 } }, KEY_A) }));
  await h.poll(st('D', { job: 1, memory: mem({ gains: { vocals: 0.4 } }, KEY_A) }));
  h.loader.calls.filter((x) => !x.settled)[0].ok(loadedOf()); await settle();
  assert.equal(h.view().gains.vocals, 0.4);
  const g = await bootMem();
  await g.poll(st('D', { job: 1, memory: mem({ gains: { vocals: 0.2 } }, KEY_A) }));
  await g.poll(st('D', { job: 1, memory: mem({ gains: { vocals: 0.4 } }, KEY_B) }));
  g.loader.calls.filter((x) => !x.settled)[0].ok(loadedOf()); await settle();
  assert.equal(g.view().gains.vocals, 1);
});

// ---------- 抱-1: 復元の最中が見分けられる ----------
test('復元の最中は isRestoring が真。部品の知らせ transport:seek がその間に出る。済めば偽', async () => {
  const h = await bootMem();
  const seen = [];
  h.core.subscribe((reason) => seen.push([reason, h.core.isRestoring()]));
  assert.equal(h.core.isRestoring(), false);
  await open(h, 1, mem({ gains: { vocals: 0.5 }, position_frame: 441000 }));
  const seeks = seen.filter((e) => e[0] === 'transport:seek');
  assert.equal(seeks.length, 1);
  assert.equal(seeks[0][1], true, '復元の seek の知らせが、復元の最中と見分けられない');
  assert.equal(h.core.isRestoring(), false);
  // 利用者の操作は、復元ではない
  seen.length = 0;
  h.core.seekSeconds(5);
  assert.ok(seen.every((e) => e[1] === false));
});

test('復元は利用者の「触った」印を立てない（好みは最初の返事で当たったまま。曲の復元の後に届く好みは当たらない仕様）', async () => {
  const h = await bootMem();
  await open(h, 1, mem({ gains: { vocals: 0.5 }, position_frame: 441000 }, KEY_A, { master: 1.5 }));
  assert.equal(h.view().master, 1.5);                // 触った印が立っていなくても、最初の返事で当たる
  assert.equal(h.view().gains.vocals, 0.5);
  h.core.setMasterGain(0.6);                         // 利用者の操作はそのまま通る
  assert.equal(h.view().master, 0.6);
});

test('復元の部品の失敗は、読み込みを失敗にしない（画面は main）', async () => {
  const h = await bootMem({
    onMixerMade: (m) => { m.seek = () => { throw new Error('seek_failed'); }; m.positionFrames = () => 0; },
  });
  await open(h, 1, mem({ position_frame: 441000, gains: { vocals: 0.5 } }));
  assert.equal(h.view().screen, 'main');
  assert.ok(h.warns.some((w) => w[0] === 'restore_seek'));
});

// ---------- 段 D で足す: 曲線の乗数が 1 でない芯（設定を省いた既定 = 乗数 2）。上の件は乗数 1 だけで見ていた ----------
test('乗数 2 の芯: 復元した音量は、曲線を通した値で部品へ渡る（位置 0.5 → 0.25）。画面の値は位置のまま', async () => {
  const h = await bootMem({ omitConfig: true });
  assert.equal(Core.DEFAULTS.gainCurvePower, 2);
  await open(h, 1, mem({ gains: { vocals: 0.5, drums: 1, bass: 0, other: 0.8 }, muted: { drums: true } }));
  const m = lastMixer(h);
  assert.equal(h.view().gains.vocals, 0.5);
  assert.equal(m.gains.vocals, 0.25);
  assert.equal(m.gains.drums, 0);                    // ミュートは 0
  assert.equal(m.gains.bass, 0);
  assert.ok(Math.abs(m.gains.other - 0.64) < 1e-12);
});

test('乗数 2 の芯: 起動時の好みの全体の音量も曲線を通る（0.5 → 0.25。100% を超える側は位置のまま）', async () => {
  const h = await bootMem({ omitConfig: true });
  await open(h, 1, mem(null, KEY_A, { master: 0.5 }));
  assert.equal(h.view().master, 0.5);
  assert.equal(lastMixer(h).master, 0.25);
  const h2 = await bootMem({ omitConfig: true });
  await open(h2, 1, mem(null, KEY_A, { master: 1.5 }));
  assert.equal(h2.view().master, 1.5);
  assert.equal(lastMixer(h2).master, 1.5);
});
