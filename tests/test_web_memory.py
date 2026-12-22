"""音量と再生位置の復元（P2-5 段 C）。画面の芯 app/web/ui_core.js の試験 tests/web_js/test_core_memory.cjs を node で回す。
窓も画面も出さない。node は tests/node_guard.py の入口（メモリの上限つき）で起こす。変異試験は STEMPLAYER_CORE_PATH で ui_core.js の置き場を差し替える。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

import node_guard
import support
from stemcore import config, i18n

REPO = Path(__file__).resolve().parent.parent
JS_DIR = Path(__file__).resolve().parent / "web_js"
NODE = shutil.which("node")


def _core_cfg() -> dict:
    w = config.load()["web"]
    return {k: w[k] for k in ("state_timeout_sec", "state_fail_limit", "post_timeout_sec", "poll_interval_sec",
                              "gain_curve_power")}


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。復元の窓なしの試験は未実施")
    return NODE


def run_memory_suite(node_exe: str, extra_env: dict | None = None, script: str = "test_core_memory.cjs"):
    with tempfile.TemporaryDirectory() as d:
        catalog_file = Path(d) / "catalog.json"
        catalog_file.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_CATALOG_JSON=str(catalog_file),
                   **(extra_env or {}))
        return node_guard.run_node(
            [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / script)],
            capture_output=True, text=True, encoding="utf-8", env=env,
            timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
        )


def test_web_memory_suite(node_exe):
    """復元の窓なしの試験（受け入れ条件 1・2・3・7・8 の画面側と、抱-1）。1 つでも落ちたら node の出力を付けて落とす。"""
    proc = run_memory_suite(node_exe)
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"test_core_memory.cjs が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0", "node の試験の要約が読めない・失敗が 0 でない"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) > 0, "通った試験が 0 件（何も回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"


def test_web_memory_save_suite(node_exe):
    """保存を送る係の窓なしの試験（P2-5 段 D。受け入れ条件 4・11 の芯側・抱-2・抱-3）。1 つでも落ちたら node の出力を付けて落とす。"""
    proc = run_memory_suite(node_exe, script="test_core_memory_save.cjs")
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"test_core_memory_save.cjs が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0", "node の試験の要約が読めない・失敗が 0 でない"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) > 0, "通った試験が 0 件（何も回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"
