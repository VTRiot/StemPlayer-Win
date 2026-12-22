"""P2-6b-4a playlist UI acceptance tests (D1-D8)."""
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


def test_d1_d7_playlist_ui_suite(node_exe, real_index, tmp_path):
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
         str(JS_DIR / "test_ui_playlist.cjs")],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    output = f"{proc.stdout}\n{proc.stderr}"
    assert proc.returncode == 0, output
    assert re.search(r"(?m)^\D*fail 0$", proc.stdout), output
    assert re.search(r"(?m)^\D*pass [1-9]\d*$", proc.stdout), output
    assert re.search(r"(?m)^\D*skipped 0$", proc.stdout), output
    assert re.search(r"(?m)^\D*cancelled 0$", proc.stdout), output


D8_ENTRIES = [
    ("title", "曲の一覧",
     "Song list"),
    ("open_aria", "「{name}」を開く",
     "Open “{name}”"),
    ("status_ready", "分離済み",
     "Separated"),
    ("status_needs_split", "（未分離）",
     "(not separated)"),
    ("status_missing", "見つかりません",
     "File missing"),
    ("tools", "選んだ曲の並べ替えと取り外し",
     "Move or remove the selected song"),
    ("up", "上へ",
     "Up"),
    ("up_aria", "選んだ曲を 1 つ上へ",
     "Move the selected song up"),
    ("down", "下へ",
     "Down"),
    ("down_aria", "選んだ曲を 1 つ下へ",
     "Move the selected song down"),
    ("remove", "外す",
     "Remove"),
    ("remove_aria", "選んだ曲を一覧から外す（曲のファイルは消えません）",
     "Remove the selected song from the list (the song file is not deleted)"),
    ("pick", "曲を足す",
     "Add songs"),
    ("picking", "曲を足しています…",
     "Adding songs…"),
    ("dismiss", "閉じる",
     "Dismiss"),
    ("loading", "読み込んでいます…",
     "Loading…"),
    ("empty", "曲がありません。右で曲を開くと、ここに並びます。「曲を足す」で、まとめて選べます。",
     "No songs yet. Songs you open on the right appear here. Press “Add songs” to choose several at once."),
    ("list_failed", "一覧を出せませんでした。曲を開き直すと、もう一度読み込みます。",
     "Could not show the list. Opening a song loads it again."),
    ("result_added", "{count} 曲を足しました。",
     "Songs added: {count}"),
    ("result_none", "足した曲はありません。",
     "No songs were added."),
    ("result_duplicate", "もう一覧に在った曲: {count}",
     "Already in the list: {count}"),
    ("result_unsupported", "読めない形式だったファイル: {count}",
     "Unsupported files: {count}"),
    ("result_unreadable", "読み込めなかった曲: {count}",
     "Could not be read: {count}"),
    ("result_full", "一覧がいっぱいで足せなかった曲: {count}",
     "Not added because the list is full: {count}"),
    ("result_over_batch", "一度に足せる数を超えたので、足さなかった曲: {count}",
     "Not added because too many were chosen at once: {count}"),
    ("add", "一覧に足す",
     "Add to list"),
    ("add_aria", "「{name}」を曲の一覧に足す",
     "Add “{name}” to the song list"),
    ("badge_listed", "一覧に在ります",
     "In the list"),
    ("reason_duplicate", "この曲は、もう一覧に在ります。",
     "This song is already in the list."),
    ("reason_full", "一覧がいっぱいです。要らない曲を外してから、足してください。",
     "The list is full. Remove songs you do not need, then add again."),
    ("reason_missing", "曲のファイルが見つかりません。移したか、消した可能性があります。",
     "The song file was not found. It may have been moved or deleted."),
    ("reason_changed", "一覧か曲が替わっていました。見直して、もう一度押してください。",
     "The list or the song has changed. Check it and press again."),
    ("reason_unreadable", "この曲は読み込めませんでした。",
     "This song could not be read."),
    ("reason_write_failed", "一覧を保存できませんでした。もう一度試してください。",
     "Could not save the list. Please try again."),
    ("reason_busy", "いま、ほかの曲を開いているか、足している最中です。少し待ってください。",
     "Another song is being opened or added. Please wait a moment."),
    ("reason_no_dialog", "ファイルを選ぶ窓を開けませんでした。もう一度試してください。",
     "Could not open the file window. Please try again."),
    ("reason_failed", "うまくいきませんでした。少し待ってから、もう一度試してください。",
     "That did not work. Wait a moment and try again."),
]


@pytest.mark.parametrize(("key", "ja", "en"), D8_ENTRIES, ids=[row[0] for row in D8_ENTRIES])
def test_d8_dictionary_entry(key, ja, en):
    full_key = f"playlist.{key}"
    assert {language: i18n.load_file(language).get(full_key) for language in ("ja", "en")} == {
        "ja": ja, "en": en,
    }


# 一覧の保存と開くで足した鍵。文は tests/test_web_list_files.py が見る
ADDED_BY_033 = {"file_waiting", "files", "file_name", "file_name_changed", "open_file", "open_file_aria", "save", "save_aria", "save_as", "saved",
                "confirm_text", "confirm_open", "confirm_cancel", "reason_empty", "reason_bad_file", "reason_save_failed"}


def test_d8_dictionary_key_parity():
    expected = {f"playlist.{key}" for key, _, _ in D8_ENTRIES} | {f"playlist.{key}" for key in ADDED_BY_033}
    ja, en = (i18n.load_file(language) for language in ("ja", "en"))
    assert ja.keys() == en.keys()
    assert {key for key in ja if key.startswith("playlist.")} == expected
