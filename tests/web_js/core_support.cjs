// 窓なしの試験の道具（M3-B3a）。app/web/ui_core.js を node で読み、配信口・音の部品・時計の模型を渡して動かす。
//
// 模型の前提（実機と同じとは限らない。実機の確認は M3-B4）:
//   - 時計は手で進める（本物のタイマーで待たない）。進めるたびに、動ける物が全部動き終わるまで待つ
//   - 配信口は、要求を溜めておき、試験が 1 件ずつ答える（返事の順番・時間切れ・つながらない、を試験が決める）
//   - 音の部品は、呼ばれた順を記録する（本物の loader.js・mixer.js の試験は test_loader.cjs・test_mixer.cjs）
// 決まった数は、pytest が環境変数 STEMPLAYER_CORE_CFG（JSON）で渡す（config/default.toml の [web] から）。
// 変異試験は、環境変数 STEMPLAYER_CORE_PATH で ui_core.js の置き場を差し替える。
'use strict';

const path = require('node:path');
const Mixer = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'mixer.js'));   // 区間の決まりは本物の Transport を使う

const CORE_PATH = process.env.STEMPLAYER_CORE_PATH
  || path.resolve(__dirname, '..', '..', 'app', 'web', 'ui_core.js');
const Core = require(CORE_PATH);

function cfg() {
  const raw = process.env.STEMPLAYER_CORE_CFG;
  if (!raw) throw new Error('STEMPLAYER_CORE_CFG が無い（pytest から回す）');
  return JSON.parse(raw);
}

// 辞書（鍵 → 文）。実機では index.html に埋まった物を画面が読む。芯の試験では、pytest が辞書を JSON のファイルに書き、
// 環境変数 STEMPLAYER_CATALOG_JSON でその置き場を渡す（JS は toml を読めない）。渡されなければ落とす（鍵の名前のままで通る事故を避ける）
function catalog() {
  const p = process.env.STEMPLAYER_CATALOG_JSON;
  if (!p) throw new Error('STEMPLAYER_CATALOG_JSON が無い（pytest から回す）');
  return JSON.parse(require('node:fs').readFileSync(p, 'utf8'));
}

// 直す前（M7-dict の前）に ui_core.js へ直に書いてあった画面の文。物差し（tests/data/before_texts.json の js_literals と同じ字）。
// 辞書から引いた文が、同じ場面で同じ字になっているかを、これと比べる
const JA = Object.freeze({
  offline: 'アプリと通信できません。アプリを開き直してください',
  fatal: '分離の処理を止められませんでした。アプリを開き直してください',
  cancelling: '中止しています',
  loading: '読み込んでいます',
  load_not_found: '音のデータが見つかりませんでした。もう一度曲を選んでください',
  load_http: '音のデータを読み込めませんでした（アプリの返事が正しくありません）',
  load_network: '音のデータを読み込めませんでした（通信が途中で切れました）',
  load_bad_data: '音のデータが壊れていて読み込めませんでした',
  load_other: '音を準備できませんでした',
});
// 読み込みの失敗の kind から原因文（直す前の messageForKind と同じ規則: 表に無い kind は load_other）
function jaForKind(kind) {
  const m = Object.prototype.hasOwnProperty.call(JA, 'load_' + kind) ? JA['load_' + kind] : undefined;
  return typeof m === 'string' ? m : JA.load_other;
}

const BASE = '/tok/';
const flush = () => new Promise((r) => setImmediate(r));
async function settle() { for (let i = 0; i < 3; i++) await flush(); }

class FakeTimers {
  constructor() { this.now = 0; this.list = []; this.nextId = 1; }
  setTimeout(fn, ms) { const id = this.nextId++; this.list.push({ id, at: this.now + ms, fn }); return id; }
  clearTimeout(id) { this.list = this.list.filter((t) => t.id !== id); }
  async advance(ms) {
    const target = this.now + ms;
    await settle();
    for (;;) {
      const due = this.list.filter((t) => t.at <= target).sort((a, b) => a.at - b.at || a.id - b.id)[0];
      if (!due) break;
      this.list = this.list.filter((t) => t !== due);
      this.now = Math.max(this.now, due.at);
      due.fn();
      await settle();
    }
    this.now = target;
    await settle();
  }
}

class FakeNet {
  constructor() { this.reqs = []; }
  fetch(url, init) {
    return new Promise((resolve, reject) => {
      const r = { url, path: url.startsWith(BASE) ? url.slice(BASE.length) : url, method: init.method || 'GET',
                  body: init.body ? JSON.parse(init.body) : null, done: false, aborted: false };
      r.reply = (obj, status) => {
        if (r.done) return; r.done = true; const s = status || 200;
        resolve({ ok: s >= 200 && s < 300, status: s, json: async () => obj });
      };
      r.badJson = () => { if (r.done) return; r.done = true; resolve({ ok: true, status: 200, json: async () => { throw new SyntaxError('x'); } }); };
      r.fail = () => { if (r.done) return; r.done = true; reject(new TypeError('network')); };
      if (init.signal) {
        init.signal.addEventListener('abort', () => {
          if (r.done) return; r.done = true; r.aborted = true;
          reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
        });
      }
      this.reqs.push(r);
    });
  }
  pending(p) { return this.reqs.filter((r) => !r.done && (p === undefined || r.path === p)); }
  all(p) { return this.reqs.filter((r) => p === undefined || r.path === p); }
}

function loadErr(kind, message) {
  const e = new Error(message || ('TECH-' + kind));
  e.kind = kind; e.isNotFound = kind === 'not_found'; e.isCancelled = kind === 'cancelled';
  return e;
}

class FakeLoader {
  constructor(log) { this.log = log; this.calls = []; this.ignoreAbort = false; }
  loadStems(o) {
    this.log.push('loadStems:' + o.job);
    return new Promise((resolve, reject) => {
      const c = { job: o.job, base: o.base, signal: o.signal, settled: false };
      c.ok = (loaded) => { c.settled = true; resolve(loaded || fakeLoaded()); };
      c.fail = (err) => { c.settled = true; reject(err); };
      if (o.signal) {
        o.signal.addEventListener('abort', () => {
          if (!this.ignoreAbort && !c.settled) { c.settled = true; reject(loadErr('cancelled')); }
        });
      }
      this.calls.push(c);
    });
  }
}

function fakeLoaded(rate) { const sr = rate || 44100; return { buffer: {}, frames: sr * 3, sampleRate: sr, meta: {} }; }

class FakeMixer {
  constructor(rate, opts, log) {
    this.rate = rate; this.opts = opts; this.log = log; this.state = 'empty'; this.pos = 0;
    this.gains = {}; this.calls = []; this.throwOnSetSource = false;
    // 区間と繰り返しの決まり（置き方・後から置いた方を受ける・最小の長さ・曲を替えると消える・繰り返しは残る）は、本物の Transport をそのまま使う。
    // 模型は、いまの位置（this.pos）をフレームにして渡すのと、操作の後に 'section' を知らせるのだけ（本物の StemMixer._sectionOp と同じ）。
    // 再生中の音の側の合わせ（戻りの予定）は、模型では何もしない（test_mixer_loop.cjs の物）。this.calls には記録する
    this.tp = new Mixer.Transport(rate, 0, {});
  }
  _c(n, ...a) { this.calls.push([n, ...a]); }
  _emit(reason) { if (this.opts && this.opts.onStateChange) this.opts.onStateChange(this.state, reason); }
  setSource(l) {
    this._c('setSource'); this.log.push('setSource');
    if (this.throwOnSetSource) throw new Error('rate_mismatch');
    this.state = 'stopped'; this.pos = 0;
    this.tp.load(l && Number.isInteger(l.frames) && l.frames > 0 ? l.frames : this.rate * 3);
    this._emit('source');
  }
  clear() { this._c('clear'); this.log.push('clear'); this.state = 'empty'; this.pos = 0; this.tp.clear(); this._emit('clear'); }
  setRepeat(on) { this._c('setRepeat', on); this.tp.setRepeat(on, 0); this._emit('section'); }
  setMarkA() { this._c('setMarkA'); this.tp.setMarkA(Math.round(this.pos * this.rate), 0); this._emit('section'); }
  setMarkB() { this._c('setMarkB'); this.tp.setMarkB(Math.round(this.pos * this.rate), 0); this._emit('section'); }
  clearSection() { this._c('clearSection'); this.tp.clearSection(0); this._emit('section'); }
  sectionInfo() { return this.tp.sectionInfo(); }
  play() { this._c('play'); if (this.state === 'empty') throw Object.assign(new Error('no_source'), { code: 'no_source' });
    if (this.state === 'playing') return false; this.state = 'playing'; this._emit('play'); return true; }
  pause() { this._c('pause'); if (this.state !== 'playing') return false; this.state = 'paused'; this._emit('pause'); return true; }
  stop() { this._c('stop'); if (this.state === 'empty') return false; this.state = 'stopped'; this.pos = 0; this._emit('stop'); return true; }
  seekSeconds(s) { this._c('seekSeconds', s); if (this.state === 'empty') throw Object.assign(new Error('no_source'), { code: 'no_source' }); this.pos = s; }
  setGain(p, v) { this._c('setGain', p, v); if (this.throwOnSetGain) throw new Error('setGain_failed'); this.gains[p] = v; }
  setMasterGain(v) { this._c('setMasterGain', v); if (this.throwOnSetMaster) throw new Error('setMaster_failed'); this.master = v; }
  positionSeconds() { return this.pos; }
}

// 親の返事を作る（既定は「選んだ」）
function st(state, extra) {
  return Object.assign({ state, job: null, select_id: 1, name: 'song', error: null, notice: null, progress: null },
                       extra || {});
}

// 書き出しの状態 export の返事（計画 2-2 節「状態の返事に足す形」。既定は何も始めていない idle）。extra で上書きする
function exs(extra) {
  return Object.assign({ seq: 0, status: 'idle', job: null, destination: null, progress: null, result: null, error: null,
                         reason: null }, extra || {});
}
// 機能の口の返事 features（open が偽なら reason は既定で 'locked'）
function feat(open, reason) {
  return { export: { open, reason: open ? null : (reason === undefined ? 'locked' : reason) } };
}

async function boot(opts) {
  const o = opts || {};
  const log = [];
  const timers = new FakeTimers();
  const net = new FakeNet();
  const loader = new FakeLoader(log);
  const mixers = [];
  const warns = [];
  // 音量の曲線の乗数 config の渡し方（試験が黙って差し替えない。3 通りだけ）:
  //   - o に config の鍵が無い: 既存の試験は値の受け渡しを見る物なので、曲線なし（乗数 1）を渡す
  //   - o に config の鍵がある（undefined も）: その値をそのまま渡す（undefined を渡しても 1 に差し替えない）
  //   - o.omitConfig === true: Core.create の引数に config の鍵ごと渡さない（製品の Ui.boot と同じ）
  // 優先の順（実装 `if (!o.omitConfig) ...` のとおり。判定は「真と評価されるか」で、=== true ではない）:
  //   1. o.omitConfig が真と評価される（true・1・'x' など）→ o に config の鍵が在っても渡さない（省略が最優先）
  //   2. 偽と評価される（未指定・false・0・null・undefined）で、o に自前の config の鍵が在る → その値をそのまま渡す
  //   3. 偽と評価されて、config の鍵が無い → 乗数 1 の config を足す
  // 適用の範囲: 上の組み立ては coreOpts（Core.create 用の引数）の話。o.createCore を使うとき、組み立てた coreOpts は createCore のコールバックへ渡る。
  //   bootUiProduct（ui_support.cjs）はそこから模型（fetchFn・loader・timers・AbortController・createMixer の 5 つ）だけを採り、config は採らない
  //   ＝この config は、製品の入口 Ui.boot が作る本物の芯へは届かない（本物の芯は config を渡されず、芯の既定の乗数が効く）
  const coreOpts = {
    base: BASE, fetchFn: net.fetch.bind(net), loader, timers, AbortController,
    texts: o.texts !== undefined ? o.texts : catalog(),
    createMixer: (rate, mopts) => {
      const m = new FakeMixer(rate, mopts, log); mixers.push(m);
      if (o.onMixerMade) o.onMixerMade(m, mixers.length - 1);   // 試験が、部品の用意の途中で投げさせるために使う
      return m;
    },
    onWarn: (...a) => warns.push(a),
  };
  if (!o.omitConfig) coreOpts.config = Object.prototype.hasOwnProperty.call(o, 'config') ? o.config : { gainCurvePower: 1 };
  // o.createCore: 芯を作る所を試験が受け持つ（製品の入口 Ui.boot が StemCore.create を呼ぶ道を通すため）。受け取るのは上の模型の一式。
  // 作って、動かし始めた（run 済みの）芯を返す。boot はもう一度 run しない
  const core = o.createCore ? o.createCore(coreOpts) : Core.create(coreOpts);
  const c = cfg();
  const h = {
    core, log, timers, net, loader, mixers, warns, cfg: c,
    stateMs: c.state_timeout_sec * 1000, postMs: c.post_timeout_sec * 1000, pollMs: c.poll_interval_sec * 1000,
    failLimit: c.state_fail_limit,
    view: () => core.getView(),
    settle,
    advance: (ms) => timers.advance(ms),
    queries: () => net.pending('api/state'),
    // 1 件ずつ送っている決まりの検査を、答えるたびに行う
    _inv() { const n = net.pending('api/state').length; if (n > 1) throw new Error('問い合わせが同時に ' + n + ' 件'); },
    async answer(obj, status) {
      const q = net.pending('api/state');
      if (q.length !== 1) throw new Error('答える問い合わせが ' + q.length + ' 件');
      q[0].reply(obj, status); await settle(); h._inv();
    },
    // 次の問い合わせが出るまで時計を進め、答える
    async poll(obj) {
      if (net.pending('api/state').length === 0) await timers.advance(h.pollMs);
      await h.answer(obj);
    },
    // 時間切れ・つながらない・形の悪い返事を 1 件起こす
    async timeoutOne() {
      if (net.pending('api/state').length === 0) await timers.advance(h.pollMs);
      await timers.advance(h.stateMs); h._inv();
    },
    async failOne(kind) {
      if (net.pending('api/state').length === 0) await timers.advance(h.pollMs);
      const q = net.pending('api/state')[0];
      if (kind === 'network') q.fail(); else if (kind === 'http') q.reply({}, 500); else if (kind === 'json') q.badJson();
      else q.reply(kind); // 形の悪い中身
      await settle(); h._inv();
    },
    posts: (p) => net.all(p).filter((r) => r.method === 'POST'),
    async replyPost(p, obj) {
      const q = net.pending(p); if (q.length !== 1) throw new Error(p + ' の未返事が ' + q.length + ' 件');
      q[0].reply(obj || { accepted: true }); await settle();
    },
    // D → 読み込み成功 → 済んだを返す → R → メイン画面、まで進める
    async goMain(job, rate) {
      await h.poll(st('D', { job }));
      const call = loader.calls.filter((x) => x.job === job && !x.settled)[0];
      if (!call) throw new Error('読み込みが始まっていない');
      call.ok(fakeLoaded(rate)); await settle();
      await h.replyPost('api/load_report');
      await h.poll(st('R', { job }));
      if (h.view().screen !== 'main') throw new Error('メイン画面にならない: ' + h.view().screen);
    },
  };
  if (!o.createCore) core.run();
  await settle(); h._inv();
  return h;
}

module.exports = { Core, cfg, BASE, boot, catalog, JA, jaForKind, st, exs, feat, loadErr, fakeLoaded, FakeMixer, FakeTimers, FakeNet, FakeLoader, settle };
