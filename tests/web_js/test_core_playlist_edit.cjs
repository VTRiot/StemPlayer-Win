'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { boot, st, exs, feat, Core } = require('./core_support.cjs');

const LIST = 'api/playlist';
const NAV = 'api/playlist_nav';
const PICK = 'api/playlist_pick';
const ADD = 'api/playlist_add';
const REMOVE = 'api/playlist_remove';
const MOVE = 'api/playlist_move';
const [A, B, C, D, E, F] = ['a', 'b', 'c', 'd', 'e', 'f'].map(letter => letter.repeat(64));
const MODES = ['off', 'all', 'one', 'shuffle'];
const state = (playlist = {}, phase = 'A', extra = {}) =>
  st(phase, { playlist: { rev: 0, seq: 0, picking: false, last_pick: null, ...playlist }, ...extra });
const base = state();
const absent = st('A');
const row = key => ({ key, title: key[0], status: 'ready' });
const list = (rev = 0, keys = [A, B, C], extra = {}) =>
  ({ rev, max: 9, failed: false, items: keys.map(row), ...extra });
const nav = (rev = 0) => ({
  rev, failed: false, nav: Object.fromEntries(MODES.map(mode => [mode, { next: true, prev: true }])),
});
const result = (accepted, reason = null, counts = {}) => ({
  accepted, reason, added: 0, duplicate: 0, unsupported: 0, unreadable: 0, full: 0, over_batch: 0,
  ...counts,
});
const first = result(true, null, { added: 1 });
const second = result(true, null, { added: 2, duplicate: 1, unsupported: 3, unreadable: 1, full: 2, over_batch: 4 });
const failure = result(false, 'request_failed');
const refused = { accepted: false, reason: null, sent: false };
const edit = h => h.view().playlistEdit;
const keys = h => h.view().playlist.items.map(item => item.key);
const rec = (n, outcome = first) => ({ n, ...outcome });

async function setup(t) {
  const h = await boot();
  t.after(() => h.core.dispose());
  return h;
}

function pending(h, path, method = 'GET') {
  const requests = h.net.pending(path);
  assert.equal(requests.length, 1, path);
  assert.equal(requests[0].method, method, path);
  return requests[0];
}

async function drain(h, snapshot) {
  for (let i = 0; i < 8; i++) {
    await h.advance(0);
    if (!h.queries().length) return;
    await h.answer(snapshot);
  }
  await h.advance(0);
  assert.equal(h.queries().length, 0, 'state queries did not drain');
}

async function deliver(h, snapshot = base) {
  await h.advance(0);
  if (!h.queries().length) await h.advance(h.pollMs);
  pending(h, 'api/state');
  await drain(h, snapshot);
}

async function answerPair(h, listing = list(), navigation = nav(listing.rev)) {
  pending(h, LIST).reply(listing);
  pending(h, NAV).reply(navigation);
  await h.settle();
}

async function loaded(t, snapshot = base, listing = list(snapshot.playlist.rev)) {
  const h = await setup(t);
  await deliver(h, snapshot);
  await answerPair(h, listing);
  return h;
}

async function completed(h, promise) {
  assert.equal(typeof promise?.then, 'function');
  const unresolved = Symbol('unresolved');
  const value = await Promise.race([promise, h.settle().then(() => unresolved)]);
  assert.notEqual(value, unresolved, 'operation remained pending after replies');
  return value;
}

async function refuse(h, invoke, paths = [ADD, REMOVE, MOVE]) {
  const before = paths.map(path => h.posts(path).length);
  assert.deepEqual(await completed(h, invoke()), refused);
  assert.deepEqual(paths.map(path => h.posts(path).length), before);
}

async function start(h, invoke, path, body) {
  const count = h.posts(path).length;
  const operation = invoke();
  await h.settle();
  assert.equal(h.posts(path).length, count + 1, path);
  const request = pending(h, path, 'POST');
  if (body !== undefined) assert.deepEqual(request.body, body);
  return { operation, request };
}

const remove = h => start(h, () => h.core.playlistRemove(A), REMOVE, { key: A });
const pick = h => start(h, () => h.core.playlistPick(), PICK, {});

async function denyPick(h) {
  const before = h.posts(PICK).length;
  h.core.playlistPick();
  await h.settle();
  assert.equal(h.posts(PICK).length, before);
}

async function settlePost(h, sent) {
  await h.settle();
  if (sent.request.path !== PICK) return completed(h, sent.operation);
}

async function finish(h, sent, reply = { accepted: true, reason: null }) {
  sent.request.reply(reply);
  return settlePost(h, sent);
}

async function offline(h) {
  // Flush any stale query first. Each subsequent fake failure counts once.
  for (let i = 0; i < h.failLimit + 2 && h.view().screen !== 'offline'; i++) {
    await h.advance(0);
    if (!h.queries().length) await h.advance(h.pollMs);
    await h.failOne('network');
  }
  assert.equal(h.view().screen, 'offline');
}

async function expire(h, sent, snapshot) {
  const deadline = h.timers.now + h.postMs;
  await drain(h, snapshot);
  while (h.timers.now + h.pollMs < deadline) {
    await h.advance(h.pollMs);
    await drain(h, snapshot);
    assert.equal(sent.request.aborted, false);
  }
  await h.advance(deadline - h.timers.now);
  assert.equal(sent.request.aborted, true);
  return settlePost(h, sent);
}

const libraryRow = (id, key, extra = {}) => ({
  id, key, title: id, seconds: 3, bytes: 5, valid: true,
  stale: false, unexpected: false, song_exists: true, mtime_ns: 1, ...extra,
});
const candidate = libraryRow(D, D.toUpperCase());
const inList = libraryRow(A, A.toUpperCase());
const otherCandidate = libraryRow(E, E);

async function openLibrary(h, items = [candidate], extra = {}) {
  assert.equal(h.core.openLibrary(), true);
  await h.settle();
  await answerLibrary(h, items, extra);
}

async function answerLibrary(h, items, extra = {}) {
  pending(h, 'api/library').reply({
    items, count: items.length, total_bytes: 5, warn_bytes: 100, warn: false,
    tags_pending: false, failed: false, ...extra,
  });
  await h.settle();
}

for (const [label, prepare, id] of [
  ['closed window', async h => {
    await openLibrary(h);
    assert.equal(h.core.closeLibrary(), true);
  }, D],
  ['confirming', async h => {
    await openLibrary(h);
    assert.equal(h.core.libraryAskDelete(D), true);
  }, D],
  ['open reply pending', async h => {
    await openLibrary(h, [candidate, otherCandidate]);
    await start(h, () => h.core.libraryOpenSong(E), 'api/library_open');
  }, D],
  ['delete reply pending', async h => {
    await openLibrary(h, [candidate, otherCandidate], { tags_pending: true });
    assert.equal(h.core.libraryAskDelete(E), true);
    await start(h, () => h.core.libraryConfirmDelete(), 'api/library_delete');
    // The library refresh clears confirmation when the selected row disappears,
    // while the delete reply is still pending and the separate add row stays valid.
    const deadline = h.timers.now + Core.DEFAULTS.libraryTagPollSec * 1000;
    while (h.timers.now < deadline) {
      await h.advance(Math.min(h.pollMs, deadline - h.timers.now));
      await drain(h, base);
    }
    await answerLibrary(h, [candidate]);
    assert.equal(h.view().library.confirm, null);
    assert.equal(h.view().library.busy, true);
  }, D],
  ['row absent', h => openLibrary(h), E],
  ['invalid row', h => openLibrary(h, [{ ...candidate, valid: false }]), D],
  ['non-string key', h => openLibrary(h, [{ ...candidate, key: null }]), D],
  ['already listed ignoring case', h => openLibrary(h, [inList]), A],
]) {
  test('D2.01 add refuses: ' + label, async t => {
    const h = await loaded(t);
    await prepare(h);
    assert.equal(edit(h).canEdit, true);
    await refuse(h, () => h.core.playlistAdd(id));
  });
}

test('D2.01 full list sends the original id and key and shows full', async t => {
  const h = await loaded(t, base, list(0, [A, B, C], { max: 3 }));
  await openLibrary(h);
  const sent = await start(h, () => h.core.playlistAdd(D), ADD, { id: D, key: candidate.key });
  assert.deepEqual(await finish(h, sent, { accepted: false, reason: 'full' }),
    { accepted: false, reason: 'full', sent: true });
  assert.deepEqual(edit(h).note, { op: 'add', reason: 'full' });
});

test('D2.02 remove requires a listed key and sends only the key', async t => {
  const h = await loaded(t);
  await refuse(h, () => h.core.playlistRemove(E));
  assert.deepEqual(await finish(h, await remove(h)), { accepted: true, reason: null, sent: true });
});

for (const [label, key, step] of [
  ['zero step', B, 0], ['step greater than one', A, 2], ['string step', B, '-1'],
  ['absent key', E, 1], ['above first', A, -1], ['below last', C, 1],
]) {
  test('D2.03 move refuses: ' + label, async t => {
    const h = await loaded(t);
    await refuse(h, () => h.core.playlistMoveBy(key, step));
  });
}

test('D2.03 move down sends zero-based destination', async t => {
  const h = await loaded(t);
  const sent = await start(h, () => h.core.playlistMoveBy(B, 1), MOVE, { key: B, to: 2 });
  await finish(h, sent);
});

for (const [label, prepare] of [
  ['disposed', async h => h.core.dispose()],
  ['offline', offline],
  ['parent unsupported', h => deliver(h, absent)],
  ['list failed', async h => {
    await deliver(h, state({ rev: 1 }));
    await answerPair(h, list(1, [], { failed: true }));
  }],
  ['rev mismatch', h => deliver(h, state({ rev: 1 }))],
  ['editing', remove],
  ['post-edit wait', async h => finish(h, await remove(h))],
]) {
  test('D2.canEdit D5.canEdit refuses while ' + label, async t => {
    const h = await loaded(t);
    await prepare(h);
    assert.equal(edit(h).canEdit, false);
    await refuse(h, () => h.core.playlistRemove(B));
  });
}

test('D2.canEdit refuses before the first list has been applied', async t => {
  const h = await setup(t);
  await deliver(h);
  assert.equal(edit(h).canEdit, false);
  await refuse(h, () => h.core.playlistRemove(A));
});

for (const phase of ['A', 'S', 'B', 'C', 'D', 'R', 'G']) {
  test('D2.canEdit parent state ' + phase + ' does not gate editing', async t => {
    const job = ['B', 'C', 'D', 'R', 'G'].includes(phase) ? 5 : null;
    const h = await loaded(t, state({}, phase, { job }));
    assert.equal(h.view().state, phase);
    assert.equal(edit(h).canEdit, true);
    await finish(h, await remove(h));
  });
}

test('D6.01 D5.busy overlapping edits are refused during POST and intake', async t => {
  const h = await loaded(t);
  assert.equal(edit(h).busy, false);
  const sent = await remove(h);
  assert.equal(edit(h).busy, true);
  await refuse(h, () => h.core.playlistMoveBy(B, 1));
  await finish(h, sent);
  assert.equal(edit(h).busy, true);
  await refuse(h, () => h.core.playlistMoveBy(B, 1));
  await deliver(h);
  await answerPair(h);
  assert.equal(edit(h).busy, false);
});

for (const beforeReply of [true, false]) {
  test((beforeReply ? 'D6.02' : 'D6.03') + ' D2.wait two upward moves use the refreshed positions', async t => {
    const h = await loaded(t);
    const previous = state({ seq: 1 });
    await deliver(h, previous); // An unrelated pair was issued before the move.
    const up = to => start(h, () => h.core.playlistMoveBy(C, -1), MOVE, { key: C, to });
    const sent = await up(1);
    if (!beforeReply) await finish(h, sent);
    const oldRows = [row(A), row(B), { ...row(C), status: 'needs_split' }];
    await answerPair(h, list(0, [], { items: oldRows }));
    assert.deepEqual(keys(h), [A, B, C]);
    assert.equal(h.view().playlist.items[2].status, 'needs_split');
    await refuse(h, () => h.core.playlistMoveBy(C, -1));
    if (beforeReply) await finish(h, sent);
    assert.equal(edit(h).busy, true);
    const moved = state({ rev: 1, seq: 1 });
    await deliver(h, moved);
    await answerPair(h, list(1, [A, C, B]));
    assert.equal(edit(h).busy, false);
    await finish(h, await up(0));
  });
}

test('D6.03 D2.wait a pre-POST pair with the same rev cannot release the wait', async t => {
  const h = await loaded(t);
  const sameRev = state({ seq: 1 });
  await deliver(h, sameRev);
  await finish(h, await remove(h), { accepted: false, reason: 'write_failed' });
  await answerPair(h);
  assert.equal(edit(h).busy, true);
  await deliver(h, sameRev);
  await answerPair(h);
  assert.equal(edit(h).canEdit, true);
});

for (const [label, badList, badNav, waiting] of [
  ['D6.04 unusable list', list(0, [A], { items: [{ key: A }] }), nav(), true],
  ['D6.05 bad navigation', list(0, [B, C]), { rev: 0 }, false],
]) {
  test(label, async t => {
    const h = await loaded(t);
    await finish(h, await remove(h));
    await deliver(h);
    await answerPair(h, badList, badNav);
    assert.equal(edit(h).busy, waiting);
    assert.deepEqual(keys(h), waiting ? [A, B, C] : [B, C]);
    if (waiting) await refuse(h, () => h.core.playlistRemove(B));
    else {
      assert.equal(edit(h).canEdit, true);
      assert.equal(h.view().canPlaylistNext, false);
      assert.equal(h.view().canPlaylistPrev, false);
    }
    await deliver(h);
    await answerPair(h, list(0, [B, C]));
    assert.equal(edit(h).canEdit, true);
  });
}

for (const when of ['POST pending', 'after POST']) {
  for (const event of ['D6.06 offline', 'D6.07 parent stops reporting']) {
    test(event + ' during ' + when, async t => {
      const h = await loaded(t);
      const sent = await remove(h);
      const reply = { accepted: false, reason: 'write_failed' };
      if (when === 'after POST') await finish(h, sent, reply);
      if (event.startsWith('D6.06')) {
        await offline(h);
        assert.equal(edit(h).busy, true);
      } else {
        await deliver(h, absent);
        assert.deepEqual(edit(h), unavailable);
      }
      await deliver(h);
      await answerPair(h);
      if (when === 'POST pending') {
        assert.equal(edit(h).busy, true);
        await finish(h, sent, reply);
        if (event.startsWith('D6.07')) assert.equal(edit(h).note, null);
        await deliver(h);
        await answerPair(h);
      }
      assert.equal(edit(h).busy, false);
      assert.equal(edit(h).canEdit, true);
    });
  }
}

for (const [label, answer, reason] of [
  ['accepted', r => r.reply({ accepted: true, reason: null }), null],
  ['refused with reason', r => r.reply({ accepted: false, reason: 'not_found' }), 'not_found'],
  ['refused without reason', r => r.reply({ accepted: false }), 'request_failed'],
  ['bad JSON', r => r.badJson(), 'request_failed'],
  ['HTTP error', r => r.reply({ accepted: false, reason: 'not_found' }, 500), 'request_failed'],
  ['network failure', r => r.fail(), 'request_failed'],
  ['timeout', null, 'request_failed'],
]) {
  test('D3.result ' + label, async t => {
    const h = await loaded(t);
    const sent = await remove(h);
    if (answer) {
      answer(sent.request);
      await completed(h, sent.operation);
    } else {
      assert.deepEqual(await expire(h, sent, base), refused);
    }
    assert.deepEqual(edit(h).note, reason === null ? null : { op: 'remove', reason });
    assert.equal(edit(h).busy, true);
    await deliver(h);
    await answerPair(h);
    assert.equal(edit(h).busy, false);
  });
}

for (const action of ['another edit', 'dismiss', 'parent stops reporting']) {
  test('D3.clear ' + action, async t => {
    const h = await loaded(t);
    const move = await start(h, () => h.core.playlistMoveBy(B, -1), MOVE, { key: B, to: 0 });
    await finish(h, move, { accepted: false, reason: 'write_failed' });
    assert.deepEqual(edit(h).note, { op: 'move', reason: 'write_failed' });
    await deliver(h);
    await answerPair(h);
    if (action === 'another edit') await remove(h);
    if (action === 'dismiss') assert.equal(h.core.playlistDismiss(), true);
    if (action === 'parent stops reporting') await deliver(h, absent);
    assert.equal(edit(h).note, null);
  });
}

const unavailable = {
  canEdit: false, busy: false, note: null, canPick: false, picking: false, pickResult: null,
  libraryAddable: [], libraryInList: [],
};

function assertPick(h, picking, canPick, pickResult) {
  const v = edit(h);
  assert.deepEqual([v.picking, v.canPick, v.pickResult], [picking, canPick, pickResult]);
}

async function main(t, extra = {}) {
  const h = await setup(t);
  const track = { job: 5, memory: { key: A, prefs: {}, song: null }, ...extra };
  const playingState = state({}, 'R', track);
  await deliver(h, state({}, 'D', track));
  await answerPair(h);
  const load = h.loader.calls.find(call => call.job === 5 && !call.settled);
  assert.ok(load);
  load.ok();
  await h.settle();
  await h.replyPost('api/load_report');
  await deliver(h, playingState);
  await answerPair(h);
  assert.equal(h.view().screen, 'main');
  return { h, playingState };
}

for (const [label, prepare] of [
  ['disposed', async h => h.core.dispose()],
  ['offline', offline],
  ['unsupported parent', h => deliver(h, absent)],
  ['parent is picking', h => deliver(h, state({ picking: true }))],
  ['song dialog POST pending', h => start(h, () => h.core.pickSong(), 'api/pick')],
]) {
  test('D4.canPick D5.canPick refuses while ' + label, async t => {
    const h = await loaded(t);
    await prepare(h);
    assert.equal(edit(h).canPick, false);
    await denyPick(h);
  });
}

for (const kind of ['parent flag', 'local export POST']) {
  test('D4.canPick blocks export picker: ' + kind, async t => {
    const { h, playingState } = await main(t, { features: feat(true), export: exs({ job: 5 }) });
    if (kind === 'parent flag') {
      await deliver(h, { ...playingState, export: exs({ job: 5, picking: true }) });
    } else {
      assert.equal(h.core.openExport(), true);
      await start(h, () => h.core.exportPick(), 'api/export_pick');
    }
    assert.equal(h.view().exportPicking, true);
    assert.equal(edit(h).canPick, false);
    await denyPick(h);
  });
}

for (const availability of ['not loaded', 'failed', 'edit POST pending', 'post-edit wait']) {
  test('D4.canPick permits picking with ' + availability, async t => {
    const h = await setup(t);
    await deliver(h);
    if (availability === 'failed') await answerPair(h, list(0, [], { failed: true }));
    if (availability === 'edit POST pending' || availability === 'post-edit wait') {
      await answerPair(h);
      const sent = await remove(h);
      if (availability === 'post-edit wait') await finish(h, sent);
    }
    assert.equal(edit(h).canPick, true);
    const sent = await pick(h);
    assertPick(h, true, false, null);
    await denyPick(h);
    await finish(h, sent, first);
    assertPick(h, true, false, first);
    await deliver(h);
    assertPick(h, false, true, first);
  });
}

test('D4.picking D5.picking tracks the parent flag independently', async t => {
  const h = await loaded(t);
  await deliver(h, state({ picking: true }));
  assertPick(h, true, false, null);
  await denyPick(h);
  await deliver(h);
  assertPick(h, false, true, null);
});

for (const [label, reply, expected] of [
  ['normalizes counters', result(true, null, {
    added: -1, duplicate: '1', unsupported: 1.5, unreadable: null, full: true, over_batch: 2,
  }), result(true, null, { over_batch: 2 })],
  ['keeps counts and refusal reason', result(false, 'write_failed', { added: 2, duplicate: 1 }),
    result(false, 'write_failed', { added: 2, duplicate: 1 })],
  ['fills missing reason and counts', { accepted: false }, failure],
  ['suppresses cancelled dialog', result(false, 'dialog_cancelled'), null],
]) {
  test('D4.result.01 D5.pickResult 200 JSON ' + label, async t => {
    const h = await loaded(t);
    await finish(h, await pick(h), reply);
    assertPick(h, true, false, expected);
    await deliver(h);
    assertPick(h, false, true, expected);
  });
}

for (const [label, respond] of [
  ['network', r => r.fail()], ['HTTP 500', r => r.reply(second, 500)],
  ['HTTP 201', r => r.reply(second, 201)], ['bad JSON', r => r.badJson()],
  ['bad accepted', r => r.reply({ ...second, accepted: 'true' })], ['null JSON', r => r.reply(null)],
]) {
  test('D4.result.02 abnormal POST waits for state: ' + label, async t => {
    const h = await loaded(t);
    const sent = await pick(h);
    respond(sent.request);
    await settlePost(h, sent);
    assertPick(h, true, false, null);
    await deliver(h, state({ last_pick: rec(1, first) }));
    assertPick(h, false, true, first);
  });
}

for (const [label, last, picking, expected] of [
  ['D4.result.02a newer n wins even if parent is picking', rec(8, second), true, second],
  ['D4.result.02b same n while picking', rec(7, second), true, null],
  ['D4.result.02b lower n while picking', rec(6, second), true, null],
  ['D4.result.02c same n after picker closes', rec(7, second), false, failure],
  ['D4.result.02c lower n after picker closes', rec(6, second), false, failure],
  ['D4.result.02c missing record after picker closes', null, false, failure],
  ['D4.result.02c invalid n string', rec('8', second), false, failure],
  ['D4.result.02c invalid n fraction', rec(8.5, second), false, failure],
  ['D4.result.02c invalid n negative', rec(-1, second), false, failure],
  ['D4.result.02c invalid accepted', { ...rec(8, second), accepted: 1 }, false, failure],
  ['D4.result.02a recovered cancellation', rec(8, result(false, 'dialog_cancelled')), false, null],
  ['D4.result.02a recovered partial exception', rec(8, result(false, null, { added: 1 })),
    false, result(false, 'request_failed', { added: 1 })],
  ['D4.result.02a recovered malformed counts', rec(8, { accepted: true, added: -1, full: 2 }),
    false, result(true, null, { full: 2 })],
]) {
  test(label, async t => {
    const h = await loaded(t, state({ last_pick: rec(7) }));
    const sent = await pick(h);
    sent.request.fail();
    await settlePost(h, sent);
    await deliver(h, state({ last_pick: last, picking }, 'S'));
    assert.equal(h.view().state, 'S', 'malformed last_pick must not discard state');
    assertPick(h, picking, !picking, expected);
    if (picking && expected === null) {
      await deliver(h, state({ last_pick: rec(8, second) }, 'S'));
      assertPick(h, false, true, second);
    }
  });
}

for (const initial of [null, rec('90'), { ...rec(90), accepted: 'yes' }]) {
  test('D4.result.02a missing or malformed baseline n is zero: ' + JSON.stringify(initial), async t => {
    const h = await loaded(t, state({ last_pick: initial }));
    const sent = await pick(h);
    sent.request.fail();
    await settlePost(h, sent);
    await deliver(h, state({ last_pick: rec(0, second), picking: true }));
    assertPick(h, true, false, null);
    await deliver(h, state({ last_pick: rec(1, second) }));
    assertPick(h, false, true, second);
  });
}

test('D6.09 D6.10 D6.11 D6.12 slow picker exposes partial list then all songs and counts', async t => {
  const h = await loaded(t);
  const sent = await pick(h);
  const part = state({ rev: 1, picking: true });
  await deliver(h, part);
  await answerPair(h, list(1, [A, B, C, D]));
  assert.deepEqual(keys(h), [A, B, C, D]);
  assert.equal(h.net.all(LIST).length, 2);
  const queryCount = h.net.all('api/state').length;
  await expire(h, sent, part);
  assert.ok(h.net.all('api/state').length > queryCount);
  assert.equal(h.net.all('api/state').some(request => request.aborted), false);
  await deliver(h, part);
  assertPick(h, true, false, null);
  await denyPick(h);
  assert.equal(h.core.playlistDismiss(), false);
  assert.equal(h.net.all(LIST).length, 2, 'pick POST must not set the playlist retry flag');

  const done = state({ rev: 1, seq: 1, last_pick: rec(1, second) });
  await deliver(h, done);
  assertPick(h, false, true, second);
  assert.equal(h.net.all(LIST).length, 3);
  await answerPair(h, list(1, [A, B, C, D, E]));
  assert.deepEqual(keys(h), [A, B, C, D, E]);
  await deliver(h, done);
  assert.equal(h.net.all(LIST).length, 3);
});

test('D6.13 second pick cannot claim the first pick result', async t => {
  const h = await loaded(t);
  const prior = await pick(h);
  await h.advance(h.pollMs);
  const stale = pending(h, 'api/state');
  await finish(h, prior, first);
  assertPick(h, true, false, first);
  await denyPick(h);
  const firstDone = state({ rev: 1, seq: 1, last_pick: rec(1) });
  stale.reply(base);
  await h.advance(0);
  assertPick(h, true, false, first);
  await denyPick(h);
  await deliver(h, firstDone);
  await answerPair(h, list(1, [A, B, C, D]));
  const sent = await pick(h);
  assertPick(h, true, false, null);
  sent.request.fail();
  await settlePost(h, sent);
  await deliver(h, state({ ...firstDone.playlist, picking: true }));
  assertPick(h, true, false, null);
  await deliver(h, state({ rev: 2, seq: 2, last_pick: rec(2, second) }));
  assertPick(h, false, true, second);
  await answerPair(h, list(2, [A, B, C, D, E, F]));
});

for (const stage of ['POST pending', 'result pending']) {
  test('D6.08 editing during ' + stage, async t => {
    const h = await loaded(t);
    const sent = await pick(h);
    if (stage === 'result pending') {
      sent.request.fail();
      await settlePost(h, sent);
      await deliver(h, state({ picking: true }));
    }
    assert.equal(edit(h).canEdit, true);
    const move = await start(h, () => h.core.playlistMoveBy(C, -1), MOVE, { key: C, to: 1 });
    await finish(h, move);
    assert.equal(edit(h).picking, true);
  });
}

const openPicker = state({ picking: true });
const latestPick = state({ last_pick: rec(1, second) });
const stages = ['idle', 'POST', 'after-known', 'after-unknown', 'waiting'];

async function reachStage(t, stage) {
  const h = await loaded(t);
  const sent = await pick(h);
  if (stage === 'POST') return { h, sent, visible: [true, false, null] };
  if (stage === 'after-known' || stage === 'idle') {
    await finish(h, sent, first);
    if (stage === 'after-known') return { h, visible: [true, false, first] };
    await deliver(h, state({ last_pick: rec(1) }));
    return { h, visible: [false, true, first] };
  }
  sent.request.fail();
  await settlePost(h, sent);
  if (stage === 'waiting') await deliver(h, openPicker);
  return { h, visible: [true, false, null] };
}

for (const [stage, reported, after] of [
  ['idle', [false, true, first], [false, true, null]],
  ['POST', [true, false, null], [true, false, null]],
  ['after-known', [false, true, first], [false, true, null]],
  ['after-unknown', [false, true, second], [false, true, null]],
  ['waiting', [false, true, second], [false, true, null]],
]) {
  for (const online of [true, false]) {
    for (const reports of [true, false]) {
      const id = online ? (reports ? '01' : '02') : '04';
      test('D4.stage.' + id + ' ' + stage + ' ' + (online ? 'online' : 'reconnect') +
        ' ' + (reports ? 'reported' : 'unreported'), async t => {
        const { h, sent } = await reachStage(t, stage);
        if (!online) await offline(h);
        if (reports) {
          await deliver(h, latestPick);
          assertPick(h, ...reported);
          if (sent) {
            await finish(h, sent, first);
            assertPick(h, true, false, first);
            await deliver(h, latestPick);
            assertPick(h, false, true, first);
          }
        } else {
          await deliver(h, absent);
          assert.deepEqual(edit(h), unavailable);
          await deliver(h, latestPick);
          assertPick(h, ...after);
          if (sent) {
            await denyPick(h);
            await finish(h, sent, first);
            assertPick(h, true, false, null);
            await deliver(h, latestPick);
            assertPick(h, false, true, null);
          }
        }
      });
    }
  }
}

for (const stage of stages) {
  test('D4.stage.03 offline preserves ' + stage, async t => {
    const { h, visible } = await reachStage(t, stage);
    await offline(h);
    assertPick(h, visible[0], false, visible[2]);
  });

  test('D4.stage.06 dismiss in ' + stage, async t => {
    const { h, sent, visible } = await reachStage(t, stage);
    const hadResult = stage === 'idle' || stage === 'after-known';
    assert.equal(h.core.playlistDismiss(), hadResult);
    assertPick(h, visible[0], visible[1], null);
    if (sent) {
      await finish(h, sent, first);
      assertPick(h, true, false, first);
    } else {
      await deliver(h, latestPick);
      const recovered = stage === 'after-unknown' || stage === 'waiting';
      assertPick(h, false, true, recovered ? second : null);
    }
  });

  test('D4.stage.07 pick in ' + stage, async t => {
    const { h } = await reachStage(t, stage);
    if (stage === 'idle') {
      await pick(h);
      assertPick(h, true, false, null);
    } else {
      await denyPick(h);
    }
  });

  test('D4.stage.08 D6.15 dispose during ' + stage, async t => {
    const { h, sent } = await reachStage(t, stage);
    const notifications = [];
    h.core.subscribe(reason => notifications.push(reason));
    await h.advance(0);
    if (!h.queries().length) await h.advance(h.pollMs);
    const query = pending(h, 'api/state');
    const count = notifications.length;
    const outcome = edit(h).pickResult;
    // Queue replies just before disposal, so they can reach the core after disposal.
    if (sent) sent.request.reply(second);
    query.reply(latestPick);
    h.core.dispose();
    await h.advance(h.postMs);
    assert.equal(notifications.length, count);
    assert.deepEqual(edit(h).pickResult, outcome);
  });
}

for (const answer of ['valid reply', 'invalid reply']) {
  test('D4.stage.05 ignores ' + answer + ' after playlist support disappears mid-POST', async t => {
    const { h, sent } = await reachStage(t, 'POST');
    await deliver(h, absent);
    await deliver(h, latestPick);
    if (answer === 'valid reply') sent.request.reply(second);
    else sent.request.badJson();
    await settlePost(h, sent);
    assertPick(h, true, false, null);
    await deliver(h, latestPick);
    assertPick(h, false, true, null);
  });
}

test('D4.stage.05 POST moves to after-reply and retains recovery until a state is applied', async t => {
  const { h, sent } = await reachStage(t, 'POST');
  await deliver(h, latestPick);
  assertPick(h, true, false, null);
  sent.request.fail();
  await settlePost(h, sent);
  assertPick(h, true, false, null);
  await deliver(h, latestPick);
  assertPick(h, false, true, second);
});

test('D5.libraryAddable D5.libraryInList IDs follow library order and membership', async t => {
  const h = await loaded(t);
  assert.deepEqual(edit(h).libraryAddable, []);
  assert.deepEqual(edit(h).libraryInList, []);
  const third = libraryRow(B, C);
  const invalid = libraryRow(C, B, { valid: false });
  await openLibrary(h, [otherCandidate, third, candidate, inList, invalid]);
  assert.deepEqual(edit(h).libraryAddable, [E, D]);
  assert.deepEqual(edit(h).libraryInList, [B, A, C]);
  const sent = await remove(h);
  assert.deepEqual(edit(h).libraryAddable, []);
  assert.deepEqual(edit(h).libraryInList, [B, A, C]);
  await finish(h, sent);
  await deliver(h, state({ rev: 1 }));
  await answerPair(h, list(1, [B, C]));
  assert.deepEqual(edit(h).libraryAddable, [E, D, A]);
  assert.deepEqual(edit(h).libraryInList, [B, C]);
  assert.equal(h.core.closeLibrary(), true);
  assert.deepEqual(edit(h).libraryAddable, []);
  assert.deepEqual(edit(h).libraryInList, []);
});

test('D5.libraryInList is empty before any list is applied', async t => {
  const h = await setup(t);
  await deliver(h);
  await openLibrary(h, [inList]);
  assert.deepEqual(edit(h).libraryInList, []);
  assert.deepEqual(edit(h).libraryAddable, []);
});

test('D5.shape existing playlist and library views retain their keys', async t => {
  const h = await loaded(t);
  await openLibrary(h);
  const { library, playlist } = h.view();
  assert.deepEqual(Object.keys(playlist).sort(), ['available', 'count', 'failed', 'items', 'loaded', 'max']);
  assert.deepEqual(Object.keys(playlist.items[0]).sort(), ['canOpen', 'current', 'key', 'status', 'title']);
  assert.deepEqual(Object.keys(library).sort(), [
    'busy', 'canClose', 'confirm', 'count', 'failed', 'items', 'loading', 'note',
    'open', 'query', 'shown', 'totalBytes', 'warn', 'warnBytes',
  ]);
  assert.deepEqual(Object.keys(library.items[0]).sort(), [
    'artist', 'bytes', 'canDelete', 'canOpen', 'current', 'deleteBlock', 'folder', 'id', 'key',
    'seconds', 'stale', 'title', 'valid',
  ]);
});

test('D5.shape D5.copy D5.dismiss edits to a view cannot touch the core', async t => {
  const h = await loaded(t);
  await openLibrary(h, [candidate, inList]);
  await finish(h, await remove(h), { accepted: false, reason: 'write_failed' });
  await deliver(h);
  await answerPair(h);
  await finish(h, await pick(h), second);
  await deliver(h);
  const expected = {
    canEdit: true, busy: false, note: { op: 'remove', reason: 'write_failed' },
    canPick: true, picking: false, pickResult: second, libraryAddable: [D], libraryInList: [A],
  };
  assert.deepEqual(edit(h), expected);
  const view = edit(h);
  for (const mutate of [
    () => { view.canEdit = false; }, () => { view.note.reason = 'tampered'; },
    () => { view.pickResult.added = 100; },
    () => view.libraryAddable.push(A), () => view.libraryInList.pop(),
  ]) {
    try { mutate(); } catch (error) { assert.ok(error instanceof TypeError); }
  }
  assert.deepEqual(edit(h), expected);
  const updates = [];
  h.core.subscribe(() => updates.push(edit(h)));
  assert.equal(h.core.playlistDismiss(), true);
  assert.deepEqual(edit(h), { ...expected, note: null, pickResult: null });
  assert.ok(updates.some(view => view.note === null && view.pickResult === null));
  assert.equal(h.core.playlistDismiss(), false);
  await deliver(h, absent);
  assert.deepEqual(edit(h), unavailable);
});

test('D2.preservation editing the playing row preserves the mixer, advance and library note', async t => {
  const { h, playingState } = await main(t);
  const mixer = h.mixers.at(-1);
  h.core.play();
  assert.equal(mixer.state, 'playing');
  await openLibrary(h, [candidate, inList]);
  const lib = await start(h, () => h.core.libraryOpenSong(D), 'api/library_open');
  await finish(h, lib, { accepted: false, reason: 'busy' });
  await answerLibrary(h, [candidate, inList]);
  await deliver(h, playingState);
  const library = h.view().library;
  assert.equal(library.open, true);
  assert.notEqual(library.note, null);
  const go = await start(h, () => h.core.playlistNext(), 'api/playlist_go');
  await finish(h, go, { accepted: true, reason: null, action: 'open' });
  await deliver(h, playingState);
  if (h.net.pending(LIST).length) await answerPair(h);
  await refuse(h, () => h.core.playlistNext(), ['api/playlist_go']);

  const calls = mixer.calls.length;
  assert.equal(h.view().playlist.items[0].current, true);
  await finish(h, await remove(h));
  const removed = { ...playingState, playlist: { ...playingState.playlist, rev: 1 } };
  await deliver(h, removed);
  await answerPair(h, list(1, [B, C]));
  assert.deepEqual(keys(h), [B, C]);
  assert.equal(mixer.state, 'playing');
  assert.equal(mixer.calls.length, calls);
  assert.equal(h.mixers.at(-1), mixer);
  assert.equal(h.view().job, 5);
  assert.deepEqual(h.view().library, library);
  await refuse(h, () => h.core.playlistNext(), ['api/playlist_go']);

  const next = { ...removed, job: 6, memory: { key: B, prefs: {}, song: null } };
  await deliver(h, { ...next, state: 'D' });
  await answerPair(h, list(1, [B, C]));
  h.loader.calls.find(call => call.job === 6 && !call.settled).ok();
  await h.settle();
  await h.replyPost('api/load_report');
  await deliver(h, next);
  await answerPair(h, list(1, [B, C]));
  assert.equal(h.mixers.at(-1).state, 'playing', 'edit must preserve the existing autoplay intent');
});

for (const [label, act, path, body] of [
  ['next', h => h.core.playlistNext(), 'api/playlist_go', { job: 5, dir: 'next', from: 'button', mode: 'off' }],
  ['previous', h => h.core.playlistPrev(), 'api/playlist_go', { job: 5, dir: 'prev', from: 'button', mode: 'off' }],
  ['select', h => h.core.playlistSelect(B), 'api/playlist_select', { key: B }],
  ['ended', h => {
    const mixer = h.mixers.at(-1);
    mixer.state = 'stopped';
    mixer._emit('ended');
  }, 'api/playlist_go', { job: 5, dir: 'next', from: 'ended', mode: 'off' }],
]) {
  for (const [kind, mutate] of [['edit', remove], ['pick', pick]]) {
    test('D6.14 ' + label + ' during ' + kind + ' POST', async t => {
      const { h } = await main(t);
      const mutation = await mutate(h);
      if (label === 'ended') {
        act(h);
        await h.advance(0);
        const request = pending(h, path, 'POST');
        assert.deepEqual(request.body, body);
        request.reply({ accepted: false, reason: 'end' });
        await h.settle();
      } else {
        const playback = await start(h, () => act(h), path, body);
        if (kind === 'pick') assert.equal(edit(h).canEdit, true);
        await finish(h, playback, { accepted: false, reason: 'end' });
      }
      await finish(h, mutation, kind === 'pick' ? result(false, 'dialog_cancelled') : undefined);
    });
  }
}

for (const [label, path, invoke] of [
  ['next', 'api/playlist_go', h => h.core.playlistNext()],
  ['previous', 'api/playlist_go', h => h.core.playlistPrev()],
  ['select', 'api/playlist_select', h => h.core.playlistSelect(B)],
]) {
  test('D2.canEdit permits editing during ' + label + ' POST', async t => {
    const { h } = await main(t);
    const playback = await start(h, () => invoke(h), path);
    assert.equal(edit(h).canEdit, true);
    await finish(h, await remove(h));
    await finish(h, playback, { accepted: false, reason: 'state' });
  });
}

for (const label of ['edit POST', 'post-edit intake']) {
  test('D6.15 disposal blocks late replies during ' + label, async t => {
    const h = await loaded(t);
    const sent = await remove(h);
    const notifications = [];
    if (label === 'post-edit intake') {
      await finish(h, sent);
      await deliver(h);
    }
    h.core.subscribe(reason => notifications.push(reason));
    if (label === 'edit POST') sent.request.reply({ accepted: false, reason: 'write_failed' });
    else {
      pending(h, LIST).reply(list(0, [D, E]));
      pending(h, NAV).reply(nav());
    }
    h.core.dispose();
    await h.advance(h.postMs);
    assert.deepEqual(notifications, []);
    assert.deepEqual(keys(h), [A, B, C]);
    assert.equal(edit(h).note, null);
  });
}


// ---- 編集の後の一覧の取り直し・読めない返事・まとめて足す ----
for (const middle of ['none', 'offline', 'parent stops reporting']) {
  test('R2-1 a failed list after an edit is refetched until editing resumes: ' + middle, async t => {
    const h = await loaded(t);
    await finish(h, await remove(h));
    for (let i = 0; i < 2; i++) {
      const count = h.net.all(LIST).length;
      await deliver(h);
      assert.equal(h.net.all(LIST).length, count + 1, 'the failed list must be fetched again');
      await answerPair(h, list(0, [], { failed: true }));
      assert.equal(h.view().playlist.failed, true);
      assert.equal(edit(h).busy, true);
      assert.equal(edit(h).canEdit, false);
    }
    if (middle === 'offline') await offline(h);
    if (middle === 'parent stops reporting') await deliver(h, absent);
    await deliver(h);
    await answerPair(h, list(0, [B, C]));
    assert.equal(edit(h).busy, false);
    assert.equal(edit(h).canEdit, true);
    const count = h.net.all(LIST).length;
    await deliver(h);
    assert.equal(h.net.all(LIST).length, count, 'no refetch once the list is usable');
  });
}

test('R2-1 a failed list without an edit is not refetched', async t => {
  const h = await loaded(t);
  await deliver(h, state({ rev: 1 }));
  await answerPair(h, list(1, [], { failed: true }));
  const count = h.net.all(LIST).length;
  await deliver(h, state({ rev: 1 }));
  assert.equal(h.net.all(LIST).length, count);
  assert.equal(edit(h).busy, false);
});

for (const [label, reply] of [
  ['string', { accepted: 'false', reason: 'not_found' }], ['number', { accepted: 0, reason: 'not_found' }],
  ['null', { accepted: null, reason: 'not_found' }], ['missing', { reason: 'not_found' }],
]) {
  test('R2-2 an edit reply without a boolean accepted is unreadable: ' + label, async t => {
    const h = await loaded(t);
    await finish(h, await remove(h), reply);
    assert.deepEqual(edit(h).note, { op: 'remove', reason: 'request_failed' });
    assert.equal(edit(h).busy, true);
  });
}

for (const [label, respond, expected] of [
  ['accepted', r => r.reply(first), { accepted: true, reason: null, sent: true }],
  ['refused', r => r.reply(result(false, 'no_dialog')), { accepted: false, reason: 'no_dialog', sent: true }],
  ['network failure', r => r.fail(), refused],
]) {
  test('R2-3 playlistPick resolves: ' + label, async t => {
    const h = await loaded(t);
    const sent = await pick(h);
    assert.deepEqual(await completed(h, h.core.playlistPick()), refused);
    respond(sent.request);
    assert.deepEqual(await completed(h, sent.operation), expected);
  });
}

for (const ends of [false, true]) {
  test('R2-3 pick over a pending state query keeps one poll chain, POST ' + (ends ? 'ends' : 'stays open'), async t => {
    const h = await loaded(t);
    await h.advance(h.pollMs);
    pending(h, 'api/state');
    const sent = await pick(h);
    await h.advance(0);
    pending(h, 'api/state');
    if (ends) {
      await finish(h, sent, first);
      await h.advance(0);
      pending(h, 'api/state');
    }
    await drain(h, base);
    for (let i = 0; i < 4; i++) {
      const count = h.net.all('api/state').length;
      await h.advance(h.pollMs);
      assert.equal(h.net.all('api/state').length, count + 1, 'one query per interval');
      await h.answer(base);
    }
  });
}


// ---- 一覧だけが失敗しても、曲の移動は使える----
const goButtons = h => [h.view().canPlaylistNext, h.view().canPlaylistPrev];

test('R3-1 list-only failures after an edit keep valid navigation usable', async t => {
  const h = await loaded(t);
  await finish(h, await remove(h));
  assert.deepEqual(goButtons(h), [false, false], 'the pre-edit navigation is stale');
  for (let i = 0; i < 3; i++) {
    await deliver(h);
    if (i > 0) assert.deepEqual(goButtons(h), [true, true], 'usable while the next pair is in flight');
    await answerPair(h, list(0, [], { failed: true }));
    assert.deepEqual(goButtons(h), [true, true]);
    assert.equal(edit(h).busy, true);
  }
  await deliver(h);
  await answerPair(h, list(0, [B, C]));
  assert.deepEqual(goButtons(h), [true, true]);
  assert.equal(edit(h).canEdit, true);
});

for (const when of ['between pairs', 'while a pair is in flight']) {
  test('R3-1 another retry reason still invalidates navigation: go reply ' + when, async t => {
    const h = await loaded(t);
    await finish(h, await remove(h));
    await deliver(h);
    await answerPair(h, list(0, [], { failed: true }));
    if (when !== 'between pairs') await deliver(h);
    const go = await start(h, () => h.core.playlistNext(), 'api/playlist_go');
    await finish(h, go, { accepted: false, reason: 'end' });
    assert.deepEqual(goButtons(h), [false, false]);
    if (when !== 'between pairs') {
      await answerPair(h, list(0, [], { failed: true }));
      assert.deepEqual(goButtons(h), [false, false], 'the older pair cannot clear the new reason');
    }
    await deliver(h);
    assert.deepEqual(goButtons(h), [false, false]);
    await answerPair(h, list(0, [B, C]));
    assert.deepEqual(goButtons(h), [true, true]);
    assert.equal(edit(h).canEdit, true);
  });
}
