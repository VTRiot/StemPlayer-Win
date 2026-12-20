import socket

import pytest

from stemcore import config, decode, errors
from stemcore.errors import StemError
from stemcore.netguard import MODEL_LOAD, NetBlocked, NetGuard

CONNECT_TIMEOUT = config.load()["tests"]["connect_timeout_sec"]


def test_guard_blocks_outside_model_load(guard, listener, settle, cut30, monkeypatch):
    """読み取りの段で接続を試みる差し替えを入れると、「外へ接続しようとしたので、止めました」で失敗になる。"""

    def sneaky(args, timeout):
        socket.create_connection(("127.0.0.1", listener.port), timeout=CONNECT_TIMEOUT)

    monkeypatch.setattr(decode, "_run_ffmpeg", sneaky)
    with pytest.raises(StemError) as e:
        with guard.stage("decode"):
            decode.decode_mp3(cut30)
    assert e.value.code == errors.NET_BLOCKED
    assert errors.MSG_NET_BLOCKED in e.value.message
    settle()
    assert listener.count == 0  # 接続は成立していない
    assert guard.attempts_outside_model_load()


def test_guard_swallowed_attempt_still_fails(guard, listener):
    """試みを握りつぶされても、段を抜けるときに失敗にする。"""
    with pytest.raises(StemError) as e:
        with guard.stage("decode"):
            try:
                socket.create_connection(("127.0.0.1", listener.port), timeout=CONNECT_TIMEOUT)
            except OSError:
                pass
    assert e.value.code == errors.NET_BLOCKED


def test_guard_counts_but_allows_model_load_stage(guard, listener):
    """モデルの読み込みの段: 数えて止めるが、段としては失敗にしない（扱いは呼ぶ側）。"""
    with guard.stage(MODEL_LOAD):
        with pytest.raises(NetBlocked):
            socket.create_connection(("127.0.0.1", listener.port), timeout=CONNECT_TIMEOUT)
        with pytest.raises(OSError):
            socket.getaddrinfo("example.invalid", 80)
    assert len(guard.attempts_in(MODEL_LOAD)) == 2
    assert guard.attempts_outside_model_load() == []
    assert listener.count == 0


def test_guard_uninstall_restores(listener, settle):
    g = NetGuard()
    g.install()
    g.uninstall()
    socket.create_connection(("127.0.0.1", listener.port), timeout=CONNECT_TIMEOUT).close()
    settle()
    assert listener.count == 1
    assert g.attempts == []
