"""書く根を 1 回だけ決め、親と子で同じ絶対パスにする決まり（010-C1a。受け入れ条件 17・18・20）の試験。

見る物:
- 条件 17: 表の行（開発の直・開発の launcher・環境変数なし／絶対／相対・exe の入口・exe の子）ごとに、別のプロセスで、親が使う書く根
  （stemcore.config.DATA_ROOT）と、親が起こした本物の子のプロセスが読む書く根が、同じ絶対パスになる事（相対の環境変数の行を含む）。
  exe の行は、sys.frozen を差し替えた別のプロセスで入口の main を呼ぶ形（実 exe は使わない）。子は、開発の行は python -c の別のプロセス、
  exe の行は入口の main に --stemcore-child を渡した別のプロセス（子の本体だけ、根を出す物に替える）。
  これは根の比較だけで、製品の起動の配線（app/jobs.py の default_spawn・child_command が子の環境・作業フォルダ・コマンドをどう作るか）は通らない
  （子の起こし方は試験の台本が作る。exe の行は、親の run_app も模型）。環境変数が無い行（r1・r2・r5 の前）は、親も子も、それぞれ既定の根を選ぶ
  （結果が同じ場所）。「親が置いた絶対の値を子が引き継ぐ」のは、環境変数が在る行（r3 以降）。
- 条件 18: stemcore.config の読み込み・app.main の読み込みを失敗させたとき（別のプロセスで、読み込みを止める）、入口が決めた書く根の下に原因が残り、
  束の中（launcher が持つ REPO）・launcher の隣（FALLBACK_LOG）へは書かない（どちらも tmp の下の偽物に差し替えてある）。
- 条件 20: 入口が、パスを取る引数（4 つ・`--flag 値` と `--flag=値` の 2 つの形）の値を、先頭の ~ を展開してから、起こした所で絶対にする事（~ は 1 例）。
  絶対のパスは正規化するだけ。空・パスでない引数・値の無い引数は変えない。引数の一覧が app/main.py の parse_args の実物と合う事（add_argument を覗いて見る）。
  見ない物（範囲の外）: `-` で始まる値（`--open -1`）・`--` より後の引数。
- 書く根の候補は LOCALAPPDATA とホームの 2 つだけ（一時フォルダは候補にしない）。候補が 1 つも取れないときは、環境変数を置かず・何も書かず、
  0 でない終了コードで起動をやめる（束の中へ書かないため）。
見ていない物: 実 exe・窓・実際の分離（実 exe は報告書の条件 5・10・窓の確かめ）／app.main の中で相対パスが解かれる所
（試験は入口が渡す引数を見る）／読み込み以外の失敗（記録が書けなくなる、など）。
書く先: 試験は、本物の _work\\logs・launcher の隣・%LOCALAPPDATA%\\StemPlayer・dist・build には書かない（書く根・LOCALAPPDATA・束・隣は tmp_path の下。
開発の launcher の行は、記録のファイルを開く所を捨てて動かす）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import main
from stemcore import config

REPO = config.REPO_ROOT
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import stemplayer_exe as entry  # noqa: E402

PROBE_TIMEOUT_SEC = 120   # 別のプロセスの上限（torch を読まない軽い部品だけ。ここを越えたら固まっている）

# 別のプロセスで、親の書く根と、親が起こした子の読む書く根を出させる（今のプロセスの config を汚さない）
ROOT_PROBE = r'''
import json, os, subprocess, sys, types
repo, tools, mode = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path[:0] = [repo, tools]
CHILD_DEV = "from stemcore import config; print(config.DATA_ROOT)"
CHILD_EXE = """
import sys
sys.path[:0] = sys.argv[1:3]
import stemplayer_exe as entry
def child(args):
    from stemcore import config
    print(config.DATA_ROOT)
    return 0
entry.run_child = child
sys.exit(entry.main([entry.CHILD_FLAG, "x"]))
"""
out = {}

def run_child(cmd, jobs):
    r = subprocess.run(cmd, cwd=jobs.child_cwd(), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()

if mode == "dev_direct":
    from stemcore import config
    from app import jobs
    out["parent"] = str(config.DATA_ROOT)
    out["child"] = run_child([sys.executable, "-c", CHILD_DEV], jobs)
elif mode == "dev_launcher":
    import launch_stemplayer
    launch_stemplayer.open_log = lambda: None          # 本物の記録のファイルを開かない
    fake = types.ModuleType("app.main")
    def fake_main():
        from stemcore import config
        from app import jobs
        out["parent"] = str(config.DATA_ROOT)
        out["child"] = run_child([sys.executable, "-c", CHILD_DEV], jobs)
    fake.main = fake_main
    sys.modules["app.main"] = fake                      # launcher が読む app.main を偽物に（config を先に読み込ませない）
    assert launch_stemplayer.main() == 0
elif mode == "exe":
    sys.frozen = True
    import stemplayer_exe as entry
    def fake_run_app(args):
        from stemcore import config
        from app import jobs
        out["parent"] = str(config.DATA_ROOT)
        out["child"] = run_child([sys.executable, "-c", CHILD_EXE, repo, tools], jobs)
        return 0
    entry.run_app = fake_run_app
    assert entry.main([]) == 0
print(json.dumps(out))
'''

# 表の行: (名前, 起こし方, 環境変数 STEMPLAYER_DATA_ROOT の値（None＝無い）, 期待する根)
# 期待する根の "<REPO>"・"<TMP>/x" は、試験の中で置き換える
ROWS = [
    ("r1_dev_direct_no_env", "dev_direct", None, "<REPO>"),
    ("r2_dev_launcher_no_env", "dev_launcher", None, "<REPO>"),
    ("r3a_dev_direct_abs_env", "dev_direct", "<TMP>/abs_data", "<TMP>/abs_data"),
    ("r3b_dev_launcher_abs_env", "dev_launcher", "<TMP>/abs_data", "<TMP>/abs_data"),
    ("r4a_dev_direct_relative_env", "dev_direct", "rel_data", "<TMP>/rel_data"),
    ("r4b_dev_launcher_relative_env", "dev_launcher", "rel_data", "<TMP>/rel_data"),
    ("r5_exe_no_env", "exe", None, "<TMP>/local/StemPlayer"),
    ("r6a_exe_abs_env", "exe", "<TMP>/abs_data", "<TMP>/abs_data"),
    ("r6b_exe_relative_env", "exe", "rel_data", "<TMP>/rel_data"),
]


def _fill(text: str | None, tmp: Path) -> str | None:
    return None if text is None else text.replace("<REPO>", str(REPO)).replace("<TMP>", str(tmp))


def _probe_env(tmp: Path, env_value: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != config.ENV_DATA_ROOT}
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), str(TOOLS)])
    env["LOCALAPPDATA"] = str(tmp / "local")            # exe の行の「次の置き場」を、本物の LOCALAPPDATA にしない
    if env_value is not None:
        env[config.ENV_DATA_ROOT] = env_value
    return env


@pytest.mark.parametrize(("row", "mode", "env_value", "expected"), ROWS, ids=[r[0] for r in ROWS])
def test_parent_and_child_use_the_same_absolute_write_root(tmp_path, row, mode, env_value, expected):
    """見る物（条件 17）: 表の 1 行ごとに、別のプロセスで親の書く根と、親が起こした子（本物の別のプロセス）が読む書く根が、
    同じ絶対パスで、行の期待どおり。相対の環境変数の行（r4・r6b）は、起こした所（tmp_path）から絶対になる。
    見ていない物: 実 exe・子の中身（根を出すだけの物に替えてある）・環境変数が空文字のとき（入口の試験が見る）。"""
    env = _probe_env(tmp_path, _fill(env_value, tmp_path))
    r = subprocess.run([sys.executable, "-c", ROOT_PROBE, str(REPO), str(TOOLS), mode], cwd=tmp_path, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=PROBE_TIMEOUT_SEC)
    assert r.returncode == 0, (r.stdout[-400:], r.stderr[-800:])
    got = json.loads(r.stdout.strip().splitlines()[-1])
    want = _fill(expected, tmp_path)
    assert os.path.isabs(got["parent"]) and os.path.isabs(got["child"]), got
    assert Path(got["parent"]) == Path(got["child"]) == Path(want), (got, want)


# ---------------------------------------------------------------------- 条件 18
LOAD_FAIL_PROBE = r'''
import os, sys
repo, tools, blocked, bundle, neighbour = sys.argv[1:6]
sys.path[:0] = [repo, tools]

class Block:
    def find_spec(self, name, path=None, target=None):
        if name == blocked:
            raise ImportError("blocked by test: " + name)
        return None

sys.meta_path.insert(0, Block())
import launch_stemplayer
from pathlib import Path
launch_stemplayer.REPO = Path(bundle)               # 束の中（書いてはいけない所）を、tmp の偽物に
launch_stemplayer.FALLBACK_LOG = Path(neighbour)    # launcher の隣を、tmp の偽物に
import stemplayer_exe as entry
sys.exit(entry.main([]))
'''


@pytest.mark.parametrize("blocked", ["stemcore.config", "app.main"])
def test_load_failure_leaves_the_cause_under_the_data_root_and_not_in_the_bundle(tmp_path, blocked):
    """見る物（条件 18）: 別のプロセスで、stemcore.config／app.main の読み込みを失敗させて入口を回すと、終了コード 1・
    入口が決めた書く根（環境変数）の下のファイルに原因（読み込みを止めた印）が残り、束の中・launcher の隣（tmp の偽物）には何も書かれない。
    見ていない物: 設定の TOML の読み込み失敗・記録のファイルが書けない失敗（launcher の既存の試験が見る）・実 exe。"""
    root, bundle, neighbour = tmp_path / "data", tmp_path / "bundle", tmp_path / "neighbour" / "launch_error.txt"
    env = _probe_env(tmp_path, str(root))
    r = subprocess.run([sys.executable, "-c", LOAD_FAIL_PROBE, str(REPO), str(TOOLS), blocked, str(bundle), str(neighbour)],
                       cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=PROBE_TIMEOUT_SEC)
    assert r.returncode == 1, (r.returncode, r.stderr[-800:])
    texts = [p.read_text(encoding="utf-8", errors="replace") for p in root.rglob("*") if p.is_file()]
    assert any(f"blocked by test: {blocked}" in t for t in texts), texts
    assert not bundle.exists() and not neighbour.parent.exists()


# ---------------------------------------------------------------------- 条件 20
@pytest.mark.parametrize("flag", entry.PATH_FLAGS)
def test_relative_path_args_become_absolute_where_the_exe_was_started(tmp_path, monkeypatch, flag):
    """見る物（条件 20）: パスを取る 5 つの引数（`--restore` を含む）それぞれで、`--flag 値`・`--flag=値` の両方の形の相対パスが、起こした所（作業フォルダ）で絶対になる。
    パスでない引数・隣の引数は変えない。見ていない物: app.main の中で後から解かれる所。"""
    monkeypatch.chdir(tmp_path)
    want = os.path.abspath("rel dir/song.mp3")
    assert entry.absolutize_path_args([flag, "rel dir/song.mp3", "--other", "keep.mp3"]) == [flag, want, "--other", "keep.mp3"]
    assert entry.absolutize_path_args([f"{flag}=rel dir/song.mp3"]) == [f"{flag}={want}"]
    home = tmp_path / "home"   # 先頭の ~ は、絶対にする前に展開する（abspath を先にかけると、~ が途中の名前になって曲が無い扱いになる）
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    assert entry.absolutize_path_args([flag, "~/s.mp3"]) == [flag, str(home / "s.mp3")]


def test_absolute_empty_valueless_and_foreign_args_are_left_alone(tmp_path, monkeypatch):
    """見る物: 正規化済みの絶対のパス（正規化するだけなので、そのまま）・空の値・値が無い（最後の）引数・フラグに見える値・パスを取らない引数は変えない。"""
    monkeypatch.chdir(tmp_path)
    absolute = str(tmp_path / "a.mp3")
    for args in ([ "--open", absolute], ["--open", ""], ["--open"], ["--open", "--selftest"], ["--other", "rel.mp3"], ["rel.mp3"], [], ["--open="]):
        assert entry.absolutize_path_args(args) == args, args


def test_unique_abbreviation_is_treated_like_argparse_and_ambiguous_one_is_not(tmp_path, monkeypatch):
    """見る物: argparse は省略形を受ける（--op は --open）ので、パスを取る引数のどれか 1 つだけに当たる省略形は同じに扱う。
    2 つ以上に当たる省略形（--selftest-）・どれにも当たらない物は変えない（argparse も後者は誤りにする）。"""
    monkeypatch.chdir(tmp_path)
    assert entry.absolutize_path_args(["--op", "x.mp3"]) == ["--op", os.path.abspath("x.mp3")]
    assert entry.absolutize_path_args(["--selftest-s", "x.mp3"]) == ["--selftest-s", os.path.abspath("x.mp3")]
    for args in (["--selftest-", "x.mp3"], ["--zzz", "x.mp3"], ["--", "x.mp3"]):
        assert entry.absolutize_path_args(args) == args


def test_main_gives_the_app_absolute_paths_before_anything_changes_the_cwd(tmp_path, monkeypatch):
    """見る物: 入口の main が、app へ渡す引数のパスを絶対にしてから渡す（launcher が作業フォルダを替える前の起こした所から）。
    子の引数（--stemcore-child の後ろ）は変えない。見ていない物: 実 launcher（run_app は記録する物に替えた）。"""
    got: list = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(entry, "run_app", lambda a: got.append(a) or 0)
    monkeypatch.setattr(entry, "run_child", lambda a: got.append(("child", a)) or 0)
    env = {entry.ENV_DATA_ROOT: str(tmp_path / "data")}
    assert entry.main(["--open", "rel.mp3"], env) == 0 and entry.main([entry.CHILD_FLAG, "separate", "--in", "rel.mp3"], env) == 0
    assert got == [["--open", str(tmp_path / "rel.mp3")], ("child", ["separate", "--in", "rel.mp3"])]


def test_path_flags_are_the_value_taking_options_of_app_main_parse_args(monkeypatch):
    """見る物: 入口の PATH_FLAGS が、app/main.py の parse_args が登録する「値を取る引数」の全部と同じ（引数が増えたとき、入口の一覧が古くならない）。
    add_argument を覗いて数える。見ていない物: 各引数の値が本当にパスかどうか（今ある 4 つはすべて曲・フォルダ・JSON のパス）。"""
    seen: list = []
    real = argparse.ArgumentParser.add_argument

    def spy(self, *names, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        seen.append((names, kw))
        return real(self, *names, **kw)

    monkeypatch.setattr(argparse.ArgumentParser, "add_argument", spy)
    main.parse_args([])
    no_value = {"store_true", "store_false", "help", "version", "count"}
    value_flags = {n for names, kw in seen for n in names if n.startswith("--") and kw.get("action") not in no_value}
    assert value_flags == set(entry.PATH_FLAGS), value_flags


# ---------------------------------------------------------------------- [4] 根を決める所の起きにくい失敗
def test_no_candidate_means_no_start_and_nothing_written_under_the_start_folder(tmp_path, monkeypatch):
    """見る物: 候補（LOCALAPPDATA・ホーム）が使えればそれを選ぶ。候補が 1 つも取れないとき（LOCALAPPDATA が無く、ホームが決まらない）は NoDataRootError
    （起こした所の下も一時フォルダも根にしない）で、起こした所（tmp_path）に何も作られない。入口の main は、無指定の窓の道で、渡した辞書に環境変数を置かず・
    app も子も呼ばずに EXIT_STARTUP_FAILED で返る。環境変数に置かれる値は絶対。
    見ていない物: 環境変数が空文字のとき・子の引数つきで main を呼んだとき（同じ道を通るが、呼んでいない）・本物の環境（os.environ）への代入・
    tmp_path の外への書き込み・実 exe。"""
    def no_home() -> Path:
        raise RuntimeError("home unknown")

    monkeypatch.chdir(tmp_path)
    start_before = sorted(tmp_path.rglob("*"))
    with pytest.raises(entry.NoDataRootError):
        entry.decide_data_root({}, home=no_home)
    assert sorted(tmp_path.rglob("*")) == start_before   # 起こした所に、試しのファイルもフォルダも出来ていない
    assert entry.decide_data_root({entry.ENV_LOCALAPPDATA: str(tmp_path / "local")}, home=lambda: tmp_path / "home") == tmp_path / "local" / entry.APP_DIR_NAME
    assert entry.decide_data_root({}, home=lambda: tmp_path / "home") == tmp_path / "home" / "AppData" / "Local" / entry.APP_DIR_NAME
    blocked = tmp_path / "blocked"
    blocked.write_text("x", encoding="utf-8")
    assert entry.decide_data_root({entry.ENV_LOCALAPPDATA: str(blocked / "l")}, home=no_home) == blocked / "l" / entry.APP_DIR_NAME
    env = {entry.ENV_DATA_ROOT: "rel_root"}
    assert entry.ensure_data_root_env(env, home=no_home) == tmp_path / "rel_root" and env[entry.ENV_DATA_ROOT] == str(tmp_path / "rel_root")
    # 候補が 1 つも取れない: 環境変数を置かず、app も子も呼ばず、何も書かずに、0 でない終了コードで返る
    called: list = []
    monkeypatch.setattr(entry, "run_app", lambda a: called.append(a) or 0)
    monkeypatch.setattr(entry, "run_child", lambda a: called.append(a) or 0)
    monkeypatch.setattr(entry, "candidate_data_roots", lambda environ, home: [])   # main は本物の home を既定で使うので、候補の取得を空に替える（本物の置き場に触れない）
    empty: dict = {}
    before = sorted(tmp_path.rglob("*"))
    assert entry.main([], empty) == entry.EXIT_STARTUP_FAILED != 0
    assert empty == {} and called == [] and sorted(tmp_path.rglob("*")) == before
