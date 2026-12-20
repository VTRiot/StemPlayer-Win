"""M4-B1: 自己試験の Python の側（`python -m app.main --selftest <フォルダ>`・`SelfTestBench`）の試験。窓は出さない。

守っていること:
1. 入口がある。`--open` と同時なら、始める前に使い方の誤りで終わる
2. 起動のときの掃除をしない。渡したフォルダは、起動の前後で 1 バイトも変わらない
3. 渡したフォルダの 4 本と meta.json が合言葉つきの URL で取れる。合言葉の違い・上の階へ抜けるパスは 404
4. 人工の音 4 本が式どおり（長さ・先頭・末尾・抜き取り）
5. 元の曲（60 秒目から 3 秒）が、MP3 から読み直した値で取れる
6. 画面から送られた結果を JSON に書く。全部合格のときだけ終了コード 0
7. 結果が届かないまま時間が過ぎたら、全項目「測れなかった」・終了コード 1 で自分で終わる

窓は模型（`FakeWv`）。見せかけの画面は、別の係が配信口へ本物の HTTP で問い合わせる。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import threading
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import pytest
import soundfile as sf

import support
from app import main
from app.jobs import JobManager
from app.server import (SELFTEST_ITEMS, V_FAIL, V_PASS, V_UNMEASURED, AppServer, SelfTestBench, build_result,
                        synth_samples)
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config
from stemcore.decode import decode_mp3
from stemcore.stemset import META_NAME, STEM_NAMES, save_stems, stem_path

PICK_FRAMES = config.load()["selftest"]["pick_frames"]


def _tcfg() -> dict:
    return config.load()["tests"]


# ---------------------------------------------------------------------- 道具
def make_stems(folder: Path, frames: int | None = None) -> dict[str, np.ndarray]:
    """見せかけの 4 本と meta.json（値は乱数。取り違えが見分けられる）。"""
    frames = frames or _tcfg()["selftest_stem_frames"]
    rng = np.random.default_rng(20261216)
    stems = {n: rng.uniform(-1, 1, size=(frames, 2)).astype(np.float32) for n in STEM_NAMES}
    save_stems(folder, stems)
    (folder / META_NAME).write_text(json.dumps({"samples": frames}), encoding="utf-8")
    return stems


def snapshot(folder: Path) -> dict[str, str]:
    """フォルダの中の全ファイルの 相対パス → sha256（空のフォルダも名前で残す）。"""
    out = {}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "<dir>"
    return out


class Http:
    """窓の URL（http://127.0.0.1:<port>/<合言葉>/app/<ページ>）から、配信口へ問い合わせる道具。"""

    def __init__(self, url: str) -> None:
        sp = urlsplit(url)
        self.port, self.token = sp.port, sp.path.split("/")[1]

    def raw(self, method: str, path: str, body: bytes | None = None):  # noqa: ANN201
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=_tcfg()["server_http_timeout_sec"])
        try:
            conn.request(method, path, body=body, headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def get(self, rest: str, token: str | None = None):  # noqa: ANN201
        return self.raw("GET", f"/{self.token if token is None else token}/{rest}")

    def post_report(self, obj, token: str | None = None):  # noqa: ANN001, ANN201
        return self.raw("POST", f"/{self.token if token is None else token}/api/selftest_report", json.dumps(obj).encode())


def good_items(value=0.0, line=1.0) -> list[dict]:  # noqa: ANN001
    return [{"id": i, "verdict": V_PASS, "value": value, "line": line} for i in SELFTEST_ITEMS]


class FakeWindow:
    def __init__(self, destroy_error: Exception | None = None) -> None:
        self.destroyed = 0
        self.destroy_error = destroy_error

    def destroy(self) -> None:
        self.destroyed += 1
        if self.destroy_error:
            raise self.destroy_error


class FakeWv:
    """pywebview の模型。`start` は、見せかけの画面（別の係）を起こしてから、窓の関数を呼び、戻る（窓が消えた）。
    `early=True` なら、窓の関数を呼ばずに戻る（利用者が先に窓を閉じた）。"""

    class FileDialog:
        OPEN = "open"

    def __init__(self, page=None, *, destroy_error: Exception | None = None, early: bool = False) -> None:  # noqa: ANN001
        self.page, self.early = page, early
        self.window = FakeWindow(destroy_error)
        self.url: str | None = None
        self.page_error: list = []

    def create_window(self, title, url, **kw):  # noqa: ANN001, ANN003, ANN201
        self.url = url
        self.title = title
        return self.window

    def start(self, func, args, **kw):  # noqa: ANN001, ANN003, ANN201
        t = None
        if self.page is not None:
            def run() -> None:
                try:
                    self.page(Http(self.url))
                except BaseException as e:  # noqa: BLE001  画面の係の失敗は、試験の最後に見せる
                    self.page_error.append(e)
            t = threading.Thread(target=run, daemon=True)
            t.start()
        if not self.early:
            func(*args)
        if t is not None:
            t.join(_tcfg()["selftest_page_join_sec"])
            assert not t.is_alive(), "見せかけの画面の係が終わらない"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """自己試験を回す関数。渡すフォルダ・結果の置き場・本物の親（記録は一時フォルダ）・終わり方の記録。"""
    monkeypatch.delenv(main.ENV_WEBVIEW2_ARGS, raising=False)
    stems_dir = tmp_path / "stems_in"
    stems_dir.mkdir()
    stems = make_stems(stems_dir)
    out = tmp_path / "out" / "result.json"
    made: dict = {"exits": [], "servers": [], "factory_kw": []}

    def run(wv: FakeWv, *, deadline_sec: float | None = None, song: Path | None = None, bench_factory=None):  # noqa: ANN001, ANN202
        args = main.parse_args(["--selftest", str(stems_dir), "--selftest-out", str(out)])

        def manager_factory(**kw):  # noqa: ANN003, ANN202
            made["factory_kw"].append(kw)
            # 結果の置き場を渡したフォルダにしてある: 掃除が走れば、フォルダの中身が消える
            return JobManager.for_app(stems_root=stems_dir, logs_dir=tmp_path / "logs", **kw)

        def server_factory(mgr, picker=None, selftest=None):  # noqa: ANN001, ANN202
            s = AppServer(mgr, picker=picker, selftest=selftest)
            made["servers"].append(s)
            return s

        bf = bench_factory or (lambda d, o: SelfTestBench(d, o, song=song)) if song else bench_factory or SelfTestBench
        code = main.run_selftest(args, webview_module=wv, manager_factory=manager_factory, server_factory=server_factory,
                                 exit_fn=lambda: made["exits"].append(1),
                                 deadline_sec=_tcfg()["selftest_wait_sec"] if deadline_sec is None else deadline_sec,
                                 bench_factory=bf)
        assert not wv.page_error, wv.page_error
        return code

    made.update(stems_dir=stems_dir, stems=stems, out=out)
    yield run, made
    for s in made["servers"]:
        AppServer.stop(s)


def read_result(out: Path) -> dict:
    return json.loads(out.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- 1: 入口と使い方の誤り
def test_selftest_args_ok(tmp_path):
    a = main.parse_args(["--selftest", str(tmp_path)])
    assert a.selftest == str(tmp_path) and a.open is None and a.selftest_out is None
    b = main.parse_args(["--selftest", str(tmp_path), "--selftest-out", str(tmp_path.parent / "r.json")])
    assert b.selftest_out == str(tmp_path.parent / "r.json")
    assert main.parse_args([]).selftest is None and main.parse_args(["--open", "x.mp3"]).selftest is None  # ふつうの起動の引数は同じ


def test_selftest_with_open_is_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        main.parse_args(["--selftest", str(tmp_path), "--open", "x.mp3"])
    assert e.value.code == 2 and "同時に使えない" in capsys.readouterr().err


def test_selftest_with_open_ends_before_window_starts(tmp_path):
    """run() 経由でも、始める前に終わる（配信口・窓・親のどれも作らない）。"""
    touched: list = []

    def boom(*a, **kw):  # noqa: ANN002, ANN003
        touched.append(1)
        raise AssertionError("始めてはいけない")

    with pytest.raises(SystemExit) as e:
        main.run(["--selftest", str(tmp_path), "--open", "x.mp3"], webview_module=object(), manager_factory=boom,
                 server_factory=boom)
    assert e.value.code == 2 and not touched


@pytest.mark.parametrize("argv_fn,word", [
    (lambda t: ["--selftest", str(t / "nothing")], "フォルダが無い"),
    (lambda t: ["--selftest-out", str(t / "r.json")], "一緒に使う"),
    (lambda t: ["--selftest", str(t), "--selftest-out", str(t / "inside.json")], "渡したフォルダの中には置けない"),
    (lambda t: ["--selftest", str(t), "--selftest-out", str(t / "sub" / ".." / "x.json")], "渡したフォルダの中には置けない"),
    (lambda t: ["--selftest"], ""),
])
def test_selftest_args_usage_errors(tmp_path, capsys, argv_fn, word):
    with pytest.raises(SystemExit) as e:
        main.parse_args(argv_fn(tmp_path))
    assert e.value.code == 2 and word in capsys.readouterr().err


def test_selftest_default_out_path_is_in_repo_work_dir(tmp_path):
    a = main.parse_args(["--selftest", str(tmp_path)])
    assert main.selftest_out_path(a) == (config.REPO_ROOT / config.load()["selftest"]["result_path"]).resolve()
    assert (config.REPO_ROOT / "_work") in main.selftest_out_path(a).parents


# ---------------------------------------------------------------------- 2・6・7: 流れ全体（掃除なし・結果・終わり方）
def test_selftest_all_pass_flow_exit0_and_folder_untouched(rig):
    """画面が全項目「合格」を送る → 結果の JSON・終了コード 0・窓を閉じる。渡したフォルダは 1 バイトも変わらない。
    親の結果の置き場を、渡したフォルダにしてある。起動のときの掃除が走れば、ここでフォルダの中身が消える。"""
    run, made = rig
    (made["stems_dir"] / "keepme.txt").write_text("掃除されない印", encoding="utf-8")
    (made["stems_dir"] / "sub").mkdir()
    before = snapshot(made["stems_dir"])
    assert len(before) >= 7

    def page(h: Http) -> None:
        assert h.get("selftest/info.json")[0] == 200
        st, body = h.post_report({"items": good_items(), "info": {"load_ms": 1234}})
        assert st == 200 and json.loads(body) == {"accepted": True}

    wv = FakeWv(page)
    assert run(wv) == 0
    assert snapshot(made["stems_dir"]) == before  # 前後で同じ（名前・中身）
    assert made["factory_kw"] == [{"clean_on_start": False, "exit_fn": made["factory_kw"][0]["exit_fn"]}]
    assert made["exits"] == [1] and wv.window.destroyed == 1
    assert wv.url.endswith("/app/" + config.load()["selftest"]["page"])
    res = read_result(made["out"])
    assert res["overall"] == V_PASS and res["exit_code"] == 0 and res["reason"] == "reported"
    assert [i["id"] for i in res["items"]] == list(SELFTEST_ITEMS) and res["info"] == {"load_ms": 1234}
    assert res["counts"] == {V_PASS: 10, V_FAIL: 0, V_UNMEASURED: 0}
    assert not list(made["out"].parent.glob("*.tmp"))  # 書きかけの物は残らない


def test_selftest_one_fail_exit1(rig):
    run, made = rig
    items = good_items()
    items[4] = {"id": "S1-5", "verdict": V_FAIL, "value": 1, "line": 0, "detail": "位置が 1 ずれた"}

    def page(h: Http) -> None:
        assert h.post_report({"items": items})[0] == 200

    assert run(FakeWv(page)) == 1
    res = read_result(made["out"])
    assert res["overall"] == V_FAIL and res["exit_code"] == 1
    assert [i["verdict"] for i in res["items"]].count(V_PASS) == 9 and res["items"][4]["detail"] == "位置が 1 ずれた"


def test_selftest_timeout_writes_all_unmeasured_and_ends_itself(rig):
    """結果が届かないまま上限を過ぎたら、全項目「測れなかった」・終了コード 1・窓も配信口も閉じて終わる。"""
    run, made = rig
    wv = FakeWv(None)
    assert run(wv, deadline_sec=_tcfg()["selftest_wait_sec"]) == 1
    res = read_result(made["out"])
    assert res["reason"] == "timeout" and res["overall"] == V_UNMEASURED and res["exit_code"] == 1
    assert [i["verdict"] for i in res["items"]] == [V_UNMEASURED] * 10
    assert all("届かなかった" in i["detail"] for i in res["items"])
    assert wv.window.destroyed == 1 and made["exits"] == [1]
    srv = made["servers"][0]
    assert srv._httpd is None  # 配信口は止まっている
    with pytest.raises(OSError):  # 本当に、つながらない
        http.client.HTTPConnection("127.0.0.1", Http(wv.url).port, timeout=_tcfg()["server_probe_timeout_sec"]).request("GET", "/")


def test_selftest_window_closed_before_report(rig):
    """利用者が先に窓を閉じた（結果が届いていない）: 全項目「測れなかった」・終了コード 1。"""
    run, made = rig
    assert run(FakeWv(None, early=True)) == 1
    res = read_result(made["out"])
    assert res["reason"] == "window_closed" and res["overall"] == V_UNMEASURED
    assert made["exits"] == [1]


def test_selftest_destroy_failure_still_writes_and_exits(rig):
    """窓を閉じる操作が失敗しても、結果は書いてあり、親は終わる所まで進む（後始末は 1 回）。"""
    run, made = rig

    def page(h: Http) -> None:
        h.post_report({"items": good_items()})

    assert run(FakeWv(page, destroy_error=RuntimeError("destroy failed"))) == 0
    assert read_result(made["out"])["overall"] == V_PASS
    assert made["exits"] == [1]  # 2 回呼ばない


def test_selftest_second_report_refused_and_first_kept(rig):
    run, made = rig
    seen: list = []

    def page(h: Http) -> None:
        seen.append(h.post_report({"items": good_items()}))
        seen.append(h.post_report({"items": []}))  # 窓が閉じる前に 2 回目が届いても、最初の結果を変えない

    run(FakeWv(page))
    assert json.loads(seen[0][1]) == {"accepted": True}
    assert read_result(made["out"])["overall"] == V_PASS


def test_selftest_result_write_failure_is_exit1(rig, tmp_path):
    """結果が書けなかったら、全項目合格でも終了コードは 1。書けなかった印が残る。"""
    run, made = rig
    (tmp_path / "blocker").write_text("x", encoding="utf-8")
    seen: list = []

    def bf(d, o):  # noqa: ANN001, ANN202
        return SelfTestBench(d, tmp_path / "blocker" / "result.json")  # 親が「ファイル」なので、書けない

    def page(h: Http) -> None:
        seen.append(h.post_report({"items": good_items()}))

    assert run(FakeWv(page), bench_factory=bf) == 1
    assert json.loads(seen[0][1]) == {"accepted": False}


def test_selftest_run_dispatch_from_run(rig, tmp_path, monkeypatch):
    """`run(argv)` が --selftest を自己試験の道へ渡す（ふつうの起動の道は通らない）。"""
    run, made = rig
    called: list = []
    monkeypatch.setattr(main, "run_selftest", lambda args, **kw: called.append((args.selftest, kw["exit_fn"])))
    main.run(["--selftest", str(made["stems_dir"])], webview_module="wv", exit_fn=None)
    assert called == [(str(made["stems_dir"]), None)]


# ---------------------------------------------------------------------- 3・4・5: 素材の配り
@pytest.fixture
def bench_server(tmp_path, kit):  # noqa: F811
    """自己試験の配信口（窓なし）。親は掃除をしない本物。"""
    stems_dir = tmp_path / "stems_in"
    stems_dir.mkdir()
    stems = make_stems(stems_dir)
    made: list[AppServer] = []

    def make(song=None, with_bench=True):  # noqa: ANN001, ANN202
        bench = SelfTestBench(stems_dir, tmp_path / "res.json", song=song) if with_bench else None
        srv = AppServer(kit.manager(), selftest=bench)
        srv.start()
        made.append(srv)
        return srv, Http(srv.url), bench

    yield make, stems_dir, stems
    for s in made:
        s.stop()


def test_selftest_serves_given_folder_by_token(bench_server):
    make, stems_dir, _stems = bench_server
    srv, h, _b = make()
    job = config.load()["selftest"]["job"]
    for name in ("vocals.wav", "drums.wav", "bass.wav", "other.wav", META_NAME):
        st, data = h.get(f"selftest/real/stems/{job}/{name}")
        assert st == 200 and data == (stems_dir / name).read_bytes(), name
    tok = srv.token
    for bad in ("wrong", "", tok[:-1], tok + "x"):
        for rest in (f"selftest/real/stems/{job}/vocals.wav", "selftest/info.json", f"selftest/syn/stems/{job}/vocals.wav"):
            assert h.get(rest, token=bad)[0] == 404, (bad, rest)
    assert h.raw("GET", f"/selftest/real/stems/{job}/vocals.wav")[0] == 404  # 合言葉の欄が無い
    assert h.post_report({"items": []}, token="wrong")[0] == 404


@pytest.mark.parametrize("rest", [
    "selftest/real/stems/1/../vocals.wav", "selftest/real/stems/1/..%2fvocals.wav", "selftest/real/stems/1/%2e%2e/x",
    "selftest/real/stems/1/vocals.wav.bak", "selftest/real/stems/1/Vocals.wav", "selftest/real/stems/1/vocals.wav%20",
    "selftest/real/stems/1/keepme.txt", "selftest/real/stems/2/vocals.wav", "selftest/real/stems/01/vocals.wav",
    "selftest/real/stems/+1/vocals.wav", "selftest/real/stems/1/", "selftest/real/stems/1", "selftest/real/vocals.wav",
    "selftest/real/stems/1/vocals.wav/extra", "selftest/other/stems/1/vocals.wav", "selftest/real/info.json",
    "selftest/syn/stems/1/keepme.txt", "selftest/syn/stems/1/vocals.wav.bak", "selftest/syn/stems/2/vocals.wav",
    "selftest/", "selftest", "selftest/mix_cut.wav/x", "selftest/info.json/x", "selftest/report",
    "../selftest/info.json", "selftest/real/stems/1/..\\vocals.wav",
])
def test_selftest_paths_not_found(bench_server, rest):
    make, stems_dir, _ = bench_server
    (stems_dir / "keepme.txt").write_text("出してはいけない", encoding="utf-8")
    (stems_dir / "vocals.wav.bak").write_bytes(b"bak")
    _srv, h, _b = make()
    st, data = h.get(rest)
    assert st == 404 and data == b"", rest


def test_selftest_routes_absent_without_bench(bench_server):
    """ふつうの起動（自己試験の入れ物なし）では、自己試験の経路はどれも 404。"""
    make, _stems_dir, _ = bench_server
    _srv, h, _b = make(with_bench=False)
    for rest in ("selftest/info.json", "selftest/mix_cut.wav", "selftest/real/stems/1/vocals.wav", "selftest/syn/stems/1/vocals.wav"):
        assert h.get(rest)[0] == 404, rest
    assert h.post_report({"items": good_items()})[0] == 404


def test_selftest_syn_values_follow_the_formula(bench_server):
    """人工の音 4 本: 長さ 882000・float32・左 (n+1)÷2^20×2^-(p+1)・右は左の 1/32。先頭・末尾・抜き取りを、式から別に計算した値と比べる。"""
    make, _stems_dir, _ = bench_server
    _srv, h, _b = make()
    job = config.load()["selftest"]["job"]
    frames = 20 * 44100
    assert frames == 882000
    picks = [0, 1, 2, 127, 128, 44100, 441001, 700000, frames - 2, frames - 1]
    for p, part in enumerate(STEM_NAMES):
        st, data = h.get(f"selftest/syn/stems/{job}/{part}.wav")
        assert st == 200
        info = sf.info(__import__("io").BytesIO(data))
        assert (info.frames, info.samplerate, info.channels, info.subtype, info.format) == (frames, 44100, 2, "FLOAT", "WAV")
        arr, _ = sf.read(__import__("io").BytesIO(data), dtype="float32", always_2d=True)
        for n in picks:
            left = np.float32((n + 1) / 2 ** 20 * 2.0 ** -(p + 1))  # 式を、配信口の実装とは別に書き下した値
            right = np.float32((n + 1) / 2 ** 20 * 2.0 ** -(p + 1) / 32)
            assert arr[n, 0] == left and arr[n, 1] == right, (part, n)
        assert arr[0, 0] > 0  # 番号 0 でも値は 0 にならない
        assert arr.dtype == np.float32
    st, data = h.get(f"selftest/syn/stems/{job}/{META_NAME}")
    assert st == 200 and json.loads(data)["samples"] == frames  # loader.js が meta.json の samples を要る


def test_synth_samples_is_exact_for_all_frames():
    """全サンプルで、左の値が n で一意に決まり（隣り合うサンプルの差が一定）、K の読み取りが成り立つこと。"""
    frames = 20 * 44100
    x = synth_samples(0, frames, 20, 32)
    assert x.shape == (frames, 2) and x.dtype == np.float32
    step = np.diff(x[:, 0].astype(np.float64))
    assert np.all(step == step[0]) and step[0] == 2.0 ** -20 * 0.5  # n が 1 ずつ進めば、左は一定の幅で進む（float32 で正確）
    assert np.all(x[:, 1] * 32 == x[:, 0])  # 右は左の 1/32（2 のべきなので float32 で正確）


def test_selftest_info_has_python_side_samples_from_given_folder(bench_server):
    """S2-1 の「Python が書いた値」: 渡したフォルダの WAV を Python が読み直した抜き取り。曲より先の位置は渡さず、最後のサンプルは必ず入る。"""
    make, stems_dir, stems = bench_server
    _srv, h, _b = make()
    st, data = h.get("selftest/info.json")
    assert st == 200
    info = json.loads(data)
    frames = stems["vocals"].shape[0]
    assert info["job"] == config.load()["selftest"]["job"] and info["parts"] == list(STEM_NAMES)
    assert info["items"] == list(SELFTEST_ITEMS) and info["syn_frames"] == 882000
    assert info["cut_start"] == 60 * 44100 and info["cut_frames"] == 3 * 44100 and info["ramp_scale"] == 2 ** 20
    assert info["bases"] == {"real": "selftest/real/", "syn": "selftest/syn/"} and info["report"] == "api/selftest_report"
    want_idx = sorted({i for i in PICK_FRAMES if i < frames} | {frames - 1})
    assert max(PICK_FRAMES) > frames, "試験の前提: 長い位置は曲の外になる"
    for name in STEM_NAMES:
        r = info["real"][name]
        assert r["frames"] == frames and r["subtype"] == "FLOAT" and r["bytes"] == stem_path(stems_dir, name).stat().st_size
        assert [s["i"] for s in r["samples"]] == want_idx
        for s in r["samples"]:  # 渡したフォルダの値と一致（作った配列とも照合）
            assert np.float32(s["l"]) == stems[name][s["i"], 0] and np.float32(s["r"]) == stems[name][s["i"], 1]


def test_selftest_info_survives_unreadable_stem(bench_server):
    """4 本のうち 1 本が壊れている・無い: info は返り、その 1 本だけ error（画面は「測れなかった」にできる）。"""
    make, stems_dir, _ = bench_server
    stem_path(stems_dir, "bass").write_bytes(b"not a wav")
    stem_path(stems_dir, "other").unlink()
    _srv, h, _b = make()
    info = json.loads(h.get("selftest/info.json")[1])
    assert "error" in info["real"]["bass"] and "error" in info["real"]["other"]
    assert "samples" in info["real"]["vocals"] and "samples" in info["real"]["drums"]
    assert h.get("selftest/real/stems/1/other.wav")[0] == 404


@pytest.fixture(scope="module")
def designated_song() -> Path:
    p = config.REPO_ROOT / _tcfg()["song"]
    if not p.is_file():
        pytest.skip(f"指定の曲が無い: {p}")
    return p


def test_selftest_mix_cut_is_reread_from_mp3(bench_server, designated_song):
    """元の曲（60 秒目から 3 秒）が、MP3 から読み直した値で取れる。4 本の和ではない（見せかけの 4 本は乱数で、曲と無関係）。"""
    make, _stems_dir, stems = bench_server
    _srv, h, _b = make(song=designated_song)
    st, data = h.get("selftest/mix_cut.wav")
    assert st == 200
    got, rate = sf.read(__import__("io").BytesIO(data), dtype="float32", always_2d=True)
    start, n = 60 * 44100, 3 * 44100
    assert rate == 44100 and got.shape == (n, 2)
    want = decode_mp3(designated_song).samples[start:start + n]  # 分離のときと同じ読み方（stemcore の読み込み）
    assert np.array_equal(got, want)
    summed = sum(stems[k] for k in STEM_NAMES)
    assert not np.allclose(got[: summed.shape[0]], summed[: got.shape[0]])  # 4 本の和から作っていない
    assert float(np.abs(got).max()) > 0  # 無音を渡していない


def test_selftest_mix_cut_missing_or_short_song_is_404_with_reason(bench_server, tmp_path, cut30):
    """曲が無い・曲が短い（切り出せない）: 404 にして理由を残す（無音や短い音を黙って渡さない）。"""
    make, _stems_dir, _ = bench_server
    _srv, h, bench = make(song=tmp_path / "no_such.mp3")
    assert h.get("selftest/mix_cut.wav")[0] == 404 and "mix_cut_error" in bench.notes
    _srv2, h2, bench2 = make(song=cut30)  # 30 秒の MP3: 60 秒目から 3 秒は取れない
    assert h2.get("selftest/mix_cut.wav")[0] == 404 and "曲が短い" in bench2.notes["mix_cut_error"]


# ---------------------------------------------------------------------- 6: 結果の形（build_result）
def test_build_result_all_pass_is_exit0():
    r = build_result({"items": good_items()}, "reported")
    assert r["overall"] == V_PASS and r["exit_code"] == 0 and r["counts"] == {V_PASS: 10, V_FAIL: 0, V_UNMEASURED: 0}
    assert [i["id"] for i in r["items"]] == list(SELFTEST_ITEMS)


@pytest.mark.parametrize("name,mutate,want_verdict,word", [
    ("none", lambda it: None, V_UNMEASURED, "届かなかった"),
    ("not-dict", lambda it: [1, 2], V_UNMEASURED, "辞書でない"),
    ("items-not-list", lambda it: {"items": "x"}, V_UNMEASURED, "配列でない"),
    ("empty", lambda it: {"items": []}, V_UNMEASURED, "届かなかった"),
])
def test_build_result_bad_payload_all_unmeasured(name, mutate, want_verdict, word):
    r = build_result(mutate(good_items()), "reported")
    assert [i["verdict"] for i in r["items"]] == [want_verdict] * 10 and r["exit_code"] == 1
    assert all(word in i["detail"] for i in r["items"]), name


def test_build_result_fail_dominates_and_unmeasured_blocks():
    items = good_items()
    items[0]["verdict"] = V_UNMEASURED
    assert build_result({"items": items}, "reported")["overall"] == V_UNMEASURED
    items[1]["verdict"] = V_FAIL
    r = build_result({"items": items}, "reported")
    assert r["overall"] == V_FAIL and r["exit_code"] == 1


@pytest.mark.parametrize("bad", [
    {"id": "S1-1", "verdict": "ok", "value": 0, "line": 1},          # 語が違う
    {"id": "S1-1", "verdict": "PASS", "value": 0, "line": 1},
    {"id": "S1-1", "verdict": True, "value": 0, "line": 1},
    {"id": "S1-1", "verdict": None, "value": 0, "line": 1},
    {"id": "S1-1", "value": 0, "line": 1},                           # 判定が無い
    {"id": "S1-1", "verdict": V_PASS, "line": 1},                    # 測った値が無い
    {"id": "S1-1", "verdict": V_PASS, "value": 0},                   # 線の値が無い
    {"id": "S1-1", "verdict": V_PASS, "value": None, "line": 1},
    {"id": "S1-1", "verdict": V_PASS, "value": 0, "line": None},
])
def test_build_result_never_turns_broken_entry_into_pass(bad):
    items = good_items()
    items[0] = bad
    r = build_result({"items": items}, "reported")
    assert r["items"][0]["verdict"] == V_UNMEASURED and r["exit_code"] == 1 and r["overall"] == V_UNMEASURED
    assert r["items"][0]["detail"]


def test_build_result_value_zero_is_a_valid_measured_value():
    """測った値が 0（差が 0）は、有効な値。「値が無い」と区別する（0 を偽として落とさない）。"""
    items = good_items(value=0, line=0)
    assert build_result({"items": items}, "reported")["exit_code"] == 0


def test_build_result_duplicate_unknown_and_missing_ids():
    items = good_items()
    items.append({"id": "S1-1", "verdict": V_FAIL, "value": 1, "line": 0})   # 重複
    items.append({"id": "S9-9", "verdict": V_PASS, "value": 1, "line": 1})    # 知らない番号
    items.append("junk")
    del items[9]                                                              # S2-3 が届かない
    r = build_result({"items": items}, "reported")
    by = {i["id"]: i for i in r["items"]}
    assert by["S1-1"]["verdict"] == V_UNMEASURED and "複数" in by["S1-1"]["detail"]
    assert by["S2-3"]["verdict"] == V_UNMEASURED and "届かなかった" in by["S2-3"]["detail"]
    assert r["extra_ids"] == ["S9-9", None] and r["exit_code"] == 1 and len(r["items"]) == 10


def test_bench_finalize_writes_once(tmp_path):
    stems = tmp_path / "s"
    stems.mkdir()
    out = tmp_path / "o" / "r.json"
    b = SelfTestBench(stems, out)
    assert b.exit_code == 1 and not b.finished.is_set()  # 書けるまでは 1
    first = b.finalize("timeout")
    assert first["written"] and b.finished.is_set() and read_result(out)["reason"] == "timeout"
    assert b.submit({"items": good_items()}) is False  # 時間切れの後は受けない
    assert b.finalize("reported", {"items": good_items()})["written"] is False
    assert read_result(out)["reason"] == "timeout" and b.exit_code == 1
