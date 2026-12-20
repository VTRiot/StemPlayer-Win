// 試験の道具: app/web/ui_core.js の既定の数と名前を JSON で出す（pytest が config/default.toml・stemcore と突き合わせる）。
'use strict';
const path = require('node:path');
const Core = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'ui_core.js'));
process.stdout.write(JSON.stringify({ defaults: Core.DEFAULTS, parts: Core.PARTS }));
