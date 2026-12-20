"""子の始まり方と終わり方（計画 §1-4「子の側の決まり」・§4-1 の test_child_*）。本物の子を起こす。

入力には存在しないファイルを渡す。「始めてよい」を受けた後は、読み取りの失敗で早く終わる（分離は回らない）。
"""
import json
import time

import psutil

import support
from stemcore import config, errors

EXIT_NO_GO = 3  # 計画 §1-4。親との約束の終了コード


def tree_pids(root_pid):
    root = psutil.Process(root_pid)
    return [root.pid] + [c.pid for c in root.children(recursive=True)]


def wait_ready(cp):
    deadline = time.monotonic() + support.tcfg()["cli_wait_sec"]
    while True:
        ln = cp.get_line(deadline - time.monotonic())
        assert ln is not None, "「用意できた」が出る前に出力が閉じた"
        if support._is_ready(ln):
            return ln


def alive(pids):
    return [p for p in pids if psutil.pid_exists(p)]


def test_child_waits_for_go(tmp_path):
    """「用意できた」の後、「始めてよい」を送るまで、子が ffmpeg もモデルも起こさない。"""
    out = tmp_path / "out"
    cp = support.CliProc(["separate", "--in", str(tmp_path / "none.mp3"), "--out", str(out), "--job", "5"])
    try:
        wait_ready(cp)
        time.sleep(support.tcfg()["go_wait_observe_sec"])
        procs = [psutil.Process(p) for p in tree_pids(cp.proc.pid)]
        names = [p.name().lower() for p in procs]
        assert not any("ffmpeg" in n for n in names), names  # ffmpeg を起こしていない
        for p in procs:
            try:
                assert not [f.path for f in p.open_files() if f.path.endswith(".th")]  # 重みを開いていない
            except psutil.AccessDenied:
                pass
        assert cp.proc.poll() is None  # 待っている
        assert cp.lines.empty()  # 「用意できた」の後、何も出していない（prepare も出ない）
        assert not out.exists()  # 結果のフォルダも作っていない

        # 対照: 「始めてよい」を送ると動き出す（上の観察が空振りでない証拠）。存在しない入力なので読み取りで失敗して終わる
        cp.send_go()
        notices = []
        while True:
            ln = cp.get_line(support.tcfg()["cli_wait_sec"])
            if ln is None:
                break
            notices.append(json.loads(ln))
        assert [n["stage"] for n in notices][:1] == ["prepare"]
        assert notices[-1]["code"] == errors.DECODE_FAILED
        assert cp.proc.wait(timeout=support.tcfg()["cli_wait_sec"]) == 1
    finally:
        cp.close_stdin()
        if cp.proc.poll() is None:
            for p in tree_pids(cp.proc.pid):
                try:
                    psutil.Process(p).kill()
                except psutil.NoSuchProcess:
                    pass


def test_child_exits_without_go(tmp_path):
    """「始めてよい」を送らずに標準入力を閉じると、子（中継と本物）が 5 秒以内に消え、終了コード 3。"""
    limit = config.load()["process"]["exit_wait_sec"]
    cp = support.CliProc(["separate", "--in", str(tmp_path / "none.mp3"), "--out", str(tmp_path / "out"),
                          "--job", "6"])
    pids = []
    try:
        wait_ready(cp)
        pids = tree_pids(cp.proc.pid)
        cp.close_stdin()
        t0 = time.monotonic()
        rc = cp.proc.wait(timeout=limit)
        deadline = t0 + limit
        while alive(pids) and time.monotonic() < deadline:
            time.sleep(support.tcfg()["listener_poll_sec"])
        assert rc == EXIT_NO_GO
        assert alive(pids) == []  # 中継も本物も消えた
        assert not (tmp_path / "out").exists()
    finally:
        for p in alive(pids):
            try:
                psutil.Process(p).kill()
            except psutil.NoSuchProcess:
                pass
