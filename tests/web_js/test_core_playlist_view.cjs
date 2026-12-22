'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { boot, st, fakeLoaded } = require('./core_support.cjs');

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
const state = (rev = 0, name = 'A', extra = {}) =>
  st(name, { playlist: { rev, picking: false }, ...extra });
const unavailable = { available: false, loaded: false, failed: false, max: null, count: 0, items: [] };
const panel = (h) => h.view().playlist;
const buttons = (h) => [h.view().canPlaylistNext, h.view().canPlaylistPrev];
const pairRequests = (h) => h.net.all().filter((request) => [LIST, NAV].includes(request.path));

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

async function offline(h) {
  for (let i = 0; i < h.failLimit; i++) await h.failOne('network');
  assert.equal(h.view().screen, 'offline');
}

test('D2.01 D5.03 dispose cancels intake and drops late replies', async (t) => {
  const h = await setup(t);
  await deliver(h, state());
  const [l, n] = pair(h);
  l.reply(list(0));
  await h.settle();
  const notices = [];
  h.core.subscribe((reason) => notices.push(reason));
  h.core.dispose();
  const afterDispose = { ...h.view() };
  const noticeCount = notices.length;
  assert.equal(n.aborted, true);
  n.reply(nav(0));
  await h.advance(h.postMs + h.pollMs);
  assert.deepEqual(h.view(), afterDispose);
  assert.equal(notices.length, noticeCount);
  pairCount(h, 1);
});

test('D2.01 late state after disposal cannot start intake', async (t) => {
  const h = await setup(t);
  const q = pending(h, 'api/state');
  q.reply(state());
  h.core.dispose();
  await h.advance(h.pollMs);
  pairCount(h, 0);
});

test('D2.02 parent without playlist sends zero intake GETs at normal poll cadence', async (t) => {
  const h = await setup(t);
  await deliver(h, st('A'));
  const polls = h.net.all('api/state').length;
  await h.advance(h.pollMs - 1);
  assert.equal(h.net.all('api/state').length, polls);
  await h.advance(1);
  await drain(h, st('S'));
  assert.equal(h.net.all('api/state').length, polls + 1);
  assert.deepEqual(pairRequests(h), []);
});

for (const rev of [undefined, null, -1, 0.5, '0', true]) {
  test('D2.02 invalid advertised rev ' + String(rev), async (t) => {
    const h = await setup(t);
    await deliver(h, state(rev, 'A', { playlist: { rev, picking: true } }));
    pairCount(h, 0);
    assert.deepEqual(panel(h), unavailable);
    assert.deepEqual(buttons(h), [false, false]);
  });
}

test('D2.04(a) D3 D4.playlist first pair is concurrent and commits once after both replies', async (t) => {
  const h = await setup(t);
  await deliver(h, state());
  const [l, n] = pair(h);
  const notices = [];
  h.core.subscribe(() => notices.push(panel(h)));
  const waiting = { ...unavailable, available: true };
  assert.deepEqual(panel(h), waiting);
  n.reply(nav(0));
  await h.settle();
  assert.deepEqual(panel(h), waiting);
  assert.deepEqual(buttons(h), [false, false]);
  assert.equal(notices.length, 0);
  l.reply(list(0, { max: 1 }));
  await h.settle();
  assert.equal(notices.length, 1);
  assert.deepEqual(notices[0], {
    available: true, loaded: true, failed: false, max: 1, count: 1,
    items: [{ ...row(), current: false, canOpen: true }],
  });
  assert.deepEqual(buttons(h), [true, true]);
  assert.equal(h.posts().length, 0);
  assert.equal(h.queries().length, 0);
  await deliver(h, state());
  pairCount(h, 1);
});

for (const [label, changed] of [['rev', state(1)], ['time', state(0, 'S')]]) {
  test('D2.03 D2.04(b)(c) D5.01 one pair pending across changed ' + label, async (t) => {
    const h = await setup(t);
    await deliver(h, state());
    pair(h);
    await deliver(h, changed);
    pairCount(h, 1);
    await answerPair(h);
    pairCount(h, 1);
    assert.equal(panel(h).loaded, true);
    if (label === 'time') assert.deepEqual(buttons(h), [false, false]);
    await deliver(h, changed);
    pairCount(h, 2);
    await answerPair(h, list(changed.playlist.rev), nav(changed.playlist.rev));
    assert.deepEqual(buttons(h), [true, true]);
  });
}

test('D2.04(c) D5.05 job alone invalidates navigation immediately', async (t) => {
  const h = await loaded(t, state(0, 'R', { job: 5 }));
  assert.deepEqual(buttons(h), [true, true]);
  await deliver(h, state(0, 'R', { job: 6 }));
  assert.deepEqual(buttons(h), [false, false]);
  pairCount(h, 2);
  await answerPair(h);
  assert.deepEqual(buttons(h), [true, true]);
});

const postCases = [
  ['go same', GO, (h) => h.core.playlistNext(), { accepted: true, action: 'same' }],
  ['go refused', GO, (h) => h.core.playlistPrev(), { accepted: false, reason: 'end' }],
  ['go undelivered', GO, (h) => h.core.playlistNext(), null],
  ['select settled', SELECT, (h) => h.core.playlistSelect(KEY), { accepted: false, reason: 'state' }],
  ['library delete settled', DELETE, async (h) => {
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
  }, { accepted: true, reason: null, bytes: 5, files: 1 }],
];

for (const [label, path, start, response] of postCases) {
  for (const inFlight of [false, true]) {
    test('D2.04(d) ' + (inFlight ? 'D5.02 ' : '') + label +
      (inFlight ? ' during intake' : ' after intake'), async (t) => {
      const h = await setup(t);
      const s = state();
      await deliver(h, s);
      if (!inFlight) await answerPair(h);
      // Queue a query before POST so its obsolete reply must be answered too.
      await h.advance(h.pollMs);
      assert.equal(h.queries().length, 1);
      const operation = path === DELETE ? (await start(h)).operation : start(h);
      await h.settle();
      const post = pending(h, path, 'POST');
      if (response) post.reply(response); else post.fail();
      await h.settle();
      pairCount(h, 1);
      if (inFlight) {
        await drain(h, s);
        pairCount(h, 1);
        await answerPair(h);
        pairCount(h, 1);
      }
      if (inFlight) await deliver(h, s);
      else await drain(h, s);
      assert.equal((await completed(h, operation)).sent, response !== null);
      pairCount(h, 2);
      await answerPair(h);
      await deliver(h, s);
      pairCount(h, 2);
    });
  }
}

test('D2.04(d) D4.offline D5.04 pending pair commits offline and recovery refetches', async (t) => {
  const h = await loaded(t);
  await deliver(h, state(1));
  await offline(h);
  assert.equal(panel(h).loaded, true);
  assert.equal(panel(h).items[0].title, 'First');
  assert.deepEqual(buttons(h), [false, false]);
  assert.equal(panel(h).items[0].canOpen, false);
  await answerPair(h, list(1, { items: [row({ title: 'Updated while offline' })] }), nav(1));
  assert.equal(panel(h).items[0].title, 'Updated while offline');
  assert.equal(panel(h).items[0].canOpen, false);
  assert.deepEqual(buttons(h), [false, false]);
  pairCount(h, 2);
  await deliver(h, state(1));
  pairCount(h, 3);
  await answerPair(h, list(1), nav(1));
  assert.deepEqual(buttons(h), [true, true]);
});

const malformedLists = [
  ['rev missing', { rev: undefined }],
  ['rev negative', { rev: -1 }],
  ['rev fractional', { rev: 0.5 }],
  ['rev string', { rev: '1' }],
  ['max missing', { max: undefined }],
  ['max zero', { max: 0 }],
  ['max fractional', { max: 1.5 }],
  ['max string', { max: '9' }],
  ['items missing', { items: undefined }],
  ['items non-array', { items: {} }],
  ...[
    ['null item', null],
    ['key missing', row({ key: undefined })],
    ['key empty', row({ key: '' })],
    ['key non-string', row({ key: 1 })],
    ['title missing', row({ title: undefined })],
    ['title non-string', row({ title: null })],
    ['status missing', row({ status: undefined })],
    ['status unknown', row({ status: 'unknown' })],
  ].map(([label, item]) => [label, { items: [row({ title: 'Valid sibling' }), item] }]),
];

for (const [label, patch] of malformedLists) {
  test('D3.list D2.04(d) rejects entire playlist: ' + label, async (t) => {
    const h = await loaded(t);
    await deliver(h, state(1));
    // Matching the previously applied rev must not make this navigation usable.
    await answerPair(h, list(1, { items: [row({ title: 'Unusable replacement' })], ...patch }), nav(0));
    assert.equal(panel(h).items[0].title, 'First');
    assert.equal(panel(h).count, 1);
    assert.equal(panel(h).max, 9);
    assert.deepEqual(buttons(h), [false, false]);
    pairCount(h, 2);
    await deliver(h, state());
    pairCount(h, 3); // same rev/time as before, so only the retry flag can trigger
  });
}

const malformedNavs = [
  ['rev missing', { rev: undefined }],
  ['rev negative', { rev: -1 }],
  ['rev fractional', { rev: 0.5 }],
  ['rev string', { rev: '0' }],
  ['nav null', { nav: null }],
];
for (const mode of MODES) {
  for (const [label, value] of [
    ['mode missing', undefined],
    ['next missing', { prev: true }],
    ['prev missing', { next: true }],
    ['next non-boolean', { next: 1, prev: true }],
    ['prev non-boolean', { next: true, prev: 'true' }],
  ]) {
    malformedNavs.push([mode + ' ' + label, { nav: { ...nav(0).nav, [mode]: value } }]);
  }
}

for (const [label, patch] of malformedNavs) {
  test('D3.nav D2.04(d) D5.08 commits list and retries bad nav: ' + label, async (t) => {
    const h = await setup(t);
    await deliver(h, state());
    await answerPair(h, list(0), nav(0, patch));
    assert.equal(panel(h).loaded, true);
    assert.equal(panel(h).items[0].title, 'First');
    assert.deepEqual(buttons(h), [false, false]);
    pairCount(h, 1);
    await deliver(h, state());
    pairCount(h, 2);
  });
}

test('D3.rev D2.04(d) D5.09 mismatched revs commit list only and retry', async (t) => {
  const h = await setup(t);
  await deliver(h, state());
  await answerPair(h, list(0), nav(1));
  assert.equal(panel(h).items[0].title, 'First');
  assert.deepEqual(buttons(h), [false, false]);
  pairCount(h, 1);
  await deliver(h, state());
  pairCount(h, 2);
});

for (const missing of [LIST, NAV]) {
  for (const kind of ['network', 'HTTP 500', 'HTTP 201', 'bad JSON', 'timeout']) {
    test('D3.delivery D2.04(d) retries ' + missing + ' ' + kind, async (t) => {
      const h = await loaded(t);
      await deliver(h, state(1));
      const [l, n] = pair(h);
      const failed = missing === LIST ? l : n;
      if (missing === LIST) n.reply(nav(0));
      else l.reply(list(1, { items: [row({ title: 'New' })] }));
      if (kind === 'network') failed.fail();
      if (kind === 'HTTP 500') failed.reply(failed === l ? list(1) : nav(1), 500);
      if (kind === 'HTTP 201') failed.reply(failed === l ? list(1) : nav(1), 201);
      if (kind === 'bad JSON') failed.badJson();
      if (kind === 'timeout') {
        // Keep state replies healthy while the independent intake clock runs.
        for (let elapsed = 0; elapsed < h.postMs - 1;) {
          const step = Math.min(h.pollMs, h.postMs - 1 - elapsed);
          await h.advance(step);
          elapsed += step;
          await drain(h, state(1));
        }
        assert.equal(failed.done, false);
        await h.advance(1);
        assert.equal(failed.aborted, true);
      }
      await h.settle();
      assert.equal(panel(h).items[0].title, missing === LIST ? 'First' : 'New');
      assert.deepEqual(buttons(h), [false, false]);
      pairCount(h, 2);
      await deliver(h, state(missing === LIST ? 0 : 1));
      pairCount(h, 3);
    });
  }
}

test('D3.failed-list D4.playlist D5.10 failed empty list is loaded without retry', async (t) => {
  const h = await setup(t);
  await deliver(h, state());
  await answerPair(h, list(0, { items: [], failed: true }), nav(0));
  assert.deepEqual(panel(h), { available: true, loaded: true, failed: true, max: 9, count: 0, items: [] });
  await deliver(h, state());
  pairCount(h, 1);
  await deliver(h, state(0, 'S'));
  pairCount(h, 2);
});

test('D3.failed-nav D2.04(c) D5.11 failed nav retries on time change only', async (t) => {
  const s = (job) => state(0, 'R', { job });
  const h = await setup(t);
  await deliver(h, s(5));
  await answerPair(h, list(0), nav(0, { failed: true }));
  assert.equal(panel(h).loaded, true);
  assert.deepEqual(buttons(h), [false, false]);
  await deliver(h, s(5));
  pairCount(h, 1);
  await deliver(h, s(6));
  pairCount(h, 2);
  await answerPair(h);
  assert.deepEqual(buttons(h), [true, true]);
});

test('D4.playlist.items current is local and changes before intake; empty title and missing row', async (t) => {
  const h = await setup(t);
  const track = (name, job, key) => state(0, name, { job, memory: { key, prefs: {}, song: null } });
  const loading = track('D', 5, KEY);
  await deliver(h, loading);
  const load = h.loader.calls.find((call) => call.job === 5);
  assert.ok(load);
  load.ok(fakeLoaded());
  await h.settle();
  await h.replyPost('api/load_report');
  await deliver(h, track('R', 5, KEY));
  await answerPair(h, list(0, { items: [
    row({ key: KEY.toUpperCase(), current: false }),
    row({ key: OTHER, title: '', status: 'needs_split', current: true }),
    row({ key: 'c', status: 'missing' }),
  ] }), nav(0));
  await deliver(h, track('R', 5, KEY));
  assert.deepEqual(panel(h).items, [
    { ...row({ key: KEY.toUpperCase() }), current: true, canOpen: true },
    { key: OTHER, title: null, status: 'needs_split', current: false, canOpen: true },
    { ...row({ key: 'c', status: 'missing' }), current: false, canOpen: false },
  ]);
  await deliver(h, track('R', 6, OTHER));
  assert.deepEqual(panel(h).items.map((item) => item.current), [false, true, false]);
});

test('D4.canPlaylistNext D4.canPlaylistPrev D5.06 Repeat uses each cached nav row immediately', async (t) => {
  const h = await setup(t);
  await deliver(h, state());
  const expected = [[true, false], [false, true], [true, true], [false, false]];
  await answerPair(h, list(0), nav(0, {
    nav: Object.fromEntries(MODES.map((mode, i) => [mode, directions(...expected[i])])),
  }));
  const polls = h.net.all('api/state').length;
  MODES.forEach((mode, i) => {
    h.core.setRepeatMode(mode);
    assert.deepEqual(buttons(h), expected[i]);
    pairCount(h, 1);
    assert.equal(h.net.all('api/state').length, polls);
    assert.equal(h.posts().length, 0);
  });
  await deliver(h, state());
  pairCount(h, 1);
});

test('D4.ports D5.07 pending and advance wait gate buttons; select stays open during advance wait', async (t) => {
  const s = state();
  const h = await loaded(t, s);
  assert.deepEqual(buttons(h), [true, true]);
  const go = h.core.playlistNext();
  await h.settle();
  const request = pending(h, GO, 'POST');
  assert.deepEqual(buttons(h), [false, false]);
  assert.equal(panel(h).items[0].canOpen, false);
  request.reply({ accepted: true, action: 'open' });
  await h.settle();
  await drain(h, s);
  assert.equal((await completed(h, go)).accepted, true);
  await answerPair(h);
  assert.deepEqual(buttons(h), [false, false]);
  assert.equal(panel(h).items[0].canOpen, true);
  for (const action of ['playlistNext', 'playlistPrev']) {
    assert.deepEqual(await completed(h, h.core[action]()), { accepted: false, reason: null, sent: false });
  }
  const select = h.core.playlistSelect(KEY);
  await h.replyPost(SELECT, { accepted: false, reason: 'state' });
  await drain(h, s);
  assert.equal((await completed(h, select)).sent, true);
  await answerPair(h);
  assert.deepEqual(buttons(h), [true, true]);
});

test('D4.ports false navigation does not suppress the existing next, prev and select calls', async (t) => {
  const h = await setup(t);
  const s = state();
  const blocked = nav(0, { nav: Object.fromEntries(MODES.map((mode) => [mode, directions(false, false)])) });
  await deliver(h, s);
  await answerPair(h, list(0), blocked);
  for (const [method, path, args] of [
    ['playlistNext', GO, []], ['playlistPrev', GO, []], ['playlistSelect', SELECT, [KEY]],
  ]) {
    const op = h.core[method](...args);
    await h.replyPost(path, { accepted: false, reason: 'state' });
    await drain(h, s);
    assert.equal((await completed(h, op)).sent, true);
    await answerPair(h, list(0), blocked);
  }
  assert.deepEqual(buttons(h), [false, false]);
  pairCount(h, 4);
});

for (const name of ['A', 'S', 'R', 'B', 'C', 'D', 'G']) {
  test('D4.ports view follows 024 state restriction in ' + name, async (t) => {
    const allowed = ['A', 'S', 'R'].includes(name);
    const h = await loaded(t, state(0, name, { job: ['B', 'C', 'D', 'R'].includes(name) ? 5 : null }));
    assert.deepEqual(buttons(h), [allowed, allowed]);
    assert.equal(panel(h).items[0].canOpen, allowed);
  });
}

for (const [label, without] of [
  ['absent', st('A')], ['malformed', state(0, 'A', { playlist: { rev: -1, picking: false } })],
]) {
  test('D4.reset D5.12 drops loaded data and retry on ' + label + ' playlist', async (t) => {
    const h = await loaded(t);
    await deliver(h, state(1));
    await answerPair(h, list(1), nav(2));
    await deliver(h, without);
    pairCount(h, 2);
    assert.deepEqual(panel(h), unavailable);
    assert.deepEqual(buttons(h), [false, false]);
    await deliver(h, state(1));
    pairCount(h, 3);
    assert.deepEqual(panel(h), { ...unavailable, available: true });
    await answerPair(h, list(1), nav(1));
    assert.deepEqual(buttons(h), [true, true]);
    await deliver(h, state(1));
    pairCount(h, 3);
  });
}
