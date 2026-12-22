"""StemPlayer.exe を作る 1 つの命令。

    python tools/build_exe.py                  dist\\StemPlayer\\StemPlayer.exe を作る（exe と、その隣の _internal\\。窓だけの exe）
    python tools/build_exe.py --dist D --name N   置き場と名前を替える（試験用。既定が本番）

作る前に、置き場の下の exe から起きたプロセスが動いていないかを見る（実行ファイルのパスで見分ける。パスが読めない物は、名前が置き場の exe と
同じなら「居る」とみなす）。居たら、終わらせずに、何が動いているか（番号・パス）と「閉じてから回し直す」文を出して、終了コード EXIT_RUNNING（3。これだけが返す）で止まる。
置き場には触らない。作れなかったときは EXIT_BUILD_FAILED（4）。--name は区切りを含まない名前だけ（含むと、作らずに使い方の誤り 2）。
（動いている物を終わらせると、鳴らしている曲が止まり、分離の結果が消える。開いている物を新しい版に替えるのは tools/swap_exe.py）
作り直しは PyInstaller の --noconfirm（上書き）で行う。この命令自身は、何も消さない・写しも作らない。途中の物と spec と出力の記録は build\\ の下（リポジトリに入れない。--dist を替えたときは、その置き場の下の _pyinstaller_work\\。
出力の記録 pyinstaller_stdout.txt・pyinstaller_stderr.txt は <名前>_log\\ に、作るたびに上書きされる）。
束ねる読み物（config・app\\web・app\\assets）は、フォルダごとに決めた製品が使う種類（BUNDLE_SUFFIXES の拡張子）だけを拾い、名前に .bak を含む控えと __pycache__ を除いた
一覧を作り、1 つずつ元のファイルから直に PyInstaller へ渡す（--add-data <元のファイル>;<束の中の同じ相対のフォルダ>。リポジトリの控えは消さない・動かさない。
配る物に古い版のコードや設定が混ざらないように）。新しい種類の読み物を足すときは、BUNDLE_SUFFIXES に拡張子を足す。
製品が使わない開発の部品（EXCLUDED_MODULES）は、--exclude-module で束から外す。
引数を読んだ後の、どの段の失敗も（動いている物を調べる所の失敗・束ねるフォルダが無い／空を含む）、作れなかった文と EXIT_BUILD_FAILED（4）になる
（動いている物が居たと分かったときだけ 3。使い方の誤りは 2）。束ねるファイルの 1 つずつの有無（辞書・画面の部品が欠けていないか）は見ない。
終わりに、かかった秒・exe のバイト数と更新の時刻・置き場のバイト数とファイルの数を出す。
exe かどうかの見分け・LOCALAPPDATA を書いてよいのは、tools/stemplayer_exe.py・tools/build_exe.py・app/jobs.py だけ（D7）。
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from stemcore import config  # noqa: E402

DEFAULT_NAME = "StemPlayer"
DEFAULT_DIST = REPO / "dist"
BUILD_DIR = REPO / "build"        # 途中の物と spec の置き場（.gitignore で無視）
ENTRY = REPO / "tools" / "stemplayer_exe.py"
TOOLS_DIR = REPO / "tools"        # 入口が import する launch_stemplayer を、束ねる探し先に足す
EXIT_RUNNING = 3                  # 動いている StemPlayer が居て（パスが読めない同名の物を含む）、作らずに止まった。この値は、これだけが返す
EXIT_BUILD_FAILED = 4             # 作れなかった（PyInstaller の失敗・exe が出来ない・記録が書けない）。PyInstaller 自身の終了コードは返さず、文に書く。使い方の誤りは argparse の 2
WORK_SUBDIR = "_pyinstaller_work"  # --dist を替えたとき、途中の物と spec を、その置き場の下へ分ける名前（既定の dist のときは BUILD_DIR）
LONG_PATH_PREFIX = "\\\\?\\"      # Windows の長いパスの頭（`\\?\`）。同じ場所でも表記が違うので、比べる前に外す
SEP = os.pathsep                  # --add-data の区切り（Windows は ";"。PyInstaller 文書の定め）
# 束ねる読み物のフォルダ（リポジトリのルートから。束の中でも同じ相対の場所に置く）と、そこで製品が使う種類（拡張子）。
# 種類で拾うのは、開発の控えの名前の形（*.mutbase.*・*.pre_mut_*・*.good・*_final など）を並べ上げなくても混ざらないようにするため。
BUNDLE_SUFFIXES = {
    "config": (".toml",),
    "app/web": (".html", ".js", ".css", ".svg", ".png", ".txt"),   # .txt は同梱の部品の LICENSE（画面の部品と一緒に配る）
    "app/assets": (".ico",),
}
BUNDLED_DIRS = tuple(BUNDLE_SUFFIXES)
BUNDLE_SKIP = ("*.bak*", "__pycache__")   # 拡張子が合っても束に入れない名前（例: x.bak.png）
# 束に入れないモジュール。開発の環境（試験と、exe を作る道具）にしか要らない物が、ライブラリの中の遅い import をたどって入るのを止める。
# setuptools と colorama は、import を塞いだ状態で製品の部品の読み込みと模型の適用が通る事を確かめて外した（tqdm の colorama の import は、無くてもよい形）。
EXCLUDED_MODULES = (
    "pytest", "_pytest", "py", "pluggy", "iniconfig", "pygments",                # 試験の道具（py は pytest の配る 1 ファイル）
    "PyInstaller", "_pyinstaller_hooks_contrib", "altgraph", "pefile", "ordlookup", "peutils", "win32ctypes",   # exe を作る道具とその依存
    "colorama",
    "setuptools", "_distutils_hack", "pkg_resources",
)


def bundle_data_files(repo: Path = REPO) -> list[tuple[Path, str]]:
    """束ねる読み物のファイルの一覧: (元のファイル, 束の中の置き先のフォルダ＝元の相対のフォルダ)。BUNDLED_DIRS の下から、
    拡張子が BUNDLE_SUFFIXES に在る物だけを拾い、パスの途中のどこかが BUNDLE_SKIP に当たる物（名前に .bak を含む控え・__pycache__）を除く。
    見るだけで、写さない・消さない。"""
    out: list[tuple[Path, str]] = []
    for rel in BUNDLED_DIRS:
        base = repo / rel
        found = 0
        for p in sorted(base.rglob("*")):
            parts = p.relative_to(base).parts
            if p.is_file() and p.suffix.lower() in BUNDLE_SUFFIXES[rel] and not any(fnmatch.fnmatch(part, pat) for part in parts for pat in BUNDLE_SKIP):
                out.append((p, p.parent.relative_to(repo).as_posix()))
                found += 1
        if not found:   # フォルダが無い・束ねる物が 1 つも無い。空のまま通すと、設定や画面の無い exe が「作れた」になる
            raise FileNotFoundError(f"束ねる読み物が無い: {base}")
    return out


def pyinstaller_command(dist: Path, name: str, work_root: Path = BUILD_DIR) -> list[str]:
    """PyInstaller の命令。指定は段 A の試作（計画書 §1-4）の通った組み合わせ＋exe の絵。途中の物と spec は work_root の下。
    束ねる読み物は、bundle_data_files の一覧を 1 つずつ（元のファイルから直に。ファイルを渡したときの置き先は、束の中のフォルダの名前）。"""
    ico = config.REPO_ROOT / config.load()["icon"]["ico"]
    return [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--noconsole", "--name", name,
        "--icon", str(ico),
        "--distpath", str(dist), "--workpath", str(work_root / name), "--specpath", str(work_root / f"{name}_spec"),
        "--paths", str(REPO), "--paths", str(TOOLS_DIR),
        *[arg for src, dest in bundle_data_files() for arg in ("--add-data", f"{src}{SEP}{dest}")],
        "--collect-data", "demucs", "--collect-submodules", "demucs",
        "--collect-all", "webview",
        # 重みの checkpoint の pickle が numpy.core.multiarray を名指しする（numpy 2 では numpy.core は旧名の橋）。
        # 静的な解析では読まれない名前なので束ねる（落とすと重みの読み込みで ModuleNotFoundError になる。段 A で実測）
        "--collect-submodules", "numpy.core",
        *[arg for module in EXCLUDED_MODULES for arg in ("--exclude-module", module)],
        str(ENTRY),
    ]


def _norm(p: str | Path) -> str:
    """比べる前の形。長いパスの頭（`\\\\?\\`）は、ドライブ付きの形（`\\\\?\\C:\\…`）だけ外す。ネットワークの置き場の表記（`\\\\?\\UNC\\…`）は見分けない
    （置き場はこの機械のローカルのフォルダ。D1。--dist にネットワークの置き場を渡すと、動いている物を見逃しうる）。"""
    s = str(p)
    if s.startswith(LONG_PATH_PREFIX):
        s = s[len(LONG_PATH_PREFIX):]
    return os.path.normcase(os.path.abspath(s))


def find_running(folder: Path) -> list[dict]:
    """動いている StemPlayer（自分は除く）。次のどちらかなら「居る」（止まる側へ倒す）:
    実行ファイルのパスが読めて folder の下（`\\\\?\\` の頭は外して比べる）／パスが読めない（権限など）が、名前が folder の exe（<フォルダ名>.exe）と同じ。
    パスが読めて folder の外なら、同じ名前でも見ない。名前も読めない物は見分けられない。パスが読めない物の exe は None で返る。
    比べは _norm の形（ドライブ付きの長いパスの頭だけ外す。ネットワークの置き場の表記は見分けない。置き場はこの機械のローカルのフォルダ。D1）。"""
    root = _norm(folder) + os.sep
    exe_name = f"{folder.name}.exe".lower()
    me = os.getpid()
    found = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = proc.info
            if info["pid"] == me:
                continue
            exe = info.get("exe")
            if exe:
                if (_norm(exe) + os.sep).startswith(root):
                    found.append({"pid": info["pid"], "exe": exe})
            elif (info.get("name") or "").lower() == exe_name:
                found.append({"pid": info["pid"], "exe": None})
        except psutil.Error:
            continue
    return found


def tree_stats(root: Path) -> dict:
    files = [p for p in root.rglob("*") if p.is_file()]
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def run_pyinstaller(cmd: list[str], log_dir: Path) -> int:
    """PyInstaller を回す。出力は log_dir（呼ぶ側が決める。work_root の下の <名前>_log\\。既定の置き場なら build\\ の下、--dist を替えたときはその下の _pyinstaller_work\\）の
    2 つのファイルへ。失敗したときだけ、終わりの 2000 字を画面に出す。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    (log_dir / "pyinstaller_stdout.txt").write_text(r.stdout, encoding="utf-8")
    (log_dir / "pyinstaller_stderr.txt").write_text(r.stderr, encoding="utf-8")
    if r.returncode != 0:
        print(r.stderr[-2000:], file=sys.stderr)
    return r.returncode


def plain_name(value: str) -> str:
    """--name は区切りを含まない 1 つの名前だけ（置き場・途中の物のパスの結合に、区切りや .. が入らないように）。"""
    if not value or value in (".", "..") or ":" in value or Path(value).name != value:
        raise argparse.ArgumentTypeError(f"区切り（\\ / :）を含まない名前だけ指定できる: {value!r}")
    return value


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="StemPlayer.exe を作る（dist\\StemPlayer\\StemPlayer.exe）")
    p.add_argument("--dist", type=Path, default=DEFAULT_DIST, help="置き場の親（既定: リポジトリの dist）。替えると、途中の物も、その下の別の場所へ置く")
    p.add_argument("--name", type=plain_name, default=DEFAULT_NAME, help="exe の名前（置き場の中のフォルダ名も同じ。区切りは含められない）")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)   # 使い方の誤りは argparse の 2（ここだけ囲みの外）
    try:   # これより後の全部（置き場の解決・動いている物の検出・束ねる一覧・PyInstaller・出来た物の確かめと集計）。失敗は EXIT_BUILD_FAILED
        dist, name = args.dist.resolve(), args.name
        out_dir = dist / name
        exe = out_dir / f"{name}.exe"
        work_root = BUILD_DIR if dist == DEFAULT_DIST.resolve() else dist / WORK_SUBDIR
        running = find_running(out_dir)
        if running:
            print(f"作らずに止まる: {out_dir} の exe から起きた物が動いている、またはパスが読めない同じ名前の物が居る（終わらせていない）:", file=sys.stderr)
            for r in running:
                print(f"  番号 {r['pid']}  {r['exe'] or '（パスが読めない。名前が同じ）'}", file=sys.stderr)
            print("StemPlayer を閉じてから、この命令を回し直してください。", file=sys.stderr)
            return EXIT_RUNNING
        t0 = time.perf_counter()
        log_dir = work_root / f"{name}_log"
        rc = run_pyinstaller(pyinstaller_command(dist, name, work_root), log_dir)
        sec = round(time.perf_counter() - t0, 1)
        if rc != 0 or not exe.is_file():
            print(f"作れなかった: PyInstaller の終了コード {rc}・exe {'あり' if exe.is_file() else '無し'}（出力は {log_dir}）", file=sys.stderr)
            return EXIT_BUILD_FAILED
        st = exe.stat()
        stats = tree_stats(out_dir)
        print(f"作った: {exe}")
        print(f"かかった秒: {sec}")
        print(f"exe: {st.st_size} バイト・更新 {time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(st.st_mtime))}")
        print(f"{out_dir}: {stats['bytes']} バイト・{stats['files']} ファイル")
        return 0
    except Exception as e:  # noqa: BLE001  どの段の失敗でも、落ちずに「作れなかった」と決めた終了コードで返す
        print(f"作れなかった: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_BUILD_FAILED


if __name__ == "__main__":
    sys.exit(main())
