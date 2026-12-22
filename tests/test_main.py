"""M3-B4: 窓（app/main.py）のうち、窓なしで試験できる部分。pywebview は模型に差し替える（窓を起こさない）。

守っていること:
- 曲を選ぶ入口 3 つ（ファイル選択・ドロップ・--open）は、受け付ける・断るを親の select の 1 か所で決める
- 窓が消えた後の後始末は、配信口を止める → 親の shutdown の順で、どの段が失敗・停止しても親が終わる所まで行く
- 窓は 127.0.0.1 の配信口の URL だけを開く。環境変数（自動再生の許可）を窓を起こす前に入れる
"""
from __future__ import annotations

import copy
import re
import threading
from pathlib import Path

import pytest

from app import jobs, main
from app.jobs import STATE_B, STATE_S
from app.server import AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config
from test_jobs_select_load import _in_state, _mp3
from test_server import Client

MAIN_PY = Path(main.__file__)


# ---------------------------------------------------------------------- 窓の模型
class FakeEvents:
    def __init__(self) -> None:
        self.handlers: list = []

    def __iadd__(self, h):  # noqa: ANN001, ANN204
        self.handlers.append(h)
        return self


class FakeHandler:
    def __init__(self, callback, prevent_default=False, stop_propagation=False, debounce=0) -> None:  # noqa: ANN001
        self.callback, self.prevent_default, self.stop_propagation, self.debounce = callback, prevent_default, stop_propagation, debounce


class FakeLoaded:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.subscribers: list = []

    def __iadd__(self, h):  # noqa: ANN001, ANN204
        self.subscribers.append(h)
        return self

    def fire(self) -> None:
        """画面の読み込みが 1 回済んだ知らせ（実物の pywebview は、読み込みのたびに出す）。"""
        for h in list(self.subscribers):
            h()

    def wait(self, timeout=None) -> bool:  # noqa: ANN001
        return self.ok


class FakeWindow:
    def __init__(self, loaded_ok: bool = True, dialog_result=None) -> None:  # noqa: ANN001
        self.events = type("E", (), {"loaded": FakeLoaded(loaded_ok)})()
        self.dom = type("D", (), {"document": type("Doc", (), {"events": type("Ev", (), {
            "dragenter": FakeEvents(), "dragstart": FakeEvents(), "dragover": FakeEvents(), "drop": FakeEvents()})()})()})()
        self.dialog_result = dialog_result
        self.dialog_calls: list = []

    def create_file_dialog(self, kind, **kw):  # noqa: ANN001, ANN003, ANN201
        self.dialog_calls.append((kind, kw))
        return self.dialog_result


class FakeWv:
    """pywebview の模型。start は、窓の関数を同じ流れで 1 回呼んで、戻る（窓が消えた）。"""

    class FileDialog:
        OPEN = "open"

    class dom:  # noqa: N801
        DOMEventHandler = FakeHandler

    def __init__(self, order: list, *, loaded_ok: bool = True, start_error: Exception | None = None,
                 create_error: Exception | None = None) -> None:
        self.order, self.loaded_ok, self.start_error, self.create_error = order, loaded_ok, start_error, create_error
        self.window: FakeWindow | None = None
        self.created: dict = {}
        self.start_kw: dict = {}
        self.env_at_create: str | None = None

    def create_window(self, title, url, **kw):  # noqa: ANN001, ANN003, ANN201
        import os
        self.env_at_create = os.environ.get(main.ENV_WEBVIEW2_ARGS)
        self.order.append("create_window")
        if self.create_error:
            raise self.create_error
        self.created = {"title": title, "url": url, **kw}
        self.window = FakeWindow(self.loaded_ok)
        return self.window

    def start(self, func, args, **kw):  # noqa: ANN001, ANN003, ANN201
        self.order.append("webview_start")
        self.start_kw = kw
        func(*args)
        self.order.append("hook_done")
        if self.start_error:
            raise self.start_error


class RecServer(AppServer):
    def __init__(self, *a, order, stop_error=None, stop_block=None, **kw):  # noqa: ANN001, ANN002, ANN003
        super().__init__(*a, **kw)
        self._order, self._stop_error, self._stop_block = order, stop_error, stop_block

    def start(self) -> str:
        self._order.append("server_start")
        return super().start()

    def stop(self) -> None:
        self._order.append("server_stop")
        try:
            if self._stop_block is not None:
                self._stop_block.wait()
            if self._stop_error:
                raise self._stop_error
        finally:
            super().stop()


@pytest.fixture
def rig(kit, tmp_path, monkeypatch):  # noqa: F811
    """run() の道具: 順番の記録・本物の親（偽の子）・模型の窓・記録つきの配信口。"""
    order: list = []
    state: dict = {"servers": []}
    monkeypatch.delenv(main.ENV_WEBVIEW2_ARGS, raising=False)

    def make(argv=(), *, driver=None, wv=None, stop_error=None, stop_block=None, manager=None):  # noqa: ANN001, ANN202
        m = manager or kit.manager(exit_fn=lambda: order.append("exit"))
        real_shutdown = m.shutdown

        def shutdown(*a, **kw):  # noqa: ANN002, ANN003, ANN202
            order.append("shutdown")
            return real_shutdown(*a, **kw)

        m.shutdown = shutdown
        w = wv or FakeWv(order)

        def server_factory(mgr, picker=None):  # noqa: ANN001, ANN202
            s = RecServer(mgr, picker=picker, order=order, stop_error=stop_error, stop_block=stop_block)
            state["servers"].append(s)
            return s

        calls: list = []

        def manager_factory(**kw):  # noqa: ANN003, ANN202
            calls.append(kw)
            order.append("manager")
            return m

        state.update(m=m, wv=w, calls=calls)
        main.run(list(argv), driver=driver, webview_module=w, manager_factory=manager_factory,
                 server_factory=server_factory, exit_fn=None)
        return order, m, w

    yield make, state
    for s in state["servers"]:
        AppServer.stop(s)  # 記録つきの stop でなく、本物の stop（失敗の模型を再び起こさない）


def _events(m, name: str) -> list[dict]:
    return m.log.find(name)


def _drop_event(*paths) -> dict:  # noqa: ANN002
    return {"dataTransfer": {"files": [{"name": Path(p).name, "pywebviewFullPath": str(p)} for p in paths]}}


# ---------------------------------------------------------------------- 引数・ドロップの読み取り
def test_main_parse_args():
    assert main.parse_args([]).open is None
    assert main.parse_args(["--open", "x.mp3"]).open == "x.mp3"
    with pytest.raises(SystemExit):
        main.parse_args(["--unknown"])
    with pytest.raises(SystemExit):
        main.parse_args(["--open"])


@pytest.mark.parametrize("event,want", [
    (None, []), ({}, []), ({"dataTransfer": None}, []), ({"dataTransfer": {}}, []),
    ({"dataTransfer": {"files": "x"}}, []), ({"dataTransfer": {"files": [None, "s", 3]}}, []),
    ({"dataTransfer": {"files": [{"name": "a.mp3"}]}}, []),                         # フルパスが無い
    ({"dataTransfer": {"files": [{"pywebviewFullPath": ""}]}}, []),
    ({"dataTransfer": {"files": [{"pywebviewFullPath": 5}]}}, []),
    ({"dataTransfer": {"files": [{"pywebviewFullPath": "C:\\a\\b.mp3"}]}}, ["C:\\a\\b.mp3"]),
    ({"dataTransfer": {"files": [{"pywebviewFullPath": "C:\\a.mp3"}, {"name": "x"}, {"pywebviewFullPath": "C:\\b.mp3"}]}},
     ["C:\\a.mp3", "C:\\b.mp3"]),
])
def test_main_paths_from_drop(event, want):
    assert main.paths_from_drop(event) == want


def test_main_configure_environment_sets_autoplay_arg():
    env: dict = {}
    main.configure_environment(env)
    assert env[main.ENV_WEBVIEW2_ARGS] == config.load()["window"]["webview2_args"]
    assert "--autoplay-policy=no-user-gesture-required" in env[main.ENV_WEBVIEW2_ARGS]


# ---------------------------------------------------------------------- 入口 3 つが同じ select を通る
def _app(kit, tmp_path, *, open_path=None, manager=None):  # noqa: ANN001, ANN202, F811
    m = manager or kit.manager()
    wv = FakeWv([])
    app = main.App(m, wv, open_path=open_path)
    app.window = FakeWindow()
    return app, m


def _enter_all(app: main.App, path: Path) -> dict[str, dict]:
    """3 つの入口から同じパスを渡す。ファイル選択は、本物の配信口の api/pick を通す。返すのは入口ごとの親の返事の要約。"""
    m = app.manager
    out: dict[str, dict] = {}
    app.open_path = str(path)
    before = m.select_id
    app.apply_open()
    out["open"] = {"state": m.state, "err": m.error_text, "sid": m.select_id - before}
    before = m.select_id
    app.on_drop(_drop_event(path))
    out["drop"] = {"state": m.state, "err": m.error_text, "sid": m.select_id - before}
    app.window.dialog_result = [str(path)]
    app.server.start()
    try:
        before = m.select_id
        st, _h, body = Client(app.server).post("pick", {})
        assert st == 200
        out["pick"] = {"state": m.state, "err": m.error_text, "sid": m.select_id - before,
                       "accepted": b"true" in body}
    finally:
        app.server.stop()
    return out


def test_main_three_entries_accept_through_the_same_select(kit, tmp_path):  # noqa: F811
    app, m = _app(kit, tmp_path)
    mp3 = _mp3(tmp_path)
    got = _enter_all(app, mp3)
    for k in ("open", "drop", "pick"):
        assert got[k]["state"] == STATE_S and got[k]["sid"] == 1, (k, got[k])
    assert got["pick"]["accepted"] is True
    assert m.selected_path == mp3
    assert [e["source"] for e in _events(m, "select_entry")] == ["open", "drop"]
    assert len(_events(m, "select_accepted")) == 3  # 3 つとも親の select が受けた記録


@pytest.mark.parametrize("what", ["not_mp3_suffix", "missing_file"])
def test_main_three_entries_refuse_the_same_way(kit, tmp_path, what):  # noqa: F811
    app, m = _app(kit, tmp_path)
    bad = tmp_path / "a.txt"
    if what == "not_mp3_suffix":
        bad.write_bytes(b"x")
    else:
        bad = tmp_path / "nothing.mp3"
    got = _enter_all(app, bad)
    for k in ("open", "drop", "pick"):
        assert got[k]["sid"] == 0 and got[k]["err"] == jobs.MSG_NOT_MP3, (k, got[k])
    assert got["pick"]["accepted"] is False
    assert [e["reason"] for e in _events(m, "select_rejected")] == ["not_mp3"] * 3


def test_main_three_entries_refused_while_separating(kit, tmp_path):  # noqa: F811
    m, _rec = _in_state(kit, STATE_B)
    app, _ = _app(kit, tmp_path, manager=m)
    before = m.select_id
    got = _enter_all(app, _mp3(tmp_path, "b.mp3"))
    assert m.state == STATE_B and m.select_id == before
    for k in ("open", "drop", "pick"):
        assert got[k]["sid"] == 0
    assert [e["reason"] for e in _events(m, "select_rejected")][-3:] == ["state"] * 3


def test_main_drop_without_path_does_not_select(kit, tmp_path):  # noqa: F811
    app, m = _app(kit, tmp_path)
    assert app.on_drop(_drop_event()) is None
    assert app.on_drop({"dataTransfer": {"files": [{"name": "a.mp3"}]}}) is None
    assert m.select_id == 0 and len(_events(m, "drop_no_path")) == 2


def test_main_drop_takes_first_of_many(kit, tmp_path):  # noqa: F811
    app, m = _app(kit, tmp_path)
    a, b = _mp3(tmp_path, "a.mp3"), _mp3(tmp_path, "b.mp3")
    app.on_drop(_drop_event(a, b))
    assert m.selected_path == a and _events(m, "drop_received")[0]["count"] == 2


def test_main_apply_open_without_argument_does_nothing(kit, tmp_path):  # noqa: F811
    app, m = _app(kit, tmp_path)
    assert app.apply_open() is None and m.select_id == 0


def test_main_pick_mp3_dialog(kit, tmp_path, monkeypatch):  # noqa: F811
    app, m = _app(kit, tmp_path)
    app.window.dialog_result = (str(tmp_path / "x.mp3"),)
    assert app.pick_mp3() == str(tmp_path / "x.mp3")
    kind, kw = app.window.dialog_calls[0]
    assert kind == "open" and kw["allow_multiple"] is False
    # 絞り込みは、設定の一覧（[decode.formats]）から作った形とぴったり同じ（3 つの模様・区切り「;」・ほかの模様なし）
    formats = list(app.cfg["decode"]["formats"])
    assert formats == [".mp3", ".m4a", ".wav"]
    assert kw["file_types"] == (f"曲 MP3 m4a WAV ({';'.join('*' + s for s in formats)})",)
    assert kw["file_types"] == ("曲 MP3 m4a WAV (*.mp3;*.m4a;*.wav)",)
    # 窓の部品（pywebview）の本物の読み取りが、この字を受ける（窓の模型は何でも受けるので、名前に全角のかっこが入って窓が開かない穴を見逃した。H78）
    from webview.util import parse_file_type
    assert parse_file_type(kw["file_types"][0]) == ("曲 MP3 m4a WAV", "*.mp3;*.m4a;*.wav")
    # 設定の一覧を替えると、絞り込みも追従する（既定の文字列を直に書いた作りでは、ここで落ちる）
    # 設定の辞書は、ほかの試験と共有している。monkeypatch で替えて、試験の終わりに戻す（戻さないと、この後に回る選曲の試験が m4a を断られて落ちる。H77）
    monkeypatch.setitem(app.cfg["decode"], "formats", {".wav": "wav", ".mp3": "mp3"})
    app.window.dialog_result = (str(tmp_path / "x.wav"),)
    assert app.pick_mp3() == str(tmp_path / "x.wav")
    assert app.window.dialog_calls[1][1]["file_types"] == ("曲 MP3 m4a WAV (*.wav;*.mp3)",)
    app.window.dialog_result = None
    assert app.pick_mp3() is None
    app.window = None
    assert app.pick_mp3() is None  # 窓の前・後は何も開かない


def test_main_bind_drop_registers_prevent_default_handlers(kit, tmp_path):  # noqa: F811
    app, m = _app(kit, tmp_path)
    app.bind_drop(app.window)
    ev = app.window.dom.document.events
    for name in ("dragenter", "dragstart", "dragover", "drop"):
        hs = getattr(ev, name).handlers
        assert len(hs) == 1 and hs[0].prevent_default is True and hs[0].stop_propagation is True, name
    mp3 = _mp3(tmp_path)
    ev.drop.handlers[0].callback(_drop_event(mp3))  # 窓の側の受け口に落とすと、選曲になる
    assert m.state == STATE_S and m.selected_path == mp3
    ev.drop.handlers[0].callback({"dataTransfer": 5})  # 壊れた知らせでも例外を出さない
    assert m.state == STATE_S


def _drop_handlers(win: FakeWindow) -> int:
    return len(win.dom.document.events.drop.handlers)


def test_main_reload_rebinds_drop(kit, tmp_path):  # noqa: F811
    """読み込み直し（Ctrl+R）で画面の側の受け口が消えるので、2 回目以降の読み込みで結び直す。"""
    m = kit.manager()
    app = main.App(m, FakeWv([]))
    win = FakeWindow()
    app.set_window(win)
    win.events.loaded.fire()                     # 1 回目の読み込み: 結ぶのは start_hook（ここでは結ばない）
    assert _drop_handlers(win) == 0
    app.start_hook(None)(win)                    # start_hook が 1 回目を結ぶ
    assert _drop_handlers(win) == 1
    win.events.loaded.fire()                     # 読み込み直し
    assert _drop_handlers(win) == 2 and m.log.find("drop_rebound")[0]["loads"] == 2
    win.events.loaded.fire()
    assert _drop_handlers(win) == 3


def test_main_late_first_load_binds(kit, tmp_path):  # noqa: F811
    m = kit.manager()
    app = main.App(m, FakeWv([]))
    win = FakeWindow(loaded_ok=False)
    app.set_window(win)
    app.start_hook(None)(win)                    # 待ち切れた物は無い: 結ばない
    assert _drop_handlers(win) == 0
    win.events.loaded.fire()                     # 遅れて最初の読み込みが来た
    assert _drop_handlers(win) == 1
    win.events.loaded.fire()
    assert _drop_handlers(win) == 2


# ---------------------------------------------------------------------- run: 開く順・後始末の順
def test_main_run_order_and_window(rig, tmp_path):
    make, state = rig
    mp3 = _mp3(tmp_path)
    order, m, wv = make(["--open", str(mp3)])
    assert order == ["manager", "server_start", "create_window", "webview_start", "hook_done",
                     "server_stop", "shutdown", "exit"]
    assert state["calls"] == [{}]                      # 既定の親（exit_fn を渡さない）
    url = wv.created["url"]
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/[\w-]+/app/index\.html", url), url
    cfg = config.load()["window"]
    # 窓の題は「名前 バージョンの番号」（タイトルバーで版を見分ける）。番号は設定の 1 か所から
    assert wv.created["title"] == f'{cfg["title"]} {cfg["version"]}' == main.window_title() and wv.created["width"] == cfg["width"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(-dev)?", cfg["version"]), cfg["version"]   # 開発中の版は、末尾に -dev（出す版には付けない）
    assert main.window_title(cfg, main.SELFTEST_TITLE_SUFFIX) == f'{cfg["title"]} {cfg["version"]} selftest'
    assert wv.env_at_create == cfg["webview2_args"]    # 窓を作る前に環境変数が入っている
    assert wv.start_kw == {"private_mode": True}
    assert m.state == STATE_S and m.selected_path == mp3   # --open が窓の開いた後に選曲になった
    assert [e["source"] for e in _events(m, "select_entry")] == ["open"]
    assert len(_events(m, "window_open")) == 1 and len(_events(m, "window_closed")) == 1
    assert len(_events(m, "shutdown")) == 1


def test_main_run_without_open_selects_nothing(rig):
    make, _ = rig
    order, m, _wv = make([])
    assert m.select_id == 0 and "exit" in order


def test_main_run_passes_exit_fn_to_manager(kit, tmp_path, monkeypatch):  # noqa: F811
    seen: list = []
    m = kit.manager(exit_fn=lambda: seen.append("exit"))
    got: list = []

    def factory(**kw):  # noqa: ANN003, ANN202
        got.append(kw)
        return m

    wv = FakeWv([])
    marker = lambda: seen.append("marker")  # noqa: E731
    main.run([], webview_module=wv, manager_factory=factory, exit_fn=marker)
    assert got == [{"exit_fn": marker}]


def test_main_run_driver_replaces_open(rig, tmp_path):
    make, _ = rig
    mp3 = _mp3(tmp_path)
    seen: list = []

    def driver(app, window):  # noqa: ANN001, ANN202
        seen.append((app, window, app.manager.select_id))   # --open はまだ適用していない
        app.apply_open()

    order, m, wv = make(["--open", str(mp3)], driver=driver)
    assert len(seen) == 1 and seen[0][1] is wv.window and seen[0][2] == 0
    assert m.select_id == 1


def test_main_run_loaded_timeout_continues(rig, tmp_path):
    make, state = rig
    mp3 = _mp3(tmp_path)
    order0: list = []
    wv = FakeWv(order0, loaded_ok=False)
    order, m, _ = make(["--open", str(mp3)], wv=wv)
    assert len(_events(m, "window_loaded_timeout")) == 1 and m.select_id == 1
    assert _events(m, "window_loaded") == []   # 読み込みが済んでいないので、済んだ印は書かない


@pytest.mark.parametrize("label, name", [("（・）", ""), ("", ""), ("   ", ""), ("。曲！", "曲"), ("a.b-c", "a b c")])
def test_main_pick_mp3_label_that_shrinks_still_opens_the_dialog(kit, tmp_path, monkeypatch, label, name):  # noqa: F811
    """見る物: 辞書の名前が、窓の部品の受けない字だけ・空・空白だけ（替えた後に空になる）でも、窓へ渡る字を、窓の部品の本物の読み取りが受ける
    （名前は空になるが、かっこの前の空白 1 つが名前の位置に在るので通る。実物では通る）。受けない字が混ざる名前は、空白に替わる。
    見ていない物: OS の本物の窓が、空の名前をどう表示するか。"""
    from webview.util import parse_file_type
    app, _m = _app(kit, tmp_path)
    monkeypatch.setattr(main, "t", lambda key, **kw: label)
    app.window.dialog_result = None
    assert app.pick_mp3() is None
    got = app.window.dialog_calls[0][1]["file_types"][0]
    assert got == f"{name} (*.mp3;*.m4a;*.wav)"
    assert parse_file_type(got) == (name, "*.mp3;*.m4a;*.wav")


def test_main_run_writes_window_loaded_after_window_open_only_when_loaded(rig, tmp_path):
    """見る物: 窓の読み込みが済んだら、記録に `window_loaded` を 1 行書く（`window_open` より後ろ・`--open` の選曲より前）。待ち切れなかったときは書かない
    （上の試験）。入れ替えの命令が、起こした窓が表示まで進んだ証拠に読む行。見ていない物: 本物の窓の読み込み。"""
    make, _ = rig
    order, m, _ = make(["--open", str(_mp3(tmp_path))])
    names = [e["event"] for e in m.log.entries]
    assert names.count("window_loaded") == 1 and _events(m, "window_loaded_timeout") == []
    assert names.index("window_open") < names.index("window_loaded") < names.index("select_accepted")


@pytest.mark.parametrize("fail", ["start", "create_window"])
def test_main_run_window_failure_still_shuts_down(rig, fail):
    make, _ = rig
    order0: list = []
    wv = FakeWv(order0, start_error=RuntimeError("boom") if fail == "start" else None,
                create_error=RuntimeError("boom") if fail == "create_window" else None)
    order, m, _ = make([], wv=wv)
    assert order[-3:] == ["server_stop", "shutdown", "exit"]
    assert _events(m, "app_error")[0]["error"] == "RuntimeError('boom')"


def test_main_run_server_stop_error_still_shuts_down(rig):
    make, _ = rig
    order, m, _ = make([], stop_error=RuntimeError("stop failed"))
    assert order[-3:] == ["server_stop", "shutdown", "exit"]
    assert "stop failed" in _events(m, "server_stop_error")[0]["error"]


def test_main_run_server_stop_hang_still_shuts_down(rig, monkeypatch):
    """配信口の停止が終わらなくても、待ちの上限で先へ進み、親が終わる所まで行く。"""
    cfg = copy.deepcopy(config.load())
    cfg["window"]["server_stop_wait_sec"] = cfg["tests"]["main_stop_wait_sec"]
    monkeypatch.setattr(config, "load", lambda path=None: cfg)
    make, _ = rig
    block = threading.Event()
    try:
        order, m, _ = make([], stop_block=block)
        assert order[-3:] == ["server_stop", "shutdown", "exit"]
        assert len(_events(m, "server_stop_timeout")) == 1
    finally:
        block.set()


def test_main_run_server_start_failure_still_shuts_down(kit, monkeypatch):  # noqa: F811
    order: list = []
    m = kit.manager(exit_fn=lambda: order.append("exit"))

    class BadServer(RecServer):
        def start(self) -> str:
            raise OSError("no port")

    main.run([], webview_module=FakeWv(order), manager_factory=lambda **kw: m,
             server_factory=lambda mgr, picker=None: BadServer(mgr, picker=picker, order=order))
    assert order == ["server_stop", "exit"]
    assert "no port" in _events(m, "app_error")[0]["error"]


# ---------------------------------------------------------------------- 外へ接続しない
def test_main_has_no_external_url():
    text = MAIN_PY.read_text(encoding="utf-8")
    urls = re.findall(r"https?://[^\s\"')]+", text)
    assert all(u.startswith("http://127.0.0.1") for u in urls), urls
    assert not re.search(r"\b(urllib|requests|socket|webbrowser)\b", text)
