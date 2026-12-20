"""exe（StemPlayer.exe）の入口。開発の起こし方（python -m app.main・tools/launch_stemplayer.py）では使わない。

やる事（この順）:
  1. 書く物の根を決めて、環境変数 STEMPLAYER_DATA_ROOT に置く（stemcore・app を読み込む前に。子は親の環境を引き継ぐ）
     既に在ればその値（試験と確かめの台本が差し替えられる）。無ければ %LOCALAPPDATA%\\StemPlayer。どちらも絶対パスにして置く
     （相対の値は、起こした所から絶対にする。親と子で書く根がずれない）。
     LOCALAPPDATA が無い・作れないときは、次の置き場（~\\AppData\\Local\\StemPlayer）。候補は、この 2 つだけ（一時フォルダは候補にしない:
     一時フォルダを探す道具は、ほかが使えないと起こした所へ戻り、そこへ試しのファイルを書くので、束の中へ書きうる）。候補が 1 つでも取れれば、起動は止めない。
     候補が 1 つも取れなければ、束の中へ書かないために、環境変数を置かず・何も書かず・stemcore も app も読み込まずに、終了コード EXIT_STARTUP_FAILED で起動をやめる。
     後に読む人（launcher・stemcore.config・子）は、環境変数の値をそのまま使う（読めたかどうか・フォルダの有無で根を選び直さない）。
  2. 先頭の引数が --stemcore-child なら、残りを stemcore.cli へ渡して、その終了コードで終わる（分離の子。通知は本物の標準出力へだけ）
  3. それ以外は、launcher（tools/launch_stemplayer.py の main）と同じ道で app.main を起こす。引数のうちパスを取る物（PATH_FLAGS）の値は、
     launcher が作業フォルダを書く根へ替える前に、起こした所で絶対にする（相対の曲のパスが「曲が無い」にならない）
  立ち上がりの失敗（上の 2・3 で例外）は、書く根の下の launch_error.txt に原因を残す（設定を読まずに置き場が決まる）。
  標準出力・標準エラーが無い起動の扱い（記録のファイルへ・無ければ捨てる先へ）は、launcher が持つ。

exe かどうかの見分け・LOCALAPPDATA を書いてよいのは、このファイルと tools/build_exe.py と app/jobs.py だけ（D7）。
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from collections.abc import Callable, MutableMapping
from pathlib import Path

# 置く側は stemcore.config を読み込む前に要るので、名前を写す（stemcore.config.ENV_DATA_ROOT・app.jobs.CHILD_FLAG と同じ事は試験で見る）
ENV_DATA_ROOT = "STEMPLAYER_DATA_ROOT"
CHILD_FLAG = "--stemcore-child"
ENV_LOCALAPPDATA = "LOCALAPPDATA"
APP_DIR_NAME = "StemPlayer"
HOME_LOCAL_PARTS = ("AppData", "Local")   # 【根拠】Windows の既定の LOCALAPPDATA（~\AppData\Local）。環境変数が無いときの次の置き場
PATH_FLAGS = ("--open", "--restore", "--selftest", "--selftest-out", "--selftest-song")   # app/main.py の parse_args のうち、パスを取る引数（同じ一覧である事は試験で見る）
STARTUP_ERROR_NAME = "launch_error.txt"  # launcher の次の置き場（tools/launch_stemplayer.py の FALLBACK_LOG）と同じ名前
EXIT_STARTUP_FAILED = 1   # 立ち上がりの失敗の終了コード（0 でなければよい。launcher の「起こせなかった」と同じ値にそろえる）。書く根が決まらないときもこれ（何も書かずに終わる）


class NoDataRootError(RuntimeError):
    """書く根の候補が 1 つも取れない。起こした所の下を根にすると、exe のフォルダで起こされたとき束の中へ書くので、根にしない。"""


def candidate_data_roots(environ: MutableMapping[str, str], home: Callable[[], Path]) -> list[Path]:
    """書く根の候補（先に試す順）: LOCALAPPDATA の下・ホームの AppData\\Local の下、の 2 つだけ。取れない候補は飛ばす。
    ここでは名前を組むだけで、どこにも書かない・どこも探さない（一時フォルダは候補にしない。入口の頭の説明）。"""
    out: list[Path] = []
    local = environ.get(ENV_LOCALAPPDATA)
    if local:
        out.append(Path(local) / APP_DIR_NAME)
    try:
        out.append(home().joinpath(*HOME_LOCAL_PARTS, APP_DIR_NAME))
    except (RuntimeError, OSError):   # ホームが決まらない
        pass
    return out


def decide_data_root(environ: MutableMapping[str, str] | None = None, home: Callable[[], Path] = Path.home) -> Path:
    """環境変数 STEMPLAYER_DATA_ROOT があればその値（作らない）。無ければ、候補のうち最初に作れた物。全部作れなければ最後の候補
    （候補が 1 つでも取れれば、起動は止めない）。候補が 1 つも取れなければ NoDataRootError（束の中へ書かないために、起動をやめる。D2）。
    返すのは、いつも絶対パス（相対は起こした所から絶対にする）。候補のフォルダが既に在って書けない場合は、書けるかを試さない
    （この機械の利用者の LOCALAPPDATA の下は書ける前提。書けない機械では記録が残らない）。"""
    environ = os.environ if environ is None else environ
    given = environ.get(ENV_DATA_ROOT)
    if given:
        return Path(os.path.abspath(given))
    cands = candidate_data_roots(environ, home)
    for cand in cands:
        try:
            cand.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        return Path(os.path.abspath(cand))
    if not cands:
        raise NoDataRootError("書く根の候補の名前が 1 つも取れない（LOCALAPPDATA・ホーム）")
    return Path(os.path.abspath(cands[-1]))


def ensure_data_root_env(environ: MutableMapping[str, str] | None = None, home: Callable[[], Path] = Path.home) -> Path:
    """決めた根を環境変数に置く（stemcore を読み込む前に呼ぶ）。"""
    environ = os.environ if environ is None else environ
    root = decide_data_root(environ, home)
    environ[ENV_DATA_ROOT] = str(root)
    return root


def record_startup_failure(root: Path) -> None:
    """立ち上がりの失敗の原因を、書く根の直下へ残す。残せなくても例外を出さない（残す所が無いときは、終了コードだけが残る）。"""
    try:
        root.mkdir(parents=True, exist_ok=True)
        with open(root / STARTUP_ERROR_NAME, "a", encoding="utf-8") as fh:
            fh.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} exe の立ち上がりの失敗 ---\n")
            fh.write(traceback.format_exc())
    except Exception:  # noqa: BLE001
        pass


def run_child(args: list[str]) -> int:
    """exe を分離の子として使う（stemcore.cli の __main__ と同じ手順）。通知は本物の標準出力へだけ書く。
    親（app/jobs.py の default_spawn）が、3 本のパイプ付きで起こす前提。パイプの無い形で直に起こすのは使い方の外。"""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    from stemcore import cli

    real_out = sys.stdout
    sys.stdout = sys.stderr
    return cli.main(args, sys.stdin, real_out)


def absolutize_path_args(args: list[str]) -> list[str]:
    """パスを取る引数（PATH_FLAGS）の値を、いまの作業フォルダ（起こした所）で絶対にする。launcher が作業フォルダを書く根へ替える前に呼ぶ。
    `--flag 値` と `--flag=値` の両方。値は、先頭の `~` を展開してから絶対にする（絶対のパスは正規化するだけ。app/main.py が後で行うのと同じ順）。
    空の値・パスでない引数・値の無い引数は変えない。省略形（--op など）は、パスを取る引数の
    どれか 1 つだけに当たるときに限り同じに扱う（argparse の省略形と同じ決め方）。
    見ない物（範囲の外）: `-` で始まる値（`--open -1` など）・`--` より後の引数・展開できない先頭の `~`（ホームが決まらない・居ない利用者の名前。
    そのときは `~` を字のまま、起こした所の下の名前として絶対にする。開発の起こし方では、同じ値は失敗になる）。利用者はダブルクリックで起こす。引数つきは開発者と確かめの台本だけ。"""
    out = list(args)
    i = 0
    while i < len(out):
        name, eq, value = out[i].partition("=")
        flags = [f for f in PATH_FLAGS if f == name] or [f for f in PATH_FLAGS if f.startswith(name) and name.startswith("--") and len(name) > 2]
        if len(flags) == 1:
            if eq:
                out[i] = f"{name}={_absolute(value)}"
            elif i + 1 < len(out) and not out[i + 1].startswith("-"):
                out[i + 1] = _absolute(out[i + 1])
                i += 1
        i += 1
    return out


def _absolute(value: str) -> str:
    return os.path.abspath(os.path.expanduser(value)) if value else value


def run_app(args: list[str]) -> int:
    """launcher と同じ道で app.main を起こす（記録・標準出力の扱いは launcher の main が持つ）。"""
    import launch_stemplayer

    sys.argv = [sys.argv[0], *args]
    return launch_stemplayer.main()


def main(argv: list[str] | None = None, environ: MutableMapping[str, str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        root = ensure_data_root_env(environ)
    except NoDataRootError:   # 書く根が決まらない。環境変数を置かず・何も書かず・stemcore も app も読み込まずに、起動をやめる
        return EXIT_STARTUP_FAILED
    try:
        if argv[:1] == [CHILD_FLAG]:
            return run_child(argv[1:])
        return run_app(absolutize_path_args(argv))
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001  立ち上がりの失敗を、消えない所へ残す
        record_startup_failure(root)
        return EXIT_STARTUP_FAILED


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()  # PyInstaller 文書の定めの位置（__main__ の中の最初）
    sys.exit(main())
