"""Pre-implementation acceptance tests for original playback."""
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
from app.original import ORIGINAL_NAME
from test_web_library_core import _core_cfg
from stemcore import i18n

REPO = Path(__file__).resolve().parent.parent
JS_DIR = Path(__file__).resolve().parent / "web_js"
NODE = shutil.which("node")


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node is required for the original playback suites")
    return NODE


@pytest.mark.parametrize("suite", ["test_loader_original.cjs", "test_core_original.cjs"])
def test_original_suite(node_exe, suite):
    with tempfile.TemporaryDirectory() as d:
        catalog = Path(d) / "catalog.json"
        catalog.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_CATALOG_JSON=str(catalog))
        proc = node_guard.run_node(
            [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / suite)],
            capture_output=True, text=True, encoding="utf-8", env=env,
            timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
        )
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"{suite}\n{proc.stdout}\n{proc.stderr[-2000:]}"
    assert re.search(r"(?m)^\D*fail 0$", proc.stdout)
    assert re.search(r"(?m)^\D*pass [1-9]\d*$", proc.stdout)
    assert re.search(r"(?m)^\D*skipped 0$", proc.stdout)


def test_original_name_matches_python(node_exe):
    proc = node_guard.run_node(
        [node_exe, str(JS_DIR / "test_loader_original.cjs"), "--original-name"],
        capture_output=True, text=True, encoding="utf-8", cwd=str(REPO),
        timeout=support.tcfg()["web_node_timeout_sec"],
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == ORIGINAL_NAME == "original.wav"
