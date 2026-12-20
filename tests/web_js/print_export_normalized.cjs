// 標準入力の JSON（親の状態の返事）を、ui_core.js の normalize に通した結果を JSON で出す
// （pytest が、Python の側の本物の snapshot を画面の芯が読めるかを見る。P2-2 C3）。
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const Core = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'ui_core.js'));
const reply = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(Core.normalize(reply)));
