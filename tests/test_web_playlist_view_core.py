"""Run the windowless playlist core acceptance tests."""
import re

from test_web_memory import node_exe, run_memory_suite


def test_web_playlist_view_core(node_exe):
    result = run_memory_suite(node_exe, script="test_core_playlist_view.cjs")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"ℹ pass [1-9][0-9]*", result.stdout)
    assert "ℹ skipped 0" in result.stdout
