"""P2-6b-4b transport UI acceptance tests (D1-D4)."""
from __future__ import annotations

import json
import os
import re

import pytest

import node_guard
import support
from stemcore import i18n
from test_web_original import JS_DIR, REPO, node_exe  # noqa: F401
from test_web_library_core import _core_cfg
from web_render import kit, real_index  # noqa: F401


def test_d1_d3_transport_ui_suite(node_exe, real_index, tmp_path):
    status, _, body = real_index()
    assert status == 200
    index = tmp_path / "index_served.html"
    index.write_text(body, encoding="utf-8")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
    env = dict(
        os.environ,
        STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()),
        STEMPLAYER_CATALOG_JSON=str(catalog),
        STEMPLAYER_INDEX_HTML=str(index),
    )
    proc = node_guard.run_node(
        [node_exe, "--test", "--test-timeout=5000", "--test-reporter=spec",
         str(JS_DIR / "test_ui_transport.cjs")],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    output = f"{proc.stdout}\n{proc.stderr}"
    assert proc.returncode == 0, output
    assert re.search(r"(?m)^\D*fail 0$", proc.stdout), output
    assert re.search(r"(?m)^\D*pass [1-9]\d*$", proc.stdout), output
    assert re.search(r"(?m)^\D*skipped 0$", proc.stdout), output
    assert re.search(r"(?m)^\D*cancelled 0$", proc.stdout), output


D4_ENTRIES = [
    ("d4_01", "prev_song", "前の曲", "Previous"),
    ("d4_02", "next_song", "次の曲", "Next"),
    ("d4_03", "repeat_off", "リピート: 切", "Repeat: Off"),
    ("d4_04", "repeat_all", "全曲リピート", "Repeat All"),
    ("d4_05", "repeat_one", "単曲リピート", "Repeat One"),
    ("d4_06", "repeat_shuffle", "ランダムリピート", "Shuffle"),
    ("d4_07", "repeat_aria",
     "いまは「{mode}」。押すと、切・全曲・単曲・ランダムの順に替わります",
     "Now “{mode}”. Press to switch: Off, All, One, Shuffle"),
]


@pytest.mark.parametrize(
    ("key", "ja", "en"),
    [pytest.param(key, ja, en, id=f"{row}-{key}") for row, key, ja, en in D4_ENTRIES],
)
def test_d4_dictionary_entry(key, ja, en):
    full_key = f"page.{key}"
    assert {language: i18n.load_file(language).get(full_key) for language in ("ja", "en")} == {
        "ja": ja, "en": en,
    }


def test_d4_08_repeat_name_removed():
    remaining = [language for language in ("ja", "en") if "page.repeat_name" in i18n.load_file(language)]
    assert remaining == []
