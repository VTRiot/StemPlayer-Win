"""「分離済みの曲」の窓（P2-6a 段 4b）: 本物どうしを組んだ通しの試験。

なぜ: 段ごとの試験は、相手を模型にしている（画面の試験は芯が模型・芯の試験は親が模型・親の試験は画面が居ない）。模型どうしで通っても、本物をつなぐと、
返事の形・項目の名前が食い違って、窓が空のまま・押せないまま・消えないままになりうる。消す操作は取り返しに約 2 分半かかるので、
「押した 1 件だけが消え、ほかは 1 バイトも変わらない」を、本物をつないだ形で 1 回見る:

- 本物: `JobManager`・`Library`・`AppServer`（本物の 127.0.0.1 の口。置き場は pytest の一時フォルダ）・`ui_core.js`・`ui.js`（node。本物の fetch・本物の時計）・
  配信口が辞書を入れた `index.html`。窓の一覧は、ui.js が `getView().library` から描いた行を、台本が読んで押す
- 模型: 模型の DOM（ui_support.cjs）・音の部品（FakeMixer）・読み込み（frames と sampleRate を返すだけ）・曲名を読む ffmpeg（読めない模型）・
  分離の子（起こさない。`calls == []` を最後まで見る）

node の台本は tests/web_js/run_library_assembled.cjs。親との段ごとの同期は out フォルダのファイル（snap_<段>.json・go_<段>・abort）。
製品のコードは変えない。変異（STEMPLAYER_CORE_PATH・STEMPLAYER_UI_PATH で写しへ差し替える・親の関数の差し替え）で、この通しが落ちる事も確かめる。
本物の `_work/`・曲・%LOCALAPPDATA%・リポの直下には書かない（書く根は tmp_path）。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import pytest

import node_guard
from app import jobs
from app.jobs import STATE_A, STATE_R
from app.library import Library
from app.memory import MemoryStore
from app.server import AppServer
from stemcore import config, i18n
from test_jobs_open_cached import _make_cache, _spawn_marker
from test_memory_assembled import (JOIN_SEC, NODE_DEADLINE_SEC, PY_WAIT_LIMIT_SEC, WAIT_LIMIT_SEC, WAIT_POLL_SEC, StoryFail, StoryTimeout, check,
                                   self_node)
from test_server_library import _no_ffmpeg, _snap, _songs
from test_web_ui import _core_cfg
from web_render import kit, real_index  # noqa: F401  (kit・real_index は試験の道具。配信口が辞書を入れて出す index.html)

REPO = Path(__file__).resolve().parent.parent
JS_DIR = Path(__file__).resolve().parent / "web_js"
RUNNER = JS_DIR / "run_library_assembled.cjs"
CORE_JS = REPO / "app" / "web" / "ui_core.js"
UI_JS = REPO / "app" / "web" / "ui.js"

# --- 数字の札 ---
# 読み込みの模型が返す音の数: 親は曲の長さを見ない。模型の loader が返す正の値なら何でもよい。【根拠】画面と芯の合否に効かない（曲を開く・消す道だけを見る）
FAKE_RATE = 44100
FAKE_FRAMES = FAKE_RATE * 3
# 芯の問い合わせ間隔: 本物の時計で待つので、本番より短くして試験を速くする。【根拠】芯の設定で渡せる値（ui_core.js DEFAULTS）。合否の意味は変えない
POLL_SEC = 0.05
# 「余計な頼みが出ない」を見る間の待ち（条件では待てない・負の確認）。【仮置き】見直しの合図: 余計な頼みを見逃す変異が出たら延ばす
QUIET_SEC = 0.4
MIN_ROWS = 3
SONGS = ("alpha.mp3", "beta.mp3", "gamma.mp3")
STEPS = ("s1_list", "s2_open", "s3_reopen", "s4_ask", "s5_cancel", "s6_delete")


class Runner:
    """node の台本 1 回分。別の係（スレッド）で node_guard.run_node を回し、親の側は段ごとの snap を待って調べる。"""

    def __init__(self, story: "Story", srv: AppServer) -> None:
        self.dir = story.tmp / "node"
        self.out = self.dir / "out"
        self.out.mkdir(parents=True, exist_ok=True)
        scenario = {
            "base": srv.base_url, "rate": FAKE_RATE, "frames": FAKE_FRAMES, "out": str(self.out), "ids": story.ids,
            "steps": [{"name": n, "gate": True} for n in STEPS], "minRows": MIN_ROWS, "quietMs": int(QUIET_SEC * 1000),
            "waitLimitSec": WAIT_LIMIT_SEC, "pollMs": int(WAIT_POLL_SEC * 1000), "deadlineSec": NODE_DEADLINE_SEC,
            "config": {"pollIntervalSec": POLL_SEC, "gainCurvePower": config.load()["web"]["gain_curve_power"]},
        }
        self.scenario_file = self.dir / "scenario.json"
        self.scenario_file.write_text(json.dumps(scenario), encoding="utf-8")
        self.node = self_node()
        self.env = dict(os.environ, STEMPLAYER_INDEX_HTML=str(story.index_file), STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), **story.env_extra)
        self.result: dict = {}
        self.thread = threading.Thread(target=self._run, name="node-library", daemon=True)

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
                    raise StoryTimeout(f"[{name}] node: {data['error']} view={data.get('view')} reqs={data.get('reqs')} warns={data.get('warns')}")
                return data
            if not self.thread.is_alive() and not f.exists():
                raise StoryTimeout(f"[{name}] node が snap を書かずに終わった{self._tails()}")
            if time.monotonic() > t_end:
                raise StoryTimeout(f"[{name}] snap が {PY_WAIT_LIMIT_SEC} 秒たっても来ない")
            time.sleep(WAIT_POLL_SEC)

    def go(self, name: str) -> None:
        (self.out / f"go_{name}").write_text("go", encoding="utf-8")

    def finish(self) -> None:
        self.thread.join(PY_WAIT_LIMIT_SEC)
        if self.thread.is_alive():
            raise StoryTimeout("node が終わらない")
        p = self.result.get("p")
        if p is None or p.returncode != 0 or not (self.out / "done").exists():
            raise StoryTimeout(f"node が正常に終わらなかった{self._tails()}")

    def abort(self) -> None:
        (self.out / "abort").write_text("x", encoding="utf-8")
        self.thread.join(JOIN_SEC)


def _under(root: Path, path: str) -> bool:
    p = Path(path)
    return root == p or root in p.parents


class Story:
    def __init__(self, tmp_path: Path, index_file: Path, env_extra: dict) -> None:
        self.tmp = tmp_path
        self.index_file = index_file
        self.env_extra = env_extra
        self.lib = tmp_path / "lib"            # 一覧の置き場・曲の模型・覚えのファイルを入れる、前後の指紋を取る範囲
        self.cache = self.lib / "cache"
        self.songs = self.lib / "songs"
        self.data = self.lib / "data"
        for d in (self.cache, self.songs, self.data):
            d.mkdir(parents=True)
        self.song_files = _songs(self.songs, *SONGS)
        self.dirs: dict[str, Path] = {}
        self.ids: dict[str, str] = {}
        self.keys: dict[str, str] = {}
        for tag, song in zip("abc", self.song_files):
            name, key = _make_cache(self.cache, song, tag)
            self.ids[tag], self.keys[tag] = name, key
            self.dirs[tag] = self.cache / name
            time.sleep(0.02)                   # 作られた順（一覧の並び）を分ける。合否には効かない
        self.mem_path = self.data / config.load()["app"]["memory_file"]
        self.mem_path.write_text(json.dumps({"version": 1, "prefs": {}, "songs": {}, "seq": 0}), encoding="utf-8")   # 覚えのファイル
        self.calls: list = []                  # 分離の子の模型が呼ばれた記録（0 件のまま）
        self.m = jobs.JobManager(spawn=_spawn_marker(self.calls), stems_root=tmp_path / "stems", cache_root=self.cache)
        web = tmp_path / "web"
        web.mkdir()
        (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
        self.srv = AppServer(self.m, web_dir=web, memory=MemoryStore(self.mem_path, config.load()["app"]["memory_max_songs"], self.m.log),
                             library=Library(self.cache, run_ffmpeg=_no_ffmpeg, log=self.m.log.write))
        self.srv.start()
        self.runner: Runner | None = None
        self.texts = i18n.catalog()

    def close(self) -> None:
        if self.runner is not None and self.runner.thread.is_alive():
            self.runner.abort()
        self.srv.stop()
        if self.runner is not None:
            assert not self.runner.thread.is_alive(), "node の係が残っている"

    # ---- 筋 ----
    def run(self) -> None:
        a, b, c = self.ids["a"], self.ids["b"], self.ids["c"]
        init = _snap(self.lib)
        check(len(init) >= 3 * 5 + 3 + 1, "0-setup", f"置いた物の数が少ない: {len(init)}")
        self.runner = Runner(self, self.srv)
        r = self.runner
        r.start()
        titles = {a: "alpha", b: "beta", c: "gamma"}

        # 1: 窓を開く → 一覧に 3 曲が出る（ui.js が、本物の getView().library から行を描く）
        s1 = r.snap("s1_list")
        check(s1["warns"] == [], "1-list", f"警告が出た: {s1['warns']}")
        check(s1["extra"]["ret"] is True, "1-list", f"openLibrary が true でない: {s1['extra']}")
        check(s1["screen"]["visibleScreens"] == ["screen-select"] and s1["screen"]["dialogHidden"] is False, "1-list", f"画面が違う: {s1['screen']}")
        rows = {x["id"]: x for x in s1["screen"]["rows"]}
        check(set(rows) == {a, b, c} and len(s1["screen"]["rows"]) == 3, "1-list", f"行が 3 つでない: {s1['screen']['rows']}")
        check({i: x["name"] for i, x in rows.items()} == titles, "1-list", f"曲名が違う: {rows}")
        check(all(x["openDisabled"] is False and x["deleteDisabled"] is False and x["note"] is None for x in rows.values()), "1-list",
              f"押せない行・断りの文のある行がある（開いている曲は無い）: {rows}")
        check(self.m.state == STATE_A and self.calls == [], "1-list", f"親の状態が動いた・分離が起きた: {self.m.state} {self.calls}")
        check(_snap(self.lib) == init, "1-list", "一覧を取っただけで、置き場の物が変わった")
        r.go("s1_list")

        # 2: 1 曲を開く → 窓が閉じ、メイン画面の状態になる。分離の子は 0
        s2 = r.snap("s2_open")
        check(s2["extra"]["clicked"] is True, "2-open", f"［開く］が押せなかった: {s2['extra']}")
        v = s2["view"]
        check(v["screen"] == "main" and v["job"] is not None, "2-open", f"メイン画面になっていない: {v}")
        check(v["transport"] == "stopped" and v["library"] == {"open": False}, "2-open", f"止まっていない・窓が開いたまま: {v}")
        check(s2["screen"]["dialogHidden"] is True and s2["screen"]["visibleScreens"] == ["screen-main"], "2-open", f"窓が閉じていない: {s2['screen']}")
        check(not any(x[0] == "play" for x in s2["allCalls"]), "2-open", f"鳴らした: {s2['allCalls']}")
        check(s2["reqs"] == [{"route": "api/library_open", "req": {"name": a}, "status": 200, "res": {"accepted": True, "reason": None}}], "2-open",
              f"開く頼みの本文・返事が違う: {s2['reqs']}")
        check(self.m.state == STATE_R and self.calls == [] and self.m.job_counter >= 1, "2-open", f"親が R でない・分離が起きた: {self.m.state} {self.calls}")
        mid = _snap(self.lib)
        changed = {k for k in set(init) | set(mid) if init.get(k) != mid.get(k)}
        check(not changed, "2-open", f"曲を開いただけで、置き場の物が変わった: {sorted(changed)}")
        r.go("s2_open")

        # 3: 窓を開き直す → 開いた曲の行は［消す］が押せない（理由の文つき）。ほかは押せる
        s3 = r.snap("s3_reopen")
        rows = {x["id"]: x for x in s3["screen"]["rows"]}
        check(set(rows) == {a, b, c}, "3-reopen", f"行が 3 つでない: {s3['screen']['rows']}")
        check(rows[a]["deleteDisabled"] is True and rows[a]["note"] == self.texts["library.reason_in_use"] and "current" in rows[a]["badges"], "3-reopen",
              f"開いている曲の行が［消す］不可・理由つきでない: {rows[a]}")
        check(rows[a]["openDisabled"] is False, "3-reopen", f"開いている曲の［開く］は押せる約束: {rows[a]}")
        check(all(rows[i]["deleteDisabled"] is False and rows[i]["openDisabled"] is False and rows[i]["note"] is None for i in (b, c)), "3-reopen",
              f"ほかの行が押せない・理由が付いている: {rows}")
        check(s3["screen"]["visibleScreens"] == ["screen-main"] and s3["screen"]["dialogHidden"] is False, "3-reopen", f"画面が違う: {s3['screen']}")
        check(_snap(self.lib) == mid, "3-reopen", "窓を開き直しただけで、置き場の物が変わった")
        r.go("s3_reopen")

        # 4: 確かめの段を通らずに消えない。別の曲の［消す］は、確かめの段へ進むだけ
        s4 = r.snap("s4_ask")
        e = s4["extra"]
        check(e["direct"] == {"accepted": False, "reason": None, "sent": False}, "4-ask", f"確かめの段なしの［消す］が断られていない: {e['direct']}")
        check(e["curClick"] is False, "4-ask", f"開いている曲の［消す］が押せた: {e}")
        check(e["askClick"] is True, "4-ask", f"別の曲の［消す］が押せない: {e}")
        check(not any(x["route"] == "api/library_delete" for x in s4["reqs"]), "4-ask", f"確かめの前に消す頼みが出た: {s4['reqs']}")
        scr = s4["screen"]
        check(scr["listStageHidden"] is True and scr["confirmStageHidden"] is False, "4-ask", f"確かめの段が出ていない: {scr}")
        check("beta" in scr["confirmText"] and s4["view"]["library"]["confirm"] == {"id": b, "canConfirm": True}, "4-ask",
              f"確かめの相手が違う: {scr['confirmText']} {s4['view']['library']}")
        check(self.dirs["b"].is_dir() and _snap(self.lib) == mid, "4-ask", "確かめの段に進んだだけで、何かが消えた・変わった")
        r.go("s4_ask")

        # 5: やめる → 一覧へ戻る。何も消えない
        s5 = r.snap("s5_cancel")
        check(s5["extra"]["clicked"] is True and s5["screen"]["listStageHidden"] is False and s5["screen"]["confirmStageHidden"] is True, "5-cancel",
              f"やめるで一覧に戻らない: {s5['extra']} {s5['screen']}")
        check(len(s5["screen"]["rows"]) == 3 and not any(x["route"] == "api/library_delete" for x in s5["reqs"]), "5-cancel",
              f"やめたのに行が減った・消す頼みが出た: {s5['reqs']}")
        check(self.dirs["b"].is_dir() and _snap(self.lib) == mid, "5-cancel", "やめたのに、何かが消えた・変わった")
        r.go("s5_cancel")

        # 6: 別の曲の［消す］→ 確かめの段 →［消す］→ 一覧から消え、そのフォルダだけが無くなる
        s6 = r.snap("s6_delete")
        check(s6["extra"]["asked"] is True and s6["extra"]["clicked"] is True, "6-delete", f"押せなかった: {s6['extra']}")
        dels = [x for x in s6["reqs"] if x["route"] == "api/library_delete"]
        check(len(dels) == 1 and dels[0]["req"] == {"id": b, "key": self.keys["b"]} and dels[0]["status"] == 200, "6-delete", f"消す頼みが 1 件・id と key だけでない: {dels}")
        res = dels[0]["res"]
        check(res.get("accepted") is True and res.get("reason") is None, "6-delete", f"親が消さなかった: {res}")
        check(not self.dirs["b"].exists(), "6-delete", "押した曲のフォルダが残っている")
        check(sorted(x["id"] for x in s6["screen"]["rows"]) == sorted([a, c]) and s6["screen"]["message"] is None, "6-delete",
              f"一覧から消えていない・断りの文が出た: {s6['screen']}")
        final = _snap(self.lib)
        expect = {k: v for k, v in mid.items() if not _under(self.dirs["b"], k)}
        check(final == expect, "6-delete", f"ほかの物が変わった・消えた: 増減 {sorted(set(final) ^ set(expect))} 変化 {sorted(k for k in expect if k in final and final[k] != expect[k])}")
        check(self.m.state == STATE_R and jobs.validate_result(self.m.current) is None and self.calls == [], "6-delete",
              f"親の状態が動いた・開いている曲が壊れた・分離が起きた: {self.m.state} {self.calls}")
        check(s6["warns"] == [], "6-delete", f"警告が出た: {s6['warns']}")
        r.go("s6_delete")
        r.finish()


def run_story(tmp_path: Path, index_file: Path, env_extra: dict | None = None) -> None:
    story = Story(tmp_path, index_file, env_extra or {})
    try:
        story.run()
    finally:
        story.close()


@pytest.fixture
def served(real_index, tmp_path_factory):  # noqa: F811
    status, _h, body = real_index()
    assert status == 200
    p = tmp_path_factory.mktemp("served") / "index_served.html"
    p.write_text(body, encoding="utf-8")
    return p


def test_assembled_library_story(served, tmp_path):
    """窓を開く → 一覧に 3 曲 → 1 曲を開く（窓が閉じ、メイン画面。分離は 0）→ 開き直すと開いた曲は［消す］不可 → 確かめの段を通らずに消えない →
    やめる → 別の曲を確かめの段を通して消す → 一覧から消え、そのフォルダだけが無くなる（ほかは 1 バイトも変わらない）。"""
    run_story(tmp_path, served)


# ---------------------------------------------------------------- 変異（段をまたぐ分。通しが、named な段で落ちる事）
def _mutate(src: Path, tmp_path: Path, old: str, new: str, name: str) -> Path:
    text = src.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"変異の置換が 1 件でない: {text.count(old)} 件 / {old!r}"
    p = tmp_path / name
    p.write_text(text.replace(old, new), encoding="utf-8")
    return p


def _expect_story_fail(tmp_path: Path, served: Path, labels: set, env_extra: dict | None = None) -> None:
    originals = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (CORE_JS, UI_JS)}
    with pytest.raises(StoryFail) as ei:     # 時間切れ・node の異常終了（StoryTimeout）では、落ちた事にしない
        run_story(tmp_path, served, env_extra)
    assert ei.value.label in labels, f"想定した段 {labels} でなく {ei.value.label} で落ちた: {ei.value}"
    for p, h in originals.items():
        assert hashlib.sha256(p.read_bytes()).hexdigest() == h, f"製品の {p.name} が変わった"


def test_mutant_core_skips_confirm_stage(served, tmp_path):
    """芯が、［消す］を押した時に確かめの段で止まらず、そのまま消す頼みを出す。"""
    old = "      libConfirm = { id: row.id, key: row.key, title: row.title, bytes: row.bytes };\n      emit('library');\n      return true;"
    new = "      libConfirm = { id: row.id, key: row.key, title: row.title, bytes: row.bytes };\n      emit('library');\n      libraryConfirmDelete();\n      return true;"
    mutant = _mutate(CORE_JS, tmp_path, old, new, "mutant_ui_core.js")
    _expect_story_fail(tmp_path / "run", served, {"4-ask"}, {"STEMPLAYER_CORE_PATH": str(mutant)})


def test_mutant_core_sends_wrong_key(served, tmp_path):
    """芯が、消す頼みの key を外す（親は key_mismatch で断り、フォルダは残る）。"""
    mutant = _mutate(CORE_JS, tmp_path, "{ id: c.id, key: c.key }", "{ id: c.id, key: null }", "mutant_ui_core.js")
    _expect_story_fail(tmp_path / "run", served, {"6-delete"}, {"STEMPLAYER_CORE_PATH": str(mutant)})


def test_mutant_core_forgets_open_song(served, tmp_path):
    """芯が、いま開いている曲を見分けない（その行の［消す］が押せる）。"""
    old = "const current = playing !== null && typeof it.key === 'string' && it.key.toLowerCase() === playing;"
    mutant = _mutate(CORE_JS, tmp_path, old, "const current = false;", "mutant_ui_core.js")
    _expect_story_fail(tmp_path / "run", served, {"3-reopen"}, {"STEMPLAYER_CORE_PATH": str(mutant)})


def test_mutant_ui_delete_button_skips_confirm_stage(served, tmp_path):
    """画面が、行の［消す］を確かめの段へつながず、確かめの［消す］の口へ直につなぐ。"""
    mutant = _mutate(UI_JS, tmp_path, "callCore(LIBRARY_CORE_API.askDelete, id)", "callCore(LIBRARY_CORE_API.confirmDelete, id)", "mutant_ui.js")
    _expect_story_fail(tmp_path / "run", served, {"4-ask"}, {"STEMPLAYER_UI_PATH": str(mutant)})


def test_mutant_parent_touches_other_result(served, tmp_path, monkeypatch):
    """親の消す道が、ついでにほかの結果の meta.json を 1 バイト書き換える（「ほかは 1 バイトも変わらない」を見る）。"""
    orig = Library.delete

    def fake(self, cache_id, key, **kw):  # noqa: ANN001, ANN003, ANN202
        res = orig(self, cache_id, key, **kw)
        for d in sorted(self.cache_root.iterdir()):
            f = d / "meta.json"
            if f.is_file() and d.name != cache_id and res.get("ok"):
                f.write_bytes(f.read_bytes() + b" ")
                break
        return res

    monkeypatch.setattr(Library, "delete", fake)
    _expect_story_fail(tmp_path, served, {"6-delete"})
