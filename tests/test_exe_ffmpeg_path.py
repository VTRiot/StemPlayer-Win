"""Phase 038 r2 X1–X4. Only local Python processes stand in for winget."""

import ast
import builtins
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
HKCU_KEY = "Environment"
HKLM_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
WINGET_ARGS = [
    "install", "--id", "Gyan.FFmpeg.Essentials", "-e", "--source", "winget",
    "--scope", "user", "--accept-package-agreements", "--accept-source-agreements",
    "--disable-interactivity",
]

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PATH and process semantics")


def load_entry():
    spec = importlib.util.spec_from_file_location("phase038_exe", ROOT / "tools/stemplayer_exe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def entry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATHEXT", ".EXE")
    monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "1")
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    return load_entry()


def fake_exe(directory):
    directory.mkdir(parents=True)
    (directory / "ffmpeg.exe").touch()
    return str(directory)


def ensure(entry, environ, extra_dirs):
    assert hasattr(entry, "ensure_ffmpeg_path"), "exe entry has no ensure_ffmpeg_path yet"
    return entry.ensure_ffmpeg_path(environ=environ, extra_dirs=extra_dirs)


@pytest.mark.parametrize("child", [False, True], ids=["parent", "child"])
def test_c1_data_root_then_ffmpeg_then_import(child, tmp_path, monkeypatch):
    events = []
    original_import = builtins.__import__

    def prepare(*args, **kwargs):
        assert Path(os.environ["STEMPLAYER_DATA_ROOT"]).is_absolute()
        assert os.environ["STEMPLAYER_DATA_ROOT"] == str(tmp_path.resolve())
        events.append("ffmpeg")

    def import_spy(name, *args, **kwargs):
        package = name.split(".")[0]
        if package in {"launch_stemplayer", "stemcore", "app"}:
            events.append(package)
            def main(*args):
                return 0
            return SimpleNamespace(main=main, cli=SimpleNamespace(main=main))
        return original_import(name, *args, **kwargs)

    monkeypatch.setenv("STEMPLAYER_DATA_ROOT", os.path.relpath(tmp_path, Path.cwd())
                       if tmp_path.drive == Path.cwd().drive else str(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(builtins, "__import__", import_spy)
        entry = load_entry()
        patch.setattr(entry, "ensure_ffmpeg_path", prepare, raising=False)
        patch.setattr(sys, "argv", ["StemPlayer.exe"])
        for stream in ("stdin", "stdout", "stderr"):
            patch.setattr(sys, stream, SimpleNamespace(reconfigure=lambda **kwargs: None))
        result = entry.main(["--stemcore-child", "fetch-model"] if child else [])
    assert result == 0
    assert events[0] == "ffmpeg", events
    assert ("stemcore" if child else "launch_stemplayer") in events


def test_c2_existing_path_is_preserved(entry, tmp_path):
    existing = fake_exe(tmp_path / "already on PATH")
    fallback = fake_exe(tmp_path / "fallback")
    environ = {"PATH": existing}
    assert ensure(entry, environ, [fallback]) is None
    assert environ == {"PATH": existing}


def test_c2_appends_first_matching_absolute_directory(entry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake_exe(tmp_path / "relative")
    (tmp_path / "ffmpeg.exe").touch()
    first = fake_exe(tmp_path / "first match")
    second = fake_exe(tmp_path / "second match")
    existing = str(tmp_path / "original")
    environ = {"PATH": existing}
    assert ensure(entry, environ, ["", "relative", str(tmp_path / "absent"), first, second]) == first
    assert environ["PATH"].split(os.pathsep) == [existing, first]


@pytest.mark.parametrize("has_path", [False, True])
def test_c2_c4_no_match_leaves_environment_alone(entry, tmp_path, has_path):
    environ = {"PATH": str(tmp_path / "old")} if has_path else {}
    before = environ.copy()
    assert ensure(entry, environ, [str(tmp_path / "absent")]) is None
    assert environ == before


@pytest.mark.parametrize("winner", [0, 1, 2], ids=["hkcu", "hklm", "links"])
def test_c3_default_candidate_order_and_expansion(winner, tmp_path, monkeypatch):
    local = tmp_path / "local"
    candidates = [local / "User bin", local / "Machine bin", local / "Microsoft/WinGet/Links"]
    for path in candidates[winner:]:
        fake_exe(path)
    values = {
        ("user", HKCU_KEY.casefold()): r"%LOCALAPPDATA%\User bin",
        ("machine", HKLM_KEY.casefold()): r"%LOCALAPPDATA%\Machine bin",
    }

    class RegistryKey(tuple):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def Close(self):
            pass

    def open_key(hive, key, *args, **kwargs):
        handle = RegistryKey((hive, key.casefold()))
        if handle not in values:
            raise FileNotFoundError(key)
        return handle

    def query_value(handle, name):
        if name.casefold() != "path":
            raise FileNotFoundError(name)
        return values[handle], 2

    fake_registry = SimpleNamespace(
        HKEY_CURRENT_USER="user", HKEY_LOCAL_MACHINE="machine", KEY_READ=0x20019,
        REG_SZ=1, REG_EXPAND_SZ=2, OpenKey=open_key, OpenKeyEx=open_key,
        QueryValueEx=query_value, CloseKey=lambda key: None,
        ExpandEnvironmentStrings=lambda value: value.replace("%LOCALAPPDATA%", str(local)),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_registry)
    module = load_entry()
    environ = {"LOCALAPPDATA": str(local)}
    assert ensure(module, environ, None) == str(candidates[winner])
    assert environ["PATH"] == str(candidates[winner])


def test_c4_probe_error_does_not_stop_startup(entry, tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("simulated filesystem error")

    monkeypatch.setattr(Path, "is_file", denied)
    monkeypatch.setattr(os.path, "isfile", denied)
    environ = {"PATH": str(tmp_path / "old")}
    before = environ.copy()
    assert ensure(entry, environ, [str(tmp_path / "candidate")]) is None
    assert environ == before


def test_c5_windows_registry_stays_outside_stemcore():
    for path in (ROOT / "stemcore").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            assert not {"winreg", "_winreg"} & {name.split(".")[0] for name in names}, path


@pytest.mark.parametrize("kind", ["absolute", "relative", "cwd", "quoted"])
def test_x1_only_accepts_absolute_which_result(entry, tmp_path, kind):
    folder = tmp_path if kind == "cwd" else tmp_path / "with spaces"
    if folder == tmp_path:
        (folder / "ffmpeg.exe").touch()
    else:
        fake_exe(folder)
    paths = {"absolute": str(folder), "relative": folder.name, "cwd": ".", "quoted": f'"{folder}"'}
    path = paths[kind]
    found = shutil.which("ffmpeg", path=path)
    expected = found if found and Path(found).is_absolute() else None
    assert (expected is not None) == (kind == "absolute")
    assert entry.usable_ffmpeg({"PATH": path}) == expected


@pytest.mark.parametrize("bad", ["quoted", "relative", "drive-relative", "drive", "rooted",
                                 "semicolon", "broken-link", "probe-error"])
def test_x2_rejects_bad_candidate_and_selects_next(entry, tmp_path, monkeypatch, bad):
    candidate = tmp_path / ("with;semicolon" if bad == "semicolon" else "relative")
    if bad == "broken-link":
        candidate.mkdir()
        try:
            (candidate / "ffmpeg.exe").symlink_to(tmp_path / "missing.exe")
        except OSError as error:
            pytest.skip(f"Cannot create Windows symlink: {error}")
    else:
        fake_exe(candidate)
    if bad == "probe-error":
        original = os.stat

        def stat(path, *args, **kwargs):
            if os.fspath(path) == str(candidate / "ffmpeg.exe"):
                raise RuntimeError("simulated failure probing one candidate")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(os, "stat", stat)
    bad_paths = {
        "quoted": f'"{candidate}"', "relative": candidate.name, "drive-relative": "C:bin",
        "drive": "C:", "rooted": r"\bin",
    }
    good = fake_exe(tmp_path / "valid bin")
    original_path = str(tmp_path / "old bin")
    environ = {"PATH": original_path}
    assert ensure(entry, environ, [bad_paths.get(bad, str(candidate)), good]) == good
    assert environ["PATH"] == os.pathsep.join([original_path, good])
    found = shutil.which("ffmpeg", path=environ["PATH"])
    assert found is not None
    assert Path(found) == Path(good) / "ffmpeg.exe"


# 混んだ機械では、Python の起動だけで数秒かかる。終わるはずの偽の winget は、固まった時だけ打ち切る長さで待つ。
FINISH_TIMEOUT_SEC = 120
# 終わらない偽の winget は、子と孫が起きるまでの余裕を置いて打ち切る。自分で終わるのは、その後の十分に先。
HANG_TIMEOUT_SEC = 10
SELF_EXIT_SEC = 60
HANG_LIMIT_SEC = SELF_EXIT_SEC - HANG_TIMEOUT_SEC
# 束の中の数は、プロセスが消え切る少し前に 0 になる（実測で 0.1 秒以内）。自分で終わる時刻に届かない長さだけ、消えるのを待つ。
GONE_WAIT_SEC = HANG_TIMEOUT_SEC / 2

FAKE_WINGET = r"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

script = Path(__file__)
config = json.loads(script.with_suffix(".json").read_text(encoding="utf-8"))
root = Path(config["root"])
pids = root / "pids"
if sys.argv[1:] in (["child"], ["grandchild"]):
    if sys.argv[1] == "child":
        subprocess.Popen([sys.executable, str(script), "grandchild"],
                         creationflags=subprocess.CREATE_NO_WINDOW)
    with pids.open("a", encoding="ascii") as stream:
        stream.write(str(os.getpid()) + "\n")
    time.sleep(config["self_exit"])
    sys.exit(0)

(root / "argv.json").write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print("fake stdout", flush=True)
print("fake stderr", file=sys.stderr, flush=True)
assert not ctypes.windll.kernel32.GetConsoleWindow(), "winget inherited a console"
stdin = []
reader = threading.Thread(target=lambda: stdin.append(sys.stdin.read()), daemon=True)
reader.start()
reader.join(1)
assert stdin == [""], "winget stdin did not reach EOF"
mode = config["mode"]
if mode.startswith("timeout"):
    if mode == "timeout-installed":
        (Path(config["bin"]) / "ffmpeg.exe").touch()
    with pids.open("a", encoding="ascii") as stream:
        stream.write(str(os.getpid()) + "\n")
    subprocess.Popen([sys.executable, str(script), "child"],
                     creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(config["self_exit"])
if mode in ("success", "nonzero-installed"):
    (Path(config["bin"]) / "ffmpeg.exe").touch()
sys.exit(17 if mode in ("nonzero-installed", "nonzero-missing") else 0)
"""


def assert_processes_stopped(pids):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    alive = []
    deadline = time.monotonic() + GONE_WAIT_SEC
    for pid in pids:
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            assert ctypes.get_last_error() == 87, f"Cannot inspect PID {pid}"
            continue
        try:
            remaining = max(0, deadline - time.monotonic())
            state = kernel.WaitForSingleObject(handle, int(remaining * 1000))
            assert state in (0, 258), f"Cannot inspect PID {pid}: wait returned {state}"
            if state == 258:
                alive.append(pid)
        finally:
            kernel.CloseHandle(handle)
    assert not alive, f"winget process tree still running: {alive} (fake processes self-exit after {SELF_EXIT_SEC} s)"


@pytest.mark.parametrize(("mode", "exit_code", "expected"), [
    ("success", 0, 0), ("nonzero-installed", 17, 0), ("zero-missing", 0, 5),
    ("nonzero-missing", 17, 5), ("timeout", None, 4), ("timeout-installed", None, 0),
    ("missing", None, 3),
    ("unlaunchable", None, 3), ("already-installed", None, 0),
])
def test_x3_setup_with_fake_winget(entry, tmp_path, monkeypatch, mode, exit_code, expected):
    root = tmp_path / "root 日本語 & %PATH% ^ (data)"
    root.mkdir()
    script = tmp_path / "winget 日本語 & %PATH% ^ (fake).py"
    script.write_text(FAKE_WINGET, encoding="utf-8")
    bin_dir = tmp_path / "candidate bin"
    bin_dir.mkdir()
    script.with_suffix(".json").write_text(
        json.dumps({"root": str(root), "bin": str(bin_dir), "mode": mode,
                    "self_exit": SELF_EXIT_SEC}), encoding="utf-8"
    )
    log = root / "fetch_ffmpeg.log"
    log.write_text("old log marker", encoding="utf-8")
    environ = {"PATH": str(tmp_path / "empty path"), "LOCALAPPDATA": str(tmp_path)}
    monkeypatch.setenv("PATH", environ["PATH"])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    winget = [sys.executable, str(script)]
    if mode == "missing":
        original_which = shutil.which

        def which(command, *args, **kwargs):
            if Path(command).name.casefold() in {"winget", "winget.exe"}:
                return None
            return original_which(command, *args, **kwargs)

        monkeypatch.setattr(shutil, "which", which)
        winget = None
    elif mode == "unlaunchable":
        invalid = tmp_path / "invalid.exe"
        invalid.write_text("not a Windows executable", encoding="ascii")
        winget = [str(invalid)]
    elif mode == "already-installed":
        (bin_dir / "ffmpeg.exe").touch()

    started = time.monotonic()
    hangs = mode.startswith("timeout")
    result = entry.setup_ffmpeg(root, environ=environ, extra_dirs=[str(bin_dir)],
                                winget=winget,
                                timeout=HANG_TIMEOUT_SEC if hangs else FINISH_TIMEOUT_SEC)
    elapsed = time.monotonic() - started
    if hangs:
        pids = [int(pid) for pid in (root / "pids").read_text(encoding="ascii").splitlines()]
        assert len(set(pids)) == 3, "fake winget did not start both child and grandchild"
        assert_processes_stopped(pids)
        assert elapsed < HANG_LIMIT_SEC, "setup waited for the fake process tree's natural exit"
    assert result == expected
    argv = root / "argv.json"
    if mode in {"missing", "unlaunchable", "already-installed"}:
        assert not argv.exists()
    else:
        assert json.loads(argv.read_text(encoding="utf-8")) == WINGET_ARGS
    found = shutil.which("ffmpeg", path=environ["PATH"])
    assert (Path(found) if found is not None else None) == (
        bin_dir / "ffmpeg.exe" if expected == 0 else None
    )
    if mode != "already-installed":
        contents = log.read_text(encoding="utf-8-sig")
        assert "old log marker" not in contents
        if argv.exists():
            for fragment in (str(script), *WINGET_ARGS, "fake stdout", "fake stderr"):
                assert fragment in contents
            assert "AssertionError" not in contents, contents
        if hangs:
            assert re.search(r"timed?\s*out|timeout|時間切れ", contents, re.I), contents
        if exit_code is not None:
            assert re.search(rf"(?:exit(?:[ _-]*code)?|returncode|終了コード)\s*[:=]?\s*{exit_code}\b",
                             contents, re.I), contents
        outcomes = {
            0: r"success|usable|found|成功|使え|見つか",
            3: r"missing|not found|launch|start|unavailable|無い|起こせ|起動",
            4: r"timed?\s*out|timeout|時間切れ",
            5: r"not found|missing|unusable|見つから|使えな",
        }
        assert re.search(outcomes[expected], contents, re.I), contents


@pytest.mark.parametrize(("flag", "available", "expected"), [
    ("--check-ffmpeg", True, 0), ("--check-ffmpeg", False, 1),
    ("--setup-ffmpeg", False, 0), ("--setup-ffmpeg", False, 3),
    ("--setup-ffmpeg", False, 4), ("--setup-ffmpeg", False, 5),
])
def test_x4_dispatch_without_app_imports(tmp_path, monkeypatch, flag, available, expected):
    root = tmp_path / "data"
    root.mkdir()
    bin_dir = tmp_path / "candidate"
    if available:
        fake_exe(bin_dir)
    environ = {"STEMPLAYER_DATA_ROOT": str(root), "PATH": str(tmp_path / "empty")}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", environ["PATH"])
    monkeypatch.setenv("PATHEXT", ".EXE")
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    original_import = builtins.__import__
    calls = []
    forbidden_imports = []

    def guarded_import(name, *args, **kwargs):
        if name.split(".")[0] in {"stemcore", "app", "launcher", "launch_stemplayer"}:
            forbidden_imports.append(name)
            pytest.fail(f"maintenance entry imported {name}")
        return original_import(name, *args, **kwargs)

    def setup(root_arg, *args, **kwargs):
        assert Path(root_arg) == root
        calls.append("setup")
        return expected

    def forbidden_process(*args, **kwargs):
        pytest.fail("maintenance dispatch started a process")

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(subprocess, "Popen", forbidden_process)
    module = load_entry()
    monkeypatch.setattr(module, "setup_ffmpeg", setup, raising=False)
    ensure_path = module.ensure_ffmpeg_path

    def prepare(environ=None):
        calls.append("ensure")
        return ensure_path(environ=environ, extra_dirs=[str(bin_dir)])

    monkeypatch.setattr(module, "ensure_ffmpeg_path", prepare)
    result = module.main([flag], environ=environ)
    assert not forbidden_imports
    assert result == expected
    assert calls == (["setup"] if flag == "--setup-ffmpeg" else ["ensure"])
    assert not list(root.iterdir())


HOLDER = r"""
import subprocess, sys, time
sys.path.insert(0, sys.argv[1])
import proctree
assert proctree.hold_tree(), "could not enter a kill-on-close job"
CREATE_SUSPENDED = 0x4
kids = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                         creationflags=subprocess.CREATE_NO_WINDOW | extra) for extra in (0, CREATE_SUSPENDED)]
print(*[k.pid for k in kids], flush=True)
time.sleep(30)
"""


def test_x3_forced_exit_of_the_setup_process_leaves_nothing(tmp_path):
    """レビュー 2/3 の H1: 導入役が途中で強制終了されても、起こした物（止めたまま起こした直後の物を含む）を残さない。"""
    script = tmp_path / "holder.py"
    script.write_text(HOLDER, encoding="utf-8")
    holder = subprocess.Popen([sys.executable, str(script), str(ROOT / "tools")], stdout=subprocess.PIPE, text=True,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    pids = [int(pid) for pid in holder.stdout.readline().split()]
    assert len(pids) == 2
    holder.kill()
    holder.wait(10)
    deadline = time.monotonic() + 10
    while True:
        try:
            assert_processes_stopped(pids)
            return
        except AssertionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


@pytest.mark.parametrize("held", [None, 1], ids=["job-refused", "held"])
def test_x3_entry_holds_the_tree_before_setup(tmp_path, monkeypatch, held):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import proctree

    order = []
    monkeypatch.setattr(proctree, "hold_tree", lambda: order.append("hold") or held)
    monkeypatch.setattr(proctree, "reset_dll_dir", lambda: None)
    module = load_entry()
    monkeypatch.setattr(module, "setup_ffmpeg", lambda *a, **k: order.append(("setup", k["suspend"])) or 0)
    assert module.main(["--setup-ffmpeg"], environ={"STEMPLAYER_DATA_ROOT": str(tmp_path)}) == 0
    assert order == ["hold", ("setup", held is not None)]   # 束に入れないときは、止めたまま起こさない


@pytest.mark.parametrize("suspend", [True, False])
def test_x3_run_tree_both_ways(tmp_path, monkeypatch, suspend):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import proctree

    flags = []
    original = subprocess.Popen

    def spy(*args, **kwargs):
        flags.append(bool(kwargs["creationflags"] & proctree.CREATE_SUSPENDED))
        return original(*args, **kwargs)

    monkeypatch.setattr(proctree.subprocess, "Popen", spy)
    with open(tmp_path / "out", "wb") as out:
        assert proctree.run_tree([sys.executable, "-c", "print('ran'); raise SystemExit(7)"], out, 20, suspend) == 7
    assert (tmp_path / "out").read_bytes().strip() == b"ran"
    assert flags == [suspend]
