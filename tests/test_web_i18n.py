"""画面の文字を辞書から入れる（M7-dict 段 2a）の試験。HTML の側だけ。JavaScript（ui_core.js・ui.js）の文は段 2b。

- 条件 1（HTML の分）: 配信口が出す index.html の見える字が、直す前の一覧（tests/data/before_texts.json の html_texts）と同じ
- 条件 3（HTML の分）: 元の index.html に、使う人が目にする日本語の文が直に残っていない
- 条件 7: 起動画面の 2 つの文が、JavaScript が動かなくても、選んだ言語で出る（配信口が出す HTML の字として入っている）
- 条件 8: 辞書の無い言語・辞書が 1 つも読めないときも、配信口は index.html を出す
- 条件 14（画面の側）: 辞書は index.html に埋まって届く（辞書のための問い合わせは 0 回）。入れ替えは言語 1 つにつき 1 回
窓もブラウザも出さない。配信口は 127.0.0.1 に立てて、本物のつなぎ方で取る（tests/web_render.py）。
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from unittest import mock

import pytest

import app.server as server
import i18n_names
from stemcore import config, i18n
from web_render import WEB, kit, real_index, source_html  # noqa: F401  (kit は real_index が使う試験の道具)

CJK = re.compile("[぀-ヿ一-鿿＀-￯　-〿]")
BEFORE = config.REPO_ROOT / "tests" / "data" / "before_texts.json"
VISIBLE_ATTRS = ("aria-label", "title", "alt", "placeholder", "value")
OPEN_OTHER = "html/body/section#screen-main/header.top/button#btn-open-other"
OPEN_OTHER_JA = {"aria-label": "別の曲を開く", "title": "別の曲を開く"}
# 辞書を入れる前の版（直す前の一覧・基準のコミット）には在り、その後に、わざと外した要素の場所（場所の頭 → 理由）。
# ここに載せた場所の字だけを、直す前の側から抜いて比べる。ほかの字が減った・変わった時は、今までどおり落ちる
REMOVED_SINCE_BASE = {
    "html/body/section#screen-wait/div.wait-body/div.wait-parts":
        "待ち画面の 4 パートの帯を外した（帯は 1 本にした）",
}


# 基準・直す前の版から、わざと字を替えた要素（場所 → (前の字, 今の字の辞書の鍵, 理由)）。比べる前に、基準の側の字を今の字に読み替える。
# 場所と前の字の両方が合う物だけを読み替える（ほかの字が変わった時は、今までどおり落ちる）
CHANGED_SINCE_BASE = {
    f"html/body/section#screen-main/div.tracks/div.track/button#mute-{part}":
        ("M", "page.mute_short", "ミュートのボタンの字を、記号 1 字から言葉にした（M の 1 字では、何のボタンか分からないため）")
    for part in ("vocals", "drums", "bass", "other")
}


def _changed_text(where: str, text: str) -> str:
    if where == OPEN_OTHER and text == "別の曲を開く":
        return "開く"
    hit = CHANGED_SINCE_BASE.get(where)
    return i18n.load_file("ja")[hit[1]] if hit and text == hit[0] else text


def _removed(where: str) -> bool:
    return any(where == head or where.startswith(head + "/") for head in REMOVED_SINCE_BASE)


# 基準・直す前の版に無く、その後に、わざと足した要素の場所（場所の頭 → 理由）。REMOVED_SINCE_BASE の逆向き。
# 出した本文の側から、この場所の字と属性だけを抜いて比べる。ほかの字が増えた・減った・変わった時は、今までどおり落ちる。
# 場所の頭の当て方は 3 つ: 頭そのもの（要素の字）・頭 + "/"（中の要素）・頭 + "@"（その要素の属性）。広い頭（header.top など）は置かない
ADDED_SINCE_BASE = {
    "html/body/section#screen-select/div#drop-zone/div.row/button#btn-play-original":
        "未分離の曲を聞くボタン（P2-6b-0 D1）",
    "html/body/section#screen-main/header.top/span#main-original-badge":
        "未分離の曲の印「（分離していません）」（P2-6b-0 D1）",
    "html/body/section#screen-main/div.original-actions/p#tracks-note":
        "未分離の間の文（P2-6b-0 D1）",
    "html/body/section#screen-main/div.original-actions/button#btn-split-now":
        "未分離の曲から選ぶ画面へ戻るボタン［分離する］（P2-6b-0 D1）",
    "html/body/section#screen-main/header.top/span#export-lock":
        "書き出し（P2-2）: 口が閉じている時の鍵の印と「使えない」の文（B3b）",
    "html/body/section#screen-main/header.top/button#btn-export":
        "書き出し（P2-2）: メイン画面の「書き出す」のボタン（B3b）",
    "html/body/div#export-dialog":
        "書き出し（P2-2）: 画面の中央の書き出しの窓。中の部品の全部（B3b）",
    "html/body/section#screen-select/div#drop-zone/div#select-busy":
        "選ぶ画面の「動いています」の印（返事を待つ間だけ出る）",
    "html/body/section#screen-main/div.speed":
        "再生の速さ（P2-3 U1）: メイン画面の速さのつまみの行。名前・つまみの読み上げ・いまの %・一言・100% に戻すボタン",
    "html/body/section#screen-main/footer.transport/div.seek-row/div#section-marks":
        "区間の印（P2-4 A4）: 再生位置のバーの上の札（A・B）と帯",
    "html/body/section#screen-main/footer.transport/div#section-row":
        "区間を置くボタン（P2-4 A4）: A を置く・B を置く・区間を消す・有効でない時の一言",
    "html/body/section#screen-main/footer.transport/button#btn-prev":
        "前の曲のボタン（P2-6b 段 4b）",
    "html/body/section#screen-main/footer.transport/button#btn-next":
        "次の曲のボタン（P2-6b 段 4b）",
    "html/body/section#screen-main/footer.transport/div.repeat":
        "1 曲の繰り返しのスイッチ（P2-4 A4）: 回る矢印・Repeat の字・入切のスイッチ・効かない時の一言",
    "html/body/section#screen-select/div.row/button#btn-library-select":
        "分離済みの曲の窓を開くボタン（P2-6a-4a。選ぶ画面）",
    "html/body/section#screen-main/header.top/button#btn-library-main":
        "分離済みの曲の窓を開くボタン（P2-6a-4a。メイン画面）",
    "html/body/aside#side":
        "左の柱の曲の一覧（P2-6b 段 4a）。見出し・文・ボタンの全部",
    "html/body/div#library-dialog":
        "分離済みの曲の窓（P2-6a-4a）。画面の中央の重ねる窓。中の部品の全部",
    "html/body/section#screen-select/button#btn-settings-select":
        "既定のフォルダの設定の窓を開く歯車（040。選ぶ画面）",
    "html/body/section#screen-main/header.top/button#btn-settings-main":
        "既定のフォルダの設定の窓を開く歯車（040。メイン画面の Export の左）",
    "html/body/div#settings-dialog":
        "既定のフォルダの設定の窓（040）。中の部品の全部",
}


def _added(where: str) -> bool:
    return any(where == head or where.startswith(head + "/") or where.startswith(head + "@") for head in ADDED_SINCE_BASE)


def _without_added(items: list, where_of) -> list:  # noqa: ANN001
    """出した本文の側から、わざと足した要素の分を抜く。どの頭も 1 つも当たらない（場所の書き間違い）時は、ここで落とす。"""
    for head in ADDED_SINCE_BASE:
        assert any(where_of(e) == head or where_of(e).startswith(head + "/") or where_of(e).startswith(head + "@") for e in items), \
            f"ADDED_SINCE_BASE の場所が、出した本文に 1 つも無い（場所の書き間違い）: {head}"
    return [e for e in items if not _added(where_of(e))]
STUCK_TEXT = "画面を始められません。窓を閉じて、もう一度起こしてください。"
STARTING_TEXT = "Starting StemPlayer…"

# 元の index.html に、辞書へ入れずに残してよい見える字（(場所, 字) ごとに理由を 1 行）。日本語の文ではない物だけ
ALLOWED_RAW_TEXTS = {
    ("html/head/title", "StemPlayer"): "窓の題・道具の名前（辞書に入れない。ja.toml の先頭に書いた「訳さない物」）",
    ("html/body/section#screen-connecting/img#splash-icon@alt", "StemPlayer"): "道具の名前の絵（同上）",
    ("html/body/section#screen-main/div.tracks/div.track/span#gain-label-vocals", "100%"): "音量の数の初期の表示（ui.js が数で書き換える。文ではない）",
    ("html/body/section#screen-main/div.tracks/div.track/span#gain-label-drums", "100%"): "同上",
    ("html/body/section#screen-main/div.tracks/div.track/span#gain-label-bass", "100%"): "同上",
    ("html/body/section#screen-main/div.tracks/div.track/span#gain-label-other", "100%"): "同上",
    ("html/body/section#screen-main/div.master/span#gain-label-master", "100%"): "同上",
    ("html/body/section#screen-main/div.speed/span#speed-label", "100%"): "速さの数の初期の表示（ui.js が数で書き換える。文ではない）",
    ("html/body/section#screen-main/footer.transport/div.seek-row/span#time-pos", "0:00"): "時間の数の初期の表示（ui.js が書き換える。文ではない）",
    ("html/body/section#screen-main/footer.transport/div.seek-row/span#time-dur", "0:00"): "同上",
}


# ---------------------------------------------------------------- 道具
# 画面の骨組み（P2-6a-4a）で、5 つの画面を包んだ 2 つの div。場所の名前には入れない（入れると、今までの全部の場所の名前が変わる。
# 場所の名前は、包む前と同じ形のまま比べる）。包んだ事そのもの（5 つの section が screens の中に在る）は、tests/web_js/test_ui_library.cjs が見る
TRANSPARENT_WRAPPERS = ("div#app-body", "div#screens")


def _path(parts: list[str]) -> str:
    return "/".join(p for p in parts if p not in TRANSPARENT_WRAPPERS)


class _Texts(HTMLParser):
    """物差し（（直す前の一覧を作った台本。公開版には無い） の html_texts）と同じ拾い方: 見える字と、aria-label・title・alt・placeholder・value の値。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.out: list[dict] = []
        self.skip = 0

    @staticmethod
    def _label(tag: str, attrs: dict) -> str:
        if attrs.get("id"):
            return f"{tag}#{attrs['id']}"
        if attrs.get("class"):
            return f"{tag}.{attrs['class'].split()[0]}"
        return tag

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        a = dict(attrs)
        label = self._label(tag, a)
        for name in VISIBLE_ATTRS:
            if a.get(name) and (name != "value" or tag in ("button", "option")):
                self.out.append({"where": f"{_path(self.stack + [label])}@{name}", "text": a[name]})
        if tag in ("script", "style"):
            self.skip += 1
        if tag not in ("meta", "link", "input", "br", "img", "hr"):
            self.stack.append(label)

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in ("script", "style"):
            self.skip -= 1
        if self.stack:
            self.stack.pop()

    def handle_data(self, data):  # noqa: ANN001
        text = " ".join(data.split())
        if text and not self.skip:
            self.out.append({"where": _path(self.stack), "text": text})


def visible_texts(html: str) -> list[dict]:
    p = _Texts()
    p.feed(html)
    return p.out


class _Markers(HTMLParser):
    """印のついた要素・属性と、実際に入った字。(印の種類, 鍵, 入った字) の並び。印の種類は "text" か属性名。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[tuple] = []
        self._open: list | None = None

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        a = dict(attrs)
        for name, value in attrs:
            m = re.fullmatch(r"data-i18n-([a-z][a-z-]*)", name)
            if m:
                self.out.append((m.group(1), value, a.get(m.group(1))))
        if "data-i18n" in a:
            self._open = [a["data-i18n"], ""]

    def handle_data(self, data):  # noqa: ANN001
        if self._open is not None:
            self._open[1] += data

    def handle_endtag(self, tag):  # noqa: ANN001
        if self._open is not None:
            self.out.append(("text", self._open[0], self._open[1]))
            self._open = None


def markers(html: str) -> list[tuple]:
    p = _Markers()
    p.feed(html)
    return p.out


def catalog_in(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="i18n-catalog">(.*?)</script>', html, re.S)
    assert m, "辞書の script が無い"
    return json.loads(m.group(1))


def section(html: str, sec_id: str) -> str:
    m = re.search(rf'<section id="{sec_id}"[^>]*>(.*?)</section>', html, re.S)
    assert m, sec_id
    return m.group(1)


def write_language(directory, name: str, mapping: dict) -> None:  # noqa: ANN001
    directory.mkdir(parents=True, exist_ok=True)
    lines = []
    for key, text in mapping.items():
        sec, _, nm = key.partition(".")
        lines.append((sec, nm, text))
    out = []
    for sec in sorted({s for s, _n, _t in lines}):
        out.append(f"[{sec}]")
        for s, nm, text in lines:
            if s == sec:
                out.append(f"{nm} = {json.dumps(text, ensure_ascii=False)}")
    (directory / f"{name}.toml").write_text("\n".join(out) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 条件 1（HTML の分）
def test_served_index_visible_texts_are_the_same_as_before(real_index):
    """配信口が出す index.html の見える字（要素の字・aria-label・title・alt・value）が、直す前の一覧（42 件）と、
    同じ要素・同じ属性・同じ字・同じ並びで同じ（字は、物差しと同じ拾い方 `_Texts` で、空白を詰めてから比べる）。
    見る物: 日本語の辞書（ja）で出した本文。見ていない物: 空白の数と改行の違い（下の、基準のコミットと比べる試験が見る）・見た目（CSS）・JavaScript が後から書き換える字（段 2b の範囲）。"""
    status, headers, html = real_index()
    assert status == 200 and headers["content-type"] == "text/html; charset=utf-8"
    expected = json.loads(BEFORE.read_text(encoding="utf-8"))["html_texts"]
    assert len(expected) == 42
    kept = [e for e in expected if not _removed(e["where"])]
    assert len(kept) < len(expected), "REMOVED_SINCE_BASE の場所が、直す前の一覧に 1 つも無い（場所の書き間違い）"
    assert sum(1 for e in kept if _changed_text(e["where"], e["text"]) != e["text"]) == len(CHANGED_SINCE_BASE) + 1, "変更した場所か前の字が、直す前の一覧と合わない"
    kept = [{**e, "text": _changed_text(e["where"], e["text"])} for e in kept]
    idx = next(i for i, e in enumerate(kept) if e["where"] == OPEN_OTHER)
    kept[idx:idx] = [{"where": f"{OPEN_OTHER}@{attr}", "text": value} for attr, value in OPEN_OTHER_JA.items()]
    assert _without_added(visible_texts(html), lambda e: e["where"]) == kept


# ---------------------------------------------------------------- 条件 3（HTML の分）
def raw_text_problems(raw_html: str) -> list[str]:
    """元の index.html の、見える字の問題の一覧（空なら良い）。日本語を含む字・一覧（ALLOWED_RAW_TEXTS）に無い字・一覧にあるのに無い字。"""
    seen = {(x["where"], x["text"]) for x in visible_texts(raw_html)}
    problems = [f"日本語が直に書いてある: {w} | {t}" for w, t in sorted(seen) if CJK.search(t)]
    problems += [f"一覧に無い字が直に書いてある: {w} | {t}" for w, t in sorted(seen) if (w, t) not in ALLOWED_RAW_TEXTS and not CJK.search(t)]
    problems += [f"一覧にあるが、もう元に無い: {w} | {t}" for (w, t) in ALLOWED_RAW_TEXTS if (w, t) not in seen]
    return problems


def test_raw_index_has_no_user_facing_text_written_directly():
    """元の index.html（印のまま）には、使う人が目にする日本語の文が直に書いていない。
    見る物: 要素の字と、aria-label・title・alt・placeholder・value の値（物差しの html_texts と同じ拾い方）に、全角の字が無い・
    拾った字の全部が一覧（ALLOWED_RAW_TEXTS。1 行ごとに理由）にある。
    見ていない物: 注釈（<!-- -->）・script と style の中・lang 属性・id・class・data-* の値・ほかのファイル（ui.js・ui_core.js・style.css）。"""
    assert raw_text_problems(source_html()) == []


@pytest.mark.parametrize("mutation", [
    ("<p class=\"big\" data-i18n=\"page.select_prompt\"></p>", "<p class=\"big\">MP3・m4a・WAV を選んでください</p>"),
    ("<button id=\"btn-pick\" type=\"button\" class=\"btn\" disabled data-icon=\"folder-open\" data-i18n=\"page.pick\"></button>",
     "<button id=\"btn-pick\" type=\"button\" class=\"btn\" disabled data-icon=\"folder-open\">曲を選ぶ</button>"),
    ("data-i18n-aria-label=\"page.seek\"", "aria-label=\"再生位置\""),
    ("<p id=\"connecting-text\" class=\"splash-text\" data-i18n=\"page.splash_starting\"></p>",
     "<p id=\"connecting-text\" class=\"splash-text\">Starting StemPlayer…</p>"),
], ids=["text", "button", "aria-label", "english-sentence"])
def test_raw_index_check_fails_when_one_sentence_goes_back_to_direct_writing(mutation):
    """条件 9 の「1 か所直書きに戻すと落ちる」: 元の文の 1 か所を直書きに替えた物を、上の確かめに通すと、問題が出る
    （日本語の文は「日本語が直に書いてある」、英語の文は「一覧に無い字」）。"""
    old, new = mutation
    raw = source_html()
    assert raw.count(old) == 1, "替える元の行が 1 か所だけ在る（元の文が変わったら、この試験の行を直す）"
    assert raw_text_problems(raw) == []
    assert raw_text_problems(raw.replace(old, new)) != []


def test_every_marker_in_the_source_is_replaced_with_its_dictionary_text(real_index):
    """元の index.html の印（data-i18n・data-i18n-<属性>）の全部が、配信口の出す本文で、辞書の文（escape したもの）になっている。
    見る物: 印の数が元と出した本文で同じ・全部の鍵が辞書に在る・入った字が辞書の文と一致（入れ子の要素の中の印は入れ替わらず、ここで落ちる）。
    見ていない物: 印の無い要素・JavaScript が後から書く字。"""
    _s, _h, html = real_index()
    cat = i18n.load_file("ja")
    raw_tags = re.findall(r'\sdata-i18n(?:-[a-z][a-z-]*)?="([^"]*)"', source_html())
    got = markers(html)
    assert len(raw_tags) == len(got) > 0
    for kind, key, text in got:
        assert key in cat, key
        assert text == cat[key], (kind, key, text)
    # 属性の印は、元の同じ名前の属性が重ならず、1 つだけある
    assert len(re.findall(r'\saria-label="', html)) == len([1 for k, _k, _t in got if k == "aria-label"])


# ---------------------------------------------------------------- 条件 7: JavaScript なしで、選んだ言語で出る
def test_splash_sentences_are_in_the_served_html_inside_the_splash_section(real_index):
    """起動画面の 2 つの文が、配信口の出す HTML の字として、起動画面の部分（section#screen-connecting）の中に入っている。
    JavaScript・CSS を使わずに読める字（script を全部取っても同じ）。style.css は変えていない（CSS の遅れは別の試験が見る）。"""
    _s, _h, html = real_index()
    no_script = re.sub(r"<script\b.*?</script>", "", html, flags=re.S)
    body = section(no_script, "screen-connecting")
    assert re.search(r'<p id="connecting-text"[^>]*>' + re.escape(STARTING_TEXT) + "</p>", body)
    assert re.search(r'<p id="splash-stuck"[^>]*>' + re.escape(STUCK_TEXT) + "</p>", body)
    assert STARTING_TEXT == i18n.t("page.splash_starting") and STUCK_TEXT == i18n.t("page.splash_stuck")


def test_served_index_follows_the_language_and_a_new_dictionary_is_only_a_file(real_index, tmp_path):
    """辞書のファイルを 1 つ足して言語を選ぶだけで、画面の文字（起動画面の 2 つの文・ボタン・パート名・aria-label）が替わる。
    英語の辞書は、日本語の全部の鍵を「EN:」付きにして一時の置き場に作る（リポジトリに置かない）。"""
    ja = i18n.load_file("ja")
    write_language(tmp_path / "lang", "en", {k: "EN:" + v for k, v in ja.items()})
    i18n.use("en", tmp_path / "lang")
    status, _h, html = real_index()
    assert status == 200 and '<html lang="en">' in html
    body = section(html, "screen-connecting")
    assert f'>EN:{STARTING_TEXT}</p>' in body and f'>EN:{STUCK_TEXT}</p>' in body
    assert 'aria-label="EN:ボーカルをミュート"' in html and ">EN:曲を選ぶ</button>" in html
    assert not [x for x in visible_texts(html) if CJK.search(x["text"].replace("EN:", ""))
                and not x["text"].startswith("EN:")], "日本語のまま残った字がある"
    assert catalog_in(html) == {k: "EN:" + v for k, v in ja.items()}


# ---------------------------------------------------------------- 条件 8: 辞書が無くても、配信口は index.html を出す
@pytest.mark.parametrize("setup", ["unknown_language", "no_dictionary_at_all", "unreadable_dictionary"])
def test_server_still_serves_index_when_dictionary_is_missing(real_index, tmp_path, setup):
    """辞書の無い言語（ja に戻る）・辞書が 1 つも無い（鍵の名前が出る）・辞書が読めない（同じ）のどれでも、200 で index.html を出す。
    出た本文の、鍵の名前・ja の字が、期待どおり。窓を開く流れの側は tests/test_i18n.py の test_window_flow_runs_with_unknown_language。"""
    if setup == "unknown_language":
        # 本物の置き場に辞書が無い名前を選ぶ（言語を足した人が `xx` という名前で辞書を置いても、「辞書の無い言語」の場面を通る）
        missing = i18n_names.unused_language_name(config.REPO_ROOT / config.load()["i18n"]["dir"], "xx")
        assert not i18n.catalog_path(missing).exists()
        i18n.use(missing)
    elif setup == "no_dictionary_at_all":
        (tmp_path / "empty").mkdir()
        i18n.use("xx", tmp_path / "empty")
    else:
        (tmp_path / "bad").mkdir()
        (tmp_path / "bad" / "xx.toml").write_text("[page\nbroken", encoding="utf-8")
        (tmp_path / "bad" / "ja.toml").write_text("[page\nbroken", encoding="utf-8")
        i18n.use("xx", tmp_path / "bad")
    status, _h, html = real_index()
    assert status == 200 and html.startswith("<!DOCTYPE html>")
    body = section(html, "screen-connecting")
    if setup == "unknown_language":
        assert f">{STARTING_TEXT}</p>" in body and f">{STUCK_TEXT}</p>" in body and '<html lang="ja">' in html
        assert catalog_in(html) == i18n.load_file("ja")
    else:
        assert ">page.splash_starting</p>" in body and ">page.splash_stuck</p>" in body
        assert catalog_in(html) == {}
    assert "</html>" in html


# ---------------------------------------------------------------- render_index の細部
def test_render_index_leaves_a_page_without_markers_unchanged():
    page = "<!DOCTYPE html><html><body><p>x</p></body></html>"
    assert server.render_index(page) == page


def test_render_index_escapes_and_replaces_existing_attributes(tmp_path):
    """文の中の < & " は escape される。同じ名前の属性が元にあれば置き換える（重ならない）。自己終了の形も壊さない。"""
    write_language(tmp_path / "lang", "ja", {"page.a": 'a<b>&"c"', "page.b": "属性の文"})
    i18n.use("ja", tmp_path / "lang")
    out = server.render_index('<p data-i18n="page.a"></p><img alt="old" data-i18n-alt="page.b"/><input data-i18n-title="page.b">')
    assert '<p data-i18n="page.a">a&lt;b&gt;&amp;"c"</p>' in out
    assert '<img data-i18n-alt="page.b" alt="属性の文"/>' in out and "old" not in out
    assert '<input data-i18n-title="page.b" title="属性の文">' in out
    texts = [t for k, _k2, t in markers(out)]
    assert texts[0] == 'a<b>&"c"'


def test_render_index_missing_key_shows_the_key_name_and_is_recorded_once(tmp_path):
    write_language(tmp_path / "lang", "ja", {"page.a": "あ"})
    i18n.use("ja", tmp_path / "lang")
    events: list = []
    i18n.set_reporter(lambda event, **fields: events.append((event, fields)))
    out = server.render_index('<p data-i18n="page.none"></p><p data-i18n="page.none"></p>')
    assert out.count(">page.none</p>") == 2
    assert [e for e, _f in events] == ["i18n_key_missing"]


# ---------------------------------------------------------------- 条件 14（画面の側）
def test_catalog_is_embedded_so_the_screen_asks_for_it_zero_times(real_index):
    """辞書は index.html に埋まって届く: script の中身が、いま使う辞書（i18n.catalog()）の全部と同じ。
    辞書のための経路（問い合わせの口）は無い（api/i18n・i18n.json のような経路は 404）。script の中に `<` が生で残らない。
    見る物: 配信口の経路と、出す本文。見ていない物: JavaScript が実際に読む所（段 2b。ui.js が document から読む）。"""
    _s, _h, html = real_index()
    m = re.search(r'<script type="application/json" id="i18n-catalog">(.*?)</script>', html, re.S)
    assert m and json.loads(m.group(1)) == i18n.catalog() and "<" not in m.group(1)
    assert len(i18n.catalog()) > 50


def test_embedded_catalog_cannot_close_the_script_tag(tmp_path):
    write_language(tmp_path / "lang", "ja", {"page.evil": "</script><!-- <b>x</b> -->"})
    i18n.use("ja", tmp_path / "lang")
    out = server.render_index('<script type="application/json" id="i18n-catalog"></script><p>after</p>')
    assert out.count("</script>") == 1 and "<p>after</p>" in out
    assert catalog_in(out) == {"page.evil": "</script><!-- <b>x</b> -->"}


def test_index_is_rendered_once_per_language_and_dictionary_is_read_once(kit, tmp_path):  # noqa: F811
    """同じ index.html・同じ辞書の間は、2 回目以降の出し直しで、入れ替えも辞書の読み込みもやり直さない。言語が替われば作り直す。"""
    from app.jobs import STATE_A
    from app.server import AppServer
    from test_jobs_select_load import _in_state
    from test_server import Client

    m, _ = _in_state(kit, STATE_A)
    srv = AppServer(m, web_dir=WEB)
    srv.start()
    try:
        c = Client(srv)
        with mock.patch.object(server, "render_index", side_effect=server.render_index) as spy:
            bodies = [c.get("app/index.html")[2]]
            counts = dict(i18n.read_counts)
            assert spy.call_count == 1 and counts == {"ja": 1}
            bodies += [c.get("app/index.html")[2] for _ in range(3)]
            assert spy.call_count == 1 and i18n.read_counts == counts and len(set(bodies)) == 1
            write_language(tmp_path / "lang", "en", {k: "EN:" + v for k, v in i18n.load_file("ja").items()})
            i18n.use("en", tmp_path / "lang")
            en = c.get("app/index.html")[2]
            assert spy.call_count == 2 and en != bodies[0] and b'<html lang="en">' in en
            assert i18n.read_counts == {"en": 1}
    finally:
        srv.stop()


def test_other_web_parts_are_byte_identical_over_the_wire_and_there_is_no_dictionary_route(kit):  # noqa: F811
    """index.html 以外の画面の部品（ui.js・style.css・selftest.html）は、入れ替えず、元のファイルのバイトのまま出る。
    辞書のための経路（api/i18n.json・app/i18n.json）は無い（辞書は index.html に埋まる）。"""
    from app.jobs import STATE_A
    from app.server import AppServer
    from test_jobs_select_load import _in_state
    from test_server import Client

    m, _ = _in_state(kit, STATE_A)
    srv = AppServer(m, web_dir=WEB)
    srv.start()
    try:
        c = Client(srv)
        for name in ("ui.js", "style.css", "selftest.html"):
            st, _h, data = c.get(f"app/{name}")
            assert st == 200 and data == (WEB / name).read_bytes(), name
        assert c.get("api/i18n.json")[0] == 404 and c.get("app/i18n.json")[0] == 404
    finally:
        srv.stop()


# ---------------------------------------------------------------- 条件 18（r2 [3]）: 印は、入れ替えの読める形だけで書く
# render_index は正規表現（HTML の読み取り器ではない）。読める形は app/server.py の render_index の説明と index.html の頭の注釈にある。
# 将来 index.html に別の書き方で印を足したとき、画面の字が黙って空になるのを、出荷の前にここで止める。
MARK_NAME = re.compile(r"data-i18n", re.I)                                          # 印の名前（大文字小文字を問わず数える）
MARK_READABLE = re.compile(r'\sdata-i18n(?:-[a-z][a-z-]*)?="[A-Za-z0-9_.]+"')       # 読める形: 空白 名前="鍵"（= の前後に空白なし・二重引用符）
MARK_IN_COMMENT = re.compile(r"data-i18n[A-Za-z0-9_-]*\s*=", re.I)                  # 注釈の中の「印の形」（名前に = が続く）
COMMENT = re.compile(r"<!--.*?-->", re.S)
CATALOG_TAG = '<script type="application/json" id="i18n-catalog"></script>'
HTML_LANG = re.compile(r'<html\b[^<>]*?\slang="[^"]*"')
VOID_TAGS = ("meta", "link", "input", "br", "img", "hr")


class _MarkShape(HTMLParser):
    """印を持つタグの形の問題を集める。タグの文に < と > が 1 つずつだけ・印の数が読める形の数と同じ・字の印の要素に入れ子が無い・
    閉じるタグが無い要素（void）や自己閉じに字の印が無い・属性の印の元の属性が二重引用符で 1 つだけ。
    expect_one=True（入れ替えた後の本文を見るとき）は、属性の印で替えた属性が、ちょうど 1 つあることも見る。"""

    def __init__(self, expect_one: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.expect_one = expect_one
        self.problems: list[str] = []
        self.open: str | None = None

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        raw = self.get_starttag_text() or ""
        names = [n for n, _v in attrs]
        if self.open is not None:
            self.problems.append(f"data-i18n の要素 <{self.open}> の中に、別の要素 <{tag}> がある")
        if raw.count("<") != 1 or raw.count(">") != 1:
            self.problems.append(f"タグの中に < か > がある: {raw}")
        marks = [n for n in names if n.startswith("data-i18n")]
        if len(marks) != len(MARK_READABLE.findall(raw)):
            self.problems.append(f"読めない形の印があるタグ: {raw}")
        for n in marks:
            if n == "data-i18n":
                if tag in VOID_TAGS:
                    self.problems.append(f"閉じるタグの無い要素 <{tag}> に字の印がある")
                else:
                    self.open = tag
                continue
            attr = n[len("data-i18n-"):]
            have = names.count(attr)
            if have > 1 or (self.expect_one and have != 1):
                self.problems.append(f"属性 {attr} の数が 1 つでない（{have} 個）: {raw}")
            if have == 1 and not self.expect_one and len(re.findall(rf'\s{re.escape(attr)}="[^"]*"', raw)) != 1:
                self.problems.append(f"元の属性 {attr} が二重引用符で書かれていない（置き換えが効かない）: {raw}")

    def handle_startendtag(self, tag, attrs):  # noqa: ANN001
        if any(n == "data-i18n" for n, _v in attrs):
            self.problems.append(f"自己閉じのタグ <{tag}/> に字の印がある")
        super().handle_startendtag(tag, attrs)

    def handle_endtag(self, tag):  # noqa: ANN001
        if self.open is not None:
            if tag != self.open:
                self.problems.append(f"data-i18n の要素 <{self.open}> の中で、別の閉じるタグ </{tag}> が先に来た")
            self.open = None


def marker_problems(raw: str) -> list[str]:
    """index.html の印が、入れ替えの読める形だけで書かれているかの、問題の一覧（空なら良い）。
    見る物: 注釈の閉じ忘れ・注釈の中の印の形・読めない形の印の数（単一引用符・引用符なし・= の前後の空白・大文字）・辞書の script と html の lang が
    読める形で 1 つずつ・印を持つタグの形（上の _MarkShape）・本物の render_index で入れ替えた後に、印の数と、辞書の文になった数が同じ・
    入れ替えた後に属性が重なっていない。
    範囲: いまの index.html の印と、`_mutations()` が挙げる 15 形。見ていない物（検査器は足していない）:
    入れ替わった値が辞書とたまたま同じとき（置き換え漏れを値の一致数で数えている）・対象の属性と同じ字が別の属性の値の中にあるとき・
    ハイフンを含むタグ名／綴りの異なる閉じタグ／閉じタグの欠落／本文中の注釈・辞書の script を別の表記で足す事・`<html>` に `lang` を重ねる事。
    印の鍵の字面は、現行の鍵の規約（半角英数・_ と . だけ）の範囲だけ（空・空白・その他の字を含む鍵は、読める形としない）。"""
    problems: list[str] = []
    comments = COMMENT.findall(raw)
    if raw.count("<!--") != len(comments):
        problems.append("閉じていない注釈がある")
    problems += [f"注釈の中に印の形がある: {c[:50]}" for c in comments if MARK_IN_COMMENT.search(c)]
    body = COMMENT.sub("", raw)
    all_marks, readable = len(MARK_NAME.findall(body)), len(MARK_READABLE.findall(body))
    if all_marks != readable:
        problems.append(f"読めない形の印が {all_marks - readable} 件ある（名前 {all_marks} 件・読める形 {readable} 件）")
    if body.count(CATALOG_TAG) != 1:
        problems.append("辞書の script が読める形で 1 つだけ、ではない")
    if len(HTML_LANG.findall(body)) != 1:
        problems.append("html の lang が読める形で 1 つだけ、ではない")
    shape = _MarkShape()
    shape.feed(raw)
    shape.close()
    problems += shape.problems
    cat = i18n.active().texts
    out = server.render_index(raw)
    replaced = [1 for _kind, key, text in markers(out) if key in cat and text == cat[key]]
    if len(replaced) != readable:
        problems.append(f"印 {readable} 件のうち、辞書の文に入れ替わったのは {len(replaced)} 件")
    after = _MarkShape(expect_one=True)
    after.feed(out)
    after.close()
    problems += [f"入れ替えた後の本文: {p}" for p in after.problems if "属性" in p]
    return problems


def test_index_markers_are_written_only_in_the_readable_form():
    """元の index.html の印が、入れ替えの読める形だけで書かれている（条件 18）。
    見る物: marker_problems が見る全部（上。辞書に無い鍵の印は、置き換わった数が合わない事で落ちる。印の無いタグにも、< と > の数は見る）。
    見ていない物: marker_problems の説明の「見ていない物」の全部・index.html 以外のファイル・script の中の文字列。"""
    assert marker_problems(source_html()) == []


def _mutations() -> list[tuple[str, str, str, str]]:
    pick = '<button id="btn-pick" type="button" class="btn" disabled data-icon="folder-open" data-i18n="page.pick">'
    seek = '<input id="seek" type="range" min="0" max="0" step="any" value="0" data-i18n-aria-label="page.seek" disabled>'
    return [
        ("single-quote", 'data-i18n="page.pick"', "data-i18n='page.pick'", "読めない形の印"),
        ("space-before-equal", 'data-i18n="page.pick"', 'data-i18n ="page.pick"', "読めない形の印"),
        ("space-after-equal", 'data-i18n="page.pick"', 'data-i18n= "page.pick"', "読めない形の印"),
        ("unquoted", 'data-i18n="page.pick"', "data-i18n=page.pick", "読めない形の印"),
        ("upper-case-name", 'data-i18n="page.pick"', 'DATA-I18N="page.pick"', "読めない形の印"),
        ("in-comment", '<div id="notice"', '<!-- <p data-i18n="page.pick"></p> -->\n<div id="notice"', "注釈の中に印の形"),
        ("gt-in-attribute-value", pick, pick.replace('disabled data-icon', 'disabled title="a>b" data-icon'), "タグの中に < か >"),
        ("lt-in-attribute-value", pick, pick.replace('disabled data-icon', 'disabled title="a<b" data-icon'), "タグの中に < か >"),
        ("existing-attribute-single-quoted", seek, seek.replace("data-i18n-aria-label", "aria-label='x' data-i18n-aria-label"), "二重引用符で書かれていない"),
        ("existing-attribute-twice", seek, seek.replace("data-i18n-aria-label", 'aria-label="a" aria-label="b" data-i18n-aria-label'), "属性 aria-label の数が 1 つでない"),
        ("nested-element", 'data-i18n="page.pick"></button>', 'data-i18n="page.pick"><b></b></button>', "別の要素"),
        ("void-element", '<img id="splash-icon" ', '<img data-i18n="page.pick" id="splash-icon" ', "閉じるタグの無い要素"),
        ("catalog-script-attribute-order", CATALOG_TAG, '<script id="i18n-catalog" type="application/json"></script>', "辞書の script"),
        ("html-lang-single-quote", '<html lang="ja">', "<html lang='ja'>", "html の lang"),
        ("key-not-in-dictionary", 'data-i18n="page.pick"', 'data-i18n="page.no_such_key"', "入れ替わったのは"),
    ]


@pytest.mark.parametrize("name,old,new,expect", _mutations(), ids=[m[0] for m in _mutations()])
def test_marker_check_fails_for_each_of_the_listed_15_forms(name, old, new, expect):
    """条件 18: 元の index.html に、上に挙げた 15 形（読めない形の印・注釈の中の印・印を持つタグの値の中の < >・入れ子など）を
    1 つだけ入れると、確かめが落ちる（元のままなら落ちない。落ちる理由が、その形に当たる問題の文である事も見る）。
    見る物: 挙げた 15 形だけ（`key-not-in-dictionary` は、書式は読める形で、辞書に無い鍵の印が置き換わらない事で落ちる）。
    見ていない物: 15 形の外の書き方（`marker_problems` の説明の「見ていない物」）。"""
    raw = source_html()
    assert raw.count(old) == 1, "替える元の行が 1 か所だけ在る（元の文が変わったら、この試験の行を直す）"
    assert marker_problems(raw) == []
    problems = marker_problems(raw.replace(old, new))
    assert any(expect in p for p in problems), (name, problems)


# ---------------------------------------------------------------- 条件 1・20（HTML の分。r2 [8]）: 空白を潰さず、要素・属性ごとに前の字と当てる
class _Exact(HTMLParser):
    """見える字を、空白を潰さずに、要素・属性ごとに拾う。_Texts（物差しと同じ拾い方）と同じ場所の名前を使う。
    印のある字の要素は ("mark-text", 場所, 鍵, 中の字)、印のある属性は ("mark-attr", 場所@属性, 鍵, 値)、
    ほかは ("text", 場所, 字)・("attr", 場所@属性, 値)。同じタグの属性の並びは、属性の名前の順（入れ替えで末尾に移っても同じに見る）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.out: list[tuple] = []
        self.skip = 0
        self.mark: list | None = None

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        a = dict(attrs)
        label = _Texts._label(tag, a)
        where = _path(self.stack + [label])
        attr_marks = {n[len("data-i18n-"):]: v for n, v in attrs if n.startswith("data-i18n-")}
        for name in sorted(VISIBLE_ATTRS):
            if name in attr_marks:
                self.out.append(("mark-attr", f"{where}@{name}", attr_marks[name], a.get(name)))
            elif a.get(name) and (name != "value" or tag in ("button", "option")):
                self.out.append(("attr", f"{where}@{name}", a[name]))
        if tag in ("script", "style"):
            self.skip += 1
        if tag not in VOID_TAGS:
            self.stack.append(label)
            if "data-i18n" in a:
                self.mark = [_path(self.stack), a["data-i18n"], ""]

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in ("script", "style"):
            self.skip -= 1
        if self.mark is not None:
            self.out.append(("mark-text", self.mark[0], self.mark[1], self.mark[2]))
            self.mark = None
        if self.stack:
            self.stack.pop()

    def handle_data(self, data):  # noqa: ANN001
        if self.mark is not None:
            self.mark[2] += data
        elif not self.skip and data.strip():          # 要素の間だけの空白・改行は見ない（字を持つ物の前後の空白は、そのまま残す）
            self.out.append(("text", _path(self.stack), data))


def exact_entries(html: str) -> list[tuple]:
    p = _Exact()
    p.feed(html.replace("\r\n", "\n"))
    p.close()
    return p.out


def flatten(entries: list[tuple]) -> list[tuple]:
    """印のある物を、印の無い物と同じ形（種類・場所・字）にする。同じ場所の続く字は 1 つにする（注釈をまたいで割れた字を揃える）。"""
    out: list[tuple] = []
    for e in entries:
        item = ("text", e[1], e[3]) if e[0] == "mark-text" else ("attr", e[1], e[3]) if e[0] == "mark-attr" else e
        if out and item[0] == "text" and out[-1][0] == "text" and out[-1][1] == item[1]:
            out[-1] = ("text", item[1], out[-1][2] + item[2])
        else:
            out.append(item)
    return out


def test_served_index_texts_equal_the_base_commit_texts_for_each_element_and_attribute(real_index):
    """配信口が出す index.html の字が、基準のコミット（BASE_COMMIT。`git show` で抜く）の index.html の字と、要素・属性ごとに、
    印のある要素では空白を潰さず（字の前後の空白・字の中の連続した空白・改行も）同じ。印と要素の対応は、元の index.html と出した本文で、
    印の位置・鍵が同じで、入った字が辞書の文と 1 字も違わない。
    見る物: 字を持つ要素の字・aria-label・title・alt・placeholder・value の値（日本語の辞書 ja）。
    比べる前の揃え方: 両方（出した本文と基準）とも、改行の CRLF を LF にする。基準の側は印が無いので、基準の側では空白だけのデータ片を
    捨てる（出した本文の印のある要素の字が、基準の同じ場所の字と同じ事は、空白も含めて比べる）。
    見ていない物: 印の無い要素の空白（空白以外を含まないデータ片は捨てる。前置・後置・途中の空白だけの片）・要素の間だけの空白・改行・
    CRLF と LF の違い・印の無い属性の、空と欠落の区別（印の無い value は button と option だけ）・注釈・script と style の中・見た目（CSS）・
    JavaScript が後から書く字・基準に無く今の版で足した要素のうち、比べる項目（字・上の 5 つの属性・印）を増やさず、ほかの項目の場所の
    名前も変えない物（例: 末尾の空の `<div></div>`。比べる項目を増やす・場所を変える要素なら落ちる）。"""
    from test_i18n import base_blob

    _s, _h, served = real_index()
    cat = i18n.active().texts
    got, raw = exact_entries(served), exact_entries(source_html())
    marks = [(e[0], e[1], e[2]) for e in got if e[0].startswith("mark")]
    assert marks == [(e[0], e[1], e[2]) for e in raw if e[0].startswith("mark")], "印の位置・鍵が、元と出した本文で違う"
    assert len(marks) == len(MARK_READABLE.findall(COMMENT.sub("", source_html()))) > 0
    for e in got:
        if e[0].startswith("mark"):
            assert e[2] in cat and e[3] == cat[e[2]], e
    base = exact_entries(base_blob("app/web/index.html").decode("utf-8"))
    base_kept = [e for e in flatten(base) if not _removed(e[1])]
    assert len(base_kept) < len(flatten(base)), "REMOVED_SINCE_BASE の場所が、基準のコミットに 1 つも無い（場所の書き間違い）"
    base_kept = [(e[0], e[1], _changed_text(e[1], e[2]), *e[3:]) if e[0] == "text" else e for e in base_kept]
    idx = next(i for i, e in enumerate(base_kept) if e[1] == OPEN_OTHER)
    base_kept[idx:idx] = [("attr", f"{OPEN_OTHER}@{attr}", value) for attr, value in OPEN_OTHER_JA.items()]
    assert _without_added(flatten(got), lambda e: e[1]) == base_kept
    assert len([e for e in flatten(base) if e[0] == "attr"]) > 10, "属性の字が拾えている"


@pytest.mark.parametrize("lang,library,open_other,pick", [
    ("ja", ("分離済み", "分離済みの曲"), ("開く", "別の曲を開く"), "曲を選ぶ"),
    ("en", ("Separated", "Separated songs"), ("Open", "Open Another Song"), "Select Song"),
])
def test_f6_short_main_labels_and_long_accessible_names(real_index, lang, library, open_other, pick):
    i18n.use(lang)
    status, _, body = real_index()
    assert status == 200
    values = {e[1]: e[2] for e in flatten(exact_entries(body))}

    def by_id(button):
        matches = [where for where in values if where.endswith(f"/button#{button}")]
        assert len(matches) == 1, button
        return matches[0]

    assert values[by_id("btn-pick")] == pick
    assert values[by_id("btn-library-select")] == library[1]
    assert values["html/body/div#library-dialog/div.modal-card/h2.modal-title"] == library[1]
    for button, (short, long) in [("btn-library-main", library), ("btn-open-other", open_other)]:
        where = by_id(button)
        assert (values[where], values.get(f"{where}@title"), values.get(f"{where}@aria-label")) == (short, long, long)


def test_added_since_base_covers_only_the_named_elements():
    """ADDED_SINCE_BASE が当たるのは名指しした 3 つの要素（と、その中・属性）だけ。広い頭（header.top）・隣の要素・名前の前方一致は当たらない。
    ほかの字が変わった時に、上の 2 つの比べが落ちる力を残す。"""
    top = "html/body/section#screen-main/header.top"
    assert _added(f"{top}/button#btn-export") and _added(f"{top}/span#export-lock")
    assert _added("html/body/div#export-dialog") and _added("html/body/div#export-dialog/div.modal-card/h2.modal-title")
    assert _added("html/body/div#export-dialog@aria-label")
    for where in (top, f"{top}/button#btn-open-other", f"{top}/h1#main-title", f"{top}/button#btn-export2",
                  "html/body/div#export-dialogx", "html/body/section#screen-main/div.tracks"):
        assert not _added(where), where
    # 抜き取りの確かめ: 名指しした要素の外に字が増えた物は、抜かれずに残る
    items = [{"where": f"{top}/button#btn-export", "text": "a"}, {"where": f"{top}/button#btn-new", "text": "b"},
             {"where": "html/body/div#export-dialog", "text": "c"}, {"where": f"{top}/span#export-lock", "text": "d"},
             {"where": "html/body/section#screen-select/div#drop-zone/div#select-busy/p.sub", "text": "e"},
             {"where": "html/body/section#screen-main/div.speed/button#speed-reset", "text": "f"},
             {"where": "html/body/section#screen-main/footer.transport/div.seek-row/div#section-marks/span#section-flag-a", "text": "g"},
             {"where": "html/body/section#screen-main/footer.transport/div#section-row/button#section-clear", "text": "h"},
             {"where": "html/body/section#screen-main/footer.transport/div.repeat/button#repeat-toggle/span.repeat-name", "text": "i"},
             {"where": "html/body/section#screen-select/div.row/button#btn-library-select", "text": "j"},
             {"where": "html/body/section#screen-main/header.top/button#btn-library-main", "text": "k"},
             {"where": "html/body/div#library-dialog/div.modal-card/h2.modal-title", "text": "l"},
             {"where": "html/body/section#screen-select/div#drop-zone/div.row/button#btn-play-original", "text": "m"},
             {"where": "html/body/section#screen-main/header.top/span#main-original-badge", "text": "n"},
             {"where": "html/body/section#screen-main/div.original-actions/p#tracks-note", "text": "o"},
             {"where": "html/body/section#screen-main/div.original-actions/button#btn-split-now", "text": "p"},
             {"where": "html/body/aside#side/button#playlist-pick", "text": "q"},
             {"where": "html/body/section#screen-select/button#btn-settings-select@title", "text": "t"},
             {"where": "html/body/section#screen-main/header.top/button#btn-settings-main@title", "text": "u"},
             {"where": "html/body/div#settings-dialog/div.modal-card/h2.modal-title", "text": "v"},
             {"where": "html/body/section#screen-main/footer.transport/button#btn-prev", "text": "r"},
             {"where": "html/body/section#screen-main/footer.transport/button#btn-next", "text": "s"}]
    # 隣の要素（再生ボタン・バー）は、足した要素の頭に当たらない
    assert not _added("html/body/section#screen-main/footer.transport/button#btn-play")
    assert not _added("html/body/section#screen-main/footer.transport/div.seek-row/input#seek@aria-label")
    assert _added("html/body/section#screen-main/div.speed@aria-label") and not _added("html/body/section#screen-main/div.speedx")
    assert [e["text"] for e in _without_added(items, lambda e: e["where"])] == ["b"]


def test_exact_comparison_sees_a_whitespace_difference_and_a_swapped_element():
    """上の比べの道具の確かめ: 印のある要素の、字の前後の空白 1 つ・同じ字の別の要素への入れ替えを、見逃さない（物差しの比べは空白を潰すので見逃す）。
    見ていない物: 印の無い要素の空白（上の試験の「見ていない物」）。"""
    base = '<p id="a" data-i18n="k.a">曲を選ぶ</p><p id="b">次</p>'
    same = flatten(exact_entries(base))
    assert flatten(exact_entries(base.replace("曲を選ぶ", " 曲を選ぶ"))) != same
    assert flatten(exact_entries(base.replace("曲を選ぶ", "曲を選ぶ\n"))) != same
    assert flatten(exact_entries('<p id="b" data-i18n="k.a">曲を選ぶ</p><p id="a">次</p>')) != same
    assert [e[0] for e in exact_entries(base)] == ["mark-text", "text"]

