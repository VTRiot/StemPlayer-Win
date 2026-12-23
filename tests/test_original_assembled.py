"""Original playback through the real parent, HTTP server, core and loader."""
import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import node_guard
from app.memory import MemoryStore
from app.server import AppServer
from jobs_support import kit  # noqa: F401
from stemcore import config, i18n
from test_memory_assembled import self_node
from test_server import Client

REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "tests/web_js/run_original_assembled.cjs"
LOADER = REPO / "app/web/loader.js"


class StoryFailure(AssertionError):
    def __init__(self, details):
        super().__init__(json.dumps(details, ensure_ascii=False))
        self.details = details


def run_story(tmp_path, kit, loader=LOADER):
    cfg = config.load()
    if not shutil.which(cfg["decode"]["ffmpeg"]):
        pytest.skip("Configured ffmpeg is unavailable")
    node = self_node()
    limits = cfg["tests"]
    wait = limits["check_state_wait_sec"]
    poll = cfg["web"]["poll_interval_sec"]
    timeout = limits["web_node_timeout_sec"]
    rate = cfg["audio"]["sample_rate"]
    frames = rate * 2
    index = np.arange(frames)
    # Exact PCM16 fractions with distinct, changing left and right samples.
    samples = np.column_stack((index % 64 - 32, 90 - index % 128)).astype(np.int16) * 128
    song = tmp_path / "song.wav"
    sf.write(song, samples, rate, subtype="PCM_16")
    fingerprint = hashlib.sha256(song.read_bytes()).hexdigest()
    expected = samples.astype(np.float32) / 32768

    manager = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(),
                          validate=None, cache_root=tmp_path / "library")
    memory_path = tmp_path / "memory.json"
    store = MemoryStore(memory_path, cfg["app"]["memory_max_songs"], manager.log)
    server = AppServer(manager, picker=lambda: None, export_dir=lambda: None, memory=store)
    selection = manager.select(song)
    assert selection["accepted"], selection
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
    sc = tmp_path / "scenario.json"
    outcome = {}

    def run_node():
        try:
            outcome["process"] = node_guard.run_node(
                [node, str(RUNNER), str(sc)], cwd=str(tmp_path), timeout=timeout,
                env=dict(os.environ, STEMPLAYER_CATALOG_JSON=str(catalog),
                         STEMPLAYER_LOADER_PATH=str(loader)),
                capture_output=True, text=True, encoding="utf-8")
        except Exception as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run_node, daemon=True)

    def checkpoint(name):
        snapshot = tmp_path / f"snap_{name}"
        failure = tmp_path / "failure"
        deadline = time.monotonic() + wait
        while not snapshot.exists():
            if failure.exists():
                raise StoryFailure(json.loads(failure.read_text(encoding="utf-8")))
            assert worker.is_alive(), (name, outcome)
            assert time.monotonic() < deadline, (name, "checkpoint deadline exceeded")
            time.sleep(poll)
        while True:
            try:
                return json.loads(snapshot.read_text(encoding="utf-8"))
            except PermissionError:  # 名前が付いた直後は、ほかのソフト（検査など）が掴んでいて読めない事がある
                assert time.monotonic() < deadline, (name, "snapshot stayed unreadable")
                time.sleep(poll)

    def proceed(name):
        (tmp_path / f"go_{name}").touch()

    def memory():
        return json.loads(memory_path.read_text(encoding="utf-8"))

    server.start()
    try:
        client = Client(server)
        selected = client.state()
        assert selected["state"] == "S" and selected["source_kind"] is None, selected
        sc.write_text(json.dumps(dict(base=server.base_url, out=str(tmp_path),
                                      waitSec=wait, pollMs=poll * 1000)), encoding="utf-8")
        worker.start()
        loaded = checkpoint("loaded")
        playing = client.state()
        result = Path(manager.current.out_dir)
        meta = json.loads((result / "meta.json").read_text(encoding="utf-8"))
        assert loaded["frames"] == meta["samples"] == frames
        np.testing.assert_array_equal(loaded["left"], expected[:, 0])
        np.testing.assert_array_equal(loaded["right"], expected[:, 1])
        proceed("loaded")

        checkpoint("mix_blocked")
        assert not memory_path.exists() or fingerprint not in memory()["songs"]
        proceed("mix_blocked")

        checkpoint("controls")
        saved = memory()
        assert saved["prefs"] == {"master": 1.5, "repeat": True, "repeat_mode": "one"}
        assert saved["songs"] == {}
        proceed("controls")

        checkpoint("reselected")
        reselected = client.state()
        assert reselected["state"] == "S" and reselected["source_kind"] is None, reselected
        assert reselected["name"] == selected["name"] and manager.selected_path == song
        assert reselected["select_id"] > playing["select_id"], (playing, reselected)
        assert not result.exists()
        assert song.is_file() and hashlib.sha256(song.read_bytes()).hexdigest() == fingerprint
        assert kit.children == []
        proceed("reselected")
        worker.join(wait)
        assert not worker.is_alive()
        assert "error" not in outcome, outcome
        assert outcome["process"].returncode == 0, outcome
    finally:
        try:
            if worker.is_alive():
                (tmp_path / "abort").touch()
                worker.join(timeout + limits["node_guard_stop_wait_sec"])
                assert not worker.is_alive()
        finally:
            server.stop()


def test_original_assembled(tmp_path, kit):  # noqa: F811
    run_story(tmp_path, kit)


def test_loader_wrong_original_name_breaks_story(tmp_path, kit):  # noqa: F811
    original = LOADER.read_bytes()
    old = b"const ORIGINAL_NAME = 'original.wav';"
    assert original.count(old) == 1
    mutant = tmp_path / "loader.js"
    mutant.write_bytes(original.replace(old, b"const ORIGINAL_NAME = 'wrong_original.wav';"))
    with pytest.raises(StoryFailure) as caught:
        run_story(tmp_path, kit, mutant)
    failure = caught.value.details
    assert failure["step"] == "loaded", failure
    report = failure["report"]
    assert report["body"]["ok"] is False and report["status"] == 200, failure
    prefix = f"stems/{report['body']['job']}/"
    assets = [(r["route"], r["status"]) for r in failure["requests"] if r["route"].startswith(prefix)]
    assert assets == [(prefix + "meta.json", 200), (prefix + "wrong_original.wav", 404)], failure
    assert LOADER.read_bytes() == original
