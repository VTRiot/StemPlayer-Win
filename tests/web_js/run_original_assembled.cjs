'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Core, FakeMixer, catalog } = require('./core_support.cjs');
const loader = require(process.env.STEMPLAYER_LOADER_PATH
  || path.resolve(__dirname, '../../app/web/loader.js'));
const sc = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const requests = [];
let mixer;
let loaded;
let step = 'selected';

async function loggedFetch(url, init) {
  const entry = { route: url.slice(sc.base.length), method: init?.method || 'GET',
    body: init?.body ? JSON.parse(init.body) : null };
  requests.push(entry);
  const response = await fetch(url, init);
  entry.status = response.status;
  if (entry.route.startsWith('api/')) entry.reply = await response.clone().json();
  return response;
}

// Node has no Web Audio output. Supply the same channel storage interface as AudioBuffer.
globalThis.AudioBuffer = class {
  constructor({ numberOfChannels, length }) {
    this.numberOfChannels = numberOfChannels;
    this.channels = Array.from({ length: numberOfChannels }, () => new Float32Array(length));
  }
  getChannelData(index) { return this.channels[index]; }
};

const core = Core.create({
  base: sc.base, loader, texts: catalog(), fetchFn: loggedFetch,
  createMixer(rate, opts) {
    mixer = new FakeMixer(rate, opts, []);
    const setSource = mixer.setSource.bind(mixer);
    mixer.setSource = (source) => { loaded = source; setSource(source); };
    return mixer;
  },
});

function write(name, value) {
  const dest = path.join(sc.out, name);
  fs.writeFileSync(dest + '.tmp', JSON.stringify(value));
  fs.renameSync(dest + '.tmp', dest);
}

async function until(predicate) {
  const deadline = Date.now() + sc.waitSec * 1000;
  while (!predicate()) {
    if (fs.existsSync(path.join(sc.out, 'abort'))) throw new Error('Parent aborted');
    if (Date.now() >= deadline) throw new Error('Stage deadline exceeded');
    await new Promise((resolve) => setTimeout(resolve, sc.pollMs));
  }
}

async function checkpoint(name, data) {
  step = name;
  write('snap_' + name, data);
  await until(() => fs.existsSync(path.join(sc.out, 'go_' + name)));
}

const posts = (name) => requests.filter((r) => r.method === 'POST' && r.route === 'api/' + name);
const view = () => core.getView();

async function run() {
  core.run();
  await until(() => view().state === 'S');
  step = 'loaded';
  await core.playOriginal();
  assert.equal(posts('play_original').length, 1);
  assert.equal(posts('play_original')[0].reply.accepted, true);
  await until(() => posts('load_report').some((r) => r.reply));
  const report = posts('load_report')[0];
  const prefix = 'stems/' + report.body.job + '/';
  const assets = requests.filter((r) => r.route.startsWith(prefix));
  assert.equal(report.body.ok, true, JSON.stringify(assets));
  assert.equal(report.reply.accepted, true);
  await until(() => view().state === 'R' && view().canPlay);
  const d = requests.findIndex((r) => r.route === 'api/state' && r.reply?.state === 'D'
    && r.reply.job === report.body.job && r.reply.source_kind === 'original');
  assert.ok(d >= 0 && d < requests.indexOf(assets[0]) && requests.indexOf(assets[1]) < requests.indexOf(report));
  assert.deepEqual(assets.map((r) => [r.route, r.method, r.status]),
    [[prefix + 'meta.json', 'GET', 200], [prefix + 'original.wav', 'GET', 200]]);
  const { screen, sourceKind, canMix, exportBlock } = view();
  assert.deepEqual({ screen, sourceKind, canMix, exportBlock },
    { screen: 'main', sourceKind: 'original', canMix: false, exportBlock: 'no_stems' });
  assert.deepEqual(mixer.gains, { vocals: 1, drums: 1, bass: 1, other: 1 });
  assert.equal(loaded.buffer.numberOfChannels, 8);
  for (let c = 0; c < 6; c++) {
    assert.equal(loaded.buffer.getChannelData(c).length, loaded.frames);
    assert.ok(loaded.buffer.getChannelData(c).every((sample) => sample === 0), 'channel ' + c);
  }
  await checkpoint('loaded', {
    frames: loaded.frames,
    left: Array.from(loaded.buffer.getChannelData(6)),
    right: Array.from(loaded.buffer.getChannelData(7)),
  });

  step = 'mix_blocked';
  let start = mixer.calls.length;
  assert.equal(core.setGain('vocals', 0.5), false);
  assert.equal(core.toggleMute('other'), false);
  core.flushMemory();
  assert.deepEqual(mixer.calls.slice(start), []);
  assert.equal(posts('memory_save').length, 0);
  await checkpoint('mix_blocked', {});

  step = 'controls';
  start = mixer.calls.length;
  core.setMasterGain(1.5);
  assert.equal(core.play(), true);
  assert.equal(core.seekSeconds(0.5), true);
  core.setRepeat(true);
  core.flushMemory();
  assert.deepEqual(mixer.calls.slice(start),
    [['setMasterGain', 1.5], ['play'], ['seekSeconds', 0.5], ['setRepeat', true]]);
  await until(() => posts('memory_save').some((r) => r.reply?.accepted === true));
  await checkpoint('controls', {});

  step = 'export_blocked';
  assert.equal(core.openExport(), false);
  assert.equal(view().exportDialog, false);

  step = 'reselected';
  await core.backToSelect();
  assert.equal(posts('reselect').length, 1);
  assert.equal(posts('reselect')[0].reply.accepted, true);
  await until(() => view().state === 'S' && view().screen === 'select');
  assert.equal(view().canPlay, false);
  assert.equal(mixer.state, 'empty');
  assert.ok(mixer.calls.some(([call]) => call === 'clear'));
  for (const name of ['start', 'pick', 'export_pick', 'export_start']) {
    assert.deepEqual(posts(name), [], name);
  }
  await checkpoint('reselected', {});
}

run().catch((error) => {
  write('failure', { step, error: error.message, report: posts('load_report')[0], requests });
  process.exitCode = 1;
}).finally(() => core.dispose());
