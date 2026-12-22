"""P2-6b-0: original playback UI acceptance tests."""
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


def test_original_ui_suite(node_exe, real_index, tmp_path):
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
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_ui_original.cjs")],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    assert re.search(r"(?m)^\D*fail 0$", proc.stdout)
    assert re.search(r"(?m)^\D*pass [1-9]\d*$", proc.stdout)
    assert re.search(r"(?m)^\D*skipped 0$", proc.stdout)


@pytest.mark.parametrize(("key", "ja", "en"), [
    ("play_original", "分離せずに聞く", "Play without separating"),
    ("play_original_busy", "いま、曲を開いている最中です。少し待ってください。",
     "The song is still opening. Please wait a moment."),
    ("play_original_unreadable", "この曲は読み込めませんでした。", "This song could not be read."),
    ("play_original_failed", "開けませんでした。もう一度押してください。",
     "Could not open the song. Please try again."),
    ("original_badge", "（分離していません）", "(not separated)"),
    ("original_tracks_note", "この曲は分離していません。分離すると、パートごとの調整と書き出しができます。",
     "This song is not separated. Separate it to adjust each part and to export."),
    ("split_now", "分離する", "Separate"),
    ("split_now_aria", "聞くのを止めて、この曲を分離する画面へ戻る",
     "Stop playing and go back to separate this song"),
    ("export_no_stems", "分離していない曲は書き出せません。", "A song that is not separated cannot be exported."),
])
def test_d5_dictionary_entry(key, ja, en):
    full_key = f"page.{key}"
    assert {language: i18n.load_file(language).get(full_key) for language in ("ja", "en")} == {
        "ja": ja, "en": en,
    }


def test_d5_dictionary_key_parity():
    assert i18n.load_file("ja").keys() == i18n.load_file("en").keys()
