"""音量と再生位置の保存・復元（P2-5 段 E）: 本物どうしを組んだ通しの試験。

なぜ: 段ごとの試験は、相手を模型にしている（画面の試験は親が模型・親の試験は画面が居ない）。模型どうしで通っても、
本物をつなぐと、返事の形・項目の名前・送る値の範囲が食い違って、何も復元されない事がありうる。そこで本物をつなぐ:

- 本物: `AppServer`（127.0.0.1 の空きポート）・`MemoryStore`（tmp_path の memory.json）・`ui_core.js`（node。本物の fetch・本物の時計で、親へ本物の HTTP）・
  親の JobManager が `report_load` で D→R に進む道（画面が load_report を POST する）
- 模型: 音の部品（FakeMixer。窓も音も無い node では本物は動かない）・読み込み（置いた WAV の frames と sampleRate を返すだけ）・
  分離の子（分離は回さず、結果のフォルダに本物の WAV と meta.json を置く）

node の台本は tests/web_js/run_memory_assembled.cjs。node は node_guard の入口（メモリの上限つき）で、別の係（スレッド）から起こす。
親との段ごとの同期は、out フォルダのファイル（snap_<段>.json・go_<段>・abort）。製品のコードは変えない。
変異（STEMPLAYER_CORE_PATH で ui_core.js の写しへ差し替える・親の関数の差し替え）で、この通しが落ちる事も確かめる。
本物の %LOCALAPPDATA%・リポの直下には書かない（書く根は tmp_path）。
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
import wave
from pathlib import Path

import pytest

import node_guard
from app.jobs import STATE_D
from app.memory import MemoryStore
from app.server import AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config, i18n
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_server_memory import _enter, _fingerprint

REPO = Path(__file__).resolve().parent.parent
JS_DIR = Path(__file__).resolve().parent / "web_js"
RUNNER = JS_DIR / "run_memory_assembled.cjs"
CORE_JS = REPO / "app" / "web" / "ui_core.js"

# --- 数字の札（受け入れ条件・試験の量に効く数だけ。この試験の中の 1 か所に置く）---
# 旧仕様なら保存位置（10 秒）を復元できる曲の長さにする。
RATE = 8000
SECONDS = 20
POS_SEC = 10
POS_FRAME = POS_SEC * RATE
# 芯の問い合わせ間隔・保存のまとめる待ち: 本物の時計で待つので、本番（0.25 秒・0.5 秒）より短くして試験を速くする。【根拠】芯の設定で渡せる値（ui_core.js DEFAULTS）。合否の意味は変えない
POLL_SEC = 0.05
DEBOUNCE_SEC = 0.05
# 「余計な保存が出ない」を見る間の待ち（条件では待てない・負の確認）。まとめる待ちの 8 倍。【仮置き】見直しの合図: 余計な保存を見逃す変異が出たら延ばす
QUIET_SEC = DEBOUNCE_SEC * 8
# 1 回の条件待ちの上限（秒）。通常は 1 秒未満。決まらなければ失敗（待ち続けない）。【根拠】[tests] web_node_timeout_sec（120 秒）より十分短く、全体 30 秒以内の見込みに収める
WAIT_LIMIT_SEC = 15
PY_WAIT_LIMIT_SEC = WAIT_LIMIT_SEC + 5     # 親の側は、node の側の上限が先に来てエラーを書く時間を足す
WAIT_POLL_SEC = 0.02                       # 親がファイルを見る間隔（合否には効かない）
NODE_DEADLINE_SEC = 60                     # node 1 回の寿命の上限（親が落ちても残らない）
JOIN_SEC = 10                              # node の係を止めるのを待つ上限
REFUSE_TIMEOUT_SEC = 1                     # 止めた口へつなぎに行って断られるのを待つ上限

X_SHA = hashlib.sha256(b"song-x").hexdigest()
Y_SHA = hashlib.sha256(b"song-y").hexdigest()
PARTS = ("vocals", "drums", "bass", "other")
ONE = {p: 1.0 for p in PARTS}
NONE_MUTED = {p: False for p in PARTS}


class StoryFail(AssertionError):
    """通しの筋の主張が外れた（label は段）。変異は、この例外で落ちる事を期待する。"""

    def __init__(self, label: str, detail: str = "") -> None:
        super().__init__(f"[{label}] {detail}")
        self.label = label


class StoryTimeout(AssertionError):
    """条件が決まらなかった・node が異常終了した。変異が落ちた理由としては認めない（筋の主張が外れたのではない）。"""


def check(cond: object, label: str, detail: str = "") -> None:
    if not cond:
        raise StoryFail(label, detail)


def _write_wav(path: Path, marker: int) -> None:
    body = bytearray(SECONDS * RATE * 2)
    body[0] = marker & 0xFF   # 4 本・3 曲で中身を違えて、指紋の比べに意味を持たせる
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(body))


def _put_result(tmp_path: Path, job: int, sha: str) -> Path:
    """分離の結果のフォルダ（本物の WAV 4 本と meta.json）。分離は回さない。"""
    out = tmp_path / "stems" / f"job{job}"
    out.mkdir(parents=True, exist_ok=True)
    for i, n in enumerate(STEM_NAMES):
        _write_wav(stem_path(out, n), job * 10 + i)
    (out / META_NAME).write_text(json.dumps({"job": job, "source": {"path": f"C:/music/song{job}.mp3", "sha256": sha}}), encoding="utf-8")
    return out


def _wav_info(folder: Path) -> tuple[int, int]:
    """置いた WAV の (サンプルレート, フレーム数)。4 本が同じである事も確かめる。"""
    infos = set()
    for n in STEM_NAMES:
        with wave.open(str(stem_path(folder, n)), "rb") as w:
            infos.add((w.getframerate(), w.getnframes()))
    assert len(infos) == 1, infos
    return infos.pop()


def _approx(a: float, b: float) -> bool:
    return abs(a - b) < 1e-9


class Runner:
    """node の台本 1 回分。別の係（スレッド）で node_guard.run_node を回し、親の側は段ごとの snap を待って調べる。"""

    def __init__(self, story: "Story", tag: str, srv: AppServer, steps: list[dict]) -> None:
        self.tag = tag
        self.dir = story.tmp / "node" / tag
        self.out = self.dir / "out"
        self.out.mkdir(parents=True, exist_ok=True)
        folder = story.dirs[1]
        rate, frames = _wav_info(folder)
        scenario = {
            "base": srv.base_url, "rate": rate, "frames": frames, "out": str(self.out), "steps": steps,
            "realMixer": tag.startswith("section-"),
            "waitLimitSec": WAIT_LIMIT_SEC, "pollMs": int(WAIT_POLL_SEC * 1000), "deadlineSec": NODE_DEADLINE_SEC,
            "config": {"pollIntervalSec": POLL_SEC, "memoryDebounceSec": DEBOUNCE_SEC,
                       "gainCurvePower": config.load()["web"]["gain_curve_power"]},
        }
        self.scenario_file = self.dir / "scenario.json"
        self.scenario_file.write_text(json.dumps(scenario), encoding="utf-8")
        self.node = self_node()    # skip は主の係で（node の係の中では呼ばない）
        self.env = dict(os.environ, STEMPLAYER_CATALOG_JSON=str(story.catalog_file), **story.env_extra)
        self.result: dict = {}
        self.thread = threading.Thread(target=self._run, name=f"node-{tag}", daemon=True)

    def _run(self) -> None:
        try:
            self.result["p"] = node_guard.run_node(
                [self.node, str(RUNNER), str(self.scenario_file)], capture_output=True, text=True, encoding="utf-8",
                env=self.env, timeout=NODE_DEADLINE_SEC + JOIN_SEC, cwd=str(REPO))
        except BaseException as e:  # noqa: BLE001  係の中の例外は、親の側で見せる
            self.result["exc"] = e

    def start(self) -> None:
        self.thread.start()

    def _tails(self) -> str:
        p = self.result.get("p")
        if p is not None:
            return f"\nreturncode={p.returncode}\nstdout: {(p.stdout or '')[-1500:]}\nstderr: {(p.stderr or '')[-1500:]}"
        return f"\nexc={self.result.get('exc')!r}"

    def snap(self, name: str) -> dict:
        f = self.out / f"snap_{name}.json"
        t_end = time.monotonic() + PY_WAIT_LIMIT_SEC
        while True:
            if f.exists():
                data = json.loads(f.read_text(encoding="utf-8"))
                if "error" in data:
                    raise StoryTimeout(f"[{self.tag}/{name}] node: {data['error']} warns={data.get('warns')} saves={data.get('saves')} "
                                       f"lastState={data.get('lastState')}")
                return data
            if not self.thread.is_alive() and not f.exists():
                raise StoryTimeout(f"[{self.tag}/{name}] node が snap を書かずに終わった{self._tails()}")
            if time.monotonic() > t_end:
                raise StoryTimeout(f"[{self.tag}/{name}] snap が {PY_WAIT_LIMIT_SEC} 秒たっても来ない")
            time.sleep(WAIT_POLL_SEC)

    def go(self, name: str) -> None:
        (self.out / f"go_{name}").write_text("go", encoding="utf-8")

    def finish(self) -> None:
        self.thread.join(PY_WAIT_LIMIT_SEC)
        if self.thread.is_alive():
            raise StoryTimeout(f"[{self.tag}] node が終わらない")
        p = self.result.get("p")
        if p is None or p.returncode != 0 or not (self.out / "done").exists():
            raise StoryTimeout(f"[{self.tag}] node が正常に終わらなかった{self._tails()}")

    def abort(self) -> None:
        """失敗した時の後始末: node に終わるよう伝え、係を止める。"""
        (self.out / "abort").write_text("x", encoding="utf-8")
        self.thread.join(JOIN_SEC)


def self_node() -> str:
    import shutil

    exe = shutil.which("node")
    if exe is None:
        pytest.skip("node が無い。組んだ通しは未実施")
    return exe


def _after_set_source(calls: list) -> list:
    idx = -1
    for i, c in enumerate(calls):
        if c[0] == "setSource":
            idx = i
    return calls[idx + 1:]


def _before_set_source(calls: list) -> list:
    idx = len(calls)
    for i, c in enumerate(calls):
        if c[0] == "setSource":
            idx = i
    return calls[:idx]


class Story:
    def __init__(self, tmp_path: Path, kit_, env_extra: dict) -> None:  # noqa: ANN001
        self.tmp = tmp_path
        self.kit = kit_
        self.env_extra = env_extra
        self.mem_path = tmp_path / "data" / "memory.json"
        self.catalog_file = tmp_path / "catalog.json"
        self.catalog_file.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
        self.dirs = {1: _put_result(tmp_path, 1, X_SHA), 2: _put_result(tmp_path, 2, Y_SHA), 3: _put_result(tmp_path, 3, X_SHA)}
        self.servers: list[tuple[AppServer, int]] = []
        self.runners: list[Runner] = []
        self.curve = config.load()["web"]["gain_curve_power"]

    # ---- 親 ----
    def new_parent(self):  # noqa: ANN201
        m = self.kit.manager()
        web = self.tmp / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
        store = MemoryStore(self.mem_path, 200, m.log)
        srv = AppServer(m, web_dir=web, memory=store)
        srv.start()
        self.servers.append((srv, srv.port))
        return m, srv

    def open_song(self, m, job: int, name: str) -> None:  # noqa: ANN001
        """分離の結果を、D（読み込み中）の状態で出す。曲の名前（画面の題）は name。D→R は、画面が load_report を POST して親が進める。"""
        _enter(m, self.dirs[job], job, STATE_D)
        with m.lock:
            m.selected_path = self.tmp / "songs" / f"{name}.mp3"

    def stop_parent(self, srv: AppServer) -> None:
        port = srv.port
        srv.stop()
        self.assert_refused(port)
        self.servers = [(s, p) for s, p in self.servers if s is not srv]

    @staticmethod
    def assert_refused(port: int) -> None:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=REFUSE_TIMEOUT_SEC).close()
        except OSError:
            return
        raise AssertionError(f"止めたはずの口 {port} がまだ聞いている")

    def mem(self) -> dict:
        return json.loads(self.mem_path.read_text(encoding="utf-8"))

    def runner(self, tag: str, srv: AppServer, steps: list[dict]) -> Runner:
        r = Runner(self, tag, srv, steps)
        self.runners.append(r)
        r.start()
        return r

    def close(self) -> None:
        for r in self.runners:
            if r.thread.is_alive():
                r.abort()
        for srv, port in list(self.servers):
            srv.stop()
            self.assert_refused(port)
        self.servers = []
        for r in self.runners:
            assert not r.thread.is_alive(), f"node の係が残っている: {r.tag}"

    # ---- 共通の確かめ ----
    def check_defaults(self, snap: dict, label: str, *, master: float = 1.0, repeat: bool = False) -> None:
        v = snap["view"]
        check(v["screen"] == "main" and v["transport"] == "stopped", label, f"view={v}")
        check(v["gains"] == ONE and v["muted"] == NONE_MUTED, label, f"gains/muted が既定でない: {v}")
        check(_approx(v["master"], master) and v["repeat"] is repeat, label, f"好みが違う: {v}")
        check(not any(c[0] == "seek" for c in snap["calls"]), label, f"seek が呼ばれた: {snap['calls']}")

    def check_restored_x(self, snap: dict, label: str) -> None:
        v = snap["view"]
        check(v["screen"] == "main" and v["transport"] == "stopped", label, f"view={v}")
        check(v["gains"] == {**ONE, "vocals": 0.3}, label, f"音量が前の値でない: {v['gains']}")
        check(v["muted"] == {**NONE_MUTED, "drums": True}, label, f"ミュートが前の値でない: {v['muted']}")
        check(_approx(v["master"], 1.5) and v["repeat"] is True, label, f"全体の音量・Repeat が前の値でない: {v}")
        calls = snap["calls"]
        check(not any(c[0] == "play" for c in calls), label, f"play が呼ばれた: {calls}")
        after = _after_set_source(calls)
        amp = {c[1]: c[2] for c in after if c[0] == "setGain"}
        want = {"vocals": 0.3 ** self.curve, "drums": 0.0, "bass": 1.0, "other": 1.0}
        check(set(amp) == set(want) and all(_approx(amp[p], want[p]) for p in want), label, f"部品が受けた音量（曲線を通した値）が違う: {amp} / 期待 {want}")
        check(snap["mixer"] is not None and _approx(snap["mixer"]["pos"], 0), label, f"開始位置が頭でない: {snap['mixer']}")

    # ---- 筋 ----
    def run(self) -> None:
        before = {j: _fingerprint(d) for j, d in self.dirs.items()}
        check(all(len(v) == 5 for v in before.values()), "7-fingerprint", f"指紋の対象が 5 ファイル（WAV 4 本と meta.json）でない: {before}")

        # ===== 実行 1: 筋 1・2 =====
        m1, srv1 = self.new_parent()
        self.open_song(m1, 1, "song")
        r1 = self.runner("run1", srv1, [
            {"name": "s1_open", "wait": {"job": 1}, "quietSec": QUIET_SEC, "gate": True},
            {"name": "s2_change", "ops": [["setGain", "vocals", 0.3], ["toggleMute", "drums"], ["setMasterGain", 1.5],
                                          ["setRepeat", True], ["seekSeconds", POS_SEC]], "waitSaves": 1, "quietSec": QUIET_SEC},
        ])
        s1 = r1.snap("s1_open")
        check(s1["view"]["name"] == "song" and s1["view"]["job"] == 1, "1-open", f"曲の名前・番号が違う: {s1['view']}")
        self.check_defaults(s1, "1-open")
        check(s1["warns"] == [], "1-open", f"警告が出た: {s1['warns']}")
        check(s1["saves"] == [], "1-open", f"開いただけで保存の頼みが出た: {s1['saves']}")
        mem = s1["lastState"]["memory"]
        check(mem == {"key": X_SHA, "prefs": {}, "song": None}, "1-open", f"親の返事の memory が違う: {mem}")
        check((not self.mem_path.exists()) or X_SHA not in self.mem().get("songs", {}), "1-open", "開いただけで memory.json に曲の記録ができた")
        r1.go("s1_open")

        s2 = r1.snap("s2_change")
        check(s2["warns"] == [], "2-save", f"警告が出た: {s2['warns']}")
        check(len(s2["saves"]) == 1, "2-save", f"保存の頼みが 1 回でない: {s2['saves']}")
        body = {k: v for k, v in s2["saves"][0]["req"].items() if k != "order"}   # 通し番号は test_memory_section.py が見る
        want_song = {"gains": {**ONE, "vocals": 0.3}, "muted": {**NONE_MUTED, "drums": True}, "position_frame": POS_FRAME}
        check(body == {"key": X_SHA, "song": want_song, "prefs": {"master": 1.5, "repeat": True, "repeat_mode": "one"}}, "2-save", f"送った中身が違う: {body}")
        check(s2["saves"][0]["status"] == 200 and s2["saves"][0]["res"] == {"accepted": True}, "2-save", f"親の返事が違う: {s2['saves'][0]}")
        r1.finish()
        mem_after_s2 = self.mem()
        print("MEMORY_JSON_AFTER_STEP2", json.dumps(mem_after_s2, ensure_ascii=False, sort_keys=True))
        check(mem_after_s2 == {"version": 1, "prefs": {"master": 1.5, "repeat": True, "repeat_mode": "one"},
                               "songs": {X_SHA: {**want_song, "seq": 1}}, "seq": 1}, "2-save", f"memory.json の中身が違う: {mem_after_s2}")
        self.stop_parent(srv1)

        # ===== 実行 2: 筋 3・4・5（親を作り直す = 起こし直しの模型。書く根は同じ）=====
        m2, srv2 = self.new_parent()
        self.open_song(m2, 1, "song")
        r2 = self.runner("run2", srv2, [
            {"name": "s3_restore", "wait": {"job": 1}, "quietSec": QUIET_SEC, "gate": True},
            {"name": "s4_open_y", "wait": {"job": 2}, "quietSec": QUIET_SEC, "gate": True},
            {"name": "s4_change_y", "ops": [["setGain", "bass", 0.6]], "waitSaves": 1, "quietSec": QUIET_SEC, "gate": True},
            {"name": "s5_open_xcopy", "wait": {"job": 3}, "quietSec": QUIET_SEC},
        ])
        s3 = r2.snap("s3_restore")
        check(s3["view"]["name"] == "song", "3-restore", f"曲の名前が違う: {s3['view']}")
        check(s3["warns"] == [], "3-restore", f"警告が出た: {s3['warns']}")
        mem = s3["lastState"]["memory"]
        check(mem == {"key": X_SHA, "prefs": {"master": 1.5, "repeat": True, "repeat_mode": "one"}, "song": {**want_song, "seq": 1}}, "3-restore", f"親の返事の memory が違う: {mem}")
        self.check_restored_x(s3, "3-restore")
        before_calls = _before_set_source(s3["calls"])
        check(["setMasterGain", 1.5] in before_calls and ["setRepeat", True] in before_calls, "3-restore", f"部品へ全体の音量・Repeat が渡っていない: {before_calls}")
        check(s3["saves"] == [], "3-restore", f"復元しただけで保存の頼みが出た: {s3['saves']}")
        check(self.mem() == mem_after_s2, "3-restore", "復元しただけで memory.json が変わった")
        self.open_song(m2, 2, "song")     # 同じ名前・中身が違う曲 Y
        r2.go("s3_restore")

        s4a = r2.snap("s4_open_y")
        check(s4a["view"]["name"] == "song" and s4a["view"]["job"] == 2, "4-y", f"Y が同じ名前で開いていない: {s4a['view']}")
        check(s4a["warns"] == [], "4-y", f"警告が出た: {s4a['warns']}")
        self.check_defaults(s4a, "4-y", master=1.5, repeat=True)
        check(s4a["mixer"] is not None and all(_approx(s4a["mixer"]["gains"][p], 1.0) for p in PARTS) and _approx(s4a["mixer"]["pos"], 0), "4-y",
              f"部品の音量・位置が 100%・頭でない: {s4a['mixer']}")
        mem = s4a["lastState"]["memory"]
        check(mem == {"key": Y_SHA, "prefs": {"master": 1.5, "repeat": True, "repeat_mode": "one"}, "song": None}, "4-y", f"Y の memory が違う（X の値が付いた?）: {mem}")
        check(s4a["saves"] == [], "4-y", f"Y を開いただけで保存の頼みが出た: {s4a['saves']}")
        check(self.mem() == mem_after_s2, "4-y", "Y を開いた事で memory.json（X の記録）が変わった")
        r2.go("s4_open_y")

        s4b = r2.snap("s4_change_y")
        check(len(s4b["saves"]) == 1, "4-y", f"Y の変更の保存が 1 回でない: {s4b['saves']}")
        y_song = {"gains": {**ONE, "bass": 0.6}, "muted": NONE_MUTED, "position_frame": 0}
        check({k: v for k, v in s4b["saves"][0]["req"].items() if k != "order"} == {"key": Y_SHA, "song": y_song}, "4-y", f"Y の保存の中身が違う: {s4b['saves'][0]['req']}")
        mem_s4 = self.mem()
        check(mem_s4["songs"][X_SHA] == mem_after_s2["songs"][X_SHA], "4-y", f"X の記録が変わった: {mem_s4['songs'][X_SHA]}")
        check(mem_s4["songs"].get(Y_SHA) == {**y_song, "seq": 2}, "4-y", f"Y の記録が違う: {mem_s4['songs'].get(Y_SHA)}")
        check(mem_s4["prefs"] == {"master": 1.5, "repeat": True, "repeat_mode": "one"} and set(mem_s4["songs"]) == {X_SHA, Y_SHA}, "4-y", f"好み・曲の一覧が違う: {mem_s4}")
        self.open_song(m2, 3, "copy of song")     # 同じ中身・名前が違う曲 X'
        r2.go("s4_change_y")

        s5 = r2.snap("s5_open_xcopy")
        check(s5["view"]["name"] == "copy of song" and s5["view"]["job"] == 3, "5-xcopy", f"X' の名前・番号が違う: {s5['view']}")
        check(s5["warns"] == [], "5-xcopy", f"警告が出た: {s5['warns']}")
        mem = s5["lastState"]["memory"]
        check(mem["key"] == X_SHA and mem["song"] == {**want_song, "seq": 1}, "5-xcopy", f"X' の memory が違う: {mem}")
        self.check_restored_x(s5, "5-xcopy")
        check(len(s5["saves"]) == 1, "5-xcopy", f"X' を開いて余計な保存が出た: {s5['saves']}")
        check(self.mem() == mem_s4, "5-xcopy", "X' を開いた事で memory.json が変わった")
        r2.finish()
        self.stop_parent(srv2)

        # ===== 実行 3: 筋 6（memory.json を途中で切る → 親を作り直す）=====
        raw = self.mem_path.read_bytes()
        self.mem_path.write_bytes(raw[: len(raw) // 2])
        try:
            json.loads(self.mem_path.read_text(encoding="utf-8"))
            broken = False
        except ValueError:
            broken = True
        check(broken, "6-broken", "壊したつもりの memory.json がまだ JSON として読める")
        m3, srv3 = self.new_parent()
        self.open_song(m3, 1, "song")
        r3 = self.runner("run3", srv3, [
            {"name": "s6_open", "wait": {"job": 1}, "quietSec": QUIET_SEC},
            {"name": "s6_change", "ops": [["setGain", "vocals", 0.5]], "waitSaves": 1, "quietSec": QUIET_SEC},
        ])
        s6a = r3.snap("s6_open")
        check(s6a["warns"] == [], "6-broken", f"警告が出た: {s6a['warns']}")
        self.check_defaults(s6a, "6-broken")
        mem = s6a["lastState"]["memory"]
        check(mem == {"key": X_SHA, "prefs": {}, "song": None}, "6-broken", f"壊れた保存で memory が保存なしの形でない: {mem}")
        s6b = r3.snap("s6_change")
        check(len(s6b["saves"]) == 1 and s6b["saves"][0]["res"] == {"accepted": True}, "6-broken", f"保存が 1 回受け付けられていない: {s6b['saves']}")
        r3.finish()
        rewritten = self.mem()    # 読めること自体が、正しい形で書き直された証拠
        check(rewritten.get("version") == 1 and isinstance(rewritten.get("songs"), dict) and isinstance(rewritten.get("prefs"), dict),
              "6-broken", f"書き直しの形が違う: {rewritten}")
        check(rewritten["songs"].get(X_SHA, {}).get("gains") == {**ONE, "vocals": 0.5}, "6-broken", f"書き直した中身が違う: {rewritten}")
        self.stop_parent(srv3)

        # ===== 筋 7: 分離の結果のフォルダは、通しの前後で同じ =====
        after = {j: _fingerprint(d) for j, d in self.dirs.items()}
        check(after == before, "7-fingerprint", f"結果のフォルダの指紋が変わった: before={before} after={after}")


def run_story(tmp_path: Path, kit_, env_extra: dict | None = None) -> None:  # noqa: ANN001
    story = Story(tmp_path, kit_, env_extra or {})
    try:
        story.run()
    finally:
        story.close()


def test_assembled_section_save_reopen_clear_reopen(kit, tmp_path):
    story = Story(tmp_path, kit, {})
    start, end = 2, 4
    expected = {"start_frame": start * RATE, "end_frame": end * RATE}
    try:
        manager, server = story.new_parent()
        story.open_song(manager, 1, "song")
        runner = story.runner("section-save", server, [
            {"name": "ready", "wait": {"job": 1}, "quietSec": QUIET_SEC},
            {"name": "save", "ops": [["seekSeconds", start], ["markA"], ["seekSeconds", end], ["markB"]],
             "quietSec": QUIET_SEC},
        ])
        assert runner.snap("ready")["saves"] == []
        saved = runner.snap("save")
        runner.finish()
        assert saved["view"]["section"] == [start, end, True]
        assert len(saved["saves"]) == 1
        assert saved["saves"][0]["req"]["song"].get("section") == expected
        assert saved["saves"][0]["res"] == {"accepted": True}
        assert story.mem()["songs"][X_SHA]["section"] == expected
        story.stop_parent(server)

        manager, server = story.new_parent()
        story.open_song(manager, 3, "copy of song")
        runner = story.runner("section-clear", server, [
            {"name": "restore", "wait": {"job": 3}, "quietSec": QUIET_SEC, "gate": True},
            {"name": "clear", "ops": [["clearSection"]], "quietSec": QUIET_SEC},
        ])
        restored = runner.snap("restore")
        assert restored["view"]["section"] == [start, end, True]
        assert restored["view"]["seconds"] == start
        assert restored["view"]["transport"] == "stopped"
        assert restored["saves"] == []
        runner.go("restore")
        cleared = runner.snap("clear")
        runner.finish()
        assert cleared["view"]["section"] == [None, None, False]
        assert len(cleared["saves"]) == 1
        assert cleared["saves"][0]["req"]["song"]["section"] is None
        assert cleared["saves"][0]["res"] == {"accepted": True}
        assert "section" not in story.mem()["songs"][X_SHA]
        story.stop_parent(server)

        manager, server = story.new_parent()
        story.open_song(manager, 1, "song")
        runner = story.runner("section-reopen", server, [
            {"name": "reopen", "wait": {"job": 1}, "quietSec": QUIET_SEC},
        ])
        reopened = runner.snap("reopen")
        runner.finish()
        assert reopened["view"]["section"] == [None, None, False]
        assert reopened["view"]["seconds"] == 0
        assert reopened["view"]["transport"] == "stopped"
        assert reopened["saves"] == []
    finally:
        story.close()


def test_assembled_save_and_restore_story(kit, tmp_path):  # noqa: F811
    """曲を開く → 値を変える → 閉じる → 起こし直して同じ曲を開く → 前のまま。同名・中身違いは付かず、同じ中身・別名は付く。壊れた保存でも開ける。結果のフォルダは不変。"""
    run_story(tmp_path, kit)


# ---------------------------------------------------------------- 変異（段をまたぐ分。通しが、named な段で落ちる事）
def _mutate_core(tmp_path: Path, old: str, new: str) -> Path:
    src = CORE_JS.read_text(encoding="utf-8")
    assert src.count(old) == 1, f"変異の置換が 1 件でない: {src.count(old)} 件 / {old!r}"
    p = tmp_path / "mutant_ui_core.js"
    p.write_text(src.replace(old, new), encoding="utf-8")
    return p


def _expect_story_fail(tmp_path: Path, kit_, labels: set, env_extra: dict | None = None) -> None:  # noqa: ANN001
    original = hashlib.sha256(CORE_JS.read_bytes()).hexdigest()
    with pytest.raises(StoryFail) as ei:     # 時間切れ・node の異常終了（StoryTimeout）では、落ちた事にしない
        run_story(tmp_path, kit_, env_extra)
    assert ei.value.label in labels, f"想定した段 {labels} でなく {ei.value.label} で落ちた: {ei.value}"
    assert hashlib.sha256(CORE_JS.read_bytes()).hexdigest() == original, "製品の ui_core.js が変わった"


def test_mutant_send_item_renamed(kit, tmp_path):  # noqa: F811
    """画面が送る項目の名前を 1 つ替える（position_frame → position）。"""
    mutant = _mutate_core(tmp_path, "e.song.position_frame = Math.max(", "e.song.position = Math.max(")
    _expect_story_fail(tmp_path, kit, {"2-save"}, {"STEMPLAYER_CORE_PATH": str(mutant)})


def test_mutant_restore_not_applied(kit, tmp_path):  # noqa: F811
    """芯が復元を当てない。"""
    mutant = _mutate_core(tmp_path, "      restoreSong(ctx, loaded);\n", "")
    # 復元を当てないと playableKey が立たず、曲の保存が組まれない → 筋 2 で（保存が出ないので）先に落ちる。筋 3 でも落ちる
    _expect_story_fail(tmp_path, kit, {"2-save", "3-restore"}, {"STEMPLAYER_CORE_PATH": str(mutant)})


def test_mutant_parent_does_not_return_song(kit, tmp_path, monkeypatch):  # noqa: F811
    """親が返す memory に song を付けない。"""
    orig = AppServer._memory_reply

    def fake(self, state, job):  # noqa: ANN001, ANN202
        r = orig(self, state, job)
        r["song"] = None
        return r

    monkeypatch.setattr(AppServer, "_memory_reply", fake)
    _expect_story_fail(tmp_path, kit, {"3-restore"})


def test_mutant_key_from_song_name(kit, tmp_path, monkeypatch):  # noqa: F811
    """鍵を曲の名前から作る（有効な 16 進なので、親も芯も受け付ける。同名の曲どうしが同じ鍵になる）。"""
    def fake(self, state, job):  # noqa: ANN001, ANN202
        p = self.manager.selected_path
        if state not in ("D", "R") or job is None or p is None:
            return None
        return hashlib.sha256(p.stem.encode("utf-8")).hexdigest()

    monkeypatch.setattr(AppServer, "_memory_key", fake)
    # 鍵が X の指紋でなくなるので、開いた直後の memory.key の確かめ（筋 1）が先に落ちる。そこを外しても筋 2・4 で落ちる
    _expect_story_fail(tmp_path, kit, {"1-open", "2-save", "4-y"})
