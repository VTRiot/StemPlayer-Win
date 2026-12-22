"""exe と開発の起こし方の、置き場と子の起こし方（010-B1。条件 11・12）。

見る物: 書く物の根 `DATA_ROOT`（環境変数 `STEMPLAYER_DATA_ROOT` の有無）／書く 4 か所（記録・結果の根・予期しない失敗の記録・
自己試験の結果の既定）が `DATA_ROOT` の下を指す事／読む物（設定・辞書・画面の部品）が `REPO_ROOT` の下のままな事／
子の命令の形（開発・exe）／`--selftest-song` が自己試験の台へ渡る事／ソースの Grep（exe の見分けと根の使い所の一覧）。
見ていない物: 実 exe（B2 が作る）・窓・実際の分離・`tools/`（B2 が `tools/stemplayer_exe.py` などを足す。この試験は `tools/` を見ない）・
アイコンの実際の読み込み（`app/main.py` の `config.REPO_ROOT / [icon] ico` は、下の一覧の「読む所」として Grep で見るだけ）。
残る危険（直さない。試験を守る試験を足さないと防げない）: 製品の `cli._log_unexpected` が `config.REPO_ROOT` を使う形に戻った版では、下の PROBE は、
`DATA_ROOT` が試験専用の根でも、本物の `_work\\logs\\separate_job7.log` に 1 行書いてから失敗する（壊れた版を見つけて落ちる試験が、落ちる前に書く）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import jobs, main
from stemcore import config

REPO = config.REPO_ROOT

# 別のプロセスで、環境変数を置いたまま製品の置き場の解きを呼び、結果を JSON で返させる（今のプロセスの config を汚さない）
PROBE = r"""
import argparse, json, sys
from pathlib import Path
from stemcore import cli, config, i18n
from app import jobs, main, server
unexpected = None
if len(sys.argv) > 1 and str(config.DATA_ROOT) == sys.argv[1]:   # 書く先が、試験専用の根と同じときだけ書く（本物の _work\logs へは書かない）
    try:
        raise RuntimeError("probe")
    except RuntimeError:
        unexpected = cli._log_unexpected(7)
mgr = jobs.JobManager(clean_on_start=False)
out = {
    "data_root": str(config.DATA_ROOT), "repo_root": str(config.REPO_ROOT),
    "app_logs": str(jobs.configured_logs_dir()), "stems_root": str(mgr.stems_root),
    "unexpected_log": str(unexpected) if unexpected else None, "selftest_out": str(main.selftest_out_path(argparse.Namespace(selftest_out=None))),
    "config_path": str(config.DEFAULT_CONFIG_PATH), "catalog_ja": str(i18n.catalog_path("ja")),
    "web_dir": str(server.AppServer(mgr).web_dir),
}
print(json.dumps(out))
"""


def _probe(env_root: Path | None, tmp_path: Path) -> dict:
    import os
    env = {k: v for k, v in os.environ.items() if k != config.ENV_DATA_ROOT}
    if env_root is not None:
        env[config.ENV_DATA_ROOT] = str(env_root)
    # 環境変数なしの形は、予期しない失敗の記録を書かない（書く先が本物の _work\logs になるため）。環境変数ありの形は、試験専用の根の下にだけ書く
    expect_root = [str(env_root)] if env_root is not None else []
    r = subprocess.run([sys.executable, "-c", PROBE, *expect_root], cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _under(child: str, root: str) -> bool:
    return Path(child).resolve().is_relative_to(Path(root).resolve())


def test_data_root_defaults_to_repo_root_without_env(tmp_path):
    """見る物: 環境変数が無いとき DATA_ROOT == REPO_ROOT（開発・試験の今のまま）。見ていない物: 環境変数が空文字のとき（無いのと同じ扱いにしてある）。
    この形では何も書かない（書く先が本物の _work\\logs になるため）。"""
    got = _probe(None, tmp_path)
    assert got["data_root"] == got["repo_root"] == str(REPO)


def test_data_root_follows_env(tmp_path):
    """見る物: 環境変数があるとき DATA_ROOT はその値で、REPO_ROOT は動かない。"""
    root = tmp_path / "data"
    got = _probe(root, tmp_path)
    assert got["data_root"] == str(root) and got["repo_root"] == str(REPO)


def test_four_write_places_follow_data_root_and_read_places_stay(tmp_path):
    """見る物: 環境変数を置いた別プロセスで、書く 4 か所が DATA_ROOT の下・読む所（設定・辞書・web_dir）が REPO_ROOT の下。
    見ていない物: アイコンの読み込み（Grep の一覧で見る）。この試験は、試験専用の根（tmp_path）の下にだけ書く（本物の _work\\logs へは書かない）。"""
    root = tmp_path / "data"
    got = _probe(root, tmp_path)
    assert got["unexpected_log"], "予期しない失敗の記録が書かれなかった（書く根が渡した根と違う）"
    for key in ("app_logs", "stems_root", "unexpected_log", "selftest_out"):
        assert _under(got[key], str(root)), (key, got[key])
        assert not _under(got[key], str(REPO)), (key, got[key])
    for key in ("config_path", "catalog_ja", "web_dir"):
        assert _under(got[key], str(REPO)), (key, got[key])
        assert not _under(got[key], str(root)), (key, got[key])
    assert Path(got["unexpected_log"]).is_file()  # 予期しない失敗の記録は、実際に DATA_ROOT の下へ書かれた


# ---------------------------------------------------------------------- 子の命令の形（D7）
def test_child_command_dev_is_python_dash_m(monkeypatch, tmp_path):
    """見る物: 凍っていない（開発）とき、今と同じ `[python, -m, stemcore.cli, separate, …]` と作業フォルダ REPO_ROOT。"""
    monkeypatch.delattr(sys, "frozen", raising=False)
    cmd = jobs.child_command(tmp_path / "a.mp3", tmp_path / "out", 3)
    assert cmd == [jobs.child_python()[0], "-m", "stemcore.cli", "separate", "--in", str(tmp_path / "a.mp3"),
                   "--out", str(tmp_path / "out"), "--job", "3"]
    assert jobs.child_cwd() == config.REPO_ROOT


def test_child_command_frozen_is_same_exe_with_hidden_flag(monkeypatch, tmp_path):
    """見る物: sys.frozen と sys.executable を差し替えた模型で、exe のとき `[exe, --stemcore-child, separate, --in, …]`、
    作業フォルダが DATA_ROOT（無ければ作る）。見ていない物: 実 exe が実際に子の入口へ回す事（B2）。"""
    fake_exe = str(tmp_path / "StemPlayer.exe")
    data = tmp_path / "newdata"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", fake_exe)
    monkeypatch.setattr(config, "DATA_ROOT", data)
    cmd = jobs.child_command(tmp_path / "a.mp3", tmp_path / "out", 3)
    assert cmd == [fake_exe, "--stemcore-child", "separate", "--in", str(tmp_path / "a.mp3"),
                   "--out", str(tmp_path / "out"), "--job", "3"]
    assert not data.exists()
    assert jobs.child_cwd() == data and data.is_dir()


# ---------------------------------------------------------------------- --selftest-song（D8）
def test_selftest_song_arg_parsed_and_needs_selftest(tmp_path, capsys):
    """見る物: 引数が読まれる・--selftest なしは --selftest-out と同じ使い方の誤り（終了コード 2）・既定は None。"""
    a = main.parse_args(["--selftest", str(tmp_path), "--selftest-song", "x.mp3"])
    assert a.selftest_song == "x.mp3" and main.parse_args(["--selftest", str(tmp_path)]).selftest_song is None
    with pytest.raises(SystemExit) as e:
        main.parse_args(["--selftest-song", "x.mp3"])
    assert e.value.code == 2 and "一緒に使う" in capsys.readouterr().err


def test_selftest_song_reaches_the_bench(tmp_path):
    """見る物: `--selftest-song` の曲が、自己試験の台（bench_factory）へ `song=` で渡る・渡さないときは `song` を足さない
    （既存の台の作り方を変えない）。窓は出さない（窓の部品は模型で、台の作りの時点で止める）。見ていない物: 台が曲を実際に読む所（test_selftest.py）。"""
    seen: list = []

    def stop_here(d, o, **kw):  # noqa: ANN001, ANN003, ANN202
        seen.append((d, o, kw))
        raise RuntimeError("台の作りで止める")

    for argv, want in ((["--selftest-song", str(tmp_path / "s.mp3")], {"song": (tmp_path / "s.mp3").absolute()}), ([], {})):
        args = main.parse_args(["--selftest", str(tmp_path), "--selftest-out", str(tmp_path.parent / "r.json"), *argv])
        with pytest.raises(RuntimeError):
            main.run_selftest(args, webview_module=object(), bench_factory=stop_here, manager_factory=lambda **kw: None)
        assert seen[-1][2] == want


# ---------------------------------------------------------------------- 条件 12: 置き場を解く所と exe の見分けの集まり
# 「frozen」は dataclass(frozen=True)・frozenset にも現れるので、exe の見分けの形（sys.frozen・"frozen" の文字列・_MEIPASS）で数える
EXE_MARK = re.compile(r"""sys\.frozen|["']frozen["']|_MEIPASS|LOCALAPPDATA""")
FROZEN_ONLY = re.compile(r"""sys\.frozen|["']frozen["']""")

# 根を使う所の一覧（ファイル: 使う回数）。理由を 1 つずつ書く。増えたらこの試験が落ちる（増やすなら理由を足す）
REPO_ROOT_USES = {
    "stemcore/config.py": 3,   # 定義・DEFAULT_CONFIG_PATH（設定を読む）・DATA_ROOT の既定
    "stemcore/i18n.py": 1,     # catalog_path（辞書を読む。置き場を解く所）
    "app/main.py": 1,          # アイコン（束ねた物を読む）
    "app/server.py": 2,        # web_dir（画面の部品を読む）・自己試験の曲の既定（開発の曲。exe は --selftest-song で渡す）
    "app/jobs.py": 1,          # child_cwd の開発側（今まで通りの作業フォルダ）
}
DATA_ROOT_USES = {
    "stemcore/config.py": 1,   # 定義（環境変数の有無で決める。数えるのは実行行だけ）
    "stemcore/cli.py": 1,      # 予期しない失敗の記録
    "app/jobs.py": 5,          # configured_logs_dir・stems_root の既定・child_cwd（mkdir と return の 2 行）・済んだ結果の控えの既定（for_app）
    "app/main.py": 2,          # 自己試験の結果の既定・二重の起動の持ち主の名前（書く根ごとに 1 つ）
    "app/settings.py": 1,      # 既定のフォルダの設定のファイル（settings.json）の置き場
    "app/memory.py": 1,        # 音量と再生位置の覚え（memory.json）の置き場の既定（from_config）
    "app/playlist.py": 1,      # 曲の列（playlist.json）の置き場の既定（from_config）
}


def _py_files() -> list[Path]:
    return sorted([*(REPO / "stemcore").glob("*.py"), *(REPO / "app").glob("*.py")])


def _code_lines(path: Path) -> list[str]:
    """説明（# コメント行・三連引用の文）でなく実行される行だけ。簡易（行頭 # の行と、三連引用の中の行を除く）。"""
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
        if s.startswith("#"):
            continue
        out.append(re.sub(r"\s#.*$", "", line))
    return out


def _count(pattern: str, path: Path) -> int:
    return sum(len(re.findall(pattern, ln)) for ln in _code_lines(path))


def test_exe_mark_absent_from_stemcore_and_only_jobs_in_app():
    """見る物: `stemcore/*.py` に exe の見分け・LOCALAPPDATA が 0 件。`app/*.py` では exe の見分け（sys.frozen）が app/jobs.py だけ、
    LOCALAPPDATA は 0 件。実行される行だけ数える。見ていない物: `tools/`（`tools/` は test_exe_entry.py が見る）・tests/・exe の見分けの別の書き方
（フォルダの有無で見分ける枝など、上の 3 つの形に当たらない物。stemcore から app を読み込む事も見ない）。"""
    for p in (REPO / "stemcore").glob("*.py"):
        assert _count(EXE_MARK.pattern, p) == 0, p.name
    hits = {p.name: _count(FROZEN_ONLY.pattern, p) for p in (REPO / "app").glob("*.py")}
    assert {k for k, v in hits.items() if v} == {"jobs.py"}, hits
    assert sum(_count(r"LOCALAPPDATA|_MEIPASS", p) for p in (REPO / "app").glob("*.py")) == 0


def test_root_uses_match_the_decided_lists():
    """見る物: `REPO_ROOT`（読む所）と `DATA_ROOT`（書く所）を使う実行行が、上の一覧（理由つき）と、ファイルごとに回数まで一致する。
    一覧に無いファイルが使えば落ちる（置き場を解く所が増えた印）。見ていない物: `tools/`・tests/・`stemcore/config.py` の外の `__file__`・使う回数が同じままの根の用途の取り替え
（識別子の数だけを見る。どの用途に使うかは、上の別プロセスの試験が見る）。"""
    repo = {p.relative_to(REPO).as_posix(): _count(r"\bREPO_ROOT\b", p) for p in _py_files()}
    data = {p.relative_to(REPO).as_posix(): _count(r"\bDATA_ROOT\b", p) for p in _py_files()}
    assert {k: v for k, v in repo.items() if v} == REPO_ROOT_USES
    assert {k: v for k, v in data.items() if v} == DATA_ROOT_USES


def test_ffmpeg_is_started_without_a_console_window(monkeypatch):
    """分離の子が ffmpeg を起こすとき、黒い窓を出さない指定を渡す（exe で「分離」を押した瞬間に黒い窓が一瞬出た）。
    見る物: `stemcore/decode.py` の `_run_ffmpeg` が `subprocess.run` へ渡す `creationflags` が、この OS の「窓を出さない」の値（無い OS では 0）で、
    標準入力を閉じ・出力をパイプで受ける指定が前と同じ事。
    見ていない物: 実際に窓が出ない事（実機。exe で「分離」を押して見る）・ffmpeg のほかに子が起こすプロセス（いまは無い）。"""
    import subprocess

    from stemcore import decode

    seen = {}

    def fake_run(args, **kw):
        seen.update(kw, args=args)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(decode.subprocess, "run", fake_run)
    decode._run_ffmpeg(["ffmpeg", "-version"], 5)
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert seen["stdin"] is subprocess.DEVNULL and seen["capture_output"] is True and seen["timeout"] == 5
