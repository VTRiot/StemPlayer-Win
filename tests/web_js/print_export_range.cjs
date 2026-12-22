// 画面の芯が、区間だけの書き出しで実際に送る export_start の本文を JSON で出す（pytest が Python の側の parse_range と突き合わせる。P2-4 B2）。
// 引数: <サンプルレート> <on|off>（選びの入・切）。区間は A = 1 秒・B = 2 秒。環境変数は test_web_core.py の run_core_suite と同じ。
'use strict';
const S = require('./core_support.cjs');

(async () => {
  const rate = Number(process.argv[2]);
  const on = process.argv[3] === 'on';
  const h = await S.boot();
  await h.goMain(5, rate);
  await h.poll(S.st('R', { job: 5, features: S.feat(true), export: S.exs({ job: 5, destination: { name: 'song.mp3', format: 'mp3' } }) }));
  h.core.openExport();
  h.core.seekSeconds(1); h.core.markA();
  h.core.seekSeconds(2); h.core.markB();
  if (on) h.core.setExportSection(true);
  h.core.exportStart();
  await h.settle();
  const sent = h.net.all().filter((r) => r.method === 'POST' && r.path === 'api/export_start');
  process.stdout.write(JSON.stringify(sent.map((r) => r.body)));
  h.core.dispose();
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
