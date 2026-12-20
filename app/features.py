"""機能を開け閉めする口（P2-2）。「この機能は、いま使えるか」を答える場所は、ここの 1 か所だけ。

- いまは全部の機能が常に「使える」（`open_all`）。鍵の照合・支払い・通信・ライセンスのファイルは作らない
- 後から、機能の名前を足す（`KNOWN`）・答え方を替える（`policy`）のは、このファイルだけで済む
- 機能を使う入口（app/exporter.py）は、動く前に必ず `FeatureGate.ask` に聞く。画面のボタンを隠すだけにしない
- 画面は `snapshot()`（状態の返事の `features`）を見て、閉じている機能に鍵の印を出す。断るのは Python の入口
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

EXPORT = "export"                   # 書き出し（MP3・WAV）
KNOWN = (EXPORT,)                   # 口が知っている機能の名前（これ以外を聞かれたら、閉じている）
REASON_LOCKED = "locked"            # 閉じている理由（方針が理由を付けなかった時の既定）
REASON_UNKNOWN = "unknown_feature"  # 知らない名前を聞かれた


@dataclass(frozen=True)
class Answer:
    """口の答え。open が偽のとき reason は決まった名前（画面と入口の返事で、そのまま使う）。"""

    open: bool
    reason: str | None = None


def open_all(name: str) -> Answer:  # noqa: ARG001
    """いまの方針: どの機能も開いている。"""
    return Answer(True, None)


class FeatureGate:
    """機能の名前 → 答え。方針（policy）は 1 つの関数で、試験や後の版が差し替える。"""

    def __init__(self, policy: Callable[[str], Answer] = open_all) -> None:
        self._policy = policy

    def ask(self, name: str) -> Answer:
        """名前の機能が使えるか。知らない名前・方針が答えられない（例外・形が違う）ときは閉じている（開ける側へは倒さない）。"""
        if name not in KNOWN:
            return Answer(False, REASON_UNKNOWN)
        try:
            ans = self._policy(name)
        except Exception:  # noqa: BLE001 - 方針の不具合は「閉じている」にする（払っていない人に開けないため）
            return Answer(False, REASON_LOCKED)
        if not isinstance(ans, Answer) or not isinstance(ans.open, bool):
            return Answer(False, REASON_LOCKED)
        if ans.open:
            return Answer(True, None)
        return Answer(False, ans.reason if isinstance(ans.reason, str) and ans.reason else REASON_LOCKED)

    def snapshot(self) -> dict:
        """状態の返事に足す形: {機能の名前: {"open": 真偽, "reason": 理由か None}}（KNOWN の全部）。"""
        out = {}
        for name in KNOWN:
            a = self.ask(name)
            out[name] = {"open": a.open, "reason": a.reason}
        return out
