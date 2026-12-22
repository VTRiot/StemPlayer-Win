"""音量と再生位置の保存（P2-5 段 D）の、画面の写しと Python 側の突き合わせ（受け入れ条件 13）。
JS は toml を読めないので、ui_core.js の DEFAULTS が config/default.toml の [web] と同じ事を見る。
あわせて、画面が検査で通す値の範囲が app/memory.py の範囲と同じ事を見る（画面が送れる値を、親が範囲の外として捨てない）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import node_guard
import support
from app import memory
from stemcore import config

JS_DIR = Path(__file__).resolve().parent / "web_js"
NODE = shutil.which("node")
EPS = 0.01   # 範囲の外側・内側を探る幅（試験の探りの値。製品の数ではない）


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。保存の写しの突き合わせは未実施")
    return NODE


def _probes() -> list[float]:
    pts = set()
    for lo, hi in ((memory.GAIN_MIN, memory.GAIN_MAX), (memory.MASTER_MIN, memory.MASTER_MAX)):
        pts.update((lo - EPS, lo, lo + EPS, hi - EPS, hi, hi + EPS))
    return sorted(pts)


def _printed(node_exe: str) -> tuple[dict, list[float]]:
    probes = _probes()
    out = node_guard.run_node([node_exe, str(JS_DIR / "print_memory_parity.cjs"), json.dumps(probes)],
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    return json.loads(out.stdout), probes


def test_memory_defaults_match_config(node_exe):
    """ui_core.js の DEFAULTS の 3 つが、config/default.toml の [web] と同じ。"""
    d = _printed(node_exe)[0]["defaults"]
    w = config.load()["web"]
    assert d["memoryEndMarginSec"] == w["memory_end_margin_sec"]
    assert d["memoryPositionIntervalSec"] == w["memory_position_interval_sec"]
    assert d["memoryDebounceSec"] == w["memory_debounce_sec"]


def test_memory_ranges_match_python(node_exe):
    """画面の検査が通す範囲（パートの音量 0〜1・全体の音量 MASTER.min〜MASTER.max）が、app/memory.py の範囲と同じ。"""
    p, probes = _printed(node_exe)
    assert p["master"]["min"] == memory.MASTER_MIN and p["master"]["max"] == memory.MASTER_MAX
    exp_gain = [memory.GAIN_MIN <= v <= memory.GAIN_MAX for v in probes]
    exp_master = [memory.MASTER_MIN <= v <= memory.MASTER_MAX for v in probes]
    assert p["gainKept"] == exp_gain, f"パートの音量の範囲が食い違う: 探り={probes}"
    assert p["masterKept"] == exp_master, f"全体の音量の範囲が食い違う: 探り={probes}"
    assert any(exp_gain) and not all(exp_gain) and any(exp_master) and not all(exp_master)   # 探りが意味を持つ
