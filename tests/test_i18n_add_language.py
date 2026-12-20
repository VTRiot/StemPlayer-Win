"""README「言語を足すとき」の手順が、実際に通る（M7-dict r2 [2]・条件 17）。

一時の置き場に、リポジトリの必要な部分の写しを作り、README の手順 1〜3 のとおりに、完全な別の言語の辞書を足して
`[i18n] language` をその言語にしてから、手順 4 の命令（README の本文から読み取る）を回す。通れば、言語を足した人が最初に回す
試験が、訳が完全なら赤くならない。

見る物: (1) README の命令の、実行体より後ろの引数が、決まった形（`-m pytest tests/test_i18n.py -q`）と同じである事（`-k` で絞っていない）。
(2) その命令が、写しの中で、別の言語を選んだ状態で通る事。写しの元の設定が `ja` のときと、既に別の言語を選んでいるときの 2 通り
（設定の `[i18n]` の節の `language` の行は今の値が何でも書き換え、足す言語の名前は辞書の置き場に無い名前を選ぶ。
写した時点で置き場に在った辞書は、どれも 1 バイトも変えない。置き場に辞書がいくつ在っても、名前は尽きない）。
設定の書式の前提: `[i18n]` の節の中に、行頭から `language = "…"`（二重引用符・`=` の前後に空白 1 つ）の行が 1 つ在る事。違う書式なら、この試験は落ちる。
見ていない物: (1) 手順 1〜3 を README の本文から読んでいない事（辞書の写し方・訳し方・設定の書き換えは、この試験のコードに固定している）
(2) 実行体は README の物が在る事だけ見て、実際の実行は `sys.executable`（いま動いている Python）に置き換えている事
(3) 手順の文章の意味 (4) 手順 4 の命令の対象より外の試験（画面・窓の試験）が、別の言語で通るか。
それらは `tests/conftest.py` の自動の道具が日本語に固定している。(5) 訳の中身。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import i18n_names
from stemcore import config

REPO = config.REPO_ROOT
NEW_LANGUAGE = "en"  # README の例と同じ名前（辞書の置き場に無いときに選ぶ。有れば、番号を付けた名前）
README_ARGS = ["-m", "pytest", "tests/test_i18n.py", "-q"]  # README の命令の、実行体より後ろ。README の命令を替えたら、ここも替える
SECTION = re.compile(r"^## 言語を足すとき\n(.*?)(?=^## )", re.S | re.M)
I18N_SECTION = re.compile(r"^\[i18n\][^\n]*\n(.*?)(?=^\[|\Z)", re.S | re.M)  # 設定の `[i18n]` の節の中身（次の節の頭か、ファイルの終わりまで）
LANGUAGE_LINE = re.compile(r'^language = "[^"]*"', re.M)  # 節の中の `language` の行（`fallback_language` は行頭が違うので当たらない）。今の値は問わない
VALUE_AT_LINE_START = re.compile(r'^(\s*[A-Za-z0-9_]+ = ")', re.M)
MARK = "[translated] "  # 訳したしるし（値の先頭に付ける。波括弧は触らない）


def readme_command() -> list:
    """README の「言語を足すとき」の節から、pytest を回す命令（バッククォートで囲んだ 1 行）を読み取り、語に分ける。"""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    section = SECTION.search(text)
    assert section, "README に「言語を足すとき」の節が在る"
    spans = [s for s in re.findall(r"`([^`]+)`", section.group(1)) if "-m pytest" in s]
    assert len(spans) == 1, spans
    return spans[0].split()


def copy_needed_parts(dest: Path) -> None:
    """製品・試験・設定・辞書・物差しを、一時の置き場へ写す（控え・キャッシュ・窓の試験の道具は写さない）。"""
    skip = shutil.ignore_patterns("__pycache__", "*.bak*", "*.pyc", "web_js", "node_modules")
    for name in ("stemcore", "app", "tests"):
        shutil.copytree(REPO / name, dest / name, ignore=skip)
    (dest / "config").mkdir()
    shutil.copy2(REPO / "config" / "default.toml", dest / "config" / "default.toml")
    shutil.copytree(REPO / "config" / "lang", dest / "config" / "lang", ignore=skip)


def free_language_name(lang_dir: Path) -> str:
    """辞書の置き場に、まだ無い名前を選ぶ（既にある辞書を上書きしない。辞書がいくつ在っても選べる）。"""
    return i18n_names.unused_language_name(lang_dir, NEW_LANGUAGE)


def set_language(text: str, name: str) -> str:
    """設定の文の、`[i18n]` の節の中の `language` の行だけを `name` に書き換えて返す（ほかの節の同じ形の行には触らない）。"""
    section = I18N_SECTION.search(text)
    assert section, "設定に [i18n] の節が在る"
    body, count = LANGUAGE_LINE.subn(f'language = "{name}"', section.group(1), count=1)
    assert count == 1, "[i18n] の節に、行頭から language = \"…\" の行が在る"
    return text[:section.start(1)] + body + text[section.end(1):]


def write_dictionary_and_choose_it(dest: Path, mark: str) -> str:
    """README の手順 1〜3: 辞書を写して訳し（値の先頭にしるし `mark` を付ける）、設定の言語をその名前にする。
    名前は置き場に無い物を選び、設定の `[i18n] language` の行は、今の値が何でも書き換える。足した言語の名前を返す。"""
    lang_dir = dest / "config" / "lang"
    name = free_language_name(lang_dir)
    new = lang_dir / f"{name}.toml"
    assert not new.exists()
    ja_text = (lang_dir / "ja.toml").read_text(encoding="utf-8")
    new.write_text(VALUE_AT_LINE_START.sub(lambda m: m.group(1) + mark, ja_text), encoding="utf-8")
    cfg = dest / "config" / "default.toml"
    cfg.write_text(set_language(cfg.read_text(encoding="utf-8"), name), encoding="utf-8")
    return name


def dictionary_bytes(lang_dir: Path) -> dict:
    """置き場の辞書の、名前ごとのバイト列（書き換えていない事を比べるための控え）。"""
    return {p.name: p.read_bytes() for p in sorted(lang_dir.glob("*.toml"))}


def test_readme_command_passes_after_adding_a_complete_language(tmp_path):
    _run_readme_command_after_adding_a_language(tmp_path, another_language_already_chosen=False)


def test_readme_command_passes_when_the_copied_config_already_chose_another_language(tmp_path):
    """元の設定が `ja` 以外（README どおりに言語を足した人の作業ツリー）の写しでも通り、既にある辞書を上書きしない。"""
    _run_readme_command_after_adding_a_language(tmp_path, another_language_already_chosen=True)


def test_english_is_the_default_language_and_japanese_is_the_fallback():
    """P2-1a 条件 2: リポジトリの設定の既定の言語が `en`、戻し先が `ja`。設定どおり（`i18n.use()`）で、英語の辞書が選ばれる。
    この試験は、言語を足した写しの中では回らない（README の命令は `tests/test_i18n.py` だけ。言語を足せば既定が替わるので、ここに置く）。
    見る物: 設定の 2 つの値と、`i18n.use()` が選んだ言語。見ていない物: 画面の見え方（exe で見る）。"""
    from stemcore import i18n

    cfg = config.load()["i18n"]
    assert cfg["language"] == "en" and cfg["fallback_language"] == "ja"
    i18n.use()
    assert i18n.active().language == "en"


def test_set_language_touches_only_the_i18n_section():
    """設定の書き換えが、`[i18n]` の節の `language` の行だけに当たる（同じ形の行が、前の節・後ろの節に在っても触らない）。"""
    text = '[other]\nlanguage = "keep1"\n\n[i18n]\n# 言語\nfallback_language = "ja"\nlanguage = "ja"\n\n[last]\nlanguage = "keep2"\n'
    changed = set_language(text, "en")
    assert changed == text.replace('language = "ja"\n\n[last]', 'language = "en"\n\n[last]')
    assert tomllib.loads(changed) == {"other": {"language": "keep1"}, "i18n": {"fallback_language": "ja", "language": "en"},
                                      "last": {"language": "keep2"}}
    assert tomllib.loads(set_language('[i18n]\nlanguage = "de"', "en")) == {"i18n": {"language": "en"}}  # 節がファイルの終わりまで


def test_free_language_name_never_runs_out_and_never_picks_an_existing_dictionary(tmp_path):
    """足す言語の名前は、置き場に辞書がいくつ在っても選べて、在る辞書の名前（大文字と小文字の違いを含む）には当たらない。"""
    assert free_language_name(tmp_path) == NEW_LANGUAGE
    for name in ("ja", "EN", "de", "fr", "es", "xx", f"{NEW_LANGUAGE}1"):
        (tmp_path / f"{name}.toml").write_text("", encoding="utf-8")
    picked = free_language_name(tmp_path)
    assert picked == f"{NEW_LANGUAGE}2" and not (tmp_path / f"{picked}.toml").exists()


def _run_readme_command_after_adding_a_language(tmp_path, another_language_already_chosen: bool) -> str:
    cmd = readme_command()
    exe = REPO / cmd[0].replace("\\", "/")
    if not exe.is_file():
        pytest.skip(f"README の命令の実行体が無い（手順 3 の環境 .venv を作ってから回す）: {cmd[0]}")
    assert cmd[1:] == README_ARGS, cmd  # `-k` などで絞っていない（見ているのは引数の形。手順 1〜3 は本文から読んでいない）
    target = next(a for a in cmd[3:] if not a.startswith("-"))
    assert (REPO / target).is_file(), target

    copy_needed_parts(tmp_path)
    lang_dir = tmp_path / "config" / "lang"
    copied_as_is = dictionary_bytes(lang_dir)  # 写した時点（何も置く前）の辞書の全部
    earlier = None
    if another_language_already_chosen:
        # 写しの元の設定が、既に別の言語（足した辞書つき）を選んでいる状態にする。その辞書も、置き場に無い名前で置く
        earlier = write_dictionary_and_choose_it(tmp_path, "[already] ")
        assert earlier + ".toml" not in copied_as_is
    before_adding = dictionary_bytes(lang_dir)
    NEW = write_dictionary_and_choose_it(tmp_path, MARK)
    assert NEW + ".toml" not in before_adding and NEW != earlier
    after = dictionary_bytes(lang_dir)
    assert {k: v for k, v in after.items() if k != NEW + ".toml"} == before_adding, "既にある辞書を書き換えた・消した"
    assert {k: after[k] for k in copied_as_is} == copied_as_is, "写した時点で在った辞書を書き換えた"
    # 写しが本当に別の言語を選んでいる事（試験は、写しの設定を読む）
    copied = tomllib.loads((tmp_path / "config" / "default.toml").read_text(encoding="utf-8"))
    assert copied["i18n"]["language"] == NEW
    assert (lang_dir / f"{NEW}.toml").is_file()

    # 物差しを基準のコミットと突き合わせる試験が、写しの中でも git を読めるように、本物の履歴を指す（読むだけ）
    env = {**os.environ, "GIT_DIR": str(REPO / ".git"), "PYTHONDONTWRITEBYTECODE": "1"}
    # 実行体は、README の `.venv\Scripts\python.exe`（上で、在る事だけ確かめた）でなく、いま動いている Python（`sys.executable`）に
    # 替える。2 つが同じ物かは見ていない。引数は README の物に、キャッシュを書かせない `-p no:cacheprovider` を足す
    p = subprocess.run([sys.executable, *cmd[1:], "-p", "no:cacheprovider"], cwd=tmp_path, env=env,
                       capture_output=True, encoding="utf-8", errors="replace", timeout=config.load()["tests"]["cli_wait_sec"])
    tail = "\n".join(p.stdout.splitlines()[-25:])
    assert p.returncode == 0, f"README の命令が、別の言語を選んだ状態で通らない:\n{tail}\n{p.stderr[-600:]}"
    assert re.search(r"\d+ passed", p.stdout) and "failed" not in p.stdout and "error" not in p.stdout.lower(), tail
    return NEW
