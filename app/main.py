"""StemPlayer の窓（M3-B4）。`python -m app.main` と `python -m app.main --open <曲のファイル（MP3・m4a・WAV）>`。

pywebview の窓を 1 枚出し、配信口（`AppServer`）の URL を開く。曲を選ぶ入口は 3 つあるが、受け付ける・断るの決まりは
親（`JobManager.select`）の 1 か所だけにある。

- ファイル選択（画面の「曲を選ぶ」→ 配信口の `api/pick` → `App.pick_mp3` の返したパスを、配信口が `select` へ渡す）
- 窓へのドロップ（`App.on_drop` → `App.select`）
- `--open <曲のファイル>`（MP3・m4a・WAV。`App.apply_open` → `App.select`）

窓は閉じる操作ですぐ消え、後始末（配信口を止める → 親の `shutdown()`）は、窓が消えた後に行う（H20）。
後始末のどの段が失敗しても、最後に必ず親が終わる所（`shutdown()` が呼ぶ `exit_fn`）まで行く。

自己試験（M4-B1）: `python -m app.main --selftest <結果のフォルダ> [--selftest-out <結果の JSON>]`。
窓が開く画面は自己試験用のページ（`[selftest] page`。M4-B2 が作る）。素材は配信口が配る（`SelfTestBench`）。
ふつうの起動と分ける: 起動のときの掃除をしない（渡されたフォルダの中身を消さない・書き換えない）、曲を選ぶ入口を使わない。
結果が届く・時間切れ・窓が閉じられる、のどれでも、結果の JSON を書いてから自分で終わる。終了コードは、全項目が「合格」のときだけ 0。

外へ接続しない: 窓が開く URL は 127.0.0.1 の配信口だけ。

二重の起動: 窓のある起動は、書く根ごとに 1 つ（`app/single.py`）。片付けより前に持ち主を決める。2 つ目の起動は、持ち主に
「前に出て」と合図して、何も片付けず・窓を出さずに終わる。持ち主が閉じている途中なら、終わるのを待って普通に起こる。
終わる 2 つ目の記録は、持ち主の記録とは別のファイル（`single.jsonl`）に書く。自己試験は、この決まりの外。

アイコン（M7-icon）: 窓を作る前に、タスクバーが StemPlayer を 1 つの印にまとめる名前（AppUserModelID）を決め、窓が画面に出たら、
窓の左上とタスクバーのアイコンを `[icon] ico` に替える（Windows の WM_SETICON）。どちらも失敗しても窓は今までどおり開き、
記録へ 1 行（`app_id_error`・`window_icon_error`）書く（`window_icon_error` が残らない場合は下）。pywebview の `start(icon=...)` は、この版の Windows では
ファイルが壊れていると窓の作成ごと落ちるので使わない（アイコンのせいで起こせない、を作らないため）。
アイコンを付ける処理（窓が出るのを待つ所・窓へ送る所を含む）は、窓のほかの処理（ドロップを結ぶ・`--open`・自己試験の待ち）と別の係
（daemon・名前 `app-window-icon`）で行い、その終わりを待たない（アイコンは飾りで、曲を選べる事のほうが大事）。窓へ送る所は上限つき
（SendMessageTimeoutW。`[window] icon_send_wait_sec`）。窓がもう無い・送れなかった・上限を超えた、のどれも、例外を漏らさず、記録へ 1 行書く。
ただし「待たせない」を先に守るので、親は、付ける係の終わりも、この 1 行の書き終わりも待たない。次の 3 つのときは、
この 1 行が残らない（2 つ目は、途中で切れた行が残る事もある）:
(1) 付ける係が失敗を知る前に親が終わった（窓がすぐ閉じられた・自己試験がすぐ終わった・窓が出ないまま終わった）
(2) 失敗を知ってから、記録を書き終える前に親が終わった
(3) 記録の書き込みそのものが失敗した（ほかの記録と同じく握りつぶす。記録の失敗で窓を止めない）
承知して残した（アイコンは飾りで、付かなくても曲は選べて鳴る。終わり際に記録を待つ仕組みは、待たせない事と反対を向くので足さない）。
exe にまとめた後は、窓の部品（pywebview）が exe 自身のアイコンを窓に付けるので、ここは `python -m app.main` で起こすときの道になる。
"""
from __future__ import annotations

import argparse
import ctypes
import os
import re
import sys
import threading
import traceback
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

from stemcore import config
from stemcore.i18n import t

from . import jobs, settings, single
from .jobs import JobManager
from .server import AppServer, SelfTestBench

ENV_WEBVIEW2_ARGS = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"  # WebView2 へ渡す追加の引数を入れる環境変数の名前（Microsoft の定め）

# Windows の窓のアイコンの値（Microsoft の定めた番号。真の定数）
WM_SETICON, ICON_SMALL, ICON_BIG = 0x0080, 0, 1
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x0010
SM_CXICON, SM_CYICON, SM_CXSMICON, SM_CYSMICON = 11, 12, 49, 50
SMTO_ABORTIFHUNG = 0x0002  # SendMessageTimeoutW の指定（Microsoft の定めた番号）: 相手の係が固まっていれば、上限を待たずに戻る
SMTO_ERRORONEXIT = 0x0020  # 同上: 待っている間に相手の窓・係が消えたら、上限を待たずに失敗で戻る
BASE_DPI = 96  # 真の定数: Windows の基準の DPI（拡大 100%）
MS_PER_SEC = 1000  # 真の定数: 秒からミリ秒へ（SendMessageTimeoutW の上限はミリ秒）
PICK_LABEL_REJECTED = re.compile(r"[^\w ]")  # ファイルを選ぶ窓の絞り込みの名前に使えない字（窓の部品が受けるのは \w と空白だけ。`pick_mp3`）
SAVE_LABEL_KEYS = {"mp3": "dialog.save_mp3", "wav": "dialog.save_wav"}  # 書き出しの保存の窓の絞り込みの名前の鍵（形式 → 辞書の鍵）
SELFTEST_TITLE_SUFFIX = "selftest"  # 自己試験の窓の題に付ける印（ふつうの窓と見分ける。確かめの台本も、この名前で窓を探す）
SINGLE_LOG_FILE = "single.jsonl"  # 起動せずに終わる 2 つ目の記録（持ち主の記録のファイルには触らない）
ICON_THREAD_NAME = "app-window-icon"  # アイコンを付ける係の名前（記録・試験で見つけるため）
EXIT_SINGLE_STUCK = 1  # 持ち主が合図を受け取らず終わりもしないので、起こさずに終わるときの終了コード（0 でなければよい）


def window_title(wcfg: dict | None = None, suffix: str = "") -> str:
    """窓の題（タイトルバーの字）。名前とバージョンの番号を並べる（例: 「StemPlayer 1.0.0」。いま触っている exe がどの版かを
    タイトルバーで見分ける）。題を組むのは、ここ 1 か所（窓の確かめの台本も、題で窓を探すので、ここから取る）。`suffix` は自己試験の窓の印。"""
    wcfg = config.load()["window"] if wcfg is None else wcfg
    return " ".join(part for part in (wcfg["title"], wcfg["version"], suffix) if part)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.main", description="StemPlayer の窓を開く")
    parser.add_argument("--open", metavar="曲のファイル", default=None, help="起動して窓が開いたら、この曲を選ぶ（ファイル選択・ドロップと同じ入口）")
    parser.add_argument("--restore", metavar="結果のフォルダ", default=None,
                        help="起動して窓が開いたら、済んだ分離の結果（4 本の WAV と meta.json のあるフォルダ）を受け取り、分離をやり直さずに結果ありの画面で始める。"
                             "受け取れないときは、ふつうの起動（曲なし）で始め、記録に理由を残す")
    parser.add_argument("--selftest", metavar="DIR", default=None,
                        help="自己試験: 分離の結果のフォルダ（4 本の WAV と meta.json）を渡す。測って結果の JSON を書き、自分で終わる")
    parser.add_argument("--selftest-out", metavar="JSON", default=None, dest="selftest_out",
                        help="自己試験の結果の JSON の置き場（既定は設定の [selftest] result_path）。渡したフォルダの中には置けない")
    parser.add_argument("--selftest-song", metavar="曲のファイル", default=None, dest="selftest_song",
                        help="自己試験が使う曲（既定は設定の [tests] song。exe には曲を入れないので、exe の自己試験で渡す）。--selftest と一緒に使う")
    args = parser.parse_args(argv)
    # 使い方の誤りは、窓も配信口も起こす前に終わる（終了コード 2）
    if args.selftest is not None and args.open is not None:
        parser.error("--selftest と --open は同時に使えない")
    if args.restore is not None and args.selftest is not None:
        parser.error("--selftest と --restore は同時に使えない")
    if args.restore is not None and args.open is not None:
        parser.error("--open と --restore は同時に使えない")
    if args.selftest_out is not None and args.selftest is None:
        parser.error("--selftest-out は --selftest と一緒に使う")
    if args.selftest_song is not None and args.selftest is None:
        parser.error("--selftest-song は --selftest と一緒に使う")
    if args.selftest is not None:
        folder = Path(args.selftest).expanduser().absolute()
        if not folder.is_dir():
            parser.error(f"--selftest のフォルダが無い: {folder}")
        if selftest_out_path(args).is_relative_to(folder.resolve()):
            parser.error("結果の JSON を、渡したフォルダの中には置けない（渡したフォルダは書き換えない約束）")
    return args


def selftest_out_path(args: argparse.Namespace) -> Path:
    """自己試験の結果の JSON の置き場（絶対パス）。指定が無ければ、設定の既定（書く根 config.DATA_ROOT から。環境変数 STEMPLAYER_DATA_ROOT が無ければリポジトリのルート）。"""
    if args.selftest_out:
        return Path(args.selftest_out).expanduser().absolute().resolve()
    return (config.DATA_ROOT / config.load()["selftest"]["result_path"]).resolve()


def _hard_exit_with(code: int) -> None:
    """親を、係や時計を待たずに、終了コード付きで終わらせる（`JobManager` の既定の終わり方 `_hard_exit` は、常に 0）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError, AttributeError):
            pass
    os._exit(code)


def paths_from_drop(event: Any) -> list[str]:  # noqa: ANN401
    """pywebview の DOM のドロップの知らせから、フルパスを取り出す（`tools/probe_drop.py` で確かめ済みの形）。
    フルパスを持たないファイル（pywebview が付けない場合）は数えない。"""
    dt = event.get("dataTransfer") if isinstance(event, dict) else None
    files = dt.get("files") if isinstance(dt, dict) else None
    if not isinstance(files, list):
        return []
    out = []
    for f in files:
        full = f.get("pywebviewFullPath") if isinstance(f, dict) else None
        if isinstance(full, str) and full:
            out.append(full)
    return out


def configure_environment(environ: Any = None) -> None:  # noqa: ANN401
    """窓を起こす前に、WebView2 への追加の引数（自動再生の許可）を入れる。"""
    env = os.environ if environ is None else environ
    env[ENV_WEBVIEW2_ARGS] = config.load()["window"]["webview2_args"]


def set_app_user_model_id(app_id: str) -> None:
    """タスクバーが「どのアプリの窓か」を見分ける名前をこの処理に決める（窓を作る前に呼ぶ。Python の印にまとめられない）。
    Windows 以外では何もしない。失敗は OSError。"""
    if sys.platform != "win32":
        return
    set_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    set_id.argtypes = [wintypes.LPCWSTR]
    set_id.restype = ctypes.c_long  # HRESULT（負なら失敗）
    hr = set_id(app_id)
    if hr < 0:
        raise OSError(f"SetCurrentProcessExplicitAppUserModelID が失敗した（HRESULT {hr & 0xFFFFFFFF:#010x}）")


def _user32() -> Any:  # noqa: ANN401
    """この処理で使う user32 の関数に、引数と戻りの型を付けた物（呼ぶたびに作る。係ごとに分かれる）。"""
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.LoadImageW.restype = wintypes.HANDLE
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.SendMessageTimeoutW.restype = wintypes.LPARAM
    u.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                      ctypes.POINTER(ctypes.c_size_t)]
    u.IsWindow.restype = wintypes.BOOL
    u.IsWindow.argtypes = [wintypes.HWND]
    u.GetDpiForWindow.restype = wintypes.UINT
    u.GetDpiForWindow.argtypes = [wintypes.HWND]
    u.GetSystemMetricsForDpi.restype = ctypes.c_int
    u.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, wintypes.UINT]
    return u


def window_exists(hwnd: int) -> bool:
    """窓の持ち手が、いま生きている窓を指しているか（IsWindow。窓の係へは送らないので、固まった窓でも戻る）。"""
    return bool(_user32().IsWindow(hwnd))


def send_icon(hwnd: int, kind: int, hicon: Any, timeout_ms: int) -> bool:  # noqa: ANN401
    """窓へ WM_SETICON を 1 通送り、返事を最長 timeout_ms 待つ。送れた（窓の係が受け取った）なら True。
    窓がもう無い・窓の係が返事をしない・待つ間に窓が消えた・上限を超えた、は False（戻り値 0 が失敗・時間切れ。例外は出さない）。
    False は「返事を受け取れなかった」で、「窓が受け取っていない」とは限らない（呼ぶ側は、送った物を手放さない）。"""
    result = ctypes.c_size_t(0)
    ok = _user32().SendMessageTimeoutW(hwnd, WM_SETICON, kind, hicon, SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT, timeout_ms,
                                       ctypes.byref(result))
    return bool(ok)


def apply_window_icon(window: Any, ico_path: Path, wait_sec: float, send_wait_sec: float) -> None:  # noqa: ANN401
    """窓の左上（小）とタスクバー（大）のアイコンを、ico の物に替える。窓が画面に出るのを最長 wait_sec 待ち、
    窓へ送る返事を 1 通ごとに最長 send_wait_sec 待つ（窓の係が返事をしなくても止まり続けない）。
    Windows 以外では何もしない。ファイルが無い・待ち切れない・窓がもう無い・読めない・送れなかった（小・大の片方だけでも）は例外
    （呼ぶ側 `App` が記録へ 1 行書く。残らない場合は `App.apply_icon` の説明）。この関数は窓の係と別の係から呼ばれる。"""
    if sys.platform != "win32":
        return
    if not ico_path.is_file():
        raise FileNotFoundError(f"アイコンのファイルが無い: {ico_path}")
    if not window.events.shown.wait(wait_sec):
        raise TimeoutError(f"窓が出るのを {wait_sec} 秒待ったが、来なかった")
    hwnd = int(window.native.Handle.ToInt64())
    if not window_exists(hwnd):
        raise OSError(f"窓がもう無い（先に閉じられた）: {hwnd:#x}")
    user32 = _user32()
    timeout_ms = max(1, int(send_wait_sec * MS_PER_SEC))
    dpi = user32.GetDpiForWindow(hwnd) or BASE_DPI  # 0 が返る窓（DPI を持たない）は、基準の 96 で大きさを決める
    failed: list[str] = []
    for kind, name, mx, my in ((ICON_SMALL, "小", SM_CXSMICON, SM_CYSMICON), (ICON_BIG, "大", SM_CXICON, SM_CYICON)):
        cx, cy = user32.GetSystemMetricsForDpi(mx, dpi), user32.GetSystemMetricsForDpi(my, dpi)
        hicon = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        if not hicon:   # 読めなかった方も、送れなかった方と同じ 1 行にまとめる（もう片方は試す）
            failed.append(f"{name}: {cx}×{cy} を読めない・エラー {ctypes.get_last_error()}")
            continue
        if not send_icon(hwnd, kind, hicon, timeout_ms):
            failed.append(name)
        # 送った物は、送れたかどうかに関わらず手放さない（返事を待ち切れなかっただけで、窓がもう使い始めているかもしれない）。
        # 小さい物が最大 2 つで、処理が終わると一緒に消える
    if failed:
        raise OSError(f"アイコンを窓に付けられなかった（{'・'.join(failed)}）。窓が閉じられた・返事をしない・{send_wait_sec} 秒を超えた・読めない: {ico_path}")


class App:
    """窓・配信口・親をつなぐ入れ物。窓の部品（pywebview）は、起こすときに渡す（試験は模型を渡す）。
    `icon_setter(window)` は、窓にアイコンを付ける関数（既定は `[icon] ico` を付ける本物。試験は模型を渡す）。"""

    def __init__(self, manager: JobManager, wv: Any, *, open_path: str | None = None,  # noqa: ANN401
                 server_factory: Callable[..., AppServer] = AppServer,
                 icon_setter: Callable[[Any], None] | None = None,
                 restore_path: str | None = None,
                 song_start_dir: Callable[[], str | None] = settings.song_start_dir) -> None:
        self.manager = manager
        self.song_start_dir = song_start_dir  # 曲を選ぶ窓の始めの場所を返す口（既定は設定のファイル。試験は差し替える）
        self.wv = wv
        self.open_path = open_path
        self.restore_path = restore_path
        self.window: Any = None
        self._loads = 0
        self._bind_on_load = False  # 読み込みの済みを待ち切れなかったとき、遅れて来た最初の読み込みで結ぶ
        self.cfg = config.load()
        self.icon_setter = icon_setter or self._default_icon_setter
        self.server = server_factory(manager, picker=self.pick_mp3)
        self.server.set_saver(self.pick_save)  # 書き出しの保存の窓。配信口が口と管理を持つので、窓の側は保存の窓だけを渡す（窓は呼ばれるまで触らない）
        self.server.set_multi_picker(self.pick_many)
        self.server.set_folder_picker(self.pick_folder)
        self.server.set_list_dialogs(self.pick_list_save, self.pick_list_open)

    # ------------------------------------------------------------------ アイコン（失敗しても窓は開く）
    def _default_icon_setter(self, window: Any) -> None:  # noqa: ANN401
        wcfg = self.cfg["window"]
        apply_window_icon(window, config.REPO_ROOT / self.cfg["icon"]["ico"], wcfg["icon_wait_sec"], wcfg["icon_send_wait_sec"])

    def apply_app_id(self, setter: Callable[[], None] | None = None) -> None:
        """窓を作る前に、タスクバーの名前を決める。失敗しても先へ進み、記録に 1 行残す。"""
        try:
            (setter or (lambda: set_app_user_model_id(self.cfg["window"]["app_user_model_id"])))()
        except Exception as e:  # noqa: BLE001
            self.manager.log.write("app_id_error", error=repr(e))

    def apply_icon(self, window: Any) -> None:  # noqa: ANN401
        """窓のアイコンを、別の係（daemon）で替える。すぐ戻り、終わりを待たない（窓のほかの処理を待たせない）。
        窓が先に閉じられた・送れなかった・上限を超えた、のどれも、例外は外へ出ず、記録へ `window_icon_error` を 1 行書く。
        親の後始末も、この係の終わりと、この 1 行の書き終わりを待たない（付けている途中でも、窓を閉じれば今までどおり終わる）。
        そのため、この 1 行は残らない事がある: 係が失敗を知る前に親が終わった／知ってから書き終える前に親が終わった
        （途中で切れた行が残る事もある）／記録の書き込みそのものが失敗した（握りつぶす）。承知して残した（このファイルの頭の説明）。"""
        try:
            threading.Thread(target=self._apply_icon_in_thread, args=(window,), daemon=True, name=ICON_THREAD_NAME).start()
        except Exception as e:  # noqa: BLE001  係を起こせなくても、窓は開いている
            self._log_icon_error(e)

    def _apply_icon_in_thread(self, window: Any) -> None:  # noqa: ANN401
        try:
            self.icon_setter(window)
        except Exception as e:  # noqa: BLE001
            self._log_icon_error(e)

    def _log_icon_error(self, e: BaseException) -> None:
        try:
            self.manager.log.write("window_icon_error", error=repr(e))
        except Exception:  # noqa: BLE001  記録が書けなくても、係から例外を漏らさない
            pass

    # ------------------------------------------------------------------ 曲を選ぶ 3 つの入口（決まりは親の select の 1 か所）
    def select(self, path: str | Path, source: str) -> dict:
        """ドロップと `--open` の入口。受け付ける・断るは親の `select` が決める（ここでは決めない）。"""
        res = self.manager.select(path)
        self.manager.log.write("select_entry", source=source, accepted=res["accepted"], reason=res["reason"])
        if res["accepted"]:
            self.server.note_song(path)  # 開いた曲は左の一覧にも足す（後ろの係が足すので、待たない）
        return res

    def on_drop(self, event: Any) -> dict | None:  # noqa: ANN401
        paths = paths_from_drop(event)
        if not paths:
            self.manager.log.write("drop_no_path")  # フルパスが取れなかった（選曲しない）
            return None
        self.manager.log.write("drop_received", count=len(paths))
        return self.select(paths[0], "drop")  # 複数なら先頭の 1 つ

    def apply_open(self) -> dict | None:
        if not self.open_path:
            return None
        return self.select(Path(self.open_path).expanduser().absolute(), "open")

    def apply_restore(self) -> bool | None:
        """`--restore` の適用: 済んだ結果のフォルダを親へ渡して、結果ありの画面（D→R）で始める。受け取れなければ False
        （状態は変わらず、親が記録 `restore_rejected` を書く。起動は止めない）。`--restore` が無ければ何もしない（None）。"""
        if not self.restore_path:
            return None
        return self.manager.restore_result(Path(self.restore_path).expanduser().absolute())

    def pick_mp3(self) -> str | None:
        """ファイル選択の窓（OS の窓）を開き、選ばれた 1 つを返す。配信口が、返ったパスを親の `select` へ渡す。"""
        if self.window is None:
            return None
        picked = self._pick_song_files(allow_multiple=False)
        self.manager.log.write("pick_dialog", chosen=bool(picked))
        return str(picked[0]) if picked else None

    def pick_many(self) -> list[str]:
        """選んだ曲のパスを、窓が返した順に返す。"""
        picked = self._pick_song_files(allow_multiple=True)
        paths = [str(path) for path in picked] if picked else []
        self.manager.log.write("pick_many_dialog", count=len(paths))
        return paths

    def _pick_song_files(self, *, allow_multiple: bool) -> Any:
        win = self.window
        if win is None:
            return None
        pattern = ";".join(f"*{s}" for s in self.cfg["decode"]["formats"])
        # 辞書から取るのは表示の名前だけ。絞り込みの模様は、窓が動くのに要る物なので、辞書に鍵が無くてもコードで付ける
        # 窓の部品（pywebview の parse_file_type）は、名前に「字・数字・下線・空白」しか受けない（ほかの字が 1 つでも在ると、窓が開かない。H78）。
        # 辞書の文に受けない字が在っても（鍵が無いときに返る鍵の名前「dialog.pick_song」のピリオドを含む）、空白に替えて、窓は必ず開く
        label = PICK_LABEL_REJECTED.sub(" ", t("dialog.pick_song")).strip()
        # 始めの場所: 設定の曲のフォルダ → 使う人のミュージックのフォルダ → 渡さない。必ず渡す事で、OS が覚えている
        # 「このアプリが最後に使った場所」（書き出しの後は書き出し先）から始まらない
        kw: dict[str, Any] = {}
        start_dir = self.song_start_dir()
        if start_dir:
            kw["directory"] = start_dir
        return win.create_file_dialog(self.wv.FileDialog.OPEN, allow_multiple=allow_multiple,
                                      file_types=(f"{label} ({pattern})",), **kw)

    def pick_folder(self, start: str | None) -> str | None:
        """フォルダを選ぶ窓（OS の窓）を開き、選ばれたフォルダを返す。やめたら None。"""
        win = self.window
        if win is None:
            return None
        kw: dict[str, Any] = {"directory": start} if start else {}
        picked = win.create_file_dialog(self.wv.FileDialog.FOLDER, **kw)
        self.manager.log.write("folder_dialog", chosen=bool(picked))
        if not picked:
            return None
        return str(picked[0] if isinstance(picked, (list, tuple)) else picked)

    def pick_save(self, suggested: str, fmt: str, start_dir: str | None) -> str | None:
        """書き出しの保存の窓（OS の窓）を開き、選ばれた保存先のパスを返す。やめたら None。形式は窓を出す前に決まっていて、絞り込みは
        その形式の 1 つだけ。名前の拡張子は、受ける側（`ExportManager`）が形式に直す。絞り込みの名前の字の制約は `pick_mp3` と同じ（H78）。"""
        win = self.window
        if win is None:
            return None
        label = PICK_LABEL_REJECTED.sub(" ", t(SAVE_LABEL_KEYS.get(fmt, "dialog.save_wav"))).strip()
        picked = win.create_file_dialog(self.wv.FileDialog.SAVE, directory=start_dir or "", save_filename=suggested,
                                        file_types=(f"{label} (*.{fmt})",))
        self.manager.log.write("save_dialog", chosen=bool(picked))
        if not picked:
            return None
        return str(picked[0] if isinstance(picked, (list, tuple)) else picked)

    def _list_file_types(self) -> tuple[str]:
        # 絞り込みの名前の字の制約は pick_mp3 と同じ（H78）
        label = PICK_LABEL_REJECTED.sub(" ", t("dialog.song_list")).strip()
        return (f"{label} (*{self.cfg['app']['playlist_suffix']})",)

    def pick_list_save(self, suggested: str, start_dir: str) -> str | None:
        """曲の一覧を保存する窓を開き、選ばれたパスを返す。やめたら None。"""
        win = self.window
        if win is None:
            return None
        picked = win.create_file_dialog(self.wv.FileDialog.SAVE, directory=start_dir, save_filename=suggested,
                                        file_types=self._list_file_types())
        self.manager.log.write("list_save_dialog", chosen=bool(picked))
        if not picked:
            return None
        return str(picked[0] if isinstance(picked, (list, tuple)) else picked)

    def pick_list_open(self, start_dir: str) -> str | None:
        """曲の一覧を開く窓を開き、選ばれた 1 つを返す。やめたら None。"""
        win = self.window
        if win is None:
            return None
        picked = win.create_file_dialog(self.wv.FileDialog.OPEN, directory=start_dir, allow_multiple=False,
                                        file_types=self._list_file_types())
        self.manager.log.write("list_open_dialog", chosen=bool(picked))
        if not picked:
            return None
        return str(picked[0] if isinstance(picked, (list, tuple)) else picked)

    # ------------------------------------------------------------------ 窓
    def set_window(self, window: Any) -> None:  # noqa: ANN401
        """窓を覚える。読み込みが済むたびに数え、2 回目以降（Ctrl+R などの読み込み直し）はドロップを結び直す
        （画面の側に結んだ受け口は、読み込み直しで消えるため）。1 回目は `start_hook` が結ぶ。"""
        self.window = window
        window.events.loaded += self._on_loaded
        closing = getattr(window.events, "closing", None)
        if closing is not None:   # 後始末は窓が消えた後に始まる。閉じ始めた事だけは、ここですぐ知らせる
            window.events.closing += self.server.begin_close

    def _on_loaded(self) -> None:
        self._loads += 1
        if (self._loads > 1 or self._bind_on_load) and self.window is not None:
            self._bind_on_load = False
            try:
                self.bind_drop(self.window)
                self.manager.log.write("drop_rebound", loads=self._loads)
            except Exception as e:  # noqa: BLE001
                self.manager.log.write("drop_rebind_error", error=repr(e))

    def bind_drop(self, window: Any) -> None:  # noqa: ANN401
        handler_cls = self.wv.dom.DOMEventHandler
        events = window.dom.document.events

        def noop(_event: Any) -> None:  # noqa: ANN401
            return None

        events.dragenter += handler_cls(noop, True, True)
        events.dragstart += handler_cls(noop, True, True)
        events.dragover += handler_cls(noop, True, True, debounce=self.cfg["window"]["dragover_debounce_ms"])
        events.drop += handler_cls(self._on_drop_event, True, True)

    def _on_drop_event(self, event: Any) -> None:  # noqa: ANN401
        try:
            self.on_drop(event)
        except Exception as e:  # noqa: BLE001  ドロップの失敗で窓を落とさない
            self.manager.log.write("drop_error", error=repr(e))

    def start_hook(self, driver: Callable[[App, Any], None] | None) -> Callable[[Any], None]:
        """`webview.start` へ渡す関数。窓の読み込みが済むのを待ち、ドロップを結び、`--restore`・`--open` を適用する（どちらも無ければ何もしない）。
        読み込みを待ち切れなかったとき（`window_loaded_timeout`）は、ドロップは結ばず（読み込みが済んだ時に結ぶ）、`--restore`・`--open` はその場で適用する
        （`--restore` ならそこから D の時計が始まる。読み込み後から始まるのではない）。
        `driver` があれば、`--restore`・`--open` の適用を含めて任せる（自動では適用しない。実機の確認の台本が使う）。ただし `--restore` の片付け
        （`keep`。結果のフォルダだけを残す）は、起動のとき（`manager_factory`）に済んでいる。"""
        def hook(window: Any) -> None:  # noqa: ANN401
            self.apply_icon(window)  # 別の係で付ける。待たずに、ドロップ・--open へ進む（失敗は記録へ書く。残らない場合は apply_icon の説明）
            try:
                if window.events.loaded.wait(self.cfg["window"]["loaded_wait_sec"]):
                    # 画面の読み込みが済んだ印（この起動の窓が、表示まで進んだ証拠。`window_open` は窓を出す前に書くので証拠にならない。
                    # 入れ替えの命令 tools/swap_exe.py が、起こした後の確かめに読む）
                    self.manager.log.write("window_loaded")
                    self.bind_drop(window)
                else:
                    self.manager.log.write("window_loaded_timeout")
                    self._bind_on_load = True  # 画面がまだ無いので結べない。読み込みが済んだ時に結ぶ
                if driver is not None:
                    driver(self, window)
                else:
                    self.apply_restore()   # --open と同時には使えない（parse_args が断る）。どちらも無ければ何もしない
                    self.apply_open()
            except Exception as e:  # noqa: BLE001
                self.manager.log.write("window_start_error", error=repr(e))
                traceback.print_exc()
        return hook

    # ------------------------------------------------------------------ 窓が消えた後の後始末
    def close(self) -> None:
        """配信口を止める（失敗・時間切れでも先へ進む）→ 親の `shutdown()`。必ず `shutdown()` まで行く（H20）。"""
        try:
            self._stop_server()
        finally:
            self.manager.shutdown()

    def _stop_server(self) -> None:
        err: list[BaseException] = []

        def run() -> None:
            try:
                self.server.stop()
            except BaseException as e:  # noqa: BLE001
                err.append(e)

        t = threading.Thread(target=run, daemon=True, name="app-server-stop")
        t.start()
        t.join(self.cfg["window"]["server_stop_wait_sec"])
        if t.is_alive():
            self.manager.log.write("server_stop_timeout")
        elif err:
            self.manager.log.write("server_stop_error", error=repr(err[0]))


def _single_note(event: str, **fields: Any) -> None:  # noqa: ANN401
    """持ち主になった起動が、親（`JobManager`）を作る前に書く、二重の起動の記録を 1 行。書けなくても、起動は止めない。"""
    try:
        jobs.EventLog(sink=jobs.FileSink(jobs._app_logs_dir())).write(event, **fields)
    except Exception:  # noqa: BLE001  記録の置き場が分からない・作れない
        pass


def _follower_note(event: str, **fields: Any) -> None:  # noqa: ANN401
    """起動せずに終わる 2 つ目の記録を 1 行書く。動いている持ち主の記録を壊さないよう、別のファイルに書く。
    書けなくても、終わり方は変えない。"""
    try:
        path = jobs._app_logs_dir() / SINGLE_LOG_FILE
        max_bytes = config.load()["app"]["log_max_bytes"]
        jobs.EventLog(sink=lambda entry: single.append_line(path, entry, max_bytes)).write(event, **fields)
    except Exception:  # noqa: BLE001  記録の置き場が分からない
        pass


def run(argv: list[str] | None = None, *, driver: Callable[[App, Any], None] | None = None,  # noqa: ANN401
        webview_module: Any = None, manager_factory: Callable[..., JobManager] = JobManager.for_app,  # noqa: ANN401
        server_factory: Callable[..., AppServer] = AppServer, exit_fn: Callable[[], None] | None = None,
        icon_setter: Callable[[Any], None] | None = None, appid_setter: Callable[[], None] | None = None,
        single_raise: Callable[[Any], None] | None = None) -> None:
    """窓を開いて、閉じるまで待ち、後始末をする。`driver`・`exit_fn` は実機の確認の台本が使う入口
    （`python -m app.main` は渡さない）。`exit_fn` を渡さなければ、親は `shutdown()` の最後に自分で終わる。
    `icon_setter`・`appid_setter` は、アイコンと タスクバーの名前を決める関数（既定は本物。試験は模型を渡す）。
    `single_raise(window)` は、2 つ目の起動の合図で窓を前に出す関数（既定は `single.raise_window`。画面の係の中で呼ぶ）。
    持ち主が固まっていて起こさないときは、`SystemExit`（0 でない）で終わる。"""
    args = parse_args(argv)
    if args.selftest is not None:  # 自己試験は、ふつうの起動と別の道（掃除をしない・曲を選ばない）。終了コードを返す
        run_selftest(args, webview_module=webview_module, manager_factory=manager_factory,
                     server_factory=server_factory, exit_fn=exit_fn, icon_setter=icon_setter, appid_setter=appid_setter)
        return
    app_cfg = config.load()["app"]
    poll_sec = config.load()["process"]["poll_sec"]
    instance = single.claim(config.DATA_ROOT, app_cfg["single_wait_sec"], poll_sec,  # 片付けより前
                            config.load()["server"]["request_timeout_sec"])
    if instance.status != single.OWNER:
        flags = {"open": args.open is not None, "restore": args.restore is not None}  # 曲のパスは書かない
        if instance.status == single.STUCK:
            _follower_note("single_stuck", **flags)
            raise SystemExit(EXIT_SINGLE_STUCK)
        _follower_note("single_second", **flags)
        return
    if instance.waited:
        _single_note("single_wait")
    if instance.error is not None:
        _single_note("single_unavailable", error=instance.error)
    try:
        _run_window(args, instance, driver=driver, webview_module=webview_module, manager_factory=manager_factory,
                    server_factory=server_factory, exit_fn=exit_fn, icon_setter=icon_setter, appid_setter=appid_setter,
                    single_raise=single_raise)
    finally:
        instance.release(config.load()["process"]["exit_wait_sec"])  # 製品では、後始末の中で親が先に終わる


def _run_window(args: argparse.Namespace, instance: single.Instance, *, driver: Callable[[App, Any], None] | None,
                webview_module: Any, manager_factory: Callable[..., JobManager],  # noqa: ANN401
                server_factory: Callable[..., AppServer], exit_fn: Callable[[], None] | None,
                icon_setter: Callable[[Any], None] | None, appid_setter: Callable[[], None] | None,
                single_raise: Callable[[Any], None] | None) -> None:
    """持ち主の起動: 片付け → 窓 → 後始末。"""
    if webview_module is None:
        import webview as webview_module  # 窓を出すときだけ読む
    wv = webview_module
    cfg = config.load()["window"]
    kw: dict[str, Any] = {}
    if exit_fn is not None:
        kw["exit_fn"] = exit_fn
    if args.restore is not None:  # 前の画面を渡して起きるとき: 片付けは、その結果のフォルダだけを残す（E6）。無いときは今までと同じ呼び方
        kw["keep"] = Path(args.restore).expanduser().absolute()
    manager = manager_factory(**kw)  # 起動の片付けと記録のファイルを持つ入口（H22・H25）
    app = App(manager, wv, open_path=args.open, server_factory=server_factory, icon_setter=icon_setter,
              restore_path=args.restore)
    try:
        configure_environment()
        app.apply_app_id(appid_setter)  # 窓を作る前（作った後では、Python の印にまとめられる）
        url = app.server.start()
        app.set_window(wv.create_window(window_title(cfg), url, width=cfg["width"], height=cfg["height"],
                                        min_size=(cfg["min_width"], cfg["min_height"])))
        instance.attach(app.window, single_raise, manager.log.write)
        manager.log.write("window_open")
        wv.start(app.start_hook(driver), (app.window,), private_mode=True)  # 窓が消えるまで戻らない
        manager.log.write("window_closed")
    except BaseException as e:  # noqa: BLE001  失敗しても、後始末（親が終わる所）まで行く
        instance.stop()  # 記録より先に。出ない窓を「在る」と答えないため
        try:
            manager.log.write("app_error", error=repr(e))
        except BaseException:  # noqa: BLE001
            pass
        traceback.print_exc()
    finally:
        instance.stop()  # 閉じる知らせが来ない終わり方でも、後始末の前に受け取りをやめる
        app.close()


def run_selftest(args: argparse.Namespace, *, webview_module: Any = None,  # noqa: ANN401
                 manager_factory: Callable[..., JobManager] = JobManager.for_app,
                 server_factory: Callable[..., AppServer] = AppServer,
                 exit_fn: Callable[[], None] | None = None, deadline_sec: float | None = None,
                 bench_factory: Callable[..., SelfTestBench] = SelfTestBench,
                 icon_setter: Callable[[Any], None] | None = None, appid_setter: Callable[[], None] | None = None) -> int:
    """自己試験の窓を開き、結果が届く（時間切れ・窓が閉じられる）まで待ち、結果の JSON を書いてから自分で終わる。
    返すのは終了コード（0 = 全項目が「合格」。それ以外は 1）。`exit_fn` を渡さなければ、その終了コードで親が終わる。

    ふつうの起動との違い: 掃除をしない（`clean_on_start=False`）・曲を選ぶ入口を使わない・窓のドロップを結ばない。
    結果の JSON は、窓を閉じる・親を終わらせるより前に書く（終わらせた後では書けないため）。"""
    if webview_module is None:
        import webview as webview_module  # 窓を出すときだけ読む
    wv = webview_module
    cfg = config.load()
    wcfg, scfg = cfg["window"], cfg["selftest"]
    wait_sec = scfg["deadline_sec"] if deadline_sec is None else deadline_sec
    bench_kw = {"song": Path(args.selftest_song).expanduser().absolute()} if args.selftest_song else {}  # 渡さなければ台の既定
    bench = bench_factory(Path(args.selftest).expanduser().absolute(), selftest_out_path(args), **bench_kw)
    close_lock = threading.Lock()
    closed: list[bool] = []

    def final_exit() -> None:
        (exit_fn or (lambda: _hard_exit_with(bench.exit_code)))()

    manager = manager_factory(clean_on_start=False, exit_fn=final_exit)
    app = App(manager, wv, server_factory=lambda mgr, picker=None: server_factory(mgr, picker=picker, selftest=bench),
              icon_setter=icon_setter)

    def close_once() -> None:
        with close_lock:  # 窓の係と主の流れが同時に呼んでも、後始末は 1 回
            if closed:
                return
            closed.append(True)
        app.close()

    def hook(window: Any) -> None:  # noqa: ANN401
        app.apply_icon(window)  # 別の係で付ける。待たずに、自己試験の待ちへ進む（失敗は記録へ書く。残らない場合は apply_icon の説明）
        try:
            bench.finished.wait(wait_sec)
            if not bench.finished.is_set():
                manager.log.write("selftest_timeout", wait_sec=wait_sec)
                bench.finalize("timeout")
            window.destroy()
        except Exception as e:  # noqa: BLE001  窓を閉じられなくても、結果は書いてある。親を終わらせる所へ進む
            manager.log.write("selftest_hook_error", error=repr(e))
            traceback.print_exc()
            bench.finalize("error")
            close_once()

    reason = "window_closed"
    try:
        configure_environment()
        app.apply_app_id(appid_setter)  # 窓を作る前
        app.server.start()
        page_url = app.server.base_url + f"app/{scfg['page']}"
        app.window = wv.create_window(window_title(wcfg, SELFTEST_TITLE_SUFFIX), page_url, width=wcfg["width"], height=wcfg["height"],
                                      min_size=(wcfg["min_width"], wcfg["min_height"]))
        manager.log.write("selftest_open", result_path=str(bench.result_path))
        wv.start(hook, (app.window,), private_mode=True)  # 窓が消えるまで戻らない
        manager.log.write("selftest_window_closed", reported=bench.finished.is_set())
    except BaseException as e:  # noqa: BLE001  失敗しても、結果を書いて、後始末まで行く
        reason = "error"
        try:
            manager.log.write("selftest_error", error=repr(e))
        except BaseException:  # noqa: BLE001
            pass
        traceback.print_exc()
    finally:
        try:
            bench.finalize(reason)  # 結果が届いていれば何もしない（最初の 1 回だけが効く）
        except BaseException:  # noqa: BLE001
            bench.exit_code = 1
        close_once()  # 親が終わる所まで（exit_fn を渡した試験では、ここで戻る）
    return bench.exit_code


def main() -> None:
    run(sys.argv[1:])


if __name__ == "__main__":
    main()
