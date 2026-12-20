"""通知の 1 行（計画 §1-5）と、Demucs の進み具合の棒（tqdm）の代役。

通知は 1 行 1 件の JSON。どの通知にも、ジョブの番号（job）と、1 から 1 ずつ増える通し番号（seq）が付く。
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Callable

# 通知の段の名前（計画 §1-5 の順に出る）
STAGE_READY = "用意できた"
STAGE_PREPARE = "prepare"
STAGE_COMPUTE = "compute"
STAGE_WRITE = "write"
STAGE_DONE = "完了"
STAGE_FAILED = "失敗"


class Notifier:
    """通知を 1 行ずつ書いて、すぐ流す。通し番号は 1 から。"""

    def __init__(self, stream, job: int) -> None:  # noqa: ANN001
        self.stream = stream
        self.job = job
        self.seq = 0

    def emit(self, stage: str, **fields) -> dict:  # noqa: ANN003
        self.seq += 1
        notice = {"job": self.job, "seq": self.seq, "stage": stage, **fields}
        self.stream.write(json.dumps(notice, ensure_ascii=False) + "\n")
        self.stream.flush()
        return notice


class TqdmStandIn:
    """`demucs.apply` が使う `tqdm.tqdm(...)` の代役。同じ並びを返しつつ、1 つごとに知らせる。

    進み具合の棒の代わりに通知を出す（P4 で、代役あり・なしの結果が完全に同じと確かめた）。
    """

    def __init__(self, on_progress: Callable[[int, int], None]) -> None:
        self.on_progress = on_progress

    def tqdm(self, iterable, **kwargs):  # noqa: ANN001, ANN003
        items = list(iterable)
        total = len(items)
        self.on_progress(0, total)

        def gen():
            for i, item in enumerate(items):
                yield item
                self.on_progress(i + 1, total)

        return gen()


@contextmanager
def patched_demucs_tqdm(on_progress: Callable[[int, int], None]):
    """`demucs.apply.tqdm` を代役に差し替え、抜けるときに必ず戻す。"""
    import demucs.apply as demucs_apply

    original = demucs_apply.tqdm
    demucs_apply.tqdm = TqdmStandIn(on_progress)
    try:
        yield
    finally:
        demucs_apply.tqdm = original
