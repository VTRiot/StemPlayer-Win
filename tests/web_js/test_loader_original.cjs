'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { Loader, makeWav, makeBuffer8 } = require('./support.cjs');

if (process.argv.includes('--original-name')) {
  process.stdout.write(JSON.stringify(Loader.ORIGINAL_NAME ?? null));
  return;
}

const base = '/tokenabc/';
const job = 7;
const metaUrl = base + 'stems/7/meta.json';
const wavUrl = base + 'stems/7/original.wav';
const meta = { kind: 'original', samples: 3 };
const sampleRate = 44100;
const gen = (frame, channel) => (frame + 1) * (channel ? -0.125 : 0.25);
const wav = makeWav({ frames: 3, sampleRate, gen });

function fixture(overrides = {}, controller = new AbortController()) {
  const urls = [];
  const buffers = [];
  const signal = controller.signal;
  const fetchFn = async (url, init) => {
    urls.push(url);
    assert.equal(init?.signal, signal);
    assert.ok(url === metaUrl || url === wavUrl, url);
    if (overrides[url]) return overrides[url]();
    return { status: 200, ok: true, json: async () => meta, arrayBuffer: async () => wav };
  };
  const makeBuffer = (frames, rate) => {
    const buffer = makeBuffer8(frames, rate);
    buffers.push(buffer);
    return buffer;
  };
  return { urls, buffers, load: async () => {
    assert.equal(typeof Loader.loadOriginal, 'function');
    return Loader.loadOriginal({ base, job, fetchFn, makeBuffer, signal });
  } };
}

test('D1 exports and stereo placement', async () => {
  const f = fixture();
  const result = await f.load();
  assert.equal(Loader.ORIGINAL_NAME, 'original.wav');
  assert.equal(Loader.ORIGINAL_PART, 'other');
  assert.deepEqual(f.urls, [metaUrl, wavUrl]);
  assert.deepEqual(f.buffers, [result.buffer]);
  assert.equal(result.frames, 3);
  assert.equal(result.sampleRate, sampleRate);
  assert.deepEqual(result.meta, meta);
  assert.equal(result.buffer.length, 3);
  assert.equal(result.buffer.sampleRate, sampleRate);
  assert.equal(result.buffer.numberOfChannels, 8);
  for (let channel = 0; channel < 8; channel++) {
    assert.deepEqual([...result.buffer.getChannelData(channel)],
      channel < 6 ? [0, 0, 0] : [0, 1, 2].map(frame => gen(frame, channel - 6)));
  }
});

for (const [label, data] of [
  ['kind', { ...meta, kind: 'stems' }],
  ...[undefined, null, 0, -1, 1.5, '3'].map(samples => ['samples ' + samples, { ...meta, samples }]),
]) {
  test('D1 bad metadata: ' + label, async () => {
    const f = fixture({ [metaUrl]: () => ({ status: 200, ok: true, json: async () => data }) });
    await assert.rejects(f.load(), { kind: 'bad_data', part: 'meta.json' });
    assert.deepEqual(f.urls, [metaUrl]);
  });
}

for (const [label, data] of [
  ['length mismatch', makeWav({ frames: 2, sampleRate })],
  ['invalid wave', new ArrayBuffer(4)],
  ['mono', makeWav({ frames: 3, sampleRate, channels: 1 })],
  ['PCM', makeWav({ frames: 3, sampleRate, format: 1, bits: 16 })],
]) {
  test('D1 bad WAV: ' + label, async () => {
    const f = fixture({ [wavUrl]: () => ({ status: 200, ok: true, arrayBuffer: async () => data }) });
    await assert.rejects(f.load(), { kind: 'bad_data', part: 'original' });
  });
}

for (const [url, part] of [[metaUrl, 'meta.json'], [wavUrl, 'original']]) {
  for (const [kind, response] of [
    ['not_found', () => ({ status: 404, ok: false })],
    ['http', () => ({ status: 503, ok: false })],
    ['network', () => { throw new TypeError('offline'); }],
  ]) {
    test('D1 ' + part + ' ' + kind, async () => {
      await assert.rejects(fixture({ [url]: response }).load(), { kind, part });
    });
  }
}

test('D1 cancelled before fetch', async () => {
  const controller = new AbortController();
  controller.abort();
  const f = fixture({}, controller);
  await assert.rejects(f.load(), { kind: 'cancelled', isCancelled: true });
  assert.deepEqual(f.urls, []);
});

// 読み込みの途中の取り消し
test('D1 cancelled after metadata and before WAV fetch', async () => {
  const controller = new AbortController();
  const f = fixture({ [metaUrl]: () => ({ status: 200, ok: true, json: async () => { controller.abort(); return meta; } }) }, controller);
  await assert.rejects(f.load(), { kind: 'cancelled', part: 'original', isCancelled: true });
  assert.deepEqual(f.urls, [metaUrl]);
});

test('D1 cancelled during WAV fetch', async () => {
  const controller = new AbortController();
  const f = fixture({ [wavUrl]: () => {
    controller.abort();
    throw controller.signal.reason;
  } }, controller);
  await assert.rejects(f.load(), { kind: 'cancelled', part: 'original', isCancelled: true });
});
