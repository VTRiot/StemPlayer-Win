"""辞書（M7-dict 段 1）の試験: 文が直す前と同じ・コードに日本語の文が残らない・辞書の完全さ・鍵が無いとき・
辞書の無い言語・辞書を読む回数・置き場を解く所が 1 か所。画面（HTML・JavaScript）の分は段 2 が足す。

言語の扱い（r2 [2]）: `tests/conftest.py` の自動の道具が、各試験を日本語（基準の辞書）で始める。設定の言語（`[i18n] language`）を
他の言語へ替えても、日本語の字を見る試験が落ちない。設定どおりの言語で動く事は `test_runs_in_the_configured_language` が、
足した辞書の完全さは `test_every_language_file_is_complete` が、それぞれ見る。別のプロセスで回す試験は、言語を引数で渡す。
README「言語を足すとき」の命令（この試験のファイル）が、完全な別の言語でも通る事は `tests/test_i18n_add_language.py` が見る。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest import mock

import pytest

import i18n_names
import i18n_scenarios
from jobs_support import kit  # noqa: F401
from stemcore import config, i18n
from test_main import rig  # noqa: F401

REPO = config.REPO_ROOT
BEFORE = REPO / "tests" / "data" / "before_texts.json"
BASE_COMMIT = "16eadb6"  # 基準のコミット（物差しを抜いた版。参照だけ）
CJK = re.compile("[぀-ヿ一-鿿＀-￯　-〿]")
PRODUCT_PY = sorted((REPO / "stemcore").glob("*.py")) + sorted((REPO / "app").glob("*.py"))
PRODUCT_ALL = PRODUCT_PY + sorted((REPO / "app" / "web").glob("*.js")) + sorted((REPO / "app" / "web").glob("*.html"))
DICT_DIR = REPO / config.load()["i18n"]["dir"]
REFERENCE = "ja"
# 辞書の鍵の読み方: "節.名前"（節は辞書の節の名前）
KEY_QUOTED = re.compile(r"""["']([a-z]+\.[a-z][a-z0-9_]*)["']""")

# コードに残ってよい、日本語を含む文字列リテラル（D5 の訳さない物）。(ファイル, 名前の範囲) ごとに、理由と、除く文字列そのもの
# （文字列ごとに除く。範囲に新しい日本語の文字列を足しても、ここに足さない限り落ちる）
EXCLUDED = {
    ("stemcore/cli.py", "<module>"): (
        "親子の約束の語（子が「始めてよい」を待つ合図。機械が読む）", ("始めてよい",)),
    ("stemcore/cli.py", "build_parser"): (
        "命令の使い方の文（argparse の help。D5）",
        ("曲（MP3・m4a・WAV）を 4 本に分ける", "入力の曲（MP3・m4a・WAV）", "結果のフォルダ", "ジョブの番号",
         "モデルの重みを取得する（外へ接続する唯一の命令）")),
    ("stemcore/progress.py", "<module>"): (
        "通知の段の名前（親子の約束の語。機械が読む。D5 の記録・約束）", ("用意できた", "完了", "失敗")),
    ("app/jobs.py", "JobManager._start_locked"): (
        "記録（app_events.jsonl）の error の文。記録の文は訳さない（D5）",
        ("用意できたが来なかった", "束の外にプロセスが居た", "束に入っているか確かめられなかった", "窓を閉じる途中だった")),
    ("app/main.py", "parse_args"): (
        "命令の使い方の誤りの文・help（D5）",
        ("StemPlayer の窓を開く", "曲のファイル", "起動して窓が開いたら、この曲を選ぶ（ファイル選択・ドロップと同じ入口）",
         "自己試験: 分離の結果のフォルダ（4 本の WAV と meta.json）を渡す。測って結果の JSON を書き、自分で終わる",
         "自己試験の結果の JSON の置き場（既定は設定の [selftest] result_path）。渡したフォルダの中には置けない",
         "自己試験が使う曲（既定は設定の [tests] song。exe には曲を入れないので、exe の自己試験で渡す）。--selftest と一緒に使う",
         "--selftest-song は --selftest と一緒に使う",
         "--selftest と --restore は同時に使えない", "--open と --restore は同時に使えない", "結果のフォルダ",
         "起動して窓が開いたら、済んだ分離の結果（4 本の WAV と meta.json のあるフォルダ）を受け取り、分離をやり直さずに結果ありの画面で始める。"
         "受け取れないときは、ふつうの起動（曲なし）で始め、記録に理由を残す",
         "--selftest と --open は同時に使えない", "--selftest-out は --selftest と一緒に使う", "--selftest のフォルダが無い: ",
         "結果の JSON を、渡したフォルダの中には置けない（渡したフォルダは書き換えない約束）")),
    ("app/main.py", "set_app_user_model_id"): (
        "記録（app_error 系）の文。画面には出ない（D5）",
        ("SetCurrentProcessExplicitAppUserModelID が失敗した（HRESULT ", "）")),
    ("app/main.py", "apply_window_icon"): (
        "記録（window_icon_error）の文。画面には出ない（D5）",
        ("アイコンのファイルが無い: ", "窓が出るのを ", " 秒待ったが、来なかった", "窓がもう無い（先に閉じられた）: ", "小", "大",
         " を読めない・エラー ", "アイコンを窓に付けられなかった（", "・", "）。窓が閉じられた・返事をしない・",
         " 秒を超えた・読めない: ")),
    ("app/server.py", "<module>"): ("自己試験の判定の語（開発の道具。D5）", ("合格", "不合格", "測れなかった")),
    ("app/server.py", "build_result"): (
        "自己試験の結果の文（開発の道具。D5）",
        ("items が配列でない", "結果が辞書でない", "結果が届かなかった（", "）", "この項目が届かなかった", "同じ番号が複数届いた",
         "判定の語が不正: ", "合格だが、測った値か線の値が無い")),
    ("app/server.py", "SelfTestBench.mix_cut_bytes"): (
        "自己試験の素材の誤りの文（開発の道具。D5）", ("曲が短い: 切り出せたのは ", " サンプル（要る数 ", "）")),
    ("app/server.py", "AppServer.port"): ("使い方の誤りを知らせる例外の文（開発者向け。画面には出ない）", ("start() の前",)),
    ("app/winjob.py", "_check"): (
        "Windows の呼び出しの失敗の文。記録（start_failed の error）に入るだけで、画面には出ない", (" が失敗しました（winerror ", "）")),
    ("app/winjob.py", "WinJob.__init__"): (
        "開発者向けの例外の文（Windows 以外で使ったとき）", ("Windows のジョブは Windows でだけ使えます",)),
    ("app/winjob.py", "WinJob.outside_pids"): (
        "Windows の呼び出しの失敗の文。記録に入るだけで、画面には出ない",
        ("OpenProcess（pid ", "）", "IsProcessInJob（pid ", "WaitForSingleObject（pid ")),
    ("app/winjob.py", "WinJob._require_open"): ("開発者向けの例外の文", ("束はもう手放されています",)),
}
EXCLUDED_TEXTS = {(f, s, t) for (f, s), (_reason, texts) in EXCLUDED.items() for t in texts}

# 基準の版では、コードの中の文の欠片だった物。いまは辞書の文と、コードが付ける部分に分かれている
# (ファイル, 名前の範囲, 基準の欠片) → 辞書に在るべき文（欠片のうち、辞書へ移った部分）
MOVED_PART = {
    ("app/main.py", "App.pick_mp3", "曲（MP3・m4a・WAV） ("): "曲 MP3 m4a WAV",  # 字はわざと替えた（H78）  # 後ろの「 (模様)」はコードが付ける
}


def missing_language() -> str:
    """本物の辞書の置き場に、辞書が無い言語の名前（「辞書の無い言語」の試験が使う）。置き場を見て選ぶので、言語を足した人が
    どの名前で辞書を置いても（`xx` でも）、この名前の辞書は無い。"""
    name = i18n_names.unused_language_name(DICT_DIR, "xx")
    assert i18n.catalog_path(name) is not None and not i18n.catalog_path(name).exists()
    return name


# ---------------------------------------------------------------- 道具
def _doc_ids(tree: ast.AST) -> set:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            b = node.body
            if b and isinstance(b[0], ast.Expr) and isinstance(getattr(b[0], "value", None), ast.Constant):
                ids.add(id(b[0].value))
    return ids


def _scan(node: ast.AST, stack: list, docs: set, out: list, rel: str, want) -> None:  # noqa: ANN001
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _scan(child, stack + [child.name], docs, out, rel, want)
            continue
        if isinstance(child, ast.Constant) and isinstance(child.value, str) and id(child) not in docs and want(child.value):
            out.append((rel, ".".join(stack) or "<module>", child.value))
        _scan(child, stack, docs, out, rel, want)


def string_constants(files, want) -> list:  # noqa: ANN001
    """(ファイル, 名前の範囲, 文字列)。docstring は除く。"""
    out: list = []
    for p in files:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        _scan(tree, [], _doc_ids(tree), out, p.relative_to(REPO).as_posix(), want)
    return out


def japanese_literals() -> list:
    return string_constants(PRODUCT_PY, lambda s: bool(CJK.search(s)))


def reference_catalog() -> dict:
    return i18n.load_file(REFERENCE)


def collect_events() -> list:
    events: list = []
    i18n.set_reporter(lambda event, **fields: events.append((event, fields)))
    return events


def before() -> dict:
    data = json.loads(BEFORE.read_text(encoding="utf-8"))
    # わざと替えた字（H78）: 基準の版の「曲（MP3・m4a・WAV）」は、窓の部品（pywebview）が断って、ファイルを選ぶ窓が開かなかった
    data["py_scenarios"]["main.pick_dialog"] = ["曲 MP3 m4a WAV (*.mp3;*.m4a;*.wav)"]
    return data


def jsonable(x):  # noqa: ANN001, ANN201
    return json.loads(json.dumps(x, ensure_ascii=False))


def write_dict(directory: Path, name: str, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.toml").write_text(text, encoding="utf-8")


def reference_text() -> str:
    return (DICT_DIR / f"{REFERENCE}.toml").read_text(encoding="utf-8")


def base_blob(path: str) -> bytes:
    """基準のコミットのファイルの中身（`git show`。参照だけで、作業ツリーも履歴も変えない）。"""
    p = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE_COMMIT}:{path}"], capture_output=True,
                       timeout=config.load()["tests"]["cli_wait_sec"])
    if p.returncode != 0:
        pytest.skip("基準のコミットが無い（公開版のリポジトリには、その履歴が無い）")
    assert p.returncode == 0, f"基準のコミットのファイルを取れない: {path}: {p.stderr.decode('utf-8', 'replace')}"
    return p.stdout


def base_messages() -> dict:
    """基準の版の `errors.py`・`jobs.py` の、文の名前（`MSG_*`）→ 文。基準のコードの字を直に読む（物差しの JSON を使わない）。"""
    out: dict = {}
    for module, path in (("errors", "stemcore/errors.py"), ("jobs", "app/jobs.py")):
        for node in ast.parse(base_blob(path).decode("utf-8")).body:
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id.startswith("MSG_")):
                continue
            name = f"{module}.{node.targets[0].id}"
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                out[name] = node.value.value
            elif isinstance(node.value, ast.Name) and f"{module}.{node.value.id}" in out:  # 旧名の別名（MSG_NOT_MP3 = MSG_NOT_AUDIO）
                out[name] = out[f"{module}.{node.value.id}"]
    return out


# ---------------------------------------------------------------- 条件 1: 直す前と同じ字
def test_before_texts_file_matches_base_commit_sources_and_messages():
    """物差し（`tests/data/before_texts.json`）の記録が、基準のコミットの実物と合う。
    見る物: (1) 物差しの `sources` に載っている行の SHA-256 が、基準のコミットから取り出した中身と同じ（基準の中身の改行を LF にした形と
    CRLF にした形の 2 つを作り、記録がどちらか一方と同じなら通す）。行の数は固定しない（`stemcore/errors.py` と `app/web/index.html` の 2 本が載っている事だけ見る。残りの行を減らしても通る）(2) 基準の `errors.py`・`jobs.py` の文（`MSG_*`）が、物差しの `py_scenarios` の同じ名前の値と 1 字も違わない
    (3) 件数の下限（物差しを小さく作り直していない）。
    見ていない物: `py_scenarios` のうち文の名前（`MSG_*`）でない場面（`decode.*` など）が、基準のコードから出る字と同じか
    （それは、基準のコードを動かさないと出せない。物差しを抜いた台本の出力を、そのまま信じている）。HTML・JavaScript の分
    （画面の側の試験が見る）。"""
    b = before()
    assert len(b["py_scenarios"]) >= 60 and len(b["py_literals"]) >= 100
    assert len(b["html_texts"]) >= 30 and len(b["js_literals"]) >= 15
    assert "stemcore/errors.py" in b["sources"] and "app/web/index.html" in b["sources"]
    wrong = []
    for path, recorded in b["sources"].items():
        lf = base_blob(path).replace(b"\r\n", b"\n")
        # 物差しを抜いたときの作業ツリーの改行（Python は CRLF・画面の 3 本は LF）に左右されないよう、LF と CRLF の両方で比べる
        forms = (lf, lf.replace(b"\n", b"\r\n"))
        if recorded not in {hashlib.sha256(f).hexdigest() for f in forms}:
            wrong.append(path)
    assert wrong == [], "物差しが記録した元のファイルが、基準のコミットの実物と違う"
    base = base_messages()
    assert base, "基準の版から文を 1 つも取れなかった"
    scenario_names = {k for k in b["py_scenarios"] if k.startswith(("errors.MSG_", "jobs.MSG_"))}
    assert set(i18n_scenarios_message_names()) == scenario_names
    assert {k: base[k] for k in scenario_names} == {k: b["py_scenarios"][k] for k in scenario_names}


def i18n_scenarios_message_names() -> list:
    return [f"errors.{n}" for n in i18n_scenarios.ERROR_NAMES] + [f"jobs.{n}" for n in i18n_scenarios.JOB_NAMES]


def test_python_texts_same_as_before():
    """文を作る関数（本物）を同じ場面で呼んだ結果が、直す前と 1 字も変わらない（日本語を明示して）。
    見る物: `capture()` の全場面（辞書を旧名 `MSG_*` で読む 22 件を含む）。
    見ていない物: 旧名で読む 22 件のうち 5 つの場面（起動の失敗・起動のときに止められない・読み込みの失敗の既定の文・読み込みの時間切れ・
    モデルが無い）は、場面を呼ばずに辞書を読むだけなので、辞書に旧文があれば通る。場面を呼ぶ確認は
    `test_scenes_read_by_old_names_are_also_called_for_real`。画面（HTML・JavaScript）の字。"""
    i18n.use(REFERENCE)
    expected = before()["py_scenarios"]
    got = jsonable(i18n_scenarios.capture())
    assert sorted(got) == sorted(expected)
    diff ={k: (expected[k], got[k]) for k in expected if got[k] != expected[k]}
    assert diff == {}


CALLED_SCENES = {  # capture_called の場面 → 基準の版で、その場面が出していた文の名前
    "start_failed": "jobs.MSG_START_FAILED",
    "start_stuck": "jobs.MSG_STUCK",
    "load_failed_default": "jobs.MSG_LOAD_FAILED",
    "load_timeout": "jobs.MSG_LOAD_TIMEOUT",
    "no_weights": "errors.MSG_NO_WEIGHTS",
}


def test_scenes_read_by_old_names_are_also_called_for_real():
    """条件 1（r2 [8]）: 物差しが旧名（`MSG_*`）で読んでいた 5 つの場面（起動の失敗・起動のときに止められない・読み込みの失敗の
    既定の文・読み込みの時間切れ・モデルが無い）を、本物の関数で呼び、出る字が、基準のコミットのコードの字（と物差しの値）と
    1 字も違わない。場面が別の鍵を引いていれば落ちる（辞書に旧文が残っていても通らない）。
    見る物: 上の 5 つの場面の、出る字（日本語を明示して）。
    見ていない物: この 5 つのほかの場面は、`test_python_texts_same_as_before` が見る。画面へ届く経路。"""
    i18n.use(REFERENCE)
    got = i18n_scenarios.capture_called()
    assert sorted(got) == sorted(CALLED_SCENES)
    base = base_messages()
    ruler = before()["py_scenarios"]
    for scene, name in CALLED_SCENES.items():
        assert got[scene] == base[name] == ruler[name], (scene, name)


def test_every_before_literal_is_accounted_for():
    """直す前の、日本語を含む文字列リテラルの 1 つずつが、辞書に在る（文の欠片が辞書の文の中に入っている）か、
    訳さない物の一覧にあって今もコードに在る。どれでもない物があれば、文が辞書へ移らないまま消えている。
    見る物: 物差しの `py_literals`（114 件）の 1 件ずつ。文字列ごとに見る（範囲ごとではない）。
    見ていない物: 辞書に在るかは「欠片が辞書の文のどこかに含まれる」で見る（どの鍵かは見ない。短い欠片は別の文に含まれて通りうる）。"""
    catalog_text = "\n".join(reference_catalog().values())
    now = {(f, s, t) for f, s, t in japanese_literals()}
    lost = []
    for item in before()["py_literals"]:
        key = (item["file"], item["scope"], item["text"])
        if key in EXCLUDED_TEXTS:
            if key not in now:
                lost.append(("除く物がコードから消えた", item))
        elif key in MOVED_PART:
            if MOVED_PART[key] not in catalog_text:
                lost.append(("辞書へ移った部分が無い", item))
        elif item["text"].strip().lstrip(":").strip() not in catalog_text:  # 先頭の「: 」は、辞書の with_detail の形に入っている
            lost.append(("辞書に無い", item))
    assert lost == []


# ---------------------------------------------------------------- 条件 2: コードに文が残らない
def test_no_user_facing_japanese_left_in_python():
    """`stemcore/*.py`・`app/*.py` の、日本語を含む文字列リテラル（docstring は除く）は、訳さない物の一覧
    （`EXCLUDED`。文字列ごと）にある物だけ。
    見る物: 字面に日本語を含む文字列リテラルの、全部。
    見ていない物: (1) 一覧に載せた文字列が、画面へ流れる経路に使われていないこと（除く理由は、文の種類で決めた判断。
    使われ方は追っていない）(2) 日本語を含まない文字列（英語の文を直書きしても気付かない）(3) 文字列の組み立て（`"a" + x`）や
    f 文字列の、日本語を含まない欠片 (4) 一覧に載せた文字列を、別の場所で同じ字のまま足すこと（同じ範囲の同じ字は通る）。"""
    left = [(f, s, t) for f, s, t in japanese_literals() if (f, s, t) not in EXCLUDED_TEXTS]
    assert left == [], "使う人が目にする文がコードに残っている（辞書へ移す。訳さない物なら EXCLUDED に理由つきで足す）"


def test_excluded_list_has_no_stale_rows():
    """一覧にあるのにコードに無い行（文字列ごと）が無い。見る物: `EXCLUDED` の全文字列。見ていない物: 一覧に無い文字列。"""
    present = {(f, s, t) for f, s, t in japanese_literals()}
    stale = sorted(k for k in EXCLUDED_TEXTS if k not in present)
    assert stale == [], "もうコードに無い行は、一覧から外す"


# ---------------------------------------------------------------- 条件 4: stemcore だけで文が出る
def run_stemcore_only(*args: str) -> dict:
    p = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("i18n_stemcore_only.py")), *args],
                       capture_output=True, encoding="utf-8", timeout=config.load()["tests"]["cli_wait_sec"])
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_stemcore_alone_builds_error_message_in_japanese():
    """別のプロセスで `stemcore` だけを読み込み（`app` は読み込まれない）、日本語を明示して、エラーの文が直す前と同じ字で出る。
    見る物: 別プロセスの、`app` の未読み込み・言語・文。見ていない物: 設定どおりの言語（次の試験）・`stemcore` の他の文。"""
    got = run_stemcore_only(REFERENCE)
    assert got["app_modules"] == [] and got["language"] == REFERENCE
    assert got["message"] == before()["py_scenarios"]["decode.bad_suffix"]


def test_stemcore_alone_runs_in_the_configured_language():
    """別のプロセスでも、設定の言語どおりに動く（言語を渡さない）。文は、同じ設定のこのプロセスの文と同じ。
    見る物: 別プロセスの `app` の未読み込み・使った言語が設定と同じ・文が同じ設定のこのプロセスの文と同じ。
    見ていない物: 日本語の字そのもの（言語を替えても通る）。"""
    got = run_stemcore_only()
    i18n.use()  # 設定どおり
    from stemcore import decode

    expected = i18n_scenarios._error_message(lambda: decode.build_args("ffmpeg", "song.xyz"))
    assert got["app_modules"] == []
    assert got["language"] == i18n.active().language
    assert got["message"] == expected


# ---------------------------------------------------------------- 辞書の形（D1・D4）
def test_reference_dictionary_is_well_formed():
    cat = reference_catalog()
    assert {k.split(".")[0] for k in cat} >= {"error", "check", "job", "result", "progress", "dialog"}
    for key, text in cat.items():
        assert re.fullmatch(r"[a-z]+\.[a-z][a-z0-9_]*", key), key
        assert "{" not in PLACEHOLDER_STRIPPED(text) and "}" not in PLACEHOLDER_STRIPPED(text), (key, text)


def PLACEHOLDER_STRIPPED(text: str) -> str:  # noqa: N802
    return i18n.PLACEHOLDER.sub("", text)


def keys_used_by_code() -> set:
    """製品のコード（Python・JavaScript・HTML）が引く鍵（引用符で囲んだ「節.名前」。節は基準の辞書の節）。"""
    sections = {k.split(".")[0] for k in reference_catalog_from_repo()}
    used = set()
    for p in PRODUCT_ALL:
        if p.name == "i18n.py":
            continue
        for m in KEY_QUOTED.finditer(p.read_text(encoding="utf-8")):
            if m.group(1).split(".")[0] in sections:
                used.add(m.group(1))
    return used


def test_keys_in_code_exist_and_every_key_is_used():
    """コードが引く鍵が基準の辞書に在り、辞書の全部の鍵がどこかから引かれている。
    見る物: 製品の Python・JavaScript・HTML の中の、引用符で囲んだ「節.名前」（節は基準の辞書の節の名前の物だけ）。
    見ていない物: (1) 注釈・旧名の表（`errors.py`・`jobs.py` の `MSG_*` → 鍵の表）に鍵が残っていれば、実際には引かれていなくても
    「引かれている」と数える（必要な参照を消しても、注釈や旧名の表に鍵が残れば未使用を見逃す）(2) 新しい節の鍵・節の名前の
    誤記（基準の辞書に無い節の名前は拾わない）(3) 動的に組み立てた鍵。JavaScript の専用の試験も、固定の節と一部の連結の書き方だけを見る
    （例: `page.pause` を残したまま別の分岐で `pages.pause` を引いても、辞書の点検は欠けを拾わない）。"""
    cat = reference_catalog()
    used = keys_used_by_code()
    assert sorted(used - set(cat)) == [], "コードが引く鍵が辞書に無い"
    assert sorted(set(cat) - used) == [], "辞書にあるのに、どこからも引かれない鍵"


def language_files(directory: Path) -> list:
    """辞書の置き場から、言語のファイルを全部集める（置くだけで、その言語も試験の対象になる）。"""
    return sorted(directory.glob("*.toml"))


def raw_leaf_problems(table: dict, prefix: str = "") -> list:
    """TOML の値のうち、文でない物の鍵（数・真偽・配列・日時）。`i18n.flatten` はそれを黙って捨てる。"""
    bad = []
    for name, value in table.items():
        key = f"{prefix}{name}"
        if isinstance(value, dict):
            bad.extend(raw_leaf_problems(value, key + "."))
        elif not isinstance(value, str):
            bad.append(key)
    return bad


def audit_language(directory: Path, language: str, reference: dict, used: set) -> dict:
    """1 つの言語のファイルの点検。製品の読み込み（`i18n.catalog_path`・`load_file`・`compare`）を通す。
    返すのは問題の種類 → 鍵の一覧（問題が無ければ全部空）。"""
    i18n.use(language, directory)
    text = i18n.load_file(language)
    with open(i18n.catalog_path(language), "rb") as f:
        raw = tomllib.load(f)
    diff = i18n.compare(reference, text)
    return {
        "missing": sorted(used - set(text)),            # コードが引くのに無い鍵
        "extra": sorted(set(text) - used),              # どこからも引かれない鍵
        "placeholder_mismatch": diff["placeholder_mismatch"],
        "not_a_string": sorted(raw_leaf_problems(raw)),  # 値が文でない鍵
        "stray_braces": sorted(k for k, v in text.items() if "{" in PLACEHOLDER_STRIPPED(v) or "}" in PLACEHOLDER_STRIPPED(v)),
    }


@pytest.mark.parametrize("path", language_files(DICT_DIR), ids=lambda p: p.stem)
def test_every_language_file_is_complete(path):
    """辞書のフォルダに置かれた言語のファイルは、全部、コードが引く鍵が揃っていて（足りない鍵なし・余った鍵なし）、
    値が全部文で、差し込みの名前が基準（ja。コードが値を渡す名前の元）と同じで、波括弧が差し込みの印だけ。
    見る物: 辞書の置き場（`config/lang`）の `*.toml` の全部。置くだけで、その言語も試験の対象になる。
    見ていない物: 訳の中身（意味・語順の自然さ）・差し込みの名前が同じでも、波括弧の数が違う場合（`{time}` が 2 回出る等）・
    余分な空の表／空のインラインテーブル・節の名前の打ち間違い・組み立てた鍵・`parametrize` が全部の言語を渡す結線そのもの
    （下の試験は、集める関数を直に呼ぶ）。"""
    problems = audit_language(DICT_DIR, path.stem, reference_catalog_from_repo(), keys_used_by_code())
    assert {k: v for k, v in problems.items() if v} == {}


def test_language_collection_finds_the_listed_kinds_of_gap_in_a_made_up_dictionary_folder(tmp_path):
    """条件 6・19: 欠けのある辞書を一時の置き場に置き、**本物の集め方**（`language_files` が置き場から集め、
    `audit_language` が点検する。`test_every_language_file_is_complete` と同じ道筋）で見つかる。問題の無い辞書は通る。
    見る物: 一時の置き場の、欠けのある辞書 3 つ（`gap`: 欠け・余り・差し込みの名前の違い／`typed`: 数・配列・真偽の値／`braces`: 余分な波括弧）と、
    完全な辞書 1 つ（`good`）を、`language_files` と `audit_language` の関数を直に呼んで点検した結果。
    見ていない物: ここに並べていない種類の欠け（例: 日時の値。`raw_leaf_problems()` がそれを知らせなくなっても、この試験は通る）・
    リポジトリの `config/lang` の中身（上の試験が見る）・上の試験の `pytest.mark.parametrize` が全部の言語を渡す結線（この試験は
    関数を直に呼ぶので、結線が壊れても通る）・余分な空の表／空のインラインテーブル（`flatten` と `raw_leaf_problems` の両方から消える）・
    節の名前の打ち間違い・組み立てた鍵（それらは、鍵が出る場面で鍵の名前が出るので、「前と同じ字」の試験が場面を通る限り見つかる）。"""
    ref_text = reference_text()
    lines = ref_text.splitlines()
    dropped = [x for x in lines if not x.startswith("too_short = ")]
    assert len(dropped) == len(lines) - 1
    gap = "\n".join(dropped).replace('elapsed = "経過 {time}"', 'elapsed = "elapsed {tm}"')
    assert 'elapsed = "elapsed {tm}"' in gap
    write_dict(tmp_path, "gap", gap + '\n\n[extra]\nnew_key = "余り"\n')
    typed = ref_text.replace('too_short = "曲が短すぎるか、音が入っていません"', "too_short = 5")
    assert "too_short = 5" in typed
    write_dict(tmp_path, "typed", typed + "\n\n[extra]\nflag = true\nlist = [1, 2]\n")
    braces = ref_text.replace('cancelled = "中止しました"', 'cancelled = "中止しました {"')
    assert 'cancelled = "中止しました {"' in braces
    write_dict(tmp_path, "braces", braces)
    write_dict(tmp_path, "good", ref_text)
    ref, used = reference_catalog_from_repo(), keys_used_by_code()
    files = language_files(tmp_path)
    assert [p.stem for p in files] == ["braces", "gap", "good", "typed"]
    found = {p.stem: {k: v for k, v in audit_language(tmp_path, p.stem, ref, used).items() if v} for p in files}
    assert found == {
        "braces": {"stray_braces": ["job.cancelled"]},
        "gap": {"missing": ["error.too_short"], "extra": ["extra.new_key"], "placeholder_mismatch": ["progress.elapsed"]},
        "good": {},
        "typed": {"missing": ["error.too_short"], "not_a_string": ["error.too_short", "extra.flag", "extra.list"]},
    }


def test_compare_finds_gaps_in_a_made_up_language(tmp_path):
    """条件 6: `i18n.compare`（製品の関数）が、欠け・余り・差し込みの名前の食い違いを見つける。一時の置き場に作る（リポジトリに置かない）。
    見る物: `compare()` 単体。見ていない物: 辞書を集める所・文でない値・波括弧（上の試験が、集め方を通して見る）。"""
    text = reference_text()
    lines = text.splitlines()
    dropped = [x for x in lines if not x.startswith("too_short = ")]
    assert len(dropped) == len(lines) - 1
    broken = "\n".join(dropped).replace('elapsed = "経過 {time}"', 'elapsed = "elapsed {tm}"')
    assert 'elapsed = "elapsed {tm}"' in broken
    broken += '\n\n[extra]\nnew_key = "余り"\n'
    write_dict(tmp_path, "xx", broken)
    i18n.use("xx", tmp_path)
    diff = i18n.compare(reference_catalog_from_repo(), i18n.load_file("xx"))
    assert diff == {"missing": ["error.too_short"], "extra": ["extra.new_key"],
                    "placeholder_mismatch": ["progress.elapsed"]}


def reference_catalog_from_repo() -> dict:
    """試験の中で置き場を差し替えていても、基準の辞書は製品の置き場から読む。"""
    return i18n.flatten(tomllib.loads(reference_text()))


# ---------------------------------------------------------------- 設定どおりの言語で動く
def test_runs_in_the_configured_language():
    """設定（`[i18n] language`）どおりの言語を選ぶと、その言語の辞書で、`capture()` の場面と追加の 5 場面が、鍵の欠け・読めない・戻しの知らせなしで動く。
    見る物: 設定の言語（`i18n.use()`）で、使う言語が設定どおり・`capture()` と 5 つの場面（`capture_called()`）を呼んで、辞書の問題の知らせが 0 件・
    コードの中に鍵の形の引用文字列として書いてある鍵（`keys_used_by_code()` が拾う範囲）が全部その辞書にある。
    見ていない物: コードが字をつないで組み立てる鍵・HTML・JavaScript の場面・実際の子のプロセスの通知・設定で選んでいない追加の辞書・字の中身（日本語を固定する試験は別。言語を替えても通る）。"""
    i18n.use()
    events = collect_events()
    assert i18n.active().language == config.load()["i18n"]["language"]
    i18n_scenarios.capture()
    i18n_scenarios.capture_called()
    assert [e for e, _f in events] == []
    assert sorted(keys_used_by_code() - set(i18n.active().texts)) == []


# ---------------------------------------------------------------- D3: 鍵が無い・辞書が読めない
def test_missing_key_shows_key_name_and_is_recorded_once(tmp_path):
    lines = [x for x in reference_text().splitlines() if not x.startswith("too_short = ")]
    write_dict(tmp_path, "ja", "\n".join(lines))
    i18n.use("ja", tmp_path)
    events = collect_events()
    assert i18n.t("error.too_short") == "error.too_short"
    assert i18n.t("error.too_short") == "error.too_short"
    assert i18n.t("error.unexpected") == before()["py_scenarios"]["errors.MSG_UNEXPECTED"]
    assert [e for e, _f in events] == ["i18n_key_missing"]
    assert events[0][1] == {"key": "error.too_short", "language": "ja"}
    out = i18n_scenarios.capture()  # 文を作る場面（本物の関数の呼び出し）は、鍵が無くても落ちない。窓・分離・再生の流れそのものは見ない
    assert out["decode.too_short"] == "error.too_short"


def test_unreadable_dictionary_shows_key_names_in_scene_texts_and_is_recorded_once(tmp_path):
    """辞書が読めない（壊れた TOML）とき、文を作る場面（`capture()` が呼ぶ本物の関数）が落ちず、文の所に鍵の名前が出て、
    記録が 1 行。見る物: `capture()` の場面（2 つの文）と記録の数。見ていない物: 窓を開く・分離・再生の流れが続く事
    （窓の流れは `test_window_flow_runs_with_unknown_language` が、辞書の無い言語で見る。読めない辞書での窓の流れは見ていない）。"""
    write_dict(tmp_path, "ja", "[error\nbroken")
    i18n.use("ja", tmp_path)
    events = collect_events()
    out = i18n_scenarios.capture()
    assert out["jobs.select.not_audio"] == "job.not_audio"
    assert out["decode.bad_suffix"] == "error.decode_failed"
    assert [e for e, _f in events].count("i18n_catalog_unreadable") == 1


def pick_dialog_types(tmp_path: Path, how: str) -> list:
    """ファイルを選ぶ窓（窓の模型）へ渡った `file_types`。how: normal=ふつう／no_key=表示の名前の鍵が無い／broken=辞書が壊れている／
    nothing=辞書が 1 つも無い（言語も戻り先も読めない）。"""
    if how == "no_key":
        lines = [x for x in reference_text().splitlines() if not x.startswith("pick_song = ")]
        assert len(lines) == len(reference_text().splitlines()) - 1
        write_dict(tmp_path, "ja", "\n".join(lines))
        i18n.use("ja", tmp_path)
    elif how == "broken":
        write_dict(tmp_path, "ja", "[dialog\nbroken")
        i18n.use("ja", tmp_path)
    elif how == "nothing":
        (tmp_path / "empty").mkdir(parents=True)
        i18n.use("xx", tmp_path / "empty")
    else:
        i18n.use(REFERENCE)
    return i18n_scenarios.pick_dialog_file_types()


def test_file_dialog_keeps_its_filter_when_the_label_is_missing_or_the_dictionary_is_unreadable(tmp_path):
    """条件 16（r2 [1]）: 辞書から取るのは表示の名前だけで、絞り込み（設定の形式の一覧から作った `*.mp3;*.m4a;*.wav`）はコードが付ける。
    表示の名前の鍵が無くても・辞書が壊れていても・1 つも読めなくても、窓へ渡る値に絞り込みが残る（「曲を選ぶ」が使える）。
    ふつうのときの字は「曲 MP3 m4a WAV」（基準の版の「曲（MP3・m4a・WAV）」から、わざと替えた。`before()` が期待の値を差し替えている。H78）。
    鍵が無い・辞書が読めないときは、鍵の名前「dialog.pick_song」の、窓の部品が受けない字（ピリオド）を空白に替えた「dialog pick_song」。
    見る物: 窓の模型が受け取った `file_types` の 4 通り（ふつう・鍵が無い・辞書が壊れている・辞書が 1 つも無い）の全文と、その 4 通りの全部を、
    窓の部品（pywebview）の本物の読み取り `parse_file_type` が受ける事（受けなければ、窓が開かない）。
    見ていない物: OS の本物の窓での表示と選択（実機の項目）。"""
    from webview.util import parse_file_type
    pattern = ";".join(f"*{s}" for s in config.load()["decode"]["formats"])
    assert pattern == "*.mp3;*.m4a;*.wav"  # 設定の形式の一覧（この 3 つ）から作った形
    assert pick_dialog_types(tmp_path, "normal") == before()["py_scenarios"]["main.pick_dialog"]
    assert pick_dialog_types(tmp_path, "normal") == [f"曲 MP3 m4a WAV ({pattern})"]
    assert parse_file_type(pick_dialog_types(tmp_path, "normal")[0]) == ("曲 MP3 m4a WAV", pattern)
    for how in ("no_key", "broken", "nothing"):
        got = pick_dialog_types(tmp_path / how, how)
        assert got == [f"dialog pick_song ({pattern})"], how
        assert parse_file_type(got[0]) == ("dialog pick_song", pattern), how


def test_missing_value_name_is_recorded_and_left_visible():
    i18n.use(REFERENCE)
    events = collect_events()
    assert i18n.t("progress.elapsed") == "経過 {time}"
    assert [e for e, _f in events] == ["i18n_value_missing"]


# ---------------------------------------------------------------- 条件 8: 辞書の無い言語
def test_unknown_language_falls_back_to_default_and_is_recorded():
    """辞書の無い言語にすると、日本語（`fallback_language` の既定）に戻る。文は直す前と同じ。記録に 1 行ずつ残る。
    見る物: 戻り先が既定（ja）のとき。見ていない物: 戻り先を他の言語に替えた設定（この試験は、戻り先が ja の前提）。"""
    assert i18n.fallback_language() == REFERENCE
    missing = missing_language()
    i18n.use(missing)
    events = collect_events()
    assert jsonable(i18n_scenarios.capture()) == before()["py_scenarios"]
    names = [e for e, _f in events]
    assert names == ["i18n_catalog_missing", "i18n_language_fallback"]
    assert events[1][1] == {"language": missing, "fallback": "ja"}
    assert i18n.active().language == "ja"


def test_invalid_language_name_does_not_reach_the_filesystem():
    i18n.use("../evil")
    events = collect_events()
    assert i18n.t("error.too_short") == before()["py_scenarios"]["errors.MSG_TOO_SHORT"]
    assert [e for e, _f in events] == ["i18n_catalog_unreadable", "i18n_language_fallback"]


def test_window_flow_runs_with_unknown_language(rig):  # noqa: F811
    """設定の言語が辞書の無い言語でも、窓を開く流れ（run）は最後まで通る。"""
    i18n.use(missing_language())
    order, m, w = rig[0]()
    assert order[0] == "manager" and "webview_start" in order and "hook_done" in order and order[-1] == "exit"


def test_for_app_writes_dictionary_problems_to_the_event_log(tmp_path):
    """条件 5・8: 記録の書き手（for_app）が登録される前に起きた問題も、記録（app_events.jsonl）の中身に残る。"""
    from app import jobs

    i18n.use(missing_language())
    assert i18n.t("error.too_short")  # 登録の前に起きた問題（辞書が無く、戻した）
    m = jobs.JobManager.for_app(logs_dir=tmp_path / "logs", stems_root=tmp_path / "stems")
    assert [e["event"] for e in m.log.entries if e["event"].startswith("i18n_")] == [
        "i18n_catalog_missing", "i18n_language_fallback"]
    log_file = next((tmp_path / "logs").glob("app_events*.jsonl"))
    assert "i18n_language_fallback" in log_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------- 条件 14: 読む回数
def test_dictionary_is_read_once_per_language():
    """辞書は、言語ごとに 1 回だけ読む。日本語を明示した場合と、辞書の無い言語（戻り先を足して 2 回）を見る。"""
    real = i18n._read_file
    with mock.patch.object(i18n, "_read_file", side_effect=real) as spy:
        i18n.use(REFERENCE)
        i18n_scenarios.capture()
        for key in reference_catalog_from_repo():
            i18n.t(key, **{n: "x" for n in i18n.placeholders(reference_catalog_from_repo()[key])})
        assert spy.call_count == 1 and i18n.read_counts == {REFERENCE: 1}
    missing = missing_language()
    with mock.patch.object(i18n, "_read_file", side_effect=real) as spy:
        i18n.use(missing)
        for _ in range(5):
            i18n.t("error.too_short")
        assert spy.call_count == 2 and i18n.read_counts == {missing: 1, i18n.fallback_language(): 1}


# ---------------------------------------------------------------- 条件 15: 置き場を解く所が 1 か所
def test_dictionary_location_literals_appear_only_in_the_expected_files():
    """辞書の置き場・拡張子・設定の節の名前が、決まったファイルにだけ出る。
    見る物: (1) `stemcore/*.py`・`app/*.py` の文字列リテラルのうち、`.toml` を含む物が出るファイル（`config.py` と `i18n.py` だけ）
    (2) 設定の `[i18n] dir` の値を含む文字列リテラルが Python に無い (3) 文字列 `"i18n"`（設定の節）を持つのが `i18n.py` だけ
    (4) `i18n.py` の中で、設定の `dir` を引く所が 1 か所・辞書の拡張子の定数を使う所が 1 か所 (5) 画面（JavaScript・HTML）に `dir` の値が無い。
    見ていない物: 画面（JavaScript・HTML）の中の `.toml` という拡張子の字（`dir` の値が無い事だけ見る）。置き場を、`dir` の値でない
    別の形（`"config" / "lang"` のように分けた字）で組むこと。"""
    consts = string_constants(PRODUCT_PY, lambda s: True)
    toml_files = sorted({f for f, _s, t in consts if ".toml" in t})
    assert toml_files == ["stemcore/config.py", "stemcore/i18n.py"]  # 設定（default.toml）と辞書の拡張子
    cfg_dir = config.load()["i18n"]["dir"]
    assert [x for x in consts if cfg_dir in x[2]] == []  # 置き場の名前は設定にだけある
    assert sorted({f for f, _s, t in consts if t == "i18n"}) == ["stemcore/i18n.py"]  # 設定の節を引くのもここだけ
    src = (REPO / "stemcore" / "i18n.py").read_text(encoding="utf-8")
    assert src.count('["dir"]') == 1 and src.count("_SUFFIX") == 2  # 定義 1 + 使う所 1（catalog_path）
    for p in PRODUCT_ALL:  # 画面の側にも、置き場の名前は無い
        if p.suffix in (".js", ".html"):
            assert cfg_dir not in p.read_text(encoding="utf-8"), p


# ---------------------------------------------------------------- P2-1a: 英語の辞書・既定の言語
def test_english_dictionary_has_no_japanese_in_any_value_or_comment():
    """P2-1a 条件 2: `en.toml` の全文（値も注釈も）に、ひらがな・カタカナ・漢字・全角の字が 1 つも無い。
    見る物: ファイルの全文を `CJK`（ひらがな・カタカナ・漢字・全角記号）で検索。見ていない物: 訳の自然さ。"""
    text = (DICT_DIR / "en.toml").read_text(encoding="utf-8")
    assert CJK.findall(text) == []
    assert sorted(i18n.load_file("en")) == sorted(reference_catalog())  # 鍵が日本語の辞書と同じ


def test_file_dialog_filter_in_english_passes_the_real_pywebview_parser():
    """P2-1a 条件 3: 英語の辞書で出るファイルを選ぶ窓の絞り込みの名前が、窓の部品（pywebview）の本物の読み取りを通る
    （断られると、窓が開かない。H78）。日本語に固定された試験（上）とは別に、英語を明示して見る。
    見る物: 英語の `dialog.pick_song`（字・数字・空白だけ）・窓へ渡る `file_types` の全文・`parse_file_type` が受けて名前と絞り込みに分ける事。
    見ていない物: OS の本物の窓での表示と選択（実機の項目）。"""
    from webview.util import parse_file_type
    pattern = ";".join(f"*{s}" for s in config.load()["decode"]["formats"])
    i18n.use("en")
    label = i18n.t("dialog.pick_song")
    assert re.fullmatch(r"[A-Za-z0-9 ]+", label), label
    types = i18n_scenarios.pick_dialog_file_types()
    assert types == [f"{label} ({pattern})"]
    assert parse_file_type(types[0]) == (label, pattern)
