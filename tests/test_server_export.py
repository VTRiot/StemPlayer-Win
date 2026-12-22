"""書き出しの配信口（app/server.py の `export_pick`・`export_start`・`export_cancel` と、状態の返事の `features`・`export`。P2-2 B2b）の試験。

配信口は本物の 127.0.0.1 の口で、http.client から問い合わせる。親は本物の `JobManager`（子・束・時計は偽物）、書き出しの管理は本物の
`ExportManager`（芯は本物。遅い・止める物は `Pausing`・`Spy`）。窓も画面も出さない。保存の窓は模型（`create_file_dialog` を記録する）。
決まりを守る試験: 口が閉じていれば、画面を通さず経路を直に叩いても断る・状態の返事は書き出しの計算も保存の窓も待たない・
閉窓で書き出しをやめてから配信口を止める。
"""
from __future__ import annotations

import http.client
import json
import re
import subprocess
import threading
import time

import pytest

import mixdown_support as ms
import support
from app import exporter, features, main
from app.exporter import ExportManager
from app.features import Answer, FeatureGate
from app.server import EXPORT_POST_ROUTES, POST_ROUTES, AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config, i18n, mixdown
from stemcore.stemset import STEM_NAMES, stem_path
from test_exporter import CLOSED, JOB, Pausing, Ready, Spy, make, mix_obj, wait_for, wait_status
from test_server import Client

CONTRACT_EXPORT_KEYS = {"seq", "status", "job", "destination", "picking", "last_pick", "progress", "result", "error", "reason"}


def _timeout() -> float:
    return support.tcfg()["server_http_timeout_sec"]


@pytest.fixture
def serve(tmp_path):
    """配信口を起こす関数（口と管理は、試験が作った物を渡す）。試験の後に全部止める。"""
    made: list[AppServer] = []

    def build(r: Ready, em: ExportManager, gate: FeatureGate) -> tuple[AppServer, Client]:
        web = tmp_path / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
        srv = AppServer(r.m, web_dir=web, features=gate, export=em)
        srv.start()
        made.append(srv)
        return srv, Client(srv)

    yield build
    for s in made:
        s.stop()


def post(c: Client, route: str, obj=None, **kw):  # noqa: ANN001, ANN003, ANN201
    """POST して (状態の番号, JSON の辞書) を返す。"""
    st, _h, data = c.post(route, obj, **kw)
    return st, json.loads(data.decode("utf-8")) if data else None


def start_body(**over) -> dict:
    return {"job": JOB, "format": "wav", "mix": mix_obj(), **over}


def wait_done(c: Client, *want: str) -> dict:
    wait_for(lambda: c.state()["export"]["status"] in want, f"状態の返事の export.status が {want}")
    return c.state()["export"]


# ---------------------------------------------------------------- 状態の返事の形（受け入れ条件 6 の前提・約束 2-2）
def test_state_reply_carries_features_and_export_in_the_contract_shape(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    srv, c = serve(r, make(r, gate=gate), gate)
    reply = c.state()
    assert reply["features"] == {features.EXPORT: {"open": True, "reason": None}}
    assert set(reply["export"]) == CONTRACT_EXPORT_KEYS
    assert reply["export"]["status"] == exporter.STATUS_IDLE and reply["export"]["seq"] == 0
    assert reply["export"]["destination"] is None and reply["export"]["result"] is None


def test_bare_app_server_builds_its_own_gate_and_manager(kit):  # noqa: F811
    """`AppServer(m)` だけでも、口と管理は 1 つずつ在り、状態の返事に約束の形で出る（既存の呼び方を変えない）。"""
    srv = AppServer(kit.manager())
    reply = srv._state_reply()
    assert reply["features"] == {features.EXPORT: {"open": True, "reason": None}}
    assert set(reply["export"]) == CONTRACT_EXPORT_KEYS
    assert srv.export.snapshot()["status"] == exporter.STATUS_IDLE


def test_state_reply_shows_a_closed_gate(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    srv, c = serve(r, make(r, gate=CLOSED), CLOSED)
    assert c.state()["features"] == {features.EXPORT: {"open": False, "reason": features.REASON_LOCKED}}


# ---------------------------------------------------------------- 条件 6（HTTP）: 閉じていれば、画面を通さず直に叩いても断る
def test_locked_export_refuses_over_http(kit, tmp_path, serve):  # noqa: F811
    """口を閉じる: 3 経路を直に叩く。pick・start は `locked`（形式違い・壊れた中身でも先に口の理由）。保存の窓・芯・ffmpeg は動かず、
    ファイルも作らない。やめる経路は口を通さず、走っていなければ理由なしの偽。状態の返事は閉じている事と、idle のままを示す。"""
    r = Ready(kit, tmp_path)
    spy = Spy()
    em = make(r, gate=CLOSED, run=spy.run, saver=spy.saver, popen=spy.popen)
    srv, c = serve(r, em, CLOSED)
    before = c.state()["export"]
    locked = {"accepted": False, "reason": features.REASON_LOCKED}
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, locked)
    assert post(c, "export_start", start_body()) == (200, locked)
    assert post(c, "export_start", start_body(format="mp3")) == (200, locked)
    assert post(c, "export_pick", {"job": "x", "format": "ogg"}) == (200, locked)    # 値が壊れていても、口が先
    assert post(c, "export_start", raw=b"not json") == (200, locked)                   # 中身が JSON でなくても、口が先
    assert post(c, "export_cancel", {}) == (200, {"accepted": False})
    assert (spy.saver_calls, spy.run_calls, spy.popen_calls) == (0, 0, 0)
    assert r.listing() == []
    assert ms.ffmpeg_children() == [] and ms.python_children() == []
    after = c.state()
    assert after["export"] == before and after["export"]["status"] == exporter.STATUS_IDLE
    assert after["features"][features.EXPORT]["open"] is False


def test_gate_closing_midway_refuses_the_next_start_over_http(kit, tmp_path, serve):  # noqa: F811
    """開いている間に保存先を選び、その後に口が閉じたら、`export_start` も断る。"""
    state = {"open": True}
    gate = FeatureGate(lambda name: Answer(state["open"]))
    spy = Spy()
    r = Ready(kit, tmp_path)
    em = make(r, gate=gate, run=spy.run, popen=spy.popen)
    srv, c = serve(r, em, gate)
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})
    state["open"] = False
    assert post(c, "export_start", start_body()) == (200, {"accepted": False, "reason": features.REASON_LOCKED})
    assert spy.run_calls == 0 and r.listing() == []


# ---------------------------------------------------------------- 返事の形・理由の名前・古い経路
def test_accepted_reply_has_no_reason_and_refusals_carry_the_manager_reason(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    srv, c = serve(r, make(r, gate=gate), gate)
    assert post(c, "export_start", start_body()) == (200, {"accepted": False, "reason": exporter.REASON_NO_DESTINATION})
    assert post(c, "export_pick", {"job": JOB + 1, "format": "wav"}) == (200, {"accepted": False, "reason": exporter.REASON_JOB_MISMATCH})
    assert post(c, "export_pick", {"job": "1", "format": "wav"}) == (200, {"accepted": False, "reason": exporter.REASON_BAD_REQUEST})
    assert post(c, "export_pick", {"job": JOB, "format": "ogg"}) == (200, {"accepted": False, "reason": exporter.REASON_BAD_REQUEST})
    assert post(c, "export_pick", raw=b"[1,2]") == (200, {"accepted": False, "reason": exporter.REASON_BAD_REQUEST})
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})        # 受けた時は reason を付けない
    assert post(c, "export_start", start_body(format="mp3")) == (200, {"accepted": False, "reason": exporter.REASON_FORMAT_MISMATCH})
    assert post(c, "export_start", start_body(mix={"gains": {}})) == (200, {"accepted": False, "reason": exporter.REASON_BAD_REQUEST})
    assert r.listing() == []


def test_old_routes_keep_their_reply_keys_and_export_routes_obey_the_token(kit, tmp_path, serve):  # noqa: F811
    """古い 4 経路の返事の鍵が {"accepted"} だけ（reason を足さない）。書き出しの経路も、合言葉が違えば 404、知らない名前も 404。
    各旧経路で受ける・断るの判定が保たれる事は、ここでは見ない（tests/test_server.py が見る）。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    srv, c = serve(r, make(r, gate=gate), gate)
    for route in POST_ROUTES:
        st, reply = post(c, route, {})
        assert st == 200 and set(reply) == {"accepted"}, (route, st, reply)
    for route in EXPORT_POST_ROUTES:
        assert c.post(route, {}, token="wrong")[0] == 404
    assert c.post("export_nothing", {})[0] == 404
    assert set(EXPORT_POST_ROUTES).isdisjoint(POST_ROUTES)


# ---------------------------------------------------------------- 書き出しの一通り（HTTP）
def test_pick_start_done_over_http_writes_the_file(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    srv, c = serve(r, make(r, gate=gate), gate)
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})
    assert c.state()["export"]["destination"] == {"name": "out.wav", "format": "wav"}
    assert post(c, "export_start", start_body()) == (200, {"accepted": True})
    done = wait_done(c, "done", "failed", "cancelled")
    assert done["status"] == exporter.STATUS_DONE and done["seq"] == 1 and done["progress"] == 1.0, done
    assert done["result"] == {"path": str(r.dest_dir / "out.wav"), "clipped": False}
    assert r.listing() == ["out.wav"]
    assert ms.ffmpeg_children() == []


def test_start_with_a_range_over_http_writes_only_the_range_and_bad_ones_are_refused(kit, tmp_path, serve):  # noqa: F811
    """P2-4 B1。{"job","format","mix","range"} の range が配信口から芯まで届き、出来たファイルは範囲の長さ。range 省略・null は全部。
    形が悪い range は bad_request の返事（状態は変わらない）。曲の外の range は受けた上で、状態の失敗（辞書の文）になり、ファイルは残らない。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    srv, c = serve(r, make(r, gate=gate), gate)
    rate = config.load()["audio"]["sample_rate"]
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})
    bad = {"accepted": False, "reason": exporter.REASON_BAD_REQUEST}
    for shape in ({"start": 0, "end": 30000}, {"start": True, "end": 30000, "rate": rate}, {"start": 0, "end": 30000, "rate": 0}, [1, 2]):
        assert post(c, "export_start", start_body(range=shape)) == (200, bad), shape
    assert c.state()["export"]["status"] == exporter.STATUS_IDLE and c.state()["export"]["seq"] == 0 and r.listing() == []
    assert post(c, "export_start", start_body(range={"start": 0, "end": 10_000_000, "rate": rate})) == (200, {"accepted": True})
    failed = wait_done(c, "failed", "done", "cancelled")
    assert failed["status"] == exporter.STATUS_FAILED and failed["error"] == i18n.t("export.bad_range") and r.listing() == []
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})
    assert post(c, "export_start", start_body(range={"start": 20000, "end": 50000, "rate": rate})) == (200, {"accepted": True})
    assert wait_done(c, "done", "failed")["status"] == exporter.STATUS_DONE
    assert ms.read_wav(r.dest_dir / "out.wav").shape[0] == 30000
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})
    assert post(c, "export_start", start_body(range=None)) == (200, {"accepted": True})
    assert wait_done(c, "done", "failed")["status"] == exporter.STATUS_DONE
    assert ms.read_wav(r.dest_dir / "out.wav").shape[0] == r.stems["vocals"].shape[0]


def test_mp3_over_http_has_no_network_in_args_and_no_console_window(kit, tmp_path, serve):  # noqa: F811
    """条件 8（配信口を通した 1 回）: ffmpeg の引数に URL の形が無く、入力は標準入力の生の PCM、窓を出さない指定が付く。
    （接続の試みを数える `NetGuard` は、この試験の問い合わせ（127.0.0.1）も止めるので、ここでは使わない。芯の分は test_mixdown.py）"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    rec = ms.RecordingPopen()
    srv, c = serve(r, make(r, gate=gate, popen=rec), gate)
    assert post(c, "export_pick", {"job": JOB, "format": "mp3"}) == (200, {"accepted": True})
    assert post(c, "export_start", start_body(format="mp3")) == (200, {"accepted": True})
    done = wait_done(c, "done", "failed", "cancelled")
    assert done["status"] == exporter.STATUS_DONE, done
    assert not any("://" in a for a in rec.args), rec.args
    assert rec.args[rec.args.index("-i") + 1] == "pipe:0"
    assert rec.kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert r.listing() == ["out.mp3"] and ms.ffmpeg_children() == []


def test_cancel_over_http_stops_a_running_export(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    pausing = Pausing()
    em = make(r, gate=gate, run=pausing)
    srv, c = serve(r, em, gate)
    assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
    assert post(c, "export_start", start_body())[1] == {"accepted": True}
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    assert post(c, "export_start", start_body()) == (200, {"accepted": False, "reason": exporter.REASON_BUSY})
    assert post(c, "export_cancel", {}) == (200, {"accepted": True})
    done = wait_done(c, "cancelled", "failed", "done")
    assert done["status"] == exporter.STATUS_CANCELLED and done["reason"] == exporter.CANCEL_USER
    assert r.listing() == []


# ---------------------------------------------------------------- 追加: 書き出しの間も、状態の問い合わせと再生の配信が止まらない
def test_state_stays_responsive_while_exporting(kit, tmp_path, serve):  # noqa: F811
    """書き出しの係が止まっている間（`Pausing`）に、`api/state` と結果の WAV の配信（再生が使う）が時間内に返る。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    pausing = Pausing()
    em = make(r, gate=gate, run=pausing)
    srv, c = serve(r, em, gate)
    try:
        assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
        assert post(c, "export_start", start_body())[1] == {"accepted": True}
        assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
        for _ in range(4):
            t0 = time.monotonic()
            reply = c.state()
            assert time.monotonic() - t0 < _timeout()
            assert reply["export"]["status"] == exporter.STATUS_RUNNING and reply["export"]["progress"] is not None
        t0 = time.monotonic()
        st, _h, data = c.get(f"stems/{JOB}/{stem_path('', STEM_NAMES[0]).name}")
        assert st == 200 and len(data) > 0 and time.monotonic() - t0 < _timeout()
    finally:
        em.cancel()
        wait_status(em, "cancelled", "failed", "done")


def test_state_stays_responsive_while_the_save_dialog_is_open(kit, tmp_path, serve):  # noqa: F811
    """保存の窓が開いたまま（窓が閉じるまで `export_pick` が返らない）でも、状態の問い合わせと結果の配信は返る。窓を閉じると pick が返る。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    opened, release = threading.Event(), threading.Event()

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        opened.set()
        release.wait(support.tcfg()["outcome_wait_sec"])
        return str(r.dest_dir / f"out.{fmt}")

    em = make(r, gate=gate, saver=saver)
    srv, c = serve(r, em, gate)
    result: list = []
    th = threading.Thread(target=lambda: result.append(post(c, "export_pick", {"job": JOB, "format": "wav"})), daemon=True)
    th.start()
    try:
        assert opened.wait(support.tcfg()["outcome_wait_sec"])
        for _ in range(4):
            t0 = time.monotonic()
            c.state()
            assert time.monotonic() - t0 < _timeout()
        assert c.get(f"stems/{JOB}/{stem_path('', STEM_NAMES[0]).name}")[0] == 200
        assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": False, "reason": exporter.REASON_BUSY})
    finally:
        release.set()
        th.join(support.tcfg()["outcome_wait_sec"])
    assert result == [(200, {"accepted": True})]
    assert c.state()["export"]["destination"] == {"name": "out.wav", "format": "wav"}


# ---------------------------------------------------------------- 指摘 12・13・18（C1 の直し）: 壊れた頼み・選び中・待たされない状態の問い合わせ
BAD_REQUEST_REPLY = {"accepted": False, "reason": exporter.REASON_BAD_REQUEST}


def test_cancel_with_a_broken_body_is_refused_and_does_not_stop_the_running_export(kit, tmp_path, serve):  # noqa: F811
    """指摘 12。「やめる」は、中身が JSON の辞書の時だけ受ける。壊れた中身（JSON でない・配列・文字列・空・長さの上限超え）は bad_request で
    断り、走っている回は止めない。辞書なら（空でも、中の項目が何でも）受けて止める。走っていない時も、壊れた中身は bad_request。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    pausing = Pausing()
    em = make(r, gate=gate, run=pausing)
    srv, c = serve(r, em, gate)
    assert post(c, "export_cancel", raw=b"not json") == (200, BAD_REQUEST_REPLY)           # 走っていない時
    assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
    assert post(c, "export_start", start_body())[1] == {"accepted": True}
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    limit = config.load()["server"]["max_body_bytes"]
    for raw in (b"not json", b"[1]", b'"x"', b"", b"\xff\xfe"):
        assert post(c, "export_cancel", raw=raw) == (200, BAD_REQUEST_REPLY), raw
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=_timeout())   # 上限を超えると宣言された中身（中身は送らない）
    try:
        conn.putrequest("POST", f"/{srv.token}/api/export_cancel")
        conn.putheader("Content-Length", str(limit + 1))
        conn.endheaders()
        resp = conn.getresponse()
        assert resp.status == 200 and json.loads(resp.read()) == BAD_REQUEST_REPLY
    finally:
        conn.close()
    assert em.snapshot()["status"] == exporter.STATUS_RUNNING and not em._run.cancel.is_set()   # どれもやめていない
    assert post(c, "export_cancel", {"nested": [1, {"a": None}], "reason": "x"}) == (200, {"accepted": True})
    done = wait_done(c, "cancelled", "failed", "done")
    assert done["status"] == exporter.STATUS_CANCELLED and done["reason"] == exporter.CANCEL_USER


def test_export_routes_refuse_a_deeply_nested_or_truncated_body_with_bad_request_and_do_not_cancel(kit, tmp_path, serve):  # noqa: F811
    """指摘 9。深い入れ子（解析が再帰の上限に達する）と、宣言した長さに足りない中身は、500 にも「やめる」の実行にもならず、
    bad_request で断る（pick・start・cancel の 3 経路）。走っている回は止まらない。"""
    from test_server import DEEP_NEST, _post_short_body

    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    pausing = Pausing()
    em = make(r, gate=gate, run=pausing)
    srv, c = serve(r, em, gate)
    assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
    assert post(c, "export_start", start_body())[1] == {"accepted": True}
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    for route in ("export_pick", "export_start", "export_cancel"):
        assert post(c, route, raw=DEEP_NEST) == (200, BAD_REQUEST_REPLY), route
    complete_dict = b'{"x": 1}'   # 辞書として読める。宣言より短い（途中で切れた）物は、読めない物として断る
    assert _post_short_body(srv, "export_cancel", complete_dict, len(complete_dict) + 40) == (200, json.dumps(BAD_REQUEST_REPLY).encode())
    assert em.snapshot()["status"] == exporter.STATUS_RUNNING and not em._run.cancel.is_set()
    assert post(c, "export_cancel", {"x": 1}) == (200, {"accepted": True})   # 対: 宣言どおりなら受ける
    wait_done(c, "cancelled", "failed", "done")


@pytest.mark.parametrize("master", ["1" + "0" * 400, "-1" + "0" * 400, "1e999", "NaN"])
def test_start_with_an_unrepresentable_number_is_a_bad_request_reply_not_a_500(kit, tmp_path, serve, master):  # noqa: F811
    """指摘 12。混ぜ方に、float に直せないほど大きい数・無限大・NaN が来ても、500 にならず 200 の bad_request。何も始まらない。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    srv, c = serve(r, make(r, gate=gate), gate)
    assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
    gains = ", ".join(f'"{n}": 1.0' for n in ms.ALL)
    muted = ", ".join(f'"{n}": false' for n in ms.ALL)
    for body in (f'{{"job": {JOB}, "format": "wav", "mix": {{"gains": {{{gains}}}, "muted": {{{muted}}}, "master": {master}}}}}',
                 f'{{"job": {JOB}, "format": "wav", "mix": {{"gains": {{{gains.replace("1.0", master, 1)}}}, "muted": {{{muted}}}, "master": 1.0}}}}'):
        assert post(c, "export_start", raw=body.encode("utf-8")) == (200, BAD_REQUEST_REPLY), body[:80]
    assert c.state()["export"]["status"] == exporter.STATUS_IDLE and c.state()["export"]["seq"] == 0
    assert r.listing() == []


def test_state_reply_shows_picking_while_the_save_dialog_is_open_even_beyond_the_poll_window(kit, tmp_path, serve):  # noqa: F811
    """指摘 13。保存の窓が開いている間（画面の POST が時間切れで先へ進んだ後も）、状態の返事の export.picking が真。閉じれば偽。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    opened, release = threading.Event(), threading.Event()

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        opened.set()
        release.wait()
        return str(r.dest_dir / f"out.{fmt}")

    srv, c = serve(r, make(r, gate=gate, saver=saver), gate)
    assert c.state()["export"]["picking"] is False
    th = threading.Thread(target=lambda: post(c, "export_pick", {"job": JOB, "format": "wav"}), daemon=True)
    th.start()
    try:
        assert opened.wait(support.tcfg()["outcome_wait_sec"])
        assert c.state()["export"]["picking"] is True
        assert c.state()["export"]["last_pick"] is None      # 窓が開いている間は、まだ前の結果（無い）のまま
        assert post(c, "export_start", start_body()) == (200, {"accepted": False, "reason": exporter.REASON_BUSY})
    finally:
        release.set()
        th.join(support.tcfg()["outcome_wait_sec"])
    after = c.state()["export"]
    assert after["picking"] is False and after["destination"] == {"name": "out.wav", "format": "wav"}
    assert after["last_pick"] == {"n": 1, "job": JOB, "accepted": True, "reason": None}   # HTTP の状態の返事にも出る


@pytest.mark.parametrize("where", ["start_file_inspection", "pick_refusal_check", "stop_waiting_for_the_run", "release_waiting_for_the_run"])
def test_state_reply_is_not_made_to_wait_by_file_inspection_or_cleanup(kit, tmp_path, serve, monkeypatch, where):  # noqa: F811
    """指摘 6・18。書き出しの始めのファイルの照会・保存先の確かめ・閉窓や別の曲の後始末の待ちのどれの間も、状態の問い合わせは返る。
    止め具は、問い合わせが済むまで外さない。待たされていれば、問い合わせは HTTP の時間切れ（`server_http_timeout_sec`）まで返らず、
    ここで落ちる（許す時間は、止め具が外れるまで返らない物を必ず超える値）。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    entered, proceed = threading.Event(), threading.Event()
    worker: threading.Thread
    results: list = []
    if where in ("stop_waiting_for_the_run", "release_waiting_for_the_run"):
        def stuck(stems_dir, dest, fmt, spec, *, cancel, **kw):  # noqa: ANN001, ANN003, ANN202
            entered.set()
            proceed.wait()                                   # やめる合図を見ずに居座る係
            raise mixdown.ExportCancelled()

        em = make(r, gate=gate, run=stuck)
        em._stop_wait = em._release_wait = support.tcfg()["outcome_wait_sec"]
        srv, c = serve(r, em, gate)
        assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
        assert post(c, "export_start", start_body())[1] == {"accepted": True}
        assert entered.wait(support.tcfg()["outcome_wait_sec"])
        if where == "stop_waiting_for_the_run":
            worker = threading.Thread(target=em.stop, daemon=True)
        else:
            other = tmp_path / "other.mp3"
            other.write_bytes(b"x")
            worker = threading.Thread(target=lambda: r.m.select(other), daemon=True)
        worker.start()
    else:
        em = make(r, gate=gate)
        srv, c = serve(r, em, gate)
        if where == "start_file_inspection":
            assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
            real = exporter._same_file

            def slow(a, b):  # noqa: ANN001, ANN202
                entered.set()
                proceed.wait()
                return real(a, b)

            monkeypatch.setattr(exporter, "_same_file", slow)
            worker = threading.Thread(target=lambda: results.append(post(c, "export_start", start_body())), daemon=True)
        else:
            real_refusal = em._dest_refusal

            def slow_refusal(dest, chosen):  # noqa: ANN001, ANN202
                entered.set()
                proceed.wait()
                return real_refusal(dest, chosen)

            em._dest_refusal = slow_refusal
            worker = threading.Thread(target=lambda: results.append(post(c, "export_pick", {"job": JOB, "format": "wav"})),
                                      daemon=True)
        worker.start()
    try:
        assert entered.wait(support.tcfg()["outcome_wait_sec"])
        for _ in range(3):
            t0 = time.monotonic()
            reply = c.state()
            assert time.monotonic() - t0 < _timeout() and "export" in reply
        assert srv.export.snapshot()["picking"] is (where == "pick_refusal_check")
    finally:
        proceed.set()
        worker.join(support.tcfg()["outcome_wait_sec"])
    if where in ("start_file_inspection", "pick_refusal_check"):
        assert results == [(200, {"accepted": True})]
    wait_status(em, "done", "cancelled", "failed", "idle")


# ---------------------------------------------------------------- 閉窓: 書き出しをやめてから配信口を止める
def test_stop_cancels_a_running_export_before_the_server_goes(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    pausing = Pausing()
    em = make(r, gate=gate, run=pausing)
    srv, c = serve(r, em, gate)
    assert post(c, "export_pick", {"job": JOB, "format": "wav"})[1] == {"accepted": True}
    assert post(c, "export_start", start_body())[1] == {"accepted": True}
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    t0 = time.monotonic()
    srv.stop()
    assert time.monotonic() - t0 < config.load()["window"]["server_stop_wait_sec"]
    snap = em.snapshot()
    assert (snap["status"], snap["reason"]) == (exporter.STATUS_CANCELLED, exporter.CANCEL_CLOSING)
    assert r.listing() == [] and ms.python_children() == []


def test_stop_order_is_export_first_then_the_http_server_and_survives_a_failing_export_stop(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    em = make(r, gate=gate)
    srv = AppServer(r.m, features=gate, export=em)
    srv.start()
    order: list[str] = []
    real_stop = em.stop
    real_shutdown = srv._httpd.shutdown

    def stop() -> None:
        order.append("export_stop")
        real_stop()
        raise RuntimeError("boom")

    def shutdown() -> None:
        order.append("httpd_shutdown")
        real_shutdown()

    em.stop = stop
    srv._httpd.shutdown = shutdown
    with pytest.raises(RuntimeError):
        srv.stop()
    assert order == ["export_stop", "httpd_shutdown"] and srv._httpd is None   # 失敗しても配信口は止まる


def test_closing_while_the_save_dialog_is_open_blocks_the_start_after_it_returns(kit, tmp_path):  # noqa: F811
    """保存の窓が開いている間に閉窓。`stop()` は窓を待たずに返り、窓から戻った `pick` の後の `start` は断られ、ファイルは出来ない。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    opened, release = threading.Event(), threading.Event()

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        opened.set()
        release.wait(support.tcfg()["outcome_wait_sec"])
        return str(r.dest_dir / f"out.{fmt}")

    em = make(r, gate=gate, saver=saver)
    srv = AppServer(r.m, features=gate, export=em)
    result: list = []
    th = threading.Thread(target=lambda: result.append(em.pick(JOB, "wav")), daemon=True)
    th.start()
    try:
        assert opened.wait(support.tcfg()["outcome_wait_sec"])
        t0 = time.monotonic()
        srv.stop()
        assert time.monotonic() - t0 < config.load()["window"]["server_stop_wait_sec"]
    finally:
        release.set()
        th.join(support.tcfg()["outcome_wait_sec"])
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_NO_RESULT)
    assert r.listing() == [] and ms.python_children() == []


# ---------------------------------------------------------------- 保存の窓（app/main.py の pick_save）
class _SaveWindow:
    def __init__(self, result) -> None:  # noqa: ANN001
        self.result, self.calls = result, []

    def create_file_dialog(self, kind, **kw):  # noqa: ANN001, ANN003, ANN201
        self.calls.append((kind, kw))
        return self.result


class _Wv:
    class FileDialog:
        SAVE = "save"


@pytest.mark.parametrize("lang", ["ja", "en"])
@pytest.mark.parametrize("fmt", ["mp3", "wav"])
def test_save_dialog_filter_passes_the_real_pywebview_parser(kit, tmp_path, lang, fmt):  # noqa: F811
    """保存の窓の絞り込みの名前が、窓の部品（pywebview）の本物の読み取りを通る（断られると窓が開かない。H78）。日本語・英語の両方。
    見る物: 窓へ渡る種類・初めの名前・初めの場所・`file_types` の全文・`parse_file_type` が (名前, `*.形式`) に分ける事・返ったパス。
    見ていない物: OS の本物の窓での表示と選択（実機の項目）。"""
    from webview.util import parse_file_type
    i18n.use(lang)
    app = main.App(kit.manager(), _Wv)
    app.window = _SaveWindow((str(tmp_path / f"x.{fmt}"),))
    assert app.pick_save(f"song.{fmt}", fmt, str(tmp_path)) == str(tmp_path / f"x.{fmt}")
    kind, kw = app.window.calls[0]
    assert kind == _Wv.FileDialog.SAVE and kw["save_filename"] == f"song.{fmt}" and kw["directory"] == str(tmp_path)
    assert len(kw["file_types"]) == 1
    label, pattern = parse_file_type(kw["file_types"][0])
    assert pattern == f"*.{fmt}" and re.fullmatch(r"[\w ]+", label), (label, pattern)
    if lang == "en":
        assert re.fullmatch(r"[A-Za-z0-9 ]+", label), label
    assert label == i18n.t(main.SAVE_LABEL_KEYS[fmt])    # 鍵が辞書に在る（無ければ、鍵の名前が返る）


def test_save_dialog_label_with_rejected_characters_still_opens(kit, monkeypatch):  # noqa: F811
    """辞書の名前に、窓の部品が受けない字（かっこ・記号）が混ざっても、空白に替えて窓は必ず開く。"""
    from webview.util import parse_file_type
    monkeypatch.setattr(main, "t", lambda key, **kw: "MP3 (audio) / file.")
    app = main.App(kit.manager(), _Wv)
    app.window = _SaveWindow(None)
    assert app.pick_save("a.mp3", "mp3", None) is None
    kw = app.window.calls[0][1]
    assert kw["directory"] == "" and parse_file_type(kw["file_types"][0])[1] == "*.mp3"


def test_save_dialog_without_a_window_returns_none_and_app_init_does_not_touch_the_dialog_kinds(kit):  # noqa: F811
    app = main.App(kit.manager(), object())          # 窓の部品に FileDialog が無くても、組み立ては通る（保存の窓は呼ばれるまで触らない）
    assert app.pick_save("a.wav", "wav", None) is None


def test_app_hands_its_save_dialog_to_the_export_manager(kit, tmp_path):  # noqa: F811
    """窓の側の `pick_save` が書き出しの管理の保存の窓になっている（`export_pick` が窓を通って、保存先の名前を置く）。"""
    r = Ready(kit, tmp_path)
    app = main.App(r.m, _Wv)
    app.window = _SaveWindow((str(r.dest_dir / "picked.wav"),))
    assert app.server.export.pick(JOB, "wav") == (True, None)
    assert app.server.export.snapshot()["destination"] == {"name": "picked.wav", "format": "wav"}
    assert app.window.calls[0][1]["save_filename"] == "song.wav"   # 初めの案は曲の名前（Ready の曲は song.mp3）


# ---------------------------------------------------------------- フォルダを開く（export_reveal）
def test_reveal_over_http_opens_only_the_remembered_file(kit, tmp_path, serve):  # noqa: F811
    """出来た後だけ受ける。開く相手は管理が覚えているファイルで、中身に付けたパスは読まない。開く道具は偽物（エクスプローラーは起こさない）。"""
    r = Ready(kit, tmp_path)
    gate = FeatureGate()
    calls: list[str] = []
    srv, c = serve(r, make(r, gate=gate, reveal=calls.append), gate)
    assert post(c, "export_reveal", {"job": JOB}) == (200, {"accepted": False, "reason": exporter.REASON_NO_RESULT})   # まだ出来ていない
    assert post(c, "export_pick", {"job": JOB, "format": "wav"}) == (200, {"accepted": True})
    assert post(c, "export_start", start_body()) == (200, {"accepted": True})
    assert wait_done(c, "done", "failed", "cancelled")["status"] == exporter.STATUS_DONE
    assert post(c, "export_reveal", {"job": JOB, "path": "C:/somewhere/else.exe"}) == (200, {"accepted": True})
    assert calls == [str(r.dest_dir / "out.wav")]
    assert post(c, "export_reveal", {"job": JOB + 1}) == (200, {"accepted": False, "reason": exporter.REASON_JOB_MISMATCH})
    assert post(c, "export_reveal", {"job": "1"}) == (200, {"accepted": False, "reason": exporter.REASON_BAD_REQUEST})
    assert post(c, "export_reveal", raw=b"[1,2]") == (200, {"accepted": False, "reason": exporter.REASON_BAD_REQUEST})
    assert len(calls) == 1
    (r.dest_dir / "out.wav").unlink()
    assert post(c, "export_reveal", {"job": JOB}) == (200, {"accepted": False, "reason": exporter.REASON_FILE_MISSING})
    assert len(calls) == 1


def test_reveal_over_http_is_refused_when_the_gate_is_closed(kit, tmp_path, serve):  # noqa: F811
    r = Ready(kit, tmp_path)
    calls: list[str] = []
    srv, c = serve(r, make(r, gate=CLOSED, reveal=calls.append), CLOSED)
    locked = {"accepted": False, "reason": features.REASON_LOCKED}
    assert post(c, "export_reveal", {"job": JOB}) == (200, locked)
    assert post(c, "export_reveal", raw=b"not json") == (200, locked)   # 中身が JSON でなくても、口が先
    assert calls == []
