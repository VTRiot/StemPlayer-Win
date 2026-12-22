'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { boot, st } = require('./core_support.cjs');

const LIST = 'api/playlist';
const NAV = 'api/playlist_nav';
const GO = 'api/playlist_go';
const SELECT = 'api/playlist_select';
const DELETE = 'api/library_delete';
const KEY = 'a'.repeat(64);
const OTHER = 'b'.repeat(64);
const MODES = ['off', 'all', 'one', 'shuffle'];
const row = (extra = {}) => ({ key: KEY, title: 'First', status: 'ready', ...extra });
const list = (rev, extra = {}) => ({ rev, max: 9, items: [row()], failed: false, ...extra });
const directions = (next = true, prev = true) => ({ next, prev });
const nav = (rev, extra = {}) => ({
  rev, failed: false,
  nav: Object.fromEntries(MODES.map((mode) => [mode, directions()])),
  ...extra,
});
const unavailable = { available: false, loaded: false, failed: false, max: null, count: 0, items: [] };
const panel = (h) => h.view().playlist;
const buttons = (h) => [h.view().canPlaylistNext, h.view().canPlaylistPrev];

async function setup(t) {
  const h = await boot();
  t.after(() => h.core.dispose());
  return h;
}

function pairCount(h, count) {
  assert.equal(h.net.all(LIST).length, count, LIST);
  assert.equal(h.net.all(NAV).length, count, NAV);
}

function pending(h, path, method = 'GET') {
  const requests = h.net.pending(path);
  assert.equal(requests.length, 1, path);
  assert.equal(requests[0].method, method, path);
  return requests[0];
}

function pair(h) {
  const requests = [pending(h, LIST), pending(h, NAV)];
  for (const request of requests) assert.equal(request.body, null);
  return requests;
}

async function answerPair(h, listing = list(0), navigation = nav(0)) {
  const [l, n] = pair(h);
  l.reply(listing);
  n.reply(navigation);
  await h.settle();
}

async function loaded(t, s = state()) {
  const h = await setup(t);
  await deliver(h, s);
  await answerPair(h, list(s.playlist.rev), nav(s.playlist.rev));
  return h;
}

// Reply to queued queries and the zero-delay replacement for a stale reply.
async function drain(h, s) {
  for (let i = 0; i < 8; i++) {
    await h.advance(0);
    if (!h.queries().length) return;
    await h.answer(s);
  }
  await h.advance(0);
  assert.equal(h.queries().length, 0, 'state queries did not drain');
}

async function deliver(h, s) {
  if (!h.queries().length) await h.advance(h.pollMs);
  assert.equal(h.queries().length, 1, 'expected one state query');
  await drain(h, s);
}

async function completed(h, promise) {
  const unresolved = Symbol('unresolved');
  const result = await Promise.race([promise, h.settle().then(() => unresolved)]);
  assert.notEqual(result, unresolved, 'operation remained pending after replies');
  return result;
}

const state = (rev = 0, seq = 0) => st('A', { playlist: { rev, seq } });
const settled = { accepted: true };
const noButtons = [false, false];
const bothButtons = [true, true];

const startDelete = async (h) => {
    assert.equal(h.core.openLibrary(), true);
    await h.settle();
    pending(h, 'api/library').reply({
      items: [{ id: OTHER, key: KEY, title: 'First', seconds: 3, bytes: 5, valid: true,
        stale: false, unexpected: false, song_exists: true, mtime_ns: 1 }],
      count: 1, total_bytes: 5, warn_bytes: 100, warn: false, tags_pending: false, failed: false,
    });
    await h.settle();
    assert.equal(h.core.libraryAskDelete(OTHER), true);
    return { operation: h.core.libraryConfirmDelete() };
  };

for (const [label, path] of [['go', GO], ['delete', DELETE]]) {
  test('R3-1 R3-2 R3-6 late ' + label + ' after POST timeout', async (t) => {
    const h = await loaded(t);
    const operation = path === GO ? h.core.playlistNext() : (await startDelete(h)).operation;
    await h.settle();
    const post = pending(h, path, 'POST');
    await h.advance(h.postMs - 1);
    assert.equal(post.aborted, false);
    await h.advance(1);
    assert.equal(post.aborted, true);
    assert.equal((await completed(h, operation)).sent, false);

    // The retry caused by the POST timeout still sees the old parent data.
    await deliver(h, state());
    pairCount(h, 2);
    await answerPair(h);
    assert.deepEqual(buttons(h), bothButtons);
    assert.equal(panel(h).items[0].status, 'ready');
    await deliver(h, state());
    pairCount(h, 2);

    // Only seq changes when the parent finishes. The next poll must refetch.
    await deliver(h, state(0, 1));
    pairCount(h, 3);
    assert.deepEqual(buttons(h), noButtons);
    const changed = path === GO ? row() : row({ status: 'needs_split' });
    const updatedNav = path === GO
      ? nav(0, { nav: Object.fromEntries(MODES.map((mode) => [mode, directions(true, false)])) })
      : nav(0);
    await answerPair(h, list(0, { items: [changed] }), updatedNav);
    assert.equal(panel(h).items[0].status, changed.status);
    assert.deepEqual(buttons(h), [true, path === DELETE]);
    await deliver(h, state(0, 1));
    pairCount(h, 3);
  });
}

for (const [label, first, next] of [
  ['rev', state(1, 0), state(2, 0)],
  ['seq', state(0, 1), state(0, 2)],
]) {
  test('R3-2 R3-3 R3-6 ' + label + ' alone invalidates pending and applied navigation', async (t) => {
    const h = await loaded(t);
    assert.deepEqual(buttons(h), bothButtons);
    await deliver(h, first);
    pairCount(h, 2);
    assert.deepEqual(buttons(h), noButtons);
    await deliver(h, next);
    pairCount(h, 2);
    await answerPair(h, list(first.playlist.rev), nav(first.playlist.rev));
    assert.deepEqual(buttons(h), noButtons);
    await deliver(h, next);
    pairCount(h, 3);
    await answerPair(h, list(next.playlist.rev), nav(next.playlist.rev));
    assert.deepEqual(buttons(h), bothButtons);
  });
}

test('R3-2 R3-3 missing and invalid seq ignore the previous seq', async (t) => {
  const h = await loaded(t, state(0, 7));
  for (const playlist of [{ rev: 0 }, { rev: 0, seq: '8' }, { rev: 0, seq: 8.5 }]) {
    await deliver(h, st('A', { playlist }));
    pairCount(h, 1);
    assert.deepEqual(buttons(h), bothButtons);
  }
});

test('R3-3 R3-6 retry alone disables old navigation even after the retry starts', async (t) => {
  const h = await loaded(t);
  const operation = h.core.playlistSelect(KEY);
  await h.settle();
  pending(h, SELECT, 'POST').reply({ accepted: false, reason: 'state' });
  await h.settle();
  await completed(h, operation);
  assert.deepEqual(buttons(h), noButtons);
  assert.equal(panel(h).items[0].canOpen, true);
  await deliver(h, state());
  pairCount(h, 2);
  assert.deepEqual(buttons(h), noButtons);
  await answerPair(h);
  assert.deepEqual(buttons(h), bothButtons);
});

for (const [label, path, reply] of [
  ['go open', GO, { accepted: true, action: 'open', key: KEY }],
  ['select success', SELECT, settled],
  ['select undelivered', SELECT, null],
  ['delete refused', DELETE, { accepted: false, reason: 'busy' }],
  ['delete undelivered', DELETE, null],
]) {
  test('R3-3 R3-6 ' + label + ' settles during intake', async (t) => {
    const h = await setup(t);
    await deliver(h, state());
    const operation = path === GO ? h.core.playlistNext()
      : path === SELECT ? h.core.playlistSelect(KEY) : (await startDelete(h)).operation;
    await h.settle();
    const post = pending(h, path, 'POST');
    if (reply) post.reply(reply); else post.fail();
    await h.settle();
    assert.equal((await completed(h, operation)).sent, reply !== null);
    await drain(h, state());
    pairCount(h, 1);
    await answerPair(h);
    assert.equal(panel(h).items[0].title, 'First');
    assert.deepEqual(buttons(h), noButtons);
    await deliver(h, state());
    pairCount(h, 2);
    assert.deepEqual(buttons(h), noButtons);
    await answerPair(h, list(0, { items: [row({ status: 'needs_split', title: 'Updated' })] }));
    assert.equal(panel(h).items[0].title, 'Updated');
    assert.equal(panel(h).items[0].status, 'needs_split');
    assert.deepEqual(buttons(h), path === GO ? noButtons : bothButtons);
    await deliver(h, state());
    pairCount(h, 2);
    if (path === GO) {
      const opened = st('R', { job: 5, playlist: state(0, 1).playlist });
      await deliver(h, opened);
      pairCount(h, 3);
      await answerPair(h);
      assert.deepEqual(buttons(h), bothButtons);
    }
  });
}

for (const [label, absent] of [['missing', st('A')], ['invalid', state(-1)]]) {
  for (const before of [true, false]) {
    test('R3-6 ' + label + ' notification returns ' + (before ? 'before' : 'after') + ' old pair', async (t) => {
      const h = await loaded(t);
      const resumed = state(1, 1);
      await deliver(h, resumed);
      await deliver(h, absent);
      assert.deepEqual(panel(h), unavailable);
      assert.deepEqual(buttons(h), noButtons);
      if (before) await deliver(h, resumed);
      pairCount(h, 2);
      await answerPair(h, list(1), nav(1));
      assert.equal(panel(h).loaded, false);
      assert.deepEqual(buttons(h), noButtons);
      await deliver(h, resumed);
      pairCount(h, 3);
      await answerPair(h, list(1, { items: [row({ title: 'Resumed' })] }), nav(1));
      assert.equal(panel(h).items[0].title, 'Resumed');
      assert.deepEqual(buttons(h), bothButtons);
    });
  }
}

for (const [label, listFailed, navFailed] of [
  ['list', true, false], ['nav', false, true], ['both', true, true],
]) {
  for (const matching of [true, false]) {
    test('R3-6 failed ' + label + ' with ' + (matching ? 'matching' : 'different') + ' revs', async (t) => {
      const h = await setup(t);
      await deliver(h, state());
      await answerPair(h, list(0, { failed: listFailed }), nav(matching ? 0 : 1, { failed: navFailed }));
      assert.equal(panel(h).loaded, true);
      assert.equal(panel(h).failed, listFailed);
      assert.equal(panel(h).count, listFailed ? 0 : 1);
      assert.deepEqual(buttons(h), matching && !navFailed ? bothButtons : noButtons);
      await deliver(h, state());
      pairCount(h, matching ? 1 : 2);
      if (!matching) {
        await answerPair(h);
        assert.deepEqual(buttons(h), bothButtons);
      }
    });
  }
}


test('R4-4d observed state round trip invalidates navigation and retries', async (t) => {
  const h = await setup(t);
  const atStart = state();
  await deliver(h, atStart);
  const [listing, navigation] = pair(h);
  await deliver(h, st('B', { job: 1, playlist: atStart.playlist }));
  navigation.reply(nav(0));
  await deliver(h, atStart);
  pairCount(h, 1);

  listing.reply(list(0));
  await h.settle();
  assert.equal(panel(h).count, 1);
  assert.deepEqual(buttons(h), noButtons);

  await deliver(h, atStart);
  pairCount(h, 2);
  await answerPair(h);
  assert.deepEqual(buttons(h), bothButtons);
});


// 親は R に入ってから控えを保存し、その後に load_report の返事を返す。
// load_report を待つ間に始まって終わった状態の返事は使われるので、控えの保存より前の列（未分離）を当てうる。返事の後に取り直す。
test('R5-1 load_report reply makes the next state reply refetch the playlist', async (t) => {
  const { fakeLoaded } = require('./core_support.cjs');
  const h = await setup(t);
  const track = (name) => st(name, { job: 5, playlist: { rev: 0, seq: 0 }, memory: { key: KEY, prefs: {}, song: null } });
  const unsplit = list(0, { items: [row({ status: 'needs_split' })] });
  await deliver(h, track('D'));
  await answerPair(h, unsplit, nav(0));
  pairCount(h, 1);
  const load = h.loader.calls.find((call) => call.job === 5);
  assert.ok(load);
  load.ok(fakeLoaded());
  await h.settle();
  assert.equal(h.net.pending('api/load_report').length, 1);
  // load_report の返事を待つ間に R が見え、控えの保存の前の列（未分離）が当たる
  await deliver(h, track('R'));
  pairCount(h, 2);
  await answerPair(h, unsplit, nav(0));
  await deliver(h, track('R'));
  pairCount(h, 2);
  assert.equal(panel(h).items[0].status, 'needs_split');
  // 返事が届いた後の状態の返事で、取り直す
  await h.replyPost('api/load_report');
  await deliver(h, track('R'));
  pairCount(h, 3);
  await answerPair(h, list(0), nav(0));
  assert.equal(panel(h).items[0].status, 'ready');
});
