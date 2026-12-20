"""stemcore は app も Windows だけの部品も読み込まない（Phase 2 で分離を別の機械へ移せるように）。"""
import ast
import subprocess
import sys

from stemcore import config

PKG = config.REPO_ROOT / "stemcore"
FORBIDDEN_TOP = {"app", "winreg", "msvcrt", "_winapi", "winsound", "win32api", "win32con", "win32job",
                 "win32process", "win32file", "pywintypes", "pythoncom", "comtypes", "wmi", "webview", "winshell"}


# 実行時の確かめでは、標準の部品（subprocess が msvcrt・_winapi を読む）は数えない
RUNTIME_FORBIDDEN_TOP = FORBIDDEN_TOP - {"msvcrt", "_winapi", "winreg", "winsound"}


def _imported_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module
            elif node.level > 0 and node.module is None:
                for a in node.names:
                    yield "." + a.name  # 同じ部品の中


def test_stemcore_does_not_import_app():
    files = sorted(PKG.glob("*.py"))
    assert files, "stemcore に .py が無い"
    bad = []
    for f in files:
        for name in _imported_names(ast.parse(f.read_text(encoding="utf-8"), filename=str(f))):
            if name.split(".")[0] in FORBIDDEN_TOP:
                bad.append(f"{f.name}: {name}")
        text = f.read_text(encoding="utf-8")
        assert "windll" not in text, f"{f.name} が windll を使っている"
    assert bad == []


def test_stemcore_import_pulls_no_app_at_runtime():
    """実際に import して、app や Windows だけの部品が sys.modules に入らないことを見る。"""
    mods = [f.stem for f in PKG.glob("*.py") if f.stem != "__init__" and f.stem != "__main__"]
    code = (
        "import sys, importlib\n"
        f"for m in {mods!r}: importlib.import_module('stemcore.' + m)\n"
        f"bad = sorted(m for m in sys.modules if m.split('.')[0] in {sorted(RUNTIME_FORBIDDEN_TOP)!r})\n"
        "print('BAD', bad)\n"
        "sys.exit(1 if bad else 0)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=config.REPO_ROOT, capture_output=True, text=True,
                       timeout=config.load()["tests"]["cli_wait_sec"])
    assert r.returncode == 0, r.stdout + r.stderr
