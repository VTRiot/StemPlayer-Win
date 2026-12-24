"""F7 の保存契約を、本物の配信口と memory.json の再読込で確かめる。"""
import json
import subprocess
import types
from pathlib import Path

import pytest

from app.memory import MemoryStore
from jobs_support import kit  # noqa: F401
from test_server_memory import K1, K2, SONG, _enter, _put_result, _save, serve  # noqa: F401

# 100% 速度の曲頭を基準にした整数フレーム。POST の null は消去、欠落は保持。
SECTION = {"start_frame": 16000, "end_frame": 32000}
BAD_SECTIONS = [
    "invalid", [16000, 32000], {}, {"start_frame": 16000},
    {**SECTION, "start_frame": -1}, {**SECTION, "start_frame": True},
    {**SECTION, "start_frame": 1.5}, {**SECTION, "start_frame": "16000"},
    {**SECTION, "end_frame": 16000}, {**SECTION, "end_frame": 15999},
    {**SECTION, "end_frame": float("inf")},
]


def seed(path, **fields):
    path.write_text(json.dumps({
        "version": 1, "prefs": {}, "songs": {K1: {**SONG, **fields, "seq": 1}}, "seq": 1,
    }), encoding="utf-8")


@pytest.mark.parametrize("bad", BAD_SECTIONS)
def test_bad_disk_section_only_drops_the_section(kit, tmp_path, serve, bad):
    path = tmp_path / "memory.json"
    seed(path, section=bad)
    manager = kit.manager()
    _enter(manager, _put_result(tmp_path, 1, K1), 1)
    _, client, _ = serve(manager, MemoryStore(path, 200))
    assert client.state()["memory"]["song"] == {**SONG, "seq": 1}


def test_legacy_memory_is_readable(tmp_path):
    path = tmp_path / "memory.json"
    seed(path)
    before = path.read_bytes()
    assert MemoryStore(path, 200).snapshot(K1)["song"] == {**SONG, "seq": 1}
    assert path.read_bytes() == before


def test_previous_reader_accepts_version_one_with_section(tmp_path):
    # Published 1.1.0 source, pinned before either acceptance change.
    repo = Path(__file__).resolve().parents[1]
    shown = subprocess.run(["git", "-C", str(repo), "show", "c60ebf7:app/memory.py"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if shown.returncode:
        pytest.skip("公開した 1.1.0 のコミットが、このリポジトリに無い")
    source = shown.stdout
    legacy = types.ModuleType("memory_1_1_0")
    exec(compile(source, "1.1.0/app/memory.py", "exec"), legacy.__dict__)
    path = tmp_path / "memory.json"
    seed(path, section=SECTION)
    assert legacy.MemoryStore(path, 200).snapshot(K1)["song"] == {**SONG, "seq": 1}


@pytest.mark.parametrize("operation", ["save", "omit", "clear", "malformed"])
def test_section_post_and_reload(kit, tmp_path, serve, operation):
    path = tmp_path / "memory.json"
    if operation != "save":
        seed(path, section=SECTION)
    body = {
        "save": {"section": SECTION},
        "omit": {"position_frame": 42},
        "clear": {"section": None},
        "malformed": {"section": {"start_frame": True, "end_frame": 32000}, "position_frame": 42},
    }[operation]
    manager = kit.manager()
    _enter(manager, _put_result(tmp_path, 1, K1), 1)
    _, client, _ = serve(manager, MemoryStore(path, 200))
    assert _save(client, key=K1, song=body) == (200, {"accepted": True})
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert disk["version"] == 1
    live = client.state()["memory"]
    reopened = MemoryStore(path, 200)
    assert live == {"key": K1, **reopened.snapshot(K1)}
    assert reopened.snapshot(K2)["song"] is None
    if operation == "clear":
        assert "section" not in disk["songs"][K1]
        assert "section" not in live["song"]
        assert {k: live["song"][k] for k in SONG} == SONG
    elif operation != "malformed":
        assert disk["songs"][K1]["section"] == SECTION
        assert live["song"]["section"] == SECTION
    else:
        # The disposition of a previously valid value on a malformed POST is
        # unspecified. Verify that the malformed value itself never takes effect.
        assert live["song"].get("section") in (None, SECTION)
        assert disk["songs"][K1].get("section") in (None, SECTION)
    if "position_frame" in body:
        assert live["song"]["position_frame"] == 42


@pytest.mark.parametrize("late,last", [(SECTION, None), (None, SECTION), (SECTION, {**SECTION, "end_frame": 40000})],
                         ids=["set-then-clear", "clear-then-set", "set-then-set"])
def test_a_save_the_window_gave_up_on_cannot_overwrite_a_newer_one(kit, tmp_path, serve, late, last):
    """時間切れで画面が見限った古い保存が、新しい保存の後に届いても、書かずに断る（画面の側は、断られた分を未確認として送り直す）。"""
    path = tmp_path / "memory.json"
    seed(path, section=SECTION)
    manager = kit.manager()
    _enter(manager, _put_result(tmp_path, 1, K1), 1)
    _, client, _ = serve(manager, MemoryStore(path, 200))
    assert _save(client, key=K1, song={"section": last, "position_frame": 2}, order=["w", 2]) == (200, {"accepted": True})
    before = path.read_bytes()
    for body in ({"key": K1, "song": {"section": late, "position_frame": 1}}, {"key": K2, "song": {"position_frame": 1}},
                 {"prefs": {"master": 0.5}}):
        assert _save(client, **body, order=["w", 1]) == (200, {"accepted": False})
    assert path.read_bytes() == before
    # 開き直した窓（別の番号の組）と、番号の無い・形の悪い頼みは、今までどおり受ける
    for order in (["reloaded", 1], None, ["w"], ["w", "3"], "w", [["w"], 9]):
        assert _save(client, key=K1, song={"position_frame": 3}, order=order) == (200, {"accepted": True}), order


def test_a_failed_write_does_not_use_up_the_order(tmp_path, monkeypatch):
    store = MemoryStore(tmp_path / "memory.json", 200)
    with monkeypatch.context() as m:
        m.setattr(store, "_write_atomic", lambda payload: (_ for _ in ()).throw(OSError("disk")))
        assert store.save(K1, {"position_frame": 1}, order=["w", 2]) is False
    assert store.save(K1, {"position_frame": 1}, order=["w", 1]) is True
