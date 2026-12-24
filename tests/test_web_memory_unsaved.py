"""041 r3 の保存・開き直しを窓なしの Node で検証する。"""

from test_web_memory import node_exe, run_memory_suite  # noqa: F401


def test_web_memory_unsaved(node_exe):
    result = run_memory_suite(node_exe, script="test_core_memory_unsaved.cjs")
    print(result.stdout)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
