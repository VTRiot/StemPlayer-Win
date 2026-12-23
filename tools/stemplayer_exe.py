"""exe（StemPlayer.exe）の入口。開発の起こし方（python -m app.main・tools/launch_stemplayer.py）では使わない。

やる事（この順）:
  1. 書く物の根を決めて、環境変数 STEMPLAYER_DATA_ROOT に置く（stemcore・app を読み込む前に。子は親の環境を引き継ぐ）
     既に在ればその値（試験と確かめの台本が差し替えられる）。無ければ %LOCALAPPDATA%\\StemPlayer。どちらも絶対パスにして置く
     （相対の値は、起こした所から絶対にする。親と子で書く根がずれない）。
     LOCALAPPDATA が無い・作れないときは、次の置き場（~\\AppData\\Local\\StemPlayer）。候補は、この 2 つだけ（一時フォルダは候補にしない:
     一時フォルダを探す道具は、ほかが使えないと起こした所へ戻り、そこへ試しのファイルを書くので、束の中へ書きうる）。候補が 1 つでも取れれば、起動は止めない。
     候補が 1 つも取れなければ、束の中へ書かないために、環境変数を置かず・何も書かず・stemcore も app も読み込まずに、終了コード EXIT_STARTUP_FAILED で起動をやめる。
     後に読む人（launcher・stemcore.config・子）は、環境変数の値をそのまま使う（読めたかどうか・フォルダの有無で根を選び直さない）。
     書く根を決めた後・stemcore と app を読み込む前に、ffmpeg が PATH に無ければ、見つかったフォルダを PATH に足す（親も子も。
     入れた直後は、起こした側の PATH が古いままのことがある）。
     先頭の引数が --setup-ffmpeg（ffmpeg が使えなければ winget で入れる）・--check-ffmpeg（使えるかを終了コードで返す。何も書かない）なら、
     それだけをして終わる（インストーラーが呼ぶ。stemcore も app も読み込まず、窓を出さない）。
  2. 先頭の引数が --stemcore-child なら、残りを stemcore.cli へ渡して、その終了コードで終わる（分離の子。通知は本物の標準出力へだけ）
  3. それ以外は、launcher（tools/launch_stemplayer.py の main）と同じ道で app.main を起こす。引数のうちパスを取る物（PATH_FLAGS）の値は、
     launcher が作業フォルダを書く根へ替える前に、起こした所で絶対にする（相対の曲のパスが「曲が無い」にならない）
  立ち上がりの失敗（上の 2・3 で例外）は、書く根の下の launch_error.txt に原因を残す（設定を読まずに置き場が決まる）。
  標準出力・標準エラーが無い起動の扱い（記録のファイルへ・無ければ捨てる先へ）は、launcher が持つ。

exe かどうかの見分け・LOCALAPPDATA を書いてよいのは、このファイルと tools/build_exe.py と app/jobs.py だけ（D7）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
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
FFMPEG_EXE = "ffmpeg.exe"
# Windows に覚えられている Path の置き場（利用者の分・機械の分の順）。winreg の定数の名前と、キー
ENV_REGISTRY_KEYS = (("HKEY_CURRENT_USER", "Environment"),
                     ("HKEY_LOCAL_MACHINE", r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
WINGET_LINKS_PARTS = ("Microsoft", "WinGet", "Links")   # 【根拠】winget の持ち運び型の物の呼び出し口（LOCALAPPDATA の下）
WINGET_ALIAS_PARTS = ("Microsoft", "WindowsApps", "winget.exe")   # PATH に無いときの winget の別名の置き場（LOCALAPPDATA の下）
SETUP_FLAG = "--setup-ffmpeg"
CHECK_FLAG = "--check-ffmpeg"
FFMPEG_LOG_NAME = "fetch_ffmpeg.log"   # インストーラーの知らせが指す名前（installer/StemPlayer.iss）
FFMPEG_SETUP_TIMEOUT_SEC = 900   # 【仮置き】約 115 MB は 1 Mbps でほぼ 15 分。遅い回線で時間切れになると言われたら見直す
# Essentials: 取る量が小さく、読む形式と libmp3lame が入っている
WINGET_INSTALL_ARGS = ("install", "--id", "Gyan.FFmpeg.Essentials", "-e", "--source", "winget", "--scope", "user",
                       "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity")
SETUP_OK = 0
SETUP_NO_WINGET = 3
SETUP_TIMED_OUT = 4
SETUP_NOT_FOUND = 5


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


def split_path_value(value: str) -> list[str]:
    """PATH の形の値を分ける。引用符の中の区切りでは分けず、引用符は落とす。"""
    out, cur, quoted = [], "", False
    for ch in value:
        if ch == '"':
            quoted = not quoted
        elif ch == os.pathsep and not quoted:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [d.strip() for d in out]


def _has_ffmpeg(directory: str) -> bool:
    try:
        return os.path.isfile(os.path.join(directory, FFMPEG_EXE))
    except (OSError, ValueError):
        return False


def _ffmpeg_candidate_dirs(environ: MutableMapping[str, str]) -> list[str]:
    """PATH に無いときに探すフォルダ（先に見る順）。読めない置き場は飛ばす。"""
    out: list[str] = []
    try:
        import winreg

        for hive, key in ENV_REGISTRY_KEYS:
            try:
                with winreg.OpenKey(getattr(winreg, hive), key) as handle:
                    value = winreg.QueryValueEx(handle, "Path")[0]
                out.extend(split_path_value(winreg.ExpandEnvironmentStrings(value)))
            except (OSError, TypeError):
                continue
    except ImportError:   # Windows でない
        pass
    local = environ.get(ENV_LOCALAPPDATA)
    if local:
        out.append(os.path.join(local, *WINGET_LINKS_PARTS))
    return out


def usable_ffmpeg(environ: MutableMapping[str, str]) -> str | None:
    """アプリと同じ探し方（shutil.which）で見つかる ffmpeg の絶対パス。相対で見つかる物は、作業フォルダが替わると見失うので「無い」。"""
    try:
        path = environ.get("PATH", "")
        found = shutil.which("ffmpeg", path=path)
        if found and os.path.dirname(found) == os.curdir:
            # Windows の which は起こした所を先に見る。アプリは作業フォルダを替えるので、その物は数えず、PATH の項目だけを順に見る
            found = next((hit for d in path.split(os.pathsep)
                          if Path(d).is_absolute() and (hit := shutil.which(os.path.join(d, FFMPEG_EXE)))), None)
        return found if found and Path(found).is_absolute() else None
    except Exception:  # noqa: BLE001
        return None


def ensure_ffmpeg_path(environ: MutableMapping[str, str] | None = None, extra_dirs: list[str] | None = None) -> str | None:
    """ffmpeg が使えないときだけ、足すと使えるようになる最初のフォルダを PATH の末尾に足して返す。足さなければ None。
    例外は出さない（起動を止めない。ffmpeg が無い事は、曲を読むときに画面が知らせる）。"""
    try:
        environ = os.environ if environ is None else environ
        if usable_ffmpeg(environ):
            return None
        before = environ.get("PATH")
        candidates = _ffmpeg_candidate_dirs(environ) if extra_dirs is None else extra_dirs
    except Exception:  # noqa: BLE001
        return None
    for d in candidates:
        try:   # 1 つの候補の失敗で、後の候補を飛ばさない
            # ドライブか UNC まで揃った物だけ（C:bin や \bin は、起こした所で指す先が変わる）
            if not (Path(d).is_absolute() and _has_ffmpeg(d)):
                continue
            environ["PATH"] = f"{before.rstrip(os.pathsep)}{os.pathsep}{d}" if before else d
            if usable_ffmpeg(environ):
                return d
            # 足しても見つからない（; を含むフォルダなど）。元に戻して次へ
            if before is None:
                del environ["PATH"]
            else:
                environ["PATH"] = before
        except Exception:  # noqa: BLE001
            continue
    return None


def _winget_command(environ: MutableMapping[str, str]) -> list[str] | None:
    found = shutil.which("winget", path=environ.get("PATH", ""))
    if found and Path(found).is_absolute():
        return [found]
    local = environ.get(ENV_LOCALAPPDATA)
    return [os.path.join(local, *WINGET_ALIAS_PARTS)] if local else None


def _write_log(log, text: str) -> None:  # noqa: ANN001
    """記録が書けなくても、入れる仕事は続ける。"""
    if log is None:
        return
    try:
        log.write((text + "\n").encode("utf-8", errors="replace"))
        log.flush()   # 同じファイルへ書く winget より先に出す
    except OSError:
        pass


def setup_ffmpeg(root: Path, environ: MutableMapping[str, str] | None = None, extra_dirs: list[str] | None = None,
                 winget: list[str] | None = None, timeout: float = FFMPEG_SETUP_TIMEOUT_SEC, suspend: bool = True) -> int:
    """ffmpeg が使えなければ winget で入れる。成否は、終わった後に使えるかだけで決める（winget の終了コードは記録だけ）。
    winget は引数の並びで起こす（cmd を通すと、パスの %…% が書き換わる）。"""
    environ = os.environ if environ is None else environ
    try:
        Path(root).mkdir(parents=True, exist_ok=True)
        log = open(Path(root) / FFMPEG_LOG_NAME, "wb")   # noqa: SIM115  毎回書き直す
    except OSError:
        log = None
    try:
        code = _install_ffmpeg(log, environ, extra_dirs, winget, timeout, suspend)
        _write_log(log, {SETUP_OK: "結果: ffmpeg は使える", SETUP_NO_WINGET: "結果: winget を起こせない",
                         SETUP_TIMED_OUT: "結果: 時間切れ", SETUP_NOT_FOUND: "結果: ffmpeg が見つからない"}[code])
        return code
    finally:
        if log is not None:
            log.close()


def _install_ffmpeg(log, environ, extra_dirs, winget, timeout, suspend) -> int:  # noqa: ANN001
    ensure_ffmpeg_path(environ, extra_dirs)
    if usable_ffmpeg(environ):
        return SETUP_OK
    head = _winget_command(environ) if winget is None else winget
    if not head:
        return SETUP_NO_WINGET
    cmd = [*head, *WINGET_INSTALL_ARGS]
    _write_log(log, "命令: " + " ".join(cmd))
    import proctree

    try:
        rc = proctree.run_tree(cmd, subprocess.DEVNULL if log is None else log, timeout, suspend)
    except OSError as e:
        _write_log(log, f"起こせなかった: {e}")
        return SETUP_NO_WINGET
    _write_log(log, f"時間切れ（{timeout} 秒）。子孫ごと止めた" if rc is None else f"終了コード: {rc}")
    ensure_ffmpeg_path(environ, extra_dirs)
    if usable_ffmpeg(environ):
        return SETUP_OK
    return SETUP_TIMED_OUT if rc is None else SETUP_NOT_FOUND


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
    if argv[:1] == [CHECK_FLAG]:   # 書く根も決めない（フォルダを作らない・何も書かない）
        env = os.environ if environ is None else environ
        ensure_ffmpeg_path(env)
        return 0 if usable_ffmpeg(env) else 1
    try:
        root = ensure_data_root_env(environ)
    except NoDataRootError:   # 書く根が決まらない。環境変数を置かず・何も書かず・stemcore も app も読み込まずに、起動をやめる
        return EXIT_STARTUP_FAILED
    try:
        if argv[:1] == [SETUP_FLAG]:
            import proctree

            proctree.reset_dll_dir()
            return setup_ffmpeg(root, environ, suspend=proctree.hold_tree() is not None)
        ensure_ffmpeg_path(environ)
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
