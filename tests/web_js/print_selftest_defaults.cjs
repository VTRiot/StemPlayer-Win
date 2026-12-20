// 試験の道具: app/web/selftest.js の既定の数を JSON で出す（pytest が config/default.toml の [selftest_web]・[selftest] と突き合わせる）
'use strict';
const path = require('node:path');
const ST = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'selftest.js'));
process.stdout.write(JSON.stringify({ defaults: ST.DEFAULTS, items: ST.ITEM_IDS, parts: ST.PARTS }));
