"""ショートカット（StemPlayer.lnk）が起こす物。黒い窓を出さない起こし方（pythonw.exe）で StemPlayer を起こす。

黒い窓が無いと、起動の失敗（部品が読めない・窓が出ない）が目に見えない。そこで、標準出力・標準エラーと、起動のときの例外を、
記録のファイル（[separate] logs_dir の下の [icon] launch_log。既定は _work/logs/launch_stderr.txt）へ残す。
アプリの出来事（起動から。窓を作る前の `app_id_error` も含む）は、これまでどおり app_events.jsonl（同じフォルダ）に残る。
書く根は、環境変数 STEMPLAYER_DATA_ROOT（exe の入口が置く）があればその値（相対なら、ここで起こした所から絶対にして置き直す）、
無ければこのリポジトリ（開発の今のまま）。設定のモジュールが読めたかどうか・フォルダの有無では、根を選び直さない。
記録の置き場は、起こすときに 1 回だけ選ぶ: 設定が読めない・いつもの置き場が作れない／開けない／最初の 1 行が書けないときは、
次の置き場の launch_error.txt（書く根がリポジトリのとき＝環境変数が無い・空・リポジトリを指すときは、このファイルの隣＝tools\\launch_error.txt。それ以外は、書く根の直下）を試し、
使えれば、起動の印と原因を残す。
両方使えないときは、残す所が無い（pythonw.exe では何も見えない）が、起動は止めない。
選んだ後で、その置き場に書けなくなったときは、別の置き場を試さない（その後の出力は残らない）。
作業フォルダを替えられないときも、起動は止めず、原因を記録へ 1 行残す。

`python tools/launch_stemplayer.py` と `python -m app.main` は、同じ物を起こす（引数もそのまま `app.main` へ渡る）。
ただし launcher 経由では、作業フォルダが書く根（環境変数が無ければリポジトリ）へ替わるので、相対のパスの引数は書く根から解かれる（直に起こしたときは起こした所から）。
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FALLBACK_LOG = Path(__file__).resolve().with_name("launch_error.txt")  # 設定が読めない・いつもの置き場が使えないときの、次の置き場（書く根が REPO のとき＝環境変数が無い・空・REPO を指すときは、このファイルの隣。それ以外は data_root() の直下の同じ名前）
ENV_DATA_ROOT = "STEMPLAYER_DATA_ROOT"   # stemcore.config.ENV_DATA_ROOT と同じ名前（config が読めなくても根が決まるよう写す。同じ事は試験で見る）


def data_root() -> Path:
    """書く物（記録・作業フォルダ）の根。環境変数 STEMPLAYER_DATA_ROOT があればその値（相対なら、いまの作業フォルダで絶対にして環境変数へ置き直す）、
    無ければ REPO（開発の今のまま）。環境変数だけを見る（stemcore.config・設定のファイル・exe かどうかは見ない。壊れていても同じ根が決まる）。"""
    raw = os.environ.get(ENV_DATA_ROOT)
    if not raw:
        return REPO
    absolute = os.path.abspath(raw)
    os.environ[ENV_DATA_ROOT] = absolute
    return Path(absolute)


def fallback_log() -> Path:
    """次の置き場。書く根が REPO のとき（環境変数が無い・空・REPO を指す）は、launcher の隣の tools\\launch_error.txt。それ以外は、書く根の直下（束の中・launcher の隣に書かない）。"""
    root = data_root()
    return FALLBACK_LOG if root == REPO else root / FALLBACK_LOG.name


def log_candidates() -> tuple[list[Path], list[str]]:
    """記録の置き場の候補（先に試す順）と、ここまでで分かった残すべき事。
    設定が読めれば、いつもの置き場（[separate] logs_dir の下の [icon] launch_log）→ 次の置き場（launch_error.txt）。読めなければ、次の置き場だけ。"""
    fallback = fallback_log()
    try:
        from stemcore import config  # 窓の部品や音の部品より前に読める軽い部品

        cfg = config.load()
        usual = data_root() / cfg["separate"]["logs_dir"] / cfg["icon"]["launch_log"]
    except Exception as e:  # noqa: BLE001
        return [fallback], [f"設定が読めない（いつもの記録の置き場が分からない）: {type(e).__name__}: {e}"]
    return [usual, fallback], []


def open_log():  # noqa: ANN201
    """記録のファイルを開く（追記・1 行ごとに書き出す）。候補を順に試し、開けて最初の 1 行（起動の印）が書けた置き場を使う。
    使えなかった置き場と原因は、次に使えた置き場へ書く。全部使えなければ None（書けなくても起こす。記録のせいで起こせない、を作らない）。"""
    paths, notes = log_candidates()
    for path in paths:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115  終わるまで持つ
        except OSError as e:
            notes.append(f"記録の置き場が使えない: {path}: {type(e).__name__}: {e}")
            continue
        try:
            fh.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} 起動 ---\n")
            for note in notes:
                fh.write(note + "\n")
        except OSError as e:
            notes.append(f"記録の置き場に書けない: {path}: {type(e).__name__}: {e}")
            try:
                fh.close()
            except OSError:
                pass
            continue
        return fh
    return None


def note(log, text: str) -> None:  # noqa: ANN001
    """記録へ 1 行足す。書けなくても例外を出さない。"""
    if log is None:
        return
    try:
        log.write(text + "\n")
    except (OSError, ValueError):
        pass


def main() -> int:
    work = data_root()   # 最初に決める（相対の環境変数を、起こした所で絶対にする。作業フォルダを替える前）
    sys.path.insert(0, str(REPO))
    log = open_log()
    for name in ("stdout", "stderr"):   # pythonw.exe・窓だけの exe は標準出力・標準エラーが無い。記録のファイルへ、無ければ捨てる先へつなぐ
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, log if log is not None else open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115  終わるまで持つ
            except OSError:
                pass
    try:
        work.mkdir(parents=True, exist_ok=True)
        os.chdir(work)
    except OSError as e:   # 作業フォルダを替えられなくても起こす（相対の置き場が崩れうるので、原因だけ残す）
        note(log, f"作業フォルダを替えられない: {work}: {type(e).__name__}: {e}")
    try:
        from app import main as app_main

        app_main.main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001  起こせなかった原因を、消えない所へ残す
        try:
            traceback.print_exc(file=log) if log is not None else traceback.print_exc()
        except Exception:  # noqa: BLE001  残す所が無い（pythonw.exe で記録の置き場が全部使えない）。終了コードで返す
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
