"""Phase 041 first-open and section export acceptance tests against the real web UI, without a browser."""
from __future__ import annotations

import json
import os

import node_guard
import support
from test_web_ui import JS_DIR, REPO, _core_cfg, node_exe  # noqa: F401
from web_render import kit, real_index  # noqa: F401


def test_web_first_open(node_exe, real_index, tmp_path):
    status, _headers, body = real_index()
    assert status == 200
    served = tmp_path / "index_served.html"
    served.write_text(body, encoding="utf-8")
    proc = node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_first_open.cjs")],
        capture_output=True, text=True, encoding="utf-8",
        env=dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()),
                 STEMPLAYER_INDEX_HTML=str(served)),
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    print(proc.stdout)
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
