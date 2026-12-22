"""exe を作る 1 つの命令（tools/build_exe.py）の試験（010-B2。条件 2）。

見る物: 置き場の下の exe から起きたプロセス（試験が起こした偽物）が動いている間に命令を回すと、終わらせず・番号とパスと「閉じてから」の文を出し・
0 でない終了コード EXIT_RUNNING で止まり・置き場のファイル（一覧と指紋）が変わらない事（同じ関数の呼び出しと、別のプロセスで回した終了コードの両方）／
見分けが「置き場の下の実行ファイルのパス」か「パスが読めない同じ名前」だけな事（置き場の外・名前の前半が同じ別のフォルダは見ない）／PyInstaller の指定に、
落とすと重みの読み込みが落ちる指定（numpy.core）・窓だけの指定・実在する .ico が入っている事／動いている物が無ければ PyInstaller を回しに行く事。
見ていない物: 実際に PyInstaller を回して exe ができる事（本物の exe は、作って確かめる）・使う人が使っている本物の StemPlayer・
build_exe.py を直に起こす入口（`if __name__` の 1 行。別のプロセスの試験は、PyInstaller を回す関数を模型に替えた台本で main を呼ぶ）。
試験は、一時の場所の偽物だけを起こし、終わりにその偽物だけを止めに行く（止めるのを試みるだけ。止まった事は確かめない）。どの試験も PyInstaller を回さない（回す関数を模型に替えてある。別のプロセスでも）。
束ねる読み物は、写しを作らず、元のファイルから直に渡す（その一覧と、作る命令に消す呼び出しが無い事を見る試験がある）。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import build_exe  # noqa: E402

PING = shutil.which("ping")   # 外へ出ない・単体で動く小さい実行ファイル（偽の「動いている StemPlayer」に使う。127.0.0.1 へ送るだけ）
FAKE_ALIVE_COUNT = "600"      # 偽物が生きている回数（1 秒 1 回。試験の終わりに止めるので、長くて困らない）
needs_ping = pytest.mark.skipif(PING is None, reason="偽の実行ファイルに使う ping が無い")


class FakeRunning:
    """tmp の下の dist\\<name>\\<name>.exe へ小さい実行ファイルを写して起こした、偽の「動いている StemPlayer」。"""

    def __init__(self, dist: Path, name: str = "StemPlayer") -> None:
        self.folder = dist / name
        (self.folder / "_internal").mkdir(parents=True)
        (self.folder / "_internal" / "data.txt").write_text("束の中の物", encoding="utf-8")
        self.exe = self.folder / f"{name}.exe"
        shutil.copy(PING, self.exe)
        self.proc = subprocess.Popen([str(self.exe), "-n", FAKE_ALIVE_COUNT, "127.0.0.1"], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def stop(self) -> None:
        """止めるのは、この試験が起こした物だけ。"""
        self.proc.kill()
        self.proc.wait(timeout=30)

    def snapshot(self) -> dict[str, str]:
        """置き場の中の、相対パス → 内容の指紋（exe 本体を含む）。"""
        return {p.relative_to(self.folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(self.folder.rglob("*")) if p.is_file()}

    def alive(self) -> bool:
        return self.proc.poll() is None


@pytest.fixture()
def make_fake():
    """偽物を起こす関数を返す。途中で失敗しても、起こした偽物を全部止めに行く（止めるのは、この関数で起こした物だけ。1 つの停止が失敗しても残りは試みる。
    止まった事の確かめまではしない）。"""
    made: list[FakeRunning] = []

    def make(dist: Path, name: str = "StemPlayer") -> FakeRunning:
        f = FakeRunning(dist, name)
        made.append(f)
        return f

    try:
        yield make
    finally:
        for f in made:
            try:
                f.stop()
            except Exception:  # noqa: BLE001  1 つ止められなくても、残りを止める
                pass


@pytest.fixture()
def fake(tmp_path, make_fake):
    return make_fake(tmp_path / "dist")


# 別のプロセスで回す台本: PyInstaller を回す関数を模型に替えてから main を呼ぶ（回ったら印のファイルを作る）。本物の PyInstaller は起きない
DRIVER = '''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import build_exe
marker = Path(sys.argv[2])
build_exe.run_pyinstaller = lambda cmd, log_dir: marker.write_text("called", encoding="utf-8") or 0
sys.exit(build_exe.main(sys.argv[3:]))
'''


@needs_ping
def test_build_stops_without_killing_when_the_exe_is_running(fake, monkeypatch, capsys):
    """見る物: 動いている偽物が居ると、PyInstaller を回さず、終了コード EXIT_RUNNING・番号とパスと「閉じてから」の文・偽物は生きたまま・置き場の指紋は同じ。"""
    called: list = []
    monkeypatch.setattr(build_exe, "run_pyinstaller", lambda cmd, log_dir: called.append(cmd) or 0)
    before = fake.snapshot()
    rc = build_exe.main(["--dist", str(fake.folder.parent), "--name", "StemPlayer"])
    err = capsys.readouterr().err
    assert rc == build_exe.EXIT_RUNNING != 0
    assert called == [], "動いている物が居るのに、PyInstaller を回しに行った"
    assert fake.alive(), "動いている物を終わらせた"
    assert fake.snapshot() == before and fake.exe.is_file()
    assert str(fake.proc.pid) in err and str(fake.exe) in err and "閉じてから" in err, err


@needs_ping
def test_build_exit_code_in_a_separate_process(fake, tmp_path):
    """見る物: 別のプロセス（PyInstaller を回す関数を模型に替えた台本で main を呼ぶ）で回した命令の終了コードが EXIT_RUNNING で、
    画面（標準エラー）に番号とパスが出る・模型が呼ばれていない（印のファイルが無い）・偽物は生きたまま・exe 本体を含む置き場の指紋は同じ。
    見ていない物: build_exe.py を直に起こす入口（`if __name__` の 1 行）。どの形でも本物の PyInstaller は起きない。"""
    assert [r["pid"] for r in build_exe.find_running(fake.folder)] == [fake.proc.pid]
    before = fake.snapshot()
    driver, marker = tmp_path / "driver.py", tmp_path / "pyinstaller_was_called.txt"
    driver.write_text(DRIVER, encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}   # パイプへの標準エラーを utf-8 で読むため（画面では既定の文字コード）
    r = subprocess.run([sys.executable, str(driver), str(TOOLS), str(marker), "--dist", str(fake.folder.parent), "--name", "StemPlayer"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120, env=env)
    assert r.returncode == build_exe.EXIT_RUNNING, (r.returncode, r.stdout, r.stderr[-500:])
    assert not marker.exists(), "動いている物が居るのに、PyInstaller を回しに行った"
    assert str(fake.proc.pid) in r.stderr and str(fake.exe) in r.stderr
    assert fake.alive() and fake.snapshot() == before


@needs_ping
def test_find_running_looks_only_at_the_exe_path_under_the_folder(tmp_path, make_fake):
    """見る物: パスが読める本物のプロセスのうち、置き場の外の exe・名前の前半が同じ別のフォルダ（StemPlayerOther）の exe は、動いていても見つけない。
    置き場の下は見つける。見ていない物: 子プロセス・パスが読めない物（偽の psutil の試験が見る）。"""
    mine = make_fake(tmp_path / "dist", "StemPlayer")
    make_fake(tmp_path / "dist", "StemPlayerOther")
    make_fake(tmp_path / "elsewhere", "StemPlayer")
    assert [r["pid"] for r in build_exe.find_running(mine.folder)] == [mine.proc.pid]
    assert build_exe.find_running(tmp_path / "nothing_here") == []


def test_build_runs_pyinstaller_when_nothing_is_running(tmp_path, monkeypatch):
    """見る物: 動いている物が無いとき、PyInstaller の命令を（置き場・名前を渡した形で）回しに行く。実際には回さない（模型）。
    exe が出来なかった（模型は何も作らない）ので、0 でない終了コードで返る。"""
    seen: list = []
    monkeypatch.setattr(build_exe, "run_pyinstaller", lambda cmd, log_dir: seen.append((cmd, log_dir)) or 0)
    rc = build_exe.main(["--dist", str(tmp_path / "d"), "--name", "Nm"])
    assert rc != 0 and len(seen) == 1
    cmd = seen[0][0]
    assert cmd[cmd.index("--distpath") + 1] == str((tmp_path / "d").resolve()) and cmd[cmd.index("--name") + 1] == "Nm"


def test_pyinstaller_command_keeps_the_specs_that_matter(tmp_path):
    """見る物: 命令に、numpy.core を束ねる指定（落とすと重みの読み込みが落ちる）・窓だけの exe・実在する .ico の指定・入口・
    作業と spec が build\\ の下（リポジトリに入れない）が入っている。見ていない物: 指定が最小かどうか（段 A から未確認）・
    .ico が設定の [icon] ico と同じ物かどうか・束ねる元の一覧（別の試験）。"""
    cmd = build_exe.pyinstaller_command(tmp_path, "StemPlayer")
    assert ["--collect-submodules", "numpy.core"] in [cmd[i:i + 2] for i in range(len(cmd) - 1)]
    assert "--noconsole" in cmd and "--noconfirm" in cmd
    ico = Path(cmd[cmd.index("--icon") + 1])
    assert ico.is_file() and ico.suffix == ".ico"
    assert Path(cmd[-1]) == TOOLS / "stemplayer_exe.py" and Path(cmd[-1]).is_file()
    for flag in ("--workpath", "--specpath"):
        assert Path(cmd[cmd.index(flag) + 1]).is_relative_to(REPO / "build")
    assert cmd[cmd.index("--distpath") + 1] == str(tmp_path)


def test_bundle_sources_are_real_repo_files_without_backup_or_cache_names(tmp_path):
    """見る物（C2 [1]）: (1) 束ねる一覧（bundle_data_files）が、偽の小さい木で、製品が使う種類だけを拾い（名前に .bak を含む物・開発の控えの形・__pycache__ を除く）、拾った物を元のファイルのまま
    （置き先は元の相対のフォルダ）並べる・除いたファイルが、呼んだ後も在る（中身・木へのファイルの追加は比べていない）。
    束ねるフォルダが 1 つでも無い・空のときは、一覧を作らずに落ちる（作る命令は、それを「作れなかった」にする）。(2) 本物のリポジトリで作った PyInstaller の命令の --add-data が、全部、リポジトリの
    実在のファイルを指し・名前に .bak を含まず・重ならず・置き先が元の相対のフォルダと同じ（git の追跡ファイルとの照合は、次の試験が見る）。
    (3) 作る命令（build_exe.py）の字の中に、消す呼び出し（rmtree・unlink・remove( ）が無い。
    見ていない物: PyInstaller が実際に束ねた結果（作った後に一覧で比べる）・本物の木の控えを消さない事そのもの（字の中に消す呼び出しが無い事で見る）。"""
    repo = tmp_path / "repo"
    keep = ["config/default.toml", "config/lang/ja.toml", "app/web/index.html", "app/web/mixer.js", "app/web/style.css", "app/web/icon-play.svg",
            "app/web/splash.png", "app/web/SignalsmithStretch.js", "app/web/SignalsmithStretch.LICENSE.txt", "app/assets/StemPlayer.ico"]
    skip = ["config/default.toml.bak.m7", "app/web/index.html.bak", "app/web/x.bak.png", "app/web/__pycache__/x.js",
            "app/web/mixer.js.mutbase.p24a2b", "app/web/ui.js.pre_mut_p24b2", "app/web/mixer.js.p23f2.good", "app/web/mixer.js.p24a1_final"]
    for rel in (*keep, *skip):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(rel, encoding="utf-8")
    fake = build_exe.bundle_data_files(repo)
    assert sorted(p.relative_to(repo).as_posix() for p, _ in fake) == sorted(keep)
    assert all(dest == p.parent.relative_to(repo).as_posix() for p, dest in fake)
    assert all((repo / rel).is_file() for rel in skip)
    with pytest.raises(FileNotFoundError):   # 束ねるフォルダが無い木（3 回目の [2]。空の一覧として通さない）
        build_exe.bundle_data_files(tmp_path / "no_such_repo")

    cmd = build_exe.pyinstaller_command(tmp_path / "dist", "N", tmp_path / "work")
    pairs = [cmd[i + 1].rsplit(build_exe.SEP, 1) for i, a in enumerate(cmd) if a == "--add-data"]
    srcs = [Path(s) for s, _ in pairs]
    assert srcs and all(s.is_file() and s.is_relative_to(REPO) and ".bak" not in s.name for s in srcs), srcs
    assert len(set(srcs)) == len(srcs), "同じ元のファイルを 2 回渡している"
    assert all(dest == s.parent.relative_to(REPO).as_posix() for s, (_, dest) in zip(srcs, pairs))
    text = (TOOLS / "build_exe.py").read_text(encoding="utf-8")
    assert not [w for w in ("rmtree", "unlink", "remove(") if w in text]


def test_bundle_list_is_the_tracked_files_of_the_bundled_folders():
    """見る物: 本物の木の束ねる一覧が、束ねるフォルダの git の追跡ファイル（git ls-files）と同じ（開発の残り物が混ざる・製品の読み物に新しい種類を
    足して束ねる種類に入れ忘れる、のどちらでも落ちる。新しい読み物は git に足すまで落ちる）。git が使えない所では飛ばす。"""
    try:
        r = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--", *build_exe.BUNDLED_DIRS], capture_output=True, timeout=60)
    except OSError as e:
        pytest.skip(f"git を起こせない: {e}")
    if r.returncode != 0:
        pytest.skip("git の追跡ファイルを読めない（git のリポジトリでない等）")
    tracked = {REPO / name.decode("utf-8") for name in r.stdout.split(b"\0") if name}
    assert {src for src, _ in build_exe.bundle_data_files()} == tracked


# ---------------------------------------------------------------------- 010-C1a: 条件 19（パスが読めない物・終了コード・--name・--dist）
class _FakeProc:
    """psutil.process_iter が返す物の模型（info の辞書だけ持つ。本物のプロセスは起こさない）。"""

    def __init__(self, pid: int, name: str | None, exe: str | None) -> None:
        self.info = {"pid": pid, "name": name, "exe": exe}


def _only(monkeypatch, procs: list) -> None:  # noqa: ANN001
    monkeypatch.setattr(build_exe.psutil, "process_iter", lambda attrs=None: iter(procs))


def test_find_running_stops_for_an_unreadable_path_with_the_same_name_only(tmp_path, monkeypatch):
    """見る物（条件 19）: 実行ファイルのパスが読めない（None）プロセスのうち、名前が置き場の exe と同じ物は「居る」（exe は None で返る）。
    名前が違う物・名前が読めない物・パスが読めて置き場の外の物・自分は居ない扱い。パスは `\\\\?\\` の頭付きでも同じ場所なら居る。
    見ていない物: 本物のプロセスの権限の取り方（psutil の模型）・名前もパスも読めない物（見分けられない）。"""
    folder = tmp_path / "dist" / "StemPlayer"
    inside = str(folder / "StemPlayer.exe")
    me = os.getpid()
    _only(monkeypatch, [
        _FakeProc(101, "StemPlayer.exe", None),                      # パスが読めない・同じ名前 → 居る
        _FakeProc(102, "stemplayer.EXE", None),                      # 大文字小文字は問わない → 居る
        _FakeProc(103, "other.exe", None),                           # 名前が違う → 居ない
        _FakeProc(104, None, None),                                  # 名前も読めない → 見分けられない（居ない扱い）
        _FakeProc(105, "StemPlayer.exe", str(tmp_path / "elsewhere" / "StemPlayer.exe")),   # パスが読めて、外 → 居ない
        _FakeProc(106, "StemPlayer.exe", "\\\\?\\" + inside),        # 長いパスの表記 → 居る
        _FakeProc(107, "StemPlayer.exe", inside.upper()),            # 大文字小文字違い → 居る
        _FakeProc(me, "StemPlayer.exe", None),                       # 自分 → 居ない
    ])
    got = {r["pid"]: r["exe"] for r in build_exe.find_running(folder)}
    assert got == {101: None, 102: None, 106: "\\\\?\\" + inside, 107: inside.upper()}


def test_build_stops_for_an_unreadable_same_name_process(tmp_path, monkeypatch, capsys):
    """見る物（条件 19）: パスが読めない同じ名前のプロセスが居ると、PyInstaller を回さず（模型で回数を見る）、終了コード EXIT_RUNNING・番号を出す・
    置き場（作らせない）は何も増えない。"""
    called: list = []
    monkeypatch.setattr(build_exe, "run_pyinstaller", lambda cmd, log_dir: called.append(cmd) or 0)
    _only(monkeypatch, [_FakeProc(4242, "Nm.exe", None)])
    assert build_exe.main(["--dist", str(tmp_path / "d"), "--name", "Nm"]) == build_exe.EXIT_RUNNING
    err = capsys.readouterr().err
    assert called == [] and "4242" in err and "閉じてから" in err and not (tmp_path / "d").exists()


def test_exit_codes_tell_running_from_failed(tmp_path, monkeypatch):
    """見る物（条件 19・[10]・C2 [4]・[7]）: 終了コードの数字そのもの（動いている物が居た＝3・作れなかった＝4）と、定数が同じ。
    作れなかった（PyInstaller が 3 を返す・成功だが exe が無い・PyInstaller を起こせない／出力が書けない OSError・OSError でない例外）は、
    どれも EXIT_BUILD_FAILED（4）で、EXIT_RUNNING と違う（PyInstaller 自身が 3 を返しても混ざらない）。exe が出来た成功は 0。
    見ていない物: 本物の PyInstaller（回さない）・「動いている物が居た」を返す道（別の試験）。"""
    assert (build_exe.EXIT_RUNNING, build_exe.EXIT_BUILD_FAILED) == (3, 4)   # 台本と README が書いた数字（定数だけが別の値に替わっても気付く）
    assert build_exe.EXIT_RUNNING != build_exe.EXIT_BUILD_FAILED and 0 not in (build_exe.EXIT_RUNNING, build_exe.EXIT_BUILD_FAILED)
    _only(monkeypatch, [])
    argv = ["--dist", str(tmp_path / "d"), "--name", "Nm"]
    exe = tmp_path / "d" / "Nm" / "Nm.exe"

    def make_exe(cmd, log_dir):  # noqa: ANN001, ANN202
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"x")
        return 0

    def cannot_write(cmd, log_dir):  # noqa: ANN001, ANN202
        raise OSError("disk full")

    def unexpected(cmd, log_dir):  # noqa: ANN001, ANN202
        raise RuntimeError("anything else")

    for rc_or_fn, want in ((3, build_exe.EXIT_BUILD_FAILED), (1, build_exe.EXIT_BUILD_FAILED), (0, build_exe.EXIT_BUILD_FAILED),
                           (cannot_write, build_exe.EXIT_BUILD_FAILED), (unexpected, build_exe.EXIT_BUILD_FAILED), (make_exe, 0)):
        fn = rc_or_fn if callable(rc_or_fn) else (lambda cmd, log_dir, rc=rc_or_fn: rc)
        monkeypatch.setattr(build_exe, "run_pyinstaller", fn)
        assert build_exe.main(argv) == want, rc_or_fn


@pytest.mark.parametrize("bad", ["a/b", "a\\b", "..", ".", "", "C:x", "..\\x", "ab:c"])
def test_name_with_separators_is_a_usage_error_and_builds_nothing(tmp_path, monkeypatch, capsys, bad):
    """見る物（条件 19・[10]・C2 [4]）: --name に区切り・.. ・空・コロン（ドライブの印、位置を問わず）を入れると、作らずに使い方の誤り（終了コード 2）。PyInstaller は回さない。"""
    called: list = []
    monkeypatch.setattr(build_exe, "run_pyinstaller", lambda cmd, log_dir: called.append(cmd) or 0)
    _only(monkeypatch, [])
    with pytest.raises(SystemExit) as e:
        build_exe.main(["--dist", str(tmp_path / "d"), "--name", bad])
    assert e.value.code == 2 and called == [] and "区切り" in capsys.readouterr().err


def test_dist_other_than_the_default_gets_its_own_work_dir(tmp_path, monkeypatch):
    """見る物（[10]）: --dist を替えると、途中の物と spec と出力の記録が、その置き場の下に分かれる（既定の dist のときだけ BUILD_DIR）。
    既定の置き場と BUILD_DIR は、tmp_path の下へ差し替えて回す（本物の dist・build には触れない）。見ていない物: BUILD_DIR の本物の値
    （リポジトリの build\\。命令の試験が見る）・名前が違えば別になる事。"""
    seen: list = []
    monkeypatch.setattr(build_exe, "run_pyinstaller", lambda cmd, log_dir: seen.append((cmd, log_dir)) or 0)
    monkeypatch.setattr(build_exe, "DEFAULT_DIST", tmp_path / "default_dist")
    monkeypatch.setattr(build_exe, "BUILD_DIR", tmp_path / "default_build")
    _only(monkeypatch, [])
    for argv, work in ((["--dist", str(tmp_path / "d")], tmp_path / "d" / build_exe.WORK_SUBDIR), ([], tmp_path / "default_build")):
        build_exe.main(argv)
        cmd, log_dir = seen[-1]
        assert Path(cmd[cmd.index("--workpath") + 1]).is_relative_to(work) and Path(cmd[cmd.index("--specpath") + 1]).is_relative_to(work)
        assert Path(log_dir).is_relative_to(work)


def test_pyinstaller_command_excludes_the_development_only_modules(tmp_path):
    """見る物: 命令が、試験の道具・exe を作る道具・その依存を --exclude-module で外している。製品が使う部品は外していない。
    見ていない物: 出来た束に本当に入っていないか（作った後の PYZ-00.toc と _internal の一覧で見る）。"""
    cmd = build_exe.pyinstaller_command(tmp_path, "StemPlayer")
    excluded = {cmd[i + 1] for i, a in enumerate(cmd) if a == "--exclude-module"}
    assert {"pytest", "_pytest", "pluggy", "iniconfig", "pygments", "colorama", "altgraph", "pefile", "win32ctypes",
            "PyInstaller", "setuptools"} <= excluded
    assert not excluded & {"app", "stemcore", "torch", "torchaudio", "numpy", "demucs", "webview", "soundfile", "tqdm", "psutil",
                           "clr", "clr_loader", "pythonnet", "cffi", "packaging"}


def test_build_exe_text_has_no_control_chars():
    for p in (TOOLS / "build_exe.py", TOOLS / "stemplayer_exe.py"):
        data = p.read_bytes()
        assert not [b for b in data if (b < 0x20 and b not in (0x09, 0x0A, 0x0D)) or b == 0x7F], p.name


def test_bundle_includes_every_dictionary_file_with_the_language_folder_as_destination():
    """P2-1a 条件 4: 本物のリポジトリの辞書（config/lang の *.toml。控えを除く）が、全部、束ねる一覧に入り、置き先は config/lang。
    見る物: en.toml・ja.toml が入る事と、辞書の置き場の *.toml の全部が入る事。見ていない物: PyInstaller が実際に束ねた結果（exe を作る段で見る）。"""
    got = {p.name: dest for p, dest in build_exe.bundle_data_files() if p.suffix == ".toml" and p.parent.name == "lang"}
    on_disk = {p.name for p in (REPO / "config" / "lang").glob("*.toml")}
    assert {"en.toml", "ja.toml"} <= set(got) and set(got) == on_disk
    assert set(got.values()) == {"config/lang"}
