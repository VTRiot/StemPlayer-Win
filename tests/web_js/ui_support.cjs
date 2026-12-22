// 窓なしの試験の道具（M3-B3b）。app/web/index.html を読んで、id の付いた部品だけの小さな DOM の模型を作り、
// app/web/ui.js を、芯（ui_core.js。本物）・配信口の模型・音の部品の模型とつないで動かす。
// 模型の前提（実機と同じとは限らない。見た目・ドロップ・実物のブラウザは M3-B4 の実機の確認）:
//   - 無効（disabled）のボタンは、押しても click の知らせが出ない（ブラウザと同じ決まり）
//   - hidden は属性の真偽。見た目（CSS）は見ない
//   - requestAnimationFrame は、試験が 1 フレームずつ進める
// 変異試験は、環境変数 STEMPLAYER_UI_PATH で ui.js の置き場を差し替える。
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const cs = require('./core_support.cjs');

const WEB = path.resolve(__dirname, '..', '..', 'app', 'web');
const UI_PATH = process.env.STEMPLAYER_UI_PATH || path.join(WEB, 'ui.js');
const Ui = require(UI_PATH);
// 画面の文字は、配信口が辞書から入れて出す（app/server.py の render_index）。配信口を通らないこの模型には、
// 入れ替え済みの index.html を環境変数 STEMPLAYER_INDEX_HTML で渡す（tests/test_web_ui.py の run_ui_suite が作る）。
// 元の index.html を直に読むと、文字が空のまま（印だけ）になり、文字を見る試験の意味が無くなるので、渡されなければ落とす。
const INDEX_PATH = process.env.STEMPLAYER_INDEX_HTML;
if (!INDEX_PATH) throw new Error('STEMPLAYER_INDEX_HTML が無い（配信口が出す index.html を渡す。tests/test_web_ui.py の run_ui_suite を通す）');
const HTML = fs.readFileSync(INDEX_PATH, 'utf8');
// index.html に埋まっている辞書の全部（鍵 → 文）。JavaScript が実機で読むのと同じ道（id="i18n-catalog" の script の中身）
function catalogText(html) {
  const m = /<script type="application\/json" id="i18n-catalog">([\s\S]*?)<\/script>/.exec(html);
  return m ? m[1] : '';
}
const CATALOG = JSON.parse(catalogText(HTML) || '{}');

class FakeEl {
  constructor(id, tag, attrs) {
    this.id = id; this.tag = tag; this.attrs = Object.assign({}, attrs);
    this.hidden = Object.prototype.hasOwnProperty.call(attrs, 'hidden');
    this.disabled = Object.prototype.hasOwnProperty.call(attrs, 'disabled');
    this.max = attrs.max !== undefined ? attrs.max : '';
    this.min = attrs.min !== undefined ? attrs.min : '';
    this.step = attrs.step !== undefined ? attrs.step : '';
    this.value = attrs.value !== undefined ? attrs.value : '';
    this.textContent = '';
    this.style = {};
    this.listeners = {};
    this.children = [];       // ui.js が作る要素（分離済みの曲の行）の入れ物。HTML から拾った部品は空のまま
    this.className = attrs.class !== undefined ? attrs.class : '';
  }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...nodes) { this.children = nodes; }
  // 子孫を深さ優先で全部（試験が行の中の部品を探す）
  descendants() { const out = []; const walk = (n) => n.children.forEach((c) => { out.push(c); walk(c); }); walk(this); return out; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter((f) => f !== fn); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; }
  fire(t, ev) { (this.listeners[t] || []).slice().forEach((f) => f(ev || {})); }
  click() { if (this.disabled || this.hidden) return false; this.fire('click'); return true; }
}

// index.html から、id の付いたタグを全部拾う（属性の形は "k=\"v\"" と、値の無い属性だけ）
function parseHtml(html) {
  const els = {};
  const tagRe = /<([a-zA-Z0-9]+)((?:\s+[^<>]*?)?)\s*\/?>/g;
  let m;
  while ((m = tagRe.exec(html)) !== null) {
    const attrs = {};
    const aRe = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*"([^"]*)")?/g;
    let a;
    while ((a = aRe.exec(m[2])) !== null) attrs[a[1]] = a[2] === undefined ? '' : a[2];
    if (attrs.id) els[attrs.id] = new FakeEl(attrs.id, m[1], attrs);
  }
  // 辞書の script は、実機では textContent で読む。模型にも、埋まっている中身を持たせる
  if (els['i18n-catalog']) els['i18n-catalog'].textContent = catalogText(html);
  return els;
}

class FakeRaf {
  constructor() { this.q = new Map(); this.next = 1; }
  raf(fn) { const id = this.next++; this.q.set(id, fn); return id; }
  caf(id) { this.q.delete(id); }
  get pending() { return this.q.size; }
  frame() { const items = Array.from(this.q.entries()); this.q.clear(); items.forEach(([, fn]) => fn(0)); }
}

// 芯の試験の boot（本物の ui_core.js・模型の配信口と音の部品）に、画面をつなぐ
async function bootUi(opts) {
  // 芯へは、配信口が出した index.html に埋まっている辞書を渡す。画面（ui.js）は、同じ辞書を doc の i18n-catalog の script から自分で読む（実機と同じ道）
  const h = await cs.boot(Object.assign({}, opts, { texts: CATALOG }));
  const els = parseHtml(HTML);
  const doc = { getElementById: (id) => els[id] || null, createElement: (tag) => new FakeEl('', tag, {}) };
  const raf = new FakeRaf();
  const ui =Ui.createUi({ document: doc, core: h.core, StemCore: cs.Core, raf: raf.raf.bind(raf), caf: raf.caf.bind(raf) });
  h.els = els; h.raf = raf; h.ui = ui;
  // いま見えている部分（screen-*）の id の一覧
  h.visible = () => Object.keys(els).filter((id) => id.startsWith('screen-') && !els[id].hidden);
  return h;
}

// 製品の入口 Ui.boot() を通して、芯と画面を作る。本番と同じく、Ui.boot が StemCore.create を呼び、
// その引数に config は無い。足すのは、配信口・読み込み・時計・音の部品の模型だけ（config の鍵は足さない・消さない）。
// 返す h は bootUi と同じ形（els・raf・ui・visible）に、created（Ui.boot が create へ渡した引数）と forwarded（本物の芯へ渡した引数）を足した物
async function bootUiProduct(opts) {
  const els = parseHtml(HTML);
  const raf = new FakeRaf();
  const created = [];
  const forwarded = [];
  const warns = [];
  let booted = null;
  const h = await cs.boot(Object.assign({}, opts, {
    texts: CATALOG,
    createCore: (inject) => {
      const StemCore = Object.assign({}, cs.Core, {
        create(o) {
          created.push(o);
          const f = Object.assign({}, o, { fetchFn: inject.fetchFn, loader: inject.loader, timers: inject.timers,
                                           AbortController: inject.AbortController, createMixer: inject.createMixer });
          forwarded.push(f);
          return cs.Core.create(f);
        },
      });
      booted = Ui.boot({
        document: { getElementById: (id) => els[id] || null, createElement: (tag) => new FakeEl('', tag, {}) }, StemCore,
        location: { pathname: cs.BASE + 'app/index.html' }, console: { warn: (...a) => warns.push(a) },
        requestAnimationFrame: raf.raf.bind(raf), cancelAnimationFrame: raf.caf.bind(raf),
      });
      return booted.core;
    },
  }));
  h.els = els; h.raf = raf; h.ui = booted.ui; h.created = created; h.forwarded = forwarded; h.uiWarns = warns;
  h.visible = () => Object.keys(els).filter((id) => id.startsWith('screen-') && !els[id].hidden);
  return h;
}

module.exports = { Ui, HTML, CATALOG, WEB, parseHtml, FakeEl, FakeRaf, bootUi, bootUiProduct, cs };
