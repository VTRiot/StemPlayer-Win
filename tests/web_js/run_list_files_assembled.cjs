'use strict';

// Driven by test_list_files_assembled.py through node_guard.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { Core, FakeMixer } = require('./core_support.cjs');
const loader = require('../../app/web/loader.js');
const sc = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const posts = [];
let step;

globalThis.AudioBuffer = class {
  constructor({ numberOfChannels, length }) {
    this.channels = Array.from({ length: numberOfChannels }, () => new Float32Array(length));
  }
  getChannelData(index) { return this.channels[index]; }
};

const core = Core.create({
  base: sc.base,
  loader,
  createMixer: (rate, opts) => new FakeMixer(rate, opts, []),
  async fetchFn(url, init) {
    if (init?.method !== 'POST') return fetch(url, init);
    const entry = { route: url.slice(sc.base.length), body: JSON.parse(init.body) };
    posts.push(entry);
    const response = await fetch(url, init);
    entry.reply = await response.clone().json();
    assert.equal(response.status, 200, entry.route);
    return response;
  },
});
const view = () => core.getView();
const rows = (items) => items.map(({ key, title }) => ({ key, title }));
const expectedRows = (order) => rows(Array.from(order, (name) => sc.songs[name]));

function until(predicate, message) {
  if (predicate(view())) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const stop = core.subscribe(() => {
      if (!predicate(view())) return;
      clearTimeout(timer);
      stop();
      resolve();
    });
    const timer = setTimeout(() => {
      stop();
      reject(new Error(message + ': ' + JSON.stringify({
        name: view().name, state: view().state, list: view().playlist,
        file: view().playlistFile, library: view().library,
      })));
    }, sc.waitMs);
  });
}

async function get(route) {
  const response = await fetch(sc.base + 'api/' + route, {
    signal: AbortSignal.timeout(sc.waitMs),
  });
  assert.equal(response.status, 200, route);
  return response.json();
}

async function check(order, name, dirty) {
  const expected = expectedRows(order);
  await until((v) => v.playlist.loaded && !v.playlist.failed && v.playlistFile.canOpen
    && v.playlistFile.name === name && v.playlistFile.dirty === dirty
    && v.playlist.items.map((row) => row.key).join() === expected.map((row) => row.key).join(),
  'list did not settle in the core');
  assert.deepEqual(rows(view().playlist.items), expected);
  assert.equal(view().playlistFile.canSave, order.length > 0);
  const listing = await get('playlist');
  assert.equal(listing.failed, false);
  assert.deepEqual(rows(listing.items), expected);
  const file = (await get('state')).playlist.file;
  assert.deepEqual({ name: file.name, dirty: file.dirty }, { name, dirty });
  return listing.rev;
}

async function action(route, run) {
  const start = posts.length;
  await run();
  const matching = posts.slice(start).filter((request) => request.route === 'api/' + route);
  assert.equal(matching.length, 1, route);
  assert.ok(matching[0].reply, route + ' did not return an HTTP reply');
  return matching[0];
}

async function accepted(route, run) {
  const request = await action(route, run);
  assert.equal(request.reply.accepted, true, JSON.stringify(request));
  return request;
}

async function fileAction(op, run, body, name, reason = null) {
  const before = (await get('state')).playlist.file.last?.n ?? 0;
  const request = await action('playlist_' + op, run);
  assert.deepEqual(request.body, body);
  assert.deepEqual(request.reply, { accepted: reason === null, reason, name });
  const file = (await get('state')).playlist.file;
  assert.deepEqual(file.last, { n: before + 1, op, accepted: reason === null, reason });
}

function disk(file, name, order) {
  assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), {
    version: 1,
    playlists: [{ name, items: Array.from(order, (song) => sc.songs[song]) }],
  });
}

async function empty() {
  await check('', null, false);
  assert.equal(view().job, null);
  assert.equal((await get('state')).playlist.file.last, null);
  assert.equal(fs.existsSync(sc.legacy), false);
}

async function pick(name) {
  await until((v) => v.canPick, 'right-pane pick unavailable');
  await accepted('pick', core.pickSong);
  await until((v) => v.name === name && v.state === 'S', name + ' not selected');
  assert.equal((await get('state')).name, name);
}

async function playingSong(name, kind) {
  await until((v) => v.name === name && v.sourceKind === kind && v.canPlay
    && !v.playlistBusy && v.state === 'R', name + ' not ready to play');
  const state = await get('state');
  assert.equal(state.name, name);
  assert.equal(state.source_kind, kind);
}

async function save() {
  step = 1;
  await empty();
  assert.equal(fs.existsSync(sc.named), false);

  step = 2;
  await pick('A');
  await check('A', null, true);
  assert.equal(core.openLibrary(), true);
  await until((v) => v.library.items?.some(
    (item) => item.key === sc.songs.B.key && item.valid && item.canOpen),
  'cached B not offered by the library');
  const cached = view().library.items.find((item) => item.key === sc.songs.B.key);
  await accepted('library_open', () => core.libraryOpenSong(cached.id));
  await playingSong('B', 'stems');
  const addedRev = await check('AB', null, true);
  await pick('A');
  assert.equal(await check('AB', null, true), addedRev);
  assert.equal(fs.existsSync(sc.named), false);

  step = 3;
  await fileAction('save', () => core.playlistSaveFile(false), { as: false }, 'Practice');
  assert.equal(await check('AB', 'Practice', false), addedRev + 1);
  assert.equal(view().playlistFile.saved, 'Practice');
  disk(sc.named, 'Practice', 'AB');

  step = 4;
  await accepted('playlist_move', () => core.playlistMoveBy(sc.songs.B.key, -1));
  await check('BA', 'Practice', true);
  disk(sc.named, 'Practice', 'AB');
  await fileAction('save', () => core.playlistSaveFile(false), { as: false }, 'Practice');
  await check('BA', 'Practice', false);
  disk(sc.named, 'Practice', 'BA');
  assert.equal(fs.existsSync(sc.legacy), false);
}

async function reopen() {
  step = 5;
  await empty();
  disk(sc.named, 'Practice', 'BA');
  await fileAction('open', () => core.playlistOpenFile(), {}, 'Practice');
  await check('BA', 'Practice', false);
  await accepted('playlist_select', () => core.playlistSelect(sc.songs.B.key));
  await playingSong('B', 'stems');
  await until((v) => v.canPlaylistNext, 'next unavailable on first song of reopened list');
  const next = await action('playlist_go', core.playlistNext);
  assert.equal(next.reply.action, 'open');
  assert.equal(next.reply.key, sc.songs.A.key);
  await playingSong('A', 'original');
  await check('BA', 'Practice', false);

  step = 6;
  await pick('C');
  const unsavedRev = await check('BAC', 'Practice', true);
  await fileAction('open', () => core.playlistOpenFile(), {}, null, 'unsaved');
  assert.equal(await check('BAC', 'Practice', true), unsavedRev);
  assert.equal(view().playlistFile.askDiscard, true);
  assert.equal(view().playlistFile.note, null);
  disk(sc.named, 'Practice', 'BA');
  await fileAction('open', () => core.playlistOpenFile(Array.from('BAC', (n) => sc.songs[n].key)),
    { discard_keys: Array.from('BAC', (n) => sc.songs[n].key) }, 'Other');
  const cleanRev = await check('B', 'Other', false);
  assert.equal(view().playlistFile.askDiscard, false);
  disk(sc.other, 'Other', 'B');

  step = 7;
  await pick('D');
  assert.equal(await check('B', 'Other', false), cleanRev);
  await fileAction('open', () => core.playlistOpenFile(), {}, null, 'unsaved');
  assert.equal(await check('BD', 'Other', true), cleanRev + 1);
  assert.equal(view().playlistFile.askDiscard, true);
  assert.equal(view().playlistFile.note, null);
  disk(sc.named, 'Practice', 'BA');
  disk(sc.other, 'Other', 'B');
  assert.equal(fs.existsSync(sc.legacy), false);
}

async function migrate() {
  step = 8;
  await empty();
  disk(sc.previous, 'default', 'AB');
  await fileAction('open', () => core.playlistOpenFile(), {}, 'Previous list');
  await check('AB', 'Previous list', false);
  disk(sc.previous, 'default', 'AB');
}

(async () => {
  try {
    core.run();
    await { save, reopen, migrate }[sc.phase]();
    assert.ok(!posts.some(({ route }) => route === 'api/start'));
  } catch (error) {
    console.error(`Step ${step}: ${error.stack}`);
    process.exitCode = 1;
  } finally {
    core.dispose();
  }
})();
