"""画面の文字を辞書から取る（M7-dict 段 2b）の試験。JavaScript の側（app/web/ui_core.js・ui.js）と README。
HTML の側は tests/test_web_i18n.py（段 2a）、辞書の仕組みと Python の側は tests/test_i18n.py（段 1）。

- 条件 1（JavaScript の分）: 物差し（tests/data/before_texts.json の js_literals）のうち、使う人が目にする文の全部が、いまの辞書の文と同じ字。
  「同じ場面で画面に入る」ほうは node の試験（tests/web_js/test_core.cjs・test_ui.cjs）が、直す前の字（core_support.cjs の JA）と比べる
- 条件 3（JavaScript の分）: ui_core.js・ui.js の字の列に、使う人が目にする日本語の文が直に残っていない（除く物は JS_EXCLUDED。1 行ごとに理由）
- 条件 6: 画面の鍵の全部が、辞書にある（点検は tests/test_i18n.py の test_keys_in_code_exist_and_every_key_is_used が、JavaScript の中の鍵も拾う）
- 条件 9（JavaScript の分）: 1 か所を直書きに戻すと、条件 3 の確かめが落ちる
- 条件 13: README の「言語を足すとき」の節の、パス・設定の鍵・命令の試験が実在する
- 条件 14（画面の側）: 辞書のための問い合わせを増やしていない（埋め込みを読むだけ）
窓もブラウザも出さない。
"""
from __future__ import annotations

import json
import re

import pytest

from stemcore import config, i18n

REPO = config.REPO_ROOT
WEB = REPO / "app" / "web"
BEFORE = REPO / "tests" / "data" / "before_texts.json"
CJK = re.compile("[぀-ヿ一-鿿＀-￯　-〿]")
JS_FILES = ("ui_core.js", "ui.js")

# 訳さない物（D5）: 開発者向けの例外の文。使う人の画面には出ず、直した人が読む。1 行ごとに理由
JS_EXCLUDED = {
    ("ui_core.js", "base は末尾が / の文字列"): "create の引数の誤り。作る側（ui.js の boot）が読む例外",
    ("ui_core.js", "loader.loadStems が無い"): "create の引数の誤り。作る側が読む例外",
    ("ui_core.js", "パートが不正: "): "setGain・toggleMute の引数の誤り（2 か所）。呼ぶ側が読む例外",
    ("ui_core.js", "音量は数"): "setGain の引数の誤り。呼ぶ側が読む例外",
    ("ui_core.js", "全体の音量は数"): "setMasterGain の引数の誤り。呼ぶ側が読む例外",
    ("ui.js", "入口の URL の形が違う: "): "boot が入口の URL を読めないときの例外。窓を作る側が読む",
    ("ui.js", "index.html に id が無い: "): "画面の部品の id の欠け。作った人が読む例外",
}


def js_literals_at(text: str) -> list[tuple[int, str, int]]:
    """JavaScript の字の列（'…'・"…"・`…`）を、注釈（// と /* */）の外から全部拾う。(行, 字, 開きの引用符の位置) の並び。
    見る物: 引用符で囲んだ字。正規表現のリテラルの中身は字の列として拾わない（引用符を含む正規表現は 2 ファイルに無い）。
    見ていない物: 注釈の中・テンプレートの `${…}` の中の入れ子の字・実行時に作る文字。"""
    out: list[tuple[int, str, int]] = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += text.count("\n", i, j)
            i = j
        elif c in "'\"`":
            q, j, buf, start, at = c, i + 1, [], line, i
            while j < n and text[j] != q:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                    continue
                if text[j] == "\n":
                    line += 1
                buf.append(text[j])
                j += 1
            out.append((start, "".join(buf), at))
            i = j + 1
        else:
            i += 1
    return out


def js_string_literals(text: str) -> list[tuple[int, str]]:
    """js_literals_at の (行, 字) だけ。"""
    return [(ln, s) for ln, s, _at in js_literals_at(text)]


# 除く物（JS_EXCLUDED）は、その字が `throw new Error(` などの最初の引数である所だけ（開発者向けの例外の文）。
# 同じ字を画面へ出す所に書いても通らない（ファイルと字の組だけで除くと、そうなってしまう）
THROW_ARGUMENT = re.compile(r"throw\s+new\s+(?:Error|TypeError|RangeError)\(\s*$")


def direct_text_problems(name: str, text: str) -> list[str]:
    """日本語を含む字の列が、除く物の一覧（JS_EXCLUDED）に無い物、または除く物でも `throw new Error(` の引数でない物の一覧（空なら良い）。"""
    out = []
    for ln, s, at in js_literals_at(text):
        if not CJK.search(s):
            continue
        if (name, s) not in JS_EXCLUDED:
            out.append(f"{name}:{ln} 日本語が直に書いてある: {s}")
        elif not THROW_ARGUMENT.search(text[:at]):
            out.append(f"{name}:{ln} 除く物の字が、例外の文以外の所に書いてある: {s}")
    return out


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 条件 3
@pytest.mark.parametrize("name", JS_FILES)
def test_no_user_facing_japanese_written_directly_in_js(name):
    """ui_core.js・ui.js の字の列に、使う人が目にする日本語の文が直に書いていない。
    見る物: 2 ファイルの字の列（注釈の外）の、全角の字を含む物。除く物は JS_EXCLUDED（開発者向けの例外の文）だけで、
    その字が `throw new Error(`（TypeError・RangeError を含む）の最初の引数である所だけ。同じ字を画面へ出す所に書けば落ちる。
    見ていない物: 注釈・ほかのファイル（mixer.js・loader.js・selftest.js・index.html は別の試験）・全角の字を含まない文（英語の文）・
    例外の文が実際に画面へ流れない事（`throw` の引数である事で決める。例外を捕まえて画面へ出す所が将来できても、この試験は見ない）・
    例外の文の一部だけを日本語にして残す書き方（`throw new Error('…' + 日本語の変数)` の中身）・字の列を連結して作る文。"""
    assert direct_text_problems(name, source(name)) == []


def test_excluded_list_has_no_stale_rows():
    """除く物の一覧の全部が、いまも元のファイルに在る（消えた行・字が変わった行が残らない）。"""
    seen = {(name, s) for name in JS_FILES for _ln, s in js_string_literals(source(name))}
    assert sorted(set(JS_EXCLUDED) - seen) == []


@pytest.mark.parametrize("mutation", [
    ("ui_core.js", "offline: 'screen.offline',", "offline: 'アプリと通信できません。アプリを開き直してください',"),
    ("ui_core.js", "not_found: 'screen.load_not_found',", "not_found: '音のデータが見つかりませんでした。もう一度曲を選んでください',"),
    ("ui.js", "tr('page.pause')", "'一時停止'"),
    ("ui.js", "tr('progress.cancel')", "'中止しています'"),
], ids=["core-offline", "core-load-kind", "ui-pause", "ui-cancel"])
def test_direct_writing_check_fails_when_one_sentence_goes_back(mutation):
    """条件 9: 辞書から引く 1 か所を直書きに戻した物を上の確かめに通すと、問題が出る（元のままなら出ない）。"""
    name, old, new = mutation
    text = source(name)
    assert text.count(old) == 1, "替える元の行が 1 か所だけ在る（元の行が変わったら、この試験の行を直す）"
    assert direct_text_problems(name, text) == []
    assert direct_text_problems(name, text.replace(old, new)) != []


@pytest.mark.parametrize("mutation", [
    ("ui.js", "tr('page.pause')", "'入口の URL の形が違う: '"),
    ("ui_core.js", "offline: 'screen.offline',", "offline: 'パートが不正: ',"),
], ids=["ui-excluded-text-shown-on-screen", "core-excluded-text-as-key-table-value"])
def test_excluded_text_outside_a_throw_argument_is_not_excluded(mutation):
    """r2 [10]: 除く物の字（例外の文）を、画面へ出す所（`throw new Error(` の引数でない所）に書くと、確かめが落ちる（元のままなら落ちない）。"""
    name, old, new = mutation
    text = source(name)
    assert text.count(old) == 1, "替える元の行が 1 か所だけ在る（元の行が変わったら、この試験の行を直す）"
    assert direct_text_problems(name, text) == []
    problems = direct_text_problems(name, text.replace(old, new))
    assert any("例外の文以外の所" in p for p in problems), problems


def test_scanner_reads_strings_outside_comments_only():
    sample = "const a = 'あ'; // 'い'\n/* 'う' */ const b = \"え\\\"お\"; const c = `か`;\n"
    assert js_string_literals(sample) == [(1, "あ"), (2, "え\"お"), (2, "か")]
    assert [sample[at] for _ln, _s, at in js_literals_at(sample)] == ["'", '"', "`"]


# ---------------------------------------------------------------- 条件 1
def test_ruler_texts_for_js_are_all_accounted_for():
    """物差しの js_literals（直す前の ui_core.js・ui.js の日本語の字の列）の全部が、(a) 除く物の一覧か、(b) いまの辞書の文のどれか。
    (b) の字は、辞書の鍵のうち、JavaScript が引いている鍵の文のどれかと同じ字。
    見る物: 物差しの全 21 件。見ていない物: 画面に出る場面（node の試験が見る）。"""
    ruler = json.loads(BEFORE.read_text(encoding="utf-8"))["js_literals"]
    assert len(ruler) == 21
    texts = i18n.catalog()
    used_keys = set()
    for name in JS_FILES:
        used_keys |= {s for _ln, s in js_string_literals(source(name)) if s in texts}
    used_texts = {texts[k] for k in used_keys}
    excluded_texts = {t for (_f, t) in JS_EXCLUDED}
    visible = [r["text"] for r in ruler if r["text"] not in excluded_texts]
    assert len(visible) == 9 + 2 + 2, "使う人が目にする文は、ui_core.js の 9 件と ui.js の 2 か所 × 2 の 13 件"
    assert sorted(set(visible) - used_texts) == []
    assert {r["text"] for r in ruler if r["text"] in excluded_texts} == excluded_texts


def test_node_expected_texts_are_the_ruler_texts():
    """node の試験が「同じ場面で同じ字」を比べる直す前の字（core_support.cjs の JA）が、物差しの字と同じ。"""
    ruler = {r["text"] for r in json.loads(BEFORE.read_text(encoding="utf-8"))["js_literals"]
             if r["file"] == "app/web/ui_core.js"}
    support = (REPO / "tests" / "web_js" / "core_support.cjs").read_text(encoding="utf-8")
    block = re.search(r"const JA = Object\.freeze\(\{(.*?)\}\);", support, re.S).group(1)
    ja = set(re.findall(r"^\s+\w+: '(.*)',$", block, re.M))
    assert len(ja) == 9 and ja <= ruler


# ---------------------------------------------------------------- 条件 6・D3
def test_screen_keys_are_written_as_plain_strings_and_exist_in_the_dictionary():
    """画面の鍵は、引用符で囲んだ「節.名前」を直に書いてある（つなぎ合わせない）。辞書の全部の言語に在る。
    見る物: ui_core.js と ui.js の中の、引用符で囲んだ `screen.`・`job.`・`progress.`・`page.` で始まる鍵の形の文字列の全部
    （KEYS・LOAD_KEYS・tr(...) の引数は、いまこの形で書いてある）。
    見ていない物: ほかの節の名前で始まる鍵・字をつないで組み立てた鍵（`'load_' +` の形 1 つだけ、無い事を見る）・鍵が実際に引かれる場面。"""
    core = source("ui_core.js")
    keys = set(re.findall(r"['\"]((?:screen|job|progress|page)\.[a-z][a-z0-9_]*)['\"]", core + source("ui.js")))
    assert {"screen.offline", "job.stuck", "progress.cancel", "progress.load", "page.pause", "page.play"} <= keys
    assert len([k for k in keys if k.startswith("screen.")]) == 6
    assert "'load_' +" not in core and "load_' +" not in core
    for path in sorted(i18n.catalog_path("ja").parent.glob("*.toml")):
        flat = i18n.load_file(path.stem)
        assert sorted(k for k in keys if k not in flat) == [], path.name


# ---------------------------------------------------------------- 条件 14
def test_screen_does_not_ask_the_parent_for_the_dictionary():
    """辞書は index.html の script から読むだけ。ui_core.js・ui.js の字の列に、辞書のための問い合わせ先（i18n・lang・.toml・.json の経路）が無い。
    見る物: 2 ファイルの字の列。見ていない物: 配信口の経路（tests/test_web_i18n.py が、辞書のための経路が無い事を見る）。"""
    bad = [s for name in JS_FILES for _ln, s in js_string_literals(source(name))
           if re.search(r"i18n|lang/|\.toml|\.json", s) and s != "i18n-catalog" and not s.startswith("i18n_")]
    assert bad == []
    ui = source("ui.js")
    assert ui.count("getElementById('i18n-catalog')") == 1 and "fetch" not in ui.replace("fetchFn", "")


# ---------------------------------------------------------------- 条件 13（README）
def readme_section() -> str:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    m = re.search(r"^## 言語を足すとき\n(.*?)(?=^## )", text, re.S | re.M)
    assert m, "README に「言語を足すとき」の節が在る"
    return m.group(1)


def test_readme_add_language_section_names_exist_in_the_real_files():
    """README の「言語を足すとき」の節の、中に書いた名前（パス・設定の鍵・節の名前・命令が指す試験のファイル）が、実物に在る。
    見る物: 節の中のバッククォートで囲んだ名前（ファイル・フォルダ・設定の鍵・節の名前・命令が指す試験のファイル）の実在・
    起動画面の 2 つの文が、辞書の文と README の字で同じ。
    起動画面の 2 つ目の文（`page.splash_stuck`）は、全文でなく冒頭「画面を始められません。」だけを README の字と当てる。
    見ていない物: 命令の形と、命令が実際に通る事（この試験は、命令の実行ファイル・選択肢・順序が変わっても通る。
    tests/test_i18n_add_language.py が、実行ファイルより後ろの引数の列が決まった形と同じ事を確かめ〔違えば回す前に落ちる〕、
    完全な別の言語を選んだ写しの中で回して見る。そこでも、実行ファイルは在る事だけ見て、いま動いている Python に替えて回す）・
    手順の文章の意味・訳の中身。"""
    sec = readme_section()
    cfg = config.load()["i18n"]
    names = set(re.findall(r"`([^`]+)`", sec))
    for key in ("language", "dir", "fallback_language"):
        assert f"`{key}`" in sec and key in cfg
    assert cfg["dir"] == "config/lang" and "`config/lang/ja.toml`" in sec
    assert (REPO / "config" / "lang" / "ja.toml").is_file() and (REPO / "config" / "default.toml").is_file()
    assert (REPO / cfg["dir"] / f"{cfg['language']}.toml").is_file()
    cmds = [n for n in names if "pytest" in n]
    assert len(cmds) == 1
    target = re.search(r"pytest (\S+)", cmds[0]).group(1)
    assert (REPO / target).is_file()
    assert "`[i18n]`" in sec and "[page]" in sec and "page" in {k.split(".")[0] for k in i18n.catalog()}
    i18n.use()  # README が引く画面の文は、設定どおりの言語（既定 en）の文。試験の既定（ja）から戻す
    assert config.load()["i18n"]["language"] == "en"  # README の引用は、既定の言語（en）の文。既定を替えたら README と下の字も替える
    head = "Could not start the screen."
    for sentence in (i18n.t("page.splash_starting"), head):
        assert sentence in sec
    assert i18n.t("page.splash_stuck").startswith(head)
