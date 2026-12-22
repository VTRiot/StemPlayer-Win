"""「分離済みの曲」の窓の、見える物の試験（P2-6a-4a）。窓もブラウザも出さない。

- test_library_ui_suite: tests/web_js/test_ui_library.cjs を node で回す（描いた要素の値を見る＝受け入れ条件 W4）
- test_library_texts_*: 辞書の [library] の文に「控え」「キャッシュ」「cache」が無い（W1）・ja と en の鍵と差し込みが同じ
- test_ui_mutation_*: ui.js の守りを 1 つずつ外した物（一時の置き場に作る。ディスクの ui.js は書き換えない）を同じ試験に通すと落ちる（W2）
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from pathlib import Path

import pytest

import node_guard
import support
from stemcore import config, i18n
from test_web_ui import NODE, _core_cfg, node_exe  # noqa: F401  (node_exe は試験の道具)
from web_render import kit, real_index  # noqa: F401  (画面の文字を入れて出す、本物の配信口)

REPO = Path(__file__).resolve().parent.parent
WEB = REPO / "app" / "web"
JS_DIR = Path(__file__).resolve().parent / "web_js"
SUITE = JS_DIR / "test_ui_library.cjs"
LANG = REPO / "config" / "lang"
BANNED = re.compile("控え|キャッシュ|cache", re.IGNORECASE)


def run_suite(node_exe: str, index_file: Path, ui_path: Path | None = None):
    env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_INDEX_HTML=str(index_file))
    if ui_path is not None:
        env["STEMPLAYER_UI_PATH"] = str(ui_path)
    return node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(SUITE)],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )


@pytest.fixture
def served(real_index, tmp_path):
    status, _h, body = real_index()
    assert status == 200
    p = tmp_path / "index_served.html"
    p.write_text(body, encoding="utf-8")
    return p


def test_library_ui_suite(node_exe, served):
    proc = run_suite(node_exe, served)
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"test_ui_library.cjs が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    fail = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert fail is not None and fail.group(1) == "0"
    ok = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert ok is not None and int(ok.group(1)) >= 13, "通った試験が少ない（何かが回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0"


# ---------------------------------------------------------------- W1: 辞書
def _library_table(lang: str) -> dict:
    raw = tomllib.loads((LANG / f"{lang}.toml").read_text(encoding="utf-8"))
    table = raw.get("library")
    assert isinstance(table, dict) and table, f"{lang}.toml に [library] が無い"
    return table


@pytest.mark.parametrize("lang", ["ja", "en"])
def test_library_texts_never_use_the_words_users_did_not_understand(lang):
    """W1: この件で足した文（[library] の値の全部）に「控え」「キャッシュ」「cache」が無い（大文字小文字を問わない）。
    見る物: ja・en の [library] の値。見ていない物: 鍵の名前・注釈（辞書の中の # の行）・既存の節の文（この件では替えていない）。"""
    for key, text in _library_table(lang).items():
        assert isinstance(text, str) and text, key
        assert BANNED.search(text) is None, f"{lang}.toml library.{key}: {text}"


def test_library_texts_checker_sees_each_banned_word():
    """W1 の確かめの道具の確かめ: 3 つの語のどれを入れても、見つかる。"""
    for word in ("控え", "キャッシュ", "cache", "Cache", "CACHE"):
        assert BANNED.search(f"消すと{word}が空きます") is not None, word
    assert BANNED.search("分離結果を消します") is None


def test_library_keys_and_placeholders_are_the_same_in_ja_and_en():
    ja, en = _library_table("ja"), _library_table("en")
    assert sorted(ja) == sorted(en)
    for key in ja:
        assert sorted(i18n.PLACEHOLDER.findall(ja[key])) == sorted(i18n.PLACEHOLDER.findall(en[key])), key


def test_served_index_has_no_banned_word_in_the_library_parts(served):
    """窓の見出し・ボタン・確かめの文（配信口が辞書から入れた本文）。"""
    body = served.read_text(encoding="utf-8")
    m = re.search(r'<div id="library-dialog".*?<script', body, re.S)
    assert m is not None
    visible = re.sub(r"<[^>]+>", " ", m.group(0))
    assert BANNED.search(visible) is None, visible
    for attr in re.findall(r'aria-label="([^"]*)"', m.group(0)):
        assert BANNED.search(attr) is None, attr


# ---------------------------------------------------------------- W2: 変異（ui.js の守りを 1 つずつ外す）
MUTANTS = {
    "broken_result_can_open": ("busy || item.canOpen !== true || !valid,", "busy || item.canOpen !== true,"),
    "blocked_row_can_delete": ("busy || item.canDelete !== true || block !== null,", "busy || item.canDelete !== true,"),
    "busy_does_not_disable_open": ("busy || item.canOpen !== true || !valid,", "item.canOpen !== true || !valid,"),
    "warn_always_when_not_failed": ("const warn = lib.warn === true && !failed;", "const warn = !failed;"),
    "list_stage_stays_in_confirm": ("setHidden(el.libraryListStage, conf !== null);", "setHidden(el.libraryListStage, false);"),
    "no_reason_line_on_row": ("if (block !== null) li.appendChild(libraryNode('p', 'library-row-note', tr(libraryReasonKey(block))));", ""),
    "no_name_fallback": ("tr('library.untitled'); }\n    function libraryNode", "''; }\n    function libraryNode"),
    "rebuild_rows_every_time": ("if (sig !== librarySig) {", "if (true) {"),
    "delete_button_asks_confirm_directly": ("callCore(LIBRARY_CORE_API.askDelete, id)", "callCore(LIBRARY_CORE_API.confirmDelete, id)"),
    "name_written_as_markup": ("if (text !== undefined) n.textContent = text;", "if (text !== undefined) n.innerHTML = text;"),
    "total_shown_when_failed": ("setHidden(el.libraryTotal, failed);", "setHidden(el.libraryTotal, false);"),
    "no_stale_badge": ("if (item.stale === true) badge(", "if (false) badge("),
}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_ui_mutation_is_caught(name, node_exe, served, tmp_path):
    """W2: ui.js の守りを 1 つ外した物を、同じ窓なしの試験に通すと、落ちる。対象の文は ui.js に 1 か所だけ在る事も数える。
    ディスクの ui.js は書き換えない（一時の置き場に写した物だけを替える。前後の SHA-256 の一致を機械で見る）。"""
    src = WEB / "ui.js"
    before = _sha(src)
    text = src.read_text(encoding="utf-8")
    old, new = MUTANTS[name]
    assert text.count(old) == 1, f"{name}: 替える文が ui.js に {text.count(old)} か所"
    mutant = tmp_path / "ui_mutant.js"
    mutant.write_text(text.replace(old, new), encoding="utf-8")
    proc = run_suite(node_exe, served, ui_path=mutant)
    assert proc.returncode != 0, f"{name}: 守りを外しても試験が通った"
    assert _sha(src) == before, "ディスクの ui.js が動いた"


def test_ui_mutation_harness_control(node_exe, served, tmp_path):
    """変異の物差しの確かめ: 何も替えずに写した ui.js は、同じ道（STEMPLAYER_UI_PATH）で全部通る。"""
    copy = tmp_path / "ui_copy.js"
    copy.write_text((WEB / "ui.js").read_text(encoding="utf-8"), encoding="utf-8")
    proc = run_suite(node_exe, served, ui_path=copy)
    assert proc.returncode == 0, proc.stdout[-3000:]
