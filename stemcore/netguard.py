"""接続の試みを数えて失敗させる（計画 §3-2 の手順 1）。

install() の後、このプロセスで接続や名前の解決を試みると、数えて OSError で止める
（接続は成立しない）。段の名前（stage）ごとに数え、モデルの読み込み以外の段で試みがあれば、
その段を抜けるときに StemError にする。モデルの読み込みの段の試みは数えるだけで、
その扱い（重みが無い）は呼ぶ側が決める。

ffmpeg は別プロセスなので、このガードの外。そちらは decode.py の入力の絞りで止める。
"""
from __future__ import annotations

import socket
from contextlib import contextmanager
from dataclasses import dataclass

from . import errors
from .errors import StemError
from .i18n import t

MODEL_LOAD = "model_load"


class NetBlocked(OSError):
    """止めた接続の試み。"""


@dataclass
class Attempt:
    stage: str | None
    target: str


class NetGuard:
    def __init__(self) -> None:
        self.attempts: list[Attempt] = []
        self._stage: str | None = None
        self._orig: dict[str, object] = {}

    # --- 取り付け ---
    def install(self) -> None:
        if self._orig:
            return
        guard = self

        def connect(sock, addr, *a, **k):  # noqa: ANN001
            guard._record(str(addr))

        def connect_ex(sock, addr, *a, **k):  # noqa: ANN001
            guard._record(str(addr))

        def resolve(host, *a, **k):  # noqa: ANN001
            guard._record("dns:" + str(host))

        self._orig = {
            "connect": socket.socket.connect,
            "connect_ex": socket.socket.connect_ex,
            "getaddrinfo": socket.getaddrinfo,
            "gethostbyname": socket.gethostbyname,
            "gethostbyname_ex": socket.gethostbyname_ex,
        }
        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.getaddrinfo = resolve
        socket.gethostbyname = resolve
        socket.gethostbyname_ex = resolve

    def uninstall(self) -> None:
        if not self._orig:
            return
        socket.socket.connect = self._orig["connect"]
        socket.socket.connect_ex = self._orig["connect_ex"]
        socket.getaddrinfo = self._orig["getaddrinfo"]
        socket.gethostbyname = self._orig["gethostbyname"]
        socket.gethostbyname_ex = self._orig["gethostbyname_ex"]
        self._orig = {}

    def _record(self, target: str) -> None:
        self.attempts.append(Attempt(self._stage, target))
        raise NetBlocked(f"blocked: {target}")

    # --- 段 ---
    def attempts_in(self, stage: str) -> list[Attempt]:
        return [a for a in self.attempts if a.stage == stage]

    def attempts_outside_model_load(self) -> list[Attempt]:
        return [a for a in self.attempts if a.stage != MODEL_LOAD]

    @contextmanager
    def stage(self, name: str):
        """段の名前を付ける。モデルの読み込み以外の段で試みがあれば、抜けるときに StemError にする。"""
        prev, self._stage = self._stage, name
        start = len(self.attempts)
        try:
            yield
        except BaseException as exc:
            self._raise_if_outside(name, start, exc)
            raise
        else:
            self._raise_if_outside(name, start, None)
        finally:
            self._stage = prev

    def _raise_if_outside(self, name: str, start: int, cause: BaseException | None) -> None:
        if name == MODEL_LOAD:
            return
        hits = self.attempts[start:]
        if hits:
            raise StemError(errors.NET_BLOCKED, t("error.with_detail", base=t("error.net_blocked"), detail=hits[0].target)) from cause
