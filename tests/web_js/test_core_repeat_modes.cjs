'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Core, boot, st } = require('./core_support.cjs');

const MODES = ['off', 'all', 'one', 'shuffle'];
const SAVE = 'api/memory_save';
const reply = (prefs, state = 'A', job = null) =>
  st(state, { job, memory: { key: null, prefs, song: null } });
const repeatCalls = (h) => h.mixers[0].calls.filter(([name]) => name === 'setRepeat');
const prefsPosts = (h) => h.posts(SAVE).flatMap(({ body }) => body.prefs ? [body.prefs] : []);

async function ready(prefs = {}, options) {
  const h = await boot(options);
  await h.poll(reply(prefs));
  await h.goMain(1);
  return h;
}

function observe(h, change, mode, result) {
  const start = repeatCalls(h).length;
  const seen = [];
  const unsubscribe = h.core.subscribe((reason) => {
    if (reason === 'repeat') seen.push([h.view().repeatMode, repeatCalls(h).length - start]);
  });
  assert.equal(change(), result);
  unsubscribe();
  assert.deepEqual(repeatCalls(h).slice(start), [['setRepeat', mode === 'one']]);
  assert.deepEqual(seen, [[mode, 1]]);
  assert.equal(h.view().repeatMode, mode);
  assert.equal(h.view().repeat, mode === 'one');
}

function expectedPrefs(mode) {
  return { master: 1, repeat: mode === 'one', repeat_mode: mode };
}

async function readPrefs(prefs) {
  const h = await boot();
  await h.goMain(1);
  const start = repeatCalls(h).length;
  await h.poll(reply(prefs, 'R', 1));
  return { h, calls: repeatCalls(h).slice(start) };
}

function acceptanceTests() {
  test('D1 initial mode is off before a song opens', async () => {
    const h = await boot();
    assert.equal(h.view().repeatMode, 'off');
    assert.equal(h.view().repeat, false);
    assert.equal(h.view().canRepeat, true);
  });

  for (const mode of MODES) {
    test('D1/D3 setRepeatMode effects and ordered save: ' + mode, async () => {
      const h = await ready({ repeat_mode: mode === 'off' ? 'one' : 'off' });
      observe(h, () => h.core.setRepeatMode(mode), mode, mode);
      observe(h, () => h.core.setRepeatMode(mode), mode, mode);
      await h.advance(600);
      assert.deepEqual(prefsPosts(h), [expectedPrefs(mode)]);
      assert.deepEqual(Object.keys(prefsPosts(h)[0]), ['master', 'repeat', 'repeat_mode']);
    });

    test('D1 opening a song applies preselected mode: ' + mode, async () => {
      const h = await boot();
      h.core.setRepeatMode(mode);
      assert.equal(h.mixers.length, 0);
      await h.goMain(1);
      assert.equal(h.view().repeatMode, mode);
      assert.equal(repeatCalls(h).some(([, value]) => value === true), mode === 'one');
      assert.ok(repeatCalls(h).every(([, value]) => value === (mode === 'one')));
    });
  }

  const legacyRows = [
    ['off', 'one', true], ['all', 'one', true],
    ['one', 'off', false], ['shuffle', 'one', true],
  ];
  for (const [from, toggleTo, toggled] of legacyRows) {
    for (const [name, arg, to, result] of [
      ['setRepeat', true, 'one', true],
      ['setRepeat', false, 'off', false],
      ['toggleRepeat', undefined, toggleTo, toggled],
    ]) {
      test('D1 ' + name + '(' + String(arg) + ') from ' + from, async () => {
        const h = await ready({ repeat_mode: from, repeat: from === 'one' });
        observe(h, () => arg === undefined ? h.core[name]() : h.core[name](arg), to, result);
        await h.advance(600);
        assert.deepEqual(prefsPosts(h), from === to ? [] : [expectedPrefs(to)]);
      });
    }
  }

  test('D1 cycleRepeat makes a full turn and saves each step', async () => {
    const h = await ready();
    const turn = ['all', 'one', 'shuffle', 'off'];
    for (const [i, mode] of turn.entries()) {
      observe(h, () => h.core.cycleRepeat(), mode, mode);
      await h.advance(600);
      assert.deepEqual(prefsPosts(h), turn.slice(0, i + 1).map(expectedPrefs));
      await h.replyPost(SAVE);
    }
  });

  for (const [name, values] of [
    ['setRepeatMode', ['other', 'ONE', 1, true, false, null, undefined]],
    ['setRepeat', ['one', 1, null, undefined]],
  ]) {
    for (const value of values) {
      test('D1 ' + name + ' rejects ' + String(value) + ' without effects', async () => {
        const h = await ready({ repeat: true });
        const before = [h.view().repeatMode, h.view().repeat, repeatCalls(h)];
        const seen = [];
        h.core.subscribe((reason) => seen.push(reason));
        assert.equal(typeof h.core[name], 'function', name);
        assert.throws(() => h.core[name](value), TypeError);
        assert.deepEqual([h.view().repeatMode, h.view().repeat, repeatCalls(h)], before);
        assert.deepEqual(seen, []);
        await h.advance(600);
        assert.deepEqual(prefsPosts(h), []);
      });
    }
  }

  test('D1 mixer failure is reported and the mode still saves', async () => {
    const h = await ready({}, {
      onMixerMade(m) { m.setRepeat = () => { throw new Error('mixer failure'); }; },
    });
    const seen = [];
    h.core.subscribe((reason) => seen.push(reason));
    assert.equal(h.core.setRepeatMode('one'), 'one');
    assert.equal(h.view().repeatMode, 'one');
    assert.equal(h.warns.length, 1);
    assert.ok(seen.includes('repeat'));
    await h.advance(600);
    assert.deepEqual(prefsPosts(h), [expectedPrefs('one')]);
  });

  const views = [
    ['off', false, false, false], ['off', true, false, false],
    ['all', false, false, true], ['all', true, false, false],
    ['one', false, true, true], ['one', true, true, false],
    ['shuffle', false, false, true], ['shuffle', true, false, false],
  ];
  for (const [mode, section, repeat, active] of views) {
    test('D2 view: ' + mode + ', valid section=' + section, async () => {
      const h = await ready();
      if (section) {
        h.core.seekSeconds(1); h.core.markA();
        h.core.seekSeconds(2); h.core.markB();
      }
      assert.equal(h.view().sectionValid, section);
      h.core.setRepeatMode(mode);
      const v = h.view();
      assert.deepEqual([v.repeat, v.repeatMode, v.repeatActive, v.canRepeat], [repeat, mode, active, true]);
    });
  }

  const reads = [
    [{ repeat_mode: 'off', repeat: true }, 'off'],
    [{ repeat_mode: 'all', repeat: true }, 'all'],
    [{ repeat_mode: 'one', repeat: false }, 'one'],
    [{ repeat_mode: 'shuffle', repeat: true }, 'shuffle'],
    [{ repeat: true }, 'one'],
    [{ repeat: false }, 'off'],
    [{}, 'off'],
    [{ repeat_mode: 'other', repeat: true }, 'one'],
    [{ repeat_mode: 1, repeat: false }, 'off'],
    [{ repeat_mode: null, repeat: true }, 'one'],
  ];

  for (const [prefs, mode] of reads) {
    test('D3 restore and deduplicate: ' + JSON.stringify(prefs), async () => {
      const { h, calls } = await readPrefs(prefs);
      assert.equal(h.view().repeatMode, mode);
      assert.deepEqual(calls, mode === 'off' ? [] : [['setRepeat', mode === 'one']]);
      await h.advance(600);
      assert.deepEqual(prefsPosts(h), []);
      const next = mode === 'one' ? 'off' : 'one';
      h.core.setRepeatMode(next);
      await h.advance(600);
      assert.deepEqual(prefsPosts(h), [expectedPrefs(next)]);
    });
  }

  for (const repeat_mode of ['other', 'ONE', 1, true, null, ['one']]) {
    test('D3 normalization drops only invalid mode: ' + JSON.stringify(repeat_mode), () => {
      const prefs = { master: 1.5, repeat: true, repeat_mode };
      assert.deepEqual(Core.normalize(reply(prefs)).memory.prefs, { master: 1.5, repeat: true });
    });
  }

  for (const [name, args, mode, parent] of [
    ['setRepeatMode', ['off'], 'off', 'one'],
    ['cycleRepeat', [], 'all', 'shuffle'],
    ['setRepeat', [false], 'off', 'one'],
    ['toggleRepeat', [], 'one', 'off'],
  ]) {
    test('D3 ' + name + ' before parent preferences keeps user choice', async () => {
      const h = await boot();
      h.core[name](...args);
      await h.poll(reply({ repeat_mode: parent }));
      assert.equal(h.view().repeatMode, mode);
      await h.advance(600);
      assert.deepEqual(prefsPosts(h), [expectedPrefs(mode)]);
    });
  }

  test('D3 unreadable preferences block saving until a readable reply', async () => {
    const h = await boot();
    await h.poll(reply(null));
    h.core.setRepeatMode('shuffle');
    await h.advance(600);
    assert.deepEqual(prefsPosts(h), []);
    await h.poll(reply({ repeat: true }));
    await h.advance(600);
    assert.deepEqual(prefsPosts(h), [expectedPrefs('shuffle')]);
  });

  test('D3 a later parent reply does not reapply startup preferences', async () => {
    const { h } = await readPrefs({ repeat_mode: 'all' });
    await h.poll(reply({ repeat_mode: 'shuffle' }, 'R', 1));
    assert.equal(h.view().repeatMode, 'all');
  });
}

if (process.env.STEMPLAYER_REPEAT_PARITY) {
  test('D3/D4 Python-cleaned and raw preferences agree with the reading table', async () => {
    for (const { raw, cleaned, mode } of JSON.parse(process.env.STEMPLAYER_REPEAT_PARITY)) {
      for (const prefs of [raw, cleaned]) {
        const { h } = await readPrefs(prefs);
        assert.deepEqual(
          [h.view().repeatMode, h.view().repeat, h.view().master],
          [mode, mode === 'one', 1.5],
          JSON.stringify({ raw, prefs }),
        );
      }
    }
  });
} else {
  acceptanceTests();
}
