// 試験の道具: app/web の部品が持つ決まった値を JSON で出す（pytest が config/default.toml・stemcore と突き合わせる）。
'use strict';
const path = require('node:path');
const WEB = path.resolve(__dirname, '..', '..', 'app', 'web');
const Loader = require(path.join(WEB, 'loader.js'));
const Mixer = require(path.join(WEB, 'mixer.js'));
process.stdout.write(JSON.stringify({
  mixer_defaults: Mixer.DEFAULTS, mixer_parts: Mixer.PARTS, loader_parts: Loader.PARTS,
  gain_min: Mixer.GAIN_MIN, gain_max: Mixer.GAIN_MAX,
  mixer_speed_defaults: Mixer.SPEED_DEFAULTS, mixer_speed_unity: Mixer.SPEED_UNITY,
  mixer_prep_defaults: { timeoutSec: Mixer.STRETCH_PREP_DEFAULTS.timeoutSec },
  mixer_section_defaults: Mixer.Transport.SECTION_DEFAULTS,
  core_speed: require(path.join(WEB, 'ui_core.js')).SPEED,
}));
