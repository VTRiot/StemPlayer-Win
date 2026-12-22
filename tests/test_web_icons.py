"""ボタンの語の前のアイコン（P2-1b）の試験。窓もブラウザも出さない。見え方（大きさ・縦の位置）は実機の画面でしか分からないので、ここでは見ない。

- 条件 5: index.html の全部のボタンが、アイコンの印（data-icon）を持つ。持たない物は、一覧（NO_ICON）に理由つきで載せた物だけ
- 印の名前ごとに、style.css に絵の行が在り、指す SVG が app/web/ の直下に在る（配信口は直下の物だけ出す）
- 再生と一時停止の絵が、data-playing に合わせて替わる（ui.js が書く印を、CSS が読む）
- 条件 6: SVG は外を指さない（名前空間以外に URL が無い・image・script・style・外への参照が無い）
- 後の段で足すボタン用に、playlist と save の絵と行が在る
- 見え方の 3 つの値（大きさ・字との間・縦の位置）は :root の変数 1 か所にあり、ほかの所に直書きされていない
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from web_render import WEB, source_html

# アイコンを付けないボタンの id → 理由
NO_ICON = {
    "mute-vocals": "字が「M」の 1 字（記号）。枠は 2.6rem 四方で、アイコンを足すと M と押し合う。ミュートは赤く塗る事で状態が見える",
    "mute-drums": "同上",
    "mute-bass": "同上",
    "mute-other": "同上",
    "export-fmt-mp3": "書き出しの形式の切り替え。字が「MP3」の形式名で、選んだ形式は塗り（aria-pressed）で見える。絵を足すと形式名と押し合う",
    "export-fmt-wav": "同上",
    "speed-reset": "再生の速さを元に戻すボタン。字が「100%」で、戻る先の値そのもの。絵を足すと、隣の今の値（%）の表示と紛れる",
}
SVG_NS = "http://www.w3.org/2000/svg"
RESERVED_FOR_LATER = ("playlist", "save")
# 書き出し（P2-2）で使う印: ボタンの印と、ボタンでない要素（鍵の印）の印。名指しで見る
EXPORT_BUTTON_ICONS = {"btn-export": "save", "export-pick": "folder-open", "export-start": "save",
                       "export-cancel": "close", "export-close": "close"}
EXPORT_LOCK_ICON = ("export-lock", "lock")
BUTTON = re.compile(r"<button\b[^>]*>")


def buttons(html: str) -> list[str]:
    return BUTTON.findall(html)


def attr(tag: str, name: str) -> str | None:
    m = re.search(rf'\s{re.escape(name)}="([^"]*)"', tag)
    return m.group(1) if m else None


def icon_problems(html: str) -> list[str]:
    """index.html の各ボタンの問題の一覧（空なら良い）。印の無いボタンは、NO_ICON に載せた物だけ許す。"""
    problems: list[str] = []
    seen_ids = set()
    for tag in buttons(html):
        bid = attr(tag, "id") or tag
        seen_ids.add(bid)
        if attr(tag, "data-icon") is None and bid not in NO_ICON:
            problems.append(f"アイコンの印が無いボタン: {bid}")
    problems += [f"NO_ICON にあるのに、元に無いボタン: {b}" for b in NO_ICON if b not in seen_ids]
    return problems


def css_text() -> str:
    return (WEB / "style.css").read_text(encoding="utf-8")


def css_icon_rules(css: str) -> dict[str, str]:
    """[data-icon="名前"] { --icon: url("ファイル"); } の一覧（名前 → ファイル）。"""
    return dict(re.findall(r'\[data-icon="([a-z-]+)"\]\s*\{\s*--icon:\s*url\("([^"]+)"\);\s*\}', css))


def test_every_button_has_an_icon_mark_except_the_listed_ones():
    html = source_html()
    assert len(buttons(html)) >= 9, "ボタンが拾えている"
    assert icon_problems(html) == []


def test_icon_check_fails_when_a_button_loses_its_mark_or_a_new_button_has_none():
    html = source_html()
    assert icon_problems(html) == []
    pick = tag_of(html, "btn-pick")
    no_pick = html.replace(pick, pick.replace(' data-icon="folder-open"', "", 1), 1)
    assert no_pick != html and any("btn-pick" in p for p in icon_problems(no_pick))
    added = html.replace("</footer>", '<button id="btn-new" type="button" class="btn">x</button></footer>', 1)
    assert any("btn-new" in p for p in icon_problems(added))
    assert any("NO_ICON" in p for p in icon_problems(html.replace(' id="mute-bass"', ' id="mute-bassx"', 1)))


def test_each_mark_has_a_css_rule_and_an_svg_file_in_the_served_folder():
    html, css = source_html(), css_text()
    rules = css_icon_rules(css)
    used = {attr(t, "data-icon") for t in buttons(html)} - {None}
    assert used >= {"folder-open", "swap", "split", "close", "play"}
    for name in sorted(used | set(RESERVED_FOR_LATER) | {"pause"}):
        assert name in rules, f"style.css に data-icon={name} の絵の行が無い"
        assert rules[name] == f"icon-{name}.svg", (name, rules[name])
        assert (WEB / rules[name]).is_file(), f"{rules[name]} が app/web/ の直下に無い（配信口は直下だけ出す）"
    assert len(rules) == len(set(rules.values())), "同じファイルを 2 つの名前が指している"


def test_play_button_icon_follows_data_playing():
    """ui.js は data-playing を true/false に書く（tests/web_js/test_ui.cjs が見る）。CSS が true の時に pause の絵へ替える。"""
    css = css_text()
    m = re.search(r'\.btn\.play\[data-icon="play"\]\[data-playing="true"\]\s*\{\s*--icon:\s*url\("([^"]+)"\);\s*\}', css)
    assert m and m.group(1) == "icon-pause.svg"
    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    assert "setAttribute('data-playing'" in ui, "ui.js が data-playing を書いている"
    assert 'data-playing="false"' in source_html() and 'data-icon="play"' in source_html()


def tag_of(html: str, element_id: str) -> str:
    m = re.search(rf'<[a-z0-9]+\b[^>]*\sid="{re.escape(element_id)}"[^>]*>', html)
    assert m, f"index.html に id={element_id} が無い"
    return m.group(0)


def test_export_buttons_and_lock_mark_have_the_named_icons():
    """条件 9: 書き出しのボタンに、名指しの印が付く（btn-export は save）。鍵の印は、ボタンでない要素に lock の印が付き、style.css に lock の絵の行がある。"""
    html = source_html()
    for bid, icon in EXPORT_BUTTON_ICONS.items():
        tag = tag_of(html, bid)
        assert tag.startswith("<button") and attr(tag, "data-icon") == icon, (bid, tag)
    lock_id, lock_icon = EXPORT_LOCK_ICON
    lock = tag_of(html, lock_id)
    assert not lock.startswith("<button") and attr(lock, "data-icon") == lock_icon, lock
    assert css_icon_rules(css_text()).get("lock") == "icon-lock.svg"


def test_export_icon_check_fails_when_the_save_mark_is_removed_from_the_export_button():
    html = source_html()
    broken = html.replace('id="btn-export" type="button" class="btn" disabled data-icon="save"',
                          'id="btn-export" type="button" class="btn" disabled', 1)
    assert broken != html and any("btn-export" in p for p in icon_problems(broken))


@pytest.mark.parametrize("name", ["folder-open", "swap", "split", "close", "play", "pause", "playlist", "save", "lock", "repeat", "flag", "section-clear", "plus", "up", "down", "prev", "next", "repeat-one", "shuffle"])
def test_svg_files_are_self_contained(name):
    path = WEB / f"icon-{name}.svg"
    text = path.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    assert root.tag == f"{{{SVG_NS}}}svg" and root.get("viewBox") == "0 0 24 24"
    assert text.replace(f'xmlns="{SVG_NS}"', "").count("http") == 0, "名前空間のほかに URL がある"
    tags = {el.tag.split("}")[1] for el in root.iter()}
    assert tags <= {"svg", "path", "circle", "rect", "line", "polyline", "polygon"}, tags
    assert not re.search(r"href|<script|<style|<image|<foreignObject|url\(", text)


SECTION_BUTTON_ICONS = {"section-mark-a": "flag", "section-mark-b": "flag", "section-clear": "section-clear", "repeat-toggle": "repeat"}


def test_section_and_repeat_controls_have_the_named_icons():
    """P2-4 A4: 区間を置く 3 つのボタンと繰り返しのスイッチに、名指しの印が付き、style.css に絵の行が在る（付けない一覧 NO_ICON には載せていない）。"""
    html = source_html()
    rules = css_icon_rules(css_text())
    for bid, icon in SECTION_BUTTON_ICONS.items():
        tag = tag_of(html, bid)
        assert tag.startswith("<button") and attr(tag, "data-icon") == icon, (bid, tag)
        assert rules.get(icon) == f"icon-{icon}.svg" and bid not in NO_ICON, (bid, icon)


def test_look_values_live_in_one_place_in_root():
    """大きさ・字との間・縦の位置は :root の変数。ボタンのアイコンの規則は変数だけを読む（数を直に書かない）。"""
    css = css_text()
    root = re.search(r":root\s*\{(.*?)\n\}", css, re.S).group(1)
    for var in ("--icon-size", "--icon-gap", "--icon-valign"):
        assert len(re.findall(rf"{var}\s*:", root)) == 1, var
        assert len(re.findall(rf"{var}\s*:", css)) == 1, f"{var} を :root 以外でも定義している"
        assert f"var({var})" in css
    rule = re.search(r"\[data-icon\]::before\s*\{(.*?)\}", css, re.S).group(1)
    assert "var(--icon-size)" in rule and "var(--icon-gap)" in rule and "var(--icon-valign)" in rule
    assert "currentColor" in rule, "色は字の色に従う"
