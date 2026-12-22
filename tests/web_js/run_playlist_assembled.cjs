'use strict';

// Invoked through node_guard by test_playlist_assembled.py. Only the DOM and
// audio output are simulated. The core, renderer, WAV loader and fetch are real.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { Ui, HTML, CATALOG, parseHtml, FakeEl, FakeRaf, cs, WEB } = require('./ui_support.cjs');
const { Core, FakeMixer } = cs;
const loader = require(require('node:path').join(WEB, 'loader.js'));

const sc = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const requests = [];
const calls = [];
const warnings = [];
let mixer;
let step = 0;
let advance;

async function loggedFetch(url, init) {
  const route = url.slice(sc.base.length);
  const entry = { route, method: init?.method || 'GET',
    body: init?.body ? JSON.parse(init.body) : null };
  requests.push(entry);
  const response = await fetch(url, init);
  if (route.startsWith('api/')) entry.reply = await response.clone().json();
  return response;
}

globalThis.AudioBuffer = class {
  constructor({ numberOfChannels, length }) {
    this.channels = Array.from({ length: numberOfChannels }, () => new Float32Array(length));
  }
  getChannelData(index) { return this.channels[index]; }
};

const core = Core.create({
  base: sc.base, loader, texts: CATALOG, fetchFn: loggedFetch,
  onWarn: (kind, error) => warnings.push([kind, String(error)]),
  createMixer(rate, opts) {
    mixer = new FakeMixer(rate, opts, []);
    mixer._c = (name, ...args) => calls.push([name, ...args]);
    mixer.seek = (frame) => {
      mixer.pos = frame / rate;
      mixer._emit('seek');
    };
    mixer.positionFrames = () => Math.round(mixer.pos * rate);
    return mixer;
  },
});
// The shared DOM fixture omits the attribute removal used by the main screen.
FakeEl.prototype.removeAttribute = function (name) { delete this.attrs[name]; };
const els = parseHtml(HTML);
const raf = new FakeRaf();
const ui = Ui.createUi({
  document: { getElementById: (id) => els[id] || null, createElement: (tag) => new FakeEl('', tag, {}) },
  core, StemCore: Core, raf: raf.raf.bind(raf), caf: raf.caf.bind(raf),
});

const view = () => core.getView();
const rows = () => els['playlist-list'].children;
const part = (row, cls) => row.descendants().find((el) => el.className.split(' ').includes(cls));
const rowFor = (name) => rows().find((row) => row.getAttribute('data-key') === sc.keys[name]);
const rowStates = () => rows().map((row) => [
  part(row, 'playlist-name').textContent, part(row, 'playlist-status').getAttribute('data-kind'),
]);
const posts = (route) => requests.filter((r) => r.route === 'api/' + route && r.method === 'POST');
const click = (id) => assert.equal(els[id].click(), true, id);
const paint = (name, previousJob) => view().name === name && view().job !== previousJob
  && view().state === 'R' && view().canPlay && !view().playlistBusy;
const memory = () => fs.existsSync(sc.memory) ? JSON.parse(fs.readFileSync(sc.memory, 'utf8')) : null;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function until(predicate, message) {
  const deadline = Date.now() + sc.waitMs;
  while (!predicate()) {
    assert.ok(Date.now() < deadline, message);
    await sleep(sc.pollMs);
  }
}

function ended() {
  assert.equal(mixer.state, 'playing');
  mixer.state = 'stopped';
  mixer.pos = 0;
  mixer._emit('ended');
}

function nav(prev, next) {
  assert.equal(els['btn-prev'].disabled, !prev, 'prev availability');
  assert.equal(els['btn-next'].disabled, !next, 'next availability');
}

function playingFromStart(callStart) {
  assert.equal(mixer.state, 'playing');
  assert.equal(mixer.pos, 0);
  const actions = calls.slice(callStart).map(([name]) => name);
  const source = actions.lastIndexOf('setSource');
  assert.ok(source >= 0 && actions.indexOf('play', source + 1) > source, actions.join(', '));
}

async function endAdvance(mode, action) {
  const start = posts('playlist_go').length;
  ended();
  await until(() => posts('playlist_go')[start]?.reply && !view().playlistBusy, 'ended playlist_go did not settle');
  assert.equal(posts('playlist_go').length, start + 1);
  advance = posts('playlist_go')[start];
  assert.equal(advance.body.dir, 'next');
  assert.equal(advance.body.from, 'ended');
  assert.equal(advance.reply.action, action, 'ended playlist_go action');
  assert.equal(advance.body.mode, mode);
  return advance.reply;
}

async function edit() {
  step = 1;
  await until(() => view().playlist.loaded && !els['playlist-pick'].disabled, 'empty playlist not rendered');
  assert.equal(els.side.hidden, false);
  assert.deepEqual(rowStates(), []);
  assert.equal(view().job, null);
  click('playlist-pick');
  await until(() => rows().length === 3 && !els['playlist-result'].hidden, 'batch add not rendered');
  assert.deepEqual(rowStates(), [['A', 'ready'], ['B', 'needs_split'], ['C', 'needs_split']]);
  assert.equal(els['playlist-result'].textContent, [
    ['added', '3'], ['duplicate', '1'], ['unsupported', '1'],
  ].map(([kind, count]) => CATALOG['playlist.result_' + kind].replace('{count}', count)).join('\n'));

  step = 2;
  assert.equal(part(rowFor('A'), 'playlist-open').click(), true);
  await until(() => paint('A', null), 'A did not open');
  assert.equal(view().sourceKind, 'stems');
  assert.equal(els['screen-main'].hidden, false);
  await until(() => !els['btn-next'].disabled, 'navigation for A not ready');
  nav(false, true);
  const gain = els['gain-vocals'];
  assert.equal(gain.disabled, false);
  gain.value = String(Number(gain.max) * 0.3);
  gain.fire('input');
  await until(() => memory()?.songs[sc.keys.A]?.gains.vocals === 0.3, 'A gain not saved to disk');

  step = 3;
  assert.equal(view().repeatMode, 'off');
  click('btn-play');
  const aJob = view().job;
  let start = calls.length;
  assert.equal((await endAdvance('off', 'open')).key, sc.keys.B);
  await until(() => paint('B', aJob), 'B did not open after A ended');
  assert.equal(view().sourceKind, 'original');
  playingFromStart(start);

  step = 4;
  const bJob = view().job;
  await until(() => !els['btn-next'].disabled, 'next unavailable on B');
  start = calls.length;
  click('btn-next');
  await until(() => paint('C', bJob), 'C did not open after next');
  playingFromStart(start);
  await until(() => !els['btn-prev'].disabled, 'navigation for C not ready');
  nav(true, false);

  step = 5;
  const cJob = view().job;
  start = calls.length;
  const stopped = await endAdvance('off', 'stop');
  assert.equal(stopped.reason, 'end');
  assert.equal(view().job, cJob);
  assert.equal(view().name, 'C');
  assert.equal(mixer.state, 'stopped');
  assert.ok(!calls.slice(start).some(([name]) => name === 'play' || name === 'setSource'));

  step = 6;
  click('repeat-toggle');
  assert.equal(view().repeatMode, 'all');
  await until(() => !els['btn-next'].disabled && !els['btn-prev'].disabled, 'navigation in all mode not ready');
  nav(true, true);
  click('btn-play');
  start = calls.length;
  assert.equal((await endAdvance('all', 'open')).key, sc.keys.A);
  await until(() => paint('A', cJob), 'A did not open after wrapping');
  playingFromStart(start);
  assert.equal(view().gains.vocals, 0.3);
  assert.equal(Number(gain.value) / Number(gain.max), 0.3);

  step = 7;
  const wrappedJob = view().job;
  await until(() => !els['btn-prev'].disabled, 'previous unavailable on A in all mode');
  click('btn-prev');
  await until(() => paint('C', wrappedJob), 'previous did not wrap to C');

  step = 8;
  start = calls.length;
  click('repeat-toggle');
  assert.equal(view().repeatMode, 'one');
  assert.deepEqual(calls.slice(start).filter(([name]) => name === 'setRepeat'), [['setRepeat', true]]);
  const goCount = posts('playlist_go').length;
  // Inject a stray end notification while the mixer keeps looping the song.
  assert.equal(mixer.state, 'playing');
  mixer._emit('ended');
  // The core's ended callback uses a zero-delay timer. Queue behind it.
  await sleep(0);
  assert.equal(posts('playlist_go').length, goCount);

  step = 9;
  click('repeat-toggle');
  assert.equal(view().repeatMode, 'shuffle');
  const shuffled = [];
  for (let i = 0; i < 2; i++) {
    await until(() => !els['btn-next'].disabled, 'shuffle next unavailable');
    const { name, job } = view();
    click('btn-next');
    await until(() => view().name !== name && paint(view().name, job), 'shuffle did not open a different song');
    shuffled.push(view().name);
  }
  assert.deepEqual([...shuffled].sort(), ['A', 'B']);
  await until(() => !els['btn-prev'].disabled, 'shuffle previous unavailable');
  const shuffledJob = view().job;
  click('btn-prev');
  await until(() => paint(shuffled[0], shuffledJob), 'shuffle previous did not follow history');

  step = 10;
  const { name: playing, job } = view();
  assert.equal(view().transport, 'playing');
  const before = rowStates();
  // Choose a noncurrent row that has a neighbour in the permitted direction.
  const index = before.findIndex(([name]) => name !== playing);
  const moved = before[index][0];
  const expected = before.slice();
  [expected[index], expected[index + 1]] = [expected[index + 1], expected[index]];
  assert.equal(part(rowFor(moved), 'playlist-name').click(), true);
  click('playlist-down');
  await until(() => rowStates().map(([name]) => name).join() === expected.map(([name]) => name).join(),
    'reordered playlist not rendered');
  assert.deepEqual(rowStates(), expected);
  assert.equal(view().job, job);
  assert.equal(view().name, playing);
  assert.equal(view().transport, 'playing');
  const removed = expected.find(([name]) => name !== playing && name !== moved)[0];
  assert.equal(part(rowFor(removed), 'playlist-name').click(), true);
  await until(() => !els['playlist-remove'].disabled, 'remove unavailable after the move');
  click('playlist-remove');
  await until(() => rows().length === 2 && !rowFor(removed), 'removed row still present');
  assert.deepEqual(rowStates(), expected.filter(([name]) => name !== removed));
  assert.equal(view().job, job);
  assert.equal(view().name, playing);
  assert.equal(view().transport, 'playing');
  await until(() => memory()?.prefs.repeat_mode === 'shuffle', 'shuffle preference not saved to disk');
  return { rows: rowStates(), removed };
}

async function restart() {
  step = 11;
  await until(() => view().playlist.loaded && rows().length === 2, 'persisted rows not rendered');
  assert.equal(els.side.hidden, false);
  assert.deepEqual(rowStates(), sc.expectedRows);
  assert.equal(view().repeatMode, 'shuffle');
  assert.equal(view().job, null);
  assert.equal(view().name, null);
  assert.equal(view().canPlay, false);
  assert.equal(mixer, undefined);
  assert.deepEqual(posts('playlist_select'), []);
  assert.deepEqual(posts('playlist_go'), []);
}

async function run() {
  core.run();
  const result = sc.phase === 'edit' ? await edit() : await restart();
  step = 12;
  assert.deepEqual(requests.filter((r) => r.route === 'api/start'), []);
  if (result) process.stdout.write(JSON.stringify(result));
}

run().catch((error) => {
  process.stderr.write(JSON.stringify({
    step, message: error.message, actual: error.actual, expected: error.expected, advance,
    view: { state: view().state, name: view().name, job: view().job, playlist: view().playlist },
    rows: rowStates(), warnings: warnings.slice(-5),
    playlistReplies: requests.filter((r) => r.route === 'api/playlist').slice(-2),
    posts: requests.filter((r) => r.method === 'POST'), stack: error.stack,
  }));
  process.exitCode = 1;
}).finally(() => {
  ui.destroy();
  core.dispose();
});
