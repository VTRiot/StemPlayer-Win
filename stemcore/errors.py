"""原因の符号と文。子はこれを「失敗」の通知に載せ、親は文をそのまま見せる（計画 §3-2）。"""
from __future__ import annotations

from . import i18n

# 符号（通知の code に載る）
FFMPEG_MISSING = "ffmpeg_missing"
DECODE_FAILED = "decode_failed"
FFMPEG_LAUNCH_FAILED = "ffmpeg_launch_failed"  # ffmpeg 自体を起こせなかった（曲が読めなかったのとは別）
TOO_SHORT = "too_short"
NET_BLOCKED = "net_blocked"
NO_WEIGHTS = "no_weights"
CHECK_FAILED = "check_failed"
UNEXPECTED = "unexpected"

# 文は辞書（config/lang/<言語>.toml の [error]）にある。`errors.MSG_*` の名前は、辞書から取る読み方として残す
# （モジュールの `__getattr__`。取るたびに辞書を引く）。製品のコードは `i18n.t("error.…")` を直に呼ぶ
_MESSAGE_KEYS = {
    "MSG_FFMPEG_MISSING": "error.ffmpeg_missing",
    "MSG_DECODE_FAILED": "error.decode_failed",
    "MSG_TOO_SHORT": "error.too_short",
    "MSG_NET_BLOCKED": "error.net_blocked",
    "MSG_NO_WEIGHTS": "error.no_weights",
    "MSG_CHECK_FAILED": "error.check_failed",
    "MSG_UNEXPECTED": "error.unexpected",
}


def __getattr__(name: str) -> str:
    key = _MESSAGE_KEYS.get(name)
    if key is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return i18n.t(key)


class StemError(Exception):
    """原因の分かる文を持つ失敗。code は符号、message は人に見せる文。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
