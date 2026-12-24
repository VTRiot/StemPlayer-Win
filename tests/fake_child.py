"""親の側（app/jobs.py）の試験用の、偽物の子。入口と同じ約束（「用意できた」→「始めてよい」を待つ → 通知 → 終了）で動く。

使い方: python fake_child.py --job N --mode MODE [--pidfile P] [--life SEC]
  done_exit  : 始めてよい → 「完了」を出して、すぐ終了コード 0
  hold_pipe  : 始めてよい → 孫（標準出力を引き継ぐ）を起こして pid を書き → 「完了」を出して終了コード 0。
               孫は生き続けるので、子が終わっても出力の管が閉じない（H10）。孫は --life 秒で自分で終わる
  ffmpeg     : 始めてよい → 本物の ffmpeg を起こして pid を書き、ffmpeg が終わるまで待つ（M2-B2）
  ffmpeg_fail: 始めてよい → ffmpeg を起こして pid を書き、「失敗」を出して ffmpeg を残したまま終了コード 1（M2-B2）
窓は出さない。外へ接続しない。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stemcore.progress import STAGE_DONE, STAGE_FAILED, STAGE_READY, Notifier  # noqa: E402

GO_LINE = "始めてよい"
# 親はこの子を端末なしで起こすので、そのまま起こした物は自分の黒い窓を開いてしまう
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", type=int, required=True)
    ap.add_argument("--mode", required=True)
    ap.add_argument("--pidfile")
    ap.add_argument("--life", type=float, default=60.0)
    a = ap.parse_args()
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    n = Notifier(sys.stdout, a.job)
    n.emit(STAGE_READY)
    if sys.stdin.readline().strip() != GO_LINE:
        return 3
    if a.mode == "hold_pipe":
        # 孫は、この子の標準出力を引き継ぐ（stdout を指定しない）。自分で終わる時間つき
        gc = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({a.life})"],
                              stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        if a.pidfile:
            Path(a.pidfile).write_text(str(gc.pid), encoding="utf-8")
    if a.mode in ("ffmpeg", "ffmpeg_fail"):
        return _run_with_ffmpeg(a, n)
    n.emit(STAGE_DONE)
    return 0


def _run_with_ffmpeg(a, n) -> int:  # noqa: ANN001
    """本物の ffmpeg を起こした所で止まる（分離の Demucs までは走らせない）。ffmpeg の pid を pidfile に書く。
    ffmpeg は無音を実時間（-re）で出し、--life 秒で自分で終わる（残らないための終わり方。計画 P5 の探りと同じ形）。
      ffmpeg      : ffmpeg が終わるまで待つ（親が止めに来るまで「分離中」のまま）
      ffmpeg_fail : 「失敗」を出して、ffmpeg を残したまま終了コード 1 で終わる（親が束ごと止めるかを見る）"""
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", "anullsrc",
                           "-t", str(a.life), "-f", "null", "-"],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if a.pidfile:
        Path(a.pidfile).write_text(str(ff.pid), encoding="utf-8")
    if a.mode == "ffmpeg_fail":
        n.emit(STAGE_FAILED, message="偽物の子の失敗")
        return 1
    ff.wait()
    n.emit(STAGE_DONE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
