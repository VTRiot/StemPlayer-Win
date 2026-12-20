"""アイコン付きの起動のショートカット（StemPlayer.lnk）を作る台本（M7-icon）。

作る .lnk の中身:
- 起こす物: この .venv の pythonw.exe（黒い窓を出さない）で tools/launch_stemplayer.py
- 作業フォルダ: リポジトリのルート
- アイコン: [icon] ico（app/assets/StemPlayer.ico）

.lnk はこの機械の絶対パスを持つので、リポジトリに入れない（.gitignore に入っている）。作るのは、窓を出さない Windows の部品
（PowerShell 経由の WScript.Shell）だけ。レジストリ・スタートメニュー・デスクトップへは、置き先に指定しない限り書かない。

使い方（リポジトリのルートで）:
    .venv\\Scripts\\python.exe tools\\make_shortcut.py                  リポジトリのルートへ作る（既定）
    .venv\\Scripts\\python.exe tools\\make_shortcut.py --dir C:\\some\\dir  そのフォルダへ作る
    .venv\\Scripts\\python.exe tools\\make_shortcut.py --read X.lnk       中身を読んで JSON で出す（確かめ用。何も作らない）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from stemcore import config  # noqa: E402

CREATE_NO_WINDOW = 0x08000000   # 真の定数: 子の PowerShell の黒い窓を出さない（Windows の定め）
POWERSHELL_TIMEOUT_SEC = 60     # 【仮置き】PowerShell を待つ上限（実測は 1 秒前後）
ENV_PREFIX = "STEMPLAYER_LNK_"  # 値を環境変数で渡す（引用符・空白の混ざりを避ける）

SCRIPT_MAKE = """
$ErrorActionPreference = 'Stop'
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($env:STEMPLAYER_LNK_PATH)
$lnk.TargetPath = $env:STEMPLAYER_LNK_TARGET
$lnk.Arguments = $env:STEMPLAYER_LNK_ARGS
$lnk.WorkingDirectory = $env:STEMPLAYER_LNK_CWD
$lnk.IconLocation = $env:STEMPLAYER_LNK_ICON
$lnk.Description = $env:STEMPLAYER_LNK_DESC
$lnk.WindowStyle = 1
$lnk.Save()
"""

SCRIPT_READ = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($env:STEMPLAYER_LNK_PATH)
@{ TargetPath = $lnk.TargetPath; Arguments = $lnk.Arguments; WorkingDirectory = $lnk.WorkingDirectory;
   IconLocation = $lnk.IconLocation; Description = $lnk.Description } | ConvertTo-Json -Compress
"""


def _powershell(script: str, values: dict[str, str]) -> str:
    env = dict(os.environ)
    env.update({ENV_PREFIX + k: v for k, v in values.items()})
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=POWERSHELL_TIMEOUT_SEC,
                          creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"PowerShell が失敗した（終了コード {proc.returncode}）: {proc.stderr.strip()[:400]}")
    return proc.stdout


def expected_fields() -> dict[str, str]:
    """作る .lnk が持つはずの値（作る側と、試験の読み戻しが同じ物を見る）。"""
    cfg = config.load()
    return {
        "TargetPath": str(REPO / ".venv" / "Scripts" / "pythonw.exe"),
        "Arguments": f'"{REPO / cfg["icon"]["launcher"]}"',
        "WorkingDirectory": str(REPO),
        "IconLocation": f'{REPO / cfg["icon"]["ico"]},0',
        "Description": cfg["window"]["title"],
    }


def make(dest_dir: Path | None = None) -> Path:
    """ショートカットを dest_dir（既定はリポジトリのルート）へ作り、その .lnk のパスを返す。"""
    cfg = config.load()
    fields = expected_fields()
    for what in (fields["TargetPath"], str(REPO / cfg["icon"]["launcher"]), str(REPO / cfg["icon"]["ico"])):
        if not Path(what).is_file():
            raise FileNotFoundError(f"ショートカットが指す物が無い: {what}")
    folder = Path(dest_dir) if dest_dir else REPO
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / cfg["icon"]["shortcut_name"]
    _powershell(SCRIPT_MAKE, {"PATH": str(path), "TARGET": fields["TargetPath"], "ARGS": fields["Arguments"],
                              "CWD": fields["WorkingDirectory"], "ICON": fields["IconLocation"], "DESC": fields["Description"]})
    if not path.is_file():
        raise RuntimeError(f".lnk ができていない: {path}")
    return path


def read(path: Path) -> dict[str, str]:
    """.lnk の中身（TargetPath・Arguments・WorkingDirectory・IconLocation・Description）を読む。窓は出ない。"""
    return json.loads(_powershell(SCRIPT_READ, {"PATH": str(path)}))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="アイコン付きの起動のショートカットを作る")
    parser.add_argument("--dir", default=None, help="置き先のフォルダ（既定はリポジトリのルート）")
    parser.add_argument("--read", default=None, metavar="LNK", help="この .lnk の中身を読んで出す（何も作らない）")
    args = parser.parse_args(argv)
    try:
        if args.read:
            print(json.dumps(read(Path(args.read).absolute()), ensure_ascii=False))
        else:
            path = make(Path(args.dir).absolute() if args.dir else None)
            print(json.dumps({"lnk": str(path), **read(path)}, ensure_ascii=False))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        print(f"作れなかった: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
