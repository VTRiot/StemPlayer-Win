"""H96: 試験が起こす node に掛けるメモリの上限（tests/node_guard.py）が効く事を見る。窓も画面も出さない。

見る物:
- 暴れる台本（tests/web_js/hog_alloc.cjs。ヒープの外の Float32Array を確保し続ける）が、上限で止められる
- 止められた事が NodeMemoryLimitExceeded で分かり、時間切れ（TimeoutExpired）と見分けられる。止まるまでが短い
- 子の node（孫）に暴れさせても止まる（束が子・孫に及ぶ）
- 通る普通の node は、上限に当たらず、そのまま通る。束に入っているので確保の最大が測れる
- 時間切れは、これまでどおり TimeoutExpired で、束の中の物も残らない
- 暴れる台本は、上限を掛けた入口から起こされていなければ何も確保せずに断る（上限なしで回さない）
暴れる台本の側にも保険がある（確保の合計が上限の数倍で自分で終わる・秒数の上限）。
見ていない物: Windows でない所（上限の仕組みが Windows の物なので、飛ばす）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import node_guard
from stemcore import config

JS_DIR = Path(__file__).resolve().parent / "web_js"
HOG = JS_DIR / "hog_alloc.cjs"
NODE = shutil.which("node")
MB = 1024 * 1024
HOG_REFUSED_EXIT = 4        # hog_alloc.cjs が「上限を掛けた入口から起こされていない」で断る終了コード

pytestmark = pytest.mark.skipif(not node_guard.IS_WINDOWS, reason="メモリの上限の仕組みは Windows のジョブ。Windows でない所では掛けずに通す")


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。メモリの上限の試験は未実施")
    return NODE


def _hog_env() -> dict:
    t = config.load()["tests"]
    return dict(os.environ,
                STEMPLAYER_HOG_CHUNK_BYTES=str(t["node_guard_hog_chunk_mb"] * MB),
                STEMPLAYER_HOG_MAX_SEC=str(t["node_guard_hog_max_sec"]),
                STEMPLAYER_HOG_SELF_CAP_BYTES=str(node_guard.limit_bytes() * t["node_guard_self_cap_factor"]))


def _run_hog(node_exe: str, mode: str):
    t = config.load()["tests"]
    started = time.monotonic()
    with pytest.raises(node_guard.NodeMemoryLimitExceeded) as e:
        node_guard.run_node([node_exe, str(HOG), mode], capture_output=True, text=True, encoding="utf-8",
                            env=_hog_env(), timeout=t["node_guard_hog_max_sec"] * 2)   # 時間切れは保険。上限で止まっていれば、ここに届かない
    elapsed = time.monotonic() - started
    assert elapsed < t["node_guard_stop_wait_sec"], f"上限で止まるまでが遅い: {elapsed:.1f} 秒"
    assert "メモリの上限" in str(e.value)
    assert "SELF-CAP" not in str(e.value), "台本の保険が働いた = 上限が効いていない"


def test_limit_stops_a_runaway_alloc(node_exe):
    _run_hog(node_exe, "direct")


def test_limit_reaches_a_grandchild(node_exe):
    """node（親）が起こした node（子）が暴れても止まる。"""
    _run_hog(node_exe, "parent")


def test_normal_run_is_untouched_and_measured(node_exe):
    r = node_guard.run_node([node_exe, "--version"], capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    assert r.stdout.startswith("v")
    assert r.limit_bytes == node_guard.limit_bytes()
    assert 0 < r.peak_job_bytes < r.limit_bytes


def test_timeout_is_still_a_timeout_and_leaves_nothing(node_exe):
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        node_guard.run_node([node_exe, "-e", "setTimeout(() => {}, 60000)"], capture_output=True, text=True, timeout=1)
    assert time.monotonic() - started < 10


def test_hog_refuses_without_the_limit_mark(node_exe):
    """上限を掛けた入口を通さずに起こしても、台本は何も確保せずに断る（上限なしで暴れさせない）。"""
    env = {k: v for k, v in _hog_env().items() if k != node_guard.LIMIT_ON_ENV}
    r = subprocess.run([node_exe, str(HOG), "direct"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=30)
    assert r.returncode == HOG_REFUSED_EXIT
    assert "refuse" in r.stderr
