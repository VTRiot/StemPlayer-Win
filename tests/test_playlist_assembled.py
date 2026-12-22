"""Playlist and repeat through the real parent, HTTP server, loader and UI."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import node_guard
from app.library import Library
from app.memory import MemoryStore
from app.play_order import PlayOrder
from app.playlist import PlaylistStore
from app.server import AppServer
from jobs_support import kit  # noqa: F401
from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_memory_assembled import NODE_DEADLINE_SEC, WAIT_LIMIT_SEC, WAIT_POLL_SEC, self_node
from test_server import Client

REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "tests/web_js/run_playlist_assembled.cjs"
CORE = REPO / "app/web/ui_core.js"


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PlaylistStory:
    def __init__(self, root, kit):
        self.root = root
        self.kit = kit
        self.cfg = config.load()
        if not shutil.which(self.cfg["decode"]["ffmpeg"]):
            pytest.skip("Configured ffmpeg is unavailable")
        self.node = self_node()
        self.cache = root / "cache"
        self.memory = root / self.cfg["app"]["memory_file"]
        self.picks = []
        self.spawns = []
        self.songs = {name: root / f"{name}.wav" for name in "ABC"}
        rate = self.cfg["audio"]["sample_rate"]
        for index, path in enumerate(self.songs.values(), 1):
            sf.write(path, np.full((rate, 2), index / 16), rate, subtype="PCM_16")
        self.keys = {name: fingerprint(path) for name, path in self.songs.items()}
        self.unsupported = root / "unsupported.txt"
        self.unsupported.write_text("not audio", encoding="utf-8")

        cached = self.cache / self.keys["A"]
        cached.mkdir(parents=True)
        for stem in STEM_NAMES:
            sf.write(stem_path(cached, stem), np.full((rate, 2), 1 / 16), rate, subtype="FLOAT")
        (cached / META_NAME).write_text(json.dumps({
            "job": 7, "samples": rate,
            "source": {"path": str(self.songs["A"]), "sha256": self.keys["A"]},
        }), encoding="utf-8")

    def pick(self):
        self.picks.append(True)
        return [str(self.songs[name]) for name in "ABCA"] + [str(self.unsupported)]

    def spawn(self, *args):
        self.spawns.append(args)
        return self.kit.fake_spawn()(*args)

    @contextmanager
    def parent(self):
        manager = self.kit.manager(
            spawn=self.spawn, job_factory=self.kit.fake_job_factory(), validate=None,
            cache_root=self.cache,
        )
        playlist = PlaylistStore.from_config(root=self.root, log=manager.log)
        server = AppServer(
            manager, export_dir=lambda: None,
            library=Library(self.cache, log=manager.log.write),
            memory=MemoryStore.from_config(cfg=self.cfg, root=self.root, log=manager.log),
            playlist=playlist, play_order=PlayOrder(history_max=playlist.max_items),
        )
        server.set_multi_picker(self.pick)
        server.start()
        try:
            yield server
        finally:
            try:
                server.stop()
            finally:
                manager.shutdown(exit_fn=lambda: None)

    def screen(self, server, core, phase, **scenario):
        directory = self.root / phase
        directory.mkdir()
        status, _, html = Client(server).get("app/index.html")
        assert status == 200
        index = directory / "index.html"
        index.write_bytes(html)
        script_input = directory / "scenario.json"
        script_input.write_text(json.dumps(dict(
            base=server.base_url, phase=phase, keys=self.keys, memory=str(self.memory),
            waitMs=WAIT_LIMIT_SEC * 1000, pollMs=WAIT_POLL_SEC * 1000, **scenario,
        )), encoding="utf-8")
        return node_guard.run_node(
            [self.node, str(RUNNER), str(script_input)],
            cwd=str(directory), timeout=NODE_DEADLINE_SEC,
            env=dict(os.environ, STEMPLAYER_INDEX_HTML=str(index), STEMPLAYER_CORE_PATH=str(core)),
            capture_output=True, text=True, encoding="utf-8",
        )


def test_playlist_assembled(tmp_path, kit):  # noqa: F811
    story = PlaylistStory(tmp_path, kit)
    with story.parent() as server:
        first = story.screen(server, CORE, "edit")
        assert first.returncode == 0, first.stderr
        result = json.loads(first.stdout)
        assert story.songs[result["removed"]].is_file()
    with story.parent() as server:
        second = story.screen(server, CORE, "restart", expectedRows=result["rows"])
        assert second.returncode == 0, second.stderr
        assert server.manager.current is None
    assert story.picks == [True]
    assert story.spawns == kit.children == []
    assert {name: fingerprint(path) for name, path in story.songs.items()} == story.keys


def test_playlist_go_off_mutation_breaks_wrap(tmp_path, kit):  # noqa: F811
    original = CORE.read_bytes()
    old = b"'api/playlist_go', { job, dir, from, mode: repeatMode }"
    assert original.count(old) == 1
    mutant = tmp_path / "ui_core.js"
    mutant.write_bytes(original.replace(old, b"'api/playlist_go', { job, dir, from, mode: 'off' }"))
    story = PlaylistStory(tmp_path, kit)
    with story.parent() as server:
        result = story.screen(server, mutant, "edit")
    assert result.returncode == 1, result
    failure = json.loads(result.stderr)
    assert failure["step"] == 6, failure
    assert failure["actual"] == "stop" and failure["expected"] == "open", failure
    assert failure["advance"]["body"]["mode"] == "off", failure
    assert failure["advance"]["reply"]["reason"] == "end", failure
    assert CORE.read_bytes() == original
