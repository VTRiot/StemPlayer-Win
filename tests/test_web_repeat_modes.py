"""Acceptance tests for the four repeat modes and the saved preferences."""
import json

import pytest

from app import memory
from test_web_memory import node_exe, run_memory_suite


def run_repeat_suite(node_exe, env=None):
    result = run_memory_suite(node_exe, extra_env=env, script="test_core_repeat_modes.cjs")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ℹ pass 0" not in result.stdout
    assert "ℹ skipped 0" in result.stdout


def test_web_repeat_modes(node_exe):
    run_repeat_suite(node_exe)


@pytest.mark.parametrize(("mode", "legacy"), [
    ("off", True), ("all", True), ("one", False), ("shuffle", True),
])
def test_clean_prefs_keeps_both_repeat_fields(mode, legacy):
    prefs = {"master": 1.5, "repeat": legacy, "repeat_mode": mode}
    assert memory.clean_prefs(prefs) == prefs


@pytest.mark.parametrize("bad", ["other", "ONE", 1, True, False, None, ["one"]])
def test_clean_prefs_drops_only_bad_repeat_mode(bad):
    assert memory.clean_prefs(
        {"master": 1.5, "repeat": True, "repeat_mode": bad},
    ) == {"master": 1.5, "repeat": True}


@pytest.mark.parametrize(("master", "repeat", "expected"), [
    (0, False, {"master": 0.0, "repeat": False}),
    (2, True, {"master": 2.0, "repeat": True}),
    (True, 1, {}),
    ("1", "true", {}),
    (-0.1, None, {}),
    (2.1, [], {}),
    (float("nan"), True, {"repeat": True}),
    (float("inf"), False, {"repeat": False}),
])
def test_clean_prefs_preserves_legacy_validation(master, repeat, expected):
    assert memory.clean_prefs(
        {"master": master, "repeat": repeat, "repeat_mode": "all"},
    ) == {**expected, "repeat_mode": "all"}


def test_repeat_preferences_parity(node_exe):
    table = [
        ({"repeat_mode": "off", "repeat": True}, "off"),
        ({"repeat_mode": "all", "repeat": True}, "all"),
        ({"repeat_mode": "one", "repeat": False}, "one"),
        ({"repeat_mode": "shuffle"}, "shuffle"),
        ({"repeat": True}, "one"),
        ({"repeat": False}, "off"),
        ({}, "off"),
        ({"repeat_mode": "other", "repeat": True}, "one"),
        ({"repeat_mode": 1, "repeat": False}, "off"),
        ({"repeat_mode": None, "repeat": True}, "one"),
    ]
    rows = []
    for prefs, mode in table:
        raw = {"master": 1.5, **prefs}
        rows.append({"raw": raw, "cleaned": memory.clean_prefs(raw), "mode": mode})
    run_repeat_suite(node_exe, {"STEMPLAYER_REPEAT_PARITY": json.dumps(rows)})
