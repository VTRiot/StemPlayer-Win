"""Phase 040 markup and browserless UI acceptance."""
import json
import os
import tomllib
from html.parser import HTMLParser

import pytest

import node_guard
import support
from app import settings
from stemcore import config, i18n
from test_web_ui import JS_DIR, REPO, WEB, _core_cfg, node_exe  # noqa: F401
from web_render import kit, real_index  # noqa: F401


class ButtonOrder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        if tag == "button":
            self.buttons.append(dict(attrs).get("id"))


def test_g1_gear_immediately_precedes_export():
    source = ButtonOrder()
    source.feed((WEB / "index.html").read_text(encoding="utf-8"))
    export = source.buttons.index("btn-export")
    assert export > 0 and source.buttons[export - 1] == "btn-settings-main"


def test_g1_gear_icon_exists():
    assert (WEB / "icon-settings.svg").is_file()


@pytest.mark.parametrize("language", ["en", "ja"])
def test_g7_settings_dictionary_exists(language):
    with (REPO / "config" / "lang" / f"{language}.toml").open("rb") as stream:
        section = tomllib.load(stream).get("settings")
    assert section and all(isinstance(value, str) and value.strip() for value in section.values())


def test_web_settings(node_exe, real_index, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(settings, "settings_path", lambda: tmp_path / "settings.json")
    i18n.use("en")
    status, _, body = real_index()
    assert status == 200
    served = tmp_path / "index_served.html"
    served.write_text(body, encoding="utf-8")
    proc = node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_settings.cjs")],
        capture_output=True, text=True, encoding="utf-8",
        env=dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()),
                 STEMPLAYER_INDEX_HTML=str(served)),
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    print(proc.stdout)
    assert proc.returncode == 0, f"Node exit {proc.returncode}\n{proc.stderr}"
