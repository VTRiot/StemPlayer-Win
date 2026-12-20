// 試験の道具（P2-2 B1）: 本物の app/web/ui_core.js を、模型の部品（core_support.cjs）で動かし、
// 位置の組（4 パートの位置・ミュート・全体の位置）を入れたとき、音の部品へ渡った倍率を JSON で出す。
// pytest（tests/test_mixdown_gain_parity.py）が、Python の倍率（stemcore/mixdown.py）と突き合わせる。
// 入力: 環境変数 STEMPLAYER_AMPS_CASES（JSON。[{gains:{名前:位置}, muted:{名前:真偽}, master:位置}, ...]）と
//       STEMPLAYER_CORE_CFG（core_support.cjs が読む。pytest が渡す）。
// 出力: { master:{min,max,unity}, defaultPower, explicit:[...], byDefault:[...] }。各要素は { parts:{名前:倍率}, master:倍率 }。
//   explicit = config の乗数を渡して作った芯、byDefault = config を渡さず作った芯（製品の Ui.boot と同じ。芯の既定の乗数が効く）。
'use strict';
const { boot, Core, cfg } = require('./core_support.cjs');

async function ampsOf(c, o) {
  const h = await boot(Object.assign({ texts: {} }, o));
  await h.goMain(1);
  const mixer = h.mixers[0];
  Core.PARTS.forEach((p) => h.core.setGain(p, c.gains[p]));
  h.core.setMasterGain(c.master);
  // ミュートは位置を入れた後に切り替える（setGain はミュートを外すため）
  Core.PARTS.forEach((p) => { if (c.muted[p]) h.core.toggleMute(p); });
  const out = { parts: {}, master: mixer.master };
  Core.PARTS.forEach((p) => { out.parts[p] = mixer.gains[p]; });
  h.core.dispose();
  return out;
}

(async () => {
  const raw = process.env.STEMPLAYER_AMPS_CASES;
  if (!raw) throw new Error('STEMPLAYER_AMPS_CASES が無い（pytest から回す）');
  const cases = JSON.parse(raw);
  const power = cfg().gain_curve_power;
  const explicit = [];
  const byDefault = [];
  for (const c of cases) {
    explicit.push(await ampsOf(c, { config: { gainCurvePower: power } }));
    byDefault.push(await ampsOf(c, { omitConfig: true }));
  }
  process.stdout.write(JSON.stringify({ master: Core.MASTER, defaultPower: Core.DEFAULTS.gainCurvePower, explicit, byDefault }));
})().catch((e) => { process.stderr.write(String(e && e.stack || e) + '\n'); process.exit(1); });
