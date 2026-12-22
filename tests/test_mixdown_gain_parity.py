"""書き出しの倍率が、画面（app/web/ui_core.js）が鳴らす倍率と同じ事の突き合わせ（P2-2 B1・受け入れ条件 2）。窓も画面も出さない。

見る物:
- 本物の ui_core.js を模型の部品で動かし、音の部品（setGain・setMasterGain）へ渡った倍率を取る（Python 側の式の写しとは比べない）
- その倍率と、stemcore/mixdown.py の part_amps・master_amp が同じ（位置の組を何通りか。ミュート・全体が 100% を超える場合を含む）
- 書き出した WAV が、JS の倍率で混ぜた物と同じ（芯の混ぜが、倍率を正しく掛けている）
- 全体の音量の範囲と 100% の定数（MASTER_*）・乗数の既定が、画面と同じ
見ていない物: 実機の Web Audio の出力（実機で聞く）。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

import mixdown_support as ms
import node_guard
import support
from stemcore import config, mixdown

JS_DIR = Path(__file__).resolve().parent / "web_js"
NODE = shutil.which("node")
AMP_TOL = 1e-12  # JS の Math.pow と Python の ** の最後の桁の差を許す幅（値の違いを見逃さない小ささ。両方 IEEE 倍精度）

PARTS = mixdown.STEM_NAMES


def _case(gains=None, muted=None, master=1.0) -> dict:
    g = {n: 1.0 for n in PARTS}
    g.update(gains or {})
    m = {n: False for n in PARTS}
    m.update(muted or {})
    return {"gains": g, "muted": m, "master": master}


CASES = [
    _case(),                                                                        # 全部 100%・全体 100%
    _case({n: 0.5 for n in PARTS}),                                                 # 半分
    _case({"vocals": 0.0}),                                                         # 位置 0
    _case({"vocals": 0.3, "drums": 0.6, "bass": 0.9, "other": 1.0}, master=0.5),    # パートごとに違う・全体は 100% 未満
    _case(master=0.0),                                                              # 全体 0
    _case(master=1.5),                                                              # 全体が 100% を超える（位置そのまま）
    _case(master=2.0),                                                              # 全体の上限
    _case({"vocals": 0.7}, {"vocals": True}),                                       # ミュート（位置は残る）
    _case({"drums": 0.5}, {n: True for n in PARTS}, master=2.0),                    # 全部ミュート・全体 200%
    _case({"bass": 0.25, "other": 0.75}, {"other": True}, master=1.25),             # 混在
]


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。画面の倍率との突き合わせは未実施")
    return NODE


@pytest.fixture(scope="module")
def js(node_exe):
    """本物の ui_core.js が各場合で出した倍率（1 回だけ回す）。"""
    w = config.load()["web"]
    core_cfg = {k: w[k] for k in ("state_timeout_sec", "state_fail_limit", "post_timeout_sec", "poll_interval_sec",
                                  "gain_curve_power")}
    env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(core_cfg), STEMPLAYER_AMPS_CASES=json.dumps(CASES))
    proc = node_guard.run_node([node_exe, str(JS_DIR / "print_core_amps.cjs")], capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=support.tcfg()["web_node_timeout_sec"])
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _expected_amps(case: dict) -> tuple[dict, float]:
    spec = mixdown.parse_mix(case)
    power = config.load()["web"]["gain_curve_power"]
    return mixdown.part_amps(spec, power), mixdown.master_amp(spec.master, power)


def test_master_range_and_default_power_match_ui_core(js):
    """全体の音量の範囲（最小・最大・100%）と、乗数の既定が、画面（ui_core.js）と同じ。パートの位置の範囲（0〜1）は、ここでは比べない
    （倍率の食い違いは、下の test_amps_match_ui_core が場合の組で見る）。"""
    assert js["master"] == {"min": mixdown.MASTER_MIN, "max": mixdown.MASTER_MAX, "unity": mixdown.MASTER_UNITY}
    assert js["defaultPower"] == config.load()["web"]["gain_curve_power"]


@pytest.mark.parametrize("which", ["explicit", "byDefault"])
def test_amps_match_ui_core(js, which):
    """Python の倍率が、本物の ui_core.js が音の部品へ渡した倍率と同じ（受け入れ条件 2）。
    explicit は config の乗数を渡した芯、byDefault は config を渡さない芯（製品の Ui.boot と同じ）。"""
    assert len(js[which]) == len(CASES)
    for case, got in zip(CASES, js[which]):
        parts, master = _expected_amps(case)
        for n in PARTS:
            assert got["parts"][n] == pytest.approx(parts[n], abs=AMP_TOL, rel=0), (which, case, n)
        assert got["master"] == pytest.approx(master, abs=AMP_TOL, rel=0), (which, case)


def test_the_cases_cover_the_branches():
    """場合の組が、効きを見分けられる広さ: ミュートあり・全体が 100% を超える・位置 0 を含み、倍率が 1 通りでない。"""
    assert any(any(c["muted"].values()) for c in CASES)
    assert any(c["master"] > mixdown.MASTER_UNITY for c in CASES)
    assert any(c["master"] < mixdown.MASTER_UNITY for c in CASES)
    assert any(0.0 in c["gains"].values() for c in CASES)
    assert len({tuple(sorted(_expected_amps(c)[0].items())) for c in CASES}) > 5


def test_exported_wav_equals_mix_by_ui_core_amps(js, tmp_path):
    """書き出した WAV が、画面の倍率（JS が出した値）で混ぜた物と同じ。倍率の食い違いは、信号の大きさ（約 0.2）に対して
    16 bit の 1 段（約 3e-5）より十分大きい差になる。±1.0 を超える場合は切り落とした値と比べる（端は 1 段まで許す）。"""
    cfg = ms.export_cfg()
    tol = 2.0 ** -(cfg["export"]["wav_bits"] - 1) + support.tcfg()["export_float_slack"]
    stems = ms.make_stems(tmp_path / "stems")
    assert any(np.abs(ms.reference_mix(stems, {n: 1.0 for n in PARTS}, 1.0)).max() * c["master"] > 1.0 for c in CASES), \
        "切り落としの場合が 1 つも無い（試験の信号が小さすぎる）"
    for i, (case, got) in enumerate(zip(CASES, js["explicit"])):
        dest = tmp_path / f"case{i}.wav"
        out = mixdown.export_mix(tmp_path / "stems", dest, mixdown.FORMAT_WAV, mixdown.parse_mix(case),
                                 cancel=ms.CancelFlag(), config=cfg)
        ref = ms.reference_mix(stems, got["parts"], got["master"])
        expected = np.clip(ref, -1.0, 1.0)
        diff = float(np.abs(ms.read_wav(dest) - expected).max())
        assert diff <= tol, (i, case, diff)
        assert out.clipped == bool(np.abs(ref).max() > 1.0), (i, case)
