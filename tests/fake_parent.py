"""試験用の小さな親（M2-B2 の test_parent_exit_leaves_nothing）。試験が別のプロセスとして起こし、突然終わらせる。

製品の `app/jobs.py` を使う。分離（Demucs）までは走らせない。
使い方: python fake_parent.py --mode before_assign|after_go --info <JSON の出力先> --workdir <作業フォルダ> --life SEC
  before_assign: 子（本物の stemcore.cli。「用意できた」の後、「始めてよい」を待つ）を起こした所で止まる。束へは入れない
  after_go     : JobManager.start() で、束へ入れて「始めてよい」を送る。子（偽物）は本物の ffmpeg を起こして待つ
どちらも、情報（親・子・子孫・ffmpeg の pid）を --info に書いてから、--life 秒で自分で終わるまで待つ（残らないための終わり方）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
for p in (str(REPO_ROOT), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import psutil  # noqa: E402

from app.jobs import JobManager, default_spawn  # noqa: E402
from app.winjob import WinJob  # noqa: E402
from jobs_support import script_spawn  # noqa: E402


def _tree(pid: int) -> list[int]:
    try:
        return [pid] + [c.pid for c in psutil.Process(pid).children(recursive=True)]
    except psutil.NoSuchProcess:
        return [pid]


def _write_info(path: Path, info: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(info), encoding="utf-8")
    os.replace(tmp, path)  # 書きかけを試験が読まないように


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True)
    ap.add_argument("--info", required=True)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--life", type=float, required=True)
    a = ap.parse_args()
    work = Path(a.workdir)
    info: dict = {"parent": os.getpid()}
    if a.mode == "before_assign":
        child = default_spawn(work / "song.mp3", work / "out", 1)
        child.stdout.readline()  # 「用意できた」。中継と本物の Python が揃うまで待つ
        info["child"] = child.pid
        info["tree"] = _tree(child.pid)
    else:
        pidfile = work / "ffmpeg.pid"
        m = JobManager(spawn=script_spawn("ffmpeg", pidfile, a.life), job_factory=WinJob,
                       stems_root=work / "stems", validate=lambda rec: None)
        m._enter_selected(work / "song.mp3")
        if not m.start():
            info["start_failed"] = m.snapshot()
        else:
            deadline = time.monotonic() + a.life  # 残らないための終わり方（最長でも --life 秒で抜ける）
            while time.monotonic() < deadline:
                try:
                    info["ffmpeg"] = int(pidfile.read_text(encoding="utf-8"))
                    break
                except (OSError, ValueError):
                    time.sleep(0.05)
            info["child"] = m.current.child.pid
            info["tree"] = _tree(m.current.child.pid)
    _write_info(Path(a.info), info)
    time.sleep(a.life)


if __name__ == "__main__":
    main()
