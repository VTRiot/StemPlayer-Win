"""Named lists through the production AppServer, HTTP and ui_core.js."""
import hashlib
import json
import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from time import monotonic

import numpy as np
import pytest
import soundfile as sf

import node_guard
from app.library import Library
from app.server import AppServer
from jobs_support import kit  # noqa: F401
from stemcore import config, stemset
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_memory_assembled import NODE_DEADLINE_SEC, WAIT_LIMIT_SEC, self_node
from test_server import Client

RUNNER = Path(__file__).resolve().parent / "web_js/run_list_files_assembled.cjs"
CORE = RUNNER.parents[2] / "app/web/ui_core.js"


def document(name, items):
    return {"version": 1, "playlists": [{"name": name, "items": items}]}


def drain_auto_add(server):
    # Capture the worker under its lock, then let it finish outside the lock.
    # A missing worker means the queue has already been drained.
    with server._auto_lock:
        worker = server._auto_thread
    if worker is not None:
        worker.join(WAIT_LIMIT_SEC)
        assert not worker.is_alive(), "automatic playlist add did not finish"


def test_list_files_assembled(tmp_path, kit, monkeypatch):  # noqa: F811
    deadline = monotonic() + NODE_DEADLINE_SEC
    node = self_node()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    cfg = config.load()
    if not shutil.which(cfg["decode"]["ffmpeg"]):
        pytest.skip("Configured ffmpeg is unavailable")
    rate = cfg["audio"]["sample_rate"]
    channels = cfg["audio"]["channels"]
    songs = {}
    for index, name in enumerate("ABCD", 1):
        path = tmp_path / f"{name}.wav"
        sf.write(path, np.full((rate, channels), index / 16), rate, subtype="PCM_16")
        songs[name] = {
            "key": hashlib.sha256(path.read_bytes()).hexdigest(),
            "path": str(path), "title": name,
        }

    cache = tmp_path / "cache"
    cached = cache / songs["B"]["key"]
    cached.mkdir(parents=True)
    for stem in STEM_NAMES:
        sf.write(stem_path(cached, stem), np.full((rate, channels), 1 / 16), rate, subtype="FLOAT")
    (cached / META_NAME).write_text(json.dumps({
        "job": 7, "samples": rate,
        "source": {"path": songs["B"]["path"], "sha256": songs["B"]["key"]},
    }), encoding="utf-8")
    legacy = tmp_path / "playlist.json"
    named = tmp_path / "playlists" / "Practice.stemlist"
    other = tmp_path / "Other.stemlist"
    other.write_text(json.dumps(document("Other", [songs["B"]])), encoding="utf-8")
    previous = named.with_name("Previous list.stemlist")
    starts = []

    def separation_forbidden(*args, **kwargs):
        starts.append(True)
        raise AssertionError("the list story must never start separation")

    @contextmanager
    def parent(picks=()):
        paths = iter(songs[name]["path"] for name in picks)
        manager = kit.manager(
            spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(), validate=None,
            cache_root=cache,
        )
        monkeypatch.setattr(manager, "start", separation_forbidden)
        server = AppServer(
            manager, picker=lambda: next(paths), export_dir=lambda: None,
            library=Library(cache, log=manager.log.write),
        )
        server.start()
        try:
            yield server
        finally:
            try:
                drain_auto_add(server)
            finally:
                try:
                    server.stop()
                finally:
                    manager.shutdown(exit_fn=lambda: None)

    def screen(server, phase):
        scenario = tmp_path / f"{phase}.json"
        scenario.write_text(json.dumps({
            "base": server.base_url, "phase": phase, "songs": songs,
            "named": str(named), "legacy": str(legacy), "previous": str(previous),
            "other": str(other), "waitMs": WAIT_LIMIT_SEC * 1000,
        }), encoding="utf-8")
        remaining = deadline - monotonic()
        assert remaining > 0, f"story deadline before {phase}"
        result = node_guard.run_node(
            [node, str(RUNNER), str(scenario)], cwd=str(tmp_path), timeout=remaining,
            env=dict(os.environ, STEMPLAYER_CORE_PATH=str(CORE)),
            capture_output=True, text=True, encoding="utf-8",
        )
        assert result.returncode == 0, f"{phase}\n{result.stderr}\n{result.stdout}"

    save_calls = []

    def save_dialog(suggested, directory):
        save_calls.append((suggested, Path(directory)))
        return str(named.with_suffix(""))

    with parent("AA") as server:
        server.set_list_dialogs(save_dialog, None)
        screen(server, "save")
        drain_auto_add(server)
        assert server.playlist.items() == [songs["B"], songs["A"]]
    assert len(save_calls) == 1 and save_calls[0][1] == named.parent

    open_calls = []
    hashing_d, release_d = Event(), Event()
    describe_source = stemset.describe_source

    def gated_fingerprint(path):
        if Path(path) == Path(songs["D"]["path"]):
            hashing_d.set()
            assert release_d.wait(WAIT_LIMIT_SEC), "chooser did not release D's fingerprint"
        return describe_source(path)

    with monkeypatch.context() as gate:
        gate.setattr(stemset, "describe_source", gated_fingerprint)
        with parent("CD") as server:
            def open_dialog(_directory):
                target = (named, other, named)[len(open_calls)]
                open_calls.append(target)
                if len(open_calls) == 3:
                    assert hashing_d.wait(WAIT_LIMIT_SEC), "D's fingerprint was never queued"
                    assert Client(server).state()["playlist"]["picking"] is True
                    release_d.set()
                    drain_auto_add(server)
                return str(target)

            server.set_list_dialogs(None, open_dialog)
            try:
                screen(server, "reopen")
            finally:
                release_d.set()
    assert open_calls == [named, other, named]

    # Seed a different order so the migration cannot pass by reopening Practice.
    original = json.dumps(document("default", [songs["A"], songs["B"]])).encode("utf-8")
    assert not legacy.exists()
    legacy.write_bytes(original)
    with parent() as server:
        server.set_list_dialogs(None, lambda _: str(previous))
        screen(server, "migrate")
    assert previous.read_bytes() == original
    assert starts == kit.children == []
    assert monotonic() < deadline, "assembled story exceeded 60 seconds"
