"""書く根ごとに、窓のある起動を 1 つにする（二重の起動を止める）。鍵・合図・前に出すための OS の口は、ここだけが持つ。

- 持ち主の印は、鍵のファイル `<書く根>/_work/single.lock`。書く権限で、ほかの誰も書く権限では開けない形で開き、親が終わるまで開いたままにする。
  読むだけの相手（ウイルス対策・索引・バックアップ）は、ほかが書く事を許して開いていれば、持ち主と数えない。
  落ちても OS が閉じる。権限の違う起動（管理者とふつう）も、同じ利用者なら見分けられる。子へは引き継がれない。ファイルは消さない
- 合図は、この機械の中だけの通信。持ち主は `127.0.0.1` の空いた口で待ち受け、`_work/single.json` に {pid, port, key, reply} を書く。
  2 つ目は `key` を送り、持ち主は受け付けている間だけ `reply` を返す。`reply` が合った時だけ「受け取られた」とする
- 返すかどうかと、受け付けをやめる事は、同じ錠の中で決める
- 「使用中」と一度でも出た後は、何が失敗しても起動しない（持ち主が居ると分かっているため）
- 窓に触るのは、画面の係へ渡した関数の中だけ

Windows 以外では何もしない（いつも持ち主になる）。
"""
from __future__ import annotations

import ctypes
import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

# Windows の定めた番号（真の定数）
GENERIC_READ, GENERIC_WRITE, FILE_APPEND_DATA = 0x80000000, 0x40000000, 0x0004
FILE_SHARE_READ = 0x0001
FILE_SHARE_ALL = 0x0007  # 読み・書き・削除の共有
OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL = 4, 0x80
ERROR_SHARING_VIOLATION = 32
SW_RESTORE = 9

LOCALHOST = "127.0.0.1"
TOKEN_BYTES = 16  # key・reply の乱数の長さ
BACKOFF = 2  # 返事が遅い時に、次の 1 回の待ちを何倍にするか
DISCARD_CHUNK = 4096  # 長すぎる頼みを読み捨てる時の、1 回に読む量

# claim の結果
OWNER, SECOND, STUCK = "owner", "second", "stuck"
# 1 回の合図の結果
ACCEPTED, SLOW, NOBODY = "accepted", "slow", "nobody"


def lock_path(root: Path) -> Path:
    return Path(root) / "_work" / "single.lock"


def endpoint_path(root: Path) -> Path:
    return Path(root) / "_work" / "single.json"


def _kernel32() -> Any:  # noqa: ANN401
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.WriteFile.restype = k.CloseHandle.restype = wintypes.BOOL
    k.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def _create_file(path: Path, access: int, share: int) -> Any:  # noqa: ANN401
    """無ければ作って開く。安全属性を渡さないので、子のプロセスへは引き継がれない。失敗は OSError（`winerror` 付き）。"""
    handle = _kernel32().CreateFileW(str(path), access, share, None, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


class Lock:
    """開けた鍵のファイル。"""

    def __init__(self, handle: Any) -> None:  # noqa: ANN401
        self._handle = handle

    def close(self) -> None:
        _kernel32().CloseHandle(self._handle)


def open_lock(path: Path) -> Lock | None:
    """待たずに 1 回だけ、鍵のファイルを開く（書く権限を求め、ほかには読む事だけを許す）。開けたら Lock、ぶつかれば None
    （持ち主が居る。または、ほかのソフトが書く事を許さずに開いている）。ほかの失敗は OSError。"""
    try:
        return Lock(_create_file(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ))
    except OSError as e:
        if e.winerror == ERROR_SHARING_VIOLATION:
            return None
        raise


def append_line(path: Path, entry: dict, max_bytes: int) -> None:
    """記録を 1 行、ファイルの末尾へ書き足す。同時に起きた複数の処理が書いても、行は重ならない（末尾へ書く権限だけで開くので、
    書き足す場所は OS が決める）。大きさが `max_bytes` を超えていたら、書く前に空から始める。失敗は OSError。"""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    ms = int((time.time() % 1) * 1000)
    line = (json.dumps({"t": f"{stamp}.{ms:03d}", **entry}, ensure_ascii=False, default=str) + "\n").encode("utf-8", "replace")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > max_bytes:
            path.write_bytes(b"")
    except FileNotFoundError:
        pass
    if sys.platform != "win32":
        with open(path, "ab") as f:
            f.write(line)
        return
    handle = _create_file(path, FILE_APPEND_DATA, FILE_SHARE_ALL)
    try:
        written = wintypes.DWORD()
        if not _kernel32().WriteFile(handle, line, len(line), ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _kernel32().CloseHandle(handle)


def post_to_window(window: Any, fn: Callable[[], None]) -> None:  # noqa: ANN401
    """`fn` を窓の画面の係で実行するように頼む（終わりを待たない）。`fn` は例外を外へ出さないこと。"""
    from System import Action  # pythonnet（窓の部品が読み込んだ後にだけある）

    window.native.BeginInvoke(Action(fn))


def raise_window(window: Any) -> bool:  # noqa: ANN401
    """この処理の窓を、最小化されていれば戻して、前に出す。画面の係の中で呼ぶ。
    前に出せたかを返す（出せないときは Windows がタスクバーを光らせるだけ）。"""
    hwnd = int(window.native.Handle.ToInt64())
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsIconic.argtypes = user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    return bool(user32.SetForegroundWindow(hwnd))


def _ask(path: Path, connect_sec: float, reply_sec: float) -> str:
    """持ち主へ 1 回頼む。`reply` が合えば ACCEPTED、頼みは届いたのに返事が `reply_sec` 以内に来なければ SLOW、ほかはすべて NOBODY。
    `connect_sec` は、つなぐ・送る、のそれぞれの待ち。"""
    try:
        data = json.loads(path.read_bytes())
        pid, port = data["pid"], data["port"]
        key, reply = data["key"].encode("utf-8"), data["reply"].encode("utf-8")
        if not (type(pid) is int and 0 < pid < 2 ** 32 and type(port) is int and 0 < port < 2 ** 16 and key and reply):
            return NOBODY
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return NOBODY
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        user32.AllowSetForegroundWindow(pid)  # 渡せなくても頼みはする（前に出られないだけ）
    except OSError:
        pass
    try:
        connection = socket.create_connection((LOCALHOST, port), timeout=connect_sec)
    except OSError:
        return NOBODY
    with connection:
        try:
            connection.sendall(key)
            connection.shutdown(socket.SHUT_WR)
        except OSError:
            return NOBODY
        deadline = time.monotonic() + reply_sec
        try:
            got = b""
            while len(got) < len(reply):
                left = deadline - time.monotonic()
                if left <= 0:
                    return SLOW
                connection.settimeout(left)
                chunk = connection.recv(len(reply) - len(got))
                if not chunk:
                    break
                got += chunk
        except TimeoutError:
            return SLOW
        except OSError:
            return NOBODY
    return ACCEPTED if hmac.compare_digest(got, reply) else NOBODY


class Instance:
    """`claim` の結果。持ち主なら、鍵と待ち受けを持つ。
    `status` は OWNER・SECOND・STUCK。`waited` は前の持ち主を待って取れた印、`error` は仕組みを使えなかった理由。"""

    def __init__(self, status: str, *, waited: bool = False, error: str | None = None) -> None:
        self.status, self.waited, self.error = status, waited, error
        self._file_lock: Lock | None = None
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._state = threading.Lock()  # 下の状態を守る錠
        self._accepting = False
        self._wanted = False  # 頼まれたが、窓がまだ画面に無い
        self._pending = False  # 画面の係へ頼んで、まだ実行されていない
        self._window: Any = None
        self._visible = False  # 窓が画面に出た（窓の部品の印は、出た知らせより後に立つので、自分で持つ）
        self._raiser: Callable[[Any], Any] = raise_window
        self._log: Callable[..., None] | None = None

    def listen(self, root: Path, poll_sec: float, request_sec: float) -> None:
        """持ち主が、頼みを受け始める。できなければ OSError か RuntimeError（鍵は持ったまま・待ち受けは残さない）。"""
        key, reply = secrets.token_hex(TOKEN_BYTES), secrets.token_hex(TOKEN_BYTES)
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            server.bind((LOCALHOST, 0))
            server.listen()
            self._server, self._accepting = server, True
            thread = threading.Thread(target=self._serve, args=(server, key.encode(), reply.encode(), poll_sec, request_sec),
                                      daemon=True, name="app-single")
            thread.start()
            self._thread = thread  # 起こせた係だけを覚える（`release` が終わりを待つ）
            text = json.dumps({"pid": os.getpid(), "port": server.getsockname()[1], "key": key, "reply": reply})
            path = endpoint_path(root)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(text, encoding="utf-8")
            try:
                os.replace(temporary, path)
            except PermissionError:
                # 2 つ目が読んでいる最中は置き換えられないので、そのまま書く（読みかけは形か reply が合わず、読み直される）
                path.write_text(text, encoding="utf-8")
                temporary.unlink(missing_ok=True)
        except BaseException:
            self.stop()
            server.close()
            raise

    def _serve(self, server: socket.socket, key: bytes, reply: bytes, poll_sec: float, request_sec: float) -> None:
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                with self._state:
                    if not self._accepting:
                        return
                time.sleep(poll_sec)
                continue
            try:  # 黙った相手・遅い相手が、ほかの頼みを待たせないように、1 本ずつ別の係
                threading.Thread(target=self._answer, args=(connection, key, reply, request_sec),
                                 daemon=True, name="app-single-request").start()
            except RuntimeError:
                connection.close()

    def _answer(self, connection: socket.socket, key: bytes, reply: bytes, request_sec: float) -> None:
        deadline = time.monotonic() + request_sec

        def receive(size: int) -> bytes:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            connection.settimeout(left)
            return connection.recv(size)

        with connection:
            try:
                data = b""
                while len(data) <= len(key):
                    chunk = receive(len(key) + 1 - len(data))
                    if not chunk:
                        break
                    data += chunk
                if not hmac.compare_digest(data, key):
                    if len(data) > len(key):  # 残りを読まずに閉じると、相手には異常な切れ方に見える
                        connection.shutdown(socket.SHUT_WR)
                        while receive(DISCARD_CHUNK):
                            pass
                    return
                with self._state:
                    if not self._accepting:
                        return
                    connection.sendall(reply)
            except OSError:
                return
        self._request_raise()

    def _request_raise(self) -> None:
        """前に出るように、画面の係へ頼む。重なった頼みは 1 回にまとめる。"""
        with self._state:
            if self._window is None or not self._visible:
                self._wanted = True
                return
        self._post()

    def _on_shown(self) -> None:
        with self._state:
            self._visible = True
            wanted, self._wanted = self._wanted, False
        if wanted:
            self._post()

    def _post(self) -> None:
        with self._state:
            if not self._accepting or self._pending or self._window is None:
                return
            self._pending = True
            window = self._window
        try:
            post_to_window(window, self._raise_on_window)
        except Exception as e:  # noqa: BLE001  前に出せなくても、起動や再生は壊さない
            with self._state:
                self._pending = False
            self._note("single_unavailable", error=repr(e))

    def _raise_on_window(self) -> None:
        """画面の係の中で実行する。閉じ始めていれば何もしない。"""
        with self._state:
            self._pending = False
            if not self._accepting:
                return
            window, raiser = self._window, self._raiser
        try:
            ok = raiser(window)
        except Exception as e:  # noqa: BLE001
            self._note("single_unavailable", error=repr(e))
            return
        self._note("single_raised", ok=bool(ok))

    def _note(self, event: str, **fields: Any) -> None:  # noqa: ANN401
        try:
            if self._log is not None:
                self._log(event, **fields)
        except Exception:  # noqa: BLE001  記録の失敗を、画面の係へ漏らさない
            pass

    def attach(self, window: Any, raiser: Callable[[Any], Any] | None, log: Callable[..., None]) -> None:  # noqa: ANN401
        """作った窓を渡す。閉じ始めたら、頼みを受けるのをやめる。"""
        with self._state:
            self._window, self._log = window, log
            self._raiser = raiser or raise_window
        closing = getattr(window.events, "closing", None)
        if closing is not None:  # 本物の窓は必ず持つ。持たない模型は、窓が消えた後の stop で止まる
            closing += self.stop
        shown = getattr(window.events, "shown", None)
        if shown is not None:
            shown += self._on_shown
        if shown is None or shown.is_set():  # 知らせを持たない模型・もう出ている窓
            self._on_shown()

    def stop(self) -> None:
        """頼みを受けるのをやめて、待ち受けを閉じる（何回呼んでもよい。閉じる知らせの受け口なので、何も返さない）。鍵は持ったまま。"""
        with self._state:
            if not self._accepting:
                return
            self._accepting = False
            self._server.close()

    def release(self, join_sec: float) -> None:
        """待ち受けを閉じて、鍵を放す（製品では親が先に終わるので、ここへは来ない）。"""
        self.stop()
        if self._thread is not None:
            self._thread.join(join_sec)
        if self._file_lock is not None:
            self._file_lock.close()
            self._file_lock = None


def claim(root: Path, wait_sec: float, poll_sec: float, request_sec: float) -> Instance:
    """この書く根の持ち主になれるかを決める。持ち主が受け取れば SECOND、受け取らずに終われば待って OWNER、
    wait_sec たっても受け取りも終わりもしなければ STUCK。一度も「使用中」と出ないまま鍵を調べられなければ、
    `error` 付きの OWNER（今までどおり起こす）。`request_sec` は、持ち主が 1 つの頼みに使う時間の上限。"""
    if sys.platform != "win32":
        return Instance(OWNER)
    path = lock_path(root)
    deadline = time.monotonic() + wait_sec
    reply_wait = poll_sec  # 返事の待ち。返事が遅い持ち主には、倍々で延ばす（つなぐ待ちは延ばさない。鍵の見直しが遅れるため）
    busy = False
    while True:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            file_lock = open_lock(path)
        except OSError as e:
            if not busy:
                return Instance(OWNER, error=repr(e))
        else:
            if file_lock is not None:
                break
            busy = True
        left = deadline - time.monotonic()
        if left <= 0:
            return Instance(STUCK)
        answer = _ask(endpoint_path(root), min(poll_sec, left), min(reply_wait, left))
        if answer == ACCEPTED:
            return Instance(SECOND)
        if answer == SLOW:
            reply_wait *= BACKOFF
        time.sleep(poll_sec)
    instance = Instance(OWNER, waited=busy)
    instance._file_lock = file_lock
    try:
        instance.listen(root, poll_sec, request_sec)
    except (OSError, RuntimeError) as e:  # RuntimeError: 係を起こせない
        instance.error = repr(e)
    return instance
