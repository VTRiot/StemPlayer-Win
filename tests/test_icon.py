"""M7-icon: アイコンと起動画面の窓なしの試験。窓もブラウザも出さない（見えない Win32 の窓を 1 つ作る試験はある。画面には出ない）。

守っていること:
1. .ico が 7 つの大きさを持ち、元の絵から台本で作り直せる。元の絵は変わっていない（sha256）
2. 窓を作る所（製品・自己試験）でアイコンを付ける処理が呼ばれる。ファイルが無い・付けるのに失敗しても窓は開き、
   記録へ 1 行書く（試験は、付ける係の終わりを待ってから記録を見る。製品は待たないので、親が先に終わると残らない事がある。app/main.py の頭の説明）
3. タスクバーの名前（AppUserModelID）は、窓を作る前に決める
4. 起動画面（index.html）は最初から見え、絵と英語の 1 行がある（画面が替わると隠れる試験は tests/web_js/test_ui.cjs の U12）
5. ショートカットを作る台本が、置き先・起こす命令・アイコン・作業フォルダを正しく持つ .lnk を作る（一時フォルダへ作って読み戻す）
"""
from __future__ import annotations

import copy
import ctypes
import hashlib
import re
import struct
import sys
import threading
import time
import types
import zlib
from ctypes import wintypes
from pathlib import Path

import pytest

from app import main
from app.jobs import JobManager
from app.server import AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config, i18n
from test_main import FakeWv, RecServer
from test_selftest import FakeWv as SelfTestFakeWv
from test_selftest import Http, good_items, make_stems
from web_render import real_index  # noqa: F401  (起動画面の字は、配信口が出す index.html で見る)

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import launch_stemplayer  # noqa: E402
import make_icons  # noqa: E402
import make_shortcut  # noqa: E402

ICFG = config.load()["icon"]
WEB = REPO / "app" / "web"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows の部品の試験")


# ---------------------------------------------------------------------- 1: .ico と元の絵
def test_icon_source_png_is_unchanged():
    src = REPO / ICFG["source"]
    assert hashlib.sha256(src.read_bytes()).hexdigest() == ICFG["source_sha256"]
    assert make_icons.png_size(src.read_bytes()) == (1254, 1254)


def test_icon_ico_has_the_seven_sizes_as_png_entries():
    data = (REPO / ICFG["ico"]).read_bytes()
    entries = make_icons.read_ico(data)
    assert ICFG["ico_sizes"] == [16, 24, 32, 48, 64, 128, 256]
    assert [(e["width"], e["height"]) for e in entries] == [(s, s) for s in ICFG["ico_sizes"]]
    for e in entries:
        assert e["bit_count"] == 32
        assert e["png_size"] == (e["width"], e["height"]), e["width"]   # 入れ物の宣言と中の絵の大きさが同じ


def test_icon_ico_is_rebuilt_from_the_source_by_the_script(tmp_path):
    before = hashlib.sha256((REPO / ICFG["source"]).read_bytes()).hexdigest()
    info = make_icons.make(tmp_path)
    assert Path(info["ico"]).parent == tmp_path and Path(info["splash"]).parent == tmp_path
    rebuilt = make_icons.read_ico(Path(info["ico"]).read_bytes())
    shipped = make_icons.read_ico((REPO / ICFG["ico"]).read_bytes())
    assert [(e["width"], e["png_size"]) for e in rebuilt] == [(e["width"], e["png_size"]) for e in shipped]
    assert make_icons.png_size(Path(info["splash"]).read_bytes()) == (ICFG["splash_px"], ICFG["splash_px"])
    assert hashlib.sha256((REPO / ICFG["source"]).read_bytes()).hexdigest() == before == ICFG["source_sha256"]  # 元の絵に触っていない


def test_icon_build_ico_rejects_wrong_size_and_non_png():
    with pytest.raises(ValueError):
        make_icons.build_ico({16: b"not a png at all, not a png at all"})
    good = (REPO / ICFG["splash_png"]).read_bytes()   # 256×256
    with pytest.raises(ValueError):
        make_icons.build_ico({16: good})              # 枠は 16 なのに、絵は 256


@windows_only
def test_icon_windows_can_load_every_size_from_the_ico():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    for s in ICFG["ico_sizes"]:
        h = user32.LoadImageW(None, str(REPO / ICFG["ico"]), main.IMAGE_ICON, s, s, main.LR_LOADFROMFILE)
        assert h, f"Windows が {s} を読めない（エラー {ctypes.get_last_error()}）"
        user32.DestroyIcon.argtypes = [wintypes.HANDLE]
        user32.DestroyIcon(h)


def _assert_png_container(data: bytes, width: int, height: int) -> None:
    """PNG の入れ物の検査（絵として正しい事の検査ではない）。見る物: 頭の印・各塊の長さと CRC・先頭が IHDR・IDAT がある・IEND で終わる・
    IHDR の 大きさ・ビットの深さ・色の形・インターレース（RGBA 8 ビット・インターレースなし。ffmpeg が書く形）・IDAT を解いた大きさ。
    見ていない物（承知して残した）: IHDR の圧縮方式とフィルター方式の値・行ごとのフィルターの印・塊の重なりや順番の全部・絵として解けるか。
    PNG の検査器を試験の中に作り込まない。
    ほかの守り（どちらも、各枠が絵として解ける証明ではない）: 元の絵から台本で作り直した物とのバイトの比べ（下の r7 の試験。作る側と同梱が
    同じ壊れ方をしていれば通る）と、Windows が 7 つの大きさを頼んで読める事（Windows がどの枠を使ったかは見ていない）。"""
    assert data[:8] == make_icons.PNG_SIGNATURE, "PNG の頭の印が違う"
    pos, names, idat = 8, [], b""
    ihdr = b""
    while pos < len(data):
        assert pos + 12 <= len(data), "塊が途中で切れている"
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        name, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        assert len(body) == length, f"{name!r} の中身が途中で切れている"
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        assert zlib.crc32(name + body) & 0xFFFFFFFF == crc, f"{name!r} の CRC が合わない"
        names.append(name)
        if name == b"IHDR":
            ihdr = body
        elif name == b"IDAT":
            idat += body
        pos += 12 + length
    assert names and names[0] == b"IHDR" and names[-1] == b"IEND" and b"IDAT" in names, names
    w, h, depth, color, _comp, _filt, interlace = struct.unpack(">IIBBBBB", ihdr)
    assert (w, h) == (width, height), f"絵の大きさが {w}×{h}（期待 {width}×{height}）"
    assert (depth, color, interlace) == (8, 6, 0), "RGBA 8 ビット・インターレースなし、ではない"
    assert len(zlib.decompress(idat)) == h * (1 + w * 4), "画素の中身の大きさが合わない"


def test_icon_r7_every_ico_frame_passes_the_png_container_check_at_its_declared_size():
    entries = make_icons.read_ico((REPO / ICFG["ico"]).read_bytes())
    assert [e["width"] for e in entries] == ICFG["ico_sizes"]
    for e in entries:
        _assert_png_container(e["png"], e["width"], e["height"])      # 枠 1 つずつ、中の PNG の入れ物を確かめる（見る範囲は _assert_png_container の説明）
    _assert_png_container((REPO / ICFG["splash_png"]).read_bytes(), ICFG["splash_px"], ICFG["splash_px"])


def test_icon_r7_png_container_check_catches_broken_containers():
    good = make_icons.read_ico((REPO / ICFG["ico"]).read_bytes())[1]["png"]    # 24 の枠
    _assert_png_container(good, 24, 24)
    flipped = bytearray(good)
    flipped[len(good) // 2] ^= 0xFF                                            # 中身の 1 バイトを壊す
    for bad, why in ((bytes(flipped), "CRC"), (good[:-20], "切れ"), (b"\x00" + good[1:], "頭の印"), (good, "大きさ")):
        with pytest.raises(AssertionError):
            _assert_png_container(bad, 25 if why == "大きさ" else 24, 25 if why == "大きさ" else 24)


def test_icon_r7_script_output_is_the_same_bytes_on_every_run_on_this_machine(tmp_path):
    """比べ方（バイト）の前提: 同じ機械で 2 回作って、同じバイトになる。ならなければ、下の同梱との比べは使えない（比べ方を決め直す）。"""
    a, b = tmp_path / "a", tmp_path / "b"
    make_icons.make(a)
    make_icons.make(b)
    for name in (Path(ICFG["ico"]).name, Path(ICFG["splash_png"]).name):
        assert (a / name).read_bytes() == (b / name).read_bytes(), name


def test_icon_r7_shipped_ico_and_splash_are_what_the_script_makes_from_the_source(tmp_path):
    """同梱の .ico・起動画面の絵が、元の絵から台本で作った物と同じバイト（別の絵・別の寸法・枠の入れ替えを見つける）。
    ffmpeg の版が替わって縮め方が変わったら落ちる（そのときは、台本を流し直して同梱を作り直す）。"""
    make_icons.make(tmp_path)
    for name, shipped in ((Path(ICFG["ico"]).name, ICFG["ico"]), (Path(ICFG["splash_png"]).name, ICFG["splash_png"])):
        assert (tmp_path / name).read_bytes() == (REPO / shipped).read_bytes(), f"{shipped} が、台本で作った物と違う"


def test_icon_r8_splash_name_in_index_html_is_the_configured_one():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    sec = re.search(r'<section id="screen-connecting"([^>]*)>(.*?)</section>', html, re.S)
    assert sec, "起動画面の部分が無い"
    src = re.search(r'<img\b[^>]*\bsrc="([^"]+)"', sec.group(2))
    assert src, "起動画面の絵の指定が無い"
    assert src.group(1) == Path(ICFG["splash_png"]).name, "index.html が読む絵の名前と、[icon] splash_png の名前が違う"
    assert (WEB / src.group(1)).is_file()


def test_icon_splash_png_is_small_and_served_as_a_web_part():
    p = REPO / ICFG["splash_png"]
    assert p.parent == WEB                                  # 配信口が出すのは app/web の直下の物だけ
    assert make_icons.png_size(p.read_bytes()) == (ICFG["splash_px"], ICFG["splash_px"])
    assert p.stat().st_size < 300_000                      # 起動を重くしない（約 109 KB）
    from app.server import WEB_TYPES
    assert p.suffix in WEB_TYPES


# ---------------------------------------------------------------------- 2・3: 窓を作る所
class IconRec:
    def __init__(self, order: list, error: Exception | None = None) -> None:
        self.order, self.error, self.windows = order, error, []

    def __call__(self, window) -> None:  # noqa: ANN001
        self.order.append("icon")
        self.windows.append(window)
        if self.error:
            raise self.error


ICON_THREAD = "app-window-icon"   # main.py の、アイコンを付ける係の名前と同じ（試験は名前で係を探す。直す前の製品には係が無い）


def _tcfg() -> dict:
    return config.load()["tests"]


def _icon_threads() -> list:
    return [t for t in threading.enumerate() if t.name == ICON_THREAD]


def _join_icon_threads(sec: float) -> bool:
    """アイコンを付ける係が全部終わるのを、上限つきで待つ。終わったら True。"""
    end = time.monotonic() + sec
    for t in _icon_threads():
        t.join(max(0.0, end - time.monotonic()))
    return not _icon_threads()


def _in_thread(fn, join_sec: float):  # noqa: ANN001, ANN202
    """fn を別の係で回し、上限つきで待つ。止まったままなら係は生きて返る（呼ぶ側が解き放つ）。"""
    box: dict = {}

    def go() -> None:
        try:
            box["ret"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["err"] = e

    t = threading.Thread(target=go, daemon=True, name="icon-test-run")
    t.start()
    t.join(join_sec)
    return t, box


def _run(kit, *, icon_error=None, appid_error=None, wv=None):  # noqa: ANN001, ANN202, F811
    order: list = []
    m = kit.manager(exit_fn=lambda: order.append("exit"))
    wv = wv or FakeWv(order)
    icon = IconRec(order, icon_error)

    def appid() -> None:
        order.append("appid")
        if appid_error:
            raise appid_error

    main.run([], webview_module=wv, manager_factory=lambda **kw: m,
             server_factory=lambda mgr, picker=None: RecServer(mgr, picker=picker, order=order),
             icon_setter=icon, appid_setter=appid)
    assert _join_icon_threads(_tcfg()["icon_join_sec"]), "アイコンを付ける係が終わらない"   # 付ける処理は別の係。記録はその後に出る
    return order, m, wv, icon


def test_icon_run_sets_app_id_before_window_and_icon_on_the_window(kit):  # noqa: F811
    order, m, wv, icon = _run(kit)
    assert order.index("appid") < order.index("create_window") < order.index("webview_start") < order.index("icon")
    assert order.count("appid") == 1 and order.count("icon") == 1
    assert icon.windows == [wv.window]                      # 付ける相手は、作った窓
    assert m.log.find("window_icon_error") == [] and m.log.find("app_id_error") == []


def test_icon_failure_does_not_stop_the_window_and_leaves_one_log_line(kit):  # noqa: F811
    order, m, wv, _icon = _run(kit, icon_error=OSError("icon boom"))
    main_flow = [x for x in order if x != "icon"]           # 付ける係の記録は、順番が前後してよい
    assert "hook_done" in order and main_flow[-2:] == ["server_stop", "exit"]   # 窓は最後まで進み、後始末も走った
    errs = m.log.find("window_icon_error")
    assert len(errs) == 1 and "icon boom" in errs[0]["error"]
    assert len(m.log.find("window_open")) == 1 and m.log.find("app_error") == []


def test_icon_app_id_failure_does_not_stop_the_window(kit):  # noqa: F811
    order, m, _wv, _icon = _run(kit, appid_error=OSError("appid boom"))
    assert order.index("appid") < order.index("create_window") and "hook_done" in order
    errs = m.log.find("app_id_error")
    assert len(errs) == 1 and "appid boom" in errs[0]["error"] and m.log.find("app_error") == []


def test_icon_missing_file_is_logged_and_the_window_stays(kit):  # noqa: F811
    m = kit.manager()
    app = main.App(m, FakeWv([]))
    app.cfg = copy.deepcopy(app.cfg)   # 読み込んだ設定は共有物。写しを替える（ほかの試験へ漏らさない）
    app.cfg["icon"]["ico"] = "no/such/dir/x.ico"
    app.apply_icon(types.SimpleNamespace())
    assert _join_icon_threads(_tcfg()["icon_join_sec"])
    errs = m.log.find("window_icon_error")
    assert len(errs) == 1 and "FileNotFoundError" in errs[0]["error"]


def test_icon_selftest_window_gets_app_id_and_icon_too(kit, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.delenv(main.ENV_WEBVIEW2_ARGS, raising=False)
    stems_dir = tmp_path / "stems_in"
    stems_dir.mkdir()
    make_stems(stems_dir)
    order: list = []

    class Wv(SelfTestFakeWv):
        def create_window(self, title, url, **kw):  # noqa: ANN001, ANN003, ANN201
            order.append("create_window")
            return super().create_window(title, url, **kw)

    wv = Wv(None)
    icon = IconRec(order, OSError("selftest icon boom"))
    m = kit.manager(exit_fn=lambda: None)
    args = main.parse_args(["--selftest", str(stems_dir), "--selftest-out", str(tmp_path / "out" / "r.json")])
    from app.server import AppServer
    srvs: list = []

    def sf(mgr, picker=None, selftest=None):  # noqa: ANN001, ANN202
        s = AppServer(mgr, picker=picker, selftest=selftest)
        srvs.append(s)
        return s

    try:
        main.run_selftest(args, webview_module=wv, manager_factory=lambda **kw: m, server_factory=sf, exit_fn=lambda: None,
                          deadline_sec=config.load()["tests"]["selftest_wait_sec"],
                          icon_setter=icon, appid_setter=lambda: order.append("appid"))
    finally:
        for s in srvs:
            AppServer.stop(s)
    assert _join_icon_threads(_tcfg()["icon_join_sec"])
    assert order.index("appid") < order.index("create_window") < order.index("icon")
    assert icon.windows == [wv.window]
    assert len(m.log.find("window_icon_error")) == 1 and m.log.find("selftest_error") == []   # 失敗しても自己試験は進む


@windows_only
def test_icon_real_setter_puts_the_icon_on_a_real_win32_window():
    """見えない Win32 の窓（メッセージ専用。画面にもタスクバーにも出ない）に、本物の付け方で付ける。WM_GETICON で読み戻す。"""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    hwnd_message = ctypes.c_void_p(-3).value   # HWND_MESSAGE（真の定数。画面に出ない窓の親）
    hwnd = user32.CreateWindowExW(0, "STATIC", "icon-test", 0, 0, 0, 0, 0, hwnd_message, None, None, None)
    assert hwnd, f"見えない窓を作れなかった（{ctypes.get_last_error()}）"
    try:
        shown = types.SimpleNamespace(wait=lambda timeout=None: True)
        win = types.SimpleNamespace(events=types.SimpleNamespace(shown=shown),
                                    native=types.SimpleNamespace(Handle=types.SimpleNamespace(ToInt64=lambda: hwnd)))
        wm_geticon = 0x007F   # 真の定数（Microsoft の定めた番号）
        assert user32.SendMessageW(hwnd, wm_geticon, main.ICON_SMALL, 0) == 0   # 付ける前は無い
        send_wait = config.load()["window"]["icon_send_wait_sec"]
        main.apply_window_icon(win, REPO / ICFG["ico"], 1.0, send_wait)
        assert user32.SendMessageW(hwnd, wm_geticon, main.ICON_SMALL, 0) != 0   # 左上（小）
        assert user32.SendMessageW(hwnd, wm_geticon, main.ICON_BIG, 0) != 0     # タスクバー（大）
        bad = types.SimpleNamespace(events=types.SimpleNamespace(shown=types.SimpleNamespace(wait=lambda timeout=None: False)))
        with pytest.raises(TimeoutError):
            main.apply_window_icon(bad, REPO / ICFG["ico"], 0.01, send_wait)
        with pytest.raises(FileNotFoundError):
            main.apply_window_icon(win, REPO / "no" / "such.ico", 1.0, send_wait)
    finally:
        user32.DestroyWindow(hwnd)


def test_icon_main_does_not_use_pywebview_icon_argument():
    """pywebview の start(icon=...) は、壊れたファイルで窓の作成ごと落ちうる。使わず、窓が出た後に付ける。"""
    text = Path(main.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\bwv\.start\([^)]*icon\s*=", text)


# ---------------------------------------------------------------------- 4: 起動画面の置き方
SPLASH_TEXT = "Starting StemPlayer…"   # 起動画面の絵の下の 1 行（日本語の辞書 ja で出る字。直す前の設定 [web] splash_text と同じ）


def test_icon_splash_markup_has_no_hidden_attribute_and_has_the_dictionary_text(real_index):
    """起動画面の部分が、配信口が出す index.html（辞書の文が入った物）の HTML の字として、隠す属性（hidden）を持たず、絵と文を持つ。
    見る物: section#screen-connecting に hidden が無い・絵のファイルが在る・文が辞書（ja）の文と同じ。
    見ていない物: 最初の描画で実際に見える事（HTML の書き方を見るだけ。CSS が最初の描画までに隠さない事・実際の最初の描画は、
    どの自動の試験も見ない。node の試験「M7-icon 起動画面」が見るのは、模型の `hidden` と表示の切り替えの JavaScript の動きだけ。
    実際の見え方は、実機の確認〔exe〕が見る）。元のファイルは印だけで字が無いので、元は読まない。"""
    status, _h, html = real_index()
    assert status == 200
    m = re.search(r'<section id="screen-connecting"([^>]*)>(.*?)</section>', html, re.S)
    assert m, "起動画面の部分が無い"
    attrs, body = m.group(1), m.group(2)
    assert not re.search(r"\bhidden\b", attrs), "起動画面が最初から隠れている（窓が出ても何も見えない）"
    img = re.search(r'<img\b[^>]*\bsrc="([^"]+)"', body)
    assert img and (WEB / img.group(1)).is_file(), "起動画面の絵が無い"
    text = re.search(r'<p id="connecting-text"[^>]*>([^<]*)</p>', body)
    assert text and text.group(1) == SPLASH_TEXT == i18n.t("page.splash_starting")


# ---------------------------------------------------------------------- 5: ショートカット・起こす物
@windows_only
@pytest.mark.skipif(not (REPO / ".venv").is_dir(), reason="このフォルダに .venv が無い（ショートカットの行き先）")
def test_icon_shortcut_script_makes_a_lnk_with_the_right_fields(tmp_path):
    lnk = make_shortcut.make(tmp_path)
    assert lnk == tmp_path / ICFG["shortcut_name"] and lnk.is_file()
    got = make_shortcut.read(lnk)
    _assert_lnk_fields(got, REPO)
    again = make_shortcut.make(tmp_path)                 # 2 回流しても壊れない（冪等）
    assert again == lnk and make_shortcut.read(lnk) == got


def _split_command_line(args: str) -> list[str]:
    """Windows が引数の文字列を分けるのと同じ分け方（CommandLineToArgvW）。実行しない。分けるだけ。"""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    n = ctypes.c_int(0)
    # 先頭に実行体の名前を足して渡す（先頭が実行体として別扱いされるため）。戻りは [実行体, 引数...]
    ptr = shell32.CommandLineToArgvW("x.exe " + args, ctypes.byref(n))
    assert ptr, "引数の文字列を分けられない"
    try:
        return [ptr[i] for i in range(n.value)][1:]
    finally:
        ctypes.windll.kernel32.LocalFree(ptr)


def _assert_lnk_fields(got: dict, repo: Path) -> None:
    """読み戻した .lnk の値を、作る側の関数（expected_fields）を使わずに、試験の中で別に組んだ期待で確かめる。"""
    want_target = repo / ".venv" / "Scripts" / "pythonw.exe"       # 起こす物: この .venv の pythonw.exe（黒い窓なし）
    want_script = repo / "tools" / "launch_stemplayer.py"           # 引数: その launcher の絶対パス（二重引用符で囲む）
    want_icon = repo / "app" / "assets" / "StemPlayer.ico"          # アイコン: .ico の絶対パスと ",0"（0 番目の絵）
    assert got["TargetPath"].lower() == str(want_target).lower()
    assert got["Arguments"].startswith('"') and got["Arguments"].endswith('"') and got["Arguments"].count('"') == 2, got["Arguments"]
    assert got["Arguments"][1:-1].lower() == str(want_script).lower()
    assert [a.lower() for a in _split_command_line(got["Arguments"])] == [str(want_script).lower()]   # 空白があっても引数は 1 つ
    assert got["WorkingDirectory"].lower() == str(repo).lower()
    assert got["IconLocation"].lower() == (str(want_icon) + ",0").lower()


@windows_only
def test_icon_r6_shortcut_arguments_stay_one_argument_when_the_place_has_a_space(tmp_path, monkeypatch):
    """空白を含む置き場でも、起動引数が 1 つのまま（外側の二重引用符がある）。空白入りの偽のリポジトリを作って、本物の台本で作る。"""
    fake = tmp_path / "my repo with space"
    (fake / ".venv" / "Scripts").mkdir(parents=True)
    (fake / ".venv" / "Scripts" / "pythonw.exe").write_bytes(b"")
    (fake / "tools").mkdir()
    (fake / "tools" / "launch_stemplayer.py").write_text("", encoding="utf-8")
    (fake / "app" / "assets").mkdir(parents=True)
    (fake / "app" / "assets" / "StemPlayer.ico").write_bytes((REPO / ICFG["ico"]).read_bytes())
    monkeypatch.setattr(make_shortcut, "REPO", fake)
    lnk = make_shortcut.make(tmp_path / "out dir")
    got = make_shortcut.read(lnk)
    assert " " in got["Arguments"]
    _assert_lnk_fields(got, fake)


def test_icon_shortcut_is_git_ignored_and_not_in_repo():
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "*.lnk" in [ln.strip() for ln in ignore]


def test_icon_launcher_records_a_start_failure_and_still_returns(tmp_path, monkeypatch):
    """黒い窓を出さない起こし方では、起動の失敗が見えない。原因が、記録のファイルに残る。"""
    monkeypatch.setattr(launch_stemplayer, "REPO", tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "main", lambda: (_ for _ in ()).throw(RuntimeError("start boom")))
    assert launch_stemplayer.main() == 1
    log = tmp_path / config.load()["separate"]["logs_dir"] / ICFG["launch_log"]
    text = log.read_text(encoding="utf-8")
    assert "RuntimeError: start boom" in text and "起動" in text


def test_icon_launcher_uses_the_log_path_from_config(tmp_path, monkeypatch):
    monkeypatch.setattr(launch_stemplayer, "REPO", tmp_path)
    fh = launch_stemplayer.open_log()
    try:
        assert Path(fh.name) == tmp_path / config.load()["separate"]["logs_dir"] / ICFG["launch_log"]
    finally:
        fh.close()


# ---------------------------------------------------------------------- r2 R4: 記録の置き場が使えなくても、起動は止まらず、原因はどこかに残る
class _Launch:
    """launcher を、tmp の中の偽の REPO・偽の隣の置き場で動かす道具。アプリ本体（app.main.main）は偽物に替える。"""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
        self.tmp, self.mp = tmp_path, monkeypatch
        self.fallback = tmp_path / "tools_dir" / "launch_error.txt"
        self.primary = tmp_path / config.load()["separate"]["logs_dir"] / ICFG["launch_log"]
        self.app_ran = []
        monkeypatch.setattr(launch_stemplayer, "REPO", tmp_path)
        monkeypatch.setattr(launch_stemplayer, "FALLBACK_LOG", self.fallback)
        monkeypatch.setattr(sys, "path", list(sys.path))
        monkeypatch.setattr(sys, "stdout", None)     # pythonw.exe は、標準出力・標準エラーが無い
        monkeypatch.setattr(sys, "stderr", None)
        monkeypatch.setattr(main, "main", lambda: self.app_ran.append(1))
        monkeypatch.setattr(launch_stemplayer.os, "chdir", lambda p: self.cwd.append(str(p)))
        self.cwd: list = []

    def run(self) -> int:
        return launch_stemplayer.main()

    def block_primary_dir(self) -> None:
        """いつもの置き場の親（_work）を、同じ名前のファイルにして、フォルダを作れなくする。"""
        (self.tmp / Path(config.load()["separate"]["logs_dir"]).parts[0]).write_text("x", encoding="utf-8")

    def text(self, p: Path) -> str:
        return p.read_text(encoding="utf-8") if p.is_file() else ""


def test_icon_r4_usual_log_place_cannot_be_made_then_the_neighbour_file_gets_the_reason(tmp_path, monkeypatch):
    L = _Launch(tmp_path, monkeypatch)
    L.fallback.parent.mkdir()
    L.block_primary_dir()
    assert L.run() == 0 and L.app_ran == [1], "記録の置き場のせいで起こせない、になっている"
    text = L.text(L.fallback)
    assert "起動" in text and str(L.primary) in text, text    # 隣へ、起動の印と、いつもの置き場が使えなかった事が残る


def test_icon_r4_usual_log_place_cannot_be_opened_then_the_neighbour_file_gets_the_reason(tmp_path, monkeypatch):
    L = _Launch(tmp_path, monkeypatch)
    L.fallback.parent.mkdir()
    L.primary.mkdir(parents=True)                          # 記録のファイルの場所に、同じ名前のフォルダがある（開けない）
    assert L.run() == 0 and L.app_ran == [1]
    assert str(L.primary) in L.text(L.fallback)


def test_icon_r4_first_line_cannot_be_written_to_the_usual_log_then_the_neighbour_gets_it(tmp_path, monkeypatch):
    L = _Launch(tmp_path, monkeypatch)
    L.fallback.parent.mkdir()
    real_open = open

    class Broken:
        name = "broken"

        def write(self, _s: str) -> int:
            raise OSError("disk full")

        def close(self) -> None:
            pass

    def fake_open(p, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        return Broken() if Path(p) == L.primary else real_open(p, *a, **kw)

    monkeypatch.setattr(launch_stemplayer, "open", fake_open, raising=False)
    assert L.run() == 0 and L.app_ran == [1]
    assert "disk full" in L.text(L.fallback) and "起動" in L.text(L.fallback)


def test_icon_r4_config_unreadable_uses_the_neighbour_file_and_says_why(tmp_path, monkeypatch):
    L = _Launch(tmp_path, monkeypatch)
    L.fallback.parent.mkdir()

    def boom():  # noqa: ANN202
        raise ValueError("config boom")

    monkeypatch.setattr(config, "load", boom)
    assert L.run() == 0 and L.app_ran == [1]
    assert "config boom" in L.text(L.fallback) and "起動" in L.text(L.fallback)


def test_icon_r4_chdir_failure_does_not_stop_the_start_and_the_reason_is_recorded(tmp_path, monkeypatch):
    L = _Launch(tmp_path, monkeypatch)

    def bad_chdir(_p):  # noqa: ANN001, ANN202
        raise OSError("chdir boom")

    monkeypatch.setattr(launch_stemplayer.os, "chdir", bad_chdir)
    assert L.run() == 0 and L.app_ran == [1]
    assert "chdir boom" in L.text(L.primary)               # いつもの置き場が使えるなら、そこに残る


def test_icon_r4_nowhere_to_write_still_starts_and_does_not_raise(tmp_path, monkeypatch):
    """どちらの置き場も使えない行: 残す所が無い（pythonw.exe では見えない）。それでも起こす・例外を漏らさない。"""
    L = _Launch(tmp_path, monkeypatch)
    L.block_primary_dir()
    L.fallback.parent.write_text("x", encoding="utf-8")    # 隣の置き場の親を、同じ名前のファイルにして、隣も作れなくする
    assert not L.fallback.parent.is_dir()
    assert launch_stemplayer.open_log() is None            # どちらも使えない
    assert L.run() == 0 and L.app_ran == [1]
    monkeypatch.setattr(main, "main", lambda: (_ for _ in ()).throw(RuntimeError("start boom")))
    assert L.run() == 1                                    # 起こせなかったとき、残せなくても終了コードで返す（例外を漏らさない）


@pytest.mark.parametrize("usual_usable", [True, False])
def test_icon_r4_what_the_app_writes_to_stderr_and_stdout_lands_in_the_chosen_log(tmp_path, monkeypatch, usual_usable):
    """選んだ置き場（いつもの所／隣）へ、標準エラー・標準出力がつながっている。アプリの側が stderr へ出して終わる道の原因が消えない。
    つなぐ所（sys.stderr = log）を外すと、偽の本体の書き込みが落ちて、この試験が落ちる。"""
    L = _Launch(tmp_path, monkeypatch)
    L.fallback.parent.mkdir()
    if not usual_usable:
        L.block_primary_dir()

    def app_main() -> None:
        L.app_ran.append(1)
        sys.stderr.write("app stderr line\n")
        sys.stdout.write("app stdout line\n")

    monkeypatch.setattr(main, "main", app_main)
    assert L.run() == 0 and L.app_ran == [1]
    chosen, other = (L.primary, L.fallback) if usual_usable else (L.fallback, L.primary)
    text = L.text(chosen)
    assert "app stderr line" in text and "app stdout line" in text and "起動" in text, text
    assert "app stderr line" not in L.text(other)


def test_icon_launcher_text_has_no_control_chars():
    for p in (TOOLS / "launch_stemplayer.py", TOOLS / "make_icons.py", TOOLS / "make_shortcut.py", Path(main.__file__)):
        data = p.read_bytes()
        bad = [b for b in data if b < 0x20 and b not in (0x09, 0x0A, 0x0D)] + [b for b in data if b == 0x7F]
        assert not bad, f"{p.name} に制御文字が生で入っている"


def test_icon_struct_constants_match_ico_format():
    assert make_icons.ICO_HEADER.size == 6 and make_icons.ICO_ENTRY.size == 16   # ICO の形式の決まり
    assert struct.calcsize("<HHH") == 6


# ---------------------------------------------------------------------- r2 R1: アイコンは、窓のほかの処理を待たせない
def _record_icon_joins(monkeypatch) -> list:  # noqa: ANN001
    """付ける係（名前 app-window-icon）への join の呼び出しを記録する（渡された上限を積む）。時間を測らないので、機械が混んでいても
    合否が揺れない。hook や後始末に、短い上限つきの join を足した退行も見つける（経過の時間で見る試験は、短い待ちを通してしまう）。
    見ていない物: join を使わない待ち方（Event など）。そちらは、下の「止まったままでも先へ進む」の時間の上限だけが守る。"""
    joined: list = []
    real = threading.Thread.join

    def join(self, timeout=None):  # noqa: ANN001, ANN202
        if self.name == ICON_THREAD:
            joined.append(timeout)
        return real(self, timeout)

    monkeypatch.setattr(threading.Thread, "join", join)
    return joined


def test_icon_r1_product_window_does_not_wait_for_a_stuck_icon_setter(kit, tmp_path, monkeypatch):  # noqa: F811
    """付ける関数が止まったままでも、製品の窓は、ドロップを結び・--open を適用し・窓を閉じたら後始末まで進む。
    製品の流れは、付ける係を 1 度も join しない（上限つきでも待たない）。"""
    join = _tcfg()["icon_join_sec"]
    gate, entered, order = threading.Event(), threading.Event(), []
    joined = _record_icon_joins(monkeypatch)

    def stuck(_window) -> None:  # noqa: ANN001
        entered.set()
        gate.wait(join * 3)   # 止まったまま。試験の終わりに必ず解き放つ（解き放たれなくても、この上限で自分で終わる）

    m = kit.manager(exit_fn=lambda: order.append("exit"))
    wv = FakeWv(order)
    t, box = _in_thread(
        lambda: main.run(["--open", str(tmp_path / "x.mp3")], webview_module=wv, manager_factory=lambda **kw: m,
                         server_factory=lambda mgr, picker=None: RecServer(mgr, picker=picker, order=order),
                         icon_setter=stuck, appid_setter=lambda: None), join)
    try:
        assert not t.is_alive(), "付ける関数が止まっていると、窓の流れ（ドロップ・--open・後始末）が先へ進まない"
        assert "err" not in box, box.get("err")
        assert entered.wait(join) and _icon_threads(), "付ける関数は、止まったまま別の係で生きているはず"
        assert order[-2:] == ["server_stop", "exit"], order            # 窓を閉じた後の後始末まで進んだ
        assert [e["source"] for e in m.log.find("select_entry")] == ["open"]   # --open が適用された
        assert len(wv.window.dom.document.events.drop.handlers) == 1            # ドロップが結ばれた
        assert joined == [], f"製品の流れが、付ける係を待った（join の上限: {joined}）"
    finally:
        gate.set()
        t.join(join)
        _join_icon_threads(join)
    assert not t.is_alive() and not _icon_threads(), "止まった係を残した"


def _selftest_call(tmp_path, wv, icon_setter, deadline_sec, exits, servers, managers):  # noqa: ANN001, ANN202
    stems_dir = tmp_path / "stems_in"
    stems_dir.mkdir()
    make_stems(stems_dir)
    args = main.parse_args(["--selftest", str(stems_dir), "--selftest-out", str(tmp_path / "out" / "r.json")])

    def mf(**kw):  # noqa: ANN003, ANN202
        m = JobManager.for_app(stems_root=stems_dir, logs_dir=tmp_path / "logs", **kw)
        managers.append(m)
        return m

    def sf(mgr, picker=None, selftest=None):  # noqa: ANN001, ANN202
        s = AppServer(mgr, picker=picker, selftest=selftest)
        servers.append(s)
        return s

    return main.run_selftest(args, webview_module=wv, manager_factory=mf, server_factory=sf, exit_fn=lambda: exits.append(1),
                             deadline_sec=deadline_sec, icon_setter=icon_setter, appid_setter=lambda: None)


@pytest.mark.parametrize("reported", [True, False])
def test_icon_r1_selftest_window_does_not_wait_for_a_stuck_icon_setter(tmp_path, monkeypatch, reported):
    """自己試験の窓も、付ける関数が止まったままで、結果を受けて終わる／時間切れの数えが遅れず終わる。"""
    monkeypatch.delenv(main.ENV_WEBVIEW2_ARGS, raising=False)
    join = _tcfg()["icon_join_sec"]
    gate, entered = threading.Event(), threading.Event()
    exits, servers, managers = [], [], []
    joined = _record_icon_joins(monkeypatch)

    def stuck(_window) -> None:  # noqa: ANN001
        entered.set()
        gate.wait(join * 3)

    def page(h: Http) -> None:
        assert h.get("selftest/info.json")[0] == 200
        st, _body = h.post_report({"items": good_items(), "info": {"load_ms": 1}})
        assert st == 200

    wv = SelfTestFakeWv(page if reported else None)
    t, box = _in_thread(lambda: _selftest_call(tmp_path, wv, stuck, _tcfg()["selftest_wait_sec"], exits, servers, managers), join)
    try:
        assert not t.is_alive(), "付ける関数が止まっていると、自己試験の待ち・終わりが先へ進まない"
        assert "err" not in box, box.get("err")
        assert box["ret"] == (0 if reported else 1)                   # 結果を受けて合格で終わる／時間切れで 1
        assert wv.window.destroyed == 1 and exits == [1]               # 窓を閉じ、親が終わる所まで行った
        assert bool(managers[0].log.find("selftest_timeout")) is (not reported)
        assert entered.wait(join) and _icon_threads()                  # 付ける関数は、止まったまま別の係で生きている
        assert joined == [], f"自己試験の流れが、付ける係を待った（join の上限: {joined}）"
    finally:
        gate.set()
        t.join(join)
        _join_icon_threads(join)
        for s in servers:
            AppServer.stop(s)
    assert not t.is_alive() and not _icon_threads(), "止まった係を残した"


# ---------------------------------------------------------------------- r2 R2: 付けられなかった理由が、記録に 1 行残る
class MsgWindow:
    """見えない Win32 の窓（メッセージ専用）を、メッセージを回す別の係が持つ（製品の窓と同じく、持つ係と付ける係が別）。
    pump=False は、返事をしない窓（unblock を立てるまでメッセージを回さない）。close() で窓を壊す（壊した後の持ち手は、もう無い窓）。"""

    WM_QUIT = 0x0012           # 真の定数（Microsoft の定めた番号）
    WM_GETICON = 0x007F        # 同上
    HWND_MESSAGE = -3          # 同上（画面に出ない窓の親）

    def __init__(self, pump: bool = True) -> None:
        self.pump, self.hwnd, self.tid, self.ident = pump, 0, 0, 0
        self.ready, self.unblock = threading.Event(), threading.Event()
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        u = self.user32
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        u.GetMessageW.restype = ctypes.c_int
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.SendMessageW.restype = wintypes.LPARAM
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.thread = threading.Thread(target=self._own, daemon=True, name="icon-test-window-owner")
        self.thread.start()
        assert self.ready.wait(_tcfg()["icon_join_sec"]) and self.hwnd, "見えない窓を作れなかった"

    def _own(self) -> None:
        u = self.user32
        self.hwnd = u.CreateWindowExW(0, "STATIC", "icon-test", 0, 0, 0, 0, 0, ctypes.c_void_p(self.HWND_MESSAGE).value, None, None, None)
        self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
        self.ident = threading.get_ident()
        self.ready.set()
        if not self.pump:
            self.unblock.wait(_tcfg()["icon_join_sec"] * 3)   # 返事をしない間。解き放たれなくても、この上限で自分で抜ける
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        u.DestroyWindow(self.hwnd)

    def namespace(self):  # noqa: ANN201
        shown = types.SimpleNamespace(wait=lambda timeout=None: True)
        return types.SimpleNamespace(events=types.SimpleNamespace(shown=shown),
                                     native=types.SimpleNamespace(Handle=types.SimpleNamespace(ToInt64=lambda: self.hwnd)))

    def geticon(self, kind: int) -> int:
        return int(self.user32.SendMessageW(self.hwnd, self.WM_GETICON, kind, 0) or 0)

    def close(self) -> None:
        self.unblock.set()
        self.user32.PostThreadMessageW(self.tid, self.WM_QUIT, 0, 0)
        self.thread.join(_tcfg()["icon_join_sec"])
        assert not self.thread.is_alive(), "窓を持つ係が終わらない"


@windows_only
def test_icon_r2_real_setter_runs_in_another_thread_than_the_window_owner(kit):  # noqa: F811
    """製品と同じ形: 窓を持つ係と、付ける係が別。付いて、記録は残らない。
    本物の付け方が実際に走った係の ID と名前を控え、窓を持つ係とも、呼んだ係（この試験）とも違う事を確かめる。"""
    join = _tcfg()["icon_join_sec"]
    w = MsgWindow()
    try:
        m = kit.manager()
        app = main.App(m, FakeWv([]))
        real_setter, ran_in = app.icon_setter, []

        def setter(window) -> None:  # noqa: ANN001
            ran_in.append((threading.get_ident(), threading.current_thread().name))
            real_setter(window)

        app.icon_setter = setter
        app.apply_icon(w.namespace())
        assert _join_icon_threads(join)
        assert w.geticon(main.ICON_SMALL) != 0 and w.geticon(main.ICON_BIG) != 0     # 左上（小）・タスクバー（大）
        assert m.log.find("window_icon_error") == []
        assert len(ran_in) == 1 and ran_in[0][1] == ICON_THREAD
        assert ran_in[0][0] not in (w.ident, threading.get_ident()), "付ける処理が、窓を持つ係か、呼んだ係で走った"
    finally:
        w.close()


def test_icon_r2_send_icon_passes_the_given_limit_and_flags_to_win32(monkeypatch):
    """窓へ送る所が、渡された上限（ミリ秒）と、固まった窓・消えた窓で待ち続けない指定を、そのまま Win32 へ渡す（実時間を測らない）。
    戻り値 0（失敗・時間切れ）は False、0 以外は True。"""
    calls: list = []
    answer = [1]

    class FakeUser32:
        def SendMessageTimeoutW(self, hwnd, msg, wparam, lparam, flags, timeout_ms, _result):  # noqa: ANN001, ANN201, N802
            calls.append((hwnd, msg, wparam, lparam, flags, timeout_ms))
            return answer[0]

    monkeypatch.setattr(main, "_user32", lambda: FakeUser32())
    assert main.send_icon(11, main.ICON_BIG, 22, 345) is True
    answer[0] = 0
    assert main.send_icon(11, main.ICON_SMALL, 22, 7) is False
    flags = main.SMTO_ABORTIFHUNG | main.SMTO_ERRORONEXIT
    assert flags == 0x0022                                  # Microsoft の定めた番号（0x0002 と 0x0020）
    assert calls == [(11, main.WM_SETICON, main.ICON_BIG, 22, flags, 345), (11, main.WM_SETICON, main.ICON_SMALL, 22, flags, 7)]


@windows_only
def test_icon_r2_window_already_gone_leaves_one_log_line_and_no_exception(kit):  # noqa: F811
    """窓が先に閉じられた（壊した後の持ち手）。例外は漏れず、記録に window_icon_error が 1 行。"""
    join = _tcfg()["icon_join_sec"]
    w = MsgWindow()
    ns = w.namespace()
    w.close()                                           # 窓を壊す。持ち手 w.hwnd はもう無い窓を指す
    m = kit.manager()
    app = main.App(m, FakeWv([]))
    t, box = _in_thread(lambda: app.apply_icon(ns), join)
    assert not t.is_alive() and "err" not in box, box.get("err")
    assert _join_icon_threads(join)
    errs = m.log.find("window_icon_error")
    assert len(errs) == 1 and "窓がもう無い" in errs[0]["error"], errs


@windows_only
def test_icon_r2_window_that_does_not_answer_leaves_one_log_line_within_the_limit(kit, monkeypatch):  # noqa: F811
    """窓の係が返事をしない（メッセージを回さない）。送る側は上限で諦め、止まり続けない。小・大の両方が送れなかった 1 行。
    送る所へ渡る上限は、設定の値（ここでは短い値に替えた物）そのもの（設定を無視して長く待つ退行を、時間を測らずに見つける）。"""
    join = _tcfg()["icon_join_sec"]
    real_send, limits = main.send_icon, []

    def send(hwnd, kind, hicon, timeout_ms):  # noqa: ANN001, ANN202
        limits.append(timeout_ms)
        return real_send(hwnd, kind, hicon, timeout_ms)

    monkeypatch.setattr(main, "send_icon", send)
    w = MsgWindow(pump=False)
    try:
        m = kit.manager()
        app = main.App(m, FakeWv([]))
        app.cfg = copy.deepcopy(app.cfg)
        app.cfg["window"]["icon_send_wait_sec"] = _tcfg()["icon_hung_send_sec"]
        t, box = _in_thread(lambda: app.apply_icon(w.namespace()), join)
        assert not t.is_alive() and "err" not in box, "送る所が、返事をしない窓に縛られた"
        assert _join_icon_threads(join), "付ける係が、返事をしない窓に縛られ続けた"
        errs = m.log.find("window_icon_error")
        assert len(errs) == 1 and "（小・大）" in errs[0]["error"], errs
        assert limits == [int(_tcfg()["icon_hung_send_sec"] * main.MS_PER_SEC)] * 2, limits   # 小・大の 1 通ずつ、設定の上限で
    finally:
        w.close()


@windows_only
@pytest.mark.parametrize("failing,names", [((main.ICON_SMALL,), "小"), ((main.ICON_BIG,), "大"), ((main.ICON_SMALL, main.ICON_BIG), "小・大")])
def test_icon_r2_one_or_both_sends_failing_leave_one_log_line(kit, monkeypatch, failing, names):  # noqa: F811
    join = _tcfg()["icon_join_sec"]
    real = main.send_icon

    def flaky(hwnd, kind, hicon, timeout_ms):  # noqa: ANN001, ANN202
        return False if kind in failing else real(hwnd, kind, hicon, timeout_ms)

    monkeypatch.setattr(main, "send_icon", flaky)
    w = MsgWindow()
    try:
        m = kit.manager()
        app = main.App(m, FakeWv([]))
        app.apply_icon(w.namespace())
        assert _join_icon_threads(join)
        errs = m.log.find("window_icon_error")
        assert len(errs) == 1 and f"（{names}）" in errs[0]["error"], errs
        for kind in (main.ICON_SMALL, main.ICON_BIG):          # 送れた方は付いている・送れなかった方は付いていない
            assert (w.geticon(kind) == 0) is (kind in failing)
    finally:
        w.close()


def test_icon_r2_window_that_never_shows_leaves_one_log_line(kit):  # noqa: F811
    m = kit.manager()
    app = main.App(m, FakeWv([]))
    app.cfg = copy.deepcopy(app.cfg)
    app.cfg["window"]["icon_wait_sec"] = 0.01
    never = types.SimpleNamespace(events=types.SimpleNamespace(shown=types.SimpleNamespace(wait=lambda timeout=None: False)))
    app.apply_icon(never)
    assert _join_icon_threads(_tcfg()["icon_join_sec"])
    errs = m.log.find("window_icon_error")
    assert len(errs) == 1 and "TimeoutError" in errs[0]["error"]


# ---------------------------------------------------------------------- r2 R3: 起動画面が長く残ったとき、HTML と CSS だけで出る文
STUCK_TEXT = "画面を始められません。窓を閉じて、もう一度起こしてください。"


def _css_stuck() -> dict:
    css = (WEB / "style.css").read_text(encoding="utf-8")
    rule = re.search(r"\.splash-stuck\s*\{([^}]*)\}", css)
    frames = re.search(r"@keyframes\s+splash-stuck-show\s*\{(.*?)\}\s*\}", css, re.S)
    assert rule and frames, "style.css に .splash-stuck と @keyframes splash-stuck-show が無い"
    anim = re.search(r"animation:\s*splash-stuck-show\s+[\d.]+m?s\s+\S+\s+([\d.]+)s\s+forwards", rule.group(1))
    return {"rule": rule.group(1), "frames": frames.group(1), "delay": float(anim.group(1)) if anim else None}


def test_icon_r3_stuck_text_markup_and_css_rule_are_written_as_designed(real_index):
    """始められません、の文の、HTML の置き方と CSS の書き方の試験（画面で切り替わる事の試験ではない）。
    見る物: 文が、配信口が出す index.html の起動画面の部分の中にあり、字が辞書（ja）の文と同じ（JavaScript なしで出る）・
    CSS の決まりが「最初は見えない → 遅れの後に見える」と書いてある・遅れが設定の値と同じ・JavaScript がこの文に触らない。
    見ていない物: 実際の画面で CSS が当たるか（決まりが外れれば最初から見える。別の決まりが勝てば、時間が過ぎても見えない）。
    そちらは、前の版（文が index.html に直に書いてあった版）の WebView2 の実機の絵（JavaScript を抜いた写しで 3 秒には無く 15 秒には出る。
    _work/m7icon/check_m7_stuck.py）で確かめた実績。いまの版（配信口が辞書の文を入れて出す HTML）を通した実機の絵では、未実施
    （exe で確認する段で、使う人の確認に含める）。"""
    wcfg = config.load()["web"]
    css = _css_stuck()
    assert css["delay"] == wcfg["splash_stuck_sec"], "CSS の遅れと config の splash_stuck_sec が違う"
    assert re.search(r"visibility:\s*hidden", css["rule"]), "最初は見えない（ふつうの起動で 1 度も見えない）"
    assert re.search(r"visibility:\s*visible", css["frames"]), "遅れの後に見える"
    status, _h, html = real_index()
    assert status == 200
    sec = re.search(r'<section id="screen-connecting"([^>]*)>(.*?)</section>', html, re.S)
    assert sec, "起動画面の部分が無い"
    p = re.search(r'<p id="splash-stuck"([^>]*)>([^<]*)</p>', sec.group(2))
    assert p, "起動画面の部分の中に、始められません、の文が無い（外にあると、起動画面が隠れても残る）"
    assert p.group(2) == STUCK_TEXT == i18n.t("page.splash_stuck")
    assert "splash-stuck" in p.group(1) and not re.search(r"\bhidden\b", p.group(1))
    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    assert "splash-stuck" not in ui, "この文は JavaScript に頼らない（HTML と CSS だけで出す）"


def test_icon_r5_readme_describes_the_splash_and_the_log_places_as_they_are(real_index):
    """README の、起動画面の出る時点・記録の置き場・始められません、の文が、実物（配信口が出す index.html・launcher・config）と同じ。"""
    i18n.use()  # README が引く画面の文は、設定どおりの言語（既定 en）の文。試験の既定（ja）から戻す
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    status, _h, html = real_index()
    assert status == 200
    stuck = re.search(r'<p id="splash-stuck"[^>]*>([^<]*)</p>', html).group(1)
    assert f"「{stuck}」" in readme, "README の始められません、の文が、起動画面の文と違う"
    assert "窓が出てから、別の画面に替わるまで" in readme and "窓が出る前には、何も出ません" in readme
    assert "窓が出るまでは、アイコンと" not in readme                       # 直す前の、誤った案内
    fallback = launch_stemplayer.FALLBACK_LOG
    assert f"{fallback.parent.name}\\{fallback.name}" in readme            # tools\launch_error.txt
    usual = config.load()["separate"]["logs_dir"].replace("/", "\\") + "\\" + ICFG["launch_log"]
    assert usual in readme and config.load()["app"]["log_file"] in readme
    assert f"「{i18n.t('page.splash_starting')}」" in readme


def test_icon_r3_stuck_seconds_are_longer_than_the_offline_screen_comes_up():
    """返事が来ないだけのときは、この文より先に「通信できません」に替わる長さ（設定の値どうしの比べ）。
    替わるまでの長い側: 問い合わせの時間切れ × 回数 に、問い合わせどうしの間隔 ×（回数 − 1）を足す（ui_core.js は、返事の後に間隔を置く）。
    出ない保証ではない: 最初の問い合わせが始まるまで・描くまでの遅れは、この式に入っていない。JavaScript が動いていても、
    起動画面のまま splash_stuck_sec を超えれば、文は出る。"""
    wcfg = config.load()["web"]
    offline_after = wcfg["state_timeout_sec"] * wcfg["state_fail_limit"] + wcfg["poll_interval_sec"] * (wcfg["state_fail_limit"] - 1)
    assert wcfg["splash_stuck_sec"] > offline_after
