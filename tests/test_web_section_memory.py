"""F7の画面側。Node 上で本物の ui_core.js と mixer.js を組む。"""
import json
import os

import node_guard
import support
from stemcore import i18n
from test_web_ui import JS_DIR, REPO, _core_cfg, node_exe  # noqa: F401


def test_web_section_memory(node_exe, tmp_path):
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
    result = node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_core_section_memory.cjs")],
        capture_output=True, text=True, encoding="utf-8",
        env=dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()),
                 STEMPLAYER_CATALOG_JSON=str(catalog)),
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    print(result.stdout)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
