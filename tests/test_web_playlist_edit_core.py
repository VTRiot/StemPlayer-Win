"""Run the windowless playlist edit acceptance tests."""
import re

import pytest

from test_web_memory import node_exe, run_memory_suite


@pytest.mark.parametrize("script", ["test_core_playlist_edit.cjs"], ids=["D2-D6"])
def test_web_playlist_edit_core(node_exe, script):
    result = run_memory_suite(node_exe, script=script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"ℹ pass [1-9][0-9]*", result.stdout)
    assert "ℹ skipped 0" in result.stdout
