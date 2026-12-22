"""M4-B2a: 自己試験の画面の側（app/web/selftest.html・selftest.js）の窓なしの試験。

- test_selftest_web_js_suite: 判定の式と流れ（tests/web_js/test_selftest.cjs。node の試験の道具）
- 数字の突き合わせ: selftest.js の DEFAULTS が config/default.toml の [selftest_web]・[selftest] と同じ（JS は toml を読めない）
- ページ: 配信口が決める名前（[selftest] page）の画面の部品が app/web にあり、loader.js・mixer.js・selftest.js の順で読む

実機での S1 の合否は、窓つきの自己試験が測る。ここは「判定の式まで」。
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import pytest

import node_guard
import support
from stemcore import config

REPO = Path(__file__).resolve().parent.parent
JS_DIR = Path(__file__).resolve().parent / "web_js"
WEB_DIR = REPO / "app" / "web"
NODE = shutil.which("node")

# toml の名前 → JS の DEFAULTS の名前
WEB_KEYS = {
    "settle_sec": "settleSec", "start_capture_sec": "startCaptureSec", "capture_sec": "captureSec",
    "gain_stage_sec": "gainStageSec", "pause_wait_sec": "pauseWaitSec", "pause_recheck_sec": "pauseRecheckSec",
    "seek_wait_sec": "seekWaitSec", "min_run_sec": "minRunSec", "min_silent_sec": "minSilentSec",
    "min_paused_silent_sec": "minPausedSilentSec", "end_wait_sec": "endWaitSec", "end_poll_sec": "endPollSec",
    "end_tail_sec": "endTailSec", "min_end_tail_sec": "minEndTailSec", "end_lead_sec": "endLeadSec",
    "item_timeout_sec": "itemTimeoutSec", "ctx_resume_wait_sec": "ctxResumeWaitSec",
    "seek_play_targets": "seekPlayTargets", "seek_paused_targets": "seekPausedTargets",
    "s2_tolerance": "s2Tolerance", "s2_shift_floor": "s2ShiftFloor", "s2_capture_margin_sec": "s2MarginSec",
}


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。自己試験の画面の側の窓なしの試験は未実施")
    return NODE


@pytest.fixture(scope="module")
def printed(node_exe):
    out = node_guard.run_node([node_exe, str(JS_DIR / "print_selftest_defaults.cjs")], capture_output=True, text=True,
                         encoding="utf-8", timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    return json.loads(out.stdout)


def test_selftest_web_js_suite(node_exe):
    """判定の式（合格・±1 の不合格・K 違い・途切れ・測れなかった）と、模型の上の流れ。1 つでも落ちたら node の出力を付けて落とす。"""
    proc = node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_selftest.cjs")],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ),
        timeout=support.tcfg()["selftest_web_node_timeout_sec"], cwd=str(REPO),
    )
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"test_selftest.cjs が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) > 0, "通った試験が 0 件（何も回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"


def test_selftest_web_defaults_match_config(printed):
    """selftest.js の DEFAULTS が、config/default.toml の [selftest_web]（待ち・シーク先）と [selftest]（素材の式）と同じ。"""
    cfg = config.load()
    web, st = cfg["selftest_web"], cfg["selftest"]
    assert set(web) == set(WEB_KEYS), "toml の [selftest_web] と対応表の名前が食い違う"
    d = printed["defaults"]
    for key, js_key in WEB_KEYS.items():
        assert d[js_key] == web[key], f"{js_key} が toml の {key} と違う"
    assert d["rampScale"] == 2 ** st["synth_ramp_bits"]
    assert d["rightDiv"] == st["synth_right_div"]
    assert d["sampleRate"] == cfg["audio"]["sample_rate"]


def test_selftest_web_items_and_parts_match_server(printed):
    """項目の番号と並び・パートの並びが、配信口（app/server.py）・結果のフォルダ（stemcore）と同じ。"""
    from app import server
    from stemcore import stemset

    assert tuple(printed["items"]) == server.SELFTEST_ITEMS
    assert tuple(printed["parts"]) == stemset.STEM_NAMES


def test_selftest_web_waits_are_consistent(printed):
    """待ちと最短の長さの関係（最短が待ちを超えると、正しい部品でも不合格になる）。"""
    d = printed["defaults"]
    lead = config.load()["web"]["start_lead_sec"]
    assert d["minSilentSec"] < d["seekWaitSec"] + lead
    assert d["minPausedSilentSec"] < d["pauseWaitSec"] + d["pauseRecheckSec"] - lead
    assert d["minEndTailSec"] < d["endTailSec"]
    assert d["minRunSec"] < d["captureSec"] - lead


def test_selftest_page_is_served_by_name_and_loads_parts_in_order():
    """[selftest] page の名前の部品が app/web の直下にあり、製品の loader.js・mixer.js をそのまま読んでから selftest.js を読む。"""
    page = config.load()["selftest"]["page"]
    html = (WEB_DIR / page).read_text(encoding="utf-8")
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert 'charset="utf-8"' in html
    srcs = re.findall(r'<script[^>]*\ssrc="([^"]+)"', html)
    assert srcs == ["loader.js", "mixer.js", "selftest.js"]
    for s in srcs:
        assert (WEB_DIR / s).is_file()
    assert "http://" not in html and "https://" not in html


def test_selftest_does_not_touch_product_parts():
    """自己試験が製品の部品を替えていない: selftest.js は loader.js・mixer.js を読む側で、それらの名前を書き換える文を持たない。"""
    src = (WEB_DIR / "selftest.js").read_text(encoding="utf-8")
    assert not re.search(r"\b(StemMixer|StemLoader|Mixer|Loader)\s*(\.\s*\w+|\[[^\]]+\])\s*=[^=]", src)
    assert "prototype" not in src
