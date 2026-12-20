// app/web/ui.js と index.html の窓なしの試験（M3-B3b）。芯は本物、配信口・音の部品・時計は模型。
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Ui, HTML, CATALOG, WEB, parseHtml, bootUi, bootUiProduct, cs, FakeRaf } = require('./ui_support.cjs');

const PARTS = ['vocals', 'drums', 'bass', 'other'];
const SECTIONS = ['screen-connecting', 'screen-select', 'screen-wait', 'screen-main', 'screen-message'];
const prog = (o) => Object.assign({ bar: 0.62, text: '4 パートに分離中', elapsed_text: '経過 1 分 0 秒', remaining_text: '残り 約 1 分 40 秒', elapsed_sec: 60, remaining_sec: 100 }, o || {});

test('U1 index.html は 4 本の部品を loader → mixer → ui_core → ui の順で読む', () => {
  const srcs = Array.from(HTML.matchAll(/<script\s+src="([^"]+)"/g)).map((m) => m[1]);
  assert.deepEqual(srcs, ['loader.js', 'mixer.js', 'ui_core.js', 'ui.js']);
  for (const s of srcs) assert.ok(fs.existsSync(path.join(WEB, s)), s + ' が無い');
  assert.ok(/<link\s+rel="stylesheet"\s+href="style\.css"/.test(HTML));
});

test('U2 ui.js が見る id は全部 index.html にある（無い id があれば作る時に落ちる）／id は重ならない', () => {
  const ids = Array.from(HTML.matchAll(/\sid="([^"]+)"/g)).map((m) => m[1]);
  assert.equal(new Set(ids).size, ids.length, 'id が重なっている');
  const wanted = new Set(SECTIONS);
  Object.values(Ui.IDS).forEach((i) => wanted.add(i));
  PARTS.forEach((p) => { wanted.add(Ui.gainId(p)); wanted.add(Ui.gainLabelId(p)); wanted.add(Ui.muteId(p)); });
  wanted.forEach((i) => assert.ok(ids.includes(i), 'index.html に ' + i + ' が無い'));
  assert.deepEqual(Array.from(new Set(Object.values(Ui.SECTION_OF))).sort(), SECTIONS.slice().sort());
});

test('M7-icon 起動画面: 元の index.html の模型で hidden が付いておらず、状態の返事で隠れ、通信できません・致命の文を隠さない', async () => {
  // ui.js が触る前の index.html を読んだ模型: 起動画面に hidden が付いておらず、ほかの画面には付いている
  // （見るのは模型の hidden と、状態に応じた切り替えだけ。実際の窓で最初に描かれる絵は、どの自動の試験も見ない）
  const raw = parseHtml(HTML);
  assert.equal(raw['screen-connecting'].hidden, false, '起動画面が最初から隠れている（窓が出ても何も見えない）');
  SECTIONS.filter((s) => s !== 'screen-connecting').forEach((s) => assert.equal(raw[s].hidden, true, s));
  assert.ok(/id="splash-icon"/.test(HTML) && /src="splash\.png"/.test(HTML), 'アイコンの絵が無い');
  assert.ok(fs.existsSync(path.join(WEB, 'splash.png')), 'splash.png が無い');
  const cap = /<p id="connecting-text"[^>]*>([^<]*)<\/p>/.exec(HTML);
  assert.ok(cap && /^Starting StemPlayer/.test(cap[1]), '絵の下の英語の 1 行が無い');

  const h = await bootUi();                       // 状態の返事が来る前: 起動画面だけが見える
  assert.deepEqual(h.visible(), ['screen-connecting']);
  await h.poll(cs.st('A', { select_id: 0, name: null }));
  assert.deepEqual(h.visible(), ['screen-select'], '選ぶ画面が操作できる状態になっても起動画面が残っている');
  assert.equal(h.els['screen-connecting'].hidden, true);
  assert.equal(h.els['btn-pick'].disabled, false);
  h.ui.destroy(); h.core.dispose();

  const g = await bootUi();                       // 致命: 起動画面ではなく、原因の文が見える
  await g.poll(cs.st('G'));
  assert.equal(g.els['screen-connecting'].hidden, true);
  assert.equal(g.els['screen-message'].hidden, false);
  assert.equal(g.els['message-text'].textContent, cs.JA.fatal);
  g.ui.destroy(); g.core.dispose();

  const o = await bootUi();                       // 通信できません: 返事が来ないまま数回の時間切れ → 起動画面は隠れ、文が見える
  for (let i = 0; i < o.failLimit; i++) await o.timeoutOne();
  assert.equal(o.els['screen-connecting'].hidden, true, '通信できません、が起動画面に隠れている');
  assert.equal(o.els['screen-message'].hidden, false);
  assert.equal(o.els['message-text'].textContent, cs.JA.offline);
  o.ui.destroy(); o.core.dispose();
});

test('M7-icon r2 起動画面の「始められません」の文: 起動画面の中にあり、JavaScript に頼らず、起動画面が隠れると見えない', async () => {
  const STUCK = '画面を始められません。窓を閉じて、もう一度起こしてください。';
  const sec = /<section id="screen-connecting"[^>]*>([\s\S]*?)<\/section>/.exec(HTML);
  assert.ok(sec, '起動画面の部分が無い');
  const p = /<p id="splash-stuck"([^>]*)>([^<]*)<\/p>/.exec(sec[1]);
  assert.ok(p, '起動画面の部分の中に、始められません、の文が無い（外にあると、起動画面が隠れても残る）');
  assert.equal(p[2], STUCK);
  assert.ok(!/\bhidden\b/.test(p[1]), 'hidden 属性ではなく CSS の遅れで出す（JavaScript が動かなくても出るため）');
  assert.ok(!Object.values(Ui.IDS).includes('splash-stuck'), 'ui.js はこの文に触らない');
  const css = fs.readFileSync(path.join(WEB, 'style.css'), 'utf8');
  assert.ok(/\.splash-stuck\s*\{[^}]*visibility:\s*hidden[^}]*animation:\s*splash-stuck-show/.test(css), '最初は見えず、CSS の animation で出す');

  // 画面を開かない DOM: 起動画面が見えている間だけ、文が属する部分が見える。選ぶ画面・通信できません・致命に替わると、部分ごと隠れる
  const h = await bootUi();
  assert.deepEqual(h.visible(), ['screen-connecting']);
  await h.poll(cs.st('A', { select_id: 0, name: null }));
  assert.equal(h.els['screen-connecting'].hidden, true, '選ぶ画面になったのに、起動画面（と中の文）が残っている');
  h.ui.destroy(); h.core.dispose();
  const o = await bootUi();
  for (let i = 0; i < o.failLimit; i++) await o.timeoutOne();
  assert.equal(o.els['screen-connecting'].hidden, true, '通信できません、のときに起動画面（と中の文）が残っている');
  o.ui.destroy(); o.core.dispose();
});

test('U3 baseFromPathname: 入口の道筋から芯へ渡す base を作る', () => {
  assert.equal(Ui.baseFromPathname('/abc123/app/index.html'), '/abc123/');
  assert.equal(Ui.baseFromPathname('/abc123/app/'), '/abc123/');
  assert.throws(() => Ui.baseFromPathname('/index.html'));
  assert.equal(Ui.formatTime(72.9), '1:12');
  assert.equal(Ui.formatTime(0), '0:00');
  assert.equal(Ui.formatTime(NaN), '0:00');
  assert.equal(Ui.formatTime(219), '3:39');
});

test('U4 screen ごとに出る部分が 1 つに決まる（接続前・選ぶ・待つ 3 種・メイン・致命・通信できません）', async () => {
  const h = await bootUi();
  assert.deepEqual(h.visible(), ['screen-connecting']);
  await h.poll(cs.st('A', { select_id: 0, name: null }));
  assert.deepEqual(h.visible(), ['screen-select']);
  await h.poll(cs.st('S'));
  assert.deepEqual(h.visible(), ['screen-select']);
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  assert.deepEqual(h.visible(), ['screen-wait']);
  await h.poll(cs.st('C', { job: 1, progress: prog() }));
  assert.deepEqual(h.visible(), ['screen-wait']);
  await h.poll(cs.st('D', { job: 2, progress: prog({ bar: null, text: '読み込んでいます' }) }));
  assert.deepEqual(h.visible(), ['screen-wait']);
  h.ui.destroy(); h.core.dispose();

  const m = await bootUi();
  await m.poll(cs.st('B', { job: 1, progress: prog() }));
  await m.goMain(1);
  assert.deepEqual(m.visible(), ['screen-main']);
  m.ui.destroy(); m.core.dispose();

  const g = await bootUi();
  await g.poll(cs.st('G'));
  assert.deepEqual(g.visible(), ['screen-message']);
  assert.equal(g.els['message-text'].textContent, cs.JA.fatal);
  g.ui.destroy(); g.core.dispose();

  const o = await bootUi();
  for (let i = 0; i < o.failLimit; i++) await o.timeoutOne();
  assert.deepEqual(o.visible(), ['screen-message']);
  assert.equal(o.els['message-text'].textContent, cs.JA.offline);
  o.ui.destroy(); o.core.dispose();
});

test('U5 待ち画面: 進み具合は親の返事のまま出し、None の項目は出さず、中止は B のときだけ押せる', async () => {
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, name: 'song', progress: prog() }));
  const e = h.els;
  assert.equal(e['wait-title'].textContent, 'song');
  assert.equal(e['wait-text'].textContent, '4 パートに分離中');
  assert.equal(e['wait-percent'].textContent, '62%');
  assert.equal(e['wait-percent'].hidden, false);
  assert.equal(e['wait-bar-fill'].style.width, '62%');
  assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'false');
  assert.equal(e['wait-elapsed'].textContent, '経過 1 分 0 秒');
  assert.equal(e['wait-remaining'].textContent, '残り 約 1 分 40 秒');
  assert.equal(e['btn-cancel'].disabled, false);
  assert.equal(e['btn-cancel'].hidden, false);

  await h.poll(cs.st('B', { job: 1, progress: prog({ bar: null, remaining_text: null, elapsed_text: null }) }));
  assert.equal(e['wait-percent'].hidden, true);
  assert.equal(e['wait-remaining'].hidden, true);
  assert.equal(e['wait-elapsed'].hidden, true);
  assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'true');

  await h.poll(cs.st('C', { job: 1, progress: prog() }));
  assert.equal(e['wait-text'].textContent, cs.JA.cancelling);
  assert.equal(e['btn-cancel'].hidden, true);
  assert.equal(e['btn-cancel'].disabled, true);

  await h.poll(cs.st('D', { job: 2, progress: null }));
  assert.equal(e['wait-text'].textContent, cs.JA.loading);
  h.ui.destroy(); h.core.dispose();
});

test('U6 選ぶ画面: 原因文は芯が返した文をそのまま出す。ボタンの有効・無効は芯の can* のまま', async () => {
  const h = await bootUi();
  await h.poll(cs.st('A', { select_id: 0, name: null, error: '音を読み取れませんでした（テスト文）' }));
  const e = h.els;
  assert.equal(e['select-error'].hidden, false);
  assert.equal(e['select-error'].textContent, '音を読み取れませんでした（テスト文）');
  assert.equal(e['btn-pick'].disabled, false);
  assert.equal(e['btn-start'].hidden, true);
  assert.equal(e['btn-start'].disabled, true);
  assert.equal(e['select-name'].hidden, true);
  await h.poll(cs.st('S', { name: 'song' }));
  assert.equal(e['select-error'].hidden, true);
  assert.equal(e['select-name'].textContent, 'song');
  assert.equal(e['btn-start'].hidden, false);
  assert.equal(e['btn-start'].disabled, false);
  h.ui.destroy(); h.core.dispose();
});

test('U7 ボタンは芯の正しい入口を呼ぶ（選ぶ・分離・中止）。無効のボタンは何も送らない', async () => {
  const h = await bootUi();
  const e = h.els;
  assert.equal(e['btn-pick'].click(), false);            // 接続前: 押せない
  assert.equal(e['btn-start'].click(), false);
  assert.equal(h.net.all('api/pick').length + h.net.all('api/start').length + h.net.all('api/cancel').length, 0);
  await h.poll(cs.st('A', { select_id: 0, name: null }));
  assert.equal(e['btn-start'].click(), false);           // A では分離は押せない
  assert.equal(h.posts('api/start').length, 0);
  assert.equal(e['btn-pick'].click(), true); await h.settle();
  assert.equal(h.posts('api/pick').length, 1);
  await h.replyPost('api/pick');
  await h.poll(cs.st('S', { select_id: 7 }));
  assert.equal(e['btn-start'].click(), true); await h.settle();
  assert.deepEqual(h.posts('api/start').map((r) => r.body), [{ select_id: 7 }]);
  await h.replyPost('api/start');
  await h.poll(cs.st('B', { job: 3, progress: prog() }));
  assert.equal(e['btn-cancel'].click(), true); await h.settle();
  assert.deepEqual(h.posts('api/cancel').map((r) => r.body), [{ job: 3 }]);
  await h.replyPost('api/cancel');
  await h.poll(cs.st('C', { job: 3, progress: prog() }));
  assert.equal(e['btn-cancel'].click(), false);          // 中止中は押せない
  assert.equal(h.posts('api/cancel').length, 1);
  h.ui.destroy(); h.core.dispose();
});

test('U8 メイン画面: 再生・一時停止・シーク・音量が部品へ届き、位置は毎フレーム芯から引く', async () => {
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  const e = h.els; const mx = h.mixers[0];
  assert.equal(e['btn-play'].disabled, false);
  assert.equal(e['btn-play'].getAttribute('data-playing'), 'false');
  assert.equal(e['time-dur'].textContent, '0:03');       // fakeLoaded は 3 秒
  assert.equal(h.raf.pending, 1, 'フレームの予約が 1 つ');

  assert.equal(e['btn-play'].click(), true);
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'play'), [['play']]);
  assert.equal(e['btn-play'].getAttribute('data-playing'), 'true');
  assert.equal(e['btn-play'].click(), true);
  assert.equal(mx.calls.filter((c) => c[0] === 'pause').length, 1);
  assert.equal(e['btn-play'].getAttribute('data-playing'), 'false');

  // 位置: 部品が進めた値を、次のフレームで表示する
  mx.pos = 2; h.raf.frame();
  assert.equal(e['time-pos'].textContent, '0:02');
  assert.equal(Number(e.seek.value), 2);
  assert.equal(h.raf.pending, 1);

  // シーク: 掴んでいる間はフレームで上書きしない。離したら芯の seekSeconds
  e.seek.value = '1'; e.seek.fire('input');
  mx.pos = 2.5; h.raf.frame();
  assert.equal(e.seek.value, '1');
  assert.equal(e['time-pos'].textContent, '0:01');
  e.seek.fire('change');
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'seekSeconds'), [['seekSeconds', 1]]);

  // 音量: スライダーの 0〜max を 0〜1 にして setGain
  const v = e['gain-bass'];
  v.value = '65'; v.fire('input');
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'setGain' && c[1] === 'bass').pop(), ['setGain', 'bass', 0.65]);
  assert.equal(e['gain-label-bass'].textContent, '65%');
  assert.equal(e['gain-label-vocals'].textContent, '100%');
  assert.equal(h.view().gains.bass, 0.65);
  h.ui.destroy(); h.core.dispose();
});

test('U9 メイン画面を出ると、フレームの予約を止める（別の曲を開くで選ぶ画面に戻る）', async () => {
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  assert.equal(h.raf.pending, 1);
  assert.equal(h.els['btn-open-other'].click(), true); await h.settle();
  assert.equal(h.posts('api/pick').length, 1);
  await h.replyPost('api/pick');
  await h.poll(cs.st('S', { select_id: 2, name: 'b' }));
  assert.deepEqual(h.visible(), ['screen-select']);
  assert.equal(h.raf.pending, 0);
  h.ui.destroy(); h.core.dispose();
});

test('U10 音量のスライダーの値が、パートごとの表示（%）に出る。起動直後は 4 本とも 100%', async () => {
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  h.els['gain-drums'].value = '20'; h.els['gain-drums'].fire('input');
  assert.equal(h.els['gain-label-drums'].textContent, '20%');
  h.ui.destroy(); h.core.dispose();
});

test('U11 destroy で、ボタンの結び付けとフレームの予約が外れる', async () => {
  const h = await bootUi();
  await h.poll(cs.st('A', { select_id: 0, name: null }));
  h.ui.destroy();
  assert.equal(h.els['btn-pick'].listeners.click.length, 0);
  assert.equal(h.raf.pending, 0);
  h.core.dispose();
});

test('U12 M6-F2: メイン画面でも、状態に原因文があれば出し、無くなれば消す。再生・位置・音量は変わらない', async () => {
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  const e = h.els; const mx = h.mixers[0];
  assert.equal(e['main-error'].hidden, true, '原因文が無いときは隠れている');
  assert.equal(e['btn-play'].click(), true);
  mx.pos = 2; h.raf.frame();
  e['gain-bass'].value = '65'; e['gain-bass'].fire('input');
  const snap = () => ({
    visible: h.visible(), pending: h.raf.pending, transport: h.view().transport,
    play: [e['btn-play'].textContent, e['btn-play'].getAttribute('data-playing'), e['btn-play'].disabled],
    seek: [e.seek.value, e.seek.max, e.seek.disabled], pos: e['time-pos'].textContent, dur: e['time-dur'].textContent,
    title: e['main-title'].textContent, open: e['btn-open-other'].disabled,
    gains: PARTS.map((p) => [e['gain-' + p].value, e['gain-label-' + p].textContent]),
    calls: mx.calls.length,
  });
  const before = snap();
  await h.poll(cs.st('R', { job: 1, error: 'MP3 のファイルを選んでください' }));
  assert.equal(e['main-error'].hidden, false);
  assert.equal(e['main-error'].textContent, 'MP3 のファイルを選んでください');
  assert.deepEqual(h.visible(), ['screen-main']);
  assert.deepEqual(snap(), before, '原因文の表示だけが増える');
  await h.poll(cs.st('R', { job: 1, error: null }));
  assert.equal(e['main-error'].hidden, true);
  assert.equal(e['main-error'].textContent, '');
  assert.deepEqual(snap(), before);
  h.ui.destroy(); h.core.dispose();
});

test('U13 M6-F2: メイン画面の原因文は、メイン画面の中にあり、ふだんは隠れた作り（配置を動かさない）', () => {
  const els = parseHtml(HTML);
  assert.equal(els['main-error'].hidden, true);
  const main = HTML.slice(HTML.indexOf('id="screen-main"'), HTML.indexOf('</section>', HTML.indexOf('id="screen-main"')));
  assert.ok(main.includes('id="main-error"'), 'screen-main の中にある');
  const css = fs.readFileSync(path.join(WEB, 'style.css'), 'utf8');
  assert.ok(/\[hidden\]\s*\{\s*display:\s*none\s*!important/.test(css), 'hidden は必ず消える');
});

test('M7-fix 1: 題は芯が返した名前のまま 3 つの画面に出る（拡張子の除去はサーバー。点を含む名前も崩さない）', async () => {
  const h = await bootUi();
  const e = h.els;
  await h.poll(cs.st('S', { name: 'a.b' }));
  assert.equal(e['select-name'].textContent, 'a.b');
  await h.poll(cs.st('B', { job: 1, name: 'Sample Song', progress: prog() }));
  assert.equal(e['wait-title'].textContent, 'Sample Song');
  await h.goMain(1);
  await h.poll(cs.st('R', { job: 1, name: 'Sample Song' }));
  assert.equal(e['main-title'].textContent, 'Sample Song');
  h.ui.destroy(); h.core.dispose();
});

test('P2-wait: 待ち画面の帯は 1 本だけ（4 パートの帯は無い）で塗りは割合に合い、丸いアイコンが CSS で回る', async () => {
  const h = await bootUi();
  const e = h.els;
  const wait = HTML.slice(HTML.indexOf('id="screen-wait"'), HTML.indexOf('</section>', HTML.indexOf('id="screen-wait"')));
  assert.equal((wait.match(/class="bar[ "]/g) || []).length, 1, '待ち画面の帯は 1 本');
  assert.ok(!/wait-part|part-bar|wait-parts/.test(HTML), '4 パートの帯の名残が index.html に残っている');
  const CSS = fs.readFileSync(path.join(WEB, 'style.css'), 'utf8');
  assert.ok(!/wait-part|part-bar/.test(CSS), '4 パートの帯の名残が style.css に残っている');
  assert.ok(/id="wait-icon"[^>]*src="splash\.png"/.test(wait), '待ち画面に丸いアイコンの要素が無い');
  assert.ok(/--wait-spin-sec:\s*\d+s/.test(CSS), '回る速さの変数が無い');
  assert.ok(/@keyframes\s+wait-spin/.test(CSS), '回転のアニメーションが無い');
  assert.ok(/\.wait-icon\s*\{[^}]*border-radius:\s*50%[^}]*animation:[^;}]*wait-spin\s+var\(--wait-spin-sec\)/.test(CSS), 'アイコンが丸くなく、速さの変数で回っていない');
  assert.ok(/@keyframes\s+wait-glow/.test(CSS), '光の効果が無い');
  await h.poll(cs.st('B', { job: 1, name: 'song', progress: prog({ bar: 0.4 }) }));
  assert.equal(e['wait-bar-fill'].style.width, '40%');
  assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'false');
  await h.poll(cs.st('B', { job: 1, progress: prog({ bar: null }) }));
  assert.equal(e['wait-bar-fill'].style.width, '');
  assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'true');
  h.ui.destroy(); h.core.dispose();
});

test('M7-fix 4: ミュートのボタンは名前とスライダーの間（ゲージの左）にあり、aria-pressed が状態と合う。押すと部品へ 0 が届く', async () => {
  const h = await bootUi();
  for (const p of PARTS) {
    const at = HTML.indexOf('class="track" data-part="' + p + '"');
    const t = HTML.slice(at, HTML.indexOf('</div>', at));
    const iName = t.indexOf('track-name'), iMute = t.indexOf('id="mute-' + p + '"'), iGain = t.indexOf('id="gain-' + p + '"');
    assert.ok(iName >= 0 && iName < iMute && iMute < iGain, p + ' の順は 名前 → ミュート → ゲージ');
  }
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  const e = h.els; const mx = h.mixers[0];
  assert.equal(e['mute-drums'].getAttribute('aria-pressed'), 'false');
  e['gain-drums'].value = '60'; e['gain-drums'].fire('input');
  assert.equal(e['mute-drums'].click(), true);
  assert.equal(e['mute-drums'].getAttribute('aria-pressed'), 'true');
  assert.equal(e['mute-drums'].getAttribute('data-muted'), 'true');
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'setGain' && c[1] === 'drums').pop(), ['setGain', 'drums', 0]);
  assert.equal(e['mute-vocals'].getAttribute('aria-pressed'), 'false', '他のパートは変わらない');
  assert.equal(e['gain-label-drums'].textContent, '60%', '戻る先の音量を表示');
  assert.equal(e['mute-drums'].click(), true);
  assert.equal(e['mute-drums'].getAttribute('aria-pressed'), 'false');
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'setGain' && c[1] === 'drums').pop(), ['setGain', 'drums', 0.6]);
  h.ui.destroy(); h.core.dispose();
});

test('M7-fix-r2 13: 全体の音量のスライダーは 0〜200・既定 100・% の表示が値と合う。ミュートのボタンは持たない。動かすと部品の全体の音量へ届く。曲を替えても残る', async () => {
  const at = HTML.indexOf('class="master"');
  assert.ok(at >= 0 && at > HTML.indexOf('class="tracks"'), '4 パートの行の後に全体の音量がある');
  const m = HTML.slice(at, HTML.indexOf('</div>', at));
  assert.ok(m.indexOf('id="gain-master"') >= 0 && m.indexOf('id="mute-') < 0, '全体の音量にミュートは無い');
  assert.ok(/id="gain-master"[^>]*min="0"[^>]*max="200"[^>]*value="100"/.test(m), '範囲 0〜200・既定 100');
  assert.equal(Ui.MASTER_IDS.input, 'gain-master');
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  const e = h.els; const mx = h.mixers[0];
  assert.equal(e['gain-master'].disabled, false);
  assert.equal(e['gain-master'].value, '100');
  assert.equal(e['gain-label-master'].textContent, '100%');
  e['gain-master'].value = '150'; e['gain-master'].fire('input');
  assert.equal(e['gain-label-master'].textContent, '150%');
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'setMasterGain').pop(), ['setMasterGain', 1.5]);
  assert.equal(h.view().master, 1.5);
  assert.equal(e['gain-label-bass'].textContent, '100%', '4 パートの表示は変わらない');
  e['gain-master'].value = '200'; e['gain-master'].fire('input');
  assert.equal(e['gain-label-master'].textContent, '200%');
  assert.deepEqual(mx.calls.filter((c) => c[0] === 'setMasterGain').pop(), ['setMasterGain', 2]);
  // 曲を替えても残る
  await h.poll(cs.st('S', { select_id: 2, name: 'b' }));
  assert.equal(h.view().master, 2);
  h.ui.destroy(); h.core.dispose();
});

// M7-fix-r3 19: 次の曲のメイン画面まで進めて、スライダーの値・% の文・音の部品に渡った値の 3 つを見る（使い回す・作り直す）
for (const [label, rate, reuse] of [['部品を使い回す（同じレート）', 44100, true], ['部品を作り直す（別のレート）', 48000, false]]) {
  test('M7-fix-r3 19: 曲を替えて次のメイン画面を描いた後も、全体の音量のスライダー・% の文・部品の値が合う。' + label, async () => {
    const h = await bootUi();
    await h.poll(cs.st('B', { job: 1, progress: prog() }));
    await h.goMain(1, 44100);
    const e = h.els;
    e['gain-master'].value = '170'; e['gain-master'].fire('input');
    e['gain-bass'].value = '40'; e['gain-bass'].fire('input');
    await h.poll(cs.st('S', { select_id: 2, name: 'b' }));
    await h.goMain(2, rate);
    assert.deepEqual(h.visible(), ['screen-main'], '次のメイン画面まで進んだ');
    assert.equal(h.mixers.length, reuse ? 1 : 2, reuse ? '部品は使い回し' : '部品は作り直し');
    const mx = h.mixers[h.mixers.length - 1];
    assert.equal(e['gain-master'].value, '170', 'スライダー');
    assert.equal(e['gain-label-master'].textContent, '170%', '% の文');
    assert.equal(mx.master, 1.7, '部品に渡った値');
    // パートの音量は、新しい曲で 100% に戻る。全体の音量は残る
    assert.equal(e['gain-bass'].value, '100');
    assert.equal(e['gain-label-bass'].textContent, '100%');
    assert.equal(mx.gains.bass, 1);
    h.ui.destroy(); h.core.dispose();
  });
}

test('M7-fix-r2 13: 全体の音量の ID は index.html にあり、芯と mixer.js の範囲の数が同じ', () => {
  const ids = Array.from(HTML.matchAll(/\sid="([^"]+)"/g)).map((x) => x[1]);
  Object.values(Ui.MASTER_IDS).forEach((i) => assert.ok(ids.includes(i), i));
  const Mixer = require('../../app/web/mixer.js');
  assert.equal(cs.Core.MASTER.min, Mixer.MASTER_MIN);
  assert.equal(cs.Core.MASTER.max, Mixer.MASTER_MAX);
  assert.equal(cs.Core.MASTER.unity, Mixer.MASTER_UNITY);
  assert.ok(new RegExp('id="gain-master"[^>]*max="' + Mixer.MASTER_MAX * 100 + '"').test(HTML), 'スライダーの上限 = 上限 × 100');
});

// ---------- 画面の文は辞書から引く（M7-dict 段 2b）----------
test('M7-dict 再生ボタン: 字と aria-label が、直す前と同じ（再生 ⇔ 一時停止）', async () => {
  const h = await bootUi();
  await h.poll(cs.st('B', { job: 1, progress: prog() }));
  await h.goMain(1);
  const b = h.els['btn-play'];
  assert.deepEqual([b.textContent, b.getAttribute('aria-label')], ['再生', '再生']);
  assert.equal(b.click(), true);
  assert.deepEqual([b.textContent, b.getAttribute('aria-label')], ['一時停止', '一時停止']);
  assert.equal(b.click(), true);
  assert.deepEqual([b.textContent, b.getAttribute('aria-label')], ['再生', '再生']);
});

test('M7-dict 待ち画面の文: 中止中・読み込み中は、直す前と同じ字', async () => {
  const h = await bootUi();
  await h.poll(cs.st('C', { job: 1 }));
  assert.equal(h.els['wait-text'].textContent, '中止しています');
  await h.poll(cs.st('D', { job: 1 }));
  assert.equal(h.els['wait-text'].textContent, '読み込んでいます');
});

test('M7-dict 辞書の script が無い・壊れている・形が違う: 画面は動き、文の所に鍵の名前が出る。辞書の取得の問い合わせは増えない', async () => {
  const { FakeRaf: Raf } = require('./ui_support.cjs');
  for (const mode of ['absent', 'broken', 'array', 'string']) {
    const h = await cs.boot({ texts: {} });
    const els = parseHtml(HTML);
    if (mode === 'absent') delete els['i18n-catalog'];
    else els['i18n-catalog'].textContent = { broken: '{oops', array: '[1]', string: '"x"' }[mode];
    const warns = [];
    const raf = new Raf();
    const ui = Ui.createUi({ document: { getElementById: (id) => els[id] || null }, core: h.core, StemCore: cs.Core,
                             raf: raf.raf.bind(raf), caf: raf.caf.bind(raf), onWarn: (...a) => warns.push(a) });
    await h.poll(cs.st('B', { job: 1, progress: prog() }));
    await h.goMain(1);
    const b = els['btn-play'];
    assert.deepEqual([b.textContent, b.getAttribute('aria-label')], ['page.play', 'page.play'], mode);
    assert.ok(warns.some((w) => w[0] === 'i18n_catalog_missing' || w[0] === 'i18n_catalog_unreadable' || w[0] === 'i18n_catalog_bad_shape'), mode);
    assert.equal(warns.filter((w) => w[0] === 'i18n_missing' && w[1] === 'page.play').length, 1, '同じ鍵は 1 回だけ');
    assert.equal(h.net.all('api/i18n').length + h.net.all('app/i18n.json').length, 0, '辞書のための問い合わせは無い');
    ui.destroy();
  }
});

// 本番の入口 Ui.boot() の結線（r2 [9]）。試験の道具（bootUi）は芯と画面を別々に組むので、boot() 自身を、模型の窓（document・location・
// requestAnimationFrame・console）と、芯を作る入口（StemCore.create。中身は本物の ui_core.js に、模型の配信口・音の部品を渡す）で呼ぶ。
// 見る物: 埋め込みの辞書を読むのが 1 回（getElementById('i18n-catalog') も textContent の読みも 1 回）・create に渡った texts が、
// 埋め込みの辞書と同じ中身（鍵の名前のままではない）・create が 1 回・辞書のための問い合わせが 0 回・知らせ（warn）が 0 件・
// 芯の onWarn が関数である事（型だけ。boot の warn に繋がっているかは見ない）。
// 見ていない物: 画面（createUi）へ渡った texts の中身（中身を比べるのは芯の入口だけ。画面にだけ空の辞書を渡しても、接続の前で終わる
// この試験は通る。画面の側は、辞書を読み直していない事を、読んだ回数で間接に見るだけ）・
// 芯と画面が同じ辞書の物を共有するか（芯だけ・画面だけ・両方に別々の浅い写しを渡しても、同じ読取回数と同じ中身で通る。
// 約束は「同じ中身」）・問い合わせの数え方は、同期の時点で模型を経由した `api/i18n` と `app/i18n.json` だけ（別名・クエリ付き・後から出す要求・
// 模型を経由しない要求は数えない）・異常系の既存試験は `createUi()` を直に組む・実機の WebView2・本物の document。
test('M7-dict r2 boot(): 辞書の埋め込みを 1 回だけ読み、同じ中身の辞書を芯へ texts で渡す。辞書のための決まった 2 つの問い合わせ先への要求は、同期の時点で 0 回', async () => {
  const { CATALOG } = require('./ui_support.cjs');
  const net = new cs.FakeNet();
  const timers = new cs.FakeTimers();
  const log = [];
  const loader = new cs.FakeLoader(log);
  const els = parseHtml(HTML);
  const node = els['i18n-catalog'];
  const embedded = node.textContent;
  let textReads = 0;
  Object.defineProperty(node, 'textContent', { get() { textReads += 1; return embedded; }, set() {}, configurable: true });
  const lookups = [];
  const created = [];
  const warns = [];
  const StemCore = Object.assign({}, cs.Core, {
    create(o) {
      created.push(o);
      return cs.Core.create(Object.assign({}, o, {
        // この試験が見るのは辞書と起動の結線だけで、音量は見ない（config は渡さない・差し替えない）。音量は、下の M7-gain の試験が Ui.boot を通して見る
        fetchFn: net.fetch.bind(net), loader, timers, AbortController,
        createMixer: (rate, mopts) => new cs.FakeMixer(rate, mopts, log),
      }));
    },
  });
  const raf = new FakeRaf();
  const root = {
    document: { getElementById: (id) => { lookups.push(id); return els[id] || null; } },
    StemCore,
    location: { pathname: cs.BASE + 'app/index.html' },
    console: { warn: (...a) => warns.push(a) },
    requestAnimationFrame: raf.raf.bind(raf),
    cancelAnimationFrame: raf.caf.bind(raf),
  };
  const booted = Ui.boot(root);
  try {
    assert.ok(booted && booted.core && booted.ui, 'boot は芯と画面を返す');
    assert.equal(created.length, 1, '芯は 1 回だけ作る');
    assert.ok(Object.keys(CATALOG).length > 0, '試験の前提: 配信口の本文に辞書が埋まっている');
    assert.deepEqual(created[0].texts, CATALOG, '芯へ渡った texts が、埋め込みの辞書と同じ（渡し忘れ・鍵の名前のままではない）');
    assert.equal(created[0].texts !== CATALOG, true, '試験の前提: 渡った物は、埋め込みを boot が読んだ物（試験の側の写しではない）');
    assert.equal(lookups.filter((id) => id === 'i18n-catalog').length, 1, '埋め込みを探すのは 1 回（芯用・画面用で 2 回読まない）');
    assert.equal(textReads, 1, '埋め込みの中身を読むのは 1 回');
    assert.equal(typeof created[0].onWarn, 'function');
    assert.equal(net.all('api/i18n').length + net.all('app/i18n.json').length, 0, '辞書のための問い合わせは無い');
    assert.deepEqual(warns, [], '辞書の不備の知らせが無い');
    // boot が芯を動かし始めた（run 済み）。起動直後は接続前の画面
    assert.equal(booted.core.getView().screen, 'connecting');
  } finally {
    booted.ui.destroy();
    booted.core.dispose();
  }
});

// ---------- 音量の曲線（M7 発注 012 r2 [1][3]）----------
// 製品の入口 Ui.boot() を通す（bootUiProduct。Ui.boot は StemCore.create に config を渡さない＝芯の既定の乗数が効く）。
// スライダーの値・% の表示・音の部品の模型へ渡った倍率の 3 つを、DOM の操作から見る。
// 期待値: 受け入れ条件に書いてある固定の数（位置 0.5 → 0.25）は直に書く。それ以外の位置の倍率は、設定の乗数（pytest が config/default.toml から渡す）から
// 計算する（乗数の既定が JS の DEFAULTS と同じ事は test_web_core.py が見る）。100% を超える全体の音量は、乗数によらず位置そのまま
const gainK = () => cs.cfg().gain_curve_power;
const ampOf = (pos) => Math.pow(pos, gainK());
const closeTo = (a, b, msg) => assert.ok(Math.abs(a - b) < 1e-12, msg + ': ' + a + ' vs ' + b);
const slideTo = (e, id, v) => { e[id].value = String(v); e[id].fire('input'); };

test('M7-gain r2 [1] 製品の入口 Ui.boot（config を渡さない）: パートと全体のスライダー 50% で、表示 50%・部品へ渡る倍率 0.25', async () => {
  const h = await bootUiProduct();
  try {
    assert.equal(h.created.length, 1, 'Ui.boot が芯を作る');
    assert.equal('config' in h.created[0], false, '製品の入口は config を渡さない（この試験の前提）');
    assert.equal('config' in h.forwarded[0], false, '試験の道具も config を足さない（乗数を黙って差し替えない）');
    await h.poll(cs.st('B', { job: 1, progress: prog() }));
    await h.goMain(1, 44100);
    const e = h.els; const m = h.mixers[0];
    slideTo(e, 'gain-vocals', 50);
    assert.equal(e['gain-vocals'].value, '50', 'パートのスライダーの位置');
    assert.equal(e['gain-label-vocals'].textContent, '50%', 'パートの表示');
    assert.equal(m.gains.vocals, 0.25, 'パートの部品へ渡る倍率');
    assert.equal(h.view().gains.vocals, 0.5, '芯が覚える位置');
    slideTo(e, 'gain-master', 50);
    assert.equal(e['gain-master'].value, '50', '全体のスライダーの位置');
    assert.equal(e['gain-label-master'].textContent, '50%', '全体の表示');
    assert.equal(m.master, 0.25, '全体の部品へ渡る倍率');
    assert.equal(h.view().master, 0.5, '芯が覚える位置');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('M7-gain r2 [3] 曲線が効いた状態（製品の入口）: パートの 100% 未満・ミュート中・解除後・ミュート中に動かした後で、スライダー・表示・倍率が合う', async () => {
  const h = await bootUiProduct();
  try {
    await h.poll(cs.st('B', { job: 1, progress: prog() }));
    await h.goMain(1, 44100);
    const e = h.els; const m = h.mixers[0];
    const same = (pct, label) => {      // スライダーと表示は位置（% の数）のまま
      assert.equal(e['gain-bass'].value, String(pct), label + ': スライダー');
      assert.equal(e['gain-label-bass'].textContent, pct + '%', label + ': 表示');
      assert.equal(h.view().gains.bass, pct / 100, label + ': 芯が覚える位置');
    };
    slideTo(e, 'gain-bass', 60);
    same(60, '60%'); closeTo(m.gains.bass, ampOf(0.6), '60% の倍率');
    e['mute-bass'].click();
    same(60, 'ミュート中'); assert.equal(m.gains.bass, 0, 'ミュート中の倍率は 0');
    assert.equal(e['mute-bass'].getAttribute('aria-pressed'), 'true');
    e['mute-bass'].click();
    same(60, '解除後'); closeTo(m.gains.bass, ampOf(0.6), '解除後の倍率（曲線を通った値。位置 0.6 そのままではない）');
    assert.equal(e['mute-bass'].getAttribute('aria-pressed'), 'false');
    e['mute-bass'].click(); slideTo(e, 'gain-bass', 80);   // ミュート中に動かす: ミュートが外れ、その位置の倍率で鳴る
    same(80, 'ミュート中に動かした後'); closeTo(m.gains.bass, ampOf(0.8), 'ミュート中に動かした後の倍率');
    assert.equal(e['mute-bass'].getAttribute('aria-pressed'), 'false', 'ミュートは外れる');
    assert.equal(h.view().muted.bass, false);
    assert.equal(m.gains.vocals, 1, '触っていないパートは位置 1 → 倍率 1');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

for (const [label, rate, reuse] of [['部品を使い回す（同じレート）', 44100, true], ['部品を作り直す（別のレート）', 48000, false]]) {
  test('M7-gain r2 [3] 曲線が効いた状態（製品の入口）: 全体の 100% 未満・100% 超、曲替えの後も、スライダー・表示・倍率が合う。' + label, async () => {
    const h = await bootUiProduct();
    try {
      await h.poll(cs.st('B', { job: 1, progress: prog() }));
      await h.goMain(1, 44100);
      const e = h.els; const m = h.mixers[0];
      slideTo(e, 'gain-master', 70);
      assert.equal(e['gain-master'].value, '70'); assert.equal(e['gain-label-master'].textContent, '70%');
      closeTo(m.master, ampOf(0.7), '70% の倍率'); assert.equal(h.view().master, 0.7);
      slideTo(e, 'gain-master', 150);
      assert.equal(e['gain-master'].value, '150', '150% の入力の直後: スライダー');
      assert.equal(e['gain-label-master'].textContent, '150%', '150% の入力の直後: 表示');
      assert.equal(m.master, 1.5, '100% を超える側は位置そのまま'); assert.equal(h.view().master, 1.5, '150% の入力の直後: 芯が覚える位置');
      assert.equal(e['gain-master'].getAttribute('data-boost'), 'true', '100% を超えている間は、色を替える印が付く');
      slideTo(e, 'gain-master', 100);
      assert.equal(e['gain-master'].getAttribute('data-boost'), 'false', '100% ちょうどは、超えていない');
      slideTo(e, 'gain-master', 70);
      assert.equal(e['gain-master'].getAttribute('data-boost'), 'false');
      slideTo(e, 'gain-vocals', 40); e['mute-vocals'].click();
      assert.equal(m.gains.vocals, 0);
      await h.poll(cs.st('S', { select_id: 2, name: 'b' }));
      await h.goMain(2, rate);
      assert.equal(h.mixers.length, reuse ? 1 : 2, reuse ? '部品は使い回し' : '部品は作り直し');
      const mx = h.mixers[h.mixers.length - 1];
      assert.equal(e['gain-master'].value, '70', '曲替えの後: スライダー');
      assert.equal(e['gain-label-master'].textContent, '70%', '曲替えの後: 表示');
      closeTo(mx.master, ampOf(0.7), '曲替えの後: 全体の倍率');
      assert.equal(h.view().master, 0.7);
      // 新しい曲は、4 パートとも 100%・ミュートなしから始まる。全体の音量は残る
      assert.equal(e['gain-vocals'].value, '100'); assert.equal(e['gain-label-vocals'].textContent, '100%');
      assert.equal(e['mute-vocals'].getAttribute('aria-pressed'), 'false', '曲替えでミュートは外れる');
      assert.equal(mx.gains.vocals, 1, '曲替えの後: パートの倍率は 1 に戻る');
      slideTo(e, 'gain-vocals', 40);
      closeTo(mx.gains.vocals, ampOf(0.4), '曲替えの後も、パートの倍率は曲線を通る');
    } finally { h.ui.destroy(); h.core.dispose(); }
  });
}

// ---------- 書き出し（P2-2 B3b）。芯は本物、配信口は模型。文は辞書（CATALOG）の鍵から引いて比べる ----------
const T = (key) => { assert.ok(typeof CATALOG[key] === 'string' && CATALOG[key].length > 0, '辞書に ' + key + ' が無い'); return CATALOG[key]; };
const DEST = { name: 'song.mp3', format: 'mp3' };
const RS = (job, extra) => cs.st('R', Object.assign({ job, features: cs.feat(true), export: cs.exs() }, extra || {}));
const exportPosts = (h) => h.net.all().filter((r) => r.method === 'POST' && r.path.startsWith('api/export_'));
async function exportMain(extra, feats) {
  const h = await bootUi();
  await h.goMain(5);
  await h.poll(cs.st('R', Object.assign({ job: 5, features: feats || cs.feat(true), export: cs.exs() }, extra || {})));
  return h;
}
const slide = (e, id, v) => { e[id].value = String(v); e[id].fire('input'); };

test('B3b-1 窓の部品の id と鍵の表: 部品は index.html に在り、理由の名前の全部が辞書に在る', () => {
  const ids = new Set(Array.from(HTML.matchAll(/\sid="([^"]+)"/g)).map((m) => m[1]));
  PARTS.forEach((p) => assert.ok(ids.has(Ui.exportMixId(p)), p));
  ['mp3', 'wav'].forEach((f) => assert.ok(ids.has(Ui.exportFormatId(f)), f));
  ['export-dialog', 'btn-export', 'export-lock'].forEach((i) => { assert.ok(ids.has(i), i); assert.ok(!i.startsWith('screen-'), i); });
  assert.deepEqual(Object.keys(Ui.EXPORT_REASON_KEYS).sort(), ['bad_request', 'busy', 'closing', 'dest_exists', 'dest_in_managed_dir', 'dest_is_source',
    'dialog_cancelled', 'file_missing', 'format_mismatch', 'job_mismatch', 'locked', 'no_destination', 'no_result', 'open_failed', 'pick_failed',
    'request_failed', 'song_changed', 'unknown_feature', 'user']);
  assert.equal(Ui.EXPORT_REASON_KEYS.request_failed, 'export.reason_request_failed');
  assert.equal(Ui.EXPORT_REASON_KEYS.pick_failed, 'export.reason_pick_failed');
  Object.values(Ui.EXPORT_REASON_KEYS).concat([Ui.EXPORT_REASON_UNKNOWN, 'export.done', 'export.done_clipped', 'export.unexpected',
    'page.export_mix_muted', 'page.export_dest_empty']).forEach((k) => T(k));
  const dlg = /<div id="export-dialog"([^>]*)>/.exec(HTML);
  assert.ok(dlg && /\shidden(\s|$)/.test(dlg[1]) && /role="dialog"/.test(dlg[1]), '窓は最初は隠れていて、role=dialog');
  assert.ok(/<button id="btn-export"[^>]*\sdata-icon="save"/.test(HTML));
  const lock = /<span id="export-lock"([^>]*)>([^<]*)<\/span>/.exec(HTML);
  assert.ok(lock && /\shidden(\s|$)/.test(lock[1]) && /data-icon="lock"/.test(lock[1]) && lock[2] === T('page.export_locked'), '鍵の印と「使えない」の文');
});

test('B3b-2 口が閉じている: ボタンは押せず、鍵の印が出て、窓は開かず、POST は 0 本。開いたら鍵は消える', async () => {
  const h = await exportMain(null, cs.feat(false));
  try {
    const e = h.els;
    assert.equal(e['export-lock'].hidden, false);
    assert.equal(e['btn-export'].disabled, true);
    assert.equal(e['btn-export'].click(), false);
    assert.equal(e['export-dialog'].hidden, true);
    assert.equal(exportPosts(h).length, 0);
    await h.poll(RS(5));
    assert.equal(e['export-lock'].hidden, true);
    assert.equal(e['btn-export'].disabled, false);
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-3 窓: 開くと、いまの混ぜ方が出て、動かすと変わる。保存先が空の間は「書き出す」を押せず、理由の案内が出る', async () => {
  const h = await exportMain();
  try {
    const e = h.els;
    assert.equal(e['export-dialog'].hidden, true);
    assert.equal(e['btn-export'].click(), true);
    assert.equal(e['export-dialog'].hidden, false);
    assert.equal(e['export-song'].textContent, 'song');
    PARTS.forEach((p) => assert.equal(e['export-mix-' + p].textContent, '100%'));
    assert.equal(e['export-mix-master'].textContent, '100%');
    slide(e, 'gain-vocals', 50); slide(e, 'gain-master', 150); e['mute-drums'].click();
    assert.equal(e['export-mix-vocals'].textContent, '50%');
    assert.equal(e['export-mix-drums'].textContent, T('page.export_mix_muted'));
    assert.equal(e['export-mix-master'].textContent, '150%');
    assert.equal(e['export-dest'].textContent, T('page.export_dest_empty'));
    assert.equal(e['export-dest'].getAttribute('data-empty'), 'true');
    assert.equal(e['export-start'].disabled, true);
    assert.equal(e['export-message'].hidden, false);
    assert.equal(e['export-message'].textContent, T('export.reason_no_destination'));
    assert.equal(e['export-message'].getAttribute('data-kind'), 'hint', '案内は失敗ではない');
    assert.equal(e['export-pick'].disabled, false);
    assert.equal(e['export-close'].disabled, false);
    assert.equal(e['export-cancel'].hidden, true);
    assert.equal(e['export-progress'].hidden, true);
    assert.equal(e['export-result'].hidden, true);
    assert.equal(e['export-fmt-mp3'].getAttribute('aria-pressed'), 'true');
    assert.equal(e['export-fmt-wav'].getAttribute('aria-pressed'), 'false');
    assert.equal(e['export-close'].click(), true);
    assert.equal(e['export-dialog'].hidden, true);
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-4 流れ: 場所を選ぶ → 形式の食い違いの案内 → 始める（送る混ぜ方）→ 走る（帯・やめる）→ 出来た（場所）→ 閉じる', async () => {
  const h = await exportMain();
  try {
    const e = h.els;
    e['btn-export'].click();
    assert.equal(e['export-pick'].click(), true); await h.settle();
    assert.deepEqual(exportPosts(h).map((r) => [r.path, r.body]), [['api/export_pick', { job: 5, format: 'mp3' }]]);
    assert.equal(e['export-pick'].disabled, true, '返事を待つ間は二重に出さない');
    await h.replyPost('api/export_pick', { accepted: true });
    assert.equal(e['export-message'].hidden, true, '場所はまだ状態の返事に出ていない。届くまで案内も出さない');
    assert.equal(e['export-pick'].disabled, true, '新しい状態が届くまで、保存の場所を選び直せない');
    assert.equal(e['export-start'].disabled, true, '新しい状態が届くまで、古い保存先で始められない');
    await h.poll(RS(5, { export: cs.exs({ job: 5, destination: DEST }) }));
    assert.equal(e['export-dest'].textContent, 'song.mp3');
    assert.equal(e['export-dest'].getAttribute('data-empty'), 'false');
    assert.equal(e['export-message'].hidden, true);
    assert.equal(e['export-start'].disabled, false);
    // 形式を替えると、押せなくなり、理由が出る
    assert.equal(e['export-fmt-wav'].click(), true);
    assert.equal(e['export-fmt-wav'].getAttribute('aria-pressed'), 'true');
    assert.equal(e['export-fmt-mp3'].getAttribute('aria-pressed'), 'false');
    assert.equal(e['export-start'].disabled, true);
    assert.equal(e['export-message'].textContent, T('export.reason_format_mismatch'));
    assert.equal(e['export-message'].getAttribute('data-kind'), 'error');
    e['export-fmt-mp3'].click();
    assert.equal(e['export-start'].disabled, false);
    assert.equal(e['export-message'].hidden, true);
    // 始める
    slide(e, 'gain-bass', 30); e['mute-other'].click();
    assert.equal(e['export-start'].click(), true); await h.settle();
    assert.deepEqual(exportPosts(h).slice(-1)[0].body,
      { job: 5, format: 'mp3', mix: { gains: { vocals: 1, drums: 1, bass: 0.3, other: 1 },
                                     muted: { vocals: false, drums: false, bass: false, other: true }, master: 1 } });
    await h.replyPost('api/export_start', { accepted: true });
    assert.equal(e['export-start'].disabled, true, '次の返事が来るまで、もう一度は始められない');
    await h.poll(RS(5, { export: cs.exs({ destination: DEST, seq: 1, status: 'running', progress: 0.4, job: 5 }) }));
    assert.equal(e['export-progress'].hidden, false);
    assert.equal(e['export-bar-fill'].style.width, '40%');
    assert.equal(e['export-bar'].getAttribute('data-indeterminate'), 'false');
    assert.equal(e['export-percent'].textContent, '40%');
    assert.equal(e['export-start'].hidden, true);
    assert.equal(e['export-close'].hidden, true);
    assert.equal(e['export-cancel'].hidden, false);
    assert.equal(e['export-cancel'].disabled, false);
    assert.equal(e['export-pick'].disabled, true);
    assert.equal(e['export-fmt-wav'].disabled, true, '書き出している間は形式を替えられない');
    assert.equal(e['export-message'].hidden, true);
    await h.poll(RS(5, { export: cs.exs({ destination: DEST, seq: 1, status: 'running', progress: null, job: 5 }) }));
    assert.equal(e['export-bar'].getAttribute('data-indeterminate'), 'true');
    assert.equal(e['export-percent'].hidden, true);
    await h.poll(RS(5, { export: cs.exs({ destination: DEST, seq: 1, status: 'done', progress: 1, job: 5,
                                           result: { path: 'C:\\out\\song.mp3', clipped: false } }) }));
    assert.equal(e['export-progress'].hidden, true);
    assert.equal(e['export-result'].hidden, false);
    assert.equal(e['export-result'].getAttribute('data-kind'), 'done');
    assert.equal(e['export-result-text'].textContent, T('export.done'));
    assert.equal(e['export-result-path'].hidden, false);
    assert.equal(e['export-result-path'].textContent, 'C:\\out\\song.mp3');
    assert.equal(e['export-result-clipped'].hidden, true);
    assert.equal(e['export-close'].hidden, false);
    assert.equal(e['export-cancel'].hidden, true);
    // 出来た後は、始めるを隠し、閉じるのボタンが「OK」1 つになる
    assert.equal(e['export-start'].hidden, true);
    assert.equal(e['export-close'].textContent, T('page.export_ok'));
    assert.equal(e['export-close'].click(), true);
    assert.equal(e['export-dialog'].hidden, true);
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-5 結果の行: 切り落とした事・失敗の原因文・やめた理由（知らない名前は 1 つの文）が、必ず見える', async () => {
  const h = await exportMain();
  try {
    const e = h.els;
    e['btn-export'].click();
    const round = async (seq, ex) => h.poll(RS(5, { export: cs.exs(Object.assign({ destination: DEST, seq, job: 5 }, ex)) }));
    await round(1, { status: 'done', result: { path: 'C:\\o\\a.mp3', clipped: true } });
    assert.equal(e['export-result-clipped'].hidden, false);
    assert.equal(e['export-result-clipped'].textContent, T('export.done_clipped'));
    assert.equal(e['export-result-text'].textContent, T('export.done'));
    await round(2, { status: 'failed', error: 'ffmpeg が止まりました' });
    assert.equal(e['export-result'].getAttribute('data-kind'), 'failed');
    assert.equal(e['export-result-text'].textContent, 'ffmpeg が止まりました');
    assert.equal(e['export-start'].hidden, false, '失敗の後は、やり直せるように始めるを残す');
    assert.equal(e['export-close'].textContent, T('page.export_close'));
    assert.equal(e['export-result-path'].hidden, true);
    assert.equal(e['export-result-clipped'].hidden, true);
    await round(3, { status: 'failed', error: null });
    assert.equal(e['export-result-text'].textContent, T('export.unexpected'), '原因文が無い失敗でも、文が出る');
    for (const [reason, key] of [['user', 'export.reason_user'], ['song_changed', 'export.reason_song_changed'],
                                  ['closing', 'export.reason_closing'], [null, 'export.reason_unknown'], ['weird_new_name', 'export.reason_unknown']]) {
      await round(4, { status: 'cancelled', reason });
      assert.equal(e['export-result'].getAttribute('data-kind'), 'cancelled', String(reason));
      assert.equal(e['export-result-text'].textContent, T(key), String(reason));
      assert.equal(e['export-close'].disabled, false);
    }
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-6 断られた時: 理由の文が出て、次の操作で消える。知らない名前は 1 つの文。窓を閉じると持ち越さない', async () => {
  const h = await exportMain();
  try {
    const e = h.els;
    e['btn-export'].click();
    e['export-pick'].click(); await h.settle();
    await h.replyPost('api/export_pick', { accepted: false, reason: 'dialog_cancelled' });
    const cancelledText = T('export.reason_dialog_cancelled');
    assert.notEqual(e['export-message'].textContent, cancelledText, '自分で保存の窓を閉じた時は、理由の文を出さない（返事が届いても、状態から読んでも同じ）');
    await h.poll(RS(5));
    assert.notEqual(e['export-message'].textContent, cancelledText);
    e['export-pick'].click(); await h.settle();
    await h.replyPost('api/export_pick', { accepted: false, reason: 'dest_exists' });
    assert.equal(e['export-message'].hidden, false);
    assert.equal(e['export-message'].textContent, T('export.reason_dest_exists'));
    assert.equal(e['export-message'].getAttribute('data-kind'), 'error');
    assert.equal(e['export-pick'].disabled, true, '新しい状態が届くまで、続けて選べない');
    await h.poll(RS(5));
    assert.equal(e['export-message'].textContent, T('export.reason_dest_exists'), '状態が変わらない間は、理由の文は残る');
    e['export-pick'].click(); await h.settle();
    assert.equal(e['export-message'].hidden, true, '次の操作で、前の理由は消える（返事を待つ間は案内も出さない）');
    await h.replyPost('api/export_pick', { accepted: false, reason: 'a_name_nobody_knows' });
    assert.equal(e['export-message'].textContent, T('export.reason_unknown'));
    await h.poll(RS(5, { export: cs.exs({ job: 5, destination: DEST }) }));
    e['export-start'].click(); await h.settle();
    await h.replyPost('api/export_start', { accepted: false, reason: 'busy' });
    assert.equal(e['export-message'].textContent, T('export.reason_busy'));
    e['export-close'].click();
    e['btn-export'].click();
    assert.equal(e['export-message'].hidden, true, '窓を開き直すと、前の理由は無い');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('C2-1 理由の文: 新しい 2 つの理由・理由の無い失敗は決まった文。別の曲の回が走る間は「ほかの書き出し」。親が選び中の間は案内を出さない', async () => {
  const h = await exportMain({ export: cs.exs({ job: 5, destination: DEST }) });
  try {
    const e = h.els;
    e['btn-export'].click();
    for (const [name, key] of [['dest_exists', 'export.reason_dest_exists'], ['dest_in_managed_dir', 'export.reason_dest_in_managed_dir']]) {
      e['export-pick'].click(); await h.settle();
      await h.replyPost('api/export_pick', { accepted: false, reason: name });
      assert.equal(e['export-message'].textContent, T(key), name);
      assert.equal(e['export-message'].getAttribute('data-kind'), 'error', name);
      await h.poll(RS(5, { export: cs.exs({ job: 5, destination: DEST }) }));
      assert.equal(e['export-message'].textContent, T(key), name + ': 状態が変わらない間は残る');
    }
    e['export-start'].click(); await h.settle();
    await h.replyPost('api/export_start', { accepted: false });
    assert.equal(e['export-message'].textContent, T('export.reason_request_failed'), '理由の無い失敗にも文が出る');
    // 別の曲の回が走っている: 窓には出さない。選べず、始められず、やめられない。理由は「ほかの書き出し」
    await h.poll(RS(5, { export: cs.exs({ seq: 4, status: 'running', job: 9, destination: null, progress: 0.3 }) }));
    assert.equal(e['export-message'].textContent, T('export.reason_busy'));
    assert.deepEqual([e['export-pick'].disabled, e['export-start'].disabled, e['export-close'].disabled], [true, true, false]);
    assert.equal(e['export-progress'].hidden, true);
    assert.equal(e['export-cancel'].hidden, true);
    assert.equal(e['export-dest'].textContent, T('page.export_dest_empty'));
    // 親が保存の窓を開いている間: 選べず・閉じられず・形式も替えられない。案内は出さない
    await h.poll(RS(5, { export: cs.exs({ job: 5, destination: DEST, picking: true }) }));
    assert.deepEqual([e['export-pick'].disabled, e['export-start'].disabled, e['export-close'].disabled, e['export-fmt-wav'].disabled],
                     [true, true, true, true]);
    assert.equal(e['export-message'].hidden, true);
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-7 窓を開いたまま口が閉じる: 理由が出て、書き出せない。走っている回は、やめられる', async () => {
  const h = await exportMain({ export: cs.exs({ job: 5, destination: DEST }) });
  try {
    const e = h.els;
    e['btn-export'].click();
    assert.equal(e['export-start'].disabled, false);
    await h.poll(RS(5, { features: cs.feat(false), export: cs.exs({ job: 5, destination: DEST }) }));
    assert.equal(e['export-lock'].hidden, false);
    assert.equal(e['export-start'].disabled, true);
    assert.equal(e['export-pick'].disabled, true);
    assert.equal(e['export-message'].textContent, T('export.reason_locked'));
    assert.equal(e['export-start'].click(), false);
    assert.equal(exportPosts(h).length, 0);
    await h.poll(RS(5, { features: cs.feat(false), export: cs.exs({ destination: DEST, seq: 1, status: 'running', progress: 0.2, job: 5 }) }));
    assert.equal(e['export-cancel'].disabled, false, '口が閉じても、走っている回はやめられる');
    assert.equal(e['export-cancel'].click(), true); await h.settle();
    assert.deepEqual(exportPosts(h).map((r) => r.path), ['api/export_cancel']);
    await h.replyPost('api/export_cancel');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('C2-2 保存の窓の返事を待つ間に口が閉じ、その後に別の理由で断られた時: 口が閉じている理由が出る（遅れた理由は、変わった状態に付けない）', async () => {
  const h = await exportMain({ export: cs.exs({ job: 5, destination: DEST }) });
  try {
    const e = h.els;
    e['btn-export'].click();
    e['export-pick'].click(); await h.settle();
    await h.poll(RS(5, { features: cs.feat(false, 'unknown_feature'), export: cs.exs({ job: 5, destination: DEST }) }));
    await h.replyPost('api/export_pick', { accepted: false, reason: 'busy' });
    assert.equal(e['export-message'].textContent, T('export.reason_unknown_feature'), '口が閉じている理由が出る');
    assert.notEqual(e['export-message'].textContent, T('export.reason_busy'));
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('D2-1 pick_failed（保存の窓が落ちた）: 返事の理由でも、返事が届かず状態の last_pick で読んだ時でも、同じ決まった文（自分で閉じた時とは別）。別の曲の結果は読まない', async () => {
  const LP = (n, reason, job) => ({ n: n, job: job === undefined ? 5 : job, accepted: false, reason: reason });
  const st = (extra) => RS(5, { export: cs.exs(Object.assign({ job: 5, destination: DEST }, extra)) });
  const h = await exportMain({ export: cs.exs({ job: 5, destination: DEST, last_pick: { n: 2, job: 5, accepted: true, reason: null } }) });
  try {
    const e = h.els;
    e['btn-export'].click();
    // 返事が届いた
    e['export-pick'].click(); await h.settle();
    await h.replyPost('api/export_pick', { accepted: false, reason: 'pick_failed' });
    assert.equal(e['export-message'].textContent, T('export.reason_pick_failed'));
    assert.equal(e['export-message'].getAttribute('data-kind'), 'error');
    assert.notEqual(T('export.reason_pick_failed'), T('export.reason_dialog_cancelled'), '自分で閉じた時とは別の文');
    await h.poll(st({ last_pick: LP(3, 'pick_failed') }));
    assert.equal(e['export-message'].textContent, T('export.reason_pick_failed'), '状態が届いても残る');
    // 返事が届かない（つながらない）: 別の曲の結果では終えず、窓の曲の結果で文が出る
    e['export-pick'].click(); await h.settle();
    h.net.pending('api/export_pick')[0].fail(); await h.settle();
    await h.poll(st({ last_pick: LP(4, 'pick_failed', 9) }));
    assert.equal(e['export-message'].hidden, true, '別の曲の結果は、この窓の文にならない');
    await h.poll(st({ last_pick: LP(5, 'pick_failed') }));
    assert.equal(e['export-message'].textContent, T('export.reason_pick_failed'));
    assert.equal(e['export-message'].getAttribute('data-kind'), 'error');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-8 別の曲・選ぶ画面に替わると、窓は閉じる（メイン画面の外に残らない）', async () => {
  const h = await exportMain();
  try {
    h.els['btn-export'].click();
    assert.equal(h.els['export-dialog'].hidden, false);
    await h.poll(cs.st('S', { select_id: 2, name: 'b' }));
    assert.equal(h.els['export-dialog'].hidden, true);
    assert.deepEqual(h.visible(), ['screen-select']);
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('B3b-9 見え方の値は style.css の :root の変数 1 か所。窓の規則は変数を読み、数を直に書かない', () => {
  const css = fs.readFileSync(path.join(WEB, 'style.css'), 'utf8');
  const root = /:root\s*\{([\s\S]*?)\n\}/.exec(css)[1];
  for (const v of ['--modal-width', '--modal-max-height', '--modal-pad', '--modal-gap', '--modal-dim', '--top-gap']) {
    assert.equal((root.match(new RegExp(v + '\\s*:', 'g')) || []).length, 1, v);
    assert.equal((css.match(new RegExp(v + '\\s*:', 'g')) || []).length, 1, v + ' を :root 以外でも定義している');
    assert.ok(css.includes('var(' + v + ')'), v + ' を使っていない');
  }
  const card = /\.modal-card\s*\{([^}]*)\}/.exec(css)[1];
  assert.ok(/var\(--modal-width\)/.test(card) && /var\(--modal-pad\)/.test(card) && /var\(--modal-max-height\)/.test(card));
  assert.ok(/\.modal\s*\{[^}]*var\(--modal-dim\)/.test(css));
  assert.ok(/\[data-icon="lock"\]\s*\{\s*--icon:\s*url\("icon-lock\.svg"\);\s*\}/.test(css));
});

// ---------- 「フォルダを開く」と、選ぶ・待つ画面の「動いています」の印 ----------
const doneState = () => RS(5, { export: cs.exs({ destination: DEST, seq: 1, status: 'done', progress: 1, job: 5,
                                                  result: { path: 'C:\\out\\song.mp3', clipped: false } }) });

test('D-1 フォルダを開く: 出来た時だけ出る。押すと曲の番号だけを送り（パスは送らない）、断られた理由の文が出る', async () => {
  const h = await exportMain();
  try {
    const e = h.els;
    assert.ok(/<button id="export-reveal"[^>]*\sdata-icon="folder-open"/.test(HTML), '絵は folder-open');
    e['btn-export'].click();
    assert.equal(e['export-reveal'].hidden, true, '出来る前は出ない');
    assert.equal(e['export-reveal'].click(), false);
    await h.poll(RS(5, { export: cs.exs({ destination: DEST, seq: 1, status: 'running', progress: 0.4, job: 5 }) }));
    assert.equal(e['export-reveal'].hidden, true, '書き出している間も出ない');
    await h.poll(doneState());
    assert.equal(e['export-reveal'].hidden, false);
    assert.equal(e['export-reveal'].disabled, false);
    assert.ok(/<button id="export-reveal"[^>]*\sdata-i18n="page\.export_reveal"/.test(HTML), '文は辞書の鍵で出す');
    assert.notEqual(T('page.export_reveal'), 'page.export_reveal', '鍵に対応する文が辞書にある');
    const before = exportPosts(h).length;
    assert.equal(e['export-reveal'].click(), true); await h.settle();
    assert.deepEqual(exportPosts(h).slice(before).map((r) => [r.path, r.body]), [['api/export_reveal', { job: 5 }]], '番号だけ。パスの文字は送らない');
    assert.equal(e['export-reveal'].disabled, true, '返事を待つ間は二重に出さない');
    await h.replyPost('api/export_reveal', { accepted: false, reason: 'file_missing' });
    assert.equal(e['export-message'].hidden, false);
    assert.equal(e['export-message'].textContent, T('export.reason_file_missing'));
    assert.equal(e['export-message'].getAttribute('data-kind'), 'error');
    assert.equal(e['export-reveal'].disabled, false, '返事の後は、もう一度押せる');
    assert.equal(e['export-result'].getAttribute('data-kind'), 'done', '出来た事の表示は残る');
    e['export-reveal'].click(); await h.settle();
    assert.equal(e['export-message'].hidden, true, '次の操作で前の理由は消える');
    await h.replyPost('api/export_reveal', { accepted: false, reason: 'open_failed' });
    assert.equal(e['export-message'].textContent, T('export.reason_open_failed'));
    e['export-reveal'].click(); await h.settle();
    await h.replyPost('api/export_reveal', { accepted: true });
    assert.equal(e['export-message'].hidden, true, '開けた時は文を出さない');
    assert.equal(e['export-close'].textContent, T('page.export_ok'), 'OK のボタンは残る');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('D-2 口が閉じている・窓が閉じている間は、フォルダを開くを送らない', async () => {
  const h = await exportMain();
  try {
    const e = h.els;
    e['btn-export'].click();
    await h.poll(doneState());
    assert.equal(e['export-reveal'].disabled, false);
    await h.poll(RS(5, { features: cs.feat(false), export: doneState().export }));
    assert.equal(e['export-reveal'].disabled, true, '口が閉じていれば押せない');
    const n = exportPosts(h).length;
    assert.equal(e['export-reveal'].click(), false);
    assert.equal(exportPosts(h).length, n);
    assert.deepEqual(await h.core.exportReveal(), { accepted: false, reason: 'locked', sent: false });
    assert.equal(exportPosts(h).length, n, '芯の入口を直に呼んでも送らない');
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('D-3 選ぶ画面: 曲を選ぶ・分離を始めるの返事を待つ間だけ「準備しています」と流れる帯が出る', async () => {
  const h = await bootUi();
  try {
    const e = h.els;
    const sel = HTML.slice(HTML.indexOf('id="screen-select"'), HTML.indexOf('</section>', HTML.indexOf('id="screen-select"')));
    const m = /<div id="select-busy"([^>]*)>\s*<p class="sub"([^>]*)>[^<]*<\/p>\s*<div class="bar" data-indeterminate="true">/.exec(sel);
    assert.ok(m && /\shidden(\s|$)/.test(m[1]) && /role="status"/.test(m[1]), '印は最初は隠れていて、帯は流れる形');
    assert.ok(/data-i18n="page\.select_busy"/.test(m[2]), '文は辞書の鍵で出す');
    assert.notEqual(T('page.select_busy'), 'page.select_busy', '鍵に対応する文が辞書にある');
    await h.poll(cs.st('A', { select_id: 0, name: null }));
    assert.equal(e['select-busy'].hidden, true, '待っていない間は出ない');
    e['btn-pick'].click(); await h.settle();
    assert.equal(e['select-busy'].hidden, false, '曲を選んだ後、状態が変わるまでの間');
    assert.equal(e['btn-pick'].disabled, true);
    await h.replyPost('api/pick');
    await h.poll(cs.st('S', { select_id: 7, name: 'song' }));
    assert.equal(e['select-busy'].hidden, true, '状態が変わったら消える');
    e['btn-start'].click(); await h.settle();
    assert.equal(e['select-busy'].hidden, false, '分離を始める返事を待つ間');
    assert.equal(e['btn-start'].disabled, true);
    await h.replyPost('api/start');
    await h.poll(cs.st('B', { job: 3, progress: prog({ bar: 0 }) }));
    assert.deepEqual(h.visible(), ['screen-wait']);
  } finally { h.ui.destroy(); h.core.dispose(); }
});

test('D-4 待ち画面: 割合がまだ 0 の間（用意している間・最初の区切りの前）は、止まった 0% でなく流れる帯。割合が出たら帯は割合に合う', async () => {
  const h = await bootUi();
  try {
    const e = h.els;
    await h.poll(cs.st('B', { job: 1, name: 'song', progress: prog({ bar: 0, text: '準備しています', remaining_text: null }) }));
    assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'true');
    assert.equal(e['wait-bar-fill'].style.width, '');
    assert.equal(e['wait-percent'].hidden, true);
    assert.equal(e['wait-text'].textContent, '準備しています');
    assert.equal(e['wait-elapsed'].hidden, false, '経過の時間は出し続ける');
    await h.poll(cs.st('B', { job: 1, progress: prog({ bar: 0.02 }) }));
    assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'false');
    assert.equal(e['wait-bar-fill'].style.width, '2%');
    assert.equal(e['wait-percent'].textContent, '2%');
    await h.poll(cs.st('B', { job: 1, progress: prog({ bar: 1 }) }));
    assert.equal(e['wait-bar-fill'].style.width, '100%');
    assert.equal(e['wait-bar'].getAttribute('data-indeterminate'), 'false');
  } finally { h.ui.destroy(); h.core.dispose(); }
});
