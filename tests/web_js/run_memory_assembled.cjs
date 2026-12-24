// 音量と位置の保存・復元（P2-5 段 E）の「組んだ通し」の台本。pytest（tests/test_memory_assembled.py）から、node_guard の入口で起こす。
// 本物: ui_core.js（STEMPLAYER_CORE_PATH で差し替え可）・node の本物の fetch（親へ 127.0.0.1 の本物の HTTP でつなぐ）・本物の時計。
// 模型: 音の部品（FakeMixer。seek・positionFrames を足す）と読み込み（置いた WAV の frames・sampleRate を返すだけ）。窓も音も出さない。
// 親との同期は、ファイルで行う: 段ごとに out/snap_<段>.json を書き、gate が真なら out/go_<段> が置かれるまで待つ。out/abort が置かれたら終わる。
// core_support.cjs は書き換えず、Core と FakeMixer と catalog だけを借りる（boot は使わない: 本物の通信・時計を使うため）。
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const S = require('./core_support.cjs');
const { Core, FakeMixer } = S;

const sc = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const calls = [];          // 部品が受けた呼び出し（全部の部品を通した順）
const mixers = [];
const warns = [];
const saves = [];          // api/memory_save の { req, status, res }（返事が届いた順）
let lastState = null;      // 親の最新の状態の返事の、使う項目
let curStep = 'start';

function out(name) { return path.join(sc.out, name); }
function write(name, obj) {
  const tmp = out(name + '.tmp');
  fs.writeFileSync(tmp, JSON.stringify(obj));
  fs.renameSync(tmp, out(name));
}
function bye(code) { try { core.dispose(); } catch (e) { /* 終わるだけ */ } process.exit(code); }
function aborted() { return fs.existsSync(out('abort')); }
async function until(pred, what) {
  const t0 = Date.now();
  for (;;) {
    if (pred()) return;
    if (aborted()) bye(4);
    if (Date.now() - t0 > sc.waitLimitSec * 1000) {
      write('snap_' + curStep + '.json', { error: 'timeout: ' + what, warns, saves, lastState, calls });
      bye(2);
    }
    await sleep(sc.pollMs);
  }
}

// 通信は本物の fetch。記録だけ付ける（返事は使い回さず、複製を読む）
async function loggedFetch(url, init) {
  const res = await globalThis.fetch(url, init);
  const rel = url.startsWith(sc.base) ? url.slice(sc.base.length) : url;
  if (rel === 'api/state' || rel === 'api/memory_save') {
    res.clone().text().then((t) => {
      let body = null;
      try { body = JSON.parse(t); } catch (e) { /* 形が悪い返事は null のまま */ }
      if (rel === 'api/state') {
        if (body && typeof body === 'object') lastState = { state: body.state, job: body.job, name: body.name, memory: body.memory };
      } else saves.push({ req: init && init.body ? JSON.parse(init.body) : null, status: res.status, res: body });
    });
  }
  return res;
}

const audio = sc.realMixer ? require('./support.cjs') : null;
const loader = { loadStems() {
  const buffer = audio ? audio.makeBuffer8(sc.frames, sc.rate) : {};
  return Promise.resolve({ buffer, frames: sc.frames, sampleRate: sc.rate, meta: {} });
} };
function createMixer(rate, mopts) {
  if (audio) return new audio.Mixer(new audio.FakeCtx(rate), mopts);
  const m = new FakeMixer(rate, mopts, []);
  const origC = m._c.bind(m);
  m._c = (n, ...a) => { origC(n, ...a); calls.push([n, ...a]); };
  m.seek = (f) => { m._c('seek', f); m.pos = f / m.rate; m._emit('seek'); };
  m.positionFrames = () => Math.round(m.pos * m.rate);
  mixers.push(m);
  return m;
}

const core = Core.create({
  base: sc.base, loader, createMixer, config: sc.config, texts: S.catalog(), fetchFn: loggedFetch,
  onWarn: (...a) => warns.push(a.map((x) => (x && x.message) || String(x))),
});

const accepted = () => saves.filter((s) => s.status === 200 && s.res && s.res.accepted === true).length;

async function main() {
  core.run();
  // 記録の区切りは、前の段の snap を書いた時。続けの合図（go_*）の後で区切ると、合図より先に開いた曲の呼び出しが落ちる（H105）
  let start = 0;
  for (const step of sc.steps) {
    curStep = step.name;
    if (step.wait) {
      await until(() => { const v = core.getView(); return v.screen === 'main' && v.job === step.wait.job && v.canPlay; },
                  'job ' + step.wait.job + ' が開かない');
    }
    const rets = [];
    for (const op of step.ops || []) rets.push(core[op[0]](...op.slice(1)));
    if (step.waitSaves !== undefined) await until(() => accepted() >= step.waitSaves, '保存の返事が ' + step.waitSaves + ' 件に届かない');
    if (step.quietSec) await sleep(step.quietSec * 1000);   // 「余計な保存が出ない」を見るための、短い決まった待ち（条件では待てない）
    const v = core.getView();
    const m = mixers.length ? mixers[mixers.length - 1] : null;
    write('snap_' + step.name + '.json', {
      step: step.name,
      view: { screen: v.screen, job: v.job, name: v.name, state: v.state, gains: v.gains, muted: v.muted, master: v.master,
              section: [v.sectionA, v.sectionB, v.sectionValid], seconds: core.getPosition().seconds,
              repeat: v.repeat, transport: v.transport, duration: v.duration },
      calls: calls.slice(start), rets,
      mixer: m ? { gains: m.gains, master: m.master, pos: m.pos, state: m.state } : null,
      saves: saves.slice(), lastState, warns: warns.slice(), mixersMade: mixers.length,
    });
    start = calls.length;
    if (step.gate) await until(() => fs.existsSync(out('go_' + step.name)), 'go_' + step.name + ' が来ない');
  }
  core.dispose();
  write('done', { ok: true });
  process.exit(0);
}

setTimeout(() => { write('deadline', { step: curStep }); process.exit(3); }, sc.deadlineSec * 1000);
main().catch((e) => { try { write('snap_' + curStep + '.json', { error: 'crash: ' + (e && e.stack || e) }); } catch (x) { /* 無視 */ } process.exit(5); });
