"""Windowless subprocess driver for test_single_instance.py."""

import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace


OUTPUT_LOCK = threading.Lock()


def emit(*record):
    with OUTPUT_LOCK:
        sys.stdout.write(json.dumps(record) + "\n")
        sys.stdout.flush()


def gate(name):
    emit(name)
    if sys.stdin.readline().strip() != "continue":
        raise RuntimeError(f"controller disconnected at {name}")


class Event:
    def __init__(self):
        self.handlers = []
        self.fired = threading.Event()

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def __isub__(self, handler):
        self.handlers.remove(handler)
        return self

    def wait(self, timeout=None):
        return self.fired.wait(timeout)

    def is_set(self):
        return self.fired.is_set()

    def fire(self):
        self.fired.set()
        for handler in tuple(self.handlers):
            handler()


class Webview:
    def __init__(self, mode, raise_observer=None):
        self.mode = mode
        self.raise_observer = raise_observer
        self.windows = []
        self.callbacks = queue.Queue()
        self.in_dispatch = False
        self.dom = SimpleNamespace(DOMEventHandler=lambda *args, **kw: None)

    def create_window(self, title, url, **kwargs):
        emit("window", title)
        events = SimpleNamespace(**{name: Event() for name in ("shown", "loaded", "closing", "closed")})
        dom_events = SimpleNamespace(**{name: Event() for name in ("dragenter", "dragstart", "dragover", "drop")})
        webview = self

        class Window(SimpleNamespace):
            @property
            def native(self):
                emit("native_access", webview.in_dispatch)
                return SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 1))

        window = Window(events=events, dom=SimpleNamespace(document=SimpleNamespace(events=dom_events)))
        window.destroy = lambda: None
        if self.raise_observer is not None:
            window.minimized = True
            window.restore = restore
            window.show = self.raise_observer
        self.windows.append(window)
        return window

    def start(self, hook, args, **kwargs):
        window, = args
        window.events.shown.fire()
        window.events.loaded.fire()
        hook(*args)
        if self.mode in {"hold-window", "hold-start", "hold-close"}:
            emit("shown")
            while True:
                command = sys.stdin.readline().strip()
                if command == "continue":
                    break
                if command != "dispatch":
                    raise RuntimeError("controller disconnected at shown")
                self.dispatch()
        window.events.closing.fire()
        if self.mode == "hold-close":
            gate("closing")
        self.dispatch()
        window.events.closed.fire()

    def post(self, window, callback):
        assert window in self.windows
        self.callbacks.put(callback)
        emit("posted")

    def dispatch(self):
        self.in_dispatch = True
        try:
            while not self.callbacks.empty():
                self.callbacks.get_nowait()()
                emit("dispatched")
        finally:
            self.in_dispatch = False


class Server:
    base_url = "http://127.0.0.1:1/"

    def __init__(self, mode, manager, *, picker=None, selftest=None):
        self.mode = mode
        self.selftest = selftest

    def set_saver(self, *args):
        pass

    set_multi_picker = set_folder_picker = set_list_dialogs = set_saver

    def begin_close(self):
        pass

    def start(self):
        if self.selftest is not None:
            self.selftest.finalize("window_closed")
        return self.base_url

    def stop(self):
        pass


def restore():
    emit("restored")
    return 1


def foreground():
    emit("foreground")
    return 1


def observe_user32(root, *, record_grant):
    """Replace window operations only. Keep the operating system's file lock and TCP."""
    import ctypes

    grant = root / "foreground-permission"
    dll = ctypes.WinDLL

    def allow(pid):
        pid = getattr(pid, "value", pid)
        if record_grant:
            grant.write_text(str(pid), encoding="ascii")
        emit("allow_foreground", pid)
        return 1

    def show(hwnd, command):
        if getattr(command, "value", command) == 9:  # SW_RESTORE
            restore()
        return 1

    def set_foreground(hwnd=None):
        emit("permission_at_raise", grant.read_text(encoding="ascii") if grant.is_file() else None)
        return foreground()

    replacements = {
        "AllowSetForegroundWindow": allow,
        "IsWindow": lambda hwnd: 1,
        "IsIconic": lambda hwnd: 1,
        "ShowWindow": show,
        "ShowWindowAsync": show,
        "SetForegroundWindow": set_foreground,
        "BringWindowToTop": set_foreground,
    }

    class User32:
        def __getattr__(self, name):
            if name in replacements:
                return replacements[name]
            raise AttributeError(f"unexpected window operation: {name}")

    user32 = User32()
    ctypes.WinDLL = lambda name, *args, **kw: (
        user32 if str(name).casefold() in {"user32", "user32.dll"} else dll(name, *args, **kw)
    )
    ctypes.windll.user32 = user32
    return set_foreground


def run():
    mode, extension, wait, *argv = sys.argv[1:]
    # Check the isolated write root before importing the application.
    expected = Path(os.environ["SINGLE_TEST_ROOT"]).resolve()
    assert Path(os.environ["STEMPLAYER_DATA_ROOT"]).resolve() == expected
    emit("pid", os.getpid())
    raise_observer = observe_user32(expected, record_grant=extension == "observe-foreground")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import jobs, main
    from stemcore import config

    assert config.DATA_ROOT.resolve() == expected
    config.load()["app"]["single_wait_sec"] = float(wait)
    config.load()["window"]["server_stop_wait_sec"] = 8

    write = jobs.EventLog.write

    def record(log, event, **fields):
        write(log, event, **fields)
        emit("log", event, time.monotonic(), fields)
        if event == "app_error" and extension == "broken-window":
            emit("reply_after_failure", single._ask(expected / "_work" / "single.json", 1.0, 1.0))

    jobs.EventLog.write = record

    def quarantine(path):
        # Run real cleanup selection without deleting the isolated test data.
        path = Path(path)
        assert path.parent == expected / "_work" / "stems" and not path.is_symlink(), path
        destination = expected / "quarantine" / str(os.getpid()) / path.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        path.rename(destination)
        emit("cleanup", path.name)

    jobs.shutil = SimpleNamespace(rmtree=quarantine)

    def manager_factory(**kwargs):
        emit("manager")
        if mode == "hold-start":
            gate("starting")
        return jobs.JobManager.for_app(**kwargs)

    from app import single

    webview = Webview(mode, raise_observer)
    single.post_to_window = webview.post
    if extension == "broken-window":
        def broken_window(*args, **kwargs):
            raise RuntimeError("injected window failure")

        webview.create_window = broken_window
    if extension in {"observe-lock", "lock-error", "busy-then-error"}:
        open_lock = getattr(single, "open_lock", None)
        assert open_lock is not None, "app.single.open_lock(path) is required"
        bad_path = expected / "not-a-lock-file"
        bad_path.mkdir(exist_ok=True)
        saw_busy = False

        def observed_open(path):
            nonlocal saw_busy
            assert Path(path).resolve() == expected / "_work" / "single.lock", path
            actual = bad_path if extension == "lock-error" or (
                extension == "busy-then-error" and saw_busy
            ) else path
            try:
                result = open_lock(actual)
            except OSError:
                emit("lock", "error", time.monotonic())
                raise
            saw_busy |= result is None
            emit("lock", "busy" if result is None else "acquired", time.monotonic())
            return result

        single.open_lock = observed_open

    emit("booted")
    kwargs = {}
    if extension in {"raise", "broken-raise"}:
        def raise_window(window):
            assert window in webview.windows and window.events.shown.is_set()
            emit("raise_called", webview.in_dispatch)
            if extension == "broken-raise":
                raise OSError("injected foreground failure")

        kwargs["single_raise"] = raise_window

    if extension == "barrier":
        gate("ready")
    emit("run_started", time.monotonic())
    return main.run(
        argv, webview_module=webview, manager_factory=manager_factory,
        server_factory=lambda *args, **kw: Server(mode, *args, **kw),
        icon_setter=lambda window: None, appid_setter=lambda: None, **kwargs,
    )


if __name__ == "__main__":
    sys.exit(run())
