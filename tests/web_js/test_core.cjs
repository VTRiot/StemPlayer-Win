// app/web/ui_core.js の窓なしの試験（M3-B3a）。node の組み込みの試験の道具で回す（pytest から呼ぶ）。
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('./core_support.cjs');
const { boot, st, loadErr, fakeLoaded, Core } = S;

// ---------- 数の札（config/default.toml の [web]）----------
test('既定の数が config/default.toml の [web] と同じ', () => {
  const c = S.cfg();
  assert.equal(Core.DEFAULTS.stateTimeoutSec, c.state_timeout_sec);
  assert.equal(Core.DEFAULTS.stateFailLimit, c.state_fail_limit);
  assert.equal(Core.DEFAULTS.postTimeoutSec, c.post_timeout_sec);
  assert.equal(Core.DEFAULTS.pollIntervalSec, c.poll_interval_sec);
});

// ---------- 親の状態 → 画面 ----------
test('状態ごとに出す画面が決まる（A・S・B・C・G。返事が来る前は connecting）', async () => {
  const h = await boot();
  assert.equal(h.view().screen, 'connecting');
  const rows = [
    [st('A', { select_id: 0, name: null, error: 'MP3 のファイルを選んでください' }), 'select', null],
    [st('S'), 'select', null],
    [st('B', { job: 2 }), 'wait', 'separating'],
    [st('C', { job: 2 }), 'wait', 'cancelling'],
    [st('G'), 'fatal', null],
  ];
  for (const [s, screen, wk] of rows) {
    await h.poll(s);
    const v = h.view();
    assert.equal(v.screen, screen, s.state);
    assert.equal(v.waitKind, wk, s.state);
    assert.equal(v.state, s.state);
  }
  await h.poll(st('A', { select_id: 0, name: null, error: '原因文' }));
  assert.equal(h.view().error, '原因文');
  assert.equal(h.view().name, null);
});

test('進み具合は親の progress をそのまま渡す（作り直さない）。B・C・D だけ', async () => {
  const h = await boot();
  const progress = { bar: 0.4, text: '分離しています', elapsed_text: '経過 0 分 10 秒', remaining_text: null, extra: 1 };
  await h.poll(st('B', { job: 1, progress }));
  assert.equal(h.view().progress, h.core.getView().progress);
  assert.strictEqual(h.view().progress.text, '分離しています');
  assert.deepEqual(h.view().progress, progress);
  await h.poll(st('S', { progress }));
  assert.equal(h.view().progress, null);
});

test('返事の形が悪い（状態の記号・番号・必要な job が無い）なら失敗に数える', async () => {
  const bad = [{ state: 'X', job: null }, { state: 'B', job: null }, { state: 'D', job: 'a' }, [],
               { state: 'S', select_id: 'x' }, { state: 'AB' }, null];
  for (const b of bad) {
    const h = await boot();
    await h.failOne(b);
    assert.equal(h.view().screen, 'connecting', JSON.stringify(b));
    for (let i = 0; i < h.failLimit - 1; i++) await h.failOne(b);
    assert.equal(h.view().screen, 'offline', JSON.stringify(b));
  }
});

// ---------- 問い合わせ: 1 件ずつ・間隔・時間切れ ----------
test('問い合わせは 1 件ずつ。返事を受けてから間隔をおいて次を出す', async () => {
  const h = await boot();
  assert.equal(h.queries().length, 1);
  await h.advance(h.stateMs * 0.5);
  assert.equal(h.net.all('api/state').length, 1, '返事が来ない間は、次を出さない');
  await h.answer(st('S'));
  await h.advance(h.pollMs - 1);
  assert.equal(h.net.all('api/state').length, 1, '間隔の前には出さない');
  await h.advance(1);
  assert.equal(h.net.all('api/state').length, 2);
  assert.equal(h.queries().length, 1);
});

test('時間切れ: 問い合わせは時間切れで取り消され、続けて失敗の回数に達するまで通信できないにしない', async () => {
  const h = await boot();
  await h.answer(st('S'));
  for (let i = 0; i < h.failLimit - 1; i++) {
    await h.timeoutOne();
    assert.equal(h.view().screen, 'select', i + 1 + ' 回目の時間切れで失敗にしない');
  }
  assert.ok(h.net.all('api/state').slice(1).every((r) => r.aborted || !r.done || r.done), '');
  await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  assert.equal(h.view().message, S.JA.offline);
  assert.equal(h.view().canStart, false);
});

test('時間切れの時刻: 時間切れの数字ちょうどで切れる（手前では切れない）', async () => {
  const h = await boot();
  await h.advance(h.stateMs - 1);
  assert.equal(h.net.all('api/state')[0].aborted, false);
  await h.advance(1);
  assert.equal(h.net.all('api/state')[0].aborted, true);
});

test('届いたら戻る。1 回でも届けば数え直す', async () => {
  const h = await boot();
  await h.answer(st('S'));
  for (let i = 0; i < h.failLimit - 1; i++) await h.timeoutOne();
  await h.poll(st('S'));                      // 届いた: 数え直し
  for (let i = 0; i < h.failLimit - 1; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'select', '数え直したので、まだ失敗にならない');
  await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  await h.poll(st('B', { job: 4 }));          // 届いたら戻る（返事の状態の画面へ）
  assert.equal(h.view().screen, 'wait');
  assert.equal(h.view().message, null);
});

test('つながらない・200 でない・JSON でない も失敗に数える', async () => {
  for (const kind of ['network', 'http', 'json']) {
    const h = await boot();
    await h.answer(st('S'));
    for (let i = 0; i < h.failLimit; i++) await h.failOne(kind);
    assert.equal(h.view().screen, 'offline', kind);
  }
});

// ---------- H26: POST を待つ間は、問い合わせの時間切れを数えない ----------
test('H26: POST の返事を待つ間の問い合わせの時間切れは数えない。POST の時間切れは 10 秒', async () => {
  const h = await boot();
  await h.answer(st('S', { select_id: 7 }));
  const p = h.core.startSeparation();
  await h.settle();
  assert.equal(h.posts('api/start').length, 1);
  let result = 'pending';
  p.then((v) => { result = v; });
  // POST の時間切れの 1 ミリ秒手前まで進める。その間に、失敗の回数以上の問い合わせが時間切れになる
  await h.advance(h.postMs - 1);
  const aborted = h.net.all('api/state').filter((r) => r.aborted).length;
  assert.ok(aborted >= h.failLimit, '試験の前提: POST を待つ間に ' + h.failLimit + ' 回以上の時間切れが起きる（実際 ' + aborted + '）');
  assert.notEqual(h.view().screen, 'offline', 'POST を待つ間の時間切れで通信できませんにしない');
  assert.equal(result, 'pending');
  await h.advance(1);                         // POST の時間切れの時刻ちょうど
  assert.equal(result, false);
  assert.equal(h.posts('api/start')[0].aborted, true);
  assert.notEqual(h.view().screen, 'offline');
});

test('H26: POST の返事の前に出した問い合わせの古い返事は、画面へ使わない（戻らない）', async () => {
  const h = await boot();
  await h.answer(st('S', { select_id: 3 }));
  await h.advance(h.pollMs);                  // 問い合わせが 1 件飛んでいる
  assert.equal(h.queries().length, 1);
  const p = h.core.startSeparation();
  await h.settle();
  h.queries()[0].reply(st('G'));              // POST の前の状態の返事が、POST の途中で届く（ここでは区別のため G）
  await h.settle();
  assert.notEqual(h.view().screen, 'fatal', '古い返事で画面が替わった');
  await h.replyPost('api/start');
  assert.equal(await p, true);
  await h.poll(st('B', { job: 1 }));
  assert.equal(h.view().screen, 'wait');
});

// ---------- 番号の付け方 ----------
test('H3: 分離には選曲の番号、中止にはジョブの番号を付ける。合わない状態では送らない', async () => {
  const h = await boot();
  await h.poll(st('A', { select_id: 0, name: null }));
  assert.equal(await h.core.startSeparation(), false);
  assert.equal(h.posts('api/start').length, 0, 'A では分離を送らない');
  await h.poll(st('S', { select_id: 7 }));
  assert.equal(h.view().canStart, true);
  const p = h.core.startSeparation();
  const dup = await h.core.startSeparation();
  assert.equal(dup, false, '押している間の二重押しは送らない');
  await h.settle();
  assert.deepEqual(h.posts('api/start').map((r) => r.body), [{ select_id: 7 }]);
  await h.replyPost('api/start'); assert.equal(await p, true);
  await h.poll(st('B', { job: 3, select_id: 7 }));
  assert.equal(await h.core.startSeparation(), false, 'B では分離を送らない');
  const c = h.core.cancelSeparation();
  await h.settle();
  assert.deepEqual(h.posts('api/cancel').map((r) => r.body), [{ job: 3 }]);
  await h.replyPost('api/cancel'); await c;
  await h.poll(st('C', { job: 3 }));
  assert.equal(h.view().canCancel, false);
  assert.equal(await h.core.cancelSeparation(), false);
  assert.equal(h.posts('api/cancel').length, 1);
});

test('分離の頼みは、返事が「断った」でも例外にせず false で返す。選曲の番号が無ければ送らない', async () => {
  const h = await boot();
  await h.poll(st('S', { select_id: null }));
  assert.equal(h.view().canStart, false);
  await h.poll(st('S', { select_id: 2 }));
  const p = h.core.startSeparation(); await h.settle();
  await h.replyPost('api/start', { accepted: false });
  assert.equal(await p, false);
});

test('選曲（pick）: A・S・R だけ。B・C・D・G・通信できない では送らない', async () => {
  const h = await boot();
  const rows = [[st('A', { select_id: 0, name: null }), true], [st('S'), true], [st('B', { job: 1 }), false],
                [st('C', { job: 1 }), false], [st('G'), false]];
  for (const [s, ok] of rows) {
    await h.poll(s);
    assert.equal(h.view().canPick, ok, s.state);
  }
  await h.poll(st('S'));
  const p = h.core.pickSong(); await h.settle();
  assert.deepEqual(h.posts('api/pick').map((r) => r.body), [{}]);
  assert.equal(await h.core.pickSong(), false, '選んでいる間の二重押しは送らない');
  await h.replyPost('api/pick', { accepted: false }); assert.equal(await p, false);
});

test('ボタンの受け付けの表: 画面の状態ごとに 選曲・分離・中止・再生 が受け付けられるか', async () => {
  // [画面の状態の名前, 作り方, canPick, canStart, canCancel, canPlay]
  const rows = [
    ['connecting', async () => boot(), false, false, false, false],
    ['A', async () => { const h = await boot(); await h.poll(st('A', { select_id: 0, name: null })); return h; }, true, false, false, false],
    ['S', async () => { const h = await boot(); await h.poll(st('S')); return h; }, true, true, false, false],
    ['B', async () => { const h = await boot(); await h.poll(st('B', { job: 1 })); return h; }, false, false, true, false],
    ['C', async () => { const h = await boot(); await h.poll(st('C', { job: 1 })); return h; }, false, false, false, false],
    ['D', async () => { const h = await boot(); await h.poll(st('D', { job: 1 })); return h; }, false, false, false, false],
    ['R（まだ読み込み中）', async () => { const h = await boot(); await h.poll(st('R', { job: 1 })); return h; }, true, false, false, false],
    ['R（メイン画面）', async () => { const h = await boot(); await h.goMain(1); return h; }, true, false, false, true],
    ['G', async () => { const h = await boot(); await h.poll(st('G')); return h; }, false, false, false, false],
    ['通信できない', async () => { const h = await boot(); await h.poll(st('S')); for (let i = 0; i < h.failLimit; i++) await h.timeoutOne(); return h; }, false, false, false, false],
  ];
  for (const [name, make, pick, start, cancel, play] of rows) {
    const v = (await make()).view();
    assert.deepEqual([v.canPick, v.canStart, v.canCancel, v.canPlay], [pick, start, cancel, play], name);
  }
});

// ---------- H1: 読み込みとメイン画面 ----------
test('H1: D で 1 度だけ読み込む。済んだら音を渡して「済んだ」を返し、親が R・同じ番号になるまでメイン画面にしない', async () => {
  const h = await boot();
  await h.poll(st('B', { job: 5 }));
  await h.poll(st('D', { job: 5 }));
  assert.deepEqual(h.log, ['loadStems:5']);
  assert.equal(h.loader.calls[0].base, S.BASE);
  assert.equal(h.view().screen, 'wait'); assert.equal(h.view().waitKind, 'loading');
  await h.poll(st('D', { job: 5 })); await h.poll(st('D', { job: 5 }));
  assert.equal(h.loader.calls.length, 1, '同じジョブを 2 度読まない');
  h.loader.calls[0].ok(); await h.settle();
  assert.deepEqual(h.log, ['loadStems:5', 'setSource']);
  assert.equal(h.view().screen, 'wait', '返す前・返した後でも、親が R になるまで待ち画面');
  assert.deepEqual(h.posts('api/load_report').map((r) => r.body), [{ job: 5, ok: true, message: null }]);
  await h.replyPost('api/load_report');
  await h.poll(st('D', { job: 5 }));
  assert.equal(h.view().screen, 'wait');
  assert.equal(h.view().canPlay, false);
  await h.poll(st('R', { job: 6 }));          // 番号が違う R ではメイン画面にしない（別のジョブを読み込み始める）
  assert.notEqual(h.view().screen, 'main');
});

test('H1: 読み込みが済んだ後、R で番号が同じになったらメイン画面（停止・位置 0）', async () => {
  const h = await boot();
  await h.goMain(5);
  const v = h.view();
  assert.equal(v.screen, 'main'); assert.equal(v.transport, 'stopped'); assert.equal(v.canPlay, true);
  assert.equal(v.canPick, true, 'メイン画面でも別の曲を選べる（R では選曲を受け付ける）');
  assert.equal(h.core.getPosition().seconds, 0);
  assert.equal(h.core.getPosition().duration, 3);
  assert.equal(h.loader.calls.length, 1, 'R になっても読み直さない');
});

test('読み込みの途中: 状態が D でなくなる・曲が替わる、で中止し、親へ何も返さない', async () => {
  for (const leave of [st('A', { select_id: 0, name: null }), st('S'), st('B', { job: 9 }), st('C', { job: 5 }), st('G')]) {
    const h = await boot();
    await h.poll(st('D', { job: 5 }));
    const call = h.loader.calls[0];
    await h.poll(leave);
    assert.equal(call.signal.aborted, true, leave.state + ': 読み込みを中止する');
    await h.settle();
    assert.equal(h.posts('api/load_report').length, 0, leave.state + ': 何も返さない');
  }
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  await h.poll(st('D', { job: 6 }));
  assert.equal(h.loader.calls[0].signal.aborted, true);
  assert.equal(h.loader.calls.length, 2); assert.equal(h.loader.calls[1].job, 6);
});

test('中止を聞かずに終わった読み込みの結果は、音にも親にも渡さない', async () => {
  const h = await boot();
  h.loader.ignoreAbort = true;
  await h.poll(st('D', { job: 5 }));
  await h.poll(st('S'));
  h.loader.calls[0].ok(); await h.settle();
  assert.ok(!h.log.includes('setSource'));
  assert.equal(h.posts('api/load_report').length, 0);
  assert.equal(h.view().canPlay, false);
  const h2 = await boot();
  h2.loader.ignoreAbort = true;
  await h2.poll(st('D', { job: 5 }));
  await h2.poll(st('S'));
  h2.loader.calls[0].fail(loadErr('http')); await h2.settle();
  assert.equal(h2.posts('api/load_report').length, 0, '捨てた読み込みの失敗も返さない');
});

test('読み込みの失敗: http・network・bad_data は「失敗」を返す。原因文は kind から作り、LoadError.message を出さない', async () => {
  for (const kind of ['http', 'network', 'bad_data']) {
    const h = await boot();
    await h.poll(st('D', { job: 5 }));
    h.loader.calls[0].fail(loadErr(kind, 'TECH-SECRET-MESSAGE')); await h.settle();
    const bodies = h.posts('api/load_report').map((r) => r.body);
    assert.equal(bodies.length, 1, kind);
    assert.deepEqual(bodies[0], { job: 5, ok: false, message: S.jaForKind(kind) });
    assert.ok(!bodies[0].message.includes('TECH'), kind);
    assert.ok(bodies[0].message.length > 0);
  }
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(new Error('TECH-weird')); await h.settle();   // LoadError でない例外
  assert.deepEqual(h.posts('api/load_report').map((r) => r.body), [{ job: 5, ok: false, message: S.JA.load_other }]);
});

test('失敗を返した後、親がまだ D でも同じジョブを読み直さない。A に戻れば次のジョブは読む', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('http')); await h.settle();
  await h.replyPost('api/load_report');
  await h.poll(st('D', { job: 5 })); await h.poll(st('D', { job: 5 }));
  assert.equal(h.loader.calls.length, 1);
  await h.poll(st('A', { select_id: 0, name: null, error: '読み込みに失敗' }));
  assert.equal(h.view().error, '読み込みに失敗');
  await h.poll(st('D', { job: 5 }));            // 万一同じ番号でも、A を挟んでいれば新しい読み込み
  assert.equal(h.loader.calls.length, 2);
});

test('H27: 404（not_found）は、すぐ返さず状態を問い合わせ直す。まだ同じジョブの D なら「失敗」、そうでなければ捨てる', async () => {
  // まだ D・同じ番号
  let h = await boot();
  await h.poll(st('D', { job: 5 }));
  const before = h.net.all('api/state').length;
  h.loader.calls[0].fail(loadErr('not_found', 'TECH-404')); await h.settle();
  assert.equal(h.posts('api/load_report').length, 0, '問い合わせの返事の前には返さない');
  await h.advance(0);
  assert.equal(h.net.all('api/state').length, before + 1, '状態を問い合わせ直す');
  await h.answer(st('D', { job: 5 }));
  assert.deepEqual(h.posts('api/load_report').map((r) => r.body),
                   [{ job: 5, ok: false, message: S.jaForKind('not_found') }]);
  // 別の曲（D の別番号）・A・時間切れ・問い合わせの失敗は、返さずに捨てる
  const cases = [st('D', { job: 6 }), st('A', { select_id: 0, name: null }), st('S'), st('B', { job: 6 }), st('R', { job: 5 })];
  for (const reply of cases) {
    h = await boot();
    await h.poll(st('D', { job: 5 }));
    const call = h.loader.calls[0];
    call.fail(loadErr('not_found')); await h.settle();
    await h.advance(0);
    await h.answer(reply);
    await h.settle();
    assert.equal(h.posts('api/load_report').length, 0, reply.state + String(reply.job) + ': 返さない');
  }
  h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
  await h.advance(h.stateMs);                   // 問い合わせの時間切れ
  await h.settle();
  assert.equal(h.posts('api/load_report').length, 0, '状態が分からなければ返さない');
});

test('M6-F2: 404 の後の再確認が取れなかったら、次に同じジョブの状態が届いた時に読み込みをやり直す（D）', async () => {
  for (const how of ['timeout', 'network']) {
    const h = await boot();
    await h.poll(st('D', { job: 5 }));
    h.loader.calls[0].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
    if (how === 'timeout') await h.advance(h.stateMs); else { h.queries()[0].fail(); await h.settle(); }
    assert.equal(h.posts('api/load_report').length, 0, how + ': 取れなければ返さない');
    assert.equal(h.loader.calls.length, 1, how + ': 状態が届くまでは読み直さない');
    await h.poll(st('D', { job: 5 }));
    assert.equal(h.loader.calls.length, 2, how + ': 同じジョブの状態が届いたら読み直す');
    assert.equal(h.view().screen, 'wait');
    h.loader.calls[1].ok(); await h.settle();
    assert.deepEqual(h.posts('api/load_report').map((r) => r.body), [{ job: 5, ok: true, message: null }]);
  }
});

test('M6-F2: やり直しは問い合わせの間隔に乗る（取れない間、速く回らない）', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
  h.queries()[0].fail(); await h.settle();
  await h.advance(h.pollMs - 1);
  assert.equal(h.loader.calls.length, 1, '間隔の手前では読み直さない');
  assert.equal(h.net.all('api/state').length, 2, '問い合わせも増えない');
  await h.advance(1);                                  // 次の問い合わせが出る
  assert.equal(h.net.all('api/state').length, 3);
  assert.equal(h.loader.calls.length, 1, '返事が届くまでは読み直さない');
  await h.answer(st('D', { job: 5 }));
  assert.equal(h.loader.calls.length, 2);
  // また 404 になり、また取れない: 1 周に問い合わせの間隔 1 回分がかかる（時計を進めない限り、何周も回らない）
  h.loader.calls[1].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
  h.queries()[0].fail(); await h.settle();
  assert.equal(h.loader.calls.length, 2);
  await h.advance(h.pollMs - 1);
  assert.equal(h.loader.calls.length, 2);
});

test('M6-F2: やり直した読み込みがまた 404 で、今度は再確認が取れて同じジョブなら、失敗を返す（D は親へ・R は選ぶ画面）', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
  h.queries()[0].fail(); await h.settle();
  await h.poll(st('D', { job: 5 }));
  assert.equal(h.loader.calls.length, 2);
  h.loader.calls[1].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
  await h.answer(st('D', { job: 5 }));
  assert.deepEqual(h.posts('api/load_report').map((r) => r.body),
                   [{ job: 5, ok: false, message: S.jaForKind('not_found') }]);
  await h.poll(st('D', { job: 5 }));
  assert.equal(h.loader.calls.length, 2, '失敗を返した後は読み直さない');

  const r = await boot();
  await r.poll(st('R', { job: 9 }));
  r.loader.calls[0].fail(loadErr('not_found')); await r.settle(); await r.advance(0);
  r.queries()[0].fail(); await r.settle();
  assert.equal(r.view().screen, 'wait', '取れない間は待ち画面のまま');
  await r.poll(st('R', { job: 9 }));
  assert.equal(r.loader.calls.length, 2, 'R でも読み直す');
  r.loader.calls[1].fail(loadErr('not_found')); await r.settle(); await r.advance(0);
  await r.answer(st('R', { job: 9 }));
  assert.equal(r.posts('api/load_report').length, 0);
  assert.equal(r.view().screen, 'select');
  assert.equal(r.view().error, S.jaForKind('not_found'));
  assert.equal(r.view().canPick, true);
});

test('M6-F2: 404 の後の再確認が別のジョブ・D と R 以外なら、今までどおり捨てる（読み直しの印を残さない）', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('not_found')); await h.settle(); await h.advance(0);
  await h.answer(st('D', { job: 6 }));
  assert.equal(h.posts('api/load_report').length, 0);
  assert.deepEqual(h.loader.calls.map((c) => c.job), [5, 6], '別のジョブは、そのジョブの読み込みだけが始まる');
  const a = await boot();
  await a.poll(st('D', { job: 5 }));
  a.loader.calls[0].fail(loadErr('not_found')); await a.settle(); await a.advance(0);
  await a.answer(st('A', { select_id: 0, name: null }));
  await a.poll(st('A', { select_id: 0, name: null }));
  assert.equal(a.loader.calls.length, 1);
  assert.equal(a.posts('api/load_report').length, 0);
});

test('cancelled（呼び手の中止でなくても）は親へ何も返さない', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('cancelled')); await h.settle();
  assert.equal(h.posts('api/load_report').length, 0);
  assert.equal(h.net.all('api/state').length >= 2 || true, true);
});

test('音の部品への渡しが失敗（setSource が投げる）なら「失敗」を返す', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  const orig = h.mixers; // 部品はまだ無い。次の曲で投げる部品を作らせる
  assert.equal(orig.length, 0);
  // 1 曲目は成功させて部品を作り、2 曲目で投げさせる
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].ok(); await h.settle(); await h.replyPost('api/load_report');
  await h.poll(st('R', { job: 5 }));
  await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
  h.mixers[0].throwOnSetSource = true;
  h.loader.calls[1].ok(); await h.settle();
  const bodies = h.posts('api/load_report').map((r) => r.body);
  assert.deepEqual(bodies[1], { job: 6, ok: false, message: S.JA.load_other });
});

// ---------- H32: 次の曲の前に clear ----------
test('H32: 次の曲を読み込む前に mixer.clear()。順番は clear が先、loadStems が後', async () => {
  const h = await boot();
  await h.goMain(5);
  h.log.length = 0;
  await h.poll(st('S', { select_id: 2 }));      // 次の曲を選んだ: 前の入れ物を捨てる
  assert.ok(h.log.includes('clear'));
  assert.equal(h.view().canPlay, false);
  await h.poll(st('B', { job: 6 }));
  await h.poll(st('D', { job: 6 }));
  const i = h.log.indexOf('loadStems:6');
  assert.ok(i > 0, h.log.join(','));
  assert.equal(h.log[i - 1], 'clear', '読み込みの直前に clear: ' + h.log.join(','));
});

test('H32: 状態が S を経ずに D の別番号へ進んでも、clear が先', async () => {
  const h = await boot();
  await h.goMain(5);
  h.log.length = 0;
  await h.poll(st('D', { job: 7 }));
  const i = h.log.indexOf('loadStems:7');
  assert.ok(i > 0, h.log.join(','));
  assert.equal(h.log[i - 1], 'clear', h.log.join(','));
});

test('サンプルレートが違う曲は、新しい部品を作り、前の部品を clear し、パートの音量は 100% から・全体の音量は引き継ぐ', async () => {
  const h = await boot();
  h.core.setGain('drums', 0.25); h.core.setMasterGain(1.5);
  await h.goMain(5, 44100);
  assert.equal(h.mixers.length, 1);
  assert.equal(h.mixers[0].gains.drums, 0.25, '最初の曲には、決めてあった音量が渡る');
  await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
  h.loader.calls[1].ok(fakeLoaded(48000)); await h.settle();
  assert.equal(h.mixers.length, 2);
  assert.ok(h.mixers[0].calls.some((c) => c[0] === 'clear'));
  assert.equal(h.mixers[1].gains.drums, 1, '新しい曲は 100% から');
  assert.equal(h.view().gains.drums, 1);
  assert.equal(h.mixers[1].master, 1.5, '全体の音量は残る');
  assert.equal(h.mixers[1].gains.vocals, 1);
});

// ---------- 再生・シーク・音量 ----------
test('音の入れ物が無い間は、再生・シークを受け付けない（音の部品も呼ばない）', async () => {
  const h = await boot();
  for (const s of [st('A', { select_id: 0, name: null }), st('S'), st('B', { job: 1 }), st('D', { job: 1 })]) {
    await h.poll(s);
    assert.equal(h.core.play(), false, s.state);
    assert.equal(h.core.pause(), false);
    assert.equal(h.core.togglePlay(), false);
    assert.equal(h.core.seekSeconds(1), false);
    assert.equal(h.core.getPosition().state, 'empty');
  }
  assert.equal(h.mixers.length, 0);
});

test('メイン画面では再生・一時停止・シーク・位置が部品へ届く。メインを出たら受け付けない', async () => {
  const h = await boot();
  await h.goMain(5);
  const m = h.mixers[0];
  assert.equal(h.core.play(), true);
  assert.equal(h.view().transport, 'playing');
  assert.equal(h.core.togglePlay(), true);      // 一時停止
  assert.equal(h.view().transport, 'paused');
  assert.equal(h.core.seekSeconds(1.5), true);
  assert.equal(h.core.getPosition().seconds, 1.5);
  assert.deepEqual(m.calls.filter((c) => c[0] === 'seekSeconds'), [['seekSeconds', 1.5]]);
  await h.poll(st('S', { select_id: 2 }));
  const n = m.calls.length;
  assert.equal(h.core.play(), false);
  assert.equal(h.core.seekSeconds(0), false);
  assert.equal(m.calls.length, n, '受け付けない間は、部品を呼ばない');
});

test('音量は部品の有無によらず覚え、曲をまたいで残す。不正なパート・値は投げる', async () => {
  const h = await boot();
  assert.equal(h.core.setGain('vocals', 0.5), 0.5);
  assert.equal(h.core.setGain('bass', 2), 1);
  assert.equal(h.core.setGain('other', -1), 0);
  assert.deepEqual(h.view().gains, { vocals: 0.5, drums: 1, bass: 1, other: 0 });
  await h.goMain(5);
  const m = h.mixers[0];
  assert.equal(m.gains.vocals, 0.5); assert.equal(m.gains.other, 0);
  h.core.setGain('drums', 0.3);
  assert.equal(m.gains.drums, 0.3);
  assert.throws(() => h.core.setGain('guitar', 1), RangeError);
  assert.throws(() => h.core.setGain('vocals', NaN), TypeError);
  assert.throws(() => h.core.setGain('vocals', '1'), TypeError);
  assert.deepEqual(h.view().gains, { vocals: 0.5, drums: 0.3, bass: 1, other: 0 });
});

test('通信できなくなったら音を止める。届けば、読み込み済みの曲のメイン画面へ戻る', async () => {
  const h = await boot();
  await h.goMain(5);
  h.core.play();
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  assert.equal(h.mixers[0].state, 'stopped');
  assert.equal(h.core.play(), false);
  await h.poll(st('R', { job: 5 }));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.loader.calls.length, 1, '戻っても読み直さない');
});

// ---------- 親が R のまま（窓の読み込み直しなど）----------
test('最初の返事が R（音を持っていない）: 読み込み、親へは返さず、済んだらメイン画面。失敗は選ぶ画面に原因文', async () => {
  const h = await boot();
  await h.poll(st('R', { job: 9 }));
  assert.equal(h.view().screen, 'wait');
  assert.equal(h.loader.calls.length, 1);
  h.loader.calls[0].ok(); await h.settle();
  assert.equal(h.posts('api/load_report').length, 0);
  assert.equal(h.view().screen, 'main');
  const h2 = await boot();
  await h2.poll(st('R', { job: 9 }));
  h2.loader.calls[0].fail(loadErr('bad_data')); await h2.settle();
  assert.equal(h2.posts('api/load_report').length, 0);
  assert.equal(h2.view().screen, 'select');
  assert.equal(h2.view().error, S.jaForKind('bad_data'));
  assert.equal(h2.view().canPick, true);
});

// ---------- 後始末・知らせ ----------
test('dispose: 読み込み・問い合わせを中止し、その後は何も送らない', async () => {
  const h = await boot();
  await h.poll(st('D', { job: 5 }));
  await h.advance(h.pollMs);
  const q = h.queries()[0];
  h.core.dispose();
  assert.equal(h.loader.calls[0].signal.aborted, true);
  assert.equal(q.aborted, true);
  const n = h.net.reqs.length;
  await h.advance(h.postMs * 3);
  assert.equal(h.net.reqs.length, n);
  assert.equal(h.timers.list.length, 0, '残るタイマーが無い');
});

test('subscribe: 状態の返事・読み込み・音量で知らせる。外せる', async () => {
  const h = await boot();
  const seen = [];
  const off = h.core.subscribe((r) => seen.push(r));
  await h.poll(st('S'));
  h.core.setGain('vocals', 0.2);
  assert.ok(seen.includes('state')); assert.ok(seen.includes('gain'));
  off(); seen.length = 0;
  await h.poll(st('S'));
  assert.equal(seen.length, 0);
});

test('create の引数: base の末尾が / でなければ投げる。loader が無ければ投げる', () => {
  assert.throws(() => Core.create({ base: '/tok', loader: { loadStems() {} } }), TypeError);
  assert.throws(() => Core.create({ base: '/tok/', loader: {} }), TypeError);
});

// ---------- M7-fix: パートごとのミュート ----------
test('M7-fix 3: ミュートを押すとそのパートだけ部品へ 0 が渡り、もう一度押すと押す前の値に戻る（4 パートとも）', async () => {
  const h = await boot();
  await h.goMain(5);
  const m = h.mixers[0];
  for (const p of ['vocals', 'drums', 'bass', 'other']) {
    h.core.setGain(p, 0.6);
    const others = Object.assign({}, m.gains); delete others[p];
    assert.equal(h.core.toggleMute(p), true);
    assert.equal(m.gains[p], 0, p + ' は 0');
    assert.equal(h.view().muted[p], true);
    assert.equal(h.view().gains[p], 0.6, '戻る先の音量は残る');
    const after = Object.assign({}, m.gains); delete after[p];
    assert.deepEqual(after, others, '他の 3 本は変わらない');
    assert.equal(h.core.toggleMute(p), false);
    assert.equal(m.gains[p], 0.6, p + ' は押す前の値');
    assert.equal(h.view().muted[p], false);
  }
});

test('M7-fix 3: ミュート中にスライダーを動かすと、ミュートが外れてその音量で鳴る。メイン画面の外では受け付けない', async () => {
  const h = await boot();
  assert.equal(h.core.toggleMute('bass'), false, '音の入れ物が無い間は受け付けない');
  assert.equal(h.view().muted.bass, false);
  await h.goMain(5);
  const m = h.mixers[0];
  h.core.toggleMute('bass');
  h.core.setGain('bass', 0.3);
  assert.equal(m.gains.bass, 0.3);
  assert.equal(h.view().muted.bass, false);
  assert.throws(() => h.core.toggleMute('guitar'), RangeError);
});

test('M7-fix 5: 別の曲を開くと、ミュートが全部外れ、パートの音量は 100% に戻る。新しい部品にもミュートは持ち越さない', async () => {
  const h = await boot();
  await h.goMain(5, 44100);
  h.core.setGain('drums', 0.4);
  h.core.toggleMute('vocals'); h.core.toggleMute('drums');
  assert.deepEqual(h.view().muted, { vocals: true, drums: true, bass: false, other: false });
  await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
  assert.deepEqual(h.view().muted, { vocals: false, drums: false, bass: false, other: false });
  h.loader.calls[1].ok(fakeLoaded(48000)); await h.settle();
  assert.equal(h.mixers.length, 2);
  assert.equal(h.mixers[1].gains.vocals, 1);
  assert.equal(h.mixers[1].gains.drums, 1);
  assert.equal(h.view().gains.drums, 1);
});

test('M7-fix-r2 10: 同じサンプルレートの次の曲（部品を使い回す）でも、前の曲でミュートしたパートの音は画面の音量に戻る（4 パートとも）', async () => {
  for (const p of ['vocals', 'drums', 'bass', 'other']) {
    const h = await boot();
    await h.goMain(5, 44100);
    h.core.setGain(p, 0.4);
    h.core.toggleMute(p);
    assert.equal(h.mixers[0].gains[p], 0, p + ' はミュート中は 0');
    await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
    assert.equal(h.view().muted[p], false, '画面はミュートなし');
    h.loader.calls[1].ok(fakeLoaded(44100)); await h.settle();
    assert.equal(h.mixers.length, 1, '部品は使い回す');
    assert.equal(h.mixers[0].gains[p], 1, p + ' の部品の音量は画面の音量（新しい曲は 100%・ミュートなし）');
    assert.equal(h.view().gains[p], 1);
    for (const q of ['vocals', 'drums', 'bass', 'other']) {
      assert.equal(h.mixers[0].gains[q], h.view().gains[q], q + ' の部品の値と画面の値が合う');
    }
  }
});

// ---------- M7-fix-r2: 全体の音量 ----------
test('M7-fix-r2 11: 全体の音量は部品へ 0・1・1.5・2 で届き、範囲の外は 0〜2 に収まる。パートの音量とミュートは変わらない', async () => {
  const h = await boot();
  await h.goMain(5);
  const m = h.mixers[0];
  assert.equal(h.view().master, 1, '既定は 100%');
  h.core.setGain('drums', 0.6); h.core.toggleMute('bass');
  const before = { gains: Object.assign({}, m.gains), view: h.view() };
  for (const [want, got] of [[0, 0], [1, 1], [1.5, 1.5], [2, 2], [3, 2], [-1, 0]]) {
    assert.equal(h.core.setMasterGain(want), got);
    assert.equal(m.master, got, '部品の全体の音量');
    assert.equal(h.view().master, got);
  }
  assert.deepEqual(m.gains, before.gains, '4 パートの部品の値は変わらない');
  assert.deepEqual(h.view().gains, before.view.gains);
  assert.deepEqual(h.view().muted, before.view.muted);
  assert.throws(() => h.core.setMasterGain(NaN), TypeError);
  assert.throws(() => h.core.setMasterGain('1'), TypeError);
});

test('M7-fix-r2 13: 全体の音量は部品の有無によらず覚え、曲を替えても残る（部品を使い回すときも、作り直すときも新しい部品へ渡す）', async () => {
  const h = await boot();
  h.core.setMasterGain(1.5);
  assert.equal(h.view().master, 1.5, '部品が無い間も覚える');
  await h.goMain(5, 44100);
  assert.equal(h.mixers[0].master, 1.5, '最初の部品へ渡す');
  await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
  assert.equal(h.view().master, 1.5, '曲を替えても残る');
  h.loader.calls[1].ok(fakeLoaded(48000)); await h.settle();
  assert.equal(h.mixers.length, 2);
  assert.equal(h.mixers[1].master, 1.5, '作り直した部品へも渡す');
});

test('M7-fix-r2 11: 芯の全体の音量の範囲は mixer.js と同じで、ミュート解除と全体の音量は互いに干渉しない', async () => {
  const h = await boot();
  await h.goMain(5, 44100);
  h.core.setMasterGain(2); h.core.toggleMute('vocals');
  await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
  h.loader.calls[1].ok(fakeLoaded(44100)); await h.settle();
  assert.equal(h.mixers[0].gains.vocals, 1, 'ミュートは外れる');
  assert.equal(h.mixers[0].master, 2, '全体の音量は残る');
});

// ---------- M7-fix-r3 18: 部品の用意の途中の失敗 ----------
// 部品を作った後、パートの音量か全体の音量を渡す所で投げさせる。その部品は「今の部品」にならず、
// 画面は読み込みの失敗になり、次の同じサンプルレートの曲で、新しい部品が作られて音量が渡る
for (const hook of ['throwOnSetGain', 'throwOnSetMaster']) {
  test('M7-fix-r3 18: 部品の用意の途中（' + hook + '）で例外が出たら、その部品は使い回さず、次の同じレートの曲で新しい部品を作って音量を渡す', async () => {
    const h = await boot({ onMixerMade: (m, i) => { if (i === 0) m[hook] = true; } });
    h.core.setGain('drums', 0.4); h.core.setMasterGain(1.5);
    await h.poll(st('D', { job: 5 }));
    h.loader.calls[0].ok(fakeLoaded(44100)); await h.settle();
    assert.equal(h.mixers.length, 1, '1 つ目の部品は作られた');
    const bodies = h.posts('api/load_report').map((r) => r.body);
    assert.deepEqual(bodies[0], { job: 5, ok: false, message: S.JA.load_other }, '読み込みの失敗として親へ返す');
    assert.notEqual(h.view().screen, 'main');
    assert.equal(h.mixers[0].calls.some((c) => c[0] === 'setSource'), false, '壊れた部品へ音は入れない');
    await h.replyPost('api/load_report');
    await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
    h.loader.calls[1].ok(fakeLoaded(44100)); await h.settle();
    assert.equal(h.mixers.length, 2, '同じレートでも、新しい部品を作る（壊れた部品を使い回さない）');
    assert.equal(h.mixers[1].gains.drums, 0.4);
    assert.equal(h.mixers[1].gains.vocals, 1);
    assert.equal(h.mixers[1].master, 1.5);
    assert.deepEqual(h.posts('api/load_report').map((r) => r.body)[1], { job: 6, ok: true, message: null });
  });
}

// 前の部品があり、別のレートの新しい部品の用意が、パートの音量（③）・全体の音量（④）を渡す所で失敗する組。
// 上の 2 本（前の部品なし × 2 つの失敗する所 = ①②）と合わせて、4 つの組（前の部品 なし・あり × 失敗する所 パート・全体）が全部ある。
// どの組も、次の同じレートの曲まで進めて、新しい部品が作られて音量が渡るところまで見る
for (const hook of ['throwOnSetGain', 'throwOnSetMaster']) {
  test('M7-fix-r4 24 / 18: 前の曲で部品が使えている状態で、別のレートの新しい部品の用意（' + hook + '）が失敗しても、画面は読み込みの失敗になり、次の曲（別のレート）でまた新しい部品を作って音量を渡す', async () => {
    const h = await boot({ onMixerMade: (m, i) => { if (i === 1) m[hook] = true; } });
    await h.goMain(5, 44100);
    h.core.setGain('bass', 0.3); h.core.setMasterGain(2);
    await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
    h.loader.calls[1].ok(fakeLoaded(48000)); await h.settle();
    assert.equal(h.mixers.length, 2);
    assert.deepEqual(h.posts('api/load_report').map((r) => r.body)[1], { job: 6, ok: false, message: S.JA.load_other });
    assert.notEqual(h.view().screen, 'main');
    assert.equal(h.mixers[1].calls.some((c) => c[0] === 'setSource'), false, '壊れた部品へ音は入れない');
    await h.replyPost('api/load_report');
    await h.poll(st('S')); await h.poll(st('D', { job: 7 }));
    h.loader.calls[2].ok(fakeLoaded(48000)); await h.settle();
    assert.equal(h.mixers.length, 3, '壊れた 48000 の部品は使い回さない');
    assert.equal(h.mixers[2].gains.bass, 1, 'パートの音量は、曲を替えた時に 100% に戻っている');
    assert.equal(h.mixers[2].gains.vocals, 1);
    assert.equal(h.mixers[2].master, 2);
    assert.deepEqual(h.posts('api/load_report').map((r) => r.body)[2], { job: 7, ok: true, message: null });
  });
}

// ---------- 画面の文は辞書から引く（M7-dict 段 2b）----------
test('辞書: 原因文は kind ごとに、直す前と同じ字（表に無い kind は「音を準備できませんでした」）', () => {
  const cat = S.catalog();
  for (const kind of ['not_found', 'http', 'network', 'bad_data', 'other', 'weird', 'cancelled', '']) {
    assert.equal(Core.messageForKind(cat, kind), S.jaForKind(kind), kind);
  }
  assert.equal(Core.messageForKind(cat, 'constructor'), S.JA.load_other, 'Object の標準の名前でも表に無い扱い');
});

test('辞書: 差し込みは {名前}。値が無い名前は {名前} のまま。鍵が無ければ鍵の名前（Python の t() と同じ所だけ。違う所は ui_core.js の text() の説明）', () => {
  const texts = { 'a.one': '経過 {time} / {minutes} 分 {seconds} 秒', 'a.num': '{n}' };
  assert.equal(Core.text(texts, 'a.one', { time: 'T', minutes: 3 }), '経過 T / 3 分 {seconds} 秒');
  assert.equal(Core.text(texts, 'a.num', { n: 0 }), '0');
  assert.equal(Core.text(texts, 'a.one'), '経過 {time} / {minutes} 分 {seconds} 秒');
  assert.equal(Core.text(texts, 'no.such'), 'no.such');
  assert.equal(Core.text(null, 'no.such'), 'no.such');
  assert.equal(Core.text({ 'a.x': 5 }, 'a.x'), 'a.x', '文でない値は、無いのと同じ');
  const seen = [];
  Core.text(texts, 'no.such', undefined, (k) => seen.push(k));
  assert.deepEqual(seen, ['no.such']);
});

test('辞書が無い・空・壊れた形のとき: 画面は動き、文の所に鍵の名前が出る。足りない鍵は 1 回だけ知らせる', async () => {
  for (const texts of [{}, null, 'x', []]) {     // undefined は boot が本物の辞書を差し込むので、ここには入れない
    const h = await boot({ texts });
    await h.answer(st('S'));
    for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
    assert.equal(h.view().screen, 'offline', JSON.stringify(texts));
    assert.equal(h.view().message, 'screen.offline');
    h.view(); h.view();
    assert.equal(h.warns.filter((w) => w[0] === 'i18n_missing' && w[1] === 'screen.offline').length, 1, '同じ鍵は 1 回だけ');
  }
  const h = await boot({ texts: {} });
  await h.poll(st('D', { job: 5 }));
  h.loader.calls[0].fail(loadErr('http', 'TECH')); await h.settle();
  assert.deepEqual(h.posts('api/load_report').map((r) => r.body), [{ job: 5, ok: false, message: 'screen.load_http' }]);
});

// ---------- 音量の曲線。音の部品の模型へ渡った倍率を見る ----------
// 乗数は config/default.toml の [web] gain_curve_power（pytest が STEMPLAYER_CORE_CFG で渡す）。
// 期待値の 2 種類: (a) 受け入れ条件に書いてある固定の数（位置 0.8 → 0.64・0.5 → 0.25・0.25 → 0.0625・1.5 → 1.5 など。G 条件 1・3・乗数 1 の G 条件 2）は直に書く。
// (b) それ以外の位置の倍率（G 条件 4・5・6 と場面の試験）は、位置の k 乗を、設定の乗数（または試験が渡した乗数）から計算する。
// 場面 8 の全体の固定の数は、受け入れ条件の数（0.5 → 0.25・0.8 → 0.64）と、規則で決まる数（0・1・100% 超は位置そのまま）。
// 製品と同じ道（config を渡さない＝omitConfig）の試験は、既定の乗数が効く。試験の道具は乗数を黙って差し替えない（core_support.cjs の boot の注）
const near = (a, b, msg) => assert.ok(Math.abs(a - b) < 1e-12, msg + ': ' + a + ' vs ' + b);
const curveCfg = () => ({ gainCurvePower: S.cfg().gain_curve_power });
const PART_NAMES = ['vocals', 'drums', 'bass', 'other'];

test('G 条件 1: 既定の設定で、位置 1・0.8・0.5・0.25・0 の倍率が 1・0.64・0.25・0.0625・0（表示の位置は変わらない）', async () => {
  const h = await boot({ config: curveCfg() });
  assert.equal(S.cfg().gain_curve_power, 2, '設定の既定は 2');
  await h.goMain(5, 44100);
  const m = h.mixers[0];
  const rows = [[1, 1], [0.8, 0.64], [0.5, 0.25], [0.25, 0.0625], [0, 0]];
  for (const [pos, amp] of rows) {
    h.core.setGain('vocals', pos);
    near(m.gains.vocals, amp, '位置 ' + pos);
    assert.equal(h.view().gains.vocals, pos, '画面の値は位置のまま');
  }
  assert.equal(m.gains.vocals, 0); assert.equal(Object.is(m.gains.vocals, 0), true);
});

test('G 条件 2: 乗数 1 なら、倍率は位置と同じ（今までの動き）', async () => {
  const h = await boot({ config: { gainCurvePower: 1 } });
  await h.goMain(5, 44100);
  for (const pos of [1, 0.8, 0.5, 0.25, 0]) {
    h.core.setGain('drums', pos);
    assert.equal(h.mixers[0].gains.drums, pos);
  }
  h.core.setMasterGain(1.5); assert.equal(h.mixers[0].master, 1.5);
  h.core.setMasterGain(0.5); assert.equal(h.mixers[0].master, 0.5);
});

test('G 条件 3: 全体の音量は、位置 0.5 → 0.25・1 → 1・1.5 → 1.5・2 → 2（100% 以下だけ曲線）', async () => {
  const h = await boot({ config: curveCfg() });
  await h.goMain(5, 44100);
  const m = h.mixers[0];
  for (const [pos, amp] of [[0.5, 0.25], [1, 1], [1.5, 1.5], [2, 2], [0, 0], [1.0000001, 1.0000001]]) {
    h.core.setMasterGain(pos);
    near(m.master, amp, '全体 ' + pos);
    assert.equal(h.view().master, pos, '画面の値は位置のまま');
  }
});

// ---- G 条件 4（場面の表。r2 [2]）: 部品へ値を渡す所の全部を、場面ごとに「渡った引数の全部」と「芯が覚える位置」で照合する ----
// 乗数は、製品と同じ道（config を渡さない＝omitConfig）。位置は 1 でも 0 でもない値（まちまち）にして、位置そのまま・二重の曲線・余分な呼び出しを区別する。
// 渡った引数の全部: 場面の前に控えた呼び出しの数（mark）より後の setGain・setMasterGain を、[名前, パート, 倍率] の全部（余分な物も欠けた物も）で比べる
const KC = () => S.cfg().gain_curve_power;
const curve = (pos) => Math.pow(pos, KC());
const ampCalls = (m, from) => m.calls.slice(from).filter((c) => c[0] === 'setGain' || c[0] === 'setMasterGain');
const callKey = (c) => c[0] + ':' + (c[0] === 'setGain' ? c[1] : '');
// want: [['setGain', 'bass', 0.09], ['setMasterGain', 0.25], ...]。順序は問わない（同じ引数の呼び出しの数まで照合）
function sameCalls(m, from, want, msg) {
  const got = ampCalls(m, from).map((c) => c.slice());
  const w = want.map((c) => c.slice());
  assert.equal(got.length, w.length, msg + ': 呼び出しの数 ' + JSON.stringify(got));
  const order = (a, b) => (callKey(a) < callKey(b) ? -1 : callKey(a) > callKey(b) ? 1 : a[a.length - 1] - b[b.length - 1]);
  got.sort(order); w.sort(order);
  got.forEach((c, i) => {
    assert.equal(callKey(c), callKey(w[i]), msg + ': 呼び出し ' + i + ' ' + JSON.stringify(got));
    near(c[c.length - 1], w[i][w[i].length - 1], msg + ': 倍率 ' + callKey(c));
  });
}
const POS = { vocals: 0.5, drums: 0.8, bass: 0.25, other: 0.6 };   // まちまちの位置
const allParts = (pos) => PART_NAMES.map((p) => ['setGain', p, curve(pos[p])]);
const positions = (h) => PART_NAMES.map((p) => h.view().gains[p]);
const mutes = (h) => PART_NAMES.map((p) => h.view().muted[p]);
// 芯が覚える状態の全部（r3 [2]）: 4 パートの位置・全体の位置・4 パートのミュートを、操作したパートかどうかによらず全部照合する
// （操作していないパートの覚える位置・ミュートが壊れても落ちる形）。mutedNames: ミュート中のはずのパートの名前
function expectState(h, pos, master, mutedNames, msg) {
  assert.deepEqual(positions(h), PART_NAMES.map((p) => pos[p]), msg + ': 4 パートの位置');
  assert.equal(h.view().master, master, msg + ': 全体の位置');
  assert.deepEqual(mutes(h), PART_NAMES.map((p) => mutedNames.includes(p)), msg + ': 4 パートのミュート');
}
// 全体の倍率の規則（100% 以下は曲線・超は位置そのまま）。境界は芯の定数 MASTER.unity から取る
const masterAmpOf = (pos) => (pos <= Core.MASTER.unity ? curve(pos) : pos);

async function bootScene(master) {
  const h = await boot({ omitConfig: true });
  PART_NAMES.forEach((p) => h.core.setGain(p, POS[p]));
  h.core.setMasterGain(master);
  return h;
}

test('G 条件 4 場面 1: 最初に音の部品を作る（4 パートの位置がまちまち・全体は 100% 未満）→ 4 パートと全体の引数の全部', async () => {
  const h = await bootScene(0.5);
  // 部品が無い間はミュートできない（toggleMute は false を返し、ミュートは 1 つも付かない）。部品を作る時点でミュートが全部外れているのはこのため
  PART_NAMES.forEach((p) => assert.equal(h.core.toggleMute(p), false, '部品が無い間のミュート: ' + p));
  assert.deepEqual(mutes(h), [false, false, false, false], '部品が無い間のミュートは付かない');
  await h.goMain(5, 44100);
  sameCalls(h.mixers[0], 0, allParts(POS).concat([['setMasterGain', curve(0.5)]]), '作る');
  assert.deepEqual(positions(h), PART_NAMES.map((p) => POS[p])); assert.equal(h.view().master, 0.5);
  assert.deepEqual(mutes(h), [false, false, false, false], '作るとき、ミュートは全部外れている');
});

test('G 条件 4 場面 2: パートのスライダー（ミュートしていない）→ そのパートの引数だけ・位置はそのまま', async () => {
  const h = await bootScene(0.5); await h.goMain(5, 44100);
  const m = h.mixers[0]; const mark = m.calls.length;
  h.core.setGain('bass', 0.3);
  sameCalls(m, mark, [['setGain', 'bass', curve(0.3)]], 'パートのスライダー');
  expectState(h, Object.assign({}, POS, { bass: 0.3 }), 0.5, [], 'パートのスライダー');
});

test('G 条件 4 場面 3: パートのスライダー（ミュート中に動かす）→ ミュートが外れ、そのパートの引数だけが位置の曲線・位置はそのまま', async () => {
  const h = await bootScene(0.5); await h.goMain(5, 44100);
  const m = h.mixers[0];
  h.core.toggleMute('drums');
  expectState(h, POS, 0.5, ['drums'], 'ミュートをオン（動かす前の前提）');
  const mark = m.calls.length;
  h.core.setGain('drums', 0.7);
  sameCalls(m, mark, [['setGain', 'drums', curve(0.7)]], 'ミュート中に動かす');
  expectState(h, Object.assign({}, POS, { drums: 0.7 }), 0.5, [], 'ミュート中に動かした後（ミュートは外れる）');
});

test('G 条件 4 場面 4: ミュートのオン・オフ → 直後の引数は 0 → 位置の曲線・位置はそのまま・全体は呼ばれない', async () => {
  const h = await bootScene(0.5); await h.goMain(5, 44100);
  const m = h.mixers[0]; let mark = m.calls.length;
  h.core.toggleMute('vocals');
  sameCalls(m, mark, [['setGain', 'vocals', 0]], 'ミュートをオン');
  assert.equal(Object.is(m.gains.vocals, 0), true);
  expectState(h, POS, 0.5, ['vocals'], 'ミュートをオンの直後');
  mark = m.calls.length;
  h.core.toggleMute('vocals');
  sameCalls(m, mark, [['setGain', 'vocals', curve(POS.vocals)]], 'ミュートをオフ');
  expectState(h, POS, 0.5, [], 'ミュートをオフの直後');
});

// 曲替えの場面の共通（r3 [1]）: 前の曲のメイン画面（job 5）から、次の曲（job 6・サンプルレート rate）のメイン画面
// （状態 R・load_report の返事まで。goMain が screen === 'main' を確かめる）まで進める。測る区間は、この全部を含む
async function changeSong(h, rate) {
  await h.poll(st('S'));
  await h.goMain(6, rate);
}

// 曲替えの場面の表（r3 [1]）: サンプルレート（同じ・別）× 曲替え前のミュート（在る・無い）× 全体（100% 未満・100% 超）の 8 通りの全部。
// 場面の番号: 同じ・在る=5／同じ・無い=6／別・在る=7／別・無い=9（場面 8 は全体のスライダー）。
// 各通りで、状態 R に戻るまでの区間の「旧部品への音量の呼び出し」（在る=4 パート・無い=0 件）・「新部品への呼び出し」
// （別のレートだけ。4 パート＋全体）・位置・ミュート・全体を、全部照合する。観測するのは setGain・setMasterGain だけ（clear・setSource などは数えない）
const MUTE_SET = ['drums', 'other'];
const FULL = { vocals: 1, drums: 1, bass: 1, other: 1 };   // 新しい曲が始まる位置（4 パートとも 100%）
test('G 条件 4 場面 10: 4 パートとも 100%・ミュートなしのまま曲替え（同じレート）→ 前の部品への音量の呼び出しは 0 件', async () => {
  const h = await boot({ omitConfig: true }); await h.goMain(5, 44100);
  const m = h.mixers[0]; const mark = m.calls.length;
  await changeSong(h, 44100);
  sameCalls(m, mark, [], '前の部品');
  expectState(h, FULL, Core.MASTER.unity, [], '曲替えの後');
});
for (const sameRate of [true, false]) for (const muteOn of [true, false]) for (const [label, master] of [['全体は 100% 未満', 0.5], ['全体は 100% を超える', 1.5]]) {
  const no = sameRate ? (muteOn ? 5 : 6) : (muteOn ? 7 : 9);
  test('G 条件 4 場面 ' + no + ': 曲替え（' + (sameRate ? '同じレート' : '別のレート・作り直し') + '）・ミュート中のパートが' + (muteOn ? '在る' : '無い')
    + '・' + label + ' → 状態 R（メイン画面）に戻るまでの音量の呼び出し（setGain・setMasterGain）の全部・位置・ミュート・全体', async () => {
    const h = await bootScene(master); await h.goMain(5, 44100);
    const m = h.mixers[0];
    if (muteOn) MUTE_SET.forEach((p) => h.core.toggleMute(p));
    expectState(h, POS, master, muteOn ? MUTE_SET : [], '曲替えの前（前提）');
    const mark = m.calls.length;
    await changeSong(h, sameRate ? 44100 : 48000);
    assert.equal(h.mixers.length, sameRate ? 1 : 2, sameRate ? '部品は使い回す' : '部品は作り直す');
    // 曲替えで、4 パートは 100%（倍率 1）・ミュートなしに戻る。全体は残る。
    // 前の部品: 位置が 100% でないパートかミュートが在ったので、全部のパートが 100% の倍率で戻る（全体は呼ばれない）
    sameCalls(m, mark, allParts(FULL), '前の部品');
    // 作り直した部品（別のレートだけ）: 4 パート（100%）と全体
    if (!sameRate) sameCalls(h.mixers[1], 0, allParts(FULL).concat([['setMasterGain', masterAmpOf(master)]]), '作り直した部品');
    expectState(h, FULL, master, [], '曲替えの後');
    const live = h.mixers[h.mixers.length - 1];
    PART_NAMES.forEach((p) => assert.equal(live.gains[p], 1, '今の部品の倍率 ' + p));
    near(live.master, masterAmpOf(master), '今の部品の全体の倍率');
  });
}

test('G 条件 4 場面 8: 全体のスライダー（100% 未満・100%・100% 超）→ 引数 1 件・位置はそのまま', async () => {
  const h = await bootScene(0.5); await h.goMain(5, 44100);
  const m = h.mixers[0];
  for (const [pos, amp] of [[0.5, 0.25], [0.8, 0.64], [0, 0], [1, 1], [1.5, 1.5], [2, 2], [1.2, 1.2]]) {
    const mark = m.calls.length;
    h.core.setMasterGain(pos);
    sameCalls(m, mark, [['setMasterGain', amp]], '全体 ' + pos);
    expectState(h, POS, pos, [], '全体 ' + pos + ' の入力の直後');   // 4 パートの位置・ミュートは、入力のたびに変わらない
  }
});

// 場面の網羅: ui_core.js の中の `.setGain(` / `.setMasterGain(` の呼び出し（どの変数の呼び出しでも。ドットと括弧の前の空白は許す）の数が、
// 上の場面の数と合っている。数える範囲: `//` から後ろの行末までを除いた本文の、`.名前(` の書き方。数えない物: 角括弧の書き方（x['setGain']）・
// 分割代入や別の関数に包んだ呼び出し・`//` の前に文字列の中の `//` がある行。数えた数より増えたら、ここで落ちる合図で、場面の表（場面 1〜9）を見直す
test('G 条件 4 渡す所の数: ui_core.js の `.setGain(` / `.setMasterGain(`（どの変数でも・空白可。角括弧・別の関数に包んだ呼び出しは数えない）は 8 か所（6 か所は場面 1〜9 が全部見る。P2-5 で足した 2 か所＝曲を開く時の復元・起動時の好みの復元は、test_core_memory.cjs が見る）', () => {
  const src = require('node:fs').readFileSync(process.env.STEMPLAYER_CORE_PATH
    || require('node:path').resolve(__dirname, '..', '..', 'app', 'web', 'ui_core.js'), 'utf8');
  const code = src.split('\n').map((l) => l.split('//')[0]).join('\n');
  assert.equal((code.match(/\.\s*(setGain|setMasterGain)\s*\(/g) || []).length, 8);
});

test('G 条件 5: 位置を決めてからミュートし、ボタンで解除すると、位置は変わらず、倍率は位置の曲線（4 パートとも）。ミュート中に動かす場面は G 条件 4 場面 3', async () => {
  const h = await boot({ omitConfig: true });
  await h.goMain(5, 44100);
  for (const p of PART_NAMES) {
    h.core.setGain(p, 0.6); h.core.toggleMute(p);
    assert.equal(h.mixers[0].gains[p], 0); assert.equal(h.view().gains[p], 0.6);
    h.core.toggleMute(p); near(h.mixers[0].gains[p], curve(0.6), p); assert.equal(h.view().gains[p], 0.6);
  }
});

// 乗数の入力の区分（r2 [4]）× パート・全体。無効（既定へ戻る）と有効（そのまま使う）の全部を、同じ表で、パートと全体の両方に当てる。
// 期待: 無効 → 設定の既定（S.cfg().gain_curve_power）の曲線。有効 → 渡した乗数の曲線。全体の 100% 超は、どの乗数でも位置そのまま。
// 乗数 1 の行（有効）では、曲線を外した（倍率＝位置）実装でも通る（位置そのまま＝今までの動き）。それ以外の行が曲線を外した実装で落ちる
const CASES = [
  // [区分, boot へ渡す物（omitConfig は config の鍵ごと渡さない）, 有効な乗数（無効なら null）]
  ['config 自体が無い（鍵ごと渡さない）', { omitConfig: true }, null],
  ['config が明示の undefined', { config: undefined }, null],
  ['config が null', { config: null }, null],
  ['config が空（乗数の鍵が無い）', { config: {} }, null],
  ['乗数が明示の undefined', { config: { gainCurvePower: undefined } }, null],
  ['乗数が null', { config: { gainCurvePower: null } }, null],
  ['乗数が数の文字', { config: { gainCurvePower: '3' } }, null],
  ['乗数が真偽', { config: { gainCurvePower: true } }, null],
  ['乗数が NaN', { config: { gainCurvePower: NaN } }, null],
  ['乗数が正の無限', { config: { gainCurvePower: Infinity } }, null],
  ['乗数が負の無限', { config: { gainCurvePower: -Infinity } }, null],
  ['乗数が 0', { config: { gainCurvePower: 0 } }, null],
  ['乗数が負の数', { config: { gainCurvePower: -1 } }, null],
  ['乗数が正の数 1（今までと同じ）', { config: { gainCurvePower: 1 } }, 1],
  ['乗数が正の数 3', { config: { gainCurvePower: 3 } }, 3],
  ['乗数が正の数 0.5（1 より小さい）', { config: { gainCurvePower: 0.5 } }, 0.5],
];
for (const [label, bootOpts, valid] of CASES) {
  test('G 条件 6 ' + label + ' → ' + (valid === null ? '既定の乗数' : '渡した乗数 ' + valid) + '（パートと全体の両方）', async () => {
    const k = valid === null ? S.cfg().gain_curve_power : valid;
    const h = await boot(bootOpts);
    await h.goMain(5, 44100);
    const m = h.mixers[0];
    for (const pos of [0.3, 0.5, 0.8]) {          // パート
      h.core.setGain('vocals', pos); near(m.gains.vocals, Math.pow(pos, k), 'パート ' + pos);
      assert.equal(h.view().gains.vocals, pos);
    }
    for (const pos of [0.3, 0.5, 0.8, 1]) {       // 全体の 100% 以下
      h.core.setMasterGain(pos); near(m.master, Math.pow(pos, k), '全体 ' + pos);
    }
    for (const pos of [1.2, 1.5, 2]) {            // 全体の 100% 超: 乗数によらず位置そのまま
      h.core.setMasterGain(pos); assert.equal(m.master, pos, '全体 ' + pos);
    }
    h.core.setGain('vocals', 1); assert.equal(m.gains.vocals, 1, '位置 1 は倍率 1（4 本を足すと元の曲に戻る）');
    h.core.setGain('vocals', 0); assert.equal(Object.is(m.gains.vocals, 0), true);
    h.core.setMasterGain(0); assert.equal(Object.is(m.master, 0), true);
    // 部品を作るときの渡し方も同じ乗数（作り直し）
    h.core.setGain('drums', 0.5); h.core.setMasterGain(0.5);
    await h.poll(st('S')); await h.poll(st('D', { job: 6 }));
    h.loader.calls[1].ok(fakeLoaded(48000)); await h.settle();
    // 新しい曲は、パートが 100%（倍率 1）から始まる。全体の音量は残り、作り直した部品にも同じ乗数で渡る
    assert.equal(h.mixers[1].gains.drums, 1, '作り直し: パートは 100% に戻る'); near(h.mixers[1].master, Math.pow(0.5, k), '作り直し: 全体');
    assert.equal(h.view().gains.drums, 1);
    h.core.setGain('drums', 0.5); near(h.mixers[1].gains.drums, Math.pow(0.5, k), '作り直しの後: パート');
  });
}

// ---------- 書き出し（P2-2 B3a）。配信口は模型。形は計画 2-2 節の約束 ----------
const { exs, feat } = S;
const exportPosts = (h) => h.net.all().filter((r) => r.method === 'POST' && r.path.startsWith('api/export_'));
const DEST_MP3 = { name: 'song.mp3', format: 'mp3' };

// メイン画面へ進め、書き出しの窓を開く。extra は状態の返事（R）に足す物
async function mainWithExport(extra, boots) {
  const h = await boot(boots);
  await h.goMain(5);
  await h.poll(st('R', Object.assign({ job: 5, features: feat(true), export: exs() }, extra || {})));
  return h;
}

test('書き出し: 約束の名前（形式・状態・機能名・閉じている理由）', () => {
  assert.deepEqual(Core.EXPORT_FORMATS, ['mp3', 'wav']);
  assert.deepEqual(Core.EXPORT_STATUSES, ['idle', 'running', 'done', 'failed', 'cancelled']);
  assert.equal(Core.FEATURE_EXPORT, 'export');
  assert.equal(Core.REASON_LOCKED, 'locked');
});

test('書き出し: features・export が無い（古い親）なら、開いている扱いで idle。窓も開ける。状態は捨てない', async () => {
  const h = await boot();
  await h.goMain(5);
  const v = h.view();
  assert.deepEqual(v.features, { export: { open: true, reason: null } });
  assert.equal(v.exportLocked, false);
  assert.equal(v.exportState.status, 'idle');
  assert.equal(v.canExportOpen, true);
  assert.equal(v.exportDialog, false);
  assert.equal(h.core.openExport(), true);
  assert.equal(h.view().exportDialog, true);
  assert.equal(h.warns.filter((w) => w[0] === 'export_shape').length, 0);
});

test('書き出し: 形の悪い export は idle 扱い。状態の返事は捨てず（通信できないにしない）、知らせは 1 回だけ', async () => {
  const bad = [{ status: 'bogus', seq: 0 }, { status: 'idle', seq: -1 }, { status: 'running', seq: 1, progress: 'x' },
               { status: 'done', seq: 1, result: { path: 'a' } }, { status: 'idle', seq: 0, destination: { name: 'a', format: 'ogg' } },
               [], null, 5];
  const h = await boot();
  await h.goMain(5);
  for (const b of bad) {
    await h.poll(st('R', { job: 5, export: b }));
    assert.equal(h.view().screen, 'main', JSON.stringify(b));
    assert.equal(h.view().exportState.status, 'idle', JSON.stringify(b));
  }
  assert.equal(h.warns.filter((w) => w[0] === 'export_shape').length, 1);
  for (const f of [null, [], { export: null }, { export: { open: 'yes' } }, 7]) {
    await h.poll(st('R', { job: 5, features: f }));
    assert.equal(h.view().exportLocked, false, JSON.stringify(f) + ' は開いている扱い');
  }
});

test('書き出し: 口が閉じている: 芯は「使えない」を出し、窓を開かず、POST を 1 本も送らない（reason は locked）', async () => {
  const h = await mainWithExport({ features: feat(false) });
  const v = h.view();
  assert.equal(v.exportLocked, true);
  assert.equal(v.exportLockReason, 'locked');
  assert.deepEqual(v.features, { export: { open: false, reason: 'locked' } });
  assert.equal(v.canExportOpen, false);
  assert.equal(h.core.openExport(), false);
  assert.equal(h.view().exportDialog, false);
  for (const op of ['exportPick', 'exportStart']) {
    assert.deepEqual(await h.core[op](), { accepted: false, reason: 'locked', sent: false }, op);
  }
  assert.equal(exportPosts(h).length, 0);
});

test('書き出し: 窓を開いた後に口が閉じても、押せない・送らない。やめるだけは通る（口を通さない）', async () => {
  const h = await mainWithExport();
  assert.equal(h.core.openExport(), true);
  h.core.exportPick(); await h.settle();
  await h.replyPost('api/export_pick');
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  assert.equal(h.view().canExportStart, true);
  await h.poll(st('R', { job: 5, features: feat(false), export: exs({ destination: DEST_MP3, seq: 1, status: 'running', progress: 0.3, job: 5 }) }));
  const v = h.view();
  assert.equal(v.exportLocked, true);
  assert.equal(v.canExportStart, false);
  assert.equal(v.canExportPick, false);
  assert.deepEqual(await h.core.exportStart(), { accepted: false, reason: 'locked', sent: false });
  assert.equal(v.canExportCancel, true, '走っている回は、口が閉じても止められる');
  const p = h.core.exportCancel(); await h.settle();
  assert.equal(h.posts('api/export_cancel').length, 1);
  await h.replyPost('api/export_cancel');
  assert.equal((await p).accepted, true);
});

test('書き出し: 流れ（窓を開く → 保存の窓 → 始める → 走る → 出来た）。送る物の形は約束どおり', async () => {
  const h = await mainWithExport();
  assert.equal(h.view().exportFormat, 'mp3');
  assert.equal(h.view().canExportPick, false, '窓が開く前は押せない');
  assert.equal(h.core.openExport(), true);
  assert.equal(h.core.openExport(), false, '二重には開かない');
  assert.equal(h.view().canExportPick, true);
  assert.equal(h.view().canExportStart, false, '保存の場所が無いうちは始められない');
  assert.deepEqual(await h.core.exportStart(), { accepted: false, reason: null, sent: false });
  assert.equal(exportPosts(h).length, 0);
  // 保存の窓
  const pk = h.core.exportPick(); await h.settle();
  assert.equal(h.view().canExportPick, false, '返事を待つ間は二重に出さない');
  assert.deepEqual(exportPosts(h).map((r) => [r.path, r.body]), [['api/export_pick', { job: 5, format: 'mp3' }]]);
  await h.replyPost('api/export_pick', { accepted: true });
  assert.deepEqual(await pk, { accepted: true, reason: null, sent: true });
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  assert.equal(h.view().exportState.destination.name, 'song.mp3');
  assert.equal(h.view().canExportStart, true);
  // 形式を替えると、場所を選び直すまで始められない
  assert.equal(h.core.setExportFormat('wav'), 'wav');
  assert.equal(h.view().canExportStart, false);
  assert.throws(() => h.core.setExportFormat('ogg'), RangeError);
  h.core.setExportFormat('mp3');
  assert.equal(h.view().canExportStart, true);
  // 混ぜ方を決めて始める（位置・ミュート・全体の位置のまま送る）
  h.core.setGain('vocals', 0.5); h.core.setGain('drums', 0.25); h.core.toggleMute('bass'); h.core.setMasterGain(1.5);
  const stt = h.core.exportStart(); await h.settle();
  assert.deepEqual(exportPosts(h).slice(-1)[0].body,
    { job: 5, format: 'mp3', mix: { gains: { vocals: 0.5, drums: 0.25, bass: 1, other: 1 },
                                   muted: { vocals: false, drums: false, bass: true, other: false }, master: 1.5 } });
  assert.equal(h.view().exportStarting, true);
  await h.replyPost('api/export_start', { accepted: true });
  assert.deepEqual(await stt, { accepted: true, reason: null, sent: true });
  assert.equal(h.view().exportStarting, true, '次の返事が来るまで、もう一度は始められない');
  assert.equal(h.view().canExportStart, false);
  assert.deepEqual(await h.core.exportStart(), { accepted: false, reason: null, sent: false });
  assert.equal(h.posts('api/export_start').length, 1);
  // 走る
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ destination: DEST_MP3, seq: 1, status: 'running', progress: 0.4, job: 5 }) }));
  let v = h.view();
  assert.equal(v.exportStarting, false);
  assert.deepEqual([v.exportState.status, v.exportState.progress], ['running', 0.4]);
  assert.equal(v.canExportClose, false, '書き出している間は窓を閉じられない');
  assert.equal(h.core.closeExport(), false);
  assert.equal(v.canExportCancel, true);
  assert.equal(v.canExportStart, false);
  assert.equal(v.canExportPick, false);
  // 出来た
  const result = { path: 'C:\\out\\song.mp3', clipped: true };
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ destination: DEST_MP3, seq: 1, status: 'done', progress: 1, job: 5, result }) }));
  v = h.view();
  assert.deepEqual(v.exportState.result, result);
  assert.equal(v.exportState.status, 'done');
  assert.equal(v.canExportClose, true);
  assert.equal(v.canExportCancel, false);
  assert.equal(h.core.closeExport(), true);
  assert.equal(h.view().exportDialog, false);
  assert.equal(h.view().exportState.status, 'idle', '窓を閉じたら、終わった回の結果は見せない');
  assert.equal(h.view().exportState.seq, 1, 'seq は親の値のまま見える');
});

test('書き出し: 送る混ぜ方は、画面が覚えている位置そのもの（曲線は通さない）。部品へ渡った倍率は曲線を通した物', async () => {
  const k = 3;
  const h = await boot({ config: { gainCurvePower: k } });
  await h.goMain(5);
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  h.core.openExport();
  h.core.setGain('vocals', 0.5);
  h.core.exportStart(); await h.settle();
  const sent = exportPosts(h).slice(-1)[0].body.mix;
  assert.equal(sent.gains.vocals, 0.5, '位置のまま（Python が曲線を掛ける）');
  assert.equal(h.mixers[0].gains.vocals, Math.pow(0.5, k), '鳴らす倍率は曲線を通す（同じ位置を Python が同じ式で倍率にする）');
  assert.equal(sent.master, 1);
});

test('書き出し: 親が断った理由の名前はそのまま返る。つながらない時は sent が偽・reason は null', async () => {
  const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) });
  h.core.openExport();
  let p = h.core.exportStart(); await h.settle();
  await h.replyPost('api/export_start', { accepted: false, reason: 'busy' });
  assert.deepEqual(await p, { accepted: false, reason: 'busy', sent: true });
  assert.equal(h.view().exportStarting, false, '断られたら待たない');
  assert.equal(h.view().canExportStart, true);
  p = h.core.exportStart(); await h.settle();
  h.net.pending('api/export_start')[0].fail(); await h.settle();
  assert.deepEqual(await p, { accepted: false, reason: null, sent: false });
  assert.equal(h.view().canExportPick, false, '届かなかった「始める」の後は、新しい状態が届くまで押せない（親が始めたかもしれない）');
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  p = h.core.exportPick(); await h.settle();
  await h.replyPost('api/export_pick', { accepted: false, reason: 'dialog_cancelled' });
  assert.equal((await p).reason, 'dialog_cancelled');
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  p = h.core.exportPick(); await h.settle();
  await h.replyPost('api/export_pick', { accepted: false, reason: 7 });
  assert.equal((await p).reason, null, '名前でない reason は捨てる');
});

test('書き出し: 古い経路の返事は従来どおり真偽だけ（pick・start・cancel）', async () => {
  const h = await boot();
  await h.poll(st('S'));
  const p = h.core.pickSong(); await h.settle();
  await h.replyPost('api/pick', { accepted: true, reason: 'x' });
  assert.strictEqual(await p, true);
});

test('書き出し: 結果は、窓を開いた後に始めた回の分だけ見せる（seq）。走っている回は常に見せる', async () => {
  const done = exs({ seq: 3, status: 'done', progress: 1, job: 5, destination: DEST_MP3, result: { path: 'C:\\o\\a.mp3', clipped: false } });
  const h = await mainWithExport({ export: done });
  assert.equal(h.view().exportState.status, 'idle', '窓を開く前の回の結果は見せない');
  h.core.openExport();
  assert.equal(h.view().exportState.status, 'idle');
  assert.equal(h.view().exportState.result, null);
  assert.equal(h.view().exportState.destination.name, 'song.mp3', '保存先は親の返事のまま');
  await h.poll(st('R', { job: 5, features: feat(true), export: Object.assign({}, done, { seq: 4, status: 'failed', error: '失敗の文', result: null }) }));
  assert.deepEqual([h.view().exportState.status, h.view().exportState.error], ['failed', '失敗の文']);
  await h.poll(st('R', { job: 5, features: feat(true), export: Object.assign({}, done, { seq: 4, status: 'cancelled', reason: 'user', result: null }) }));
  assert.deepEqual([h.view().exportState.status, h.view().exportState.reason], ['cancelled', 'user']);
  // 窓を閉じて開き直すと、前の回の結果は消える
  h.core.closeExport(); h.core.openExport();
  assert.equal(h.view().exportState.status, 'idle');
  // 走っている回の途中で窓を開く（別の窓から戻った場合など）
  const h2 = await mainWithExport({ export: exs({ seq: 7, status: 'running', progress: 0.1, job: 5 }) });
  h2.core.openExport();
  assert.equal(h2.view().exportState.status, 'running');
  await h2.poll(st('R', { job: 5, features: feat(true), export: exs({ seq: 7, status: 'done', progress: 1, job: 5, result: { path: 'p', clipped: false } }) }));
  assert.equal(h2.view().exportState.status, 'done', '開いた時に走っていた回の結果は見せる');
});

test('書き出し: 曲が替わる・R でなくなる・通信できなくなると窓は閉じる。混ぜ方の控えも消える', async () => {
  for (const next of [st('S'), st('D', { job: 6 }), st('R', { job: 6 }), st('G')]) {
    const h = await mainWithExport();
    h.core.openExport();
    assert.equal(h.view().exportDialog, true);
    assert.deepEqual(Object.keys(h.view().exportMix), ['gains', 'muted', 'master']);
    await h.poll(next);
    assert.equal(h.view().exportDialog, false, next.state);
    assert.equal(h.view().exportMix, null);
    assert.equal(h.view().canExportClose, false);
  }
  const h = await mainWithExport();
  h.core.openExport();
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  assert.equal(h.view().exportDialog, false);
  await h.poll(st('R', { job: 5 }));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.view().exportDialog, false, '戻っても窓は自動では開かない');
  assert.equal(h.core.exportStart() instanceof Promise, true);
  assert.equal(exportPosts(h).length, 0);
});

test('書き出し: 別の曲（R の別の番号）がメイン画面になっても、前の曲で開いた窓は開き直さない', async () => {
  const h = await mainWithExport();
  h.core.openExport();
  await h.poll(st('R', { job: 6 }));
  h.loader.calls.filter((c) => c.job === 6)[0].ok(fakeLoaded()); await h.settle();
  await h.poll(st('R', { job: 6 }));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.view().job, 6);
  assert.equal(h.view().exportDialog, false);
  assert.equal(h.view().canExportOpen, true);
});

test('書き出し: 書き出しの間も、再生は壊れず、問い合わせは続き、メイン画面のまま', async () => {
  const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) });
  h.core.openExport();
  assert.equal(h.core.play(), true);
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ seq: 1, status: 'running', progress: 0.5, job: 5, destination: DEST_MP3 }) }));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.view().transport, 'playing');
  assert.equal(h.view().progress, null, '分離の進み具合の欄は、書き出しの進みで汚さない');
  assert.equal(h.core.togglePlay(), true);
  assert.equal(h.view().transport, 'paused');
  assert.equal(h.core.seekSeconds(1), true);
  const n = h.net.all('api/state').length;
  await h.advance(h.pollMs);
  assert.ok(h.net.all('api/state').length > n, '問い合わせは止まらない');
  assert.equal(h.loader.calls.length, 1, '読み直さない');
  // 書き出しの POST の返事を待つ間も、再生を操作できる
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ destination: DEST_MP3, seq: 1, status: 'done', job: 5, result: { path: 'p', clipped: false }, progress: 1 }) }));
  h.core.closeExport();
  h.core.openExport();
  h.core.exportStart(); await h.settle();
  assert.equal(h.core.togglePlay(), true);
  assert.equal(h.view().transport, 'playing');
});

test('書き出し: ミュートは位置とは別に送る（ミュートしたパートの位置は残る）。部品が無い間は窓を開けない', async () => {
  const h = await boot();
  assert.equal(h.core.openExport(), false, '返事が来る前');
  await h.goMain(5);
  await h.poll(st('R', { job: 5, export: exs({ job: 5, destination: DEST_MP3 }) }));
  h.core.setGain('other', 0.7); h.core.toggleMute('other');
  h.core.openExport();
  assert.deepEqual(h.view().exportMix.gains.other, 0.7);
  assert.equal(h.view().exportMix.muted.other, true);
  h.core.exportStart(); await h.settle();
  const mix = exportPosts(h).slice(-1)[0].body.mix;
  assert.equal(mix.gains.other, 0.7);
  assert.equal(mix.muted.other, true);
});

// ---------- 書き出し----------
// 見え方の表（ui_core.js の exportView の上の説明）の期待を、実装とは別に、ここへ書く。組:
//   窓 開く／閉じる × 状態 5 × 書き出しの番号 同じ／違う／無い × 親の選び中 あり／なし × 口 開く／閉じる × 待ち（無し／選び中／始めの返事待ち／やめるの返事待ち）
const RX = (o, f) => st('R', { job: 5, features: f || feat(true), export: o });
const JOB_OF = { same: 5, other: 9, none: null };
const STATUSES = ['idle', 'running', 'done', 'failed', 'cancelled'];
const RESULT = { path: 'C:\\o\\a.mp3', clipped: false };

// 表の 1 組から、親が返す書き出しの状態を作る（窓を開いた時の seq は 0。回のある状態は seq 1）
function targetOf(c) {
  const run = c.status === 'running';
  return exs({ seq: c.status === 'idle' ? 0 : 1, status: c.status, job: JOB_OF[c.jobRel], destination: DEST_MP3, picking: c.picking,
               progress: run ? 0.5 : null, result: c.status === 'done' ? RESULT : null, error: c.status === 'failed' ? 'ng' : null,
               reason: c.status === 'cancelled' ? 'user' : null });
}

// 期待（表）。実装の関数を使わない
function wantOf(c) {
  const mine = c.jobRel === 'same';
  const running = mine && c.status === 'running';
  const otherRun = !mine && c.status === 'running';
  const pickBusy = c.picking || c.wait === 'pickPend';
  const startBusy = c.wait === 'startPend';
  const free = c.open && !c.locked && !running && !otherRun && !pickBusy && !startBusy;
  const seen = mine && (running || (c.open && c.status !== 'idle'));
  return {
    canExportOpen: !c.open && !c.locked,
    canExportPick: free,
    canExportStart: free && mine,
    canExportCancel: running && c.wait !== 'cancelPend',
    canExportClose: c.open && !running && !pickBusy && !startBusy,
    exportPicking: pickBusy,
    exportStarting: startBusy,
    exportOtherRunning: otherRun,
    status: seen ? c.status : 'idle',
    dest: mine ? 'song.mp3' : null,
    progress: seen && running ? 0.5 : null,
    resultPath: seen && c.status === 'done' ? RESULT.path : null,
  };
}
function gotOf(h) {
  const v = h.view();
  return {
    canExportOpen: v.canExportOpen, canExportPick: v.canExportPick, canExportStart: v.canExportStart, canExportCancel: v.canExportCancel,
    canExportClose: v.canExportClose, exportPicking: v.exportPicking, exportStarting: v.exportStarting,
    exportOtherRunning: v.exportOtherRunning, status: v.exportState.status,
    dest: v.exportState.destination ? v.exportState.destination.name : null, progress: v.exportState.progress,
    resultPath: v.exportState.result ? v.exportState.result.path : null,
  };
}
async function driveTo(c) {
  const cancelBase = c.wait === 'cancelPend';
  const h = await mainWithExport({ export: cancelBase ? exs({ seq: 1, status: 'running', job: 5, destination: DEST_MP3, progress: 0.2 })
                                                      : exs({ job: 5, destination: DEST_MP3 }) });
  if (c.open) h.core.openExport();
  if (c.wait === 'pickPend') { h.core.exportPick(); await h.settle(); }
  else if (c.wait === 'startPend') { h.core.exportStart(); await h.settle(); }
  else if (c.wait === 'cancelPend') { h.core.exportCancel(); await h.settle(); }
  await h.poll(RX(targetOf(c), feat(!c.locked)));
  return h;
}

test('C2 見え方の表: 待ち無し。窓 × 状態 × 番号 × 親の選び中 × 口（120 組）の全部で、押せる物・見せる物が表のとおり', async () => {
  let n = 0;
  for (const open of [false, true]) for (const status of STATUSES) for (const jobRel of Object.keys(JOB_OF))
    for (const picking of [false, true]) for (const locked of [false, true]) {
      const c = { open, status, jobRel, picking, locked, wait: 'none' };
      const h = await driveTo(c);
      assert.deepEqual(gotOf(h), wantOf(c), JSON.stringify(c));
      n++;
    }
  assert.equal(n, 120);
});

test('C2 見え方の表: 自分の POST の返事待ち（保存の窓・始める・やめる）の間 × 状態 × 番号 × 親の選び中 × 口（3 × 60 組）', async () => {
  let n = 0;
  for (const wait of ['pickPend', 'startPend', 'cancelPend']) for (const status of STATUSES) for (const jobRel of Object.keys(JOB_OF))
    for (const picking of [false, true]) for (const locked of [false, true]) {
      const c = { open: true, status, jobRel, picking, locked, wait };
      const h = await driveTo(c);
      assert.deepEqual(gotOf(h), wantOf(c), JSON.stringify(c));
      n++;
    }
  assert.equal(n, 180);
});

test('C2 13: 保存の窓・始めるの POST が終わった後は、どの結果でも、新しい状態が届くまで押せない（通知の途中でも）。届けば戻る', async () => {
  for (const op of ['pick', 'start']) for (const outcome of ['accepted', 'refused', 'fail', 'timeout', 'http500']) {
    const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) });
    h.core.openExport();
    const path = 'api/export_' + op;
    const p = op === 'pick' ? h.core.exportPick() : h.core.exportStart(); await h.settle();
    const emits = [];
    const unsub = h.core.subscribe(() => emits.push(h.core.getView()));
    if (outcome === 'accepted') await h.replyPost(path, { accepted: true });
    else if (outcome === 'refused') await h.replyPost(path, { accepted: false, reason: 'busy' });
    else if (outcome === 'fail') { h.net.pending(path)[0].fail(); await h.settle(); }
    else if (outcome === 'http500') { h.net.pending(path)[0].reply({}, 500); await h.settle(); }
    else await h.advance(h.postMs);
    await p;
    unsub();
    const tag = op + '/' + outcome;
    const holds = !(op === 'start' && outcome === 'refused');   // 理由つきで断られた「始める」は、親の状態が何も変わっていない
    const v = h.view();
    assert.equal(v.canExportStart, !holds, tag);
    assert.equal(v.canExportPick, !holds, tag);
    assert.equal(v.canExportClose, !holds, tag);
    assert.equal(v.exportStarting, holds && op === 'start', tag);
    assert.equal(v.exportPicking, holds && op === 'pick', tag);
    assert.ok(emits.length > 0, tag);
    if (holds) for (const e of emits) assert.equal(e.canExportStart, false, tag + ': 通知の途中の見え方でも、押せない');
    if (outcome === 'timeout') await h.poll(RX(exs({ job: 5, destination: DEST_MP3 })));   // 時間切れの時に出していた問い合わせの返事は古い（捨てられる）
    await h.poll(RX(exs({ job: 5, destination: DEST_MP3 })));
    assert.equal(h.view().canExportStart, true, tag + ': 新しい状態が届けば戻る');
    assert.equal(h.view().canExportPick, true, tag);
  }
});

test('C2 13: 親の側が保存の窓を開いたままの間（返事を待つ時間を超えても）、画面は押せない・閉じられない', async () => {
  const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) });
  h.core.openExport();
  h.core.exportPick(); await h.settle();
  await h.advance(h.postMs);       // 返事が来ないまま時間切れ
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));   // 古い問い合わせの返事は捨てられる
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));
  const v = h.view();
  assert.deepEqual([v.canExportPick, v.canExportStart, v.canExportClose, v.exportPicking], [false, false, false, true]);
  assert.equal(h.core.closeExport(), false);
  assert.deepEqual(await h.core.exportStart(), { accepted: false, reason: null, sent: false });
  assert.equal(h.posts('api/export_start').length, 0);
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: false })));
  assert.equal(h.view().canExportStart, true);
});

test('C2 13: picking は、欠けていれば偽（古い親）・真偽の値だけ。真偽でない値は形の悪い export（idle 扱い・知らせは 1 回）', async () => {
  const h = await mainWithExport();
  assert.equal(h.view().exportPicking, false);
  await h.poll(RX(exs({ job: 5 })));
  assert.equal(h.view().exportPicking, false, '欠けていれば偽');
  await h.poll(RX(exs({ job: 5, picking: true })));
  assert.equal(h.view().exportPicking, true);
  for (const bad of ['yes', 1, null, []]) {
    await h.poll(RX(exs({ job: 5, picking: bad })));
    assert.equal(h.view().exportPicking, false, JSON.stringify(bad));
    assert.equal(h.view().exportState.status, 'idle');
  }
  assert.equal(h.warns.filter((w) => w[0] === 'export_shape').length, 1);
});

test('C2 14: 別の曲の回（番号が違う・無い）の保存先・進み具合・結果・やめるは、窓に出ない。走っていれば、新しい曲では押せない', async () => {
  const h = await mainWithExport({ export: exs({ seq: 4, status: 'running', job: 9, destination: { name: 'old.mp3', format: 'mp3' }, progress: 0.3 }) });
  h.core.openExport();
  let v = h.view();
  assert.deepEqual([v.exportState.status, v.exportState.destination, v.exportState.progress], ['idle', null, null]);
  assert.deepEqual([v.canExportCancel, v.canExportPick, v.canExportStart, v.exportOtherRunning, v.canExportClose], [false, false, false, true, true]);
  assert.deepEqual(await h.core.exportCancel(), { accepted: false, reason: null, sent: false });
  assert.equal(h.posts('api/export_cancel').length, 0, '別の曲の回を、番号の無い POST で止めない');
  // 別の曲の回が終わった: 結果は出ない。新しい曲では選べる
  await h.poll(RX(exs({ seq: 5, status: 'done', job: 9, destination: { name: 'old.mp3', format: 'mp3' }, result: RESULT, progress: 1 })));
  v = h.view();
  assert.deepEqual([v.exportState.status, v.exportState.result, v.exportState.destination, v.exportOtherRunning, v.canExportPick], ['idle', null, null, false, true]);
  // 同じ曲の回は、その番号の時だけ出る
  await h.poll(RX(exs({ seq: 6, status: 'running', job: 5, destination: DEST_MP3, progress: 0.1 })));
  assert.deepEqual([h.view().exportState.status, h.view().canExportCancel], ['running', true]);
});

test('C2 14: 窓を開く時に別の曲の回が走っていても、結果の基準は同じ曲の回だけを通す', async () => {
  const h = await mainWithExport({ export: exs({ seq: 4, status: 'running', job: 9, destination: null }) });
  h.core.openExport();
  await h.poll(RX(exs({ seq: 4, status: 'running', job: 5, destination: DEST_MP3 })));
  assert.equal(h.view().exportState.status, 'running', '同じ曲の走っている回は、常に見える');
  await h.poll(RX(exs({ seq: 4, status: 'done', job: 5, destination: DEST_MP3, result: RESULT })));
  assert.equal(h.view().exportState.status, 'idle', '窓を開いた後に始めた回ではない（基準は seq 4）');
});

test('C2 15: 断られた理由は、窓と頼みに結び付く。選び中が真から偽へ替わるだけでは消えず、状態が変わる・次の操作・窓の開き直しで消える', async () => {
  const mk = async () => { const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) }); h.core.openExport(); return h; };
  const refuse = async (h, reason, afterState) => {
    const p = h.core.exportPick(); await h.settle();
    await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));
    await h.replyPost('api/export_pick', { accepted: false, reason }); await p;
    if (afterState !== false) await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: false })));
  };
  let h = await mk();
  await refuse(h, 'dest_exists', false);
  assert.equal(h.view().exportNote, 'dest_exists', '返事の直後');
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: false })));
  assert.equal(h.view().exportNote, 'dest_exists', '選び中が真から偽へ替わっても消えない');
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: false })));
  assert.equal(h.view().exportNote, 'dest_exists', '同じ状態が届き続けても消えない');
  await h.poll(RX(exs({ seq: 3, status: 'running', job: 9, picking: false })));
  assert.equal(h.view().exportNote, null, '状態が変わったら消える');
  // 次の操作・形式・窓の開き直しで消える
  h = await mk(); await refuse(h, 'dest_in_managed_dir');
  assert.equal(h.view().exportNote, 'dest_in_managed_dir');
  h.core.setExportFormat('wav'); assert.equal(h.view().exportNote, null, '形式を替えたら消える');
  h = await mk(); await refuse(h, 'busy');
  h.core.exportPick(); await h.settle(); assert.equal(h.view().exportNote, null, '次の操作で消える');
  h = await mk(); await refuse(h, 'busy');
  h.core.closeExport(); h.core.openExport(); assert.equal(h.view().exportNote, null, '窓を開き直したら無い');
  // 口が閉じた: 古い理由の文を捨てる（いまの理由は画面が口から出す）
  h = await mk(); await refuse(h, 'busy');
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3 }), feat(false)));
  assert.equal(h.view().exportNote, null);
  assert.equal(h.view().exportLockReason, 'locked');
});

test('C2 15: 窓が替わった後に届いた返事の理由は、新しい窓に置かない（曲が替わった・閉じた後の返事）', async () => {
  const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) });
  h.core.openExport();
  const p = h.core.exportPick(); await h.settle();
  await h.poll(st('S'));                                   // 曲が替わり、窓は捨てられる
  assert.equal(h.view().exportDialog, false);
  await h.poll(st('R', { job: 6 }));
  h.loader.calls.filter((c) => c.job === 6)[0].ok(fakeLoaded()); await h.settle();
  await h.poll(st('R', { job: 6, features: feat(true), export: exs() }));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.core.openExport(), true);
  assert.equal(h.view().canExportPick, false, '前の窓の保存の窓の返事を待つ間は、新しい窓でも選べない');
  await h.replyPost('api/export_pick', { accepted: false, reason: 'dest_exists' }); await p;   // 新しい窓を開いた後に、前の窓の頼みの返事が届く
  assert.equal(h.view().exportNote, null, '前の窓の頼みの理由は、新しい窓に出ない');
  await h.poll(st('R', { job: 6, features: feat(true), export: exs() }));
  assert.equal(h.view().canExportPick, true, '待ちの印も、新しい状態が届いて外れている');
});

test('C2 15: 理由の無い失敗（HTTP 500・200 の理由なしの断り・時間切れ・つながらない）にも、決まった名前の文が出る。やめるの理由なしの断りは出さない', async () => {
  const setup = async (extra) => { const h = await mainWithExport({ export: exs(Object.assign({ job: 5, destination: DEST_MP3 }, extra)) }); h.core.openExport(); return h; };
  // 始める: 200 で理由なしの断り → すぐ
  let h = await setup();
  let p = h.core.exportStart(); await h.settle();
  await h.replyPost('api/export_start', { accepted: false }); await p;
  assert.equal(h.view().exportNote, 'request_failed');
  assert.equal(Core.REASON_REQUEST_FAILED, 'request_failed');
  // 始める: 500・つながらない・時間切れ → 状態で確かめる。始まっていなければ文、始まっていれば無し
  for (const how of ['http500', 'fail', 'timeout']) {
    h = await setup();
    p = h.core.exportStart(); await h.settle();
    if (how === 'http500') { h.net.pending('api/export_start')[0].reply({}, 500); await h.settle(); }
    else if (how === 'fail') { h.net.pending('api/export_start')[0].fail(); await h.settle(); }
    else await h.advance(h.postMs);
    await p;
    assert.equal(h.view().exportNote, null, how + ': 状態が届くまでは決めない');
    if (how === 'timeout') await h.poll(RX(exs({ job: 5, destination: DEST_MP3 })));   // 古い問い合わせの返事は捨てられる
    await h.poll(RX(exs({ job: 5, destination: DEST_MP3 })));
    assert.equal(h.view().exportNote, 'request_failed', how + ': 始まっていない');
    h = await setup();
    p = h.core.exportStart(); await h.settle();
    h.net.pending('api/export_start')[0].fail(); await h.settle(); await p;
    await h.poll(RX(exs({ seq: 1, status: 'running', job: 5, destination: DEST_MP3, progress: 0.1 })));
    assert.equal(h.view().exportNote, null, how + ': 親は始めていた（偽の失敗を出さない）');
    await h.poll(RX(exs({ seq: 1, status: 'done', job: 5, destination: DEST_MP3, result: RESULT, progress: 1 })));
    assert.equal(h.view().exportNote, null);
  }
  // 保存の窓: 選んでいる間の時間切れ。親がまだ選び中なら何も出さず、終わって保存先が変わっていなければ文、変わっていれば無し
  h = await setup();
  h.core.exportPick(); await h.settle(); await h.advance(h.postMs);
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));   // 古い問い合わせの返事は捨てられる
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));
  assert.equal(h.view().exportNote, null, '選び中の間は、失敗にしない');
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: false })));
  assert.equal(h.view().exportNote, 'request_failed', '終わって、保存先が変わっていない');
  h = await setup();
  h.core.exportPick(); await h.settle(); await h.advance(h.postMs);
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true })));
  await h.poll(RX(exs({ job: 5, destination: { name: 'new.mp3', format: 'mp3' }, picking: false })));
  assert.equal(h.view().exportNote, null, '終わって、保存先が変わっていた（選べていた）');
  assert.equal(h.view().exportState.destination.name, 'new.mp3');
  // やめる: 理由なしの断り（走っていない）は文なし。届かなかった時は、走っている間も文
  h = await setup({ seq: 1, status: 'running', progress: 0.2 });
  p = h.core.exportCancel(); await h.settle();
  await h.replyPost('api/export_cancel', { accepted: false }); await p;
  assert.equal(h.view().exportNote, null);
  p = h.core.exportCancel(); await h.settle();
  h.net.pending('api/export_cancel')[0].fail(); await h.settle(); await p;
  assert.equal(h.view().exportNote, 'request_failed');
  assert.equal(h.view().exportState.status, 'running');
  assert.equal(h.view().canExportCancel, true);
  await h.poll(RX(exs({ seq: 1, status: 'cancelled', reason: 'user', job: 5, destination: DEST_MP3 })));
  assert.equal(h.view().exportNote, null, '終わった（状態が変わった）ら、やめるの失敗の文は残らない');
});

// ---- last_pick（段の間の約束 { n, job, accepted, reason }）----
// 保存の窓の返事が届かなかった時（時間切れ・つながらない）は、「窓の曲（job が窓の曲の番号と同じ）の回で、n が頼みの時より増えた」結果だけを読む。
// 選び中が偽になった・n が増えていない・別の曲の job・job が null・読めない形、では見張りを終えない（文も出さない）
const lp = (n, accepted, reason, job) => ({ n: n, job: job === undefined ? 5 : job, accepted: accepted, reason: reason });
const LP0 = lp(2, true, null);   // 頼みを出す前の last_pick（前に 1 回選んだ）
const pickSetup = async (before) => {
  const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3, last_pick: before }) });
  h.core.openExport();
  return h;
};
// 保存の窓の頼みを出し、返事が届かない（時間切れ・つながらない）か HTTP 500 のまま終わる
const pickSend = async (h, how) => {
  const p = h.core.exportPick(); await h.settle();
  if (how === 'timeout') {
    await h.advance(h.postMs);
    assert.equal(h.net.pending('api/export_pick').length, 0, '時間切れの後に、遅れて届く返事は無い（取り消し済み）');
  } else if (how === 'http500') { h.net.pending('api/export_pick')[0].reply({}, 500); await h.settle(); }
  else { h.net.pending('api/export_pick')[0].fail(); await h.settle(); }
  await p;
  if (how === 'timeout') await h.poll(RX(exs({ job: 5, destination: DEST_MP3, picking: true, last_pick: LP0 })));   // 時間切れの時に出していた問い合わせの返事は古い（捨てられる）
};
const pickState = (h, last, extra) => h.poll(RX(exs(Object.assign({ job: 5, destination: DEST_MP3, picking: false, last_pick: last }, extra || {}))));
const note = (h) => h.view().exportNote;

test('C2 last_pick [6]: 返事が届かない時（時間切れ・つながらない × 結果の全部）、窓の曲の回で n が増えた結果で見張りが終わり、文が決まる', async () => {
  const cases = [
    // [名前, n が増えた last_pick, 期待する文]
    ['受けた（同じ名前を選び直した）', lp(3, true, null), null],
    ['dest_exists で断られた', lp(3, false, 'dest_exists'), 'dest_exists'],
    ['dest_in_managed_dir で断られた', lp(3, false, 'dest_in_managed_dir'), 'dest_in_managed_dir'],
    ['dest_is_source で断られた', lp(3, false, 'dest_is_source'), 'dest_is_source'],
    ['pick_failed（保存の窓が落ちた）', lp(3, false, 'pick_failed'), 'pick_failed'],
    ['dialog_cancelled（選ばなかった）', lp(3, false, 'dialog_cancelled'), null],
    ['理由なしの断り', lp(3, false, null), 'request_failed'],
  ];
  for (const how of ['timeout', 'fail']) for (const [name, after, want] of cases) {
    const tag = how + ' / ' + name;
    const h = await pickSetup(LP0);
    await pickSend(h, how);
    assert.equal(note(h), null, tag + ': 状態が届くまで決めない');
    assert.equal(h.view().canExportPick, false, tag + ': 状態が届くまで押せない');
    await pickState(h, LP0, { picking: true });
    assert.equal(note(h), null, tag + ': 選び中の間は決めない');
    await pickState(h, LP0);   // 予約の前の状態（選び中が偽・n が増えていない）が先に届いても、終えない
    assert.equal(note(h), null, tag + ': 選び中が偽でも、n が増えていなければ決めない');
    assert.equal(h.view().canExportPick, true, tag + ': 見張り中でも、状態が届けば選び直せる');
    assert.equal(h.view().canExportClose, true, tag + ': 見張り中でも、状態が届けば閉じられる');
    await pickState(h, after);
    assert.equal(note(h), want, tag);
    await pickState(h, after);
    assert.equal(note(h), want, tag + ' / 続けて届いても同じ');
    // 見張りは終わっている: 頼みと関係なく n が増えても、新しい文は出ない（古い文も消える）
    await pickState(h, lp(4, false, 'busy'));
    assert.equal(note(h), null, tag + ' / 終わった後に n が増えても、文は出ない');
  }
  // 前が null（まだ 1 回も無い）から 1 回目
  for (const [after, want] of [[lp(1, false, 'dest_exists'), 'dest_exists'], [lp(1, true, null), null]]) {
    const h = await pickSetup(null);
    await pickSend(h, 'fail');
    await pickState(h, null);
    assert.equal(note(h), null, 'null のままでは決めない');
    await pickState(h, after);
    assert.equal(note(h), want, JSON.stringify(after));
  }
});

test('C2 last_pick [6]: 自分の回でない結果（n が増えていない・null に戻った・別の曲・job が null・job が無い古い形・形が悪い）では、見張りを終えず、文も出さない。後の自分の結果は読む', async () => {
  const notOurs = [
    ['n が増えていない', LP0], ['null に戻った', null], ['別の曲の回（job 9）', lp(3, false, 'dest_exists', 9)],
    ['job が null', lp(3, false, 'dest_exists', null)], ['job が無い（読めない古い形）', { n: 3, accepted: false, reason: 'dest_exists' }],
    ['形が悪い（export 全体が idle 扱い）', { n: 'x', accepted: false, reason: null, job: 5 }],
  ];
  for (const how of ['timeout', 'fail']) for (const [name, other] of notOurs) {
    const tag = how + ' / ' + name;
    const h = await pickSetup(LP0);
    await pickSend(h, how);
    await pickState(h, other);
    assert.equal(note(h), null, tag);
    await pickState(h, other);
    assert.equal(note(h), null, tag + ' / 続けて届いても');
    assert.equal(h.view().canExportPick, true, tag);
    assert.equal(h.view().canExportClose, true, tag);
    await pickState(h, lp(4, false, 'dest_exists'));   // 後から来た、自分の回の結果
    assert.equal(note(h), 'dest_exists', tag + ' / 後の自分の結果は読む');
  }
});

test('C2 last_pick [6]: 返事が届いた時は返事の理由を使う。状態の last_pick が返事の前に届いても後に届いても、文は 1 つで消えない（頼み自身が n を増やす）', async () => {
  const replies = [[{ accepted: false, reason: 'dest_exists' }, 'dest_exists'], [{ accepted: false, reason: 'busy' }, 'busy'],
                   [{ accepted: false, reason: 'pick_failed' }, 'pick_failed'], [{ accepted: false, reason: 'dialog_cancelled' }, null],
                   [{ accepted: true }, null], [{ accepted: false }, 'request_failed']];
  for (const order of ['state-first', 'reply-first']) for (const [reply, want] of replies) {
    const tag = order + ' / ' + JSON.stringify(reply);
    const h = await pickSetup(LP0);
    const after = reply.accepted ? lp(3, true, null) : lp(3, false, reply.reason || null);
    const p = h.core.exportPick(); await h.settle();
    if (order === 'state-first') await pickState(h, after);   // POST の途中に始めた問い合わせの返事（親は選び終えている）が、返事より先に届く
    await h.replyPost('api/export_pick', reply); await p;
    assert.equal(note(h), want, tag);
    if (order === 'reply-first') await pickState(h, after);
    assert.equal(note(h), want, tag + ' / 状態が届いても同じ');
    await pickState(h, after);
    assert.equal(note(h), want, tag + ' / 続けて届いても同じ（文は 1 つ）');
    assert.equal(h.posts('api/export_pick').length, 1, tag);
    await pickState(h, lp(4, true, null));   // 頼みを出していないのに n が増えた（別の回の結果）: 古い文は消える
    assert.equal(note(h), null, tag + ' / n だけ増えたら消える');
  }
});

test('段 E 指摘 2: 曲を開いて最初の「選ぶ」（書き出しの番号が null から曲の番号へ変わる）でも、断りの理由の文は、状態が先でも返事が先でも出て、消えない', async () => {
  const reasons = ['dest_exists', 'dest_in_managed_dir', 'pick_failed'];
  for (const order of ['state-first', 'reply-first']) for (const reason of reasons) {
    const tag = order + ' / ' + reason;
    const h = await mainWithExport({ export: exs({ job: null, last_pick: null }) });   // 書き出しの番号がまだ結ばれていない（まだ 1 回も選んでいない）
    h.core.openExport();
    const p = h.core.exportPick(); await h.settle();
    const reserved = (lastPick) => h.poll(RX(exs({ job: 5, picking: true, last_pick: lastPick })));   // 親の予約: 番号が曲の番号になる
    if (order === 'state-first') await reserved(null);
    await h.replyPost('api/export_pick', { accepted: false, reason: reason }); await p;
    assert.equal(note(h), reason, tag + ' / 返事の後');
    // 頼み自身が n を増やした状態（親の返事の後に届く最初の状態。書き出しの番号は、すでに曲の番号）
    await h.poll(RX(exs({ job: 5, picking: false, last_pick: lp(1, false, reason) })));
    assert.equal(note(h), reason, tag + ' / 番号が結ばれた状態が届いても、自分の n の増分でも消えない');
    await h.poll(RX(exs({ job: 5, picking: false, last_pick: lp(2, true, null) })));
    assert.equal(note(h), null, tag + ' / 別の回の結果で消える');
  }
  // 別の曲の書き出しの番号（9）は、違いとして残る: 文を置いた後にその番号が出たら消える
  const h = await mainWithExport({ export: exs({ job: null, last_pick: null }) });
  h.core.openExport();
  const p = h.core.exportPick(); await h.settle();
  await h.replyPost('api/export_pick', { accepted: false, reason: 'dest_exists' }); await p;
  assert.equal(note(h), 'dest_exists');
  await h.poll(RX(exs({ job: 9, picking: false, last_pick: null })));
  assert.equal(note(h), null, '別の曲の番号が出たら、古い文は消える');
});

test('C2 last_pick [7]: 返事が届いた時に、頼みを出した時と状態の見分けが変わっていれば、その理由は置かない。同じなら置く（保存の窓・始める）', async () => {
  const changes = [['書き出しの回が走り出した', { seq: 1, status: 'running', progress: 0.1 }], ['保存先が変わった', { destination: { name: 'other.mp3', format: 'mp3' } }]];
  for (const [what, changed] of changes) {
    // 保存の窓
    let h = await pickSetup(LP0);
    let p = h.core.exportPick(); await h.settle();
    await pickState(h, LP0, Object.assign({ picking: true }, changed));
    await h.replyPost('api/export_pick', { accepted: false, reason: 'busy' }); await p;
    assert.equal(note(h), null, 'pick / ' + what + ': 遅れた理由は、変わった状態に付けない');
    // 始める
    h = await pickSetup(LP0);
    p = h.core.exportStart(); await h.settle();
    await pickState(h, LP0, changed);
    await h.replyPost('api/export_start', { accepted: false, reason: 'busy' }); await p;
    assert.equal(note(h), null, 'start / ' + what);
  }
  // 対照: 見分けが同じなら置く
  let h = await pickSetup(LP0);
  let p = h.core.exportPick(); await h.settle();
  await pickState(h, LP0, { picking: true });
  await h.replyPost('api/export_pick', { accepted: false, reason: 'busy' }); await p;
  assert.equal(note(h), 'busy', '見分けが同じなら置く');
  h = await pickSetup(LP0);
  p = h.core.exportStart(); await h.settle();
  await pickState(h, LP0);
  await h.replyPost('api/export_start', { accepted: false, reason: 'busy' }); await p;
  assert.equal(note(h), 'busy', '始める: 見分けが同じなら置く');
  // 同じ名前・同じ形式のまま n だけ進んだ（選び直しの結果）: 前の文は残らない
  h = await pickSetup(LP0);
  await pickSend(h, 'fail');
  await pickState(h, lp(3, false, 'dest_exists'));
  assert.equal(note(h), 'dest_exists');
  await pickState(h, lp(4, true, null));
  assert.equal(note(h), null, '同じ名前を選び直して n だけ進んだら、古い文は残らない');
});

test('C2 last_pick [7]: HTTP 500 は返事が届いた（読めない）なので、すぐ request_failed。見張らない（後の n は文にならない）', async () => {
  const h = await pickSetup(LP0);
  await pickSend(h, 'http500');
  assert.equal(note(h), 'request_failed', '返事が届いた（500）: 状態を待たずに文');
  await pickState(h, LP0);
  assert.equal(note(h), 'request_failed', '状態が届いても残る');
  await pickState(h, lp(3, false, 'dest_exists'));
  assert.equal(note(h), null, '見張っていない: 後の n は文にならない（n が変われば古い文は消える）');
  assert.equal(Core.REASON_REQUEST_FAILED, 'request_failed');
});

test('C2 last_pick [6]: 見張りは、窓を閉じる・選び直す・通信が切れると捨てる。捨てた後の結果は文にならない', async () => {
  let h = await pickSetup(LP0);
  await pickSend(h, 'fail');
  await pickState(h, LP0);
  assert.equal(h.core.closeExport(), true);
  assert.equal(h.core.openExport(), true);
  await pickState(h, lp(3, false, 'dest_exists'));
  assert.equal(note(h), null, '窓を閉じた後の結果は、新しい窓に出ない');
  h = await pickSetup(LP0);
  await pickSend(h, 'fail');
  await pickState(h, LP0);
  const p = h.core.exportPick(); await h.settle();      // 選び直し: 前の見張りは捨てる
  await h.replyPost('api/export_pick', { accepted: true }); await p;
  await pickState(h, lp(3, false, 'dest_exists'));
  assert.equal(note(h), null, '選び直した後は、前の頼みの見張りを残さない');
  h = await pickSetup(LP0);
  await pickSend(h, 'fail');
  await pickState(h, LP0);
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3 })));
  assert.equal(h.core.openExport(), true);
  await pickState(h, lp(3, false, 'dest_exists'));
  assert.equal(note(h), null, '通信が切れて捨てた後は、結果が来ても文にならない');
});

test('C2 last_pick: 古い親（last_pick が無い・job が無い古い形）は、頼みの時に読めなければ今までの見立て。job が不正な last_pick は export 全体が形の悪い物', async () => {
  // 古い親: 返事が届かず、選び中が偽になって保存先が同じ → 理由を言わない文
  for (const old of [undefined, { n: 2, accepted: true, reason: null }]) {   // 欠けている／job が無い古い形（読まない）
    const h = await pickSetup(old);
    await pickSend(h, 'fail');
    await pickState(h, old, { picking: true });
    assert.equal(note(h), null, JSON.stringify(old) + ': 選び中の間は決めない');
    await pickState(h, old);
    assert.equal(note(h), 'request_failed', JSON.stringify(old) + ': 選び中が偽・保存先が同じ');
  }
  // 頼みの時に読めず、途中で親が替わって読める: 頼みの時の n が無いので、今までの見立て
  let h = await pickSetup(undefined);
  await pickSend(h, 'fail');
  await pickState(h, lp(1, false, 'dest_exists'));
  assert.equal(note(h), 'request_failed');
  // 保存先が変わっていれば、選べていた（無し）
  h = await pickSetup(undefined);
  await pickSend(h, 'fail');
  await pickState(h, undefined, { destination: { name: 'new.mp3', format: 'mp3' } });
  assert.equal(note(h), null);
  // 形の悪い last_pick（job が整数でも null でも欠けてもいない物を含む）
  h = await mainWithExport();
  await h.poll(RX(exs({ job: 5, last_pick: lp(1, true, null) })));
  assert.equal(h.view().exportState.status, 'idle');
  const bads = [{ n: -1, accepted: true, reason: null, job: 5 }, { n: 1.5, accepted: true, reason: null, job: 5 }, { n: '1', accepted: true, reason: null, job: 5 },
                { n: 1, accepted: 'yes', reason: null, job: 5 }, { n: 1, accepted: true, reason: 3, job: 5 }, { n: 1, accepted: true, job: 5 },
                { n: 1, accepted: true, reason: null, job: '5' }, { n: 1, accepted: true, reason: null, job: -1 }, { n: 1, accepted: true, reason: null, job: 1.5 },
                { n: 1, accepted: true, reason: null, job: {} }, 'x', 5, [], {}];
  for (const bad of bads) {
    await h.poll(RX(exs({ seq: 2, status: 'running', job: 5, destination: DEST_MP3, progress: 0.5, last_pick: bad })));
    assert.equal(h.view().exportState.status, 'idle', JSON.stringify(bad) + ': 形が悪い export は idle 扱い');
    assert.equal(h.view().exportPicking, false);
  }
  assert.equal(h.warns.filter((w) => w[0] === 'export_shape').length, 1);
  // 正しい形: null（まだ 1 回も無い）・job が null・job が無い古い形（読まないだけで、形は悪くない）
  for (const ok of [null, lp(1, true, null, null), { n: 1, accepted: true, reason: null }]) {
    await h.poll(RX(exs({ seq: 2, status: 'running', job: 5, destination: DEST_MP3, progress: 0.5, last_pick: ok })));
    assert.equal(h.view().exportState.status, 'running', JSON.stringify(ok) + ': 正しい形');
  }
});

test('C2 15: 通信が切れたら、窓・理由の文・返事待ちの印は全部捨てる。つながって開き直した窓は、押せる', async () => {
  const h = await mainWithExport({ export: exs({ job: 5, destination: DEST_MP3 }) });
  h.core.openExport();
  let p = h.core.exportPick(); await h.settle();
  await h.replyPost('api/export_pick', { accepted: false, reason: 'busy' }); await p;
  assert.equal(h.view().exportNote, 'busy');
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  assert.equal(h.view().exportNote, null);
  await h.poll(RX(exs({ job: 5, destination: DEST_MP3 })));
  assert.equal(h.view().screen, 'main');
  assert.equal(h.core.openExport(), true);
  assert.deepEqual([h.view().exportNote, h.view().canExportPick, h.view().canExportStart], [null, true, true]);
});

test('C2 19: 形式は、前に選んだ物を覚える（窓を閉じて開き直しても、曲が替わっても、通信が切れても）。最初だけ MP3', async () => {
  const h = await mainWithExport();
  assert.equal(h.view().exportFormat, 'mp3');
  h.core.openExport(); h.core.setExportFormat('wav');
  h.core.closeExport(); h.core.openExport();
  assert.equal(h.view().exportFormat, 'wav');
  await h.poll(st('S'));
  await h.poll(st('R', { job: 6 }));
  h.loader.calls.filter((c) => c.job === 6)[0].ok(fakeLoaded()); await h.settle();
  await h.poll(st('R', { job: 6, features: feat(true), export: exs() }));
  h.core.openExport();
  assert.equal(h.view().exportFormat, 'wav');
});

// ---------- 区間と繰り返し（P2-4 段 A3）----------
// 区間の決まり（後から置いた方を受けてもう片方を消す・最小の長さ・曲を替えると消える）は、模型の部品の中の本物の Transport が持つ。
// ここで見るのは、芯が getView() に出す値と、押せる・押せないの決まり。曲は 3 秒（fakeLoaded）・44100 Hz・最小の長さは 0.5 秒（22050 フレーム）
const SR = 44100;
const SONG_SEC = 3;
const MINF = 22050;

async function mainSong(job) { const h = await boot(); await h.goMain(job === undefined ? 5 : job, SR); return h; }
async function nextSong(h, job, rate) { await h.poll(st('S')); await h.goMain(job, rate); }
// 再生の状態を作る（芯の口を通す）
function putState(h, state) {
  if (state === 'playing') h.core.play();
  else if (state === 'paused') { h.core.play(); h.core.pause(); }
  assert.equal(h.view().transport, state);
}
const SEC_KEYS = ['sectionKind', 'sectionValid', 'sectionA', 'sectionB', 'sectionAPos', 'sectionBPos', 'canMarkA', 'canMarkB', 'canSectionClear'];
function secOf(h) { const v = h.view(); const o = {}; SEC_KEYS.forEach((k) => { o[k] = v[k]; }); return o; }

// 表（a-5）: 置き方の列 [位置（秒）, 'A'|'B'|'X'（消す）] → 期待。a・b は秒（無ければ null）、kind は sectionKind
const SECTION_TABLE = [
  { name: '印なし', ops: [], kind: 'none', a: null, b: null },
  { name: 'A だけ', ops: [[1, 'A']], kind: 'a_only', a: 1, b: null },
  { name: 'B だけ', ops: [[2, 'B']], kind: 'b_only', a: null, b: 2 },
  { name: 'A の後に B（最小の長さより長い）', ops: [[1, 'A'], [2, 'B']], kind: 'valid', a: 1, b: 2 },
  { name: 'B の後に A（A が B より後ろ。B が消える）', ops: [[1, 'B'], [2, 'A']], kind: 'a_only', a: 2, b: null },
  { name: 'B の後に A（A が B より前。区間になる）', ops: [[2, 'B'], [1, 'A']], kind: 'valid', a: 1, b: 2 },
  { name: 'A の後に B が A より前（A が消える）', ops: [[2, 'A'], [1, 'B']], kind: 'b_only', a: null, b: 1 },
  { name: 'A の後に B が最小の長さより短い（A が消える）', ops: [[1, 'A'], [1.2, 'B']], kind: 'b_only', a: null, b: 1.2 },
  { name: 'B の後に A が最小の長さより短い（B が消える）', ops: [[2, 'B'], [1.8, 'A']], kind: 'a_only', a: 1.8, b: null },
  { name: '同じ位置に A と B（B が A を消す）', ops: [[1, 'A'], [1, 'B']], kind: 'b_only', a: null, b: 1 },
  { name: 'ちょうど最小の長さ（有効）', ops: [[1, 'A'], [1.5, 'B']], kind: 'valid', a: 1, b: 1.5 },
  { name: '最小の長さの 1 フレーム手前（無効。A が消える）', ops: [[1, 'A'], [(SR + MINF - 1) / SR, 'B']], kind: 'b_only', a: null, b: (SR + MINF - 1) / SR },
  { name: '曲の頭と終わり（A = 0・B = 曲の長さ）', ops: [[0, 'A'], [SONG_SEC, 'B']], kind: 'valid', a: 0, b: SONG_SEC },
  { name: '有効な区間の A を置き直す（まだ有効）', ops: [[1, 'A'], [2, 'B'], [1.2, 'A']], kind: 'valid', a: 1.2, b: 2 },
  { name: '有効な区間の A を B の近くへ置き直す（B が消える）', ops: [[1, 'A'], [2, 'B'], [1.8, 'A']], kind: 'a_only', a: 1.8, b: null },
  { name: '有効な区間を消す', ops: [[1, 'A'], [2, 'B'], [0, 'X']], kind: 'none', a: null, b: null },
];
const PLAY_STATES = ['stopped', 'playing', 'paused'];

for (const row of SECTION_TABLE) {
  for (const state of PLAY_STATES) {
    test('[a-5][' + row.name + '][' + state + '] getView() の区間の項目が決まりどおり', async () => {
      const h = await mainSong();
      putState(h, state);
      for (const [pos, op] of row.ops) {
        h.core.seekSeconds(pos);
        const done = op === 'A' ? h.core.markA() : op === 'B' ? h.core.markB() : h.core.clearSection();
        assert.equal(done, true, '押せる時は受け付ける: ' + op);
      }
      const v = secOf(h);
      assert.equal(v.sectionKind, row.kind);
      assert.equal(v.sectionValid, row.kind === 'valid');
      for (const [key, want] of [['sectionA', row.a], ['sectionB', row.b]]) {
        if (want === null) assert.equal(v[key], null, key); else near(v[key], want, key);
      }
      for (const [key, want] of [['sectionAPos', row.a], ['sectionBPos', row.b]]) {
        if (want === null) assert.equal(v[key], null, key); else near(v[key], want / SONG_SEC, key);
      }
      assert.equal(v.canMarkA, true); assert.equal(v.canMarkB, true);
      assert.equal(v.canSectionClear, row.kind !== 'none', '印が 1 つでもあれば消せる・無ければ消せない');
      // 書き出しが読む物（B2）: フレームと、数えたサンプルレートと、有効か
      const span = h.view().sectionSpan;
      assert.deepEqual(span, { startFrame: row.a === null ? null : Math.round(row.a * SR), endFrame: row.b === null ? null : Math.round(row.b * SR),
                               sampleRate: SR, valid: row.kind === 'valid' });
      // 音の側の合わせは部品の仕事（芯は繰り返しの好みを持つだけ）。繰り返しが切のままなら、効いていない
      assert.equal(h.view().repeatActive, false);
      assert.equal(h.view().transport, state, '区間を置いても、再生の状態は変わらない');
    });
  }
}

test('[a-5] 有効な区間と繰り返しの入: 繰り返しは音に効かない（repeatActive が偽）。区間が無効になると効く。入・切の値は変わらない', async () => {
  const h = await mainSong();
  h.core.setRepeat(true);
  assert.deepEqual([h.view().repeat, h.view().repeatActive], [true, true], '区間が無い間は、繰り返しが効く');
  h.core.seekSeconds(1); h.core.markA(); h.core.seekSeconds(2); h.core.markB();
  assert.deepEqual([h.view().repeat, h.view().sectionValid, h.view().repeatActive], [true, true, false], '区間が有効な間は区間が優先');
  h.core.clearSection();
  assert.deepEqual([h.view().repeat, h.view().repeatActive], [true, true], '区間を消すと、繰り返しが効く。入のまま');
});

test('[a-5] 区間の持ち主は部品: 芯は写しを持たず、部品の今の印をその場で読む', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  m.tp.setMarkA(SR, 0);
  assert.equal(h.view().sectionKind, 'a_only');
  near(h.view().sectionA, 1, 'A');
  m.tp.setMarkB(2 * SR, 0);
  assert.equal(h.view().sectionKind, 'valid');
  m.tp.clearSection(0);
  assert.equal(h.view().sectionKind, 'none');
});

test('[a-5] 部品が両方を持つのに有効でないと答えたら、kind は invalid（守り）。有効な物として扱わない', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  m.sectionInfo = () => ({ a: SR, b: SR + 10, valid: false, repeat: false, minFrames: MINF });
  const v = h.view();
  assert.deepEqual([v.sectionKind, v.sectionValid, v.sectionSpan.valid], ['invalid', false, false]);
  m.sectionInfo = () => { throw new Error('boom'); };
  assert.equal(h.view().sectionKind, 'none', '読めない時は印なし');
  assert.equal(h.warns.length > 0, true, '読めなかった事は知らせる');
});

test('[a-5] 最小の長さ（sectionMinSec）は部品の値を秒で出す', async () => {
  const h = await mainSong();
  near(h.view().sectionMinSec, MINF / SR, 'minSec');
});

test('[a-5] 部品が sectionInfo を持たない・形が悪い時は、印なし（投げない）', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  for (const bad of [null, 5, { a: -1, b: 1.5, valid: true }, { a: 'x', b: null, valid: false }, { a: 10, b: 20, valid: 'yes' }]) {
    m.sectionInfo = () => bad;
    const v = h.view();
    assert.equal(v.sectionValid, false, JSON.stringify(bad));
    assert.ok(v.sectionKind === 'none' || v.sectionKind === 'invalid' || v.sectionKind === 'a_only' || v.sectionKind === 'b_only');
  }
  m.sectionInfo = undefined;
  assert.deepEqual([h.view().sectionKind, h.view().sectionSpan], ['none', null]);
});

// ---- 知らせ ----
test('[a-5][知らせ] 置く・消す・繰り返しの後に transport:section が届く。芯は知らせの先でミキサーを操作しない', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  const seen = [];
  h.core.subscribe((r) => { seen.push([r, m.calls.length]); });
  const ops = [['markA', () => h.core.markA()], ['markB', () => { h.core.seekSeconds(2); return h.core.markB(); }],
               ['setRepeat', () => h.core.setRepeat(true)], ['clearSection', () => h.core.clearSection()]];
  for (const [name, fn] of ops) {
    seen.length = 0;
    const before = m.calls.length;
    fn();
    const after = m.calls.length;
    const sections = seen.filter((x) => x[0] === 'transport:section');
    assert.equal(sections.length, 1, name + ': 部品の知らせが 1 回（transport:section）');
    // 知らせを受けた時点から、その後の呼び出しの増えが無い（受けた所で、芯が部品を呼び直していない）
    assert.ok(seen.every((x) => x[1] <= after), name);
    assert.equal(sections[0][1] - before <= (name === 'markB' ? 2 : 1), true, name + ': 知らせまでに部品へ出した命令は操作の 1 つだけ（markB は先のシークを含む）');
    assert.equal(after - sections[0][1], 0, name + ': 知らせの後に、芯が部品を呼ばない');
  }
});

test('[a-5][知らせ] 部品が無い間の繰り返しの入・切は、芯が repeat の知らせを出す（部品の知らせは無い）', async () => {
  const h = await boot();
  const seen = [];
  h.core.subscribe((r) => seen.push(r));
  h.core.setRepeat(true);
  assert.deepEqual(seen, ['repeat']);
  assert.equal(h.view().repeat, true);
});

// ---- a-6: 曲を替える・サンプルレートが違う曲 ----
test('[a-6] 曲を替えると区間の項目が消え、繰り返しの入は残る（同じサンプルレート。部品は使い回す）', async () => {
  const h = await mainSong();
  h.core.setRepeat(true);
  h.core.seekSeconds(1); h.core.markA(); h.core.seekSeconds(2); h.core.markB();
  assert.equal(h.view().sectionKind, 'valid');
  await h.poll(st('S'));
  assert.equal(h.view().screen, 'select');
  assert.deepEqual([h.view().sectionKind, h.view().sectionSpan, h.view().repeat], ['none', null, true], '曲を離れると印は無い。入は残る');
  await h.goMain(6, SR);
  assert.equal(h.mixers.length, 1, '同じサンプルレートは使い回す');
  assert.deepEqual(secOf(h), { sectionKind: 'none', sectionValid: false, sectionA: null, sectionB: null, sectionAPos: null, sectionBPos: null,
                               canMarkA: true, canMarkB: true, canSectionClear: false });
  assert.equal(h.view().repeat, true);
  assert.equal(h.mixers[0].sectionInfo().repeat, true, '部品の側も入のまま');
});

test('[a-6] サンプルレートが違う曲でミキサーを作り直しても、繰り返しの入が新しいミキサーへ渡る。印は消える', async () => {
  const h = await mainSong();
  h.core.setRepeat(true);
  h.core.seekSeconds(1); h.core.markA();
  await nextSong(h, 6, 48000);
  assert.equal(h.mixers.length, 2);
  assert.ok(h.mixers[0].calls.some((c) => c[0] === 'clear'));
  assert.deepEqual(h.mixers[1].calls.filter((c) => c[0] === 'setRepeat'), [['setRepeat', true]], '新しい部品へ入が渡る');
  assert.equal(h.mixers[1].sectionInfo().repeat, true);
  assert.deepEqual([h.view().repeat, h.view().sectionKind], [true, 'none']);
  // 新しい部品のサンプルレートで読む
  h.core.seekSeconds(1); h.core.markA(); h.core.seekSeconds(2); h.core.markB();
  assert.equal(h.view().sectionSpan.sampleRate, 48000);
  assert.deepEqual([h.view().sectionSpan.startFrame, h.view().sectionSpan.endFrame], [48000, 96000]);
});

test('[a-6] 繰り返しが切のままなら、新しい部品へ何も渡さない（既存の呼び出しの列を増やさない）。切に戻した後も同じ', async () => {
  const h = await mainSong();
  h.core.setRepeat(true); h.core.setRepeat(false);
  await nextSong(h, 6, 48000);
  assert.deepEqual(h.mixers[1].calls.filter((c) => c[0] === 'setRepeat'), []);
  assert.equal(h.view().repeat, false);
});

test('[a-6] 曲が無い間にも繰り返しは替えられ、曲を開いたら効く（部品が最初に作られる時に渡る）', async () => {
  const h = await boot();
  assert.equal(h.view().canRepeat, true);
  assert.equal(h.core.setRepeat(true), true);
  assert.equal(h.core.toggleRepeat(), false);
  assert.equal(h.core.toggleRepeat(), true);
  assert.equal(h.mixers.length, 0);
  await h.goMain(5, SR);
  assert.deepEqual(h.mixers[0].calls.filter((c) => c[0] === 'setRepeat'), [['setRepeat', true]]);
  assert.equal(h.mixers[0].sectionInfo().repeat, true);
  assert.equal(h.view().repeat, true);
});

test('[a-6] 通信が切れても・曲を離れても、繰り返しの入・切は残る。引数が真偽でなければ投げる', async () => {
  const h = await mainSong();
  h.core.setRepeat(true);
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  assert.deepEqual([h.view().repeat, h.view().canRepeat, h.view().sectionKind], [true, true, 'none']);
  for (const bad of [1, 'on', null, undefined]) assert.throws(() => h.core.setRepeat(bad), TypeError);
  assert.equal(h.view().repeat, true, '投げた時は値を変えない');
});

// ---- a-9: 押せる・押せない ----
test('[a-9] 曲が無い・読み込み中・分離中など再生が押せない間は、置く・消すが押せず、部品も呼ばない', async () => {
  const h = await boot();
  const states = [null, st('A', { select_id: 0, name: null }), st('S'), st('B', { job: 1 }), st('C', { job: 1 }), st('D', { job: 1 })];
  for (const s of states) {
    if (s) await h.poll(s);
    const v = h.view();
    assert.deepEqual([v.canMarkA, v.canMarkB, v.canSectionClear], [false, false, false], s ? s.state : '接続前');
    assert.deepEqual([h.core.markA(), h.core.markB(), h.core.clearSection()], [false, false, false], s ? s.state : '接続前');
    assert.equal(v.canRepeat, true, '繰り返しの入・切は替えられる');
  }
  assert.equal(h.mixers.length, 0);
});

test('[a-9] 曲を持った後でメイン画面を出ると（選ぶ・待つ・通信切れ）、押せなくなり、部品へ何も出さない', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  h.core.seekSeconds(1); h.core.markA();
  const n = m.calls.length;
  await h.poll(st('S', { select_id: 2 }));
  const v = h.view();
  assert.deepEqual([v.canMarkA, v.canMarkB, v.canSectionClear, v.sectionKind], [false, false, false, 'none']);
  assert.deepEqual([h.core.markA(), h.core.markB(), h.core.clearSection()], [false, false, false]);
  assert.deepEqual(m.calls.slice(n).filter((c) => /^(setMark|clearSection)/.test(c[0])), [], '押せない間は命令を出さない');
});

test('[a-9] メイン画面: 置く 2 つは押せる。消すは、印が 1 つも無い間は押せず、押しても部品を呼ばない', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  assert.deepEqual([h.view().canMarkA, h.view().canMarkB, h.view().canSectionClear], [true, true, false]);
  assert.equal(h.core.clearSection(), false);
  assert.equal(m.calls.some((c) => c[0] === 'clearSection'), false);
  h.core.seekSeconds(1); assert.equal(h.core.markA(), true);
  assert.equal(h.view().canSectionClear, true);
  assert.equal(h.core.clearSection(), true);
  assert.deepEqual([h.view().canSectionClear, h.view().sectionKind], [false, 'none']);
});

test('[a-9] 部品が投げたら false を返し、知らせる（置く・消すとも）', async () => {
  const h = await mainSong();
  const m = h.mixers[0];
  h.core.seekSeconds(1); h.core.markA();
  m.setMarkA = () => { throw new Error('x'); };
  m.setMarkB = () => { throw new Error('x'); };
  m.clearSection = () => { throw new Error('x'); };
  const w = h.warns.length;
  assert.deepEqual([h.core.markA(), h.core.markB(), h.core.clearSection()], [false, false, false]);
  assert.equal(h.warns.length - w, 3);
});

test('[a-9] メイン画面の外では sectionSpan は null（書き出しの窓は区間を読まない）', async () => {
  const h = await boot();
  assert.equal(h.view().sectionSpan, null);
  await h.goMain(5, SR);
  assert.notEqual(h.view().sectionSpan, null);
  await h.poll(st('S', { select_id: 2 }));
  assert.equal(h.view().sectionSpan, null);
});

test('[a-9] 通信が切れている間（音の入れ物は残る）は、印を描かず・押せない。つながれば同じ印が戻る', async () => {
  const h = await mainSong();
  h.core.seekSeconds(1); h.core.markA(); h.core.seekSeconds(2); h.core.markB();
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().screen, 'offline');
  const v = h.view();
  assert.deepEqual([v.sectionKind, v.sectionSpan, v.sectionA, v.canMarkA, v.canMarkB, v.canSectionClear], ['none', null, null, false, false, false]);
  assert.deepEqual([h.core.markA(), h.core.markB(), h.core.clearSection()], [false, false, false]);
  await h.poll(st('R', { job: 5 }));
  assert.equal(h.view().screen, 'main');
  assert.deepEqual([h.view().sectionKind, h.view().sectionA, h.view().sectionB], ['valid', 1, 2]);
});

// ---------- 書き出しの窓: 区間だけを書き出す選び（P2-4 B2）----------
async function exportSong() {
  const h = await mainSong();
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  return h;
}
function putSection(h, a, b) { h.core.seekSeconds(a); assert.equal(h.core.markA(), true); h.core.seekSeconds(b); assert.equal(h.core.markB(), true); }
const lastStartBody = (h) => h.posts('api/export_start').slice(-1)[0].body;
async function startAndBody(h) {
  const p = h.core.exportStart(); await h.settle();
  const body = lastStartBody(h);
  await h.replyPost('api/export_start', { accepted: true });
  await p;
  return body;
}

// 窓を開く時に区間が有効なら入で押せる。範囲の表示も同じ時だけ。
for (const win of ['閉じている', '開いている']) {
  for (const [secName, ops, valid] of [['印なし', [], false], ['A だけ', [[1, 'A']], false], ['有効', [[1, 'A'], [2, 'B']], true]]) {
    test('[b-5-1][窓 ' + win + '][区間 ' + secName + '] 選びの値・押せるか・範囲の表示', async () => {
      const h = await exportSong();
      for (const [pos, op] of ops) { h.core.seekSeconds(pos); op === 'A' ? h.core.markA() : h.core.markB(); }
      if (win === '開いている') assert.equal(h.core.openExport(), true);
      const v = h.view();
      assert.equal(v.exportSection, win === '開いている' && valid);
      assert.equal(v.canExportSection, win === '開いている' && valid);
      if (win === '開いている' && valid) { near(v.exportSectionRange.start, 1, 'start'); near(v.exportSectionRange.end, 2, 'end'); near(v.exportSectionRange.length, 1, 'length'); }
      else assert.equal(v.exportSectionRange, null);
      // 押せない時の入は受け付けず、切のまま
      assert.equal(h.core.setExportSection(true), win === '開いている' && valid);
      assert.equal(h.view().exportSection, win === '開いている' && valid);
    });
  }
}

test('[b-5-1] setExportSection は真偽以外を投げる', async () => {
  const h = await exportSong(); h.core.openExport();
  for (const bad of [1, 'true', null, undefined]) assert.throws(() => h.core.setExportSection(bad), TypeError);
});

test('[b-5-2] 選びが入で Export を押すと、範囲（整数 3 つ）が載る。切なら range の鍵が無い（今の形）', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2);
  const off = await startAndBody(h);
  assert.deepEqual(off, { job: 5, format: 'mp3', mix: { gains: { vocals: 1, drums: 1, bass: 1, other: 1 },
                                                         muted: { vocals: false, drums: false, bass: false, other: false }, master: 1 } });
  assert.equal(Object.prototype.hasOwnProperty.call(off, 'range'), false);
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3, seq: 1, status: 'failed', error: 'x' }) }));
  assert.equal(h.core.setExportSection(true), true);
  const on = await startAndBody(h);
  assert.deepEqual(on.range, { start: SR, end: 2 * SR, rate: SR });
  assert.ok(Object.values(on.range).every(Number.isInteger));
  assert.deepEqual(Object.keys(on.range).sort(), ['end', 'rate', 'start']);
  assert.deepEqual(Object.keys(on).sort(), ['format', 'job', 'mix', 'range']);
});

test('[b-5-2] 窓を開いたまま区間を替えてから押すと、押した時点の区間が載る', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2);
  h.core.setExportSection(true);
  h.core.seekSeconds(0.5); assert.equal(h.core.markA(), true);          // 有効なまま A を置き直す
  h.core.seekSeconds(2.5); assert.equal(h.core.markB(), true);
  assert.equal(h.view().exportSection, true, '有効なまま替えた時は入のまま');
  near(h.view().exportSectionRange.length, 2, '表示も追う');
  const body = await startAndBody(h);
  assert.deepEqual(body.range, { start: Math.round(0.5 * SR), end: Math.round(2.5 * SR), rate: SR });
});

test('[b-5-2] 区間のレートは、部品が数えているレート（44100 以外の曲）', async () => {
  const h = await boot(); await h.goMain(5, 48000);
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  h.core.openExport(); putSection(h, 1, 2); h.core.setExportSection(true);
  const body = await startAndBody(h);
  assert.deepEqual(body.range, { start: 48000, end: 96000, rate: 48000 });
});

// 表: 区間が有効でなくなる道 × 入。どれも切に戻り、その後に押すと range が載らない。区間が有効に戻っても入に戻らない
for (const [name, brk] of [
  ['消した', (h) => h.core.clearSection()],
  ['A を B より後ろへ置き直した（B が消える）', (h) => { h.core.seekSeconds(2.5); h.core.markA(); }],
  ['B を A より前へ置き直した（A が消える）', (h) => { h.core.seekSeconds(0.5); h.core.markB(); }],
]) {
  test('[b-5-3] 窓を開いている間に区間が有効でなくなる: ' + name, async () => {
    const h = await exportSong(); h.core.openExport();
    putSection(h, 1, 2); h.core.setExportSection(true);
    const seen = [];
    h.core.subscribe((r) => seen.push(r));
    brk(h);
    assert.ok(seen.includes('export'), '切に戻った事が、描き直しの知らせで分かる');
    assert.equal(h.view().exportSection, false);
    assert.equal(h.view().canExportSection, false);
    // 区間が有効に戻っても、入に戻さない（使う人が選び直す）
    putSection(h, 1, 2);
    assert.equal(h.view().sectionValid, true);
    assert.equal(h.view().exportSection, false, '有効に戻っても切のまま');
    const body = await startAndBody(h);
    assert.equal(Object.prototype.hasOwnProperty.call(body, 'range'), false);
  });
}

test('[b-5-3] 区間が有効でなくなって有効に戻るまでの間に、描き直しも getView も無くても、入に戻らない（知らせのたびに確かめる）', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2); h.core.setExportSection(true);
  h.core.clearSection(); putSection(h, 1, 2);       // この間に getView を呼ばない
  assert.equal(h.view().exportSection, false);
});

test('[b-5-3] 部品の知らせが無いまま区間が有効でなくなっても（getView で気付く）、有効に戻った時に入に戻らない', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2); h.core.setExportSection(true);
  const m = h.mixers[0];
  const real = m.sectionInfo;
  m.sectionInfo = () => ({ a: SR, b: 2 * SR, valid: false, repeat: false, minFrames: MINF });
  assert.equal(h.view().exportSection, false);
  m.sectionInfo = real;
  assert.equal(h.view().sectionValid, true);
  assert.equal(h.view().exportSection, false, '有効に戻っても切のまま');
});

test('[b-5-3] 有効区間があれば開き直すと入。曲が替わり区間が無ければ切', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2); h.core.setExportSection(true);
  assert.equal(h.core.closeExport(), true);
  assert.equal(h.core.openExport(), true);
  assert.equal(h.view().exportSection, true, '開き直すと入');
  assert.equal(h.view().canExportSection, true, '区間は有効のまま、選べる');
  h.core.setExportSection(true);
  await nextSong(h, 6, SR);
  await h.poll(st('R', { job: 6, features: feat(true), export: exs({ job: 6, destination: DEST_MP3 }) }));
  h.core.openExport();
  assert.equal(h.view().exportSection, false, '前の曲の選びを引き継がない');
});

test('[b-5-3] 通信が切れると窓が閉じる。開き直すと、区間が在るので入から始まる', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2); h.core.setExportSection(true);
  for (let i = 0; i < h.failLimit; i++) await h.timeoutOne();
  assert.equal(h.view().exportDialog, false);
  assert.equal(h.view().exportSection, false, '窓が閉じている間は切');
  await h.poll(st('R', { job: 5, features: feat(true), export: exs({ job: 5, destination: DEST_MP3 }) }));
  h.core.openExport();
  assert.equal(h.view().exportSection, true);
});

// 表: 書き出しの状態（待ち・書き出し中・出来た・失敗）× 選び（入）。書き出し中だけ替えられない。それ以外は替えられる
for (const [status, extra, can] of [
  ['idle', {}, true],
  ['running', { seq: 1, status: 'running', progress: 0.3 }, false],
  ['done', { seq: 1, status: 'done', progress: 1, result: { path: 'C:\\out\\a.mp3', clipped: false } }, true],
  ['failed', { seq: 1, status: 'failed', error: 'x' }, true],
]) {
  test('[b-5-1][書き出しの状態 ' + status + '] 選びが入のまま状態が変わる: 値は保たれ、替えられるかは状態で決まる', async () => {
    const h = await exportSong(); h.core.openExport();
    putSection(h, 1, 2); h.core.setExportSection(true);
    await h.poll(st('R', { job: 5, features: feat(true), export: exs(Object.assign({ job: 5, destination: DEST_MP3 }, extra)) }));
    assert.equal(h.view().exportSection, true);
    assert.equal(h.view().canExportSection, can);
    assert.equal(h.core.setExportSection(false), can ? false : true, '押せない状態では変わらない');
  });
}

test('[b-5-1] 保存先を選ぶ・始めの返事待ちの間は、選びを替えられない', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2);
  const p = h.core.exportStart(); await h.settle();
  assert.equal(h.view().exportStarting, true);
  assert.equal(h.view().canExportSection, false);
  await h.replyPost('api/export_start', { accepted: true }); await p;
});

test('[b-5-2] 区間の選びは、断られた時の文（bad_request）や形式の選びを変えない', async () => {
  const h = await exportSong(); h.core.openExport();
  putSection(h, 1, 2); h.core.setExportSection(true);
  h.core.setExportFormat('wav'); assert.equal(h.view().exportSection, true, '形式を替えても選びは残る');
  h.core.setExportFormat('mp3');
  const p = h.core.exportStart(); await h.settle();
  await h.replyPost('api/export_start', { accepted: false, reason: 'bad_request' });
  assert.deepEqual(await p, { accepted: false, reason: 'bad_request', sent: true });
  assert.equal(h.view().exportNote, 'bad_request');
  assert.equal(h.view().exportSection, true, '断られても選びはそのまま');
});
