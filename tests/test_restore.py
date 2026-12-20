"""M7-swap: 前の画面で起きる入口（`--restore`）と、起動のときの片付けで 1 つだけ残す道。窓なし。

守っていること（受け入れ条件 2・6・7）:
- 済んだ結果のフォルダを `restore_result` で受け取ると、曲の名前つきの「読み込み中（D）」に入り、画面の返事（`report_load`）で →R になる。
  分離はやり直さない（`job_start` が出ない）。窓を閉じたときの後始末は、結果を消さない（束なし）
- 受け取れないときは、状態を何も変えず、記録 `restore_rejected`（reason つき）が 1 行残り、起動は止まらない（ふつうの起動＝曲なし）
- `--restore` を渡さない起動は今と同じ（片付けは全部消す・記録の形も同じ）。渡したときは、そのフォルダだけを残して、ほかを消す
- `--restore` は `--open`・`--selftest` と同時に使えない（窓の前に、使い方の誤りで終わる）
- 記録 `select_accepted` に曲のパス `path` が出る（E9。後の版の状態 S を戻すため）

見る物: 親（`JobManager`）の状態・`snapshot`・配信口の問い合わせの返事（曲の名前）・記録・結果のフォルダの有無。
見ていない物: 実物の窓と画面の読み込み（D→R は `report_load` を試験が呼んで代わりにする）・実物の分離・exe の入口の作業フォルダの扱い
（`tests/test_exe_root.py`）。試験は pytest の一時フォルダの中だけを使い、本物の `_work/stems`・記録の置き場には書かない。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import jobs, main
from app.jobs import STATE_A, STATE_D, STATE_R, STATE_S, EventLog, JobManager, validate_result
from app.server import AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_main import FakeWv

SAMPLES = 10   # 検査が見るのは「大きさ」だけ（samples × チャンネル数 × 4 バイト）。中身の無い小さな WAV で足りる


def _song(tmp_path: Path, name: str = "song.mp3") -> Path:
    p = tmp_path / name
    p.write_bytes(b"ID3 fake")
    return p


def _result(stems: Path, job: int, song: Path, *, meta: dict | str | None = None) -> Path:
    """済んだ結果のフォルダの偽物（実物の形: 4 本の WAV と meta.json の job・samples・source.path）。"""
    d = stems / f"job{job}"
    d.mkdir(parents=True, exist_ok=True)
    need = SAMPLES * config.load()["audio"]["channels"] * jobs._BYTES_PER_SAMPLE
    for name in STEM_NAMES:
        stem_path(d, name).write_bytes(b"\0" * need)
    if meta is None:
        meta = {"job": job, "samples": SAMPLES, "source": {"path": str(song)}}
    (d / META_NAME).write_text(meta if isinstance(meta, str) else json.dumps(meta), encoding="utf-8")
    return d


def _events(m: JobManager, name: str) -> list[dict]:
    return m.log.find(name)


# ---------------------------------------------------------------------- 受け取る（条件 2）
def test_restore_result_enters_D_then_R_and_sets_the_job_counter(kit, tmp_path):  # noqa: F811
    """見る物: 受け取ると D・今のジョブの番号・曲の名前が出る。画面の返事で R。`job_counter` が受け取った番号（3）になる（次の分離が使う番号の元。次の分離を
    開始して番号を測ってはいない）。記録に job_start が無い。窓を閉じたときの後始末（束なし）の後、結果のフォルダが在る（4 本と meta.json の中身が前後で同じかは
    比べていない）。"""
    song = _song(tmp_path)
    d = _result(kit.stems, 3, song)
    m = kit.manager(validate=validate_result)
    assert m.restore_result(d) is True
    snap = m.snapshot()
    assert (snap["state"], snap["job"]) == (STATE_D, 3)
    assert AppServer(m)._state_reply()["name"] == "song"
    assert m.job_counter == 3
    assert m.report_load(3, True) is True and m.state == STATE_R
    assert _events(m, "restore_result") == [{"event": "restore_result", "job": 3, "ok": True}]
    assert not _events(m, "job_start") and not _events(m, "restore_rejected")
    assert m._shutdown_steps()["checked"] == "none" and d.is_dir()


def test_restore_result_accepts_a_path_spelled_with_dotdot(kit, tmp_path):  # noqa: F811
    """見る物: `..` を含む書き方でも、直下の子と見分けられる（片付けで残す指定と同じ比べ方）。"""
    d = _result(kit.stems, 1, _song(tmp_path))
    m = kit.manager(validate=validate_result)
    assert m.restore_result(kit.stems / "elsewhere" / ".." / d.name) is True


# ---------------------------------------------------------------------- 断る（条件 6）。状態を変えない・理由が記録に 1 行
def _broken_missing_song(kit, tmp_path):  # noqa: ANN001, ANN202
    return _result(kit.stems, 1, tmp_path / "gone.mp3")


def _broken_no_folder(kit, tmp_path):  # noqa: ANN001, ANN202
    return kit.stems / "job1"


def _broken_missing_wav(kit, tmp_path):  # noqa: ANN001, ANN202
    d = _result(kit.stems, 1, _song(tmp_path))
    stem_path(d, STEM_NAMES[0]).unlink()
    return d


def _broken_no_meta(kit, tmp_path):  # noqa: ANN001, ANN202
    d = _result(kit.stems, 1, _song(tmp_path))
    (d / META_NAME).unlink()
    return d


def _broken_meta_text(kit, tmp_path):  # noqa: ANN001, ANN202
    return _result(kit.stems, 1, _song(tmp_path), meta="{ not json")


def _broken_meta_without_source(kit, tmp_path):  # noqa: ANN001, ANN202
    return _result(kit.stems, 1, _song(tmp_path), meta={"job": 1, "samples": SAMPLES})


def _broken_outside_root(kit, tmp_path):  # noqa: ANN001, ANN202
    return _result(tmp_path / "other_place", 1, _song(tmp_path))


def _broken_job_number_mismatch(kit, tmp_path):  # noqa: ANN001, ANN202
    """フォルダは job2 だが、meta.json の番号は 1。"""
    song = _song(tmp_path)
    return _result(kit.stems, 2, song, meta={"job": 1, "samples": SAMPLES, "source": {"path": str(song)}})


def _broken_folder_is_a_file(kit, tmp_path):  # noqa: ANN001, ANN202
    kit.stems.mkdir(parents=True, exist_ok=True)
    (kit.stems / "job1").write_text("x", encoding="utf-8")
    return kit.stems / "job1"


BROKEN = [
    ("song_missing", "song_missing", _broken_missing_song),
    ("no_folder", "not_under_root", _broken_no_folder),
    ("missing_wav", "invalid", _broken_missing_wav),
    ("no_meta", "meta_unreadable", _broken_no_meta),
    ("meta_not_json", "meta_unreadable", _broken_meta_text),
    ("meta_without_source", "meta_unreadable", _broken_meta_without_source),
    ("outside_root", "not_under_root", _broken_outside_root),
    ("job_number_mismatch", "invalid", _broken_job_number_mismatch),
    ("folder_is_a_file", "not_under_root", _broken_folder_is_a_file),
]


@pytest.mark.parametrize("label,reason,make", BROKEN, ids=[b[0] for b in BROKEN])
def test_restore_result_refuses_and_changes_nothing(kit, tmp_path, label, reason, make):  # noqa: F811, ANN001
    """見る物: 受け取れない入力ごとに、False・状態/snapshot/今のジョブ/選んだ曲/ジョブの番号が変わらない・記録 `restore_rejected` が
    その reason で 1 行・`restore_result` は出ない・渡されたフォルダを消さない。見ていない物: 窓の側（断った後は、ふつうの起動と同じ A）。"""
    d = make(kit, tmp_path)
    m = kit.manager(validate=validate_result)
    before = m.snapshot()
    assert m.restore_result(d) is False
    assert m.snapshot() == before and m.state == STATE_A
    assert m.current is None and m.selected_path is None and m.job_counter == 0
    rej = _events(m, "restore_rejected")
    assert len(rej) == 1 and rej[0]["reason"] == reason, rej
    assert not _events(m, "restore_result")
    assert d.exists() or label == "no_folder"   # 断っても消さない（片付けは別の道）


def test_restore_result_refuses_when_state_is_not_A(kit, tmp_path):  # noqa: F811
    """見る物: 起動の後で曲を選んだ後（S）に呼ばれても、状態を上書きしない（進行中の分離を壊さないための歯止め）。"""
    d = _result(kit.stems, 1, _song(tmp_path))
    m = kit.manager(validate=validate_result)
    kit.select(m)
    before = m.snapshot()
    assert m.restore_result(d) is False
    assert m.snapshot() == before and m.state == STATE_S
    assert _events(m, "restore_rejected")[0]["reason"] == "state"


# ---------------------------------------------------------------------- 起動のときの片付け（条件 7）
def _populate(stems: Path, tmp_path: Path) -> None:
    song = _song(tmp_path)
    for job in (1, 2, 3):
        _result(stems, job, song)
    (stems / "stray.txt").write_text("x", encoding="utf-8")


def test_for_app_without_keep_cleans_everything_and_record_is_unchanged(tmp_path):
    """見る物: `keep` を渡さない `for_app` は全部消す。記録 `startup_clean` は今までの形（`kept` の項目が無い）。"""
    stems = tmp_path / "stems"
    _populate(stems, tmp_path)
    m = JobManager.for_app(stems_root=stems, log=EventLog())
    assert list(stems.iterdir()) == []
    assert m.log.find("startup_clean")[-1] == {"event": "startup_clean", "removed": 4, "failed": 0}


def test_for_app_with_keep_leaves_only_that_folder_by_name(tmp_path):
    """見る物: `keep` を渡すと、そのフォルダだけが残り（中身は、残ったファイルの名前の一覧だけ。内容が書き換わらない事は見ていない）、ほかの job・散らばったファイルは消える。
    記録に kept が出る。`..` を含む書き方の `keep` でも同じ。"""
    stems = tmp_path / "stems"
    _populate(stems, tmp_path)
    keep = stems / "x" / ".." / "job2"
    m = JobManager.for_app(stems_root=stems, log=EventLog(), keep=keep)
    assert sorted(p.name for p in stems.iterdir()) == ["job2"]
    assert sorted(p.name for p in (stems / "job2").iterdir()) == sorted([META_NAME, *[stem_path(stems / "job2", n).name for n in STEM_NAMES]])
    assert m.log.find("startup_clean")[-1] == {"event": "startup_clean", "removed": 3, "failed": 0, "kept": 1}


@pytest.mark.parametrize("where", ["outside", "missing"])
def test_for_app_keep_that_is_not_a_child_keeps_nothing(tmp_path, where):
    """見る物: `keep` が `stems_root` の外・存在しない物のときは、何も残さず全部消す（外のフォルダは触らない）。kept は 0。"""
    stems = tmp_path / "stems"
    _populate(stems, tmp_path)
    outside = _result(tmp_path / "other_place", 1, _song(tmp_path, "o.mp3"))
    keep = outside if where == "outside" else stems / "job9"
    m = JobManager.for_app(stems_root=stems, log=EventLog(), keep=keep)
    assert list(stems.iterdir()) == [] and outside.is_dir()
    assert m.log.find("startup_clean")[-1]["kept"] == 0


# ---------------------------------------------------------------------- 入口 --restore（条件 2・6・7）
def test_parse_args_restore_and_exclusions(tmp_path):
    """見る物: `--restore` が読める。`--open`・`--selftest` と同時に使うと、窓の前に使い方の誤りで終わる（終了コード 2）。"""
    assert main.parse_args([]).restore is None
    assert main.parse_args(["--restore", "x"]).restore == "x"
    for argv in (["--restore", "x", "--open", "y.mp3"], ["--open", "y.mp3", "--restore", "x"],
                 ["--restore", "x", "--selftest", str(tmp_path)]):
        with pytest.raises(SystemExit) as e:
            main.parse_args(argv)
        assert e.value.code == 2, argv
    with pytest.raises(SystemExit):
        main.parse_args(["--restore"])


def _run_real(argv, tmp_path, monkeypatch, stems):  # noqa: ANN001, ANN202
    """`run` を、本物の `JobManager.for_app`（片付けつき）と模型の窓で回す。記録・結果は一時フォルダだけ。窓を起こさない。"""
    monkeypatch.delenv(main.ENV_WEBVIEW2_ARGS, raising=False)
    got: dict = {}

    def factory(**kw):  # noqa: ANN003, ANN202
        got["kw"] = dict(kw)
        got["m"] = JobManager.for_app(stems_root=stems, log=EventLog(), exit_fn=lambda: None, **kw)
        return got["m"]

    main.run(list(argv), webview_module=FakeWv([]), manager_factory=factory,
             icon_setter=lambda w: None, appid_setter=lambda: None)
    return got


def test_run_with_restore_cleans_all_but_that_folder_and_starts_with_the_result(tmp_path, monkeypatch):
    """見る物（条件 2・7）: `--restore <結果のフォルダ>` で起きると、片付けはそのフォルダだけを残し、親は同じ曲・結果ありの流れ
    （D。画面の返事で R）に入っている。分離（job_start）は出ない。見ていない物: 実物の窓の読み込み。"""
    stems = tmp_path / "stems"
    _populate(stems, tmp_path)
    got = _run_real(["--restore", str(stems / "job2")], tmp_path, monkeypatch, stems)
    m = got["m"]
    assert got["kw"] == {"keep": (stems / "job2").absolute()}
    assert sorted(p.name for p in stems.iterdir()) == ["job2"]
    assert (m.state, m.snapshot()["job"], m.selected_path.name) == (STATE_D, 2, "song.mp3")
    assert AppServer(m)._state_reply()["name"] == "song"
    assert m.report_load(2, True) is True and m.state == STATE_R
    assert not _events(m, "job_start") and len(_events(m, "restore_result")) == 1


def test_run_with_open_selects_the_song_and_passes_no_keep(tmp_path, monkeypatch):
    """見る物（条件 2 の S・条件 7）: `--open` だけの起動は、同じ曲が選ばれた画面（S）で、片付けは今までどおり全部消す
    （`manager_factory` へ `keep` を渡さない）。記録 `select_accepted` に曲のパスが出る（E9）。"""
    stems = tmp_path / "stems"
    _populate(stems, tmp_path)
    song = _song(tmp_path, "pick.mp3")
    got = _run_real(["--open", str(song)], tmp_path, monkeypatch, stems)
    m = got["m"]
    assert got["kw"] == {} and list(stems.iterdir()) == []
    assert m.state == STATE_S and AppServer(m)._state_reply()["name"] == "pick"
    acc = _events(m, "select_accepted")
    assert len(acc) == 1 and acc[0]["path"] == str(song)


def test_run_without_arguments_starts_empty_like_before(tmp_path, monkeypatch):
    """見る物（条件 7）: 何も渡さない起動は今と同じ: `keep` を渡さず、全部消し、曲なし（A）。"""
    stems = tmp_path / "stems"
    _populate(stems, tmp_path)
    got = _run_real([], tmp_path, monkeypatch, stems)
    assert got["kw"] == {} and list(stems.iterdir()) == [] and got["m"].state == STATE_A
    assert not _events(got["m"], "restore_result") and not _events(got["m"], "restore_rejected")


@pytest.mark.parametrize("label,reason,make", BROKEN, ids=[b[0] for b in BROKEN])
def test_run_with_unusable_restore_starts_normally_and_logs_why(tmp_path, monkeypatch, label, reason, make):  # noqa: ANN001
    """見る物（条件 6）: 渡された結果が使えない 9 通りで、起動は止まらず（run が戻り、後始末まで行く）、状態は曲なし（A）・
    記録 `restore_rejected` が 1 行（reason つき）。見ていない物: 断られた後の stems の中身（渡されたフォルダは片付けで残る場合がある。
    次の起動で消える。受け入れ条件 6 が見るのは「起動が止まらない・理由が残る」）。"""
    class _Kit:   # make() が使う入れ物（stems の置き場だけ）
        stems = tmp_path / "stems"

    stems = _Kit.stems
    stems.mkdir(parents=True, exist_ok=True)
    d = make(_Kit, tmp_path)
    got = _run_real(["--restore", str(d)], tmp_path, monkeypatch, stems)
    m = got["m"]
    assert m.state == STATE_A and m.current is None
    assert [r["reason"] for r in _events(m, "restore_rejected")] == [reason]
    assert not _events(m, "restore_result") and not _events(m, "job_start")
