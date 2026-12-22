"""Acceptance tests for the song list files UI."""
from __future__ import annotations

import json
import os
import re

import pytest

import node_guard
import support
from stemcore import i18n
from test_web_library_core import _core_cfg
from test_web_original import JS_DIR, REPO, node_exe  # noqa: F401
from web_render import kit, real_index  # noqa: F401


def test_d1_d3_list_files_suite(node_exe, real_index, tmp_path):
    status, _, body = real_index()
    assert status == 200
    index = tmp_path / "index_served.html"
    index.write_text(body, encoding="utf-8")
    env = dict(
        os.environ,
        STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()),
        STEMPLAYER_INDEX_HTML=str(index),
    )
    proc = node_guard.run_node(
        [node_exe, "--test", "--test-timeout=5000", "--test-reporter=spec",
         str(JS_DIR / "test_list_files.cjs")],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    output = f"{proc.stdout}\n{proc.stderr}"
    assert proc.returncode == 0, output
    for counter in ("fail", "skipped", "cancelled"):
        assert re.search(rf"(?m)^\D*{counter} 0$", proc.stdout), output
    assert re.search(r"(?m)^\D*pass [1-9]\d*$", proc.stdout), output


D5_ENTRIES = [
    ("file_waiting", "ファイルを選ぶ窓の返事を待っています…", "Waiting for the file window…"),
    ("files", "一覧の保存と読み込み", "Save or open a song list"),
    ("file_name", "{name}", "{name}"),
    ("file_name_changed", "（変更あり）{name}", "(edited) {name}"),
    ("open_file", "開く", "Open"),
    ("open_file_aria", "保存した曲の一覧を開く", "Open a saved song list"),
    ("save", "保存", "Save"),
    ("save_aria", "曲の一覧に名前を付けて保存", "Save this song list"),
    ("save_as", "別の名前で保存", "Save as"),
    ("saved", "「{name}」を保存しました。", "Saved “{name}”."),
    ("confirm_text", "いまの一覧は保存していません。別の一覧に入れ替えますか？",
     "This song list is not saved. Replace it with another one?"),
    ("confirm_open", "保存せずに開く", "Open without saving"),
    ("confirm_cancel", "やめる", "Cancel"),
    ("reason_empty", "一覧に曲がありません。", "The song list is empty."),
    ("reason_bad_file", "このファイルは、曲の一覧として読み込めませんでした。",
     "This file could not be read as a song list."),
    ("reason_save_failed", "一覧を保存できませんでした。別の場所か名前で、もう一度試してください。",
     "Could not save the song list. Try another place or name."),
    ("empty", "曲がありません。右で曲を開くと、ここに並びます。「曲を足す」で、まとめて選べます。",
     "No songs yet. Songs you open on the right appear here. Press “Add songs” to choose several at once."),
]


@pytest.mark.parametrize(("key", "ja", "en"), D5_ENTRIES, ids=[row[0] for row in D5_ENTRIES])
def test_d5_dictionary_entry(key, ja, en):
    full_key = f"playlist.{key}"
    assert {lang: i18n.load_file(lang).get(full_key) for lang in ("ja", "en")} == {
        "ja": ja, "en": en,
    }


def _css_rules():
    """Read selectors and declarations with their enclosing at-rules."""
    source = (REPO / "app/web/style.css").read_text(encoding="utf-8")
    stack = []
    for token in re.finditer(r"([^{}]+)\{|([^{}]*)\}", re.sub(r"/\*.*?\*/", "", source, flags=re.S)):
        if token[1] is not None:
            stack.append(token[1].strip())
        else:
            selectors = stack.pop()
            if not selectors.startswith("@"):
                declarations = dict(
                    (key.strip(), value.strip())
                    for declaration in token[2].split(";") if ":" in declaration
                    for key, value in [declaration.split(":", 1)]
                )
                yield tuple(stack), selectors, declarations


NARROW = "(max-width:900px)"
SHORT = "(max-height:600px)"


def _media(scope):
    return {
        re.sub(r"\s+", "", query)
        for condition in scope if condition.startswith("@media ")
        for query in condition.removeprefix("@media ").split(",")
    }


def test_d6_side_width_only_in_narrow_windows():
    rules = list(_css_rules())
    widths = [_media(scope) for scope, _, props in rules if props.get("--side-width") == "190px"]
    assert widths and all(media == {NARROW} for media in widths)
    assert any(_media(scope) == {NARROW, SHORT} and selector == "#screen-main"
               and "grid-template-rows" in props for scope, selector, props in rules)


def test_d6_compact_tracks_floor_shares_row_height_and_padding_variables():
    def refs(expr):
        return set(re.findall(r"var\(\s*(--[\w-]+)", expr))

    compact = [(selector, props) for scope, selector, props in _css_rules()
               if _media(scope) == {NARROW, SHORT}]
    root_rules = [props for selector, props in compact if selector == "#screen-main"]
    grid = next((props["grid-template-rows"] for props in root_rules
                 if "grid-template-rows" in props), "")
    floor = grid.partition("minmax(")[2].partition(",")[0]
    track_rules = [props for selector, props in compact if ".tracks" in selector
                   and "[data-mix" not in selector]
    padding = {p: value for props in track_rules for p, value in props.items()
               if p in {"padding", "padding-block", "padding-block-start", "padding-block-end",
                        "padding-top", "padding-bottom"}}
    definitions = {p: value for props in [*root_rules, *track_rules]
                   for p, value in props.items() if p.startswith("--")}

    def dependencies(expr):
        seen = set()
        pending = refs(expr)
        while pending:
            ref = pending.pop()
            if ref not in seen:
                seen.add(ref)
                pending.update(refs(definitions.get(ref, "")) - seen)
        return seen

    assert "--track-min-h" in dependencies(floor), grid
    assert padding, "compact tracks have no padding declaration"
    for edge, logical in [("top", "start"), ("bottom", "end")]:
        value = padding.get(f"padding-{edge}", padding.get(f"padding-block-{logical}",
                            padding.get("padding-block", padding.get("padding", ""))))
        assert dependencies(floor) & dependencies(value), (edge, grid, padding)


def test_s5_compact_confirmation_hides_playlist_tools():
    guarded = re.compile(r":has\(\s*#playlist-confirm:not\(\[hidden\]\)\s*\)")
    queries = set()
    for scope, selectors, props in _css_rules():
        if props.get("display") not in {"none", "none !important"}:
            continue
        for selector in re.split(r",(?![^()]*\))", selectors):
            if not re.search(r"(?:#|\.)playlist-tools\s*$", selector):
                continue
            if guarded.search(selector):
                media = _media(scope)
                assert media and media <= {NARROW, SHORT}, (scope, selector)
                queries.update(media)
            elif _media(scope) & {NARROW, SHORT}:
                pytest.fail(f"Compact tools hidden without a visible confirmation: {selector}")
    assert queries == {NARROW, SHORT}
