// loader.js の窓なしの試験（M3-B2）。取り出しは fetch の模型、入れ物は getChannelData を持つ模型。
// 実機の AudioBuffer・本物の配信口からの取り出しは、M3-B4 の実機の確認と M4 の自己試験が見る。
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Loader, cfg, makeWav, rampWav, rampValue, makeBuffer8, RIGHT_RATIO } = require('./support.cjs');

const C = cfg();
const SR = C.sample_rate;
const N = C.synth_frames;
const BASE = '/tokenabc/';
const JOB = 7;
const NAMES = ['meta.json', 'vocals.wav', 'drums.wav', 'bass.wav', 'other.wav'];

// 5 ファイルを返す fetch の模型。overrides[名前] = 返事を替える関数か値
function fakeFetch(overrides, calls) {
  const files = { 'meta.json': JSON.stringify({ samples: N }) };
  Loader.PARTS.forEach((nm, p) => { files[nm + '.wav'] = rampWav(p, N, SR); });
  return async (url, init) => {
    calls.push({ url, init });
    const name = url.split('/').pop();
    const ov = overrides ? overrides[name] : undefined;
    if (typeof ov === 'function') return ov(files[name], url, init);
    const body = ov !== undefined ? ov : files[name];
    return {
      status: 200, ok: true,
      arrayBuffer: async () => body, json: async () => JSON.parse(body),
    };
  };
}
const status = (code) => () => ({ status: code, ok: code >= 200 && code < 300, arrayBuffer: async () => new ArrayBuffer(0), json: async () => ({}) });

async function failure(promise) {
  try { await promise; } catch (e) { return e; }
  assert.fail('失敗するはずが成功した');
}

test('正常: 8 チャンネルに、パート p の左右がチャンネル 2p・2p+1 として詰まる。meta.json を先に、続けて 4 本を順に取る', async () => {
  const calls = [];
  const r = await Loader.loadStems({ base: BASE, job: JOB, fetchFn: fakeFetch(null, calls), makeBuffer: makeBuffer8 });
  assert.deepEqual(calls.map((c) => c.url), NAMES.map((n) => BASE + 'stems/' + JOB + '/' + n));
  assert.equal(r.frames, N);
  assert.equal(r.sampleRate, SR);
  assert.equal(r.buffer.numberOfChannels, 8);
  for (let p = 0; p < 4; p++) {
    const L = r.buffer.getChannelData(2 * p); const R = r.buffer.getChannelData(2 * p + 1);
    for (const n of [0, 1, 127, 128, 12345, N - 1]) {
      assert.equal(L[n], rampValue(n, p), 'パート ' + p + ' 左 n=' + n);
      assert.equal(R[n], rampValue(n, p) / RIGHT_RATIO, 'パート ' + p + ' 右 n=' + n);
    }
  }
});

test('親へ何も送らない: 取り出しはすべて GET（init に method・body が無い）で、配信口の stems/ の下だけ', async () => {
  const calls = [];
  await Loader.loadStems({ base: BASE, job: JOB, fetchFn: fakeFetch(null, calls), makeBuffer: makeBuffer8 });
  for (const c of calls) {
    assert.ok(c.url.startsWith(BASE + 'stems/' + JOB + '/'));
    assert.ok(!c.init || (c.init.method === undefined && c.init.body === undefined));
  }
});

test('H27: 取り出しが 404 のとき、どの 1 本でも kind=not_found（isNotFound）。ほかの失敗とは別の種類で、それ以降は取りに行かない', async () => {
  for (let i = 0; i < NAMES.length; i++) {
    const calls = [];
    const err = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8,
      fetchFn: fakeFetch({ [NAMES[i]]: status(404) }, calls) }));
    assert.ok(err instanceof Loader.LoadError);
    assert.equal(err.kind, 'not_found', NAMES[i]);
    assert.equal(err.isNotFound, true);
    assert.equal(err.status, 404);
    assert.equal(calls.length, i + 1, '失敗した所で止まる');
  }
});

test('404 以外の返事は http・つながらないは network・どちらも not_found ではない', async () => {
  const e500 = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8,
    fetchFn: fakeFetch({ 'drums.wav': status(500) }, []) }));
  assert.equal(e500.kind, 'http'); assert.equal(e500.status, 500); assert.equal(e500.part, 'drums'); assert.equal(e500.isNotFound, false);
  const eNet = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8,
    fetchFn: fakeFetch({ 'bass.wav': () => { throw new TypeError('Failed to fetch'); } }, []) }));
  assert.equal(eNet.kind, 'network'); assert.equal(eNet.isNotFound, false);
  const eCut = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8,
    fetchFn: fakeFetch({ 'other.wav': () => ({ status: 200, ok: true, arrayBuffer: async () => { throw new TypeError('network error'); } }) }, []) }));
  assert.equal(eCut.kind, 'network');
});

test('壊れた中身は bad_data（404 とは別）: RIFF でない・短い・形式違い・途中で切れた・長さが合わない', async () => {
  const cases = {
    'not riff': new ArrayBuffer(64),
    'too short': new ArrayBuffer(4),
    // 形式だけが違い、データの大きさは float32 ステレオ N フレームと同じ（長さの食い違いでは見つからない形）
    'int16 stereo': makeWav({ frames: 2 * N, sampleRate: SR, format: 1, bits: 16, gen: () => 0.25 }),
    'float32 mono': makeWav({ frames: 2 * N, sampleRate: SR, channels: 1 }),
    'truncated': rampWav(1, N, SR, { truncateBy: 100 }),
    'wrong length': rampWav(1, N - 1, SR),
  };
  for (const [label, body] of Object.entries(cases)) {
    const err = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8,
      fetchFn: fakeFetch({ 'drums.wav': body }, []) }));
    assert.equal(err.kind, 'bad_data', label);
    assert.equal(err.isNotFound, false);
    assert.equal(err.part, 'drums', label);
  }
});

test('meta.json の長さと合わない・サンプルレートが 1 本目と違う・meta が壊れている・samples が無い、は bad_data', async () => {
  const bad = async (overrides) => failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8, fetchFn: fakeFetch(overrides, []) }));
  assert.equal((await bad({ 'meta.json': JSON.stringify({ samples: N + 1 }) })).kind, 'bad_data');
  assert.equal((await bad({ 'meta.json': '{not json' })).kind, 'bad_data');
  assert.equal((await bad({ 'meta.json': JSON.stringify({}) })).kind, 'bad_data');
  assert.equal((await bad({ 'meta.json': JSON.stringify({ samples: 0 }) })).kind, 'bad_data');
  assert.equal((await bad({ 'bass.wav': rampWav(2, N, SR + 1) })).kind, 'bad_data');
});

test('cancelled: 始める前に中止・途中で中止のどちらも kind=cancelled（isCancelled）。中止の後は取りに行かない', async () => {
  const c1 = new AbortController(); c1.abort();
  const calls1 = [];
  const e1 = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8, signal: c1.signal, fetchFn: fakeFetch(null, calls1) }));
  assert.equal(e1.kind, 'cancelled'); assert.equal(e1.isCancelled, true); assert.equal(calls1.length, 0);

  const c2 = new AbortController();
  const calls2 = [];
  const inner = fakeFetch(null, calls2);
  const fetchFn = async (url, init) => { const r = await inner(url, init); if (url.endsWith('drums.wav')) c2.abort(); return r; };
  const e2 = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8, signal: c2.signal, fetchFn }));
  assert.equal(e2.kind, 'cancelled');
  assert.equal(calls2.length, 3, 'drums.wav を取った所で中止 → 次（bass）は取りに行かない');

  // fetch 自身が中止で投げた場合も cancelled（network ではない）
  const c3 = new AbortController();
  const e3 = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8, signal: c3.signal,
    fetchFn: async () => { c3.abort(); throw new DOMException('aborted', 'AbortError'); } }));
  assert.equal(e3.kind, 'cancelled');
});

test('最後の 1 本を取った後で中止しても、成功の値を返さない（捨てたものは返さない）', async () => {
  const c = new AbortController();
  const inner = fakeFetch(null, []);
  const fetchFn = async (url, init) => {
    const r = await inner(url, init);
    if (url.endsWith('other.wav')) { return Object.assign({}, r, { arrayBuffer: async () => { const b = await r.arrayBuffer(); c.abort(); return b; } }); }
    return r;
  };
  const err = await failure(Loader.loadStems({ base: BASE, job: JOB, makeBuffer: makeBuffer8, signal: c.signal, fetchFn }));
  assert.equal(err.kind, 'cancelled');
});

test('parseWav: 拡張形式（0xFFFE）・データの位置が 4 の倍数でない WAV（コピー経由）も読める。宣言より短いデータは bad_data', () => {
  const ext = Loader.parseWav(makeWav({ frames: 10, sampleRate: SR, format: 0xFFFE, gen: (n, c) => n + c * 100 }));
  assert.equal(ext.frames, 10); assert.equal(ext.samples[0], 0); assert.equal(ext.samples[1], 100); assert.equal(ext.samples[18], 9);
  const odd = Loader.parseWav(makeWav({ frames: 10, sampleRate: SR, extraChunkBytes: 1, gen: (n, c) => n + c * 100 }));
  assert.notEqual(odd.dataOffset % 4, 0);
  assert.equal(odd.frames, 10); assert.equal(odd.samples[2], 1); assert.equal(odd.samples[3], 101);
  assert.throws(() => Loader.parseWav(makeWav({ frames: 10, sampleRate: SR, declaredExtra: 8 })), (e) => e.kind === 'bad_data');
  assert.throws(() => Loader.parseWav(makeWav({ frames: 10, sampleRate: SR, trimData: 4 })), (e) => e.kind === 'bad_data',
                'データの大きさがフレームの整数倍でない');
  assert.throws(() => Loader.parseWav('x'), TypeError);
});

test('fillChannels: 左右を分ける。長さが合わなければ RangeError', () => {
  const s = Float32Array.from([1, 10, 2, 20, 3, 30]);
  const L = new Float32Array(3); const R = new Float32Array(3);
  Loader.fillChannels(s, 3, L, R);
  assert.deepEqual(Array.from(L), [1, 2, 3]); assert.deepEqual(Array.from(R), [10, 20, 30]);
  assert.throws(() => Loader.fillChannels(s, 4, L, R), RangeError);
  assert.throws(() => Loader.fillChannels(s, 3, new Float32Array(2), R), RangeError);
});

test('stemUrl: 10 進の整数の番号と、決まった形の名前だけ。上の階へ抜ける形・base の末尾の / 無しは TypeError', () => {
  assert.equal(Loader.stemUrl('/a/', 3, 'vocals.wav'), '/a/stems/3/vocals.wav');
  for (const bad of [-1, 1.5, '1', NaN, null]) assert.throws(() => Loader.stemUrl('/a/', bad, 'vocals.wav'), TypeError);
  for (const bad of ['../x', 'a/b', 'A.wav', '', 'a b']) assert.throws(() => Loader.stemUrl('/a/', 1, bad), TypeError);
  assert.throws(() => Loader.stemUrl('/a', 1, 'vocals.wav'), TypeError);
});

test('部品の定義: PARTS は 4 つ・8 チャンネル', () => {
  assert.deepEqual(Loader.PARTS, ['vocals', 'drums', 'bass', 'other']);
  assert.equal(Loader.TOTAL_CHANNELS, 8);
});
