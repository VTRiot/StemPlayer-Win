"""入口: `python -m stemcore.cli separate --in <曲のファイル（MP3・m4a・WAV）> --out <フォルダ> --job <番号>` と `fetch-model`（計画 §3-2）。

separate は、起動したら「用意できた」を 1 行出し、標準入力の「始めてよい」の 1 行を待つ。
待たずに始める指定は作らない。その 1 行が来る前に標準入力が閉じたら、何もせずに終了コード 3 で終わる
（ffmpeg もモデルも起こさない。親が消えたときも同じ。計画 §1-4・P7）。
重い部品（torch・demucs）は、「始めてよい」を受けた後に読み込む。
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

from . import config, errors
from .errors import StemError
from .i18n import t
from .netguard import NetGuard
from .progress import STAGE_DONE, STAGE_FAILED, STAGE_READY, Notifier

# 親との約束（通知の語と終了コード。計画 §1-4）。調整する数ではなく、作りの約束
GO_LINE = "始めてよい"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NO_GO = 3
STAGE_FETCH = "fetch-model"
NET_TARGETS_SHOWN = 3  # 失敗の通知に載せる、止めた接続先の数（記録の読みやすさだけの値）


def _last_line(text: str) -> str:
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    return lines[-1] if lines else ""


def _log_unexpected(job: int) -> Path | None:
    """予期しない失敗の詳細（例外の全文）を記録のファイルに書く。書けなければ None。"""
    try:
        d = config.DATA_ROOT / config.load()["separate"]["logs_dir"]
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"separate_job{job}.log"
        p.write_text(traceback.format_exc(), encoding="utf-8")
        return p
    except OSError:
        return None


def _cmd_separate(args, stdin, stdout) -> int:  # noqa: ANN001
    notifier = Notifier(stdout, args.job)
    notifier.emit(STAGE_READY)
    if stdin.readline().strip() != GO_LINE:
        return EXIT_NO_GO

    guard = NetGuard()
    guard.install()
    try:
        from . import separate

        separate.run(args.in_path, args.out, args.job, notifier, guard)
        notifier.emit(STAGE_DONE, net_attempts=len(guard.attempts))
        return EXIT_OK
    except StemError as e:
        code, message = e.code, e.message
    except Exception as e:  # 予期しない失敗
        log = _log_unexpected(args.job)
        message = t("error.with_detail", base=t("error.unexpected"), detail=_last_line(str(e)) or type(e).__name__)
        if log is not None:
            message = t("error.unexpected_logged", message=message, path=log)
        code = errors.UNEXPECTED
    finally:
        guard.uninstall()
    notifier.emit(STAGE_FAILED, code=code, message=message, net_attempts=len(guard.attempts),
                  net_targets=[a.target for a in guard.attempts[:NET_TARGETS_SHOWN]])
    return EXIT_FAILED


def _cmd_fetch_model(args, stdin, stdout) -> int:  # noqa: ANN001
    """重みを取りに行く唯一の命令。接続を止めない（NetGuard を入れない）。既にあれば取り直さない。"""
    notifier = Notifier(stdout, 0)
    try:
        import torch

        from . import separate

        separate.load_model()
        ckpt = Path(torch.hub.get_dir()) / "checkpoints"
        files = [{"name": p.name, "size": p.stat().st_size} for p in sorted(ckpt.glob("*")) if p.is_file()]
        notifier.emit(STAGE_FETCH, checkpoints_dir=str(ckpt), files=files)
        return EXIT_OK
    except Exception as e:
        notifier.emit(STAGE_FAILED, code=errors.UNEXPECTED,
                      message=t("error.fetch_failed", detail=_last_line(str(e)) or type(e).__name__))
        return EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m stemcore.cli")
    sub = p.add_subparsers(dest="command", required=True)
    sep = sub.add_parser("separate", help="曲（MP3・m4a・WAV）を 4 本に分ける")
    sep.add_argument("--in", dest="in_path", required=True, help="入力の曲（MP3・m4a・WAV）")
    sep.add_argument("--out", required=True, help="結果のフォルダ")
    sep.add_argument("--job", type=int, required=True, help="ジョブの番号")
    sep.set_defaults(func=_cmd_separate)
    fm = sub.add_parser("fetch-model", help="モデルの重みを取得する（外へ接続する唯一の命令）")
    fm.set_defaults(func=_cmd_fetch_model)
    return p


def main(argv: list[str], stdin, stdout) -> int:  # noqa: ANN001
    args = build_parser().parse_args(argv)
    return args.func(args, stdin, stdout)


if __name__ == "__main__":
    # 通知は本物の標準出力へだけ書く。ほかの部品の出力（print など）は標準エラーへ回す
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    real_out = sys.stdout
    sys.stdout = sys.stderr
    sys.exit(main(sys.argv[1:], sys.stdin, real_out))
