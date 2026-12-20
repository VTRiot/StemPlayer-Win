"""アイコンのファイルを、元の絵から作り直す台本（M7-icon）。

元の絵（[icon] source。 1254×1254 の PNG）から、次の 2 つを作る。
- Windows 用の .ico（[icon] ico）。[icon] ico_sizes の大きさを 1 つに入れる（PNG 形式の入れ物）
- 起動画面の絵の PNG（[icon] splash_png。[icon] splash_px の正方形）

縮める道具は ffmpeg（製品がもともと使っている物。PATH から探す）。Pillow などの部品は要らず、この .venv に何も足さない。
元の絵は読むだけで、書き換えない。出力は、別の名前で書いてから名前を替える（書きかけの物を残さない）。

使い方（リポジトリのルートで）:
    .venv\\Scripts\\python.exe tools\\make_icons.py                  config の置き場へ作る
    .venv\\Scripts\\python.exe tools\\make_icons.py --out-dir DIR    DIR の下へ作る（試験・確かめ用。ico と PNG の名前は config のまま）
"""
from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from stemcore import config  # noqa: E402

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"   # 真の定数: PNG ファイルの頭の 8 バイト
ICO_HEADER = struct.Struct("<HHH")      # 真の定数: 予約 0・種類 1（アイコン）・枚数（Windows の ICO の形式）
ICO_ENTRY = struct.Struct("<BBBBHHII")  # 真の定数: 幅・高さ（256 は 0）・色数 0・予約 0・面 1・ビット数 32・中身の大きさ・中身の位置
ICO_TYPE_ICON = 1
ICO_BIT_COUNT = 32
ICO_SIZE_256_BYTE = 0                   # 真の定数: ICO の幅・高さの 1 バイトは、256 のとき 0 と書く（形式の決まり）
ICO_SIZE_MAX = 256
FFMPEG_TIMEOUT_SEC = 120                # 【仮置き】1 枚を縮める待ちの上限（実測は 1 秒未満）


def png_size(data: bytes) -> tuple[int, int]:
    """PNG の幅・高さ（IHDR の先頭）。PNG でなければ ValueError。"""
    if data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        raise ValueError("PNG ではない")
    return struct.unpack(">II", data[16:24])


def build_ico(pngs: dict[int, bytes]) -> bytes:
    """大きさ → PNG の中身、から ICO を組む。大きさの小さい順に並べる。"""
    sizes = sorted(pngs)
    head = ICO_HEADER.pack(0, ICO_TYPE_ICON, len(sizes))
    offset = len(head) + ICO_ENTRY.size * len(sizes)
    entries, bodies = b"", b""
    for s in sizes:
        w, h = png_size(pngs[s])
        if (w, h) != (s, s):
            raise ValueError(f"大きさ {s} の枠に {w}×{h} の絵が入っている")
        b = ICO_SIZE_256_BYTE if s >= ICO_SIZE_MAX else s
        entries += ICO_ENTRY.pack(b, b, 0, 0, 1, ICO_BIT_COUNT, len(pngs[s]), offset + len(bodies))
        bodies += pngs[s]
    return head + entries + bodies


def read_ico(data: bytes) -> list[dict]:
    """ICO の中身を読む（試験・確かめ用）。各項目: width・height・bit_count・png（中身）・png_size（中身の PNG の幅高）。"""
    reserved, kind, count = ICO_HEADER.unpack_from(data, 0)
    if reserved != 0 or kind != ICO_TYPE_ICON:
        raise ValueError("ICO ではない")
    out = []
    for i in range(count):
        w, h, _colors, _res, _planes, bits, size, off = ICO_ENTRY.unpack_from(data, ICO_HEADER.size + ICO_ENTRY.size * i)
        body = data[off:off + size]
        out.append({"width": w or ICO_SIZE_MAX, "height": h or ICO_SIZE_MAX, "bit_count": bits, "png": body, "png_size": png_size(body)})
    return out


def scale_png(ffmpeg: str, source: Path, px: int, dest: Path) -> bytes:
    """元の絵を px×px に縮めた PNG（透明度つき）を、dest へ書いて、その中身を返す。"""
    cmd = [ffmpeg, "-v", "error", "-y", "-i", str(source), "-vf", f"scale={px}:{px}:flags=lanczos", "-frames:v", "1",
           "-pix_fmt", "rgba", str(dest)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT_SEC)
    if proc.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"ffmpeg が縮められなかった（{px}）: {proc.stderr.strip()[:300]}")
    return dest.read_bytes()


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def make(out_dir: Path | None = None) -> dict:
    """ico と起動画面の PNG を作る。返すのは、書いた先と中身の要約。"""
    cfg = config.load()
    icfg = cfg["icon"]
    source = REPO / icfg["source"]
    if not source.is_file():
        raise FileNotFoundError(f"元の絵が無い: {source}")
    ico_path = (out_dir / Path(icfg["ico"]).name) if out_dir else REPO / icfg["ico"]
    splash_path = (out_dir / Path(icfg["splash_png"]).name) if out_dir else REPO / icfg["splash_png"]
    ffmpeg = cfg["decode"]["ffmpeg"]
    with tempfile.TemporaryDirectory(prefix="stemplayer_icons_") as tmp:
        pngs = {s: scale_png(ffmpeg, source, s, Path(tmp) / f"s{s}.png") for s in icfg["ico_sizes"]}
        splash = scale_png(ffmpeg, source, icfg["splash_px"], Path(tmp) / "splash.png")
    write_atomic(ico_path, build_ico(pngs))
    write_atomic(splash_path, splash)
    return {"ico": str(ico_path), "ico_sizes": sorted(pngs), "ico_bytes": ico_path.stat().st_size,
            "splash": str(splash_path), "splash_px": icfg["splash_px"], "splash_bytes": splash_path.stat().st_size}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="元の絵から、.ico と起動画面の PNG を作る")
    parser.add_argument("--out-dir", default=None, help="この下へ作る（既定は config の置き場）")
    args = parser.parse_args(argv)
    try:
        info = make(Path(args.out_dir).absolute() if args.out_dir else None)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        print(f"作れなかった: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(info)
    return 0


if __name__ == "__main__":
    sys.exit(main())
