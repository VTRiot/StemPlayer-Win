// 試験の道具（P2-5 段 D）: app/web/ui_core.js の保存の数と範囲を JSON で出す（pytest が config/default.toml・app/memory.py と突き合わせる）。
// 引数 1 つ目: 範囲の探りに使う値の JSON 配列（pytest が app/memory.py の範囲の外側・内側から作る）。
// 出力: DEFAULTS（保存の 3 つ）・MASTER・各値を芯の normalize（親の返事の memory の検査）に通した時に残るか。
'use strict';
const path = require('node:path');
const Core = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'ui_core.js'));

const probes = JSON.parse(process.argv[2] || '[]');
const KEY = 'a'.repeat(64);
function kept(v, where) {
  const memory = where === 'gain'
    ? { key: KEY, song: { gains: { vocals: v } } }
    : { key: KEY, prefs: { master: v } };
  const n = Core.normalize({ state: 'A', memory });
  if (!n || !n.memory) return false;
  return where === 'gain'
    ? !!(n.memory.song && n.memory.song.gains && n.memory.song.gains.vocals === v)
    : n.memory.prefs.master === v;
}
const d = Core.DEFAULTS;
process.stdout.write(JSON.stringify({
  defaults: { memoryEndMarginSec: d.memoryEndMarginSec, memoryPositionIntervalSec: d.memoryPositionIntervalSec, memoryDebounceSec: d.memoryDebounceSec },
  master: Core.MASTER,
  gainKept: probes.map(function (v) { return kept(v, 'gain'); }),
  masterKept: probes.map(function (v) { return kept(v, 'master'); }),
}));
