// ui_core.js が持つ、書き出しの約束の名前を JSON で出す（pytest が Python の側の名前と突き合わせる。P2-2 B3a）。
'use strict';
const path = require('node:path');
const Core = require(path.resolve(__dirname, '..', '..', 'app', 'web', 'ui_core.js'));
process.stdout.write(JSON.stringify({
  formats: Core.EXPORT_FORMATS, statuses: Core.EXPORT_STATUSES, feature: Core.FEATURE_EXPORT, reasonLocked: Core.REASON_LOCKED,
  reasonDialogCancelled: Core.REASON_DIALOG_CANCELLED,
}));
