"""配信口が出す index.html を取る道具（M7-dict 段 2a）。
画面の文字は、配信口が辞書から入れて出す（app/server.py の render_index）ので、「画面に見える字」を見る試験は、
app/web/index.html を直に読まず、本物の配信口（127.0.0.1）から取った本文を見る。窓もブラウザも出さない。
"""
from __future__ import annotations

import pytest

from app.jobs import STATE_A
from app.server import AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config
from test_jobs_select_load import _in_state
from test_server import Client

REPO = config.REPO_ROOT
WEB = REPO / "app" / "web"
SOURCE = WEB / "index.html"


def source_html() -> str:
    """元の index.html（印のまま。字は入っていない）。"""
    return SOURCE.read_text(encoding="utf-8")


@pytest.fixture
def real_index(kit):  # noqa: F811
    """本物の app/web を配信口で出し、入口の index.html の返事 (状態コード, ヘッダー, 本文) を返す関数。
    引数 web_dir を渡すと、その置き場を出す。呼ぶたびに配信口を新しく起こす（辞書の言語を替えた後も取れる）。試験の後に全部止める。"""
    made: list[AppServer] = []

    def get(web_dir=None):  # noqa: ANN001, ANN202
        m, _ = _in_state(kit, STATE_A)
        srv = AppServer(m, web_dir=web_dir or WEB)
        srv.start()
        made.append(srv)
        st, headers, data = Client(srv).get("app/index.html")
        return st, headers, data.decode("utf-8")

    yield get
    for s in made:
        s.stop()
