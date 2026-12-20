"""書き出しの入口の全部が、動く前に機能の口を通る事（受け入れ条件 7。P2-2 B2b）。

口に聞く場所は 1 か所（`ExportManager.pick`・`start` の先頭）。配信口は、経路 → `ExportManager` の呼び出しだけを行い、口には聞かない。
行番号は試験に書かない（コードが動くたびに古くなる）。入口の表（ファイル:行）は報告に書く。
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

from app import exporter, server
from app.exporter import ExportManager
from app.server import (EXPORT_POST_ROUTES, ROUTE_EXPORT_CANCEL, ROUTE_EXPORT_PICK, ROUTE_EXPORT_REVEAL, ROUTE_EXPORT_START,
                        AppServer)
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config

ROOT = config.REPO_ROOT
SKIP_DIRS = {"tests", ".venv", "build", "dist", "_work", "design", "__pycache__", ".git", "node_modules"}


def _product_py() -> list[Path]:
    """製品の .py（試験・環境・作業用の置き場を除く）。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]   # .venv などへは入らない（入ると遅い）
        out.extend(Path(dirpath) / f for f in filenames if f.endswith(".py"))
    return out


def _calls(names: set[str]) -> set[tuple[str, str, str]]:
    """製品の全 .py で、名前（属性の名前も）が `names` に当たる呼び出しの (ファイル, 囲む関数, 名前)。"""
    found: set[tuple[str, str, str]] = set()
    for path in _product_py():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def visit(node: ast.AST, scope: str) -> None:
            for child in ast.iter_child_nodes(node):
                inner = scope
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    inner = f"{scope}.{child.name}" if scope else child.name
                if isinstance(child, ast.Call):
                    f = child.func
                    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
                    if name in names:
                        found.add((path.relative_to(ROOT).as_posix(), scope, name))
                visit(child, inner)

        visit(tree, "")
    return found


def test_export_entries_all_ask_the_gate():
    """(1) 口に聞く呼び出し（`.ask(`）は、製品の中で `ExportManager.pick`・`start`・`reveal`（フォルダを開く）の 3 か所だけ（配信口にも画面の側にも無い）。"""
    outside_gate = {c for c in _calls({"ask"}) if c[0] != "app/features.py"}   # 口の自分の中（`snapshot` が自分の `ask` を引く）は、聞く側ではない
    assert outside_gate == {("app/exporter.py", "ExportManager.pick", "ask"), ("app/exporter.py", "ExportManager.start", "ask"),
                            ("app/exporter.py", "ExportManager.reveal", "ask")}
    assert {c[1] for c in _calls({"ask"}) if c[0] == "app/features.py"} == {"FeatureGate.snapshot"}


def test_export_core_is_called_only_by_the_manager_worker():
    """(2) 書き出しの芯 `export_mix` を直に呼ぶ所は製品に無い（管理の既定の引数の参照だけ）。管理が持つ `_run_fn` を呼ぶのは係（`_worker`）だけ。"""
    assert _calls({"export_mix"}) == set()
    assert _calls({"_run_fn"}) == {("app/exporter.py", "ExportManager._worker", "_run_fn")}
    # `start` だけが係を起こす（口を通らずに係を起こす入口が無い）
    assert {c for c in _calls({"Thread"}) if c[0] == "app/exporter.py"} == {("app/exporter.py", "ExportManager.start", "Thread")}


def test_export_manager_public_entries_are_the_known_ones():
    """(3) `ExportManager` の公開の入口は、既知の 8 つだけ。新しい公開の入口が足されたら、この表と口の通し方を見直す（足した者が気付く）。
    口を通る: pick・start・reveal。口を通らない（止める・捨てる・見せる・窓を渡す）: cancel・release・stop・snapshot・set_saver。"""
    public = {n for n, v in vars(ExportManager).items() if callable(v) and not n.startswith("_")}
    assert public == {"pick", "start", "reveal", "cancel", "release", "stop", "snapshot", "set_saver"}


class _StubExport:
    """どの入口が呼ばれたかを記録する管理の模型。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    def pick(self, *a):  # noqa: ANN002, ANN201
        self.calls.append(("pick", a))
        return True, None

    def start(self, *a):  # noqa: ANN002, ANN201
        self.calls.append(("start", a))
        return True, None

    def cancel(self):  # noqa: ANN201
        self.calls.append(("cancel", ()))
        return True

    def reveal(self, *a):  # noqa: ANN002, ANN201
        self.calls.append(("reveal", a))
        return True, None


def test_each_export_route_goes_to_exactly_one_manager_entry(kit):  # noqa: F811
    """(4) 書き出しの経路 4 本の行き先: export_pick → pick・export_start → start・export_cancel → cancel・export_reveal → reveal（1 回ずつ）。
    配信口は口に聞かない。フォルダを開くには、画面の中身のうち番号（job）だけを渡す（パスは渡さない）。"""
    stub = _StubExport()
    srv = AppServer(kit.manager(), export=stub)  # 口は既定。配信口が口に聞かない事は (1) の検索が見る
    body = {"job": 7, "format": "wav", "mix": {"x": 1}, "path": "C:/somewhere/else.txt"}
    want = {ROUTE_EXPORT_PICK: "pick", ROUTE_EXPORT_START: "start", ROUTE_EXPORT_CANCEL: "cancel", ROUTE_EXPORT_REVEAL: "reveal"}
    assert set(want) == set(EXPORT_POST_ROUTES)
    for route, entry in want.items():
        stub.calls.clear()
        assert srv._export_post(route, body)[0] is True
        assert [c[0] for c in stub.calls] == [entry], (route, stub.calls)
    stub.calls.clear()
    srv._export_post(ROUTE_EXPORT_START, body)
    assert stub.calls == [("start", (7, "wav", {"x": 1}))]
    stub.calls.clear()
    srv._export_post(ROUTE_EXPORT_REVEAL, body)
    assert stub.calls == [("reveal", (7,))]   # 渡すのは番号だけ。中身の "path" は読まない


def test_screen_core_posts_only_to_the_known_export_routes():
    """(5) 画面の芯（ui_core.js）が書き出しのために叩く経路は、配信口の `EXPORT_POST_ROUTES` と同じ集合。"""
    js = (ROOT / config.load()["server"]["web_dir"] / "ui_core.js").read_text(encoding="utf-8")
    assert set(re.findall(r"'api/(export_[a-z_]+)'", js)) == set(EXPORT_POST_ROUTES)


def test_server_module_does_not_reach_the_core_or_the_gate_directly():
    """(6) 配信口は、書き出しの芯（stemcore.mixdown）も、口の `ask` も直には使わない（管理を通す）。"""
    tree = ast.parse(Path(server.__file__).read_text(encoding="utf-8"))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert "stemcore.mixdown" not in imported and not any(m.endswith("mixdown") for m in imported)
    assert exporter.ExportManager.__module__ == "app.exporter"
