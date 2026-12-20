"""書き出しの管理 app/exporter.py の「状態の表」の 1 マスごとの試験（P2-2 段 C1）。

どの試験も、処理の順を止め具（threading.Event）で制御して、その組で必ず落ちる形にする（待ち時間に頼って「たまたま通る」形にしない）。
芯（stemcore/mixdown.py）は、管理の判断だけを見るために偽物の run に替える（芯の境目の試験は tests/test_mixdown.py）。
窓も本物の分離も出さない。ffmpeg は起こさない（束は FakeJob）。

状態の表（行＝起きた事、列＝いまの状態。マスごとの試験の名前は報告に載せる）:
  状態 = {idle（選び無し）, idle（保存先あり）, picking（窓が開いている）, running[a 起こす前／b 起こした後で束に入れる前／
          c 束に入れた後／d 書き終え後の名前替えまで], 終わった後（done・failed・cancelled）, closing}
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

import mixdown_support as ms
import support
from app import exporter, jobs
from app.features import FeatureGate
from jobs_support import FakeJob, kit  # noqa: F401  (kit は試験の道具)
from stemcore import mixdown
from stemcore.i18n import t
from test_exporter import CLOSED, JOB, Ready, make, mix_obj, ready_to_start, wait_for, wait_status


# ---------------------------------------------------------------- 道具
def _wait_ev(ev: threading.Event, what: str) -> None:
    assert ev.wait(support.tcfg()["outcome_wait_sec"]), f"{what} が起きなかった"


def _outcome(dest: Path) -> mixdown.ExportOutcome:
    return mixdown.ExportOutcome(path=dest, frames=1, rate=44100, clipped=False, clipped_samples=0, peak=0.5)


class _Proc:
    """束へ入れる子の偽物（WinJob.assign が読む `_handle`）。"""

    _handle = 4242


class Held:
    """止め具つきの偽物の run。`entered` が立つまで進み、`proceed` が立つまで止まり、その後 `then(cancel, kw, dest)` を行う。
    やめる合図は見ない（見ない run＝詰まった係）。"""

    def __init__(self, then=None) -> None:  # noqa: ANN001
        self.entered = threading.Event()
        self.proceed = threading.Event()
        self.then = then
        self.cancel_seen_at_return: bool | None = None

    def __call__(self, stems_dir, dest, fmt, spec, *, cancel, **kw):  # noqa: ANN001, ANN003, ANN201
        self.entered.set()
        self.proceed.wait()   # 試験が必ず立てる（失敗時も finally で立てる）。時間で待たない
        self.cancel_seen_at_return = cancel.is_set()
        if self.then is not None:
            return self.then(cancel, kw, dest)
        return _outcome(dest)


@pytest.fixture
def released():
    """止め具を、試験が失敗しても必ず立てる（係が残らない）。"""
    held: list[Held] = []
    yield held
    for h in held:
        h.proceed.set()


def _held(released, then=None) -> Held:  # noqa: ANN001
    h = Held(then)
    released.append(h)
    return h


# ================================================================ 保存の窓（pick）: 指摘 1・2・8・13・19
def test_pick_refuses_a_name_that_exists_only_after_the_extension_is_fixed(kit, tmp_path):  # noqa: F811
    """指摘 1。窓が確かめた名前（a.wav）と、拡張子を直した名前（a.mp3）が違い、後者が既に在る時は、置かずに断る。窓で選んだ名前の
    そのものが既に在る時（窓の上書きの確認を通った物）は、置く。断った後も、前の選びは残り、既存のファイルは触らない。"""
    r = Ready(kit, tmp_path)
    existing = r.dest_dir / "a.mp3"
    existing.write_bytes(b"keep me")
    dotted = r.dest_dir / "a.b.mp3"
    dotted.write_bytes(b"keep me too")
    picks = iter([str(r.dest_dir / "first.mp3"), str(r.dest_dir / "a.wav"), str(r.dest_dir / "a.b"), str(existing)])
    em = make(r, saver=lambda name, fmt, start_dir: next(picks))
    assert em.pick(JOB, "mp3") == (True, None)
    assert em.pick(JOB, "mp3") == (False, exporter.REASON_DEST_EXISTS)            # a.wav → a.mp3（在る）
    assert em.snapshot()["destination"] == {"name": "first.mp3", "format": "mp3"}   # 断った後も、前の選びが残る
    assert em.pick(JOB, "mp3") == (False, exporter.REASON_DEST_EXISTS)            # a.b → a.b.mp3（在る）
    assert em.pick(JOB, "mp3") == (True, None)                                    # 窓で選んだ名前そのもの（上書きの確認は窓が取った）
    assert em.snapshot()["destination"] == {"name": "a.mp3", "format": "mp3"} and em.snapshot()["picking"] is False
    assert existing.read_bytes() == b"keep me" and dotted.read_bytes() == b"keep me too"


def _managed_cases(r: Ready, tmp_path: Path) -> list[Path]:
    """結果の根・控えの根・その下・大文字小文字違い。控えの根が無ければ、試験が置く（根は親の持つ値から取る事を見る）。"""
    if r.m.cache_root is None:
        r.m.cache_root = tmp_path / "cache_root"
    return [r.m.stems_root / "out.wav", r.m.stems_root / f"job{JOB}" / "deep" / "out.wav", r.m.cache_root / "x" / "out.wav",
            Path(str(r.m.stems_root).upper()) / "out.wav"]


def test_pick_refuses_the_managed_folders_but_not_a_sibling_with_the_same_prefix(kit, tmp_path):  # noqa: F811
    """指摘 2。アプリが管理するフォルダ（結果の根・控えの根）とその下は断る（大文字小文字違いも）。名前の頭が同じだけの別のフォルダは断らない。"""
    r = Ready(kit, tmp_path)
    cases = _managed_cases(r, tmp_path)
    sibling = Path(str(r.m.stems_root) + "_extra") / "out.wav"
    picks = iter([str(c) for c in cases] + [str(sibling)])
    em = make(r, saver=lambda name, fmt, start_dir: next(picks))
    for c in cases:
        assert em.pick(JOB, "wav") == (False, exporter.REASON_DEST_IN_MANAGED_DIR), c
        assert em.snapshot()["destination"] is None and em.snapshot()["picking"] is False
    assert em.pick(JOB, "wav") == (True, None)


def test_start_refuses_a_destination_that_is_inside_a_managed_folder(kit, tmp_path):  # noqa: F811
    """指摘 2（start の側）。保存先を置いた後に、その場所が管理のフォルダと分かった（置かれた保存先を直に差し替える）時も、書き出さない。"""
    r, em = ready_to_start(kit, tmp_path)
    inside = r.m.stems_root / "out.wav"
    with em._lock:
        em._dest = inside
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_DEST_IN_MANAGED_DIR)
    assert em.snapshot()["status"] == "idle" and em.snapshot()["seq"] == 0 and not inside.exists()


def test_pick_start_dir_prefers_the_last_place_then_the_song_place_then_nothing(kit, tmp_path):  # noqa: F811
    """指摘 19。保存の窓の初めの場所: 前に書き出した場所が在ればそこ。無い・消えていれば曲の場所。曲の場所も無ければ None。"""
    r = Ready(kit, tmp_path)
    sub = r.dest_dir / "sub"
    sub.mkdir()
    seen: list = []
    answers = iter([str(sub / "a.wav"), None, None, None])

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        seen.append(start_dir)
        return next(answers)

    em = make(r, saver=saver)
    assert em.pick(JOB, "wav") == (True, None)                                  # 1 回目: 曲の場所
    em.pick(JOB, "wav")                                                         # 2 回目: 前の場所（sub）
    sub.rmdir()
    em.pick(JOB, "wav")                                                         # 3 回目: sub が消えた → 曲の場所
    with r.m.lock:
        r.m.current.in_path = tmp_path / "gone" / "song.mp3"
    em.pick(JOB, "wav")                                                         # 4 回目: 曲の場所も無い
    assert seen == [str(tmp_path), str(sub), str(tmp_path), None]


def test_picking_is_true_from_the_reservation_until_the_result_is_placed_and_refused_calls_do_not_touch_it(kit, tmp_path):  # noqa: F811
    """指摘 13（親の側）。picking は、窓の予約から結果を置く（窓の後の保存先の確かめを含む）までの間、真。この試験が見るのは窓が開いている間と、その後の戻り。窓の中の 2 回目の pick・start は busy で断られ、picking を変えない。
    窓の後は、成功・取りやめ・窓の例外・断り・曲の入れ替えのどれでも偽に戻る。"""
    r = Ready(kit, tmp_path)
    inside, release = threading.Event(), threading.Event()
    answers = iter([str(r.dest_dir / "a.wav"), None, RuntimeError("window broke"), str(r.m.stems_root / "x.wav")])

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        inside.set()
        release.wait(support.tcfg()["outcome_wait_sec"])   # 壊れた製品でも、ここで永久に待たない
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    em = make(r, saver=saver)
    results: list = []
    expected = [(True, None), (False, exporter.REASON_DIALOG_CANCELLED), (False, exporter.REASON_PICK_FAILED),
                (False, exporter.REASON_DEST_IN_MANAGED_DIR)]
    try:
        for want in expected:
            inside.clear()
            release.clear()
            assert em.snapshot()["picking"] is False
            th = threading.Thread(target=lambda: results.append(em.pick(JOB, "wav")), daemon=True)
            th.start()
            _wait_ev(inside, "保存の窓")
            assert em.snapshot()["picking"] is True
            assert em.pick(JOB, "wav") == (False, exporter.REASON_BUSY)
            assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_BUSY)
            assert em.snapshot()["picking"] is True            # 断られた呼びが、窓の予約を解かない
            release.set()
            th.join(support.tcfg()["outcome_wait_sec"])
            assert results[-1] == want and em.snapshot()["picking"] is False
    finally:
        release.set()
    assert em.snapshot()["destination"] == {"name": "a.wav", "format": "wav"}   # 取りやめ・例外・断りは、前の選びを残す
    assert [e["event"] for e in r.m.log.entries].count("export_pick_error") == 1


def test_a_refused_pick_while_running_does_not_set_picking(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    hold = Held()
    em._run_fn = hold
    try:
        assert em.start(JOB, "wav", mix_obj()) == (True, None)
        _wait_ev(hold.entered, "係の開始")
        assert em.pick(JOB, "wav") == (False, exporter.REASON_BUSY)
        assert em.snapshot()["picking"] is False
    finally:
        hold.proceed.set()
    wait_status(em, "done")


def test_picking_stays_true_through_the_refusal_check_and_the_song_change_there_places_nothing(kit, tmp_path):  # noqa: F811
    """指摘 8・13。窓が返った後、保存先の確かめ（`_dest_refusal`。ファイルを調べる＝待たされうる）の間も、まだ「選び中」のまま。
    start はその間 busy。その間に別の曲（release）が来たら、確かめの後で何も置かない（job_mismatch）。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    entered, proceed = threading.Event(), threading.Event()
    real = em._dest_refusal

    def slow(dest, chosen):  # noqa: ANN001, ANN202
        entered.set()
        proceed.wait()
        return real(dest, chosen)

    em._dest_refusal = slow
    results: list = []
    th = threading.Thread(target=lambda: results.append(em.pick(JOB, "wav")), daemon=True)
    th.start()
    try:
        _wait_ev(entered, "保存先の確かめ")
        assert em.snapshot()["picking"] is True
        assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_BUSY)
        em.release(JOB)                                    # 確かめの間に、曲が替わった
    finally:
        proceed.set()
    th.join(support.tcfg()["outcome_wait_sec"])
    assert results == [(False, exporter.REASON_JOB_MISMATCH)]
    snap = em.snapshot()
    assert (snap["picking"], snap["destination"], snap["job"], snap["status"]) == (False, None, None, "idle")


def test_song_change_during_the_dialog_places_nothing_and_a_new_pick_then_works(kit, tmp_path):  # noqa: F811
    """指摘 8。窓が開いている間に release（別の曲）。窓が返っても何も置かず、picking は偽に戻る。同じ番号の結果が在れば、次の pick は通る。"""
    r = Ready(kit, tmp_path)
    holder = {}
    calls = {"n": 0}

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        calls["n"] += 1
        if calls["n"] == 1:
            holder["em"].release(JOB)
        return str(r.dest_dir / "out.wav")

    em = holder["em"] = make(r, saver=saver)
    assert em.pick(JOB, "wav") == (False, exporter.REASON_JOB_MISMATCH)
    assert em.snapshot()["destination"] is None and em.snapshot()["picking"] is False
    assert em.pick(JOB, "wav") == (True, None)


def test_closing_during_the_dialog_places_nothing(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    holder = {}

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        holder["em"].stop()
        return str(r.dest_dir / "out.wav")

    em = holder["em"] = make(r, saver=saver)
    assert em.pick(JOB, "wav") == (False, exporter.REASON_NO_RESULT)
    snap = em.snapshot()
    assert snap["destination"] is None and snap["picking"] is False
    assert snap["last_pick"] == {"n": 1, "job": JOB, "accepted": False, "reason": exporter.REASON_NO_RESULT}   # 予約まで進んだ回なので、残る


# ================================================================ 直近の保存の窓の結果（last_pick）: 段の間の約束
def test_last_pick_records_every_outcome_of_a_reserved_pick_with_a_rising_number(kit, tmp_path):  # noqa: F811
    """last_pick は、予約まで進んだ回ごとに 1 つ増え、その回の結果をそのまま持つ。選ばれた・やめた（dialog_cancelled）・
    断られた（dest_exists・dest_in_managed_dir）・窓の例外（pick_failed）・窓の間の曲の入れ替え（job_mismatch）の全部。"""
    r = Ready(kit, tmp_path)
    (r.dest_dir / "a.mp3").write_bytes(b"keep")
    holder = {}
    answers = iter([str(r.dest_dir / "ok.mp3"), None, str(r.dest_dir / "a.wav"), str(r.m.stems_root / "x.mp3"),
                    RuntimeError("window broke"), "SONG_CHANGES"])

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        if a == "SONG_CHANGES":
            holder["em"].release(JOB)
            return str(r.dest_dir / "late.mp3")
        return a

    em = holder["em"] = make(r, saver=saver)
    assert em.snapshot()["last_pick"] is None
    expected = [(True, None), (False, exporter.REASON_DIALOG_CANCELLED), (False, exporter.REASON_DEST_EXISTS),
                (False, exporter.REASON_DEST_IN_MANAGED_DIR), (False, exporter.REASON_PICK_FAILED),
                (False, exporter.REASON_JOB_MISMATCH)]
    for n, want in enumerate(expected, start=1):
        assert em.pick(JOB, "mp3") == want
        assert em.snapshot()["last_pick"] == {"n": n, "job": JOB, "accepted": want[0], "reason": want[1]}, want


def test_last_pick_is_not_touched_by_calls_refused_before_the_reservation(kit, tmp_path):  # noqa: F811
    """予約の前に断られた頼み（locked・bad_request・job_mismatch・busy・no_destination）は、すぐ POST の返事で届くので、
    last_pick に入れない（番号も増えない）。"""
    r = Ready(kit, tmp_path)
    inside, release = threading.Event(), threading.Event()

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        inside.set()
        release.wait(support.tcfg()["outcome_wait_sec"])
        return str(r.dest_dir / "out.wav")

    em = make(r, saver=saver)
    first = threading.Thread(target=lambda: em.pick(JOB, "wav"), daemon=True)
    first.start()
    try:
        _wait_ev(inside, "保存の窓")
        before = em.snapshot()["last_pick"]
        assert before is None
        assert em.pick(JOB, "wav") == (False, exporter.REASON_BUSY)             # 窓の中の 2 回目
        assert em.snapshot()["last_pick"] is None
    finally:
        release.set()
        first.join(support.tcfg()["outcome_wait_sec"])
    done = em.snapshot()["last_pick"]
    assert done == {"n": 1, "job": JOB, "accepted": True, "reason": None}
    assert em.pick(JOB + 1, "wav") == (False, exporter.REASON_JOB_MISMATCH)      # 別の番号
    assert em.pick("x", "wav") == (False, exporter.REASON_BAD_REQUEST)
    assert em.pick(JOB, "ogg") == (False, exporter.REASON_BAD_REQUEST)
    closed = make(r, gate=CLOSED)
    assert closed.pick(JOB, "wav") == (False, "locked") and closed.snapshot()["last_pick"] is None
    no_saver = make(r, saver=None)
    assert no_saver.pick(JOB, "wav") == (False, exporter.REASON_NO_DESTINATION) and no_saver.snapshot()["last_pick"] is None
    assert em.snapshot()["last_pick"] == done                                    # どれも変えない


def test_release_clears_last_pick_but_the_number_keeps_rising(kit, tmp_path):  # noqa: F811
    """別の曲（release。結び付いた番号と同じ時）で last_pick は null に戻るが、通し番号は戻さない（戻すと、画面が古い回と取り違える）。
    結び付いていない番号の release は何も変えない。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    assert em.pick(JOB, "wav") == (True, None)
    assert em.snapshot()["last_pick"]["n"] == 1
    em.release(JOB + 99)                                   # 結び付いていない番号
    assert em.snapshot()["last_pick"] == {"n": 1, "job": JOB, "accepted": True, "reason": None}
    em.release(JOB)
    assert em.snapshot()["last_pick"] is None
    assert em.pick(JOB, "wav") == (True, None)
    assert em.snapshot()["last_pick"] == {"n": 2, "job": JOB, "accepted": True, "reason": None}   # 1 に戻らない


class _SpyLock:
    """`with` で使われる錠の包み。錠を放す直前の（picking・last_pick）を記録する。錠の外から見える状態は、この記録の物だけ。"""

    def __init__(self, em) -> None:  # noqa: ANN001
        self._inner = threading.Lock()
        self._em = em
        self.seen: list = []

    def __enter__(self):  # noqa: ANN204
        self._inner.acquire()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self.seen.append((self._em._picking, self._em._last_pick))
        self._inner.release()


def test_picking_goes_false_and_last_pick_changes_in_the_same_lock_hold(kit, tmp_path):  # noqa: F811
    """選び中が偽になった状態が、錠の外へ見えた時には、もう last_pick は新しい（「選び中が終わったのに、結果がまだ古い」を見せない）。
    予約から窓の終わりまでの間に錠を放した時の状態を全部記録し、(picking 偽・古い last_pick) の組が 1 つも無い事を見る。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    spy = em._lock = _SpyLock(em)
    assert em.pick(JOB, "wav") == (True, None)
    assert (True, None) in spy.seen                                    # 予約を放した時
    after_reserve = spy.seen[spy.seen.index((True, None)) + 1:]
    assert after_reserve and all(not (picking is False and lp is None) for picking, lp in after_reserve), spy.seen
    assert after_reserve[0] == (False, {"n": 1, "job": JOB, "accepted": True, "reason": None})   # 最初に見える偽の状態が、もう新しい結果を持つ


# ================================================================ 書き出しを始める（start）: 指摘 6・8・12
@pytest.mark.parametrize("bad", [10 ** 400, -(10 ** 400), 1e999, float("nan"), "1", None, True])
def test_start_with_any_master_value_is_bad_request_and_never_raises(kit, tmp_path, bad):  # noqa: F811
    """指摘 12。混ぜ方の検査は、どんな値でも例外を外へ出さず bad_request（float に直せない大きな整数を含む）。"""
    r, em = ready_to_start(kit, tmp_path)
    assert em.start(JOB, "wav", mix_obj(master=bad)) == (False, exporter.REASON_BAD_REQUEST)
    gains = {n: 1.0 for n in mix_obj()["gains"]}
    gains[next(iter(gains))] = bad
    assert em.start(JOB, "wav", mix_obj(gains=gains)) == (False, exporter.REASON_BAD_REQUEST)
    assert em.snapshot()["status"] == "idle" and em.snapshot()["seq"] == 0


def test_start_with_a_parser_that_raises_something_unexpected_is_still_bad_request(kit, tmp_path, monkeypatch):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)

    def boom(obj):  # noqa: ANN001, ANN202
        raise RuntimeError("parser broke")

    monkeypatch.setattr(mixdown, "parse_mix", boom)
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_BAD_REQUEST)
    assert em.snapshot()["status"] == "idle"


def _blocked_same_file(monkeypatch):  # noqa: ANN001, ANN202
    """`_same_file`（start の「元の曲と同じか」のファイルの照会）を、止め具で止める。"""
    entered, proceed = threading.Event(), threading.Event()
    real = exporter._same_file

    def slow(a, b):  # noqa: ANN001, ANN202
        entered.set()
        proceed.wait()
        return real(a, b)

    monkeypatch.setattr(exporter, "_same_file", slow)
    return entered, proceed


def test_start_inspects_files_outside_both_locks(kit, tmp_path, monkeypatch):  # noqa: F811
    """指摘 6。start が保存先のファイルを調べている間（止め具で止めた間）も、状態の問い合わせ（書き出しの snapshot・親の snapshot）と、
    親の「結果が在るか」の確かめが返る。錠を持ったまま調べるなら、この 3 つは照会が終わるまで返らない（止め具は試験が立てるまで立たない）。"""
    r, em = ready_to_start(kit, tmp_path)
    entered, proceed = _blocked_same_file(monkeypatch)
    results: list = []
    th = threading.Thread(target=lambda: results.append(em.start(JOB, "wav", mix_obj())), daemon=True)
    th.start()
    try:
        _wait_ev(entered, "start のファイルの照会")
        for name, probe in (("書き出しの snapshot", em.snapshot), ("親の snapshot", r.m.snapshot),
                            ("親の確かめ", lambda: em._bound_result(JOB))):
            done = threading.Event()
            pt = threading.Thread(target=lambda p=probe: (p(), done.set()), daemon=True)
            pt.start()
            assert done.wait(support.tcfg()["server_http_timeout_sec"]), f"{name} が、start のファイルの照会に待たされた"
    finally:
        proceed.set()
    th.join(support.tcfg()["outcome_wait_sec"])
    assert results == [(True, None)]
    wait_status(em, "done")


def test_start_rechecks_the_binding_after_the_inspection(kit, tmp_path, monkeypatch):  # noqa: F811
    """指摘 6・8。照会の間に、曲が替わった（release）・保存先が選び直された・結果の記録が入れ替わった、のどれでも、始めない。"""
    for how in ("release", "repick", "record_replaced"):
        sub = tmp_path / how
        sub.mkdir()
        r, em = ready_to_start(kit, sub)
        entered, proceed = _blocked_same_file(monkeypatch)
        results: list = []
        th = threading.Thread(target=lambda: results.append(em.start(JOB, "wav", mix_obj())), daemon=True)
        th.start()
        try:
            _wait_ev(entered, "start のファイルの照会")
            if how == "release":
                em.release(JOB)
            elif how == "repick":
                em.set_saver(lambda name, fmt, start_dir: str(r.dest_dir / "second.wav"))
                assert em.pick(JOB, "wav") == (True, None)
            else:
                with r.m.lock:
                    r.m.current = jobs.JobRecord(job=JOB, in_path=r.song, out_dir=r.out)
        finally:
            proceed.set()
        th.join(support.tcfg()["outcome_wait_sec"])
        want = {"release": exporter.REASON_JOB_MISMATCH, "repick": exporter.REASON_BUSY,
                "record_replaced": exporter.REASON_NO_RESULT}[how]
        assert results == [(False, want)], how
        assert em.snapshot()["status"] == "idle" and em.snapshot()["seq"] == 0, how
        assert r.listing() == [] or how == "repick"


# ================================================================ 係の終わり方（指摘 3・11）
@pytest.mark.parametrize("how,cancel_first,status,reason,has_error", [
    ("returns", False, "done", None, False),
    ("returns", True, "done", None, False),          # 名前を替えて出来た後に来た（に等しい）合図は効かない
    ("cancelled", False, "cancelled", "user", False),
    ("cancelled", True, "cancelled", "user", False),
    ("export_error", False, "failed", None, True),
    ("export_error", True, "cancelled", "user", False),   # 合図の後の失敗は、原因が何でも「やめた」
    ("unexpected", False, "failed", None, True),
    ("unexpected", True, "cancelled", "user", False),
])
def test_how_a_run_ends_decides_the_state(kit, tmp_path, released, how, cancel_first, status, reason, has_error):  # noqa: F811
    def then(cancel, kw, dest):  # noqa: ANN001, ANN202
        if how == "returns":
            return _outcome(dest)
        if how == "cancelled":
            raise mixdown.ExportCancelled()
        if how == "export_error":
            raise mixdown.ExportError(mixdown.CODE_WRITE_FAILED, "write failed text")
        raise RuntimeError("boom")

    hold = _held(released, then)
    r, em = ready_to_start(kit, tmp_path, run=hold)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    _wait_ev(hold.entered, "係の開始")
    if cancel_first:
        assert em.cancel() is True
    hold.proceed.set()
    snap = wait_status(em, "done", "failed", "cancelled")
    assert (snap["status"], snap["reason"]) == (status, reason), snap
    if how == "returns":
        assert snap["result"] == {"path": str(r.dest_dir / "out.wav"), "clipped": False}
    else:
        assert snap["result"] is None
    if has_error:
        assert snap["error"] == ("write failed text" if how == "export_error" else t("export.unexpected"))
    else:
        assert snap["error"] is None
    assert em.pick(JOB, "wav") == (True, None)        # どの終わり方でも、次の回を選べる（固まらない）


def test_the_first_cancel_reason_wins(kit, tmp_path, released):  # noqa: F811
    """やめる理由は最初の 1 つだけ採る（user の後に closing が来ても user）。"""
    def then(cancel, kw, dest):  # noqa: ANN001, ANN202
        raise mixdown.ExportCancelled()

    hold = _held(released, then)
    r, em = ready_to_start(kit, tmp_path, run=hold)
    em._stop_wait = 0.05
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    _wait_ev(hold.entered, "係の開始")
    assert em.cancel() is True
    em.stop()                                   # 2 つ目の理由（closing）。係は止まったまま、待ちが切れて返る
    hold.proceed.set()
    snap = wait_status(em, "cancelled")
    assert snap["reason"] == "user"


@pytest.mark.parametrize("finishes", ["cancelled", "done"])
def test_after_a_song_change_the_finished_run_drops_its_job_destination_and_result(kit, tmp_path, released, finishes):  # noqa: F811
    """指摘 11。別の曲（release）を受けた回は、終わった後に、その曲の番号・保存先・結果を捨てる（やめた／出来た、どちらでも）。
    終わりの状態と理由は残す。"""
    def then(cancel, kw, dest):  # noqa: ANN001, ANN202
        if finishes == "cancelled":
            raise mixdown.ExportCancelled()
        return _outcome(dest)

    hold = _held(released, then)
    r, em = ready_to_start(kit, tmp_path, run=hold)
    em._release_wait = 0.05
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    _wait_ev(hold.entered, "係の開始")
    other = tmp_path / "other.mp3"
    other.write_bytes(b"x")
    assert r.m.select(other)["accepted"] is True
    hold.proceed.set()
    snap = wait_status(em, "cancelled", "done")
    assert snap["status"] == finishes
    assert (snap["job"], snap["destination"], snap["result"]) == (None, None, None)
    assert snap["reason"] == ("song_changed" if finishes == "cancelled" else None)


# ================================================================ 待ち（指摘 4）
def test_expired_release_and_stop_waits_are_logged_and_never_hang(kit, tmp_path, released):  # noqa: F811
    """指摘 4。係が合図を見ずに居座っても、別の曲・閉窓は待ちの上限で返り、「待ちが切れた」を記録に書く。"""
    hold = _held(released)
    r, em = ready_to_start(kit, tmp_path, run=hold)
    em._release_wait = em._stop_wait = 0.05
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    _wait_ev(hold.entered, "係の開始")
    other = tmp_path / "other.mp3"
    other.write_bytes(b"x")
    assert r.m.select(other)["accepted"] is True
    assert [e["job"] for e in r.m.log.find("export_release_wait_expired")] == [JOB]
    em.stop()
    assert [e["job"] for e in r.m.log.find("export_stop_wait_expired")] == [JOB]
    hold.proceed.set()
    wait_status(em, "cancelled", "done")


def test_a_part_file_that_could_not_be_removed_is_logged_with_its_name(kit, tmp_path):  # noqa: F811
    """指摘 4。芯が「書きかけを消せなかった」と知らせたら（on_leftover）、管理は黙らず、名前つきで記録に書く。"""
    def run(stems_dir, dest, fmt, spec, *, cancel, on_leftover=None, **kw):  # noqa: ANN001, ANN003, ANN202
        on_leftover(Path("x.wav.12345678.part"))
        raise mixdown.ExportCancelled()

    r, em = ready_to_start(kit, tmp_path, run=run)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    wait_status(em, "cancelled")
    left = r.m.log.find("export_part_left")
    assert [(e["job"], e["name"]) for e in left] == [(JOB, "x.wav.12345678.part")]


# ================================================================ ffmpeg を止める責任（指摘 5・9・10 の管理の側）
def _spawning_run(spawned: threading.Event, hold: threading.Event, seen: dict):  # noqa: ANN202
    """ffmpeg を起こしたつもりで on_spawn を呼び、戻った直後の束の様子を記録し、hold が立つまで止まる run。
    やめる合図は、on_spawn の後に見る（実物の芯と同じ）。"""
    def run(stems_dir, dest, fmt, spec, *, cancel, on_spawn=None, **kw):  # noqa: ANN001, ANN003, ANN202
        on_spawn(_Proc())
        seen["terminated_right_after_spawn"] = seen["job"].terminated
        spawned.set()
        hold.wait()
        if cancel.is_set():
            raise mixdown.ExportCancelled()
        return _outcome(dest)
    return run


def _mp3_ready(kit, tmp_path, fj, run):  # noqa: ANN001, ANN202
    r = Ready(kit, tmp_path)
    em = make(r, run=run, job_factory=lambda: fj)
    assert em.pick(JOB, "mp3") == (True, None)
    return r, em


def test_cancel_before_the_job_exists_is_stopped_at_publication(kit, tmp_path):  # noqa: F811
    """指摘 5（b 起こした後で束に入れる前）。やめる合図が来て、猶予の時計が束の無い間に空振りした後で、束が公開されたら、
    公開の時にその場で止める（芯が戻った直後に terminate が済んでいる）。"""
    fj = FakeJob()
    seen = {"job": fj}
    entered, go_spawn, spawned, hold = (threading.Event() for _ in range(4))

    def gated(stems_dir, dest, fmt, spec, *, cancel, on_spawn=None, **kw):  # noqa: ANN001, ANN003, ANN202
        entered.set()
        go_spawn.wait()
        return _spawning_run(spawned, hold, seen)(stems_dir, dest, fmt, spec, cancel=cancel, on_spawn=on_spawn, **kw)

    r, em = _mp3_ready(kit, tmp_path, fj, gated)
    em._grace = 0.0
    fired = threading.Event()
    real_force = em._force_stop

    def force(run):  # noqa: ANN001, ANN202
        real_force(run)
        fired.set()

    em._force_stop = force
    try:
        assert em.start(JOB, "mp3", mix_obj()) == (True, None)
        _wait_ev(entered, "係の開始")
        assert em.cancel() is True
        _wait_ev(fired, "猶予の時計")             # 時計は、束の無い間に空振りした
        assert fj.terminated == 0
        go_spawn.set()
        _wait_ev(spawned, "束への公開")
        assert seen["terminated_right_after_spawn"] >= 1, "公開の時に、やめる合図を見て止めていない"
    finally:
        go_spawn.set()
        hold.set()
    wait_status(em, "cancelled")


def test_cancel_after_the_job_exists_is_stopped_by_the_grace_clock(kit, tmp_path):  # noqa: F811
    """指摘 5（c 束に入れた後）。係が合図を見ずに居座ったら、猶予の時計が束を止める（記録 export_force_stop）。"""
    fj = FakeJob()
    seen = {"job": fj}
    spawned, hold = threading.Event(), threading.Event()
    r, em = _mp3_ready(kit, tmp_path, fj, _spawning_run(spawned, hold, seen))
    em._grace = 0.0
    try:
        assert em.start(JOB, "mp3", mix_obj()) == (True, None)
        _wait_ev(spawned, "束への公開")
        assert seen["terminated_right_after_spawn"] == 0
        assert em.cancel() is True
        wait_for(lambda: fj.terminated >= 1, "猶予の時計が束を止める")
    finally:
        hold.set()
    wait_status(em, "cancelled")
    assert r.m.log.find("export_force_stop")


@pytest.mark.parametrize("ending", ["done", "cancelled", "failed"])
def test_the_job_is_stopped_and_released_after_every_ending(kit, tmp_path, ending):  # noqa: F811
    """指摘 5・9（d 終わった後）。どの終わり方でも、係が束を止めて手放す（terminate と close）。"""
    fj = FakeJob()

    def run(stems_dir, dest, fmt, spec, *, cancel, on_spawn=None, **kw):  # noqa: ANN001, ANN003, ANN202
        on_spawn(_Proc())
        if ending == "cancelled":
            raise mixdown.ExportCancelled()
        if ending == "failed":
            raise mixdown.ExportError(mixdown.CODE_WRITE_FAILED, "x")
        return _outcome(dest)

    r, em = _mp3_ready(kit, tmp_path, fj, run)
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    wait_status(em, "done", "cancelled", "failed")
    assert fj.terminated >= 1 and fj.closed is True


def test_a_job_that_cannot_be_assigned_is_closed_and_the_run_fails(kit, tmp_path):  # noqa: F811
    fj = FakeJob(assign_error=True)

    def run(stems_dir, dest, fmt, spec, *, cancel, on_spawn=None, **kw):  # noqa: ANN001, ANN003, ANN202
        on_spawn(_Proc())
        return _outcome(dest)

    r, em = _mp3_ready(kit, tmp_path, fj, run)
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    snap = wait_status(em, "failed", "done", "cancelled")
    assert snap["status"] == "failed" and fj.closed is True


# ================================================================ 直し D1: 状態の表の全部の組
# 保存の窓（pick）の状態 = {予約済みで窓を出す前, 窓が出ている間, 窓が閉じた後の照会の間}、係の状態 = {起こす前, ffmpeg を起こす前,
# 起こした後で束に入れる前, 束に入れた後, 後始末の間, 終わりを決めて公開する前, 公開した後}。
# 起きる事 = {pick, start, cancel, release, stop, 窓の口が閉じる（saver の返り）, 係の成功／失敗／想定外／起こせない}。
# 1 マスごとの試験（名前 → マス）は、報告の「書き直した状態の表」にある。この節は、2 回目の指摘で足したマスを持つ。
class _HookLock:
    """`with` で使われる錠の包み。`arm()` の後の最初の「放す」の直後に、callback を 1 回呼ぶ（錠は放した後）。
    「対象の回を取る錠」と「合図を立てる錠」が別なら、その間に係が終わりを公開できる事を、止め具なしで再現する。"""

    def __init__(self, callback) -> None:  # noqa: ANN001
        self._inner = threading.Lock()
        self._callback = callback
        self._armed = False

    def arm(self) -> None:
        self._armed = True

    def __enter__(self):  # noqa: ANN204
        self._inner.acquire()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self._inner.release()
        if self._armed:
            self._armed = False
            self._callback()


@pytest.mark.parametrize("entry", ["cancel", "release", "stop"])
def test_cancel_release_and_stop_take_the_run_and_set_the_signal_in_one_lock_hold(kit, tmp_path, released, entry):  # noqa: F811
    """D1 指摘 5・10。`cancel`・`release`・`stop` は、対象の回を取る事と合図を立てる事を、同じ錠の中で行う。対象を取った錠を放した直後に
    係が「失敗」で終わりを公開しても（錠を放した直後の呼び戻しで再現）、合図はもう立っていて「やめた」になる（成功を返した「やめる」が、失敗に
    化けない）。分けて行う作りだと、その間に失敗が公開され、成功を返したのに失敗のままになる。"""
    hold = _held(released)
    r, em = ready_to_start(kit, tmp_path, run=hold)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    _wait_ev(hold.entered, "係の開始")
    run = em._run
    em._stop_wait = em._release_wait = support.tcfg()["outcome_wait_sec"]
    hooked = em._lock = _HookLock(lambda: em._finish_run(run, exporter._END_FAILED, None, "boom"))
    hooked.arm()
    if entry == "cancel":
        assert em.cancel() is True
    elif entry == "release":
        em.release(JOB)
    else:
        em.stop()
    snap = em.snapshot()
    assert snap["status"] == "cancelled", snap
    assert snap["reason"] == {"cancel": "user", "release": "song_changed", "stop": "closing"}[entry]


@pytest.mark.parametrize("how,cancel_in_window,status,reason", [
    ("returns", False, "done", None),
    ("returns", True, "done", None),                    # 名前を替えた（outcome を返した）後に来た合図は効かない
    ("cancelled", False, "cancelled", "user"),
    ("cancelled", True, "cancelled", "user"),
    ("export_error", False, "failed", None),
    ("export_error", True, "cancelled", "user"),        # 終わりを決めた後・公開する前に来た合図: 失敗でなく「やめた」
    ("unexpected", False, "failed", None),
    ("unexpected", True, "cancelled", "user"),
])
def test_a_cancel_between_the_run_ending_and_the_state_being_published_is_seen(kit, tmp_path, monkeypatch, how, cancel_in_window,  # noqa: F811
                                                                              status, reason):
    """D1 指摘 5・10。係が終わり方を見た後・状態を公開する前（束の後始末の間）に「やめる」が来る（その間は状態が running なので、
    cancel は True を返す）。公開する時に合図を見て決める: 名前を替えた物は出来た／替えていなくて合図ありは「やめた」（最初の理由）／合図なしは失敗。"""
    def run(stems_dir, dest, fmt, spec, *, cancel, **kw):  # noqa: ANN001, ANN003, ANN202
        if how == "returns":
            return _outcome(dest)
        if how == "cancelled":
            raise mixdown.ExportCancelled()
        if how == "export_error":
            raise mixdown.ExportError(mixdown.CODE_WRITE_FAILED, "write failed text")
        raise RuntimeError("boom")

    r, em = ready_to_start(kit, tmp_path, run=run)
    in_cleanup, go = threading.Event(), threading.Event()
    real_drop = em._drop_wjob

    def slow_drop(r_):  # noqa: ANN001, ANN202
        in_cleanup.set()
        go.wait()
        real_drop(r_)

    monkeypatch.setattr(em, "_drop_wjob", slow_drop)
    try:
        assert em.start(JOB, "wav", mix_obj()) == (True, None)
        _wait_ev(in_cleanup, "束の後始末")
        assert em.snapshot()["status"] == "running"
        if cancel_in_window:
            assert em.cancel() is True
    finally:
        go.set()
    snap = wait_status(em, "done", "failed", "cancelled")
    assert (snap["status"], snap["reason"]) == (status, reason), snap
    assert (snap["error"] is None) == (status != "failed") and (snap["result"] is None) == (status != "done")


def test_a_cancel_after_the_state_is_published_changes_nothing_and_returns_false(kit, tmp_path):  # noqa: F811
    """D1 指摘 5。公開した後の「やめる」（cancel・release・stop）は、その回を変えない。cancel は偽を返し、合図も立たない。"""
    r, em = ready_to_start(kit, tmp_path)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    snap = wait_status(em, "done")
    run = em._run
    assert em.cancel() is False and not run.cancel.is_set()
    em.stop()
    assert not run.cancel.is_set() and run.reason is None
    after = em.snapshot()
    assert (after["status"], after["reason"], after["result"]) == ("done", None, snap["result"])


def test_a_thread_that_cannot_start_after_a_cancel_ends_as_cancelled(kit, tmp_path, monkeypatch):  # noqa: F811
    """D1 指摘 5。係を起こせなかった時も、同じ決まり: 合図が立っていれば（起こそうとする間に来た「やめる」）「やめた」。立っていなければ失敗。"""
    r, em = ready_to_start(kit, tmp_path)
    real_thread = threading.Thread

    class Boom(real_thread):
        def start(self):  # noqa: ANN201
            if self.name == "export":
                assert em.cancel() is True
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(exporter.threading, "Thread", Boom)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    snap = em.snapshot()
    assert (snap["status"], snap["reason"]) == ("cancelled", "user") and em._run.finished.is_set()


# ---------------------------------------------------------------- 上書きの確かめの持ち越し（指摘 2）・管理するフォルダ（指摘 3）
def test_the_overwrite_mark_follows_the_pick_into_the_run(kit, tmp_path, released):  # noqa: F811
    """D1 指摘 2。窓が返した名前のまま（窓が上書きを確かめた）なら、書き出しに「上書きしてよい」を渡す。拡張子を直した名前（窓の確かめを
    通っていない）は、選んだ時に在るか無いかに関わらず、「上書きしてよくない」を渡す。選び直すと、印も選び直される（同じ名前へ戻しても）。"""
    seen: list = []

    def run(stems_dir, dest, fmt, spec, *, cancel, overwrite_ok=None, **kw):  # noqa: ANN001, ANN003, ANN202
        seen.append((dest.name, overwrite_ok))
        return _outcome(dest)

    r = Ready(kit, tmp_path)
    picks = iter([str(r.dest_dir / "a.wav"), str(r.dest_dir / "b.mp3"), str(r.dest_dir / "c.mp3"), str(r.dest_dir / "c.wav")])
    em = make(r, run=run, saver=lambda name, fmt, start_dir: next(picks))
    for fmt, want in (("wav", True), ("wav", False), ("mp3", True), ("mp3", False)):
        assert em.pick(JOB, fmt) == (True, None)
        before = len(seen)
        assert em.start(JOB, fmt, mix_obj()) == (True, None)
        wait_for(lambda: len(seen) > before and em.snapshot()["status"] != "running", "係の終わり")
        assert seen[-1][1] is want, (fmt, seen)
    assert [s[0] for s in seen] == ["a.wav", "b.wav", "c.mp3", "c.mp3"]


def test_start_notices_a_repick_of_the_same_destination(kit, tmp_path, monkeypatch):  # noqa: F811
    """D1 指摘 2（同じ値へ選び直された時）。start が照会している間に、同じ保存先へ選び直された（値は同じ）なら、始めない（印が替わりうる）。"""
    r, em = ready_to_start(kit, tmp_path)
    entered, proceed = _blocked_same_file(monkeypatch)
    results: list = []
    th = threading.Thread(target=lambda: results.append(em.start(JOB, "wav", mix_obj())), daemon=True)
    th.start()
    try:
        _wait_ev(entered, "start のファイルの照会")
        assert em.pick(JOB, "wav") == (True, None)        # 既定の窓は、同じ out.wav を返す
    finally:
        proceed.set()
    th.join(support.tcfg()["outcome_wait_sec"])
    assert results == [(False, exporter.REASON_BUSY)] and em.snapshot()["status"] == "idle"


def _link_or_skip(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as e:   # 権限が無い環境（Windows の開発者モードなし）では、リンクを作れない
        pytest.skip(f"symlink を作れない: {e}")


def test_pick_refuses_a_link_inside_a_managed_folder_that_points_outside(kit, tmp_path):  # noqa: F811
    """D1 指摘 3（本物のリンク）。管理するフォルダの中に在る、外を指すファイルのリンクの名前へ書くと、置き換えるのはそのリンク自体
    （リンクの先ではない）なので、断る。管理の外のリンク先を指すだけの、管理の外の名前は通す。"""
    r = Ready(kit, tmp_path)
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"x")
    inside_dir = r.m.stems_root / f"job{JOB}"
    inside_dir.mkdir(parents=True, exist_ok=True)
    link = inside_dir / "take.wav"
    _link_or_skip(link, outside)
    free_link = r.dest_dir / "free.wav"
    _link_or_skip(free_link, outside)
    picks = iter([str(link), str(free_link)])
    em = make(r, saver=lambda name, fmt, start_dir: next(picks))
    assert em.pick(JOB, "wav") == (False, exporter.REASON_DEST_IN_MANAGED_DIR)
    assert em.pick(JOB, "wav") == (True, None)


def test_in_managed_dir_uses_the_entry_place_and_also_the_followed_target(kit, tmp_path, monkeypatch):  # noqa: F811
    """D1 指摘 3（リンクを作れない環境でも走る形）。判定は、①置き換える名前そのものの場所（親を実体まで解く＋最後の名前。最後の名前のリンクは
    たどらない）と ②最後の名前をたどった先、の両方。どちらかが管理するフォルダの中なら断る。realpath を、決めたリンクだけ別の所へ解く物に替えて確かめる。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    root = r.m.stems_root
    inside_link = root / "job1" / "take.wav"          # 管理の中の名前。たどった先は管理の外
    outside_link = r.dest_dir / "out_to_inside.wav"   # 管理の外の名前。たどった先は管理の中
    plain_outside = r.dest_dir / "plain.wav"
    real = os.path.realpath
    outside_target = tmp_path / "elsewhere.wav"
    inside_target = root / "job1" / "target.wav"

    def fake_realpath(p, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if os.path.normcase(str(p)) == os.path.normcase(str(inside_link)):
            return real(outside_target)
        if os.path.normcase(str(p)) == os.path.normcase(str(outside_link)):
            return real(inside_target)
        return real(p, *a, **k)

    monkeypatch.setattr(exporter.os.path, "realpath", fake_realpath)
    assert em._in_managed_dir(inside_link) is True       # ①: 名前そのものが管理の中
    assert em._in_managed_dir(outside_link) is True      # ②: たどった先が管理の中
    assert em._in_managed_dir(plain_outside) is False


# ---------------------------------------------------------------- 窓が返った後の断る理由の順（指摘 8・7）
def _order_case(kit, tmp_path, *, closing=False, changed=False, record_replaced=False, answer="ok", managed_exists=False):  # noqa: ANN001
    """窓が開いている間に、条件を重ねて起こし、窓が返す答えで pick の戻りを見る。answer: ok | none | raise | managed。"""
    r = Ready(kit, tmp_path)
    holder: dict = {}
    if managed_exists:
        r.m.stems_root.mkdir(parents=True, exist_ok=True)
        (r.m.stems_root / "x.mp3").write_bytes(b"x")

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        em = holder["em"]
        if closing:
            em.stop()
        if changed:
            em.release(JOB)
        if record_replaced:
            with r.m.lock:
                r.m.current = jobs.JobRecord(job=JOB, in_path=r.song, out_dir=r.out)
        if answer == "raise":
            raise RuntimeError("window broke")
        if answer == "none":
            return None
        if answer == "managed":
            return str(r.m.stems_root / "x.wav")     # mp3 へ直すと x.mp3（在る）: 管理の中でもあり、直した名前が既に在るでもある
        return str(r.dest_dir / "ok.mp3")

    holder["em"] = em = make(r, saver=saver)
    return em.pick(JOB, "mp3"), em


@pytest.mark.parametrize("kw,want", [
    (dict(closing=True, changed=True), exporter.REASON_NO_RESULT),                       # 閉窓 ＞ 世代
    (dict(closing=True, answer="none"), exporter.REASON_NO_RESULT),                      # 閉窓 ＞ 選ばれなかった
    (dict(closing=True, answer="raise"), exporter.REASON_NO_RESULT),                     # 閉窓 ＞ 例外
    (dict(closing=True, answer="managed", managed_exists=True), exporter.REASON_NO_RESULT),   # 閉窓 ＞ 管理の中
    (dict(changed=True, answer="raise"), exporter.REASON_JOB_MISMATCH),                  # 世代 ＞ 例外
    (dict(changed=True, answer="none"), exporter.REASON_JOB_MISMATCH),                   # 世代 ＞ 選ばれなかった
    (dict(changed=True, answer="managed", managed_exists=True), exporter.REASON_JOB_MISMATCH),   # 世代 ＞ 管理の中
    (dict(record_replaced=True), exporter.REASON_JOB_MISMATCH),                          # 親の記録が入れ替わった ＞ 受ける
    (dict(answer="raise"), exporter.REASON_PICK_FAILED),                                 # 例外
    (dict(answer="none"), exporter.REASON_DIALOG_CANCELLED),                             # 選ばれなかった
    (dict(answer="managed", managed_exists=True), exporter.REASON_DEST_IN_MANAGED_DIR),  # 管理の中 ＞ 直した名前が既に在る
    (dict(), None),                                                                      # 受ける
])
def test_the_refusal_order_after_the_dialog_returns(kit, tmp_path, kw, want):  # noqa: F811
    """D1 指摘 8。窓が返った後の断る理由の順（決めた順）: 閉窓 → no_result／世代・番号・親の記録が替わった → job_mismatch／例外 → pick_failed／
    選ばれなかった → dialog_cancelled／管理するフォルダの中 → dest_in_managed_dir／直した名前が既に在る → dest_exists／それ以外 → 受ける。"""
    result, em = _order_case(kit, tmp_path, **kw)
    assert result == ((want is None), want)
    assert em.snapshot()["picking"] is False
    assert em.snapshot()["last_pick"] is None or em.snapshot()["last_pick"]["reason"] == want


def test_a_dest_exists_refusal_comes_after_the_managed_check_only_when_not_managed(kit, tmp_path):  # noqa: F811
    """D1 指摘 8。管理の外で、直した名前が既に在る時だけ dest_exists（上の表の最後から 2 つ目の行の対）。"""
    r = Ready(kit, tmp_path)
    (r.dest_dir / "e.mp3").write_bytes(b"x")
    em = make(r, saver=lambda name, fmt, start_dir: str(r.dest_dir / "e.wav"))
    assert em.pick(JOB, "mp3") == (False, exporter.REASON_DEST_EXISTS)


def test_a_failure_in_the_refusal_check_is_pick_failed_not_a_silent_cancel(kit, tmp_path):  # noqa: F811
    """D1 指摘 7（親の側）。保存先の照会が例外で落ちても、「選ばれなかった」（dialog_cancelled。無表示）でなく pick_failed。
    記録に出る。前の選びは残る。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    assert em.pick(JOB, "wav") == (True, None)
    em._dest_refusal = lambda dest, chosen: (_ for _ in ()).throw(OSError("inspect failed"))
    assert em.pick(JOB, "wav") == (False, exporter.REASON_PICK_FAILED)
    assert em.snapshot()["last_pick"] == {"n": 2, "job": JOB, "accepted": False, "reason": exporter.REASON_PICK_FAILED}
    assert em.snapshot()["destination"] == {"name": "out.wav", "format": "wav"}
    assert [e["event"] for e in r.m.log.entries].count("export_pick_error") == 1


# ---------------------------------------------------------------- MP3 の後始末が、決めた時間の内に終わる（指摘 4・10。管理の側）
def test_a_real_mp3_cancel_with_a_stuck_child_finishes_within_the_cleanup_formula(kit, tmp_path):  # noqa: F811
    """D1 指摘 4・10。本物の芯で、止まらない子・詰まったパイプ（偽物）の MP3 をやめる。管理が別の曲・窓を閉じるで待つ上限（式）の内に、
    係が「終わった」まで進む。待ちを呼び出しごとに使い直す作りだと、止める待ちが重複して式の上限を超える（数で見る: 子への wait は 1 回）。"""
    from test_mixdown import _StuckProc

    class Child(_StuckProc):
        _handle = 4242   # WinJob.assign が読む

    release, gate, at_second_write = threading.Event(), threading.Event(), threading.Event()
    child = Child(release)

    def write(data):  # noqa: ANN001, ANN202
        """2 回目の書き込みで止まる（やめる合図を出すまで、区切りの途中で係を止めておく）。"""
        child.writes = getattr(child, "writes", 0) + 1
        if child.writes == 2:
            at_second_write.set()
            gate.wait()
        return len(data)

    child.stdin.write = write
    cfg = ms.export_cfg(ffmpeg_stop_wait_sec=0.2, cancel_grace_sec=0.05, part_remove_wait_sec=0.2, cleanup_margin_sec=0.1)
    r = Ready(kit, tmp_path)
    em = exporter.ExportManager(r.m, FeatureGate(), config=cfg, popen=lambda a, **k: child, job_factory=lambda: FakeJob())
    em.set_saver(lambda name, fmt, start_dir: str(r.dest_dir / "out.mp3"))
    try:
        assert em.pick(JOB, "mp3") == (True, None)
        assert em.start(JOB, "mp3", mix_obj()) == (True, None)
        _wait_ev(at_second_write, "2 回目の書き込み")
        run = em._run
        assert em.cancel() is True
        gate.set()
        assert run.finished.wait(mixdown.cleanup_wait_sec(cfg["export"]) + support.tcfg()["outcome_wait_sec"])
        assert child.wait_calls == 1 and child.kill_calls >= 1
        snap = em.snapshot()
        assert (snap["status"], snap["reason"]) == ("cancelled", "user")
        assert r.listing() == []
    finally:
        gate.set()
        release.set()


# ================================================================ 固まらない（指摘 9）
def test_a_thread_that_cannot_start_ends_as_failed_and_nothing_is_stuck(kit, tmp_path, monkeypatch):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    real_thread = threading.Thread

    class Boom(real_thread):
        def start(self):  # noqa: ANN201
            if self.name == "export":
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(exporter.threading, "Thread", Boom)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    snap = em.snapshot()
    assert snap["status"] == "failed" and snap["error"] == t("export.unexpected") and snap["seq"] == 1
    assert r.m.log.find("export_thread_start_failed")
    assert em.cancel() is False
    assert em.pick(JOB, "wav") == (True, None)           # 次の回を選べる
    em.stop()                                            # 待たずに返る（「終わった」の印が立っている）


class _BadJob(FakeJob):
    """止める・手放すが、どちらも失敗する束。"""

    def terminate(self, exit_code: int = 1) -> None:
        self.terminated += 1
        raise OSError("terminate failed")

    def close(self) -> None:
        self.closed = True
        raise OSError("close failed")


def test_a_job_that_fails_to_stop_or_close_still_lets_the_run_finish(kit, tmp_path):  # noqa: F811
    """指摘 9。束を止める・手放すのどちらが失敗しても、次の 1 つへ進み、状態を確定して「終わった」の印を立てる（stop が待たされない）。"""
    fj = _BadJob()

    def run(stems_dir, dest, fmt, spec, *, cancel, on_spawn=None, **kw):  # noqa: ANN001, ANN003, ANN202
        on_spawn(_Proc())
        return _outcome(dest)

    r, em = _mp3_ready(kit, tmp_path, fj, run)
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    wait_status(em, "done", "failed", "cancelled")
    assert fj.terminated >= 1 and fj.closed is True        # terminate が失敗しても close へ進んだ
    assert len(r.m.log.find("export_job_cleanup_failed")) == 2
    em._stop_wait = 5.0
    em.stop()
    assert r.m.log.find("export_stop_wait_expired") == []


def test_a_failing_log_does_not_stop_the_state_from_being_decided(kit, tmp_path, monkeypatch):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)

    def broken(event, **fields):  # noqa: ANN001, ANN003, ANN202
        raise OSError("log is not writable")

    monkeypatch.setattr(r.m.log, "write", broken)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert wait_status(em, "done", "failed")["status"] == "done"


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_cleanup_that_raises_still_decides_the_state_and_sets_the_finished_mark(kit, tmp_path, monkeypatch):  # noqa: F811
    """指摘 9。束の後始末そのものが例外を投げても、状態と「終わった」の印は必ず確定する（stop・release が待たされない）。"""
    r, em = ready_to_start(kit, tmp_path)

    def broken(run):  # noqa: ANN001, ANN202
        raise RuntimeError("cleanup broke")

    monkeypatch.setattr(em, "_drop_wjob", broken)
    em._stop_wait = 5.0
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert wait_status(em, "done", "failed")["status"] == "done"
    run = em._run
    assert run is not None and run.finished.is_set()
    em.stop()
    assert r.m.log.find("export_stop_wait_expired") == []

