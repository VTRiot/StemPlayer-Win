"""Acceptance tests for the single instance per data folder. No real window is opened."""

import ctypes
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tomllib
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]
DRIVER = Path(__file__).with_name("single_child.py")
MARK = b"active separation must survive"
WAIT_SEC = 1.5
STUCK_WITHIN_SEC = 5   # from claiming to giving up; WAIT_SEC plus one exchange and scheduling
# Hang guards, not requirements. A busy machine stretches the interpreter start and the imports
# (0.5 s when idle, 3 s observed under load), so booting has its own allowance.
IO_SEC = 20
BOOT_SEC = 60
FILE_SEC = 600


class Child:
    def __init__(self, root, mode, extension, argv, root_spelling, deadline):
        self.deadline = deadline
        self.records = []
        self.incoming = queue.Queue()
        env = {
            **os.environ,
            "STEMPLAYER_DATA_ROOT": root_spelling or str(root),
            "SINGLE_TEST_ROOT": str(root),
            "LOCALAPPDATA": str(root / "local-app-data"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.process = subprocess.Popen(
            [sys.executable, "-B", "-u", str(DRIVER), mode, extension, str(WAIT_SEC), *map(str, argv)],
            cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    record = json.loads(line)
                except ValueError:
                    record = None
                if not isinstance(record, list) or not record:
                    record = ["diagnostic", line.rstrip()]
                self.incoming.put(record)
        finally:
            self.incoming.put(None)

    def seen(self, name, *values):
        return any(record[:1 + len(values)] == [name, *values] for record in self.records)

    def _next(self, deadline):
        try:
            record = self.incoming.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            pytest.fail(f"child {self.process.pid} stopped responding, records={self.records!r}")
        if record is not None:
            self.records.append(record)
        return record

    def expect(self, name, *values, within=IO_SEC):
        deadline = min(self.deadline, time.monotonic() + within)
        while not self.seen(name, *values):
            if self._next(deadline) is None:
                pytest.fail(f"child exited before {(name, *values)!r}, records={self.records!r}")

    def finish(self):
        deadline = min(self.deadline, time.monotonic() + IO_SEC)
        while self._next(deadline) is not None:
            pass
        return self.process.wait(timeout=max(0.05, deadline - time.monotonic()))

    def advance(self, command="continue"):
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()

    def owner_pid(self):
        self.expect("pid")
        return next(record[1] for record in self.records if record[0] == "pid")

    def kill(self):
        if self.process.poll() is not None:
            return
        # A Windows venv redirector can be the Popen PID and the interpreter its child.
        import psutil

        try:
            descendants = psutil.Process(self.process.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            descendants = []
        for process in reversed(descendants):
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass
        self.process.kill()
        _, alive = psutil.wait_procs(descendants, timeout=2)
        assert not alive, f"Python descendants still running: {alive!r}"

    def close(self):
        try:
            self.kill()
            self.process.wait(timeout=2)
        finally:
            self.process.stdin.close()
            self.reader.join(timeout=2)
            self.process.stdout.close()


@pytest.fixture(scope="module")
def file_deadline():
    return time.monotonic() + FILE_SEC


@pytest.fixture
def launch(tmp_path, file_deadline):
    if sys.platform != "win32":
        pytest.skip("requires Windows file sharing semantics")
    with ExitStack() as cleanup:
        def start(mode="normal", *, extension="default", root=tmp_path, argv=(), root_spelling=None):
            assert time.monotonic() < file_deadline, "single-instance test file exceeded its time budget"
            (root / "_work").mkdir(parents=True, exist_ok=True)
            child = Child(root, mode, extension, argv, root_spelling, file_deadline)
            cleanup.callback(child.close)
            child.expect("booted", within=BOOT_SEC)
            return child

        yield start


def marker(root, job="job1"):
    path = root / "_work" / "stems" / job / "in-progress"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(MARK)
    return path


def lock_path(root):
    return root / "_work" / "single.lock"


def endpoint_path(root):
    return root / "_work" / "single.json"


def read_endpoint(root):
    path = endpoint_path(root)
    assert path.is_file(), f"owner did not publish {path.name}"
    endpoint = json.loads(path.read_bytes())
    assert isinstance(endpoint["pid"], int) and endpoint["pid"] > 0
    assert 0 < endpoint["port"] < 65536
    assert endpoint["key"] and endpoint["reply"]
    return endpoint


def log_dir(root):
    from stemcore import config

    return root / config.load()["separate"]["logs_dir"]


def second_records(root):
    path = log_dir(root) / "single.jsonl"
    assert path.is_file(), "exiting followers must write to single.jsonl"
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def assert_gave_up_in_time(child):
    started = next(row[1] for row in child.records if row[0] == "run_started")
    stuck = next(row[2] for row in child.records if row[:2] == ["log", "single_stuck"])
    assert stuck - started < STUCK_WITHIN_SEC, child.records


def assert_did_not_start(child, active):
    assert active.read_bytes() == MARK, child.records
    for name in ("manager", "cleanup", "window"):
        assert not child.seen(name), child.records
    for event in ("app_start", "startup_clean"):
        assert not child.seen("log", event), child.records


@contextmanager
def hold_real_lock(root):
    """An independent file holder, with no application listener."""
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    path = lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = create(str(path), 0xC0000000, 0, None, 4, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        assert kernel.CloseHandle(handle)


def connect(endpoint, timeout=IO_SEC):
    return socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=timeout)


def assert_live_reply(endpoint):
    expected = endpoint["reply"].encode()
    with connect(endpoint, timeout=1) as connection:
        connection.sendall(endpoint["key"].encode())
        connection.shutdown(socket.SHUT_WR)
        reply = bytearray()
        while len(reply) < len(expected):
            chunk = connection.recv(len(expected) - len(reply))
            assert chunk, "the live listener closed without its advertised reply"
            reply.extend(chunk)
        assert reply == expected


def assert_no_reply(endpoint, payload=None, *, allow_refused=True):
    try:
        # Windows takes about two seconds to refuse a connection to a closed loopback port.
        with connect(endpoint) as connection:
            connection.settimeout(1)
            connection.sendall(payload if payload is not None else endpoint["key"].encode())
            connection.shutdown(socket.SHUT_WR)
            assert connection.recv(1) == b"", "unexpected reply"
    except ConnectionRefusedError:
        assert allow_refused, "listener stopped accepting connections"
    except ConnectionResetError:
        pass


def assert_started(child):
    assert child.seen("manager"), child.records
    assert child.seen("log", "app_start"), child.records
    assert child.seen("log", "startup_clean"), child.records
    assert child.seen("window"), child.records
    assert not child.seen("log", "app_error"), child.records


@pytest.mark.parametrize(
    "owner_mode, owner_ready, expected_exit, opens, event",
    [
        pytest.param(None, None, 0, True, "app_start", id="no-owner"),
        pytest.param("hold-window", "shown", 0, False, "single_second", id="window-shown"),
        pytest.param("hold-start", "starting", 0, False, "single_second", id="window-not-created"),
        pytest.param("hold-close", "closing", 0, True, "single_wait", id="owner-closing"),
        pytest.param("hold-close", "closing", None, False, "single_stuck", id="owner-unresponsive"),
    ],
)
def test_d2_startup_table(launch, tmp_path, owner_mode, owner_ready, expected_exit, opens, event):
    owner = None
    if owner_mode:
        extension = "raise" if owner_ready == "shown" else "default"
        owner = launch(owner_mode, extension=extension)
        owner.expect("shown" if owner_ready == "closing" else owner_ready)
        endpoint = read_endpoint(tmp_path)
        if owner_ready == "closing":
            assert_live_reply(endpoint)
            owner.advance()
            owner.expect("closing")
            assert_no_reply(endpoint)
    active = marker(tmp_path)
    # Case and separator aliases of the same Windows path must identify the same owner.
    alias = tmp_path.as_posix().upper() if owner_ready == "shown" else None
    second = launch(
        root_spelling=alias, extension="observe-lock" if owner_ready == "closing" else "default",
    )
    if event == "single_wait":
        second.expect("lock", "busy")
        assert owner.process.poll() is None
        assert active.read_bytes() == MARK
        owner.advance()

    code = second.finish()
    if not opens:
        assert_did_not_start(second, active)
    else:
        assert_started(second)
        assert not active.exists(), "a normal launch must still clean up old results"
    assert (code != 0 if expected_exit is None else code == expected_exit), second.records
    if event in {"single_second", "single_stuck"}:
        assert [record["event"] for record in second_records(tmp_path)] == [event]
    else:
        assert second.seen("log", event), second.records

    if event == "single_second":
        if owner_ready == "starting":
            assert owner.process.poll() is None
            owner.advance()
            owner.expect("shown")
            # D2 allows ordinary first display to foreground a newly created window.
            assert owner.seen("window"), owner.records
        else:
            owner.expect("posted")
            owner.advance("dispatch")
            owner.expect("raise_called", True)
        owner.advance()
        assert owner.finish() == 0, owner.records
    elif event == "single_wait":
        assert owner.finish() == 0, owner.records
    elif event == "single_stuck":
        assert owner.process.poll() is None
        started = next(record[1] for record in second.records if record[0] == "run_started")
        last_busy = max(record[2] for record in second.records if record[:2] == ["lock", "busy"])
        assert last_busy - started >= WAIT_SEC - 0.2, second.records
        assert_gave_up_in_time(second)


def test_different_data_roots(launch, tmp_path):
    owner = launch("hold-window")
    owner.expect("shown")
    active = marker(tmp_path)
    other = launch(root=tmp_path / "another-root")
    assert other.finish() == 0, other.records
    assert_started(other)
    assert active.read_bytes() == MARK
    assert owner.process.poll() is None


def test_selftest_bypasses_owner_and_cleanup(launch, tmp_path):
    owner = launch("hold-window")
    owner.expect("shown")
    active = marker(tmp_path)
    result = tmp_path / "selftest.json"
    check = launch(argv=("--selftest", active.parent, "--selftest-out", result))
    # The fake UI leaves the bench without measurements, which is an unsuccessful selftest.
    assert check.finish() == 1, check.records
    assert check.seen("log", "selftest_open"), check.records
    assert check.seen("window"), check.records
    assert result.is_file()
    assert not check.seen("log", "startup_clean"), check.records
    assert active.read_bytes() == MARK


def test_restore_after_owner_closes(launch, tmp_path):
    from stemcore import config
    from stemcore.stemset import STEM_NAMES, stem_path

    owner = launch("hold-window")
    owner.expect("shown")
    owner.advance()
    assert owner.finish() == 0, owner.records
    kept = marker(tmp_path, "job1")
    stale = marker(tmp_path, "job2")
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3 fake")
    samples = 10
    for name in STEM_NAMES:
        stem_path(kept.parent, name).write_bytes(bytes(samples * config.load()["audio"]["channels"] * 4))
    (kept.parent / "meta.json").write_text(
        json.dumps({"job": 1, "samples": samples, "source": {"path": str(song)}}), encoding="utf-8"
    )
    restored = launch(argv=("--restore", kept.parent))
    assert restored.finish() == 0, restored.records
    assert_started(restored)
    assert restored.seen("log", "restore_result"), restored.records
    assert kept.read_bytes() == MARK
    assert not stale.exists()


def test_owner_crashes(launch, tmp_path):
    owner = launch("hold-window")
    owner.expect("shown")
    stale = marker(tmp_path)
    assert lock_path(tmp_path).is_file()
    with pytest.raises(OSError) as failure:
        with hold_real_lock(tmp_path):
            pytest.fail("the owner did not exclude another open")
    assert failure.value.winerror == 32  # ERROR_SHARING_VIOLATION
    owner.kill()
    assert owner.finish() != 0, owner.records
    assert lock_path(tmp_path).is_file()
    successor = launch(extension="observe-lock")
    assert successor.finish() == 0, successor.records
    assert successor.seen("lock", "acquired"), successor.records
    assert_started(successor)
    assert not stale.exists()


def test_restore_minimized_window_after_granting_foreground_permission(launch, tmp_path):
    owner = launch("hold-window", extension="observe-foreground")
    owner.expect("shown")
    active = marker(tmp_path)
    second = launch(extension="observe-foreground")
    assert second.finish() == 0, second.records
    assert second_records(tmp_path)[0]["event"] == "single_second"
    assert second.seen("allow_foreground", owner.owner_pid()), second.records
    owner.expect("posted")
    owner.advance("dispatch")
    owner.expect("restored")
    owner.expect("permission_at_raise", str(owner.owner_pid()))
    owner.expect("foreground")
    owner.expect("log", "single_raised")
    raised = next(row for row in owner.records if row[:2] == ["log", "single_raised"])
    assert raised[3]["ok"] is True
    assert owner.records.index(raised) > owner.records.index(["foreground"])
    assert active.read_bytes() == MARK
    owner.advance()
    assert owner.finish() == 0, owner.records
    assert not owner.seen("permission_at_raise", None), owner.records
    assert owner.seen("native_access", True), owner.records
    assert not owner.seen("native_access", False), owner.records


def test_foreground_failure_keeps_owner_running(launch, tmp_path):
    owner = launch("hold-window", extension="broken-raise")
    owner.expect("shown")
    active = marker(tmp_path)
    second = launch()
    assert second.finish() == 0, second.records
    assert second_records(tmp_path)[0]["event"] == "single_second"
    owner.expect("posted")
    owner.advance("dispatch")
    owner.expect("raise_called", True)
    assert owner.process.poll() is None
    assert active.read_bytes() == MARK
    owner.advance()
    assert owner.finish() == 0, owner.records
    assert not owner.seen("log", "app_error"), owner.records


def test_initial_lock_error_starts_normally(launch, tmp_path):
    active = marker(tmp_path)
    child = launch(extension="lock-error")
    assert child.finish() == 0, child.records
    assert child.seen("lock", "error"), child.records
    assert child.seen("log", "single_unavailable"), child.records
    assert_started(child)
    assert not active.exists()


def test_busy_then_lock_error_never_starts(launch, tmp_path):
    active = marker(tmp_path)
    with hold_real_lock(tmp_path):
        child = launch(extension="busy-then-error")
        child.expect("lock", "busy")
        child.expect("lock", "error")
        assert child.finish() != 0, child.records
        assert sum(row[:2] == ["lock", "error"] for row in child.records) >= 2
        assert_did_not_start(child, active)
        assert [row["event"] for row in second_records(tmp_path)] == ["single_stuck"]
        assert_gave_up_in_time(child)


def test_owner_keeps_lock_and_closes_listener_when_publication_fails(launch, tmp_path):
    import psutil

    path = endpoint_path(tmp_path)
    path.mkdir(parents=True)
    owner = launch("hold-window")
    owner.expect("shown")
    assert owner.seen("log", "single_unavailable"), owner.records
    assert not any(entry.status == psutil.CONN_LISTEN
                   for entry in psutil.Process(owner.owner_pid()).net_connections(kind="tcp"))
    active = marker(tmp_path)
    child = launch(extension="observe-lock")
    child.expect("lock", "busy")
    assert child.finish() != 0, child.records
    assert_did_not_start(child, active)
    assert [row["event"] for row in second_records(tmp_path)] == ["single_stuck"]
    assert_gave_up_in_time(child)


@pytest.mark.parametrize("release", [True, False], ids=["released", "held"])
@pytest.mark.parametrize(
    "signal",
    ["missing", "unreadable", "bad-json", "bad-shape", "closed-port", "wrong-reply", "silent"],
)
def test_unaccepted_signal_retries_from_lock(launch, tmp_path, signal, release):
    active = marker(tmp_path)
    path = endpoint_path(tmp_path)
    with ExitStack() as stack:
        held = stack.enter_context(ExitStack())
        held.enter_context(hold_real_lock(tmp_path))
        if signal == "unreadable":
            path.mkdir()
        elif signal == "bad-json":
            path.write_bytes(b"{")
        elif signal == "bad-shape":
            path.write_text('{"port": "not a port"}', encoding="utf-8")
        elif signal in {"closed-port", "wrong-reply", "silent"}:
            stranger = stack.enter_context(socket.socket())
            stranger.settimeout(IO_SEC)
            stranger.bind(("127.0.0.1", 0))
            endpoint = dict(pid=os.getpid(), port=stranger.getsockname()[1],
                            key="stranger-request", reply="owner-reply")
            path.write_text(json.dumps(endpoint), encoding="utf-8")
            if signal != "closed-port":
                stranger.listen()

        child = launch(extension="observe-lock")
        child.expect("lock", "busy")
        if signal in {"wrong-reply", "silent"}:
            connection, _ = stranger.accept()
            stack.enter_context(connection)
            connection.settimeout(IO_SEC)
            assert connection.recv(1024)
            if signal == "wrong-reply":
                connection.sendall(b"unrelated-response")
                connection.shutdown(socket.SHUT_WR)

        # The second busy observation proves a retry after the failed exchange.
        # Keep a silent socket connected through that observation.
        deadline = min(child.deadline, time.monotonic() + IO_SEC)
        while sum(row[:2] == ["lock", "busy"] for row in child.records) < 2:
            assert child._next(deadline) is not None, child.records
        busy = [row[2] for row in child.records if row[:2] == ["lock", "busy"]]
        assert busy[1] - busy[0] < WAIT_SEC - 0.2, child.records
        assert active.read_bytes() == MARK

        if release:
            # A directory standing in for an unreadable file must no longer
            # obstruct the successor's atomic publication. Preserve it by moving it.
            if signal == "unreadable":
                path.rename(path.with_name("unreadable-endpoint"))
            held.close()
            assert child.finish() == 0, child.records
            assert child.seen("lock", "acquired"), child.records
            assert child.seen("log", "single_wait"), child.records
            assert_started(child)
            assert not active.exists()
        else:
            assert child.finish() != 0, child.records
            assert_did_not_start(child, active)
            assert [row["event"] for row in second_records(tmp_path)] == ["single_stuck"]
            assert_gave_up_in_time(child)


def test_five_simultaneous_followers_and_owner_log(launch, tmp_path):
    from stemcore import config

    owner = launch("hold-window", extension="raise")
    owner.expect("shown")
    read_endpoint(tmp_path)
    active = marker(tmp_path)
    log = log_dir(tmp_path) / config.load()["app"]["log_file"]
    before = log.read_bytes()
    assert before
    followers = [
        launch(extension="barrier", argv=("--open", tmp_path / "private-track.mp3"))
        for _ in range(5)
    ]
    for child in followers:
        child.expect("ready")
    for child in followers:
        child.advance()
    for child in followers:
        assert child.finish() == 0, child.records
        assert_did_not_start(child, active)
    assert log.read_bytes() == before
    assert not log.with_name(log.name + ".1").exists()
    records = second_records(tmp_path)
    assert [row["event"] for row in records] == ["single_second"] * 5
    assert all(row["open"] is True and row["restore"] is False for row in records)
    assert "private-track.mp3" not in json.dumps(records)
    owner.advance()
    assert owner.finish() == 0, owner.records
    assert sum(row[0] == "window" for row in owner.records) == 1


def test_bad_requests_do_not_block_a_normal_follower(launch, tmp_path):
    owner = launch("hold-window", extension="raise")
    owner.expect("shown")
    endpoint = read_endpoint(tmp_path)
    active = marker(tmp_path)
    key = endpoint["key"].encode()
    wrong_key = bytes([key[0] ^ 1]) + key[1:]
    assert_no_reply(endpoint, wrong_key, allow_refused=False)
    assert_no_reply(endpoint, key + b"x" * 65536, allow_refused=False)
    with connect(endpoint):
        child = launch(extension="barrier")
        child.expect("ready")
        # Open another idle connection after startup, while the follower is at its gate.
        with connect(endpoint):
            child.advance()
            assert child.finish() == 0, child.records
        started = next(row[1] for row in child.records if row[0] == "run_started")
        assert time.monotonic() - started < WAIT_SEC, child.records
    assert_did_not_start(child, active)
    assert [row["event"] for row in second_records(tmp_path)] == ["single_second"]


def test_posted_foreground_is_discarded_after_closing_begins(launch, tmp_path):
    owner = launch("hold-window", extension="observe-foreground")
    owner.expect("shown")
    read_endpoint(tmp_path)
    child = launch()
    assert child.finish() == 0, child.records
    assert [row["event"] for row in second_records(tmp_path)] == ["single_second"]
    owner.expect("posted")
    owner.advance()  # closing fires before the fake GUI dispatches its queue
    assert owner.finish() == 0, owner.records
    assert owner.seen("dispatched"), owner.records
    for event in ("native_access", "restored", "foreground"):
        assert not owner.seen(event), owner.records
    assert not owner.seen("log", "single_raised"), owner.records


def test_listener_binds_only_ipv4_loopback(launch, tmp_path):
    import psutil

    owner = launch("hold-window")
    owner.expect("shown")
    endpoint = read_endpoint(tmp_path)
    pid = owner.owner_pid()
    assert endpoint["pid"] == pid
    listeners = [
        (entry.family, entry.laddr.ip)
        for entry in psutil.Process(pid).net_connections(kind="tcp")
        if entry.status == psutil.CONN_LISTEN and entry.laddr.port == endpoint["port"]
    ]
    assert listeners == [(socket.AF_INET, "127.0.0.1")]


def test_config_default_wait_has_provisional_label():
    source = (REPO / "config" / "default.toml").read_text(encoding="utf-8")
    assert tomllib.loads(source)["app"].get("single_wait_sec") == 10
    line, = [line for line in source.splitlines() if line.strip().startswith("single_wait_sec")]
    assert "【仮置き】" in line


def test_failed_startup_stops_accepting_before_reporting(launch, tmp_path):
    """A press after the owner already failed must not be told that a window is there."""
    child = launch(extension="broken-window")
    child.finish()
    assert child.seen("log", "app_error"), child.records
    assert child.seen("reply_after_failure", "nobody"), child.records


def test_shared_reader_of_the_lock_does_not_count_as_an_owner(launch, tmp_path):
    """A virus scanner, an indexer, or a backup reads the file while no StemPlayer is running."""
    lock_path(tmp_path).parent.mkdir(parents=True)
    lock_path(tmp_path).write_bytes(b"")
    with open(lock_path(tmp_path), "rb"):
        child = launch(extension="observe-lock")
        assert child.finish() == 0, child.records
    assert_started(child)
    assert not child.seen("lock", "busy"), child.records


def test_connection_wait_does_not_grow_with_slow_replies(monkeypatch, tmp_path):
    from app import single

    waits = []

    def ask(path, connect_sec, reply_sec):
        waits.append((connect_sec, reply_sec))
        return single.SLOW if len(waits) < 5 else single.ACCEPTED

    monkeypatch.setattr(single.sys, "platform", "win32")
    monkeypatch.setattr(single, "open_lock", lambda path: None)
    monkeypatch.setattr(single, "_ask", ask)
    poll = 0.01
    # conftest replaces single.claim; its closure still runs the real function.
    assert single.claim(tmp_path, 5, poll, 1).status == single.SECOND
    assert [wait[0] for wait in waits] == [poll] * 5
    assert waits[-1][1] > waits[0][1]


def test_request_between_shown_handler_and_flag_is_not_lost(monkeypatch):
    """pywebview runs the shown handlers before it sets the shown flag."""
    from types import SimpleNamespace

    from app import single

    class Shown:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

        def is_set(self):
            return False

    posted = []
    monkeypatch.setattr(single, "post_to_window", lambda window, fn: posted.append(fn))
    window = SimpleNamespace(events=SimpleNamespace(shown=Shown()))
    instance = single.Instance(single.OWNER)
    instance._accepting = True
    instance.attach(window, lambda window: True, lambda event, **fields: None)
    instance._request_raise()
    assert posted == []
    for handler in window.events.shown.handlers:
        handler()
    assert len(posted) == 1   # the request that came first
    posted.pop()()
    instance._request_raise()   # the flag is still not set
    assert len(posted) == 1
