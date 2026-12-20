"""exe の入口（tools/stemplayer_exe.py）と、exe でも正しい所へ書く launcher の試験（010-B2。条件 10・B2 の入口の約束）。

見る物: 書く根の決め方（環境変数が既に絶対ならそのまま・無ければ LOCALAPPDATA の下・それが無い／作れないときの次の置き場。候補が 1 つでも取れれば起動は止めない。
候補が 1 つも取れない場合と相対の環境変数は test_exe_root.py が見る）／
入口の環境変数の名前と隠しの引数が製品の物と同じ／`--stemcore-child` の振り分け（関数と、別のプロセスの実際の子の入口）／標準入出力が None のとき、
子の入口が、常に成功する模型の本体を呼べる（本物の子の本体の動きは見ない）・launcher が記録の置き場も使えないときに書ける出力を付ける（捨てる先かどうかは見ない）／立ち上がりの失敗が書く根の下の launch_error.txt に残る／
launcher の記録・次の置き場・作業フォルダが書く根の下になる（launcher の隣・束の中には書かない）／tools/ で exe の見分け・LOCALAPPDATA が現れる所。
見ていない物: 実 exe（報告書の条件 5・10 の実測）・窓・実際の分離・壊した設定ファイルを実 exe に渡す道（束ねた設定は外から壊せない。
設定が読めない失敗は、設定を読む関数を落とす模型で見る）。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import jobs, main
from stemcore import cli, config

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import launch_stemplayer  # noqa: E402
import stemplayer_exe as entry  # noqa: E402


# ---------------------------------------------------------------------- 書く根の決め方
def test_entry_names_match_the_product():
    """見る物: 入口が写した 2 つの名前が、製品（stemcore.config・app.jobs）の物と同じ。ずれると、子が親と違う根へ書く・子の入口へ回らない。"""
    assert entry.ENV_DATA_ROOT == config.ENV_DATA_ROOT and entry.CHILD_FLAG == jobs.CHILD_FLAG


def test_data_root_env_given_is_kept_and_not_created(tmp_path):
    """見る物: 環境変数が、既に絶対のパスで在れば、そのまま（作らない）。試験と確かめの台本が差し替えられる。見ていない物: 相対の値（test_exe_root.py が見る）。"""
    given = tmp_path / "given"
    env = {entry.ENV_DATA_ROOT: str(given), entry.ENV_LOCALAPPDATA: str(tmp_path / "local")}
    assert entry.ensure_data_root_env(env, home=lambda: tmp_path / "home") == given
    assert env[entry.ENV_DATA_ROOT] == str(given) and not given.exists()


def test_data_root_defaults_to_localappdata_and_is_put_in_the_env(tmp_path):
    """見る物: 環境変数が無いとき LOCALAPPDATA の下の StemPlayer を作って、環境変数に置く。"""
    env = {entry.ENV_LOCALAPPDATA: str(tmp_path / "local")}
    root = entry.ensure_data_root_env(env, home=lambda: tmp_path / "home")
    assert root == tmp_path / "local" / entry.APP_DIR_NAME and root.is_dir()
    assert env[entry.ENV_DATA_ROOT] == str(root)
    assert env.get(entry.ENV_DATA_ROOT) and not (tmp_path / "home").exists()


def test_data_root_empty_env_counts_as_absent(tmp_path):
    """見る物: 入口（decide_data_root）が、環境変数が空文字のとき、無いのと同じに LOCALAPPDATA の下を選ぶ。
    見ていない物: stemcore.config・launcher 側の空文字の扱い（読みだけ。別プロセスの試験は無い）。"""
    env = {entry.ENV_DATA_ROOT: "", entry.ENV_LOCALAPPDATA: str(tmp_path / "local")}
    assert entry.decide_data_root(env, home=lambda: tmp_path / "home") == tmp_path / "local" / entry.APP_DIR_NAME


def test_data_root_without_localappdata_uses_the_home_appdata(tmp_path):
    """見る物: LOCALAPPDATA が無いとき、~\\AppData\\Local の下の StemPlayer。"""
    root = entry.decide_data_root({}, home=lambda: tmp_path / "home")
    assert root == tmp_path / "home" / "AppData" / "Local" / entry.APP_DIR_NAME and root.is_dir()


def test_data_root_falls_through_to_the_home_place_and_returns_the_last_candidate_when_none_can_be_made(tmp_path):
    """見る物（3 通りだけ）: (a) LOCALAPPDATA が作れず、ホームは作れる → ホームの AppData\\Local の下／(b) 候補はあるが全部作れない →
    例外を出さず最後の候補（ホームの下）を返す／(c) 候補の一覧は 2 つだけで、一時フォルダの名前が入っていない（入口は一時フォルダを探さない）。
    見ていない物: 候補が 1 つも取れない場合（test_exe_root.py が見る）・候補のフォルダが在るが書けない場合（入口は書けるかを試さない）。"""
    blocked = tmp_path / "blocked"
    blocked.write_text("x", encoding="utf-8")                      # この下にはフォルダを作れない
    home_place = tmp_path / "home" / "AppData" / "Local" / entry.APP_DIR_NAME
    root = entry.decide_data_root({entry.ENV_LOCALAPPDATA: str(blocked / "local")}, home=lambda: tmp_path / "home")
    assert root == home_place and root.is_dir()
    last = entry.decide_data_root({entry.ENV_LOCALAPPDATA: str(blocked / "l")}, home=lambda: blocked / "h")
    assert last == blocked / "h" / "AppData" / "Local" / entry.APP_DIR_NAME
    cands = entry.candidate_data_roots({entry.ENV_LOCALAPPDATA: str(tmp_path / "local")}, lambda: tmp_path / "home")
    assert cands == [tmp_path / "local" / entry.APP_DIR_NAME, home_place]
    assert not hasattr(entry, "tempfile")


# ---------------------------------------------------------------------- 振り分け
def test_main_routes_child_flag_to_the_child_stub_and_the_rest_to_the_app_stub(tmp_path, monkeypatch):
    """見る物: run_child・run_app を模型に替えた main が、先頭が --stemcore-child なら残りを子の模型へ・それ以外は絶対のパスの引数をそのまま app の模型へ
    振り分け、模型の終了コードを返す。見ていない物: 環境変数を置く事（環境変数入りの辞書を渡している）・import の順序・実 launcher への引数の受け渡し
    （どれも別の試験か、実 exe の確かめ）。"""
    got: list = []
    monkeypatch.setattr(entry, "run_child", lambda a: got.append(("child", a)) or 7)
    monkeypatch.setattr(entry, "run_app", lambda a: got.append(("app", a)) or 0)
    env = {entry.ENV_DATA_ROOT: str(tmp_path)}
    assert entry.main([entry.CHILD_FLAG, "separate", "--in", "x"], env) == 7
    song = str(tmp_path / "a.mp3")   # 正規化済みの絶対のパスは、そのまま渡る（相対のパスが絶対になる事は test_exe_root.py が見る）
    assert entry.main(["--open", song], env) == 0
    assert entry.main([], env) == 0
    assert got == [("child", ["separate", "--in", "x"]), ("app", ["--open", song]), ("app", [])]


def test_real_child_entry_in_another_process(tmp_path):
    """見る物: 別のプロセスで、入口に --stemcore-child を渡すと本物の子の入口（stemcore.cli）へ届く（使い方の誤りで終了コード 2・
    --in が要ると標準エラーに出る）。見ていない物: 書く根が渡した環境変数のままかどうか（test_exe_root.py が見る）・実際の分離（条件 5 は実 exe で回す）。"""
    import os
    env = {**os.environ, entry.ENV_DATA_ROOT: str(tmp_path / "data"), "PYTHONPATH": str(REPO)}   # 開発では stemcore の探し先を足す（exe では束の中）
    r = subprocess.run([sys.executable, str(TOOLS / "stemplayer_exe.py"), entry.CHILD_FLAG, "separate"], cwd=REPO, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 2 and "--in" in r.stderr, (r.returncode, r.stderr[-400:])


def test_child_entry_calls_the_stub_body_when_std_streams_are_none(monkeypatch):
    """見る物: 標準入出力が None のとき、子の入口が落ちずに、子の本体（常に成功する模型）を呼べる事だけ。
    見ていない物: 本物の子の本体が標準入出力なしで動く事・通知が実際に流れる事（実 exe）。"""
    seen: list = []
    monkeypatch.setattr(cli, "main", lambda a, i, o: seen.append(a) or 0)
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, None)
    assert entry.run_child(["separate"]) == 0 and seen == [["separate"]]


# ---------------------------------------------------------------------- 条件 10: 立ち上がりの失敗が残る
def test_startup_failure_is_recorded_under_the_data_root(tmp_path, monkeypatch):
    """見る物: app を起こす道で例外が出ると、終了コード 1 で返り、書く根の直下の launch_error.txt に原因（例外の名前と文）が残る。
    見ていない物: 書く根の外へ残らない事・本物の import・launcher の例外の扱い・作業フォルダの変更（run_app を例外を投げる模型に替えている。
    launcher 側は test_exe_root.py の読み込み失敗の試験が見る）。"""
    monkeypatch.setattr(entry, "run_app", lambda a: (_ for _ in ()).throw(RuntimeError("startup boom")))
    assert entry.main([], {entry.ENV_DATA_ROOT: str(tmp_path / "data")}) == 1
    text = (tmp_path / "data" / entry.STARTUP_ERROR_NAME).read_text(encoding="utf-8")
    assert "RuntimeError: startup boom" in text and "立ち上がりの失敗" in text


def test_startup_failure_record_never_raises_when_nowhere_to_write(tmp_path, monkeypatch):
    """見る物: 書く根が作れない（同じ名前のファイル）でも、記録の係は例外を漏らさず、終了コード 1 で返る。"""
    blocked = tmp_path / "blocked"
    blocked.write_text("x", encoding="utf-8")
    monkeypatch.setattr(entry, "run_app", lambda a: (_ for _ in ()).throw(RuntimeError("boom")))
    assert entry.main([], {entry.ENV_DATA_ROOT: str(blocked / "data")}) == 1


class _Env:
    """launcher を、書く根が別の場所（exe のときの形）で動かす道具。アプリ本体は偽物。束（REPO）・launcher の隣（FALLBACK_LOG）・書く根は、
    どれも tmp_path の下の偽物へ差し替える（本物の tools\\launch_error.txt・_work\\logs へは書かない）。"""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
        self.data = tmp_path / "data"
        self.cwd: list = []
        self.neighbour = tmp_path / "neighbour" / launch_stemplayer.FALLBACK_LOG.name   # launcher の隣の本物（tools\launch_error.txt）の代わり。本物へは書かせない
        monkeypatch.setattr(launch_stemplayer, "FALLBACK_LOG", self.neighbour)
        monkeypatch.setattr(config, "DATA_ROOT", self.data)
        monkeypatch.setenv(config.ENV_DATA_ROOT, str(self.data))                 # launcher は環境変数だけを見る（exe の入口が置いた形）
        monkeypatch.setattr(launch_stemplayer, "REPO", tmp_path / "bundle")      # 束の中（書いてはいけない所）
        monkeypatch.setattr(sys, "path", list(sys.path))
        monkeypatch.setattr(sys, "stdout", None)
        monkeypatch.setattr(sys, "stderr", None)
        monkeypatch.setattr(main, "main", lambda: None)
        monkeypatch.setattr(launch_stemplayer.os, "chdir", lambda p: self.cwd.append(Path(p)))
        self.bundle = tmp_path / "bundle"
        self.bundle.mkdir()

    def neighbour_untouched(self) -> bool:
        return not self.neighbour.exists()


def test_launcher_writes_log_and_cwd_under_the_data_root(tmp_path, monkeypatch):
    """見る物: 書く根が別（環境変数のとき）の launcher は、記録のファイル・作業フォルダが書く根の下で、束の中（REPO）・launcher の隣には書かない。"""
    e = _Env(tmp_path, monkeypatch)
    assert launch_stemplayer.main() == 0
    log = e.data / config.load()["separate"]["logs_dir"] / config.load()["icon"]["launch_log"]
    assert log.is_file() and "起動" in log.read_text(encoding="utf-8")
    assert e.cwd == [e.data] and list(e.bundle.iterdir()) == [] and e.neighbour_untouched()
    assert sys.path[0] == str(e.bundle)   # 束の中に stemcore のフォルダが無くても、いつも探し先に足す（フォルダの有無で開発かどうかを見分けない）


def test_launcher_names_match_the_product():
    """見る物: launcher が写した環境変数の名前が、製品（stemcore.config）の物と同じ（ずれると、launcher と config が別の根を見る）。"""
    assert launch_stemplayer.ENV_DATA_ROOT == config.ENV_DATA_ROOT


def test_launcher_config_unreadable_leaves_the_reason_in_the_data_root(tmp_path, monkeypatch):
    """見る物（条件 10 の模型）: 設定が読めない失敗のとき、原因が、書く根の直下の launch_error.txt に残る。設定を読まずに置き場が決まる。
    launcher の隣・束の中には残さない。"""
    e = _Env(tmp_path, monkeypatch)

    def boom():  # noqa: ANN202
        raise ValueError("config boom")

    monkeypatch.setattr(config, "load", boom)
    assert launch_stemplayer.main() == 0
    text = (e.data / launch_stemplayer.FALLBACK_LOG.name).read_text(encoding="utf-8")
    assert "config boom" in text and "起動" in text
    assert list(e.bundle.iterdir()) == [] and e.neighbour_untouched()


def test_launcher_gives_writable_std_streams_when_no_log_is_usable(tmp_path, monkeypatch):
    """見る物: 記録の置き場が全部使えず、標準出力・標準エラーも無いとき、アプリが書いても落ちない（書ける出力が付く）。
    見ていない物: それが捨てる先（os.devnull）かどうか。"""
    e = _Env(tmp_path, monkeypatch)
    (tmp_path / "data").write_text("x", encoding="utf-8")        # 書く根を、同じ名前のファイルにして作れなくする
    wrote: list = []

    def app_main() -> None:
        sys.stderr.write("to nowhere\n")
        sys.stdout.write("to nowhere\n")
        wrote.append((sys.stdout, sys.stderr))

    monkeypatch.setattr(main, "main", app_main)
    try:
        assert launch_stemplayer.main() == 0 and wrote
    finally:
        for s in wrote[0]:
            s.close()
    assert e.neighbour_untouched()


# ---------------------------------------------------------------------- tools/ に exe の見分けが現れる所
EXE_MARK = re.compile(r"""sys\.frozen|["']frozen["']|_MEIPASS|LOCALAPPDATA""")
ALLOWED = {"stemplayer_exe.py", "build_exe.py"}   # D7: 入口は LOCALAPPDATA を見て根を決める／作る命令は束ねる側として exe の名前と場所を扱う


def _code_lines(path: Path) -> list[str]:
    out, in_doc = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if in_doc:
            if '"""' in s:
                in_doc = False
            continue
        if s.startswith('"""'):
            if s.count('"""') < 2:
                in_doc = True
            continue
        if not s.startswith("#"):
            out.append(re.sub(r"\s#.*$", "", line))
    return out


def test_exe_mark_in_tools_only_in_the_two_exe_files():
    """見る物: tools/*.py の実行される行で、exe の見分け（sys.frozen・"frozen"・_MEIPASS）と LOCALAPPDATA が現れてよいのは
    stemplayer_exe.py・build_exe.py の 2 つだけ（D7）。launcher（launch_stemplayer.py）は 0 件。
    見ていない物: 2 つのファイルに実際に現れる事（両方から消えても通る）・tools/ の下のフォルダ（probe_webview）・tests/・.py 以外。"""
    hits = {p.name: sum(len(EXE_MARK.findall(ln)) for ln in _code_lines(p)) for p in TOOLS.glob("*.py")}
    assert {k for k, v in hits.items() if v} <= ALLOWED, hits
    assert hits["launch_stemplayer.py"] == 0
