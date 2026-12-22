'use strict';
// H96: メモリの上限が効く事を見る試験（tests/test_node_guard.py）の、わざと確保し続ける台本。
// ヒープの外の配列（Float32Array）を確保し続ける。
// 保険（この台本の側）:
//  - 上限を掛けた入口（tests/node_guard.py の run_node）が付ける印が無ければ、何も確保せずに終わる（上限なしでは回さない）
//  - 確保の合計が STEMPLAYER_HOG_SELF_CAP_BYTES（上限の数倍）に達したら自分で終わる（終了コード 3 = 上限が効かなかった）
//  - STEMPLAYER_HOG_MAX_SEC 秒たったら自分で終わる（終了コード 6）
// 使い方: node hog_alloc.cjs direct   （自分が確保する）
//         node hog_alloc.cjs parent   （子の node を起こして、子に確保させる。孫まで上限が効く事を見る）
const { spawnSync } = require('node:child_process');

function refuse(why) {
  console.error('hog_alloc: refuse: ' + why);
  process.exit(4);
}

if (process.env.STEMPLAYER_NODE_LIMIT_ON !== '1') refuse('メモリの上限を掛けた入口から起こされていない');
const selfCap = Number(process.env.STEMPLAYER_HOG_SELF_CAP_BYTES);
const maxSec = Number(process.env.STEMPLAYER_HOG_MAX_SEC);
const chunkBytes = Number(process.env.STEMPLAYER_HOG_CHUNK_BYTES);
if (!(selfCap > 0 && maxSec > 0 && chunkBytes > 0)) refuse('保険の値（SELF_CAP・MAX_SEC・CHUNK）が足りない');

const mode = process.argv[2] || 'direct';
if (mode === 'parent') {
  const r = spawnSync(process.execPath, [__filename, 'direct'], { stdio: 'inherit', env: process.env, timeout: maxSec * 1000 });
  process.exit(r.status === null ? 5 : r.status);
}

const keep = [];
let total = 0;
const t0 = Date.now();
for (;;) {
  if (total >= selfCap) {
    console.error('hog_alloc: SELF-CAP reached: ' + total);
    process.exit(3);
  }
  if ((Date.now() - t0) / 1000 > maxSec) {
    console.error('hog_alloc: MAX-SEC reached: ' + total);
    process.exit(6);
  }
  keep.push(new Float32Array(chunkBytes / 4));
  total += chunkBytes;
}
