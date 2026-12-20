"""入れ替えの命令（tools/swap_exe.py）の試験。

表との対応（受け入れ条件 13）: 命令の頭の説明の「止まる場合の判定」の順 1〜9・2 回目の読み取りの比べ・閉じた後・起こした後の、全部の行に、名前か説明に
「[順 n]」「[2 回目の比べ]」「[閉じた後]」「[起こした後]」と書いた試験が在る。順 1（作るだけ）・順 2（パスが読めない同名）・順 3（読み取れない。7 通り＋読めない行・
自己試験・根が決まらない・古い読めない行は止めない境界）・順 4（番号が合わない）・順 5（子孫を調べられない。命令の側と、本物の部品の側）・順 6（本体でも子孫でもない物）・
順 7（B・C・D・G）・順 8（分離の子・ffmpeg）・順 9（A・S・R で進む）。2 回目の比べ（世界を 1 か所変えた 7 通りで止まる事。値を 1 つずつ分けて見るのは fingerprint の単体の試験）・
閉じた後（番号と開始時刻で見る・確かめられなければ終わっていない側・残った物）・起こした後（起こした番号の app_start の後ろに、別の起動・終了・エラーの行を挟まずに
window_loaded。window_open は証拠にしない）。
その上で、計画の状態の表の行（作れなかった・起こせない・窓が戻す物を断った後も命令は 0）、E11・E15（note）。閉じる前の判定で止まる場合（順 1 の 2 回目で相手が消えた・順 2〜8・
2 回目の比べ）は、閉じる関数・作る関数・起こす関数が 1 つも呼ばれない事を見る。閉じた後に止まる場合（6 の閉じる試行・4 のビルド試行・7 の起動試行）は、それまでに呼ばれた順を見る。
どれも、終了コードと SWAP_RESULT の行を見る。
010 の版の記録の実物の行（`%LOCALAPPDATA%\\StemPlayer\\_work\\logs\\app_events.jsonl` の末尾の起動。読んで写した）と、meta.json の実物の形から、命令が
R・job1・結果のフォルダ・曲を読み取る（条件 8）。置き場の外の同名 exe を閉じない・置き場の中の物は、記録が読めなければ閉じない（条件 9。本物の `find_running` と、
試験が起こした偽の実行ファイル〔ping の写し〕）。実物の部品は、偽の psutil の物（子孫・生存・開始時刻）と、窓の無いプロセス・眠るだけの python で確かめる。
守らない場合（E13・E14）は試験しない（できない）: 2 回目の読み取りより後に分離が押された場合・記録の行が書かれなかった場合。命令の頭の説明と README に書いた
（`test_the_unprotected_cases_are_written_in_the_command_doc`）。
見ていない物: 本物の StemPlayer の窓を閉じる事（窓の題の選別は `is_main_window_title` の文字の判定だけを見る。別の番号・別の題の本物の窓は作らない）・
本物の PyInstaller・窓の出る確認（B2b の台本と列）・束（Job Object）から実際に抜けて生き残る事（報告書「E10」。E16: 外から見る）・
分離の子と ffmpeg が閉じた後に 0 本であること（偽の `find_running` が空を返す事で見ている。本物の子の数は台本）。
試験は、本物のプロセスを終わらせない・本物の置き場（_work/logs・tools の隣・%LOCALAPPDATA%\\StemPlayer）に書かない（tmp_path だけ。起こす偽物は試験が止める）。
数字の札: 対象なし（待つ時間は `[swap]` の 2 つ。試験は偽の時計で待たずに、その値に届くまで時計が進んだ事を見る）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import build_exe  # noqa: E402
import swap_exe  # noqa: E402
from app import main as app_main  # noqa: E402
from stemcore import config  # noqa: E402

SWAP = config.load()["swap"]
PING = shutil.which("ping")
needs_ping = pytest.mark.skipif(PING is None, reason="偽の実行ファイルに使う ping が無い")
MAIN_PID = 13192            # 010 の版の記録の実物の起動の番号
OLD_PID = 29824             # 同じ記録の、その前の起動の番号
NEW_PID = 77777             # 起こした新しい物の番号（偽）
MAIN_STARTED = 1765000000.5  # 本体の開始時刻（偽。プロセスの create_time の形）
TITLE = config.load()["window"]["title"]


# ---------------------------------------------------------------------- 010 の版の記録の実物（読んで写した。起動 pid 13192 の分と、その前の起動の閉じた所）
REAL_010_LINES = [
    {"t": "2026-12-17T19:43:39.273", "event": "server_error", "route": "pick", "error": "ValueError('x is not a valid file filter')"},
    {"t": "2026-12-17T19:43:44.506", "event": "window_closed"},
    {"t": "2026-12-17T19:43:44.533", "event": "shutdown", "starting": False, "job": 1, "checked": "none"},
    {"t": "2026-12-17T19:43:47.746", "event": "app_start", "pid": MAIN_PID},
    {"t": "2026-12-17T19:43:47.796", "event": "startup_clean", "removed": 1, "failed": 0},
    {"t": "2026-12-17T19:43:47.813", "event": "server_start", "port": 53258},
    {"t": "2026-12-17T19:43:47.815", "event": "window_open"},
    {"t": "2026-12-17T19:46:09.835", "event": "drop_received", "count": 1},
    {"t": "2026-12-17T19:46:09.837", "event": "select_accepted", "select_id": 1, "was": None},
    {"t": "2026-12-17T19:46:09.838", "event": "select_entry", "source": "drop", "accepted": True, "reason": None},
    {"t": "2026-12-17T19:46:10.886", "event": "job_start", "job": 1},
    {"t": "2026-12-17T19:46:11.753", "event": "progress_stage", "job": 1, "stage": "用意できた", "seq": 1},
    {"t": "2026-12-17T19:46:11.780", "event": "state", "job": 1, "to": "B"},
    {"t": "2026-12-17T19:46:11.896", "event": "progress_stage", "job": 1, "stage": "prepare", "seq": 2},
    {"t": "2026-12-17T19:46:17.286", "event": "progress_stage", "job": 1, "stage": "compute", "seq": 3},
    {"t": "2026-12-17T19:50:09.414", "event": "progress_stage", "job": 1, "stage": "write", "seq": 55},
    {"t": "2026-12-17T19:50:10.619", "event": "progress_stage", "job": 1, "stage": "完了", "seq": 56},
    {"t": "2026-12-17T19:50:11.718", "event": "outcome", "job": 1, "outcome": "success", "to": "D", "exit_code": 0, "message": None},
    {"t": "2026-12-17T19:50:13.779", "event": "load_report", "job": 1, "ok": True, "to": "R"},
]
# meta.json の実物の形（010 の版が書いた物。source.path と数は、試験の都合で差し替える）
REAL_META_SHAPE = {
    "job": 1,
    "source": {"path": "<曲>", "size": 8352916, "mtime": "2026-12-17T10:45:18.056041+00:00", "sha256": "261902df7b02c6e7cd2614af2d4ca41c5c121d14ae5aaaad8e8048f0b47eaeaf"},
    "model": {"name": "htdemucs", "version": "4.0.1"},
    "samples": 12893184,
    "check": {"max_abs_diff": 5.960464477539063e-08, "tolerance": 1e-06},
    "skipped": 0,
}
SMALL_SAMPLES = 1000        # 結果の検査が見るのは「1 以上」と WAV の大きさの下限だけ。値に意味は無い（[tests] validate_samples と同じ型）


class Clock:
    """偽の時計。sleep は進めるだけ（待たない）。"""

    def __init__(self) -> None:
        self.t = 0.0

    def sleep(self, sec: float) -> None:
        self.t += sec

    def now(self) -> float:
        return self.t


class World:
    """偽の相手の世界: 書く根（記録・結果）・置き場の exe・動いている物の一覧・各部の呼ばれた順。"""

    def __init__(self, tmp_path: Path) -> None:
        self.root = (tmp_path / "data").resolve()
        self.log_path, self.stems = swap_exe.paths(self.root)
        self.log_path.parent.mkdir(parents=True)
        self.stems.mkdir(parents=True)
        self.dist = (tmp_path / "dist").resolve()
        self.exe = self.dist / "StemPlayer" / "StemPlayer.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"MZ")
        self.song = tmp_path / "songs" / "Sample Song.mp3"
        self.song.parent.mkdir()
        self.song.write_bytes(b"mp3")
        self.running: list[dict] = [{"pid": MAIN_PID, "exe": str(self.exe)}]
        self.running_after_close: list[dict] = []
        self.children: list[dict] = []
        self.alive = {MAIN_PID: True}
        self.started = {MAIN_PID: MAIN_STARTED}     # 本体の開始時刻（偽）。番号ごと
        self.started_error: swap_exe.InspectError | None = None     # 順 5: 本体が見えない
        self.children_error: swap_exe.InspectError | None = None    # 順 5: 子孫を列挙できない
        self.alive_calls: list[tuple[int, float]] = []              # 閉じた後の生存の確かめに渡された (番号, 開始時刻)
        self.windows_posted = 1
        self.dies_on_close = True
        self.build_rc = 0
        self.launch_error: OSError | None = None
        self.new_app_start = True
        self.new_window_loaded = True
        self.launch_pid = NEW_PID
        self.after_launch_events: list[dict] = []
        self.calls: list[tuple] = []
        self.clock = Clock()
        self.on_read: list = []     # 読む回ごとに呼ぶ物（閉じる直前に画面が変わる場面を作る）
        self.on_find: list = []     # 動いている物を探す回ごとに呼ぶ物（2 回目の読み取りの前に世界を変える）
        self._reads = 0
        self._finds = 0
        self._n = 0

    # ---- 記録
    def tick(self) -> str:
        self._n += 1
        return f"2026-12-17T21:{self._n // 60:02d}:{self._n % 60:02d}.000"

    def ev(self, name: str, **kw) -> dict:  # noqa: ANN003
        return {"t": self.tick(), "event": name, **kw}

    def write_events(self, events: list[dict]) -> None:
        self.log_path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")

    def append(self, *events: dict) -> None:
        with open(self.log_path, "a", encoding="utf-8") as fh:
            for e in events:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")

    def start(self, pid: int = MAIN_PID) -> list[dict]:
        return [self.ev("app_start", pid=pid), self.ev("startup_clean", removed=0, failed=0), self.ev("server_start", port=53258), self.ev("window_open"), self.ev("window_loaded")]

    def screen(self, kind: str) -> list[dict]:
        """状態 kind の記録（その起動の最後が、その状態になる形）。"""
        e = self.start()
        sel_old = self.ev("select_accepted", select_id=1, was=None)
        sel_new = self.ev("select_accepted", select_id=1, was=None, path=str(self.song))
        job, busy = self.ev("job_start", job=1), self.ev("state", job=1, to="B")
        done = self.ev("outcome", job=1, outcome="success", to="D", exit_code=0, message=None)
        table = {
            "A": [], "S_old": [sel_old], "S_new": [sel_new],
            "B": [sel_old, job, busy], "C": [sel_old, job, busy, self.ev("state", job=1, to="C")],
            "D": [sel_old, job, busy, done], "G": [sel_old, job, self.ev("state", job=1, to="G", reason="start_stuck")],
            "R": [sel_old, job, busy, done, self.ev("load_report", job=1, ok=True, to="R")],
        }
        return e + table[kind]

    def make_result(self, job: int = 1, samples: int = SMALL_SAMPLES) -> Path:
        d = self.stems / f"job{job}"
        d.mkdir(parents=True, exist_ok=True)
        meta = json.loads(json.dumps(REAL_META_SHAPE))
        meta.update(job=job, samples=samples)
        meta["source"]["path"] = str(self.song)
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        for name in ("vocals", "drums", "bass", "other"):
            (d / f"{name}.wav").write_bytes(b"\0" * (samples * config.load()["audio"]["channels"] * 4))
        return d

    # ---- 偽の部品
    def deps(self) -> swap_exe.Deps:
        w = self

        def find(folder: Path) -> list[dict]:
            w._finds += 1
            for hook in w.on_find:
                hook(w._finds)
            w.calls.append(("find",))
            return [dict(r) for r in w.running]

        def read_events(path: Path) -> list[dict]:
            w._reads += 1
            for hook in w.on_read:
                hook(w._reads)
            return swap_exe.load_events(path)

        def close_window(pid: int, title: str) -> int:
            w.calls.append(("close", pid, title))
            if w.windows_posted and w.dies_on_close:
                w.alive[pid] = False
                w.running = [dict(r) for r in w.running_after_close]
            return w.windows_posted

        def build(argv: list[str]) -> int:
            w.calls.append(("build", argv))
            return w.build_rc

        def launch(exe: Path, argv: list[str], env, cwd: Path) -> swap_exe.Launched:  # noqa: ANN001
            w.calls.append(("launch", argv, env, exe))
            if w.launch_error is not None:
                raise w.launch_error
            if w.new_app_start:
                w.append(w.ev("app_start", pid=w.launch_pid), w.ev("window_open"))     # window_open は、窓を出す前に書く行（証拠にならない）
                if w.new_window_loaded:
                    w.append(w.ev("window_loaded"))
                w.append(*w.after_launch_events)
            return swap_exe.Launched(w.launch_pid, True)

        def started_at(pid: int) -> float:
            if w.started_error is not None:
                raise w.started_error
            return w.started.get(pid, MAIN_STARTED)

        def children_of(pid: int) -> list[dict]:
            if w.children_error is not None:
                raise w.children_error
            return [dict(c) for c in w.children]

        def is_alive(pid: int, started: float) -> bool:
            w.alive_calls.append((pid, started))
            return w.alive.get(pid, False)

        return swap_exe.Deps(find=find, read_events=read_events, started_at=started_at, children_of=children_of,
                             close_window=close_window, is_alive=is_alive, build=build, launch=launch,
                             sleep=self.clock.sleep, clock=self.clock.now)

    def go(self, *flags: str) -> int:
        return swap_exe.main(["--dist", str(self.dist), "--data-root", str(self.root), *flags], self.deps())

    def acts(self) -> list[str]:
        """閉じる・作る・起こす が呼ばれた順（find は数えない）。"""
        return [c[0] for c in self.calls if c[0] in ("close", "build", "launch")]

    def launch_args(self) -> list[str]:
        return next(c[1] for c in self.calls if c[0] == "launch")


@pytest.fixture()
def w(tmp_path) -> World:  # noqa: ANN001
    return World(tmp_path)


def result_line(out: str) -> dict:
    lines = [ln for ln in out.splitlines() if ln.startswith(swap_exe.RESULT_PREFIX)]
    assert len(lines) == 1 and out.splitlines()[-1] == lines[0], "SWAP_RESULT の行が、最後に 1 行だけ出る"
    return json.loads(lines[0][len(swap_exe.RESULT_PREFIX):])


# ---------------------------------------------------------------------- 条件 8: 010 の版の記録と結果の実物の形から、前の画面を読み取る
def test_reads_the_screen_from_the_real_010_record_and_meta(w: World) -> None:
    """見る物: 010 の版の記録の実物の行（最後の起動の前に window_closed・shutdown が在る形）から、最後の app_start（pid 13192）・状態 R・job 1 を読む事。
    select_accepted に path が無い（010 の版）ので曲は記録から取れず、結果のフォルダの meta.json（実物の形）から曲を取る事（行 6・条件 8）。
    見ていない物: 実物の記録のファイルそのもの（読んで写した行。本物の置き場は読まない）。"""
    w.write_events(REAL_010_LINES)
    folder = w.make_result(job=1)
    screen = swap_exe.read_screen(swap_exe.load_events(w.log_path))
    assert (screen.ok, screen.pid, screen.state, screen.job, screen.song) == (True, MAIN_PID, "R", 1, None)
    assert screen.app_start_t == "2026-12-17T19:43:47.746"
    assert swap_exe.check_result(w.stems, screen.job) == (folder, str(w.song))
    assert swap_exe.make_plan(screen, w.stems) == swap_exe.Plan("restore", ["--restore", str(folder)], song=str(w.song))     # 010 の版の記録に曲は無いが、Plan は check_result の曲を持つ（[4]）


@pytest.mark.parametrize("kind, state, song", [
    ("A", "A", None), ("S_old", "S", None), ("S_new", "S", "song"), ("B", "B", None), ("C", "C", None), ("D", "D", None), ("G", "G", None), ("R", "R", None),
])
def test_read_screen_replays_each_state(w: World, kind: str, state: str, song: str | None) -> None:
    """見る物: 記録の再生が、A・S（path なし／あり）・B・C・D・G・R の 8 通りで、最後に状態を替えた行の状態になる事（行 1〜7 の入力）。見ていない物: 製品が書く全部の行。"""
    w.write_events(w.screen(kind))
    s = swap_exe.read_screen(swap_exe.load_events(w.log_path))
    assert (s.ok, s.state, s.song) == (True, state, str(w.song) if song else None)


def test_read_screen_follows_the_last_app_start_only(w: World) -> None:
    """見る物: 古い起動の状態（R）は、新しい app_start が来たら忘れる（新しい起動は A）事。load_timeout で A に戻る事。選び直し（R の後の select_accepted）で S になる事。"""
    w.write_events(w.screen("R") + w.start(pid=OLD_PID))
    s = swap_exe.read_screen(swap_exe.load_events(w.log_path))
    assert (s.pid, s.state, s.job) == (OLD_PID, "A", None)
    w.write_events(w.screen("R") + [w.ev("load_timeout", job=1, wait_sec=60)])
    assert swap_exe.read_screen(swap_exe.load_events(w.log_path)).state == "A"
    w.write_events(w.screen("R") + [w.ev("select_accepted", select_id=2, was="R", path=str(w.song))])
    s = swap_exe.read_screen(swap_exe.load_events(w.log_path))
    assert (s.state, s.song) == ("S", str(w.song))


def test_load_events_keeps_unreadable_lines_in_place_as_none(w: World) -> None:
    """見る物: 読めない行（壊れた JSON・辞書でない JSON）は、捨てずに None として、位置を保って返す事（順 3 の入力）。空白だけの行も None（[6]）。
    見ていない物: UTF-8 として読めない行・行の境目・行末の改行・最後の改行の後ろの扱い（test_load_events_line_boundary_is_only_the_newline）。"""
    w.write_events(w.start())
    with open(w.log_path, "a", encoding="utf-8") as fh:
        fh.write('{"t": "2026-12-17T22:00:00.000", "event": "sta\n\n[1, 2]\n{"event": "window_open"}\n')
    got = swap_exe.load_events(w.log_path)
    assert [None if e is None else e["event"] for e in got] == ["app_start", "startup_clean", "server_start", "window_open", "window_loaded", None, None, None, "window_open"]


def test_load_events_line_boundary_is_only_the_newline(w: World) -> None:
    """[6] load_events の行の境目: 製品が書く改行（\\n）だけ。見る物: ①JSON の文字列の中に生で出る U+2028・U+2029 を含む正しい 1 行が、1 行として読める
    （splitlines なら分断されて None 2 つになる）。②行末の \\r は外す（CRLF の行が読める）。③最後の改行の後ろの空は行ではない（空のファイルは 0 行）。
    ④最後の改行が無い途中で切れた行は、行として読んで None。⑤空白だけの行・UTF-8 として読めない行（置き換えて読まない）は、位置を保った None。
    製品の書き手は ensure_ascii=False で書く（app/jobs.py:166）ので、U+2028・U+2029 は生のまま記録に出うる。見ていない物: 本物の製品が書いたファイル（この試験が同じ形の行を作る）。"""
    sep_line = json.dumps({"event": "select_accepted", "path": "C:\\songs\\a\u2028b\u2029c.mp3"}, ensure_ascii=False)
    assert "\u2028" in sep_line and "\u2029" in sep_line and "\n" not in sep_line
    raw = (sep_line + "\n").encode("utf-8") + b'{"event": "a"}\r\n' + b"   \n" + b'{"event": "\xff\xfe"}\n' + b'{"event": "b"}'
    w.log_path.write_bytes(raw)
    got = swap_exe.load_events(w.log_path)
    assert got[0] == {"event": "select_accepted", "path": "C:\\songs\\a\u2028b\u2029c.mp3"}
    assert got[1:] == [{"event": "a"}, None, None, {"event": "b"}]
    w.log_path.write_bytes(b'{"event": "a"}\n')
    assert swap_exe.load_events(w.log_path) == [{"event": "a"}]
    w.log_path.write_bytes(b"")
    assert swap_exe.load_events(w.log_path) == []
    w.log_path.write_bytes(b'{"event": "a"}\n{"event": "tru')
    assert swap_exe.load_events(w.log_path) == [{"event": "a"}, None]


# ---------------------------------------------------------------------- 入れ替える（行 1・2・6・10・11・13）
def test_state_A_closes_builds_and_starts_plain(w: World, capsys) -> None:  # noqa: ANN001
    """行 1・10: 状態 A は、閉じる→作る→何も渡さずに起こす→起こした後に足された行の中の、起こした番号の app_start とその後ろの window_loaded を確かめる。終了 0。閉じる合図は本体の番号・題 `[window] title` へ。
    --data-root を渡したときは、起こす exe の環境へ同じ根を渡す。"""
    w.write_events(w.screen("A"))
    assert w.go() == 0
    assert w.acts() == ["close", "build", "launch"]
    assert next(c for c in w.calls if c[0] == "close") == ("close", MAIN_PID, TITLE)
    assert next(c for c in w.calls if c[0] == "build")[1] == ["--dist", str(w.dist), "--name", "StemPlayer"]
    launch = next(c for c in w.calls if c[0] == "launch")
    assert launch[1] == [] and launch[2][swap_exe.stemplayer_exe.ENV_DATA_ROOT] == str(w.root) and launch[3] == w.exe
    r = result_line(capsys.readouterr().out)
    assert (r["exit"], r["outcome"], r["closed_pid"], r["launched_pid"], r["launched_with"], r["note"]) == (0, "swapped", MAIN_PID, NEW_PID, "none", "")
    assert "restored" not in r


def test_state_S_of_the_010_version_starts_plain_and_says_why(w: World, capsys) -> None:  # noqa: ANN001
    """[順 9] 行 2: 010 の版の S（曲のパスが記録に無い）は、閉じて・作って、曲なしで起こす（--open を渡さない）。曲なしで起こす理由が、出力と SWAP_RESULT の note に出る（E15）。終了 0。"""
    w.write_events(w.screen("S_old"))
    assert w.go() == 0
    assert w.acts() == ["close", "build", "launch"] and w.launch_args() == []
    out = capsys.readouterr().out
    r = result_line(out)
    assert "曲の記録なし" in out and "曲の記録なし" in r["note"] and r["launched_with"] == "none"


def test_state_S_with_a_recorded_song_opens_it(w: World) -> None:
    """行 11: 後の版の S（記録 select_accepted の path）は、--open <曲> で起こす。"""
    w.write_events(w.screen("S_new"))
    assert w.go() == 0 and w.acts() == ["close", "build", "launch"]
    assert w.launch_args() == ["--open", str(w.song)]


def test_state_S_with_a_missing_song_starts_plain(w: World, capsys) -> None:  # noqa: ANN001
    """行 11 の欠け: S だが、記録の曲のファイルが無いときは、--open を渡さず曲なしで起こす（逃げ先は「曲なし」の 1 つだけ）。"""
    w.write_events(w.screen("S_new"))
    w.song.unlink()
    assert w.go() == 0 and w.launch_args() == [] and "曲のファイルが無い" in capsys.readouterr().out


def test_state_R_restores_the_result_folder(w: World, capsys) -> None:  # noqa: ANN001
    """[順 9] 行 6・13: 状態 R は、閉じる→作る→--restore <結果のフォルダ（stems の直下の job<番号>）> で起こす。終了 0。SWAP_RESULT の launched_with は restore。"""
    w.write_events(w.screen("R"))
    folder = w.make_result(job=1)
    assert w.go() == 0 and w.acts() == ["close", "build", "launch"]
    assert w.launch_args() == ["--restore", str(folder)]
    r = result_line(capsys.readouterr().out)
    assert r["launched_with"] == "restore" and r["note"] == ""


@pytest.mark.parametrize("breakage", ["missing_wav", "song_gone", "no_folder", "job_mismatch", "meta_broken", "wav_too_small"])
def test_state_R_but_not_restorable_starts_plain(w: World, breakage: str, capsys) -> None:  # noqa: ANN001
    """[順 9] 行 17: R と読めたが、結果か曲が欠けて戻せない 6 通りは、計画どおり「閉じる→作る→曲なしで起こす」（E8 の対象は行 16 だけ）。終了 0。理由が、出力と
    SWAP_RESULT の note に出る（E15）。見ていない物: 戻せない結果のフォルダが、起こした側で実際に断られる事（B1 の試験の側）。"""
    w.write_events(w.screen("R"))
    folder = w.make_result(job=1)
    if breakage == "missing_wav":
        (folder / "bass.wav").unlink()
    elif breakage == "song_gone":
        w.song.unlink()
    elif breakage == "no_folder":
        shutil.rmtree(folder)
    elif breakage == "job_mismatch":
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        meta["job"] = 2
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    elif breakage == "meta_broken":
        (folder / "meta.json").write_text("{not json", encoding="utf-8")
    else:
        (folder / "vocals.wav").write_bytes(b"\0")
    assert w.go() == 0 and w.acts() == ["close", "build", "launch"] and w.launch_args() == []
    out = capsys.readouterr().out
    r = result_line(out)
    assert "結果を戻せない" in out and "結果を戻せない" in r["note"] and r["launched_with"] == "none"


# ---------------------------------------------------------------------- 条件 3: 作業中・分離の子は、終わらせず・作らず止まる（行 3・4・5・7・12・15）
@pytest.mark.parametrize("kind", ["B", "C", "D", "G"])
def test_busy_states_stop_without_touching_anything(w: World, kind: str, capsys) -> None:  # noqa: ANN001
    """[順 7] 行 3・4・5・7・12: 分離中・中止中・読み込み中・操作不能は、閉じず・作らず・起こさず、分かる文と終了コード 5 で止まる（待たない）。"""
    w.write_events(w.screen(kind))
    assert w.go() == 5
    assert w.acts() == [] and w.alive[MAIN_PID] is True
    cap = capsys.readouterr()
    assert f"状態 {kind}" in cap.err and "作業中" in cap.err
    assert result_line(cap.out) == {"exit": 5, "outcome": f"busy:{kind}", "state": kind}
    assert w.clock.t == 0.0, "待たない（時計が進まない）"


@pytest.mark.parametrize("kind", ["A", "S_new", "R"])
@pytest.mark.parametrize("child", ["separation_child", "ffmpeg"])
def test_a_separation_child_or_ffmpeg_stops_even_in_A_S_R(w: World, kind: str, child: str, capsys) -> None:  # noqa: ANN001
    """[順 8] 行 15: 状態が A・S・R でも、本体の子孫に分離の子（同じ exe）か ffmpeg が居れば、終わらせず・作らず終了コード 5。"""
    w.write_events(w.screen(kind))
    w.make_result(job=1)
    if child == "separation_child":
        w.running.append({"pid": 2001, "exe": str(w.exe)})
        w.children = [{"pid": 2001, "name": "StemPlayer.exe"}]
    else:
        w.children = [{"pid": 2002, "name": "ffmpeg.exe"}]
    assert w.go() == 5 and w.acts() == []
    assert result_line(capsys.readouterr().out)["outcome"] == "busy:children"


def test_webview_helper_descendants_do_not_count_as_children(w: World) -> None:
    """[順 8 の境界・順 9] 見る物: 本体の子孫に、窓の部品（msedgewebview2。置き場の exe ではない）が居ても、分離の子とはみなさない（入れ替えは進む）。見ていない物: 本物の窓の部品の一覧。"""
    w.write_events(w.screen("A"))
    w.children = [{"pid": 2003, "name": "msedgewebview2.exe"}, {"pid": 2004, "name": "msedgewebview2.exe"}]
    assert w.go() == 0 and w.acts() == ["close", "build", "launch"]


# ---------------------------------------------------------------------- 条件 4: 閉じる合図を送っても終わらない（行 18・19）
def test_close_that_does_not_finish_stops_without_building(w: World, capsys) -> None:  # noqa: ANN001
    """[閉じた後] 行 18: 窓へ合図を送ったが、`[swap] close_wait_sec` の間、本体が終わらない → 無理に終わらせず・作らず・起こさず、終了コード 6。
    待った長さは、偽の時計が close_wait_sec まで進んだ事で見る（実際には待たない）。"""
    w.write_events(w.screen("R"))
    w.make_result(job=1)
    w.dies_on_close = False
    assert w.go() == 6
    assert w.acts() == ["close"] and w.alive[MAIN_PID] is True
    assert SWAP["close_wait_sec"] <= w.clock.t < SWAP["close_wait_sec"] + 1
    cap = capsys.readouterr()
    assert "無理に終わらせず" in cap.err and result_line(cap.out)["outcome"] == "close_timeout"


def test_no_window_found_stops_without_building(w: World, capsys) -> None:  # noqa: ANN001
    """[閉じた後の前] 行 18: 本体の題の窓が見つからない（合図が 1 つも送れない）→ 作らず、終了コード 6。"""
    w.write_events(w.screen("A"))
    w.windows_posted = 0
    assert w.go() == 6 and w.acts() == ["close"]
    assert result_line(capsys.readouterr().out)["outcome"] == "window_not_found"


def test_leftovers_after_close_stop_without_building(w: World, capsys) -> None:  # noqa: ANN001
    """[閉じた後] 行 19: 本体は終わったが、置き場の exe から起きた物が残っている → 作らず、終了コード 6（残った番号が出る）。"""
    w.write_events(w.screen("A"))
    w.running_after_close = [{"pid": 2005, "exe": str(w.exe)}]
    assert w.go() == 6 and w.acts() == ["close"]
    cap = capsys.readouterr()
    assert "2005" in cap.err and result_line(cap.out)["outcome"] == "leftover_after_close"


# ---------------------------------------------------------------------- 条件 5・9: 居ない・見分けられない（行 8・9・14）
def test_nothing_running_only_builds(w: World, capsys) -> None:  # noqa: ANN001
    """[順 1] 行 8・14: 動いている物が居なければ、作るだけ（build が 1 回・閉じる関数も起こす関数も呼ばれない）。終了 0・outcome は built_only。記録が無い状態で回す。"""
    w.running = []
    w.log_path.unlink(missing_ok=True)
    assert w.go() == 0 and w.acts() == ["build"]
    assert result_line(capsys.readouterr().out)["outcome"] == "built_only"


def test_nothing_running_passes_a_build_failure_through(w: World) -> None:
    """[順 1] 行 8: 居ないときの作れなかった（4）は、そのまま 4 で返る。起こさない。"""
    w.running = []
    w.build_rc = 4
    assert w.go() == 4 and w.acts() == ["build"]


def test_no_build_flag_with_nothing_running_does_nothing(w: World, capsys) -> None:  # noqa: ANN001
    """[順 1] --no-build で居なければ、何もしない（作らない・起こさない）。終了 0（README・頭の説明の「--no-build で動いていなければ 0」）。"""
    w.running = []
    assert w.go("--no-build") == 0 and w.acts() == []
    assert result_line(capsys.readouterr().out)["outcome"] == "nothing_to_do"


@pytest.mark.parametrize("kind", ["A", "R"])
def test_unidentifiable_same_name_stops_without_closing_or_building(w: World, kind: str, capsys) -> None:  # noqa: ANN001
    """[順 2] 行 9・14: パスが読めない同じ名前の物（exe が None）が居ると、本体が居ても、閉じず・作らず・起こさず、終了コード 3（build_exe と同じ値）。"""
    w.write_events(w.screen(kind))
    w.running.append({"pid": 3000, "exe": None})
    assert w.go() == 3 and w.acts() == [] and w.alive[MAIN_PID] is True
    cap = capsys.readouterr()
    assert "3000" in cap.err and result_line(cap.out)["outcome"] == "unidentified"


def test_a_process_that_is_neither_the_main_nor_its_descendant_stops(w: World, capsys) -> None:  # noqa: ANN001
    """[順 6] 行 9: 置き場の exe から起きた物が、本体でも本体の子孫でもないとき（見分けられない）、閉じず・作らず終了コード 3。"""
    w.write_events(w.screen("A"))
    w.running.append({"pid": 3001, "exe": str(w.exe)})
    assert w.go() == 3 and w.acts() == []
    assert "3001" in capsys.readouterr().err


@needs_ping
def test_real_find_ignores_the_same_name_outside_the_dist_and_does_not_close_it(tmp_path, capsys) -> None:  # noqa: ANN001
    """条件 9（本物の find_running）: 置き場の外の、同じ名前（StemPlayer.exe）の動いている物は、居ないのと同じ扱い（作るだけ・閉じる関数は呼ばれず・その物は生きている）。
    見ていない物: パスが読めない物（権限）の本物。試験が起こした偽の実行ファイル（ping の写し）だけを使い、終わりにその物だけを止める。"""
    w = World(tmp_path)
    other = tmp_path / "elsewhere" / "StemPlayer" / "StemPlayer.exe"
    other.parent.mkdir(parents=True)
    shutil.copy(PING, other)
    proc = subprocess.Popen([str(other), "-n", "600", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deps = w.deps()
        deps.find = build_exe.find_running   # 本物の見つけ方
        assert swap_exe.main(["--dist", str(w.dist), "--data-root", str(w.root)], deps) == 0
        assert w.acts() == ["build"] and proc.poll() is None
        assert result_line(capsys.readouterr().out)["outcome"] == "built_only"
    finally:
        proc.kill()
        proc.wait(timeout=30)


@needs_ping
def test_real_find_sees_a_process_inside_the_dist_but_unreadable_screen_stops(tmp_path, capsys) -> None:  # noqa: ANN001
    """[順 3] 条件 9: 置き場の中の exe から起きた物は見つける。その記録が読めないとき（記録が無い）は、閉じず・作らず終了コード 8、その物は生きている。"""
    w = World(tmp_path)
    shutil.copy(PING, w.exe)
    proc = subprocess.Popen([str(w.exe), "-n", "600", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deps = w.deps()
        deps.find = build_exe.find_running
        assert swap_exe.main(["--dist", str(w.dist), "--data-root", str(w.root)], deps) == 8
        assert w.acts() == [] and proc.poll() is None
        assert result_line(capsys.readouterr().out)["outcome"].startswith("unreadable:")
    finally:
        proc.kill()
        proc.wait(timeout=30)


# ---------------------------------------------------------------------- E8: 読み取れないときは、閉じず・作らず・終了コード 8（行 16）
def _unreadable(w: World, how: str) -> None:
    if how == "no_log":
        w.log_path.unlink(missing_ok=True)
    elif how == "empty_log":
        w.write_events([])
    elif how == "no_app_start":
        w.write_events([w.ev("window_open"), w.ev("select_accepted", select_id=1, was=None)])
    elif how == "pid_mismatch":
        w.write_events(w.screen("R"))
        w.alive[OLD_PID] = True
        w.running = [{"pid": OLD_PID, "exe": str(w.exe)}]   # 動いている物の番号が、記録の最後の app_start と合わない
    elif how == "closing":
        w.write_events(w.screen("R") + [w.ev("window_closed"), w.ev("shutdown", starting=False, job=1, checked="none")])
    elif how == "unknown_state":
        w.write_events(w.start() + [w.ev("state", job=1, to="Z")])
    elif how == "bad_pid":
        w.write_events([{"t": w.tick(), "event": "app_start"}])
    elif how == "unreadable_line_after_start":
        w.write_events(w.screen("S_new"))
        with open(w.log_path, "a", encoding="utf-8") as fh:
            fh.write('{"t": "2026-12-17T22:00:00.000", "event": "job_st\n')      # E14 の見える範囲: job_start の行が途中で切れた
    elif how == "non_dict_line_after_start":
        w.write_events(w.screen("A"))
        with open(w.log_path, "a", encoding="utf-8") as fh:
            fh.write("[1, 2]\n")                                                  # JSON だが辞書でない
    elif how == "selftest":
        w.write_events(w.start() + [w.ev("selftest_open", result_path="x")])
    elif how == "window_closed_only":
        w.write_events(w.screen("A") + [w.ev("window_closed")])
    elif how == "shutdown_only":
        w.write_events(w.screen("A") + [w.ev("shutdown", starting=False, job=None, checked="none")])
    else:
        raise AssertionError(how)


@pytest.mark.parametrize("how", ["no_log", "empty_log", "no_app_start", "pid_mismatch", "closing", "unknown_state", "bad_pid",
                                 "unreadable_line_after_start", "non_dict_line_after_start", "selftest", "window_closed_only", "shutdown_only"])
def test_unreadable_screen_stops_without_closing_or_building(w: World, how: str, capsys) -> None:  # noqa: ANN001
    """[順 3・順 4] 行 16（E8。計画の「閉じる→作る→曲なし」を替えた）: 記録が読めない・最後の app_start が無い（空・無し）・番号が動いている物と合わない〔順 4〕・
    閉じている途中（window_closed と shutdown の両方・片方だけ 2 通り）・状態が分からない・番号が読めない・最後の app_start より後ろに読めない行（切れた JSON・辞書でない JSON。
    E14 の見える範囲）・自己試験の起動（selftest_open）、の 12 通りは、閉じず・作らず・起こさず、分かる文と終了コード 8 で止まる。相手は生きたまま。
    見ていない物: 記録の行が書かれなかった場合（E14。見分けられない）。"""
    _unreadable(w, how)
    w.make_result(job=1)
    assert w.go() == 8
    assert w.acts() == [] and w.alive[MAIN_PID] is True
    cap = capsys.readouterr()
    assert "読み取れない" in cap.err or "居ない" in cap.err
    assert result_line(cap.out)["exit"] == 8 and result_line(cap.out)["outcome"].startswith("unreadable:")


def test_row3_unknown_data_root_stops_without_touching_anything(w: World, monkeypatch, capsys) -> None:  # noqa: ANN001
    """[順 3] 書く根が決まらない（--data-root なしで decide_data_root が NoDataRootError）→ 閉じず・作らず・起こさず終了コード 8（outcome unreadable:data_root）。"""
    def no_root(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise swap_exe.stemplayer_exe.NoDataRootError("x")
    monkeypatch.setattr(swap_exe.stemplayer_exe, "decide_data_root", no_root)
    assert swap_exe.main(["--dist", str(w.dist)], w.deps()) == 8
    assert w.acts() == [] and result_line(capsys.readouterr().out)["outcome"] == "unreadable:data_root"


def test_row3_boundary_unreadable_lines_before_the_last_app_start_do_not_stop(w: World) -> None:
    """[順 3 の境界] 最後の app_start より前の読めない行（前の起動の途中で切れた行・古い世代の名残）は止めない（「より後ろ」だけが対象）。
    取りこぼし側（後ろの行）は test_unreadable_screen_stops_without_closing_or_building、当たりすぎ側（前の行）はこの試験。"""
    w.write_events([w.ev("job_st")])
    with open(w.log_path, "a", encoding="utf-8") as fh:
        fh.write('{"t": "2026-12-17T21:00:00.000", "event": "sta\n[1]\n')
    w.append(*w.screen("A"))
    assert w.go() == 0 and w.acts() == ["close", "build", "launch"]


def test_row3_screen_with_unreadable_line_is_not_ok_but_pid_is_kept() -> None:
    """[順 3] read_screen の単体: 最後の app_start より後ろに None（読めない行）が在れば ok=False・reason unreadable_line（番号は持つ）。前に在れば ok。"""
    start = {"t": "t1", "event": "app_start", "pid": 5}
    s = swap_exe.read_screen([start, None])
    assert (s.ok, s.reason, s.pid) == (False, "unreadable_line", 5)
    assert swap_exe.read_screen([None, start]).ok is True
    assert swap_exe.read_screen([{"event": "app_start", "pid": 4, "t": "t0"}, None, start]).ok is True


def test_read_screen_forgets_the_song_and_job_when_the_state_returns_to_A() -> None:
    """[4] read_screen: 状態が A に戻ったら（to が A・load_timeout）曲とジョブを忘れる（前の曲・ジョブを A のまま持ち越さない）。
    見る物: state・outcome・load_report の to=A・load_timeout の 4 通りの後で、状態 A・曲 None・ジョブ None。対（当たりすぎ側）: A に戻らない to（S・R）では曲を持つ。"""
    start = {"t": "t1", "event": "app_start", "pid": 5}
    picked = {"event": "select_accepted", "select_id": 1, "was": None, "path": "x.mp3"}
    run = [{"event": "job_start", "job": 3}, {"event": "state", "job": 3, "to": "B"}]
    for back in ({"event": "state", "job": 3, "to": "A"}, {"event": "outcome", "job": 3, "to": "A", "outcome": "cancelled"},
                 {"event": "load_report", "job": 3, "to": "A", "ok": False}, {"event": "load_timeout", "job": 3}):
        s = swap_exe.read_screen([start, picked, *run, back])
        assert (s.ok, s.state, s.job, s.song) == (True, "A", None, None), back
    s = swap_exe.read_screen([start, picked, *run, {"event": "load_report", "job": 3, "ok": True, "to": "R"}])
    assert (s.state, s.job, s.song) == ("R", 3, "x.mp3")
    s = swap_exe.read_screen([start, picked])
    assert (s.state, s.song) == ("S", "x.mp3")


def test_read_screen_cache_hit_is_loading_then_ready() -> None:
    """[順 7 の入力] 済んだ結果の控えから始めた起動: 記録は select_accepted → cache_hit → load_report で、job_start・state の行が出ない。
    cache_hit の直後は D（読み込み中＝作業中。閉じない）、load_report の後は R でそのジョブ。見ていない物: 製品が本当にこの順で書く事（tests/test_result_cache.py）。"""
    start = {"t": "t1", "event": "app_start", "pid": 5}
    picked = {"event": "select_accepted", "select_id": 1, "was": None, "path": "x.mp3"}
    hit = {"event": "cache_hit", "job": 2}
    s = swap_exe.read_screen([start, picked, hit])
    assert (s.ok, s.state, s.job) == (True, "D", 2) and s.state in swap_exe.BUSY_STATES
    s = swap_exe.read_screen([start, picked, hit, {"event": "load_report", "job": 2, "ok": True, "to": "R"}])
    assert (s.ok, s.state, s.job) == (True, "R", 2)


# ---------------------------------------------------------------------- [順 5] 本体の子孫を調べられなかった（空を返さない）
@pytest.mark.parametrize("kind", ["A", "S_new", "R"])
@pytest.mark.parametrize("which", ["started_at", "children_of"])
def test_row5_failing_to_inspect_the_descendants_stops_with_8(w: World, which: str, kind: str, capsys) -> None:  # noqa: ANN001
    """[順 5] 本体が見えない（開始時刻が取れない）・子孫を列挙できない／子の名前が取れない（InspectError。命令の側の経路。偽の部品が InspectError を投げる）→ 「子孫 0 本」とみなさず、
    閉じず・作らず・起こさず終了コード 8。記録は A・S・R の 3 通りで、子は居ないと偽が答える状況でも止まる（取りこぼし側）。
    見ていない物: 本物の部品が何を InspectError にするか（[順 5] の real_children・real_started_at の試験が見る）。"""
    w.write_events(w.screen(kind))
    if kind == "R":
        w.make_result(job=1)
    if which == "started_at":
        w.started_error = swap_exe.InspectError("本体が見えない")
    else:
        w.children_error = swap_exe.InspectError("子の名前が取れない")
    assert w.go() == 8 and w.acts() == [] and w.alive[MAIN_PID] is True
    assert result_line(capsys.readouterr().out)["outcome"] == "unreadable:descendants"


class FakeProc:
    """偽の psutil.Process（子孫・名前・開始時刻・生存）。"""

    def __init__(self, pid: int = 1, *, kids: list | None = None, kids_error: Exception | None = None, name_error: Exception | None = None,
                 name: str = "x.exe", created: float = 1.0, running: bool = True, status: str = "running", create_error: Exception | None = None) -> None:
        self.pid, self._kids, self._kids_error, self._name_error = pid, kids or [], kids_error, name_error
        self._name, self._created, self._running, self._status, self._create_error = name, created, running, status, create_error

    def children(self, recursive: bool = False) -> list:  # noqa: ARG002
        if self._kids_error is not None:
            raise self._kids_error
        return self._kids

    def name(self) -> str:
        if self._name_error is not None:
            raise self._name_error
        return self._name

    def create_time(self) -> float:
        if self._create_error is not None:
            raise self._create_error
        return self._created

    def is_running(self) -> bool:
        return self._running

    def status(self) -> str:
        return self._status


def test_row5_real_children_lists_every_descendant_with_its_name() -> None:
    """[順 5] real_children（本物の部品の側）: 列挙できたら、全部の子の番号と名前を返す（ffmpeg を含む）。"""
    kids = [FakeProc(11, name="msedgewebview2.exe"), FakeProc(12, name="ffmpeg.exe")]
    got = swap_exe.real_children(1, process=lambda pid: FakeProc(pid, kids=kids))
    assert got == [{"pid": 11, "name": "msedgewebview2.exe"}, {"pid": 12, "name": "ffmpeg.exe"}]


@pytest.mark.parametrize("failure", ["parent_missing", "listing_fails", "name_access_denied", "name_gone_but_number_exists"])
def test_row5_real_children_raises_instead_of_returning_empty(failure: str) -> None:
    """[順 5] real_children: 本体が見えない・列挙の失敗・子の名前が取れない（権限）・名前を取るとき消えたが番号がまだ有る（確かでない）は、
    空を返さず InspectError（それまでに見つけた ffmpeg の情報も黙って失わない）。"""
    pid_gone = psutil.NoSuchProcess(12)
    ffmpeg = FakeProc(11, name="ffmpeg.exe")
    if failure == "parent_missing":
        def factory(pid):  # noqa: ANN001, ANN202
            raise psutil.NoSuchProcess(pid)
        exists = lambda p: True  # noqa: E731
    elif failure == "listing_fails":
        factory = lambda pid: FakeProc(pid, kids_error=psutil.AccessDenied(pid))  # noqa: E731
        exists = lambda p: True  # noqa: E731
    elif failure == "name_access_denied":
        factory = lambda pid: FakeProc(pid, kids=[ffmpeg, FakeProc(12, name_error=psutil.AccessDenied(12))])  # noqa: E731
        exists = lambda p: True  # noqa: E731
    else:
        factory = lambda pid: FakeProc(pid, kids=[ffmpeg, FakeProc(12, name_error=pid_gone)])  # noqa: E731
        exists = lambda p: True  # noqa: E731    番号がまだ有る＝使い回しかもしれず、消えた事が確かでない
    with pytest.raises(swap_exe.InspectError):
        swap_exe.real_children(1, process=factory, exists=exists)


def test_row5_real_children_skips_only_a_child_that_surely_vanished() -> None:
    """[順 5 の境界] 名前を取るとき消え（NoSuchProcess）、その番号がもう無い子だけは数えない（ほかの子は残る）。"""
    kids = [FakeProc(11, name="ffmpeg.exe"), FakeProc(12, name_error=psutil.NoSuchProcess(12))]
    got = swap_exe.real_children(1, process=lambda pid: FakeProc(pid, kids=kids), exists=lambda p: False)
    assert got == [{"pid": 11, "name": "ffmpeg.exe"}]


@pytest.mark.parametrize("error", [psutil.NoSuchProcess(1), psutil.AccessDenied(1)])
def test_row5_real_started_at_raises_when_the_main_is_not_visible(error: Exception) -> None:
    """[順 5] real_started_at: 本体の開始時刻が取れなければ InspectError。取れれば、その値。"""
    def factory(pid):  # noqa: ANN001, ANN202
        return FakeProc(pid, create_error=error)
    with pytest.raises(swap_exe.InspectError):
        swap_exe.real_started_at(1, process=factory)
    assert swap_exe.real_started_at(1, process=lambda pid: FakeProc(pid, created=42.5)) == 42.5


# ---------------------------------------------------------------------- [2 回目の比べ] 本体の番号・開始時刻・起動の時刻・状態・ジョブ・曲・起こす引数
def _second_read_mutation(w: World, how: str) -> None:
    """1 回目の読み取りの後・2 回目の前に、世界を 1 か所だけ変える。"""
    other_song = w.song.with_name("別の曲.mp3")
    other_song.write_bytes(b"mp3")

    def mutate() -> None:
        if how == "state_A_to_S":
            w.append(w.ev("select_accepted", select_id=1, was=None))              # A → S（010 の版の S。起こす引数はどちらも「なし」）
        elif how == "song_changed":
            w.append(w.ev("select_accepted", select_id=2, was="S", path=str(other_song)))
        elif how == "job_changed":
            w.make_result(job=2)
            w.append(w.ev("select_accepted", select_id=2, was="R"), w.ev("job_start", job=2), w.ev("state", job=2, to="B"),
                     w.ev("outcome", job=2, outcome="success", to="D", exit_code=0, message=None), w.ev("load_report", job=2, ok=True, to="R"))
        elif how == "started_changed":
            w.started[MAIN_PID] = MAIN_STARTED + 5                                 # 同じ番号で、開始時刻が違う（番号の使い回し）
        elif how == "app_start_changed":
            w.append(w.ev("app_start", pid=MAIN_PID))                              # 同じ番号の、新しい app_start（記録の起動の時刻が違う）
        elif how == "pid_changed":
            w.append(w.ev("app_start", pid=OLD_PID))
            w.running = [{"pid": OLD_PID, "exe": str(w.exe)}]
            w.started[OLD_PID] = MAIN_STARTED
        elif how == "args_changed":
            w.song.unlink()                                                        # S の曲のファイルが消えた → 起こす引数が --open から「なし」へ
        else:
            raise AssertionError(how)

    w.on_find.append(lambda n: mutate() if n == 2 else None)     # 2 回目の assess の最初（動いている物を探す前）


@pytest.mark.parametrize("how, first", [
    ("state_A_to_S", "A"), ("song_changed", "S_new"), ("job_changed", "R"), ("started_changed", "A"),
    ("app_start_changed", "A"), ("pid_changed", "A"), ("args_changed", "S_new"),
])
def test_second_read_comparison_stops_when_any_one_value_differs(w: World, how: str, first: str, capsys) -> None:  # noqa: ANN001
    """[2 回目の比べ] 世界を 1 か所変えた 7 通り（本体の番号の入れ替え・本体の開始時刻・起動の時刻・状態 A→S〔起こす引数は同じ「なし」〕・R のまま別の結果・曲の選び直し・
    曲のファイルが消えて引数が変わる）のどれでも、閉じず・作らず、終了コード 5（outcome changed_before_close）。注: 番号の入れ替えは起動の時刻も、曲・ジョブの変更は
    起こす引数も同時に変える（1 つだけ変えた比べではない）。値を 1 つずつ個別に変えて比べるのは test_second_read_comparison_fingerprint_covers_each_field（fingerprint の単体）、
    理由 note だけが変わる場合は test_second_read_comparison_stops_when_only_the_reason_for_no_song_changes。
    2 回目が B になる場合（順 7 の 2 回目）は test_screen_changed_between_reading_and_closing_stops。"""
    w.write_events(w.screen(first))
    if first == "R":
        w.make_result(job=1)
    _second_read_mutation(w, how)
    assert w.go() == 5 and w.acts() == []
    assert result_line(capsys.readouterr().out)["outcome"] == "changed_before_close"


def test_second_read_comparison_lets_an_identical_second_read_go_on(w: World) -> None:
    """[2 回目の比べ の境界] 1 回目と全部同じなら進む（取りこぼし側の対。同じ曲の選び直しも、状態・曲が同じなので進む）。"""
    w.write_events(w.screen("S_new"))
    w.on_read.append(lambda n: w.append(w.ev("select_accepted", select_id=2, was="S", path=str(w.song))) if n == 2 else None)
    assert w.go() == 0 and w.acts() == ["close", "build", "launch"]


def test_second_read_comparison_fingerprint_covers_each_field() -> None:
    """[2 回目の比べ] fingerprint の単体: 本体の番号・開始時刻・起動の時刻・状態・ジョブ・記録の曲と、Plan の全部（種類・引数・戻す曲・理由 note）の 1 つずつが、値に入っている
    （1 つ替えると別の値）。note も入る: 同じ状態・曲・ジョブでも、ファイルの検査結果が変われば理由が変わる（曲なしの理由が変わっても、引数は同じ「なし」のまま）。"""
    def make(**kw) -> swap_exe.Assessment:  # noqa: ANN003
        s = dict(pid=1, state="R", job=1, song="s", app_start_t="t")
        s.update({k: kw.pop(k) for k in list(kw) if k in s})
        plan = dict(kind="restore", args=["--restore", "x"], note=None, plan_song="s")
        plan.update({k: kw.pop(k) for k in list(kw) if k in plan})
        plan["song"] = plan.pop("plan_song")
        started = kw.pop("started", 1.0)
        return swap_exe.Assessment(None, "ok", screen=swap_exe.Screen(True, **s), plan=swap_exe.Plan(**plan), started=started)
    base = swap_exe.fingerprint(make())
    assert swap_exe.fingerprint(make()) == base
    for change in (dict(pid=2), dict(started=2.0), dict(app_start_t="u"), dict(state="S"), dict(job=2), dict(song="z"), dict(kind="open"), dict(args=["--open", "y"]),
                   dict(plan_song="z"), dict(note="曲が無い")):
        assert swap_exe.fingerprint(make(**change)) != base, change


def test_second_read_comparison_stops_when_only_the_reason_for_no_song_changes(w: World, capsys) -> None:  # noqa: ANN001
    """[2 回目の比べ・4] 状態 R・同じ番号のまま、曲なしにした理由だけが変わる（1 回目は結果のフォルダが無い〔no_folder〕・2 回目は meta.json が読めない〔meta_unreadable〕。
    どちらも起こす引数は「なし」）と、閉じず・作らず、終了コード 5。以前の Plan 全体の比べが止めていた場合。記録・状態・ジョブ・曲は変わらない。"""
    w.write_events(w.screen("R"))      # 結果のフォルダは無い → 1 回目の理由は no_folder

    def mutate(n: int) -> None:
        if n == 2:
            d = w.stems / "job1"
            d.mkdir()
            (d / "meta.json").write_text("{", encoding="utf-8")

    w.on_find.append(mutate)
    assert w.go() == 5 and w.acts() == []
    assert result_line(capsys.readouterr().out)["outcome"] == "changed_before_close"


def test_make_plan_for_R_keeps_the_song_that_check_result_returned(w: World) -> None:
    """[4] make_plan: 状態 R で結果を戻せるとき、Plan が check_result の返した曲を持つ（記録に曲が無い 010 の版の R でも）。曲なしにするときは曲を持たず、理由を持つ。
    S は記録の曲を持つ。見ていない物: 製品の restore の検査との一致（[10] の範囲の外）。"""
    w.make_result(job=1)
    screen = swap_exe.Screen(True, pid=MAIN_PID, state="R", job=1, song=None, app_start_t="t")
    plan = swap_exe.make_plan(screen, w.stems)
    assert (plan.kind, plan.song) == ("restore", str(w.song)) and plan.note is None
    broken = swap_exe.make_plan(swap_exe.Screen(True, pid=MAIN_PID, state="R", job=2, song=None, app_start_t="t"), w.stems)
    assert (broken.kind, broken.song) == ("none", None) and "no_folder" in broken.note
    opened = swap_exe.make_plan(swap_exe.Screen(True, pid=MAIN_PID, state="S", job=None, song=str(w.song), app_start_t="t"), w.stems)
    assert (opened.kind, opened.song) == ("open", str(w.song))


def test_screen_changed_between_reading_and_closing_stops(w: World, capsys) -> None:  # noqa: ANN001
    """[順 7 の 2 回目・E13] 見る物: 読んでから閉じるまでの間（2 回目の読み取りの時点）に、相手が分離を始めていた（2 回目の読みが B）とき、閉じず・作らず、終了コード 5
    （最初の読みは A）。閉じる直前にもう 1 度読む作りの確かめ。見ていない物: 2 回目の読み取りより後に押された分離（E13。守らない）。"""
    w.write_events(w.screen("A"))

    def flip(n: int) -> None:
        if n == 2:
            w.append(w.ev("job_start", job=1), w.ev("state", job=1, to="B"))

    w.on_read.append(flip)
    assert w.go() == 5 and w.acts() == []


# ---------------------------------------------------------------------- 作れなかった・起こせない（行 20・21・22）
def test_build_failure_stops_without_restoring_and_says_the_old_version_is_closed(w: World, capsys) -> None:  # noqa: ANN001
    """行 20（E11）: 作れなかった（build が 4）ときは、起こさず・戻そうとせず、終了コード 4。文は「前の版は閉じた。置き場の exe は壊れているかもしれない」。
    閉じる関数は 1 回だけ（閉じた後に作った）。"""
    w.write_events(w.screen("R"))
    w.make_result(job=1)
    w.build_rc = 4
    assert w.go() == 4 and w.acts() == ["close", "build"]
    cap = capsys.readouterr()
    assert "前の版は閉じた" in cap.err and "壊れているかもしれない" in cap.err
    assert result_line(cap.out)["outcome"] == "build_exit_4"


def test_build_stop_code_3_passes_through_without_starting(w: World) -> None:
    """行 20 の隣: 作る命令が 3（閉じた後に別の起動が割り込んだ）を返したら、そのまま 3。起こさない。"""
    w.write_events(w.screen("A"))
    w.build_rc = 3
    assert w.go() == 3 and w.acts() == ["close", "build"]


def test_start_not_confirmed_is_exit_7(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後] 行 21: 起こしたが、`[swap] start_wait_sec` の間、記録に起こした番号の app_start（とその後の window_loaded）が出ない → 終了コード 7。
    待った長さは偽の時計が start_wait_sec まで進んだ事で見る。SWAP_RESULT に launched_with（渡そうとした引数の種類）と note が出る。"""
    w.write_events(w.screen("A"))
    w.new_app_start = False
    assert w.go() == 7 and w.acts() == ["close", "build", "launch"]
    assert SWAP["start_wait_sec"] <= w.clock.t < SWAP["start_wait_sec"] + 1
    r = result_line(capsys.readouterr().out)
    assert r["outcome"] == "start_not_confirmed" and r["launched_with"] == "none" and r["note"] == ""


def test_launch_error_is_exit_7(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後の前] 行 21: 起こす関数が OSError で失敗したら、終了コード 7（作った後。何も戻さない）。SWAP_RESULT の launched_with は、渡そうとした種類
    （実際には渡せていない）。"""
    w.write_events(w.screen("R"))
    w.make_result(job=1)
    w.launch_error = OSError("boom")
    assert w.go() == 7
    r = result_line(capsys.readouterr().out)
    assert r["outcome"] == "launch_failed" and r["launched_with"] == "restore"


def test_a_window_that_rejects_the_restore_is_not_noticed_by_the_command(w: World) -> None:
    """[起こした後] 行 22: 起きた窓が --restore を断った（記録 restore_rejected が app_start・window_loaded の後に出る）後も、命令は気付かず終了 0
    （E13・E14 と同じ「守らない」の 1 つ。窓は A で起きる。製品の側の試験は B1。記録は台本が見る）。この試験は終了 0 だけを見る
    （起こす引数に --restore が渡る事は test_state_R_restores_the_result_folder が見る）。"""
    w.write_events(w.screen("R"))
    w.make_result(job=1)
    w.after_launch_events = [w.ev("restore_rejected", reason="invalid", path="x")]
    assert w.go() == 0


# ---------------------------------------------------------------------- [起こした後] 起こした番号の app_start と、その後ろの window_loaded
def _run_and_get_result(w: World, capsys) -> tuple[int, dict]:  # noqa: ANN001
    rc = w.go()
    return rc, result_line(capsys.readouterr().out)


def test_after_launch_needs_the_launched_pid_app_start_then_window_loaded(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後] 起こした番号の app_start のあとに window_loaded が出れば 0（swapped）。SWAP_RESULT の closed_pid・launched_pid・launched_with（状態 A なので none。restore の launched_with は test_launch_error_is_exit_7 が見る）。"""
    w.write_events(w.screen("A"))
    rc, r = _run_and_get_result(w, capsys)
    assert rc == 0 and (r["outcome"], r["closed_pid"], r["launched_pid"], r["launched_with"]) == ("swapped", MAIN_PID, NEW_PID, "none")


def test_after_launch_app_start_and_window_open_without_window_loaded_is_exit_7(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後] 起こした番号の app_start と window_open は出たが、window_loaded が出ない（窓を出す前に書く行だけ。起動が途中で失敗した形）→ 終了コード 7。
    window_open は証拠にならない。"""
    w.write_events(w.screen("A"))
    w.new_window_loaded = False
    rc, r = _run_and_get_result(w, capsys)
    assert rc == 7 and r["outcome"] == "start_not_confirmed"


def test_after_launch_another_pid_app_start_does_not_count(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後] 利用者がランチャーから起動した別の番号の app_start と window_loaded（起こした番号と違う）では 0 にならない → 終了コード 7（時刻の新しさは見ない）。"""
    w.write_events(w.screen("A"))
    w.launch_pid = 88888
    orig = w.deps
    def deps() -> swap_exe.Deps:
        d = orig()
        inner = d.launch
        def launch(exe, argv, env, cwd):  # noqa: ANN001, ANN202
            res = inner(exe, argv, env, cwd)
            return swap_exe.Launched(NEW_PID, res.breakaway)        # 命令は NEW_PID を起こしたつもり。記録には 88888 の起動が出た
        d.launch = launch
        return d
    w.deps = deps   # type: ignore[method-assign]
    rc, r = _run_and_get_result(w, capsys)
    assert rc == 7 and r["outcome"] == "start_not_confirmed" and r["launched_pid"] == NEW_PID


def test_after_launch_a_window_loaded_before_the_launched_app_start_does_not_count(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後] 起こした番号の app_start より前に在る window_loaded（古い起動の物）は数えない → 終了コード 7。"""
    w.write_events(w.screen("A"))
    w.new_window_loaded = False
    w.after_launch_events = []
    orig = w.deps
    def deps() -> swap_exe.Deps:
        d = orig()
        inner = d.launch
        def launch(exe, argv, env, cwd):  # noqa: ANN001, ANN202
            w.append(w.ev("window_loaded"))                         # 起こした番号の app_start より前の window_loaded
            return inner(exe, argv, env, cwd)
        d.launch = launch
        return d
    w.deps = deps   # type: ignore[method-assign]
    rc, r = _run_and_get_result(w, capsys)
    assert rc == 7 and r["outcome"] == "start_not_confirmed"


def test_after_launch_the_old_app_start_line_itself_does_not_count_even_with_the_same_pid(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後] 起こす前から在った行（相手の最後の起動の app_start と、その後ろの行）は、起こした番号が古い本体と同じ番号でも数えない。
    新しい行が出ないとき → 終了コード 7。"""
    w.write_events(w.screen("A"))
    w.launch_pid = MAIN_PID
    w.new_app_start = False
    assert w.go() == 7
    assert result_line(capsys.readouterr().out)["outcome"] == "start_not_confirmed"


def test_after_launch_new_lines_after_the_old_line_count_even_with_the_same_pid(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後 の境界] 起こした番号が古い本体と同じ番号でも、起こした後に足された app_start と window_loaded は数える → 0（取りこぼし側の対）。"""
    w.write_events(w.screen("A"))
    w.launch_pid = MAIN_PID
    rc, r = _run_and_get_result(w, capsys)
    assert rc == 0 and r["outcome"] == "swapped"


def test_after_launch_old_line_gone_by_rotation_before_the_new_app_start_reads_the_whole_file(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後 の境界・3] 起こす直前に測った大きさより、記録のファイルが小さくなっていたら（世代交代で新しいファイルに替わった）、頭から全部見る:
    起こした番号の app_start と window_loaded が新しいファイルに出れば 0。世代交代の前の記録は、上限に近い大きさ（ここでは、読み飛ばす行を 200 行足した大きさ）。"""
    w.write_events(w.screen("A") + [w.ev("progress_stage", job=0, stage="x", seq=i) for i in range(200)])
    deps = w.deps()
    inner = deps.launch
    def launch(exe, argv, env, cwd):  # noqa: ANN001, ANN202
        w.write_events([])                                          # 世代交代: 古い行が現行のファイルから消える
        return inner(exe, argv, env, cwd)
    deps.launch = launch
    assert swap_exe.main(["--dist", str(w.dist), "--data-root", str(w.root)], deps) == 0


def test_after_launch_rotation_between_app_start_and_window_loaded_is_exit_7(w: World, capsys) -> None:  # noqa: ANN001
    """[起こした後・3] 世代交代が、起こした番号の app_start と window_loaded の間に起きて、app_start が前の世代へ移ったとき（現行のファイルには window_loaded だけ）は、
    確かめられないので終了コード 7（起きたと言わない）。"""
    w.write_events(w.screen("A"))
    deps = w.deps()
    inner = deps.launch
    def launch(exe, argv, env, cwd):  # noqa: ANN001, ANN202
        res = inner(exe, argv, env, cwd)                            # app_start・window_open・window_loaded が書かれる
        w.write_events([w.ev("window_loaded")])                     # 世代交代: app_start より前の行が全部消え、後ろの行だけが残る
        return res
    deps.launch = launch
    assert swap_exe.main(["--dist", str(w.dist), "--data-root", str(w.root)], deps) == 7
    assert result_line(capsys.readouterr().out)["outcome"] == "start_not_confirmed"


@pytest.mark.parametrize("between", [
    [("app_start", {"pid": 88888})],                                  # 別の起動の行（別の番号）
    [("app_start", {"pid": NEW_PID + 1})],
    [("window_closed", {})], [("shutdown", {"starting": False, "job": None, "checked": "none"})],      # 終了の行
    [("app_error", {"error": "x"})], [("window_start_error", {"error": "x"})],                            # エラーの行
])
def test_after_launch_a_line_that_ends_the_launched_start_before_window_loaded_is_exit_7(w: World, between: list, capsys) -> None:  # noqa: ANN001
    """[起こした後・2・3] 起こした番号の app_start の後ろに、別の app_start・window_closed・shutdown・app_error・window_start_error（6 通り）のどれかが挟まると、
    その後ろの window_loaded は数えない → 終了コード 7（対象が窓を出さずに終わり、後から別の起動が窓まで進んだ形を含む）。"""
    w.write_events(w.screen("A"))
    w.new_window_loaded = False
    w.after_launch_events = [w.ev(name, **kw) for name, kw in between] + [w.ev("window_loaded")]
    rc, r = _run_and_get_result(w, capsys)
    assert rc == 7 and r["outcome"] == "start_not_confirmed"


def test_new_start_seen_unit_orders_and_pids(w: World) -> None:
    """[起こした後] new_start_seen の単体。記録のファイルを本当に書き、「起こす前から在った行（pre）」の大きさを測ってから「起こした後に足された行（post）」を足す。
    見る物: 起こした後に足された行の中の、起こした番号の app_start のあとの window_loaded だけが当たる。別の起動・終了・エラーの行を挟むと当たらない（5 種）・
    読めない行を挟むと当たらない（確かめられない側）・挟まずに別の行（window_open・server_start）が在っても当たる・起こす前から在った行は、番号と時刻が同じでも見ない
    （r5 の 3 回目 [2]: 同じ番号・同じ時刻の古い起動が 2 つ在って、その後ろに古い window_loaded が在っても当たらない）・起こした番号が古い本体と同じ番号でも、
    足された行なら当たる・ファイルが測った大きさより小さくなっていたら（世代交代）頭から見る（3 回目 [3]: 残った行の番号と時刻が古い起動と同じでも当たる）。"""
    def ev(name, **kw):  # noqa: ANN001, ANN003, ANN202
        return {"t": "x", "event": name, **kw}
    old_line = {"t": "T0", "event": "app_start", "pid": MAIN_PID}
    reuse = {"t": "T0", "event": "app_start", "pid": MAIN_PID}          # 古い行と同じ番号と時刻の行
    loaded = ev("window_loaded")
    start5 = ev("app_start", pid=5)
    bad = None                                                           # 読めない行（JSON でない 1 行として書く）

    def text(events: list) -> bytes:
        return "".join(("not json" if e is None else json.dumps(e)) + "\n" for e in events).encode("utf-8")

    def seen(pre: list, post: list, pid: int) -> bool:
        w.log_path.write_bytes(text(pre))
        mark = swap_exe.log_size(w.log_path)
        with w.log_path.open("ab") as fh:
            fh.write(text(post))
        return swap_exe.new_start_seen(w.log_path, mark, pid, swap_exe.Deps())

    cases = [
        ([old_line], [start5, loaded], True),
        ([old_line], [start5, ev("window_open"), ev("server_start"), loaded], True),
        ([old_line], [start5, ev("window_open")], False),                     # window_open は証拠にならない
        ([old_line], [start5], False),
        ([old_line], [loaded, start5], False),
        ([old_line], [ev("app_start", pid=6), loaded], False),
        ([start5, loaded, old_line], [], False),                              # 起こす前から在った行（番号が同じでも見ない）
        ([start5, loaded], [], False),
        ([old_line], [start5, bad, loaded], False),                           # 読めない行を挟む
        ([old_line], [bad, start5, loaded], True),                            # 読めない行が app_start より前（起動の外）
        ([old_line], [start5, ev("app_start", pid=6), loaded], False),
        ([old_line], [start5, ev("app_start", pid=6), start5, loaded], True),  # 5 がもう 1 度起きて、後ろに window_loaded
        ([old_line], [start5, ev("window_closed"), loaded], False),
        ([old_line], [start5, ev("shutdown"), loaded], False),
        ([old_line], [start5, ev("app_error"), loaded], False),
        ([old_line], [start5, ev("window_start_error"), loaded], False),
        ([old_line], [reuse, loaded], False),                                 # 起こした番号が違う（reuse の番号は MAIN_PID。起こした番号は 5）
        ([], [start5, loaded], True),                                         # 起こす前の記録が空
        ([old_line], [loaded], False),
        ([old_line], [], False),
        ([], [], False),
    ]
    for pre, post, expect in cases:
        assert seen(pre, post, 5) is expect, (pre, post)
    # 起こした番号が、古い本体と同じ番号（番号の使い回し）
    for pre, post, expect in (
        ([old_line], [reuse, loaded], True),                 # 足された行なら、番号と時刻が古い行と同じでも当たる
        ([old_line], [reuse], False),
        ([old_line, loaded], [], False),
        ([old_line, reuse, loaded], [], False),              # 3 回目 [2]: 古い起動が 2 つ（同じ番号・同じ時刻）と古い window_loaded。足された行が無いので当たらない
        ([old_line, reuse, loaded, ev("window_closed")], [], False),
    ):
        assert seen(pre, post, MAIN_PID) is expect, (pre, post)
    # 世代交代: 測った大きさより、ファイルが小さくなった → 頭から見る
    w.log_path.write_bytes(text([old_line] + [ev("progress_stage", seq=i) for i in range(50)]))
    mark = swap_exe.log_size(w.log_path)
    w.log_path.write_bytes(text([reuse, loaded]))            # 3 回目 [3]: 新しいファイルに残った行の番号と時刻が、古い起動と同じ
    assert swap_exe.new_start_seen(w.log_path, mark, MAIN_PID, swap_exe.Deps()) is True
    w.log_path.write_bytes(text([loaded]))                   # 起こした番号の app_start が前の世代へ移った
    assert swap_exe.new_start_seen(w.log_path, mark, MAIN_PID, swap_exe.Deps()) is False
    w.log_path.unlink()                                      # 記録が読めない
    assert swap_exe.new_start_seen(w.log_path, mark, MAIN_PID, swap_exe.Deps()) is False
    assert swap_exe.log_size(w.log_path) == 0                # 無いファイルの大きさは 0（＝頭から読む）


# ---------------------------------------------------------------------- 作る所を飛ばす指定（B2b の台本が使う）
def test_no_build_skips_the_build_and_still_closes_and_starts(w: World) -> None:
    """--no-build: 閉じて起こし直すだけ（作る関数が呼ばれない）。R なら --restore で起こす。"""
    w.write_events(w.screen("R"))
    folder = w.make_result(job=1)
    assert w.go("--no-build") == 0 and w.acts() == ["close", "launch"] and w.launch_args() == ["--restore", str(folder)]


def test_no_build_without_an_exe_stops_before_closing(w: World, capsys) -> None:  # noqa: ANN001
    """--no-build なのに置き場に exe が無いとき、起こし直せないので、閉じずに終了コード 2。"""
    w.write_events(w.screen("A"))
    w.exe.unlink()
    assert w.go("--no-build") == 2 and w.acts() == []
    assert "exe が無い" in capsys.readouterr().err


def test_without_data_root_the_launch_env_is_not_touched(w: World) -> None:
    """--data-root を渡さないとき、起こす exe の環境は変えない（None。exe が自分で根を決める）。書く根は decide_data_root を呼ぶ（試験は差し替え）。"""
    w.write_events(w.screen("A"))
    deps = w.deps()
    orig = swap_exe.stemplayer_exe.decide_data_root
    swap_exe.stemplayer_exe.decide_data_root = lambda *a, **k: w.root   # noqa: E731  置き場の名前だけ差し替える（本物の LOCALAPPDATA を読まない）
    try:
        assert swap_exe.main(["--dist", str(w.dist)], deps) == 0
    finally:
        swap_exe.stemplayer_exe.decide_data_root = orig
    assert next(c for c in w.calls if c[0] == "launch")[2] is None


# ---------------------------------------------------------------------- 実物の部品
# ---------------------------------------------------------------------- [閉じた後] 閉じる前に確かめた同じ処理（番号と開始時刻）で見る
def test_after_close_the_liveness_check_gets_the_pid_and_start_time_taken_before_closing(w: World) -> None:
    """[閉じた後] 終わったかの確かめに、閉じる前（順 5）に取った本体の番号と開始時刻が渡る（番号だけで見ない）。"""
    w.write_events(w.screen("A"))
    assert w.go() == 0
    assert w.alive_calls and set(w.alive_calls) == {(MAIN_PID, MAIN_STARTED)}


def test_after_close_a_check_that_cannot_be_made_counts_as_not_finished(w: World, capsys) -> None:  # noqa: ANN001
    """[閉じた後] 生存を確かめられない（権限で取れない）とき、終わったと決めず、時間切れで終了コード 6（作らない）。本物の real_is_alive と偽の psutil の物。"""
    w.write_events(w.screen("A"))
    deps = w.deps()
    deps.is_alive = lambda pid, started: swap_exe.real_is_alive(pid, started, process=lambda p: FakeProc(p, create_error=psutil.AccessDenied(p)))
    assert swap_exe.main(["--dist", str(w.dist), "--data-root", str(w.root)], deps) == 6
    assert w.acts() == ["close"] and SWAP["close_wait_sec"] <= w.clock.t < SWAP["close_wait_sec"] + 1
    assert result_line(capsys.readouterr().out)["outcome"] == "close_timeout"


@pytest.mark.parametrize("proc, expect", [
    (lambda p: FakeProc(p, created=5.0), True),                                       # 同じ番号・同じ開始時刻・動いている
    (lambda p: FakeProc(p, created=6.0), False),                                      # 同じ番号の、別の物（開始時刻が違う＝元の本体は終わった）
    (lambda p: FakeProc(p, created=5.0, running=False), False),                       # 終わった
    (lambda p: FakeProc(p, created=5.0, status=psutil.STATUS_ZOMBIE), False),         # ゾンビ
    (lambda p: FakeProc(p, create_error=psutil.NoSuchProcess(p)), False),             # もう無い
    (lambda p: FakeProc(p, create_error=psutil.AccessDenied(p)), True),               # 確かめられない → 終わっていない側
])
def test_after_close_real_is_alive_decides_by_pid_and_start_time(proc, expect: bool) -> None:  # noqa: ANN001
    """[閉じた後] real_is_alive: 開始時刻 5.0 の本体について、同じ物が動いている→True・開始時刻が違う・終わった・ゾンビ・もう無い→False・確かめられない→True（終わっていない側）。"""
    def factory(pid):  # noqa: ANN001, ANN202
        return proc(pid)
    assert swap_exe.real_is_alive(1, 5.0, process=factory) is expect


# ---------------------------------------------------------------------- 実物の部品
@pytest.mark.parametrize("text, expect", [
    ("StemPlayer", True), ("StemPlayer 0.1.0", True),                  # 010 の版の題・今の版の題
    ("StemPlayer foo", True), ("StemPlayer 0.1.0 beta", True), ("StemPlayer ", True),    # 名前＋空白＋（印で終わらない）任意の文字列も当たる（実装の範囲。バージョンの形は見ない）
    ("StemPlayer 0.1.0 selftest", False), ("StemPlayer selftest", False),    # 自己試験の窓（印で終わる）
    ("StemPlayerX", False), ("Other StemPlayer", False), ("", False), ("selftest", False),
])
def test_window_title_selection_by_name_prefix_and_selftest_suffix(text: str, expect: bool) -> None:
    """[順 9 の窓の選別・[11]] is_main_window_title: 「名前」か「名前＋空白＋任意の文字列」が当たる（バージョンの形は見ない。実装がそこまで絞らないので、その範囲を固定する）。
    自己試験の印で終わる題・名前に続く字が空白でない題・名前を含むだけの題・空の題は当たらない。印は app/main.py の SELFTEST_TITLE_SUFFIX と同じ物を使う。
    見ていない物: 本物の窓（EnumWindows）。"""
    assert swap_exe.is_main_window_title(text, TITLE) is expect
    assert swap_exe.is_main_window_title(app_main.window_title(None, app_main.SELFTEST_TITLE_SUFFIX), TITLE) is False
    assert swap_exe.is_main_window_title(app_main.window_title(), TITLE) is True


@needs_ping
def test_real_close_window_posts_nothing_to_a_process_without_windows(tmp_path) -> None:  # noqa: ANN001
    """見る物: 窓を持たない物（試験が起こした偽の ping）の番号を渡すと、送った数が 0。見ていない物: 窓の選別全体（別の番号の同じ題の窓・自己試験の窓は作らない。
    題の判定は test_window_title_selection_matches_only_the_main_window）・本物の窓へ WM_CLOSE が届く事（台本）。"""
    copy = tmp_path / "ping_copy.exe"
    shutil.copy(PING, copy)
    proc = subprocess.Popen([str(copy), "-n", "600", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        assert swap_exe.real_close_window(proc.pid, TITLE) == 0
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=30)


def test_real_launch_passes_args_and_env_and_does_not_wait(tmp_path) -> None:  # noqa: ANN001
    """見る物: 実物の起こし方が、引数と環境を渡し、待たずに返り（戻った時点で、起こした物が生きている）、breakaway が真偽値で返る事。
    眠るだけの python を起こして、書いた物を読む。見ていない物: 起こす指定（DETACHED_PROCESS など）は test_real_launch_asks_for_the_detached_flags、
    親が終わった後の生存・束（Job Object）から抜けて生き残る事は、報告書 E10・E16（外から見る）。"""
    out = tmp_path / "seen.json"
    script = tmp_path / "seen.py"
    script.write_text("import json, os, sys, time\nopen(sys.argv[1], 'w', encoding='utf-8').write(json.dumps({'argv': sys.argv[2:], 'root': os.environ.get('STEMPLAYER_DATA_ROOT')}))\ntime.sleep(60)\n", encoding="utf-8")
    env = {**os.environ, "STEMPLAYER_DATA_ROOT": str(tmp_path)}
    t0 = time.monotonic()
    launched = swap_exe.real_launch(Path(sys.executable), [str(script), str(out), "--restore", "X"], env, tmp_path)
    try:
        assert time.monotonic() - t0 < 30 and psutil.pid_exists(launched.pid)
        end = time.monotonic() + 30
        while not out.exists() and time.monotonic() < end:
            time.sleep(0.1)
        seen = json.loads(out.read_text(encoding="utf-8"))
        assert seen == {"argv": ["--restore", "X"], "root": str(tmp_path)}
        assert isinstance(launched.breakaway, bool)
    finally:
        psutil.Process(launched.pid).kill()


def test_real_launch_asks_for_the_detached_flags(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    """起こす指定を見る（偽の Popen に渡った creationflags）: 1 回目は DETACHED_PROCESS・CREATE_NEW_PROCESS_GROUP・CREATE_BREAKAWAY_FROM_JOB の 3 つ全部（breakaway=True）。
    束が抜けを許さず ERROR_ACCESS_DENIED で断られたときだけ、BREAKAWAY を外した 2 回目（DETACHED_PROCESS・CREATE_NEW_PROCESS_GROUP は付けたまま。breakaway=False）。
    ほかの OSError は握らずに上げる。フラグを外す変更で落ちる。見ていない物: 本物の起動・束から実際に抜ける事。"""
    seen: list[int] = []

    class Fake:
        pid = 4242

    def popen_ok(cmd, creationflags=0, **kw):  # noqa: ANN001, ANN003, ANN202
        seen.append(creationflags)
        return Fake()

    monkeypatch.setattr(swap_exe.subprocess, "Popen", popen_ok)
    got = swap_exe.real_launch(tmp_path / "x.exe", [], None, tmp_path)
    need = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
    assert (got.pid, got.breakaway, seen) == (4242, True, [need])

    seen.clear()
    calls = {"n": 0}

    def popen_denied_once(cmd, creationflags=0, **kw):  # noqa: ANN001, ANN003, ANN202
        calls["n"] += 1
        seen.append(creationflags)
        if calls["n"] == 1:
            err = OSError("denied")
            err.winerror = swap_exe.ERROR_ACCESS_DENIED   # type: ignore[attr-defined]
            raise err
        return Fake()

    monkeypatch.setattr(swap_exe.subprocess, "Popen", popen_denied_once)
    got = swap_exe.real_launch(tmp_path / "x.exe", [], None, tmp_path)
    assert (got.breakaway, seen) == (False, [need, subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP])

    def popen_other(cmd, creationflags=0, **kw):  # noqa: ANN001, ANN003, ANN202
        raise OSError("other")

    monkeypatch.setattr(swap_exe.subprocess, "Popen", popen_other)
    with pytest.raises(OSError):
        swap_exe.real_launch(tmp_path / "x.exe", [], None, tmp_path)


def test_swap_settings_exist_and_are_marked_as_provisional() -> None:
    """見る物: 設定 `[swap]` に、待つ 2 つの時間があり、数が正で、設定のファイルの注釈に札（【仮置き】）と根拠（実測）が付いている事。見ていない物: 値の妥当性。"""
    assert SWAP["close_wait_sec"] > 0 and SWAP["start_wait_sec"] > 0
    text = (REPO / "config" / "default.toml").read_text(encoding="utf-8")
    section = text.split("[swap]", 1)[1].split("\n[", 1)[0]
    for key in ("close_wait_sec", "start_wait_sec"):
        line = next(ln for ln in section.splitlines() if ln.startswith(key))
        assert "【仮置き】" in line and "実測" in line and "見直しの合図" in line


def test_the_unprotected_cases_are_written_in_the_command_doc() -> None:
    """受け入れ条件 14（命令の頭の説明）: E13・E14 で「守らない」とした場合（2 回目の読み取りより後に押された分離・書かれなかった記録の行）と、
    「利用者が操作していない時にだけ回す」が、頭の説明に書いてある事。語の有無だけを見る（意味は読んで確かめる）。README は tests/test_readme_exe.py。"""
    doc = swap_exe.__doc__
    for phrase in ("利用者が操作していない時", "守らない", "分離を押した場合", "記録の行が書かれなかった場合", "cache_hit"):
        assert phrase in doc, phrase


def test_tool_source_reads_the_two_waits_from_settings_and_passes_no_number_to_wait_until() -> None:
    """見る物: 命令のソースに、待つ 2 つの時間を設定から読む表記がある事と、wait_until へ数字を直に渡す表記（`wait_until(..., 数字, deps)` の 1 行形）が無い事だけ。
    見ていない物: 全部のマジックナンバー・パスの直書き（0x0010 などの Win32 の定めは、根拠つきで書いてある）・別の書き方の待ち。"""
    src = (TOOLS / "swap_exe.py").read_text(encoding="utf-8")
    assert 'config.load()["swap"]["close_wait_sec"]' in src and 'config.load()["swap"]["start_wait_sec"]' in src
    assert not re.search(r"wait_until\([^\n]*,\s*\d+(\.\d+)?\s*,\s*deps\)", src)   # wait_until に数字を直に渡していない
