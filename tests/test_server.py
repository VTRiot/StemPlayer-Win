"""配信口（app/server.py）の試験（計画 §3-4・§4-1 の Y2。M3-B1）。

親は本物の `JobManager`（子・束・時計は偽物。tests/jobs_support.py と test_jobs_select_load.py の道具を使う）。
配信口は本物の 127.0.0.1 の口で、http.client から本物のつなぎ方で問い合わせる。窓も画面も出さない。
結果のフォルダ・画面の部品は pytest の一時フォルダの中だけに作る（本物の _work/ には触らない）。

受け口 × 親の状態（A・S・B・C・D・R・G）× 合言葉の有り無し、の表。
"""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from pathlib import Path

import psutil
import pytest

import support
from app import jobs
from app.jobs import STATE_A, STATE_B, STATE_C, STATE_D, STATE_G, STATE_R, STATE_S
from app.server import POST_ROUTES, RESULT_FILES, SERVED_STATES, AppServer
from jobs_support import done_line, kit, wait_decided  # noqa: F401  (kit は試験の道具)
from stemcore import config
from test_jobs_select_load import Clock, _in_state, _mp3

ALL = [STATE_A, STATE_S, STATE_B, STATE_C, STATE_D, STATE_R, STATE_G]
EXTRA_FILES = ("extra.wav", "other.json", "vocals.wav.bak", "notes.txt")  # 結果のフォルダにある、5 つ以外のファイル
STATE_KEYS = {"state", "job", "select_id", "name", "error", "notice", "progress", "features", "export", "memory", "source_kind", "playlist"}  # memory は P2-5 で足した（音量・位置の覚え）。source_kind は P2-6b-0 段 1b で足した（結果の種類）。playlist は P2-6b 段 3c-1 で足した（列の版の番号と、まとめて足す窓の印）


def _timeout() -> float:
    return support.tcfg()["server_http_timeout_sec"]


class Client:
    """配信口へ問い合わせる道具。1 件ごとに接続を作る（使い回さない）。"""

    def __init__(self, srv: AppServer) -> None:
        self.srv = srv

    def raw(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):  # noqa: ANN201
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=_timeout())
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    def get(self, rest: str, token: str | None = None):  # noqa: ANN201
        return self.raw("GET", f"/{self.srv.token if token is None else token}/{rest}")

    def post(self, route: str, obj=None, token: str | None = None, raw: bytes | None = None):  # noqa: ANN001, ANN201
        body = raw if raw is not None else json.dumps(obj).encode("utf-8")
        return self.raw("POST", f"/{self.srv.token if token is None else token}/api/{route}", body,
                        {"Content-Type": "application/json"})

    def state(self) -> dict:
        st, _h, data = self.get("api/state")
        assert st == 200
        return json.loads(data.decode("utf-8"))


@pytest.fixture
def served(kit, tmp_path):  # noqa: F811
    """配信口を起こす関数。試験の後に全部止める。画面の部品は tmp_path/web に置く。"""
    made: list[AppServer] = []

    def make(m, *, picker=None, web_files: dict | None = None) -> tuple[AppServer, Client]:  # noqa: ANN001
        web = tmp_path / "web"
        web.mkdir(exist_ok=True)
        for name, text in (web_files if web_files is not None else {"index.html": "<html>idx</html>"}).items():
            (web / name).write_text(text, encoding="utf-8")
        srv = AppServer(m, web_dir=web, picker=picker)
        srv.start()
        made.append(srv)
        return srv, Client(srv)

    yield make
    for s in made:
        s.stop()


def _put_results(rec) -> dict[str, bytes]:  # noqa: ANN001
    """今のジョブの結果のフォルダに 5 ファイルを置く。中身は「名前とジョブの番号」入り（取り違えを見分ける印）。"""
    out = Path(rec.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    size = support.tcfg()["server_stub_bytes"]
    made = {}
    for name in RESULT_FILES:
        data = f"{name}|job{rec.job}|".encode().ljust(size, b".")
        (out / name).write_bytes(data)
        made[name] = data
    for extra in EXTRA_FILES:  # 5 つ以外の名前（同じ種類の拡張子も）。出してはいけない
        (out / extra).write_bytes(b"not for the screen")
    return made


def _to_d_again(kit, m, tmp_path, name: str):  # noqa: ANN001, ANN202
    """R（か S）から別の曲を選び直して「分離」→ D まで進める。新しいジョブの記録を返す。"""
    assert m.select(_mp3(tmp_path, name))["accepted"]
    assert m.start(), (m.snapshot(), m.log.entries)
    rec = m.current
    kit.children[-1].finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert m.state == STATE_D, (m.state, m.log.entries)
    return rec


# ---------------------------------------------------------------- Y2: 合言葉・範囲・ジョブ・状態（受け入れ条件 2）
@pytest.mark.parametrize("state", ALL)
def test_server_token_and_scope(kit, served, state):  # noqa: F811
    """今のジョブの 5 ファイルが出るのは、合言葉が合い、状態が D か R で、ジョブの番号が今のジョブのときだけ。
    それ以外（合言葉の違い・上の階へ抜ける形・ほかのジョブ・ほかの名前・D と R 以外の状態）は 404。"""
    m, rec = _in_state(kit, state)
    srv, c = served(m)
    job = rec.job if rec is not None else 1
    made = _put_results(rec) if rec is not None else {}
    assert m.state == state

    # 合言葉が合う・今のジョブ・5 ファイル: D と R のときだけ 200 で、置いた中身がそのまま
    for name in RESULT_FILES:
        st, _h, data = c.get(f"stems/{job}/{name}")
        if state in SERVED_STATES:
            assert st == 200 and data == made[name], (state, name, st)
        else:
            assert st == 404 and data == b"", (state, name, st)

    # 画面の部品と問い合わせは、どの状態でも出す（合言葉が合うとき）
    assert c.get("app/index.html")[0] == 200 and c.get("api/state")[0] == 200

    # どの状態でも 404: 合言葉の違い（違う・空・前半だけ・後ろに足した・無い）
    tok = srv.token
    for bad in ("wrong", "", tok[:-1], tok + "x", tok.upper() if tok.upper() != tok else tok + "y"):
        for rest in (f"stems/{job}/vocals.wav", "api/state", "app/index.html"):
            assert c.get(rest, token=bad)[0] == 404, (state, bad, rest)
    assert c.raw("GET", f"/stems/{job}/vocals.wav")[0] == 404  # 合言葉の欄が無い

    # どの状態でも 404: 上の階へ抜ける形・別の書き方・5 つ以外の名前・別のジョブ
    vocals = f"stems/{job}/vocals.wav"
    sneaky = [
        f"stems/{job}/../{job}/vocals.wav", f"stems/{job}/..%2fvocals.wav", f"stems/{job}/%2e%2e/vocals.wav",
        f"stems/{job}/..\\vocals.wav", f"stems/{job}/vocals.wav.", f"stems/{job}/vocals.wav%20", f"stems/{job}/VOCALS.WAV",
        f"stems/{job}/marker.txt", f"stems/{job}/meta.json.tmp", *[f"stems/{job}/{x}" for x in EXTRA_FILES], f"stems/{job}/", f"stems/{job}",
        f"stems/0{job}/vocals.wav", f"stems/+{job}/vocals.wav", f"stems/{job}.0/vocals.wav", f"stems/%31/vocals.wav",
        f"stems/{job + 1}/vocals.wav", "stems/0/vocals.wav", "stems/-1/vocals.wav", f"stems/{job}/vocals.wav/x",
        "stems/../api/state", "stems", "stems/", f"stems/{job}/..", f"{vocals}/", f"%20{vocals}",
    ]
    for rest in sneaky:
        assert c.get(rest)[0] == 404, (state, rest)
    if state in SERVED_STATES:  # D・R のときも、上の形は 404 のまま、正しい形だけが 200（同じ状態で食い違わない）
        assert c.get(vocals)[0] == 200


def test_server_other_job_is_404(kit, served, tmp_path):  # noqa: F811
    """ほかのジョブの結果は、今のジョブが D・R でも出さない（前の曲の音が混ざらない）。"""
    m, rec1 = _in_state(kit, STATE_R)
    srv, c = served(m)
    _put_results(rec1)
    assert c.get(f"stems/{rec1.job}/vocals.wav")[0] == 200

    # R から選び直す（S）: 前のジョブは「今のジョブ」ではない。親は結果を消し、配信口も出さない
    assert m.select(_mp3(tmp_path, "second.mp3"))["accepted"] and m.state == STATE_S
    assert c.get(f"stems/{rec1.job}/vocals.wav")[0] == 404

    # 新しいジョブが D になったら、新しいジョブだけが出て、前のジョブは 404 のまま
    assert m.start()
    rec2 = m.current
    kit.children[-1].finish(0, [done_line(rec2.job)])
    wait_decided(rec2)
    assert m.state == STATE_D and rec2.job != rec1.job
    made2 = _put_results(rec2)
    assert c.get(f"stems/{rec1.job}/vocals.wav")[0] == 404
    st, _h, data = c.get(f"stems/{rec2.job}/vocals.wav")
    assert st == 200 and data == made2["vocals.wav"] and f"job{rec2.job}|".encode() in data


def test_server_stops_serving_when_load_times_out(kit, served):  # noqa: F811
    """D のまま読み込みの時間（60 秒）が過ぎたら、問い合わせの時点で →A になり、結果は出さない。"""
    m, rec = _in_state(kit, STATE_D)
    _srv, c = served(m)
    _put_results(rec)
    assert c.get(f"stems/{rec.job}/vocals.wav")[0] == 200
    m._clock.t += m.load_wait_sec + 1
    assert c.get(f"stems/{rec.job}/vocals.wav")[0] == 404
    assert m.state == STATE_A


# ---------------------------------------------------------------- 画面の部品
def test_server_web_files_scope(kit, served, tmp_path):  # noqa: F811
    """画面の部品は、置き場の直下にある決まった拡張子の物だけ。上の階・下の階・ほかの拡張子・一覧に無い名前は 404。"""
    m, _rec = _in_state(kit, STATE_A)
    srv, c = served(m, web_files={"index.html": "<html>i</html>", "style.css": "b{}", "ui.js": "x=1",
                                  "notes.txt": "private", "tool.py": "print(1)"})
    web = tmp_path / "web"
    (web / "sub").mkdir()
    (web / "sub" / "deep.js").write_text("deep", encoding="utf-8")
    (tmp_path / "outside.js").write_text("outside", encoding="utf-8")
    (web / "dir.js").mkdir()

    for name, ctype, body in (("index.html", "text/html", b"<html>i</html>"), ("style.css", "text/css", b"b{}"),
                              ("ui.js", "text/javascript", b"x=1")):
        st, h, data = c.get(f"app/{name}")
        assert st == 200 and data == body and h["content-type"].startswith(ctype), (name, st, h)
        assert h["cache-control"] == "no-store"
    for rest in ("app/notes.txt", "app/tool.py", "app/sub/deep.js", "app/sub", "app/dir.js", "app/INDEX.HTML",
                 "app/index.html.", "app/../outside.js", "app/..%2foutside.js", "app/..\\outside.js", "app/",
                 "app", "app/none.js", "app/index.html/x"):
        assert c.get(rest)[0] == 404, rest
    assert srv.url == f"{srv.base_url}app/index.html"


def test_server_default_web_dir_missing_is_404(kit):  # noqa: F811
    """既定の置き場（リポジトリの app/web）がまだ無くても、落ちずに 404 を返す。"""
    m, _rec = _in_state(kit, STATE_A)
    srv = AppServer(m)
    assert srv.web_dir == config.REPO_ROOT / config.load()["server"]["web_dir"]
    srv.web_dir = kit.tmp_path / "no_such_web"
    srv.start()
    try:
        assert Client(srv).get("app/index.html")[0] == 404
    finally:
        srv.stop()


# ---------------------------------------------------------------- 127.0.0.1 だけ・返事の形（受け入れ条件 3）
def test_server_binds_loopback_only(kit, served):  # noqa: F811
    """127.0.0.1 の口だけで待ち受ける。この機械のほかのアドレス（IPv4）・::1 からはつながらない。"""
    m, _rec = _in_state(kit, STATE_A)
    srv, c = served(m)
    assert srv._httpd.server_address[0] == "127.0.0.1"
    assert c.get("api/state")[0] == 200
    others = [a.address for addrs in psutil.net_if_addrs().values() for a in addrs
              if a.family == socket.AF_INET and not a.address.startswith("127.")]
    refused = []
    for addr in others + ["::1"]:
        fam = socket.AF_INET6 if ":" in addr else socket.AF_INET
        s = socket.socket(fam, socket.SOCK_STREAM)
        s.settimeout(support.tcfg()["server_probe_timeout_sec"])
        try:
            s.connect((addr, srv.port))
            pytest.fail(f"{addr}:{srv.port} につながってしまった")
        except OSError:
            refused.append(addr)
        finally:
            s.close()
    assert refused == others + ["::1"]  # 試した全部がつながらなかった（試した相手の一覧は、この試験の出力に残る）
    print("loopback-only: 127.0.0.1 以外で試した相手 =", refused)


def test_server_token_is_per_start_and_not_logged(kit, served):  # noqa: F811
    """合言葉は起動ごとに違い、親の記録には書かない。"""
    m, _rec = _in_state(kit, STATE_A)
    s1, c1 = served(m)
    m2, _ = _in_state(kit, STATE_A)
    s2, _c2 = served(m2)
    assert s1.token != s2.token and len(s1.token) >= config.load()["server"]["token_bytes"]
    c1.get("api/state")
    c1.post("start", {"select_id": 1})
    assert not any(s1.token in json.dumps(e, ensure_ascii=False, default=str) for e in m.log.entries)
    assert m.log.find("server_start"), "起動の記録が無い"


@pytest.mark.parametrize("state", ALL)
def test_server_state_reply(kit, served, state):  # noqa: F811
    """状態の問い合わせの返事に、状態・ジョブの番号・選曲の番号・曲の名前・原因文・知らせ・表示の中身が入る。
    親の `snapshot()` と同じ値に、曲の名前だけを足した物（A では名前なし）。"""
    m, rec = _in_state(kit, state)
    _srv, c = served(m)
    st, h, data = c.get("api/state")
    assert st == 200 and h["content-type"].startswith("application/json") and h["cache-control"] == "no-store"
    reply = json.loads(data.decode("utf-8"))
    assert set(reply) == STATE_KEYS
    snap = m.snapshot()
    assert {k: reply[k] for k in snap} == snap
    assert reply["state"] == state
    assert reply["name"] == (None if state == STATE_A else "song")   # M7-fix: 題は拡張子なし
    if state in (STATE_B, STATE_C, STATE_D, STATE_R, STATE_G):
        assert reply["job"] == rec.job
    else:
        assert reply["job"] is None
    assert (reply["progress"] is not None) == (state in (STATE_B, STATE_C, STATE_D))
    # クエリを付けても同じ（無視する）
    assert c.raw("GET", f"/{_srv.token}/api/state?x=1")[0] == 200


def test_server_state_reply_error_and_notice_and_name_follow_select(kit, served, tmp_path):  # noqa: F811
    """原因文・曲の名前は、親の持つ値に従う（選び直すと名前が替わり、MP3 でない物を選ぶと原因文が出る）。"""
    m, _rec = _in_state(kit, STATE_A)
    _srv, c = served(m)
    assert c.state()["name"] is None
    assert m.select(tmp_path / "nothing.txt")["accepted"] is False
    assert c.state()["error"] == jobs.MSG_NOT_MP3 and c.state()["state"] == STATE_A
    assert m.select(_mp3(tmp_path, "one.mp3"))["accepted"]
    s1 = c.state()
    assert (s1["state"], s1["name"], s1["error"], s1["select_id"]) == (STATE_S, "one", None, m.select_id)
    assert m.select(_mp3(tmp_path, "two.mp3"))["accepted"]
    s2 = c.state()
    assert s2["name"] == "two" and s2["select_id"] == s1["select_id"] + 1


def test_server_state_reply_name_has_no_extension(kit, served, tmp_path):  # noqa: F811
    """M7-fix 条件 1: 題は拡張子なし。空白を含む名前・点を 2 つ以上含む名前（a.b.mp3 -> a.b）でも崩れない。"""
    m, _rec = _in_state(kit, STATE_A)
    _srv, c = served(m)
    for fname, want in (("Sample Song.mp3", "Sample Song"), ("a.b.mp3", "a.b"), ("UPPER.MP3", "UPPER")):
        assert m.select(_mp3(tmp_path, fname))["accepted"], fname
        assert c.state()["name"] == want, fname


# ---------------------------------------------------------------- POST の受け口 × 状態 × 合言葉
# 受けてよい状態（計画 §1-3 の表）: 選曲（pick）= A・S・R。分離（start）= S。中止（cancel）= B。読み込みの返事 = D
ACCEPT = {"pick": (STATE_A, STATE_S, STATE_R), "start": (STATE_S,), "cancel": (STATE_B,), "load_report": (STATE_D,)}


@pytest.mark.parametrize("route", POST_ROUTES)
@pytest.mark.parametrize("state", ALL)
def test_server_post_by_state_and_token(kit, served, tmp_path, state, route):  # noqa: F811
    """4 つの POST を、7 つの状態のそれぞれで。合言葉が違えば 404 で親は何も変わらない。合っていて、受けてよい状態
    （上の ACCEPT）だけ accepted が真。断っても 200 で {"accepted": false} だけ。"""
    m, rec = _in_state(kit, state)
    pick_path = _mp3(tmp_path, "picked.mp3")
    srv, c = served(m, picker=lambda: str(pick_path))
    job = rec.job if rec is not None else 1
    bodies = {"pick": {}, "start": {"select_id": m.select_id}, "cancel": {"job": job},
              "load_report": {"job": job, "ok": True}}
    before = (m.state, m.select_id, m.selected_path, m.error_text, m.job_counter)

    # 合言葉が違う: 404（受け口の中身を見ない）。親は何も変わらない
    for bad in ("wrong", "", srv.token + "x"):
        st, _h, data = c.post(route, bodies[route], token=bad)
        assert st == 404 and data == b"", (state, route, bad)
    assert (m.state, m.select_id, m.selected_path, m.error_text, m.job_counter) == before

    # 合言葉が合う: 受けてよい状態のときだけ受ける
    st, h, data = c.post(route, bodies[route])
    assert st == 200 and h["content-type"].startswith("application/json")
    assert json.loads(data.decode("utf-8")) == {"accepted": state in ACCEPT[route]}, (state, route, data)
    if state not in ACCEPT[route]:
        assert (m.state, m.select_id, m.selected_path, m.error_text, m.job_counter) == before, (state, route)
    else:  # 受けたら、親の状態が表のとおりに進んでいる
        want = {"pick": STATE_S, "start": STATE_B, "cancel": STATE_C, "load_report": STATE_R}[route]
        assert m.state == want, (state, route, m.state)


def test_server_post_pick_variants(kit, served, tmp_path):  # noqa: F811
    """選曲の受け口: 窓の側の道具（picker）が無い・選ばれなかった（None・空）・MP3 でない物は、断る。"""
    m, _rec = _in_state(kit, STATE_A)
    _srv, c = served(m)  # picker なし
    assert json.loads(c.post("pick", {})[2]) == {"accepted": False} and m.state == STATE_A
    picks = iter([None, "", str(tmp_path / "x.txt")])
    srv2, c2 = served(m, picker=lambda: next(picks))
    for _ in range(3):
        assert json.loads(c2.post("pick", {})[2]) == {"accepted": False}
    assert m.state == STATE_A and m.select_id == 0


def test_server_post_start_checks_select_id(kit, served):  # noqa: F811
    """「分離」は、画面が見ていた選曲の番号を付けたときだけ（H3）。番号が無い・古い・型が違う・真偽値は断る。"""
    m, _rec = _in_state(kit, STATE_S)  # select_id は 1
    _srv, c = served(m)
    assert m.select_id == 1
    for body in ({}, {"select_id": None}, {"select_id": 0}, {"select_id": 2}, {"select_id": "1"}, {"select_id": 1.0},
                 {"select_id": True}, {"select_id": [1]}, {"job": 1}):
        assert json.loads(c.post("start", body)[2]) == {"accepted": False}, body
        assert m.state == STATE_S and m.job_counter == 0, body
    assert json.loads(c.post("start", {"select_id": 1})[2]) == {"accepted": True}
    assert m.state == STATE_B and m.job_counter == 1


def test_server_post_cancel_checks_job(kit, served):  # noqa: F811
    """中止は、今のジョブの番号を付けたときだけ。ほかの番号・番号なし・真偽値（True が 1 に当たらないこと）は断る。"""
    m, rec = _in_state(kit, STATE_B)
    assert rec.job == 1
    _srv, c = served(m)
    for body in ({}, {"job": None}, {"job": 2}, {"job": 0}, {"job": "1"}, {"job": 1.0}, {"job": True}):
        assert json.loads(c.post("cancel", body)[2]) == {"accepted": False}, body
        assert m.state == STATE_B, body
    assert json.loads(c.post("cancel", {"job": 1})[2]) == {"accepted": True}
    assert m.state == STATE_C


def test_server_post_load_report_rules(kit, served):  # noqa: F811
    """読み込みの返事: 番号が違う・型が違う・2 度目は断る。失敗の返事は →A で原因文（長すぎれば切る）。"""
    m, rec = _in_state(kit, STATE_D)
    _srv, c = served(m)
    for body in ({}, {"job": rec.job}, {"job": rec.job, "ok": "true"}, {"job": rec.job, "ok": 1}, {"job": rec.job + 1, "ok": True},
                 {"job": True, "ok": True}, {"job": None, "ok": True}, {"ok": True}):
        assert json.loads(c.post("load_report", body)[2]) == {"accepted": False}, body
        assert m.state == STATE_D, body
    limit = config.load()["server"]["message_max_chars"]
    msg = "あ" * (limit + 50)
    assert json.loads(c.post("load_report", {"job": rec.job, "ok": False, "message": msg})[2]) == {"accepted": True}
    assert m.state == STATE_A and m.error_text == msg[:limit]
    assert json.loads(c.post("load_report", {"job": rec.job, "ok": True})[2]) == {"accepted": False}  # 2 度目・状態違い


def test_server_post_load_report_ok_then_duplicate(kit, served):  # noqa: F811
    m, rec = _in_state(kit, STATE_D)
    _srv, c = served(m)
    assert json.loads(c.post("load_report", {"job": rec.job, "ok": True, "message": 5})[2]) == {"accepted": True}
    assert m.state == STATE_R
    assert json.loads(c.post("load_report", {"job": rec.job, "ok": False, "message": "x"})[2]) == {"accepted": False}
    assert m.state == STATE_R


@pytest.mark.parametrize("raw", [b"", b"not json", b"[1,2]", b"3", b"null", b'"s"', b"\xff\xfe", b"{"])
def test_server_post_bad_body_is_refused(kit, served, raw):  # noqa: F811
    """中身が JSON の辞書でないときは、断る（200 で accepted が偽）。親は何も変わらない。"""
    m, _rec = _in_state(kit, STATE_S)
    _srv, c = served(m)
    for route in POST_ROUTES:
        st, _h, data = c.post(route, raw=raw)
        assert st == 200 and json.loads(data) == {"accepted": False}, (route, raw)
    assert m.state == STATE_S and m.job_counter == 0


def test_server_post_oversized_body_is_refused_without_reading(kit, served):  # noqa: F811
    """上限を超えると宣言された中身は、読まずに断る（宣言だけ送り、中身は送らない形で確かめる）。上限ちょうどは受ける。
    Content-Length が数でない・負の物も断る。"""
    m, _rec = _in_state(kit, STATE_S)
    srv, c = served(m)
    limit = config.load()["server"]["max_body_bytes"]
    for cl in (str(limit + 1), "abc", "-5"):
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=_timeout())
        try:
            conn.putrequest("POST", f"/{srv.token}/api/start")
            conn.putheader("Content-Length", cl)
            conn.endheaders()
            r = conn.getresponse()
            assert r.status == 200 and json.loads(r.read()) == {"accepted": False}, cl
        finally:
            conn.close()
    assert m.state == STATE_S and m.job_counter == 0
    # 上限ちょうどは受ける（壊れていない・「分離」が通る）
    pad = limit - len(json.dumps({"select_id": 1, "pad": ""}).encode())
    ok_body = json.dumps({"select_id": 1, "pad": "x" * pad}).encode()
    assert len(ok_body) == limit
    assert json.loads(c.post("start", raw=ok_body)[2]) == {"accepted": True}
    assert m.state == STATE_B


def test_server_unknown_routes_are_404(kit, served):  # noqa: F811
    """経路が無い・メソッドの向きが違う物は 404（合言葉が合っていても）。"""
    m, _rec = _in_state(kit, STATE_S)
    _srv, c = served(m)
    for rest in ("api/start", "api/cancel", "api/load_report", "api/pick", "api/none", "api", "api/", "api/state/",
                 "", "index.html", "stems"):
        assert c.get(rest)[0] == 404, ("GET", rest)
    for rest in ("api/state", "app/index.html", "api/none", "api", "stems/1/vocals.wav", "api/start/", ""):
        st, _h, _d = c.raw("POST", f"/{c.srv.token}/{rest}", b"{}", {"Content-Type": "application/json"})
        assert st == 404, ("POST", rest)
    for method in ("PUT", "DELETE", "HEAD", "OPTIONS"):
        st = c.raw(method, f"/{c.srv.token}/api/state")[0]
        assert st in (404, 405, 501), (method, st)
    assert m.state == STATE_S and m.job_counter == 0


def test_server_post_error_is_refused_and_logged(kit, served):  # noqa: F811
    """受け口の中で例外が出ても、配信は続き、断りの返事と記録が残る。"""
    m, _rec = _in_state(kit, STATE_A)

    def boom() -> str:
        raise RuntimeError("picker broke")

    _srv, c = served(m, picker=boom)
    st, _h, data = c.post("pick", {})
    assert st == 500 and json.loads(data) == {"accepted": False}
    assert any("picker broke" in e.get("error", "") for e in m.log.find("server_error"))
    assert c.get("api/state")[0] == 200  # 続いている


def test_server_answers_state_while_a_post_is_waiting(kit, served):  # noqa: F811
    """1 件の POST が（ファイル選択の窓などで）待っている間も、状態の問い合わせに答える（係が 1 本ずつではない）。"""
    m, _rec = _in_state(kit, STATE_A)
    gate = threading.Event()
    entered = threading.Event()

    def slow_picker() -> str | None:
        entered.set()
        gate.wait(support.tcfg()["outcome_wait_sec"])
        return None

    _srv, c = served(m, picker=slow_picker)
    out: list = []
    t = threading.Thread(target=lambda: out.append(c.post("pick", {})), daemon=True)
    t.start()
    try:
        assert entered.wait(_timeout())
        t0 = time.monotonic()
        assert c.get("api/state")[0] == 200
        assert time.monotonic() - t0 < _timeout()
    finally:
        gate.set()
        t.join(_timeout())
    assert out and json.loads(out[0][2]) == {"accepted": False}


def test_server_stop_closes_the_port(kit, served):  # noqa: F811
    """止めると、その番号の待ち受けが無くなる。"""
    m, _rec = _in_state(kit, STATE_A)
    srv, c = served(m)
    port = srv.port
    assert c.get("api/state")[0] == 200
    srv.stop()
    s = socket.socket()
    s.settimeout(support.tcfg()["server_probe_timeout_sec"])
    try:
        with pytest.raises(OSError):
            s.connect(("127.0.0.1", port))
    finally:
        s.close()


# ---------------------------------------------------------------- 本物の親（for_app）につながる形
def test_server_with_for_app_manager_logs_to_temp(tmp_path):
    """製品の入口 `JobManager.for_app()` を渡しても動く。記録は一時フォルダへ（conftest の差し替え。本物の _work/logs/ へ書かない）。"""
    m = jobs.JobManager.for_app(stems_root=tmp_path / "stems", clock=Clock())
    srv = AppServer(m, web_dir=tmp_path)
    srv.start()
    try:
        c = Client(srv)
        assert c.state()["state"] == STATE_A
    finally:
        srv.stop()
    assert m.log.find("server_start")


# ---------------------------------------------------------------- P2-2 直し D1: 古い経路も、同じ読み取りを通る
DEEP_NEST = b"[" * 60000   # 上限（max_body_bytes）以内。解析が再帰の上限に達する深さ（RecursionError）


def _post_short_body(srv: AppServer, route: str, sent: bytes, declared: int) -> tuple[int, bytes]:
    """宣言した長さより短い中身だけを送り、送信側を閉じる（EOF）。返事を読む。"""
    s = socket.create_connection(("127.0.0.1", srv.port), timeout=_timeout())
    try:
        s.sendall((f"POST /{srv.token}/api/{route} HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {declared}\r\n\r\n").encode("ascii") + sent)
        s.shutdown(socket.SHUT_WR)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        return int(head.split(b" ", 2)[1]), body
    finally:
        s.close()


def test_server_post_deeply_nested_body_is_refused_not_a_500(kit, served):  # noqa: F811
    """指摘 9。深く入れ子にした中身（上限以内）は、500 や落ちる事にならず、断る（200・accepted が偽）。親は何も変わらない。"""
    m, _rec = _in_state(kit, STATE_S)
    _srv, c = served(m)
    assert len(DEEP_NEST) <= config.load()["server"]["max_body_bytes"]
    for route in POST_ROUTES:
        st, _h, data = c.post(route, raw=DEEP_NEST)
        assert st == 200 and json.loads(data) == {"accepted": False}, route
    assert m.state == STATE_S and m.job_counter == 0


def test_server_post_body_shorter_than_declared_is_refused_even_if_it_parses(kit, served):  # noqa: F811
    """指摘 9。宣言した長さに足りないまま EOF になった中身は、その列だけで辞書に読めても受けない（途中で切れた「分離」を始めない）。
    同じ中身を、宣言どおりの長さで送れば受ける（対の確かめ）。"""
    m, _rec = _in_state(kit, STATE_S)
    srv, c = served(m)
    body = json.dumps({"select_id": 1}).encode()
    st, data = _post_short_body(srv, "start", body, len(body) + 50)
    assert st == 200 and json.loads(data) == {"accepted": False}
    assert m.state == STATE_S and m.job_counter == 0
    assert json.loads(c.post("start", raw=body)[2]) == {"accepted": True} and m.state == STATE_B
