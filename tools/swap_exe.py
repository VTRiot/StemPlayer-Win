"""動いている StemPlayer を新しい exe に入れ替えて、前の画面に戻す 1 つの命令。

    python tools/swap_exe.py                       置き場（dist\\StemPlayer）の exe から起きた StemPlayer を、閉じて・作り直して・前の画面で起こす
    python tools/swap_exe.py --no-build            作る所を飛ばす（閉じて起こし直すだけ。窓の確かめの台本が使う）
    python tools/swap_exe.py --dist D --data-root R   置き場の親・画面を読んで起こす exe へ渡す書く根を替える（台本・試験用。既定が本番）

使う時（E13）: 利用者が操作していない時（離席の列）にだけ回す。読み取りから閉じる合図までの間（ミリ秒〜数十ミリ秒）に利用者が分離を押した場合は、
守らない（その分離は、通常の後始末で止まる。進行中の 1 回が消えるだけで、残る結果やファイルは壊れない）。

順番: 相手を見つける（build_exe.find_running）→ 画面を読み取る（記録 app_events.jsonl と meta.json）→ 止まる場合は止まる →
閉じる直前にもう 1 度読み取る（下の「止まる場合の判定」を、同じ表で）→ 2 回の読み取りの比べ → ふつうに閉じる（窓へ WM_CLOSE。× と同じ。後始末が走る）→
終わったのを確かめる → 作る（build_exe.main）→ 前の画面で起こす（R は --restore <結果のフォルダ>・S は --open <曲>・A は何も渡さない）→
起きたのを記録で確かめる。

止まる場合の判定（上から順に当て、最初に当たった行で止まる。閉じる前の 2 回の読み取りの両方で、同じ表を使う）:
    順 1  置き場の exe から起きた物が 0 本 → 初回の読み取りなら、--no-build は何もしない（終了 0）・ビルドありは作るだけ（終了はビルドの戻り値。0 か 4 など）。
          2 回目の読み取りで 0 本になっていたら（相手が消えた）、作らず・閉じずに止まる（終了 5。下の「2 回目の読み取り」）
    順 2  パスが読めない同じ名前の物が居る → 止まる。終了 3
    順 3  書く根が決まらない／記録が読めない／最後の app_start が無い・その番号が読めない／最後の app_start より後ろに読めない行（JSON でない・
          辞書でない）が在る／to が知らない値／window_closed か shutdown が在る／自己試験の起動（selftest_open が在る）→ 止まる。終了 8
    順 4  記録の最後の起動の番号が、動いている物に居ない → 止まる。終了 8
    順 5  本体の子孫を調べられなかった（本体が見えない・列挙の失敗・子の名前が取れない。調べる前に消えた事が確かな子〔その番号がもう無い〕だけは数えない）→ 止まる。終了 8
    順 6  本体でも子孫でもない物が、置き場の exe から起きている → 止まる。終了 3
    順 7  状態が B・C・D・G → 止まる。終了 5
    順 8  分離の子（置き場の exe の子孫）か ffmpeg（子孫）が居る → 止まる。終了 5
    順 9  どれにも当たらない（状態 A・S・R）→ 進む
2 回目の読み取りは、1 回目と「本体の番号・本体の開始時刻・起動の時刻（記録の app_start）・状態・ジョブの番号・曲・起こす引数（種類・引数・R の結果の曲・曲なしにした理由 note）」の
全部が同じときだけ進む。違えば 5（相手が消えていた場合を含む）。
閉じた後: 本体が終わったかは、閉じる前に確かめた同じ処理（番号と開始時刻）で見る。確かめられないときは「終わっていない」側に倒す（6）。
その後、置き場の exe から起きた物が 0 本でなければ 6。
起こした後: 記録の、起こす直前に測った大きさより後ろに足された行だけを見る（起こす前から在った行＝古い起動の行は、番号や時刻が同じでも見ない。記録の世代交代で
ファイルが測った大きさより小さくなっていたら、頭から見る）。その中に、起こした番号と同じ番号の app_start が出て、その後ろに、別の app_start・window_closed・shutdown・
app_error・window_start_error・読めない行を挟まずに window_loaded（画面の読み込みが済んだ印。製品が app/main.py の start_hook で書く）が出るのを待つ。window_open は証拠にしない
（窓を出す前に書く行）。番号と時刻の文字での見分けは使わない。出なければ 7。起きていても 7 になる場合（確かめられない。止まる側）: 記録の世代交代で、起こした番号の
app_start が前の世代へ移った（app_start と window_loaded の間に起きた）・製品が画面の読み込みを待ち切れなかった（window_loaded を書かない）・読めない行が挟まった。

守らない場合（E13・E14）:
  - 読み取りから閉じる合図までの間に、利用者が分離を押した場合（E13）。2 回目の読み取りより後に始まった分離は見えない
  - 記録の行が書かれなかった場合（E14。製品の記録は、書き込みに失敗しても止めない作り）。見分けられない。見える範囲（最後の app_start より後ろの読めない行）だけを
    「読み取れない」で止める。分離中かどうかは、記録のほかに、分離の子と ffmpeg が居るかでも見る（二重）。両方をすり抜けるのは、E13 と同じ瞬間と、
    済んだ結果の控えから始めた読み込み中（E17。cache_hit の行が書かれず、子のいない D が続く場合。記録は S のままに見え、子も居ないので、読み込み中に閉じうる）。後者も E14 の「守らない」に入る
  - 置き場の外にある ffmpeg・本体の子孫に見えない物。記録の世代交代で最後の app_start が消えた場合は、8 で止まる（安全側）
  - 結果のフォルダの名前は、製品が作る job<番号> と、製品が書く絶対のパスの曲を前提にする（製品の検査と同じ。大文字小文字だけ違う名前・ジャンクションは範囲の外。
    --open の後で曲が消えた場合・アクセスの誤りも範囲の外。命令は直前に実在を見ている）
  - 起こした窓が --restore を断った場合（製品の記録 restore_rejected）。命令は断られた事に気付かない（終了コードは、起きたのを確かめられれば 0、確かめられなければ 7。断られた事では変わらない）。launched_with は「渡そうとした引数の種類」で、画面が戻った証拠ではない
  - 起こした StemPlayer が、命令と親が終わった後も生き続けるか（E10）。束から抜ける指定を付けて起こす（断られたときだけ、付けずにもう 1 度起こし、警告を出す）。抜けられたかは命令からは分からない（外から見る。E16）

戻る物は 3 つだけ（A 曲なし・S 曲を選んだ所・R 分離が済んだ所）。戻らない物: 再生の位置・再生中か・パートごとの音量とミュート・全体の音量。
010 の版が相手の S は、曲が記録に無いので、曲なしで起きる（理由は命令の出力に出る。製品の記録 app_events.jsonl には、命令は書かない。E15）。

終了コード（これだけ。番号は README と試験が同じ値を見る。「閉じた」は、命令がその相手へ閉じる合図を送り、終わったのを確かめた事）:
  0  入れ替えた（動いていなければ、作っただけ。--no-build で動いていなければ、何もしない）。入れ替えたとき、前の版は閉じてあり、作ってあり（--no-build を除く）、起こしてある。
     動いていなくて作っただけのときは、閉じた物も起こした物も無い
  2  使い方の誤り（引数。argparse が返すので SWAP_RESULT は出ない。--help も出ない）、または --no-build なのに置き場に exe が無い（相手が居るとき。閉じず・作らず止まる）
  3  見分けられない物が居た（パスが読めない同じ名前・本体でも子孫でもない物）。閉じる前の判定で出たなら、閉じず・作らず止まった。作る命令が、閉じた後に 3 を返したときは、
     前の版は閉じてあり、作っていない（build_exe と同じ値）。動いていなくて作るだけの道で、作る命令が 3 を返したとき（作る命令の側の見直しで、動いている物が見つかった）は、
     閉じた物は無く、作っていない
  4  作れなかった（build_exe と同じ値）。相手が居て閉じた後なら、前の版は閉じてある。動いていなくて作るだけの道（初回の読み取りで相手なし）で 4 のときは、閉じた物は無い
     （閉じる操作をしていない）。どちらも、置き場の exe は壊れているかもしれない。何も戻さない・何も起こさない
  5  作業中（B 分離中・C 中止中・D 読み込み中・G 操作不能、分離の子・ffmpeg が居る、または 2 回の読み取りの間に相手の画面が変わった・相手が消えた）で、閉じず・作らず止まった（待たない）
  6  閉じられなかった（窓が見つからない・時間内に終わったと確かめられない・閉じた後に置き場の exe から起きた物が残る）。作っていない。無理に終わらせない。窓が見つからない・
     時間切れのとき、前の版が開いているとは断定できない（窓が見つからない間に相手が終わった場合・生きているか確認できない場合がある。合図が後から効いて閉じる事もある）。
     残ったときは、本体は閉じてある
  7  起こせない・起きたのが確かめられなかった（記録に、起こした番号の app_start の後ろに、別の起動・終了・エラーの行・読めない行を挟まずに window_loaded が時間内に出ない。
     世代交代で app_start が前の世代へ移った場合・製品が読み込みを待ち切れなかった場合を含む）。前の版は閉じてあり、作ってある（--no-build を除く）
  8  相手の画面が読み取れない（記録が読めない・app_start が無い・番号が動いている物と合わない・閉じている途中・状態が分からない・子孫を調べられない）。閉じず・作らず止まった
最後に、機械が読む 1 行（`SWAP_RESULT {JSON}`）を標準出力へ出す（引数の誤りと --help のときだけは出ない）。項目: exit・outcome・（入れ替えたとき）closed_pid・launched_pid・breakaway・
launched_with（渡そうとした引数の種類: restore・open・none。起こせなかったとき〔launch_failed〕は、実際には渡せていない。画面が戻った証拠ではない）・
note（曲なしで起こした理由。無ければ空）・state。outcome の名前の 1 つ start_not_confirmed は、起きたと確かめられなかった（終了 7）。

この命令は、利用者が使っている本物の StemPlayer を閉じる唯一の道具。分からないときは触らずに止まる。強制終了の道・戻す仕組み・逃げ先は作らない。
作る命令（tools/build_exe.py）は、動いている物を終わらせない・何も消さない約束のまま。終わらせるのは、この命令だけ。
書く根の決め方は tools/stemplayer_exe.py の decide_data_root を呼ぶ（書き写さない）。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

REPO = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
for _p in (str(REPO), str(TOOLS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import build_exe  # noqa: E402
import stemplayer_exe  # noqa: E402
from app import jobs as app_jobs  # noqa: E402
from app import main as app_main  # noqa: E402
from stemcore import config  # noqa: E402

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_RUNNING = build_exe.EXIT_RUNNING             # 3
EXIT_BUILD_FAILED = build_exe.EXIT_BUILD_FAILED   # 4
EXIT_BUSY = 5
EXIT_NOT_CLOSED = 6
EXIT_NOT_STARTED = 7
EXIT_UNREADABLE = 8

BUSY_STATES = (app_jobs.STATE_B, app_jobs.STATE_C, app_jobs.STATE_D, app_jobs.STATE_G)
ALL_STATES = (app_jobs.STATE_A, app_jobs.STATE_S, *BUSY_STATES, app_jobs.STATE_R)
FFMPEG_PREFIX = "ffmpeg"          # 子孫のうち、これで始まる名前の物を ffmpeg とみなす（分離の途中の印）
RESULT_PREFIX = "SWAP_RESULT "    # 最後の 1 行の頭（機械が読む）
# 起こした番号の起動の途中で、起動を終わらせる行（別の app_start は new_start_seen が別に扱う）。この後ろに window_loaded が出ても、その起動の表示とは言えない
START_BREAKERS = ("window_closed", "shutdown", "app_error", "window_start_error")
DETACHED_FLAGS = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
ERROR_ACCESS_DENIED = 5           # 【根拠】Win32 の定め。束（Job Object）が抜けを許さないとき、CREATE_BREAKAWAY_FROM_JOB の起動はこれで断られる
WM_CLOSE = 0x0010                 # 【根拠】Win32 の定め（× と同じ。_work/m7exe/m7exe_window_common.py の手本と同じ）


class InspectError(Exception):
    """本体や子孫を調べられなかった（順 5）。分からないので、触らずに止まる。"""


# ---------------------------------------------------------------------- 画面の読み取り（記録の再生）
@dataclass
class Screen:
    """相手（いま動いている StemPlayer の本体）の、最後の起動の画面。読めなければ ok=False と reason。"""
    ok: bool
    reason: str | None = None
    pid: int | None = None
    state: str | None = None
    job: int | None = None
    song: str | None = None      # S のとき、記録 select_accepted の path（010 の版には無い）。A に戻ったら（to が A・load_timeout）忘れる
    app_start_t: str | None = None


def load_events(path: Path) -> list[dict | None]:
    """記録（1 行 1 件の JSON）を全部読む。1 行につき 1 要素。読めない行は None（位置を保つ）。
    行の境目は製品が書く改行 `\\n` だけ（行末の `\\r` は外す）。str.splitlines は使わない（JSON の文字列の中に生で出る U+2028・U+2029 も改行とみなして、
    正しい 1 行を分断するため）。ファイルの最後の改行の後ろの空は、行ではない。
    読めない行: 1 行ずつ厳しく UTF-8 として読めない・空白だけ・JSON でない・辞書でない。どこにあっても黙って捨てると、状態を替える行を見落とす（順 3）。
    ファイルが読めなければ OSError。"""
    return parse_events(path.read_bytes())


def log_size(path: Path) -> int:
    """記録のファイルの、いまの大きさ（バイト）。無い・読めないときは 0（＝頭から読む）。起こす直前に測って、起こした後は、ここより後ろに足された行だけを読む。"""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def load_events_after(path: Path, mark: int) -> list[dict | None]:
    """記録の、`mark` バイトより後ろに足された行だけを読む（`load_events` と同じ読み方）。起こす前から在った行（古い起動の行）を、番号や時刻で見分けずに外すため。
    ファイルが `mark` より小さくなっていたら（記録の世代交代で、新しいファイルに替わった）、頭から全部読む（新しいファイルの行は、全部が替わった後に書かれた物）。
    世代交代の後に、新しいファイルが `mark` より大きく育った場合は、頭の行を取りこぼす（起きていても「確かめられない」になる側。世代交代は記録が設定の上限に
    達した時だけで、起こしてから待つ間に上限ぶんを書く事は無い、として承知）。ファイルが読めなければ OSError。"""
    data = path.read_bytes()
    return parse_events(data[mark:] if 0 <= mark <= len(data) else data)


def parse_events(data: bytes) -> list[dict | None]:
    """記録のバイトの並びを、1 行 1 要素に読む（`load_events` の説明のとおり）。"""
    out: list[dict | None] = []
    lines = data.split(b"\n")
    if lines[-1] == b"":      # 最後の改行の後ろの空（空のファイルも）は、行ではない
        lines.pop()
    for raw in lines:
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        try:
            text = raw.decode("utf-8")      # 厳しく読む（置き換えない）。読めなければ UnicodeDecodeError（ValueError の仲間）
            if not text.strip():
                out.append(None)
                continue
            e = json.loads(text)
        except (ValueError, RecursionError):
            out.append(None)
            continue
        out.append(e if isinstance(e, dict) else None)
    return out


def _int(v: Any) -> int | None:  # noqa: ANN401
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def read_screen(events: list[dict | None]) -> Screen:
    """最後の app_start より後ろを再生して、最後に状態を替えた行で決める（順 3 の読み取れない場合は ok=False）。

    select_accepted→S（path があれば曲）／job_start→B／state・outcome・load_report の to／restore_result ok・cache_hit→D／load_timeout→A／何も無ければ A。
    状態が A に戻ったとき（to が A・load_timeout）は、曲とジョブを忘れる（前の曲・ジョブを A のまま持ち越さない）。
    読み取れない（順 3）: app_start が無い・番号が読めない／app_start より後ろに読めない行／to が知らない値／window_closed・shutdown（閉じている途中）／selftest_open（自己試験の起動）。"""
    idx = max((i for i, e in enumerate(events) if e is not None and e.get("event") == "app_start"), default=None)
    if idx is None:
        return Screen(False, "no_app_start")
    start = events[idx]
    assert start is not None
    pid = _int(start.get("pid"))
    if pid is None:
        return Screen(False, "bad_pid")
    state, job, song = app_jobs.STATE_A, None, None
    for e in events[idx + 1:]:
        if e is None:
            return Screen(False, "unreadable_line", pid=pid)
        ev = e.get("event")
        if ev in ("window_closed", "shutdown"):
            return Screen(False, "closing", pid=pid)
        if ev == "selftest_open":
            return Screen(False, "selftest", pid=pid)
        if ev == "select_accepted":
            state, job = app_jobs.STATE_S, None
            song = e.get("path") if isinstance(e.get("path"), str) else None
        elif ev == "job_start":
            state, job = app_jobs.STATE_B, _int(e.get("job"))
        elif ev in ("state", "outcome", "load_report"):
            to = e.get("to")
            if to not in ALL_STATES:
                return Screen(False, "unknown_state", pid=pid)
            state = to
            job = _int(e.get("job")) if _int(e.get("job")) is not None else job
            if state == app_jobs.STATE_A:
                job, song = None, None
        elif (ev == "restore_result" and e.get("ok") is True) or ev == "cache_hit":
            # cache_hit: 済んだ結果の控えから始めた（子を起こさずに D）。job_start・state の行は出ない
            state, job = app_jobs.STATE_D, _int(e.get("job"))
        elif ev == "load_timeout":
            state, job, song = app_jobs.STATE_A, None, None
    return Screen(True, pid=pid, state=state, job=job, song=song, app_start_t=str(start.get("t")))


def check_result(stems_root: Path, job: int | None) -> tuple[Path, str] | str:
    """R の前の画面を戻せるか。戻せれば (結果のフォルダ, 曲のパス)、戻せなければ理由の文字列。
    製品の restore_result と同じ検査（meta.json の番号・フォルダの名前 job<番号>・曲の実在・validate_result）を、命令の側で先に行う（起動を無駄に失敗させない）。
    前提（[10]。範囲の外）: フォルダは製品が作る `job<番号>`、曲のパスは製品が書く絶対のパス。製品は解決後の親とフォルダ名を照合するが、この検査は
    `stems_root / job<番号>` をそのまま見る。大文字小文字だけ違う名前・ジャンクションは見分けない。アクセスの誤りで is_file が例外を出したときは、そのまま上がる（閉じる前なので、触らずに止まる）。"""
    if job is None or job < 1:
        return "job_unknown"
    d = stems_root / f"job{job}"
    if not d.is_dir():
        return "no_folder"
    try:
        meta = json.loads((d / app_jobs.META_NAME).read_text(encoding="utf-8"))
        meta_job, song = meta["job"], Path(meta["source"]["path"])
        if isinstance(meta_job, bool) or not isinstance(meta_job, int):
            raise TypeError("job is not int")
    except (OSError, ValueError, KeyError, TypeError):
        return "meta_unreadable"
    if meta_job != job:
        return "invalid"
    if not song.is_file():
        return "song_missing"
    if app_jobs.validate_result(app_jobs.JobRecord(job=job, in_path=song, out_dir=d)) is not None:
        return "invalid"
    return d, str(song)


# ---------------------------------------------------------------------- 本物の部品（試験は偽物に差し替える）
def real_started_at(pid: int, process: Callable[[int], psutil.Process] = psutil.Process) -> float:
    """本体の開始時刻（プロセスの同一性。番号の使い回しと見分ける）。見えなければ InspectError（順 5。本体が見えない）。"""
    try:
        return process(pid).create_time()
    except psutil.Error as e:
        raise InspectError(f"本体（番号 {pid}）が見えない（{type(e).__name__}）") from e


def real_children(pid: int, process: Callable[[int], psutil.Process] = psutil.Process,
                  exists: Callable[[int], bool] = psutil.pid_exists) -> list[dict]:
    """本体の子孫（番号と名前）。調べられなければ InspectError（順 5。空を返さない）。
    列挙の失敗・子の名前が取れない（権限など）は InspectError。調べる前に消えた事が確かな子（NoSuchProcess で、その番号がもう無い）だけは数えない。"""
    try:
        kids = process(pid).children(recursive=True)
    except psutil.Error as e:
        raise InspectError(f"本体（番号 {pid}）の子孫を列挙できない（{type(e).__name__}）") from e
    out: list[dict] = []
    for c in kids:
        try:
            out.append({"pid": c.pid, "name": c.name()})
        except psutil.Error as e:
            if isinstance(e, psutil.NoSuchProcess) and not exists(c.pid):
                continue
            raise InspectError(f"子（番号 {c.pid}）の名前が取れない（{type(e).__name__}）") from e
    return out


def is_main_window_title(text: str, title: str) -> bool:
    """閉じる窓の題か。ふつうの窓の題は「名前」か「名前 バージョン」（app/main.py の window_title）。自己試験の印で終わる題（[11]）と、
    名前に続く字が空白でない題（別の物）は除く。ファイルを選ぶ窓などの、利用者の操作の途中の窓へは送らない。"""
    if text != title and not text.startswith(title + " "):
        return False
    return not text.endswith(app_main.SELFTEST_TITLE_SUFFIX)


def real_close_window(pid: int, title: str) -> int:
    """本体 pid が持つ、見える最上位の窓のうち、題が is_main_window_title に当たる物へ WM_CLOSE を送る（× と同じ）。送った数を返す。
    題の全部を取って比べる。題で絞るのは、ファイルを選ぶ窓・自己試験の窓などの、利用者の操作の途中の窓へは送らないため。"""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc_t, wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    sent: list[int] = []

    def visit(hwnd, _lparam):  # noqa: ANN001, ANN202
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd) + 1   # 終端の 1 字を足す
            buf = ctypes.create_unicode_buffer(n)
            user32.GetWindowTextW(hwnd, buf, n)
            if is_main_window_title(buf.value, title) and user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
                sent.append(int(hwnd))
        return True

    user32.EnumWindows(proc_t(visit), 0)
    return len(sent)


def real_is_alive(pid: int, started: float, process: Callable[[int], psutil.Process] = psutil.Process) -> bool:
    """閉じる前に確かめた本体（番号と開始時刻）が、まだ動いているか。同じ番号でも開始時刻が違えば、別の物（元の本体は終わった）。
    確かめられないとき（権限など）は「動いている」側に倒す（終わったと決めない）。"""
    try:
        p = process(pid)
        if p.create_time() != started:
            return False
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def real_launch(exe: Path, argv: list[str], env: dict[str, str] | None, cwd: Path) -> "Launched":
    """新しい StemPlayer を、この命令（と、その親）が終わっても生き続けるよう努める形で起こす（抜けられたかは命令からは分からない。下）。待たない。

    切り離し: DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP（親の端末・Ctrl+C から離す）と、束（Job Object）から抜ける CREATE_BREAKAWAY_FROM_JOB。
    実測（報告書「E10」）: 束が BREAKAWAY_OK か SILENT_BREAKAWAY_OK を持つときは抜けて、束が閉じられても生き残る。どちらも持たない束では、指定は
    断られもせず・抜けもしない（子は束の中のまま、束を閉じると終わる）。束の持ち物は、入れ子のとき、この命令の側から確かに読めない（NULL の問い合わせは
    いちばん外の束を返す）ので、抜けられたかは起こす前にも後にも分からない。生き残るかは、離席の列の仕事が終わった後に外から見る（E16）。
    指定が ERROR_ACCESS_DENIED で断られたとき（束が 1 段で、抜けを許さない場合の定めの動き。未検証）だけ、指定なしでもう 1 度起こし、breakaway=False で返す
    （この道では、束を閉じられると新しい窓も片付けられうる。run が警告を出す）。それ以外の OSError はそのまま上げる（起こせなかった。終了 7）。"""
    kw: dict[str, Any] = dict(env=env, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    try:
        p = subprocess.Popen([str(exe), *argv], creationflags=DETACHED_FLAGS | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
        return Launched(p.pid, True)
    except OSError as e:
        if getattr(e, "winerror", None) != ERROR_ACCESS_DENIED:
            raise
    p = subprocess.Popen([str(exe), *argv], creationflags=DETACHED_FLAGS, **kw)
    return Launched(p.pid, False)


@dataclass
class Launched:
    pid: int
    breakaway: bool   # 束から抜ける指定を付けて起こせたか（True は「指定が通った」で、抜けた証明ではない。False は、指定を断られて、付けずに起こした）


@dataclass
class Deps:
    """外とのやり取りを、渡せる関数にまとめた物（試験が偽物に替える）。"""
    find: Callable[[Path], list[dict]] = build_exe.find_running
    read_events: Callable[[Path], list[dict | None]] = load_events
    log_size: Callable[[Path], int] = log_size
    read_events_after: Callable[[Path, int], list[dict | None]] = load_events_after
    started_at: Callable[[int], float] = real_started_at
    children_of: Callable[[int], list[dict]] = real_children
    close_window: Callable[[int, str], int] = real_close_window
    is_alive: Callable[[int, float], bool] = real_is_alive
    build: Callable[[list[str]], int] = build_exe.main
    launch: Callable[[Path, list[str], dict[str, str] | None, Path], Launched] = real_launch
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


# ---------------------------------------------------------------------- 判断
@dataclass
class Plan:
    kind: str                       # "none"（何も渡さない）・"open"・"restore"（SWAP_RESULT の launched_with）
    args: list[str] = field(default_factory=list)
    note: str | None = None         # 曲なしで起こす理由（命令の出力に書く。製品の記録には書かない。E15）
    song: str | None = None         # 戻す曲: R は check_result が返した曲（結果の meta.json の由来）・S は記録の曲。曲なしで起こすときは None


@dataclass
class Assessment:
    code: int | None                # None なら進んでよい。数なら、その終了コードで止まる
    outcome: str                    # 機械が読む短い名前
    message: str = ""
    screen: Screen | None = None
    plan: Plan | None = None
    running: list[dict] = field(default_factory=list)
    started: float | None = None    # 本体の開始時刻（順 5 で確かめた。閉じた後の「終わったか」に使う）


def stop(code: int, outcome: str, message: str, screen: Screen | None = None, running: list[dict] | None = None) -> Assessment:
    return Assessment(code, outcome, message, screen, None, running or [])


def paths(root: Path) -> tuple[Path, Path]:
    """(記録のファイル, 結果の置き場)。名前は設定から（書く根は呼び側が decide_data_root で決める）。"""
    cfg = config.load()
    return root / cfg["separate"]["logs_dir"] / cfg["app"]["log_file"], root / cfg["app"]["stems_dir"]


def assess(out_dir: Path, root: Path | None, deps: Deps) -> Assessment:
    """相手を見つけて、画面を読み取り、止まる場合を「止まる場合の判定」の順 1〜9 で決める。何も閉じない・作らない・書かない。"""
    # 順 1: 置き場の exe から起きた物が 0 本 → 作るだけ
    running = deps.find(out_dir)
    if not running:
        return Assessment(None, "nothing_running")
    # 順 2: パスが読めない同じ名前の物 → 3
    unnamed = [r for r in running if r["exe"] is None]
    if unnamed:
        return stop(EXIT_RUNNING, "unidentified", "パスが読めない同じ名前の物が居る。見分けられないので、閉じず・作らずに止まる: "
                    + ", ".join(f"番号 {r['pid']}" for r in unnamed), running=running)
    # 順 3: 書く根・記録・最後の app_start・読めない行・知らない状態・閉じている途中・自己試験 → 8
    if root is None:
        return stop(EXIT_UNREADABLE, "unreadable:data_root", "書く根が決まらない。相手の画面が読み取れないので、閉じず・作らずに止まる", running=running)
    log_path, stems_root = paths(root)
    try:
        screen = read_screen(deps.read_events(log_path))
    except OSError as e:
        screen = Screen(False, f"log_unreadable:{type(e).__name__}")
    if not screen.ok:
        return stop(EXIT_UNREADABLE, f"unreadable:{screen.reason}", f"相手の画面が読み取れない（{screen.reason}。記録 {log_path}）。分からないので、閉じず・作らずに止まる",
                    screen, running)
    # 順 4: 記録の最後の起動の番号が、動いている物に居ない → 8
    pids = {r["pid"] for r in running}
    if screen.pid not in pids:
        return stop(EXIT_UNREADABLE, "unreadable:pid_mismatch", f"記録の最後の起動（番号 {screen.pid}）が、動いている物（{sorted(pids)}）に居ない。"
                    "別の起動の記録かもしれない。分からないので、閉じず・作らずに止まる", screen, running)
    # 順 5: 本体の子孫を調べられなかった → 8（調べられないのを「子孫 0 本」にしない）
    try:
        started = deps.started_at(screen.pid)
        descendants = deps.children_of(screen.pid)
    except InspectError as e:
        return stop(EXIT_UNREADABLE, "unreadable:descendants", f"本体の子孫を調べられない（{e}）。分からないので、閉じず・作らずに止まる", screen, running)
    # 順 6: 本体でも子孫でもない物 → 3
    desc_pids = {c["pid"] for c in descendants}
    stray = [r for r in running if r["pid"] != screen.pid and r["pid"] not in desc_pids]
    if stray:
        return stop(EXIT_RUNNING, "stray", "本体でも、その子孫でもない物が居る。見分けられないので、閉じず・作らずに止まる: "
                    + ", ".join(f"番号 {r['pid']}" for r in stray), screen, running)
    # 順 7: 状態が B・C・D・G → 5
    if screen.state in BUSY_STATES:
        return stop(EXIT_BUSY, f"busy:{screen.state}", f"相手は作業中（状態 {screen.state}）。終わらせず・作らずに止まる（待たない）。終わってから回し直してください", screen, running)
    # 順 8: 分離の子（置き場の exe の子孫）か ffmpeg（子孫）→ 5
    kids = [r["pid"] for r in running if r["pid"] != screen.pid] + [c["pid"] for c in descendants if c["name"].lower().startswith(FFMPEG_PREFIX)]
    if kids:
        return stop(EXIT_BUSY, "busy:children", f"分離の子か ffmpeg が居る（番号 {sorted(set(kids))}）。終わらせず・作らずに止まる（待たない）", screen, running)
    # 順 9: どれにも当たらない（A・S・R）→ 進む
    return Assessment(None, "ok", screen=screen, plan=make_plan(screen, stems_root), running=running, started=started)


def make_plan(screen: Screen, stems_root: Path) -> Plan:
    """前の画面で起こす引数。R は --restore（戻せなければ曲なし）・S は --open（曲が分からなければ曲なし）・A は何も渡さない。"""
    if screen.state == app_jobs.STATE_R:
        got = check_result(stems_root, screen.job)
        if isinstance(got, str):
            return Plan("none", note=f"状態は R だが、結果を戻せない（{got}）。曲なしで起こす")
        return Plan("restore", ["--restore", str(got[0])], song=got[1])
    if screen.state == app_jobs.STATE_S:
        if screen.song and Path(screen.song).is_file():
            return Plan("open", ["--open", screen.song], song=screen.song)
        why = "曲の記録なし" if not screen.song else "曲のファイルが無い"
        return Plan("none", note=f"状態は S だが、{why}。曲なしで起こす")
    return Plan("none")


def fingerprint(a: Assessment) -> tuple:
    """2 回の読み取りの比べる物: 本体の番号・本体の開始時刻・起動の時刻（記録の app_start）・状態・ジョブの番号・曲（記録の曲）と、Plan の全部
    （種類・引数・戻す曲・曲なしにした理由 note）。R の曲は記録に無い版があるので、check_result が返した曲（Plan の曲）で比べる。
    note も入れる: 同じ R・同じ番号でも、ファイルの検査結果が変われば（曲が無い・結果が不正）理由が変わり、引数が同じ「なし」でも出力の文が変わる。"""
    assert a.screen is not None and a.plan is not None
    s, p = a.screen, a.plan
    return (s.pid, a.started, s.app_start_t, s.state, s.job, s.song, p.kind, tuple(p.args), p.song, p.note)


# ---------------------------------------------------------------------- 流れ
def wait_until(cond: Callable[[], bool], timeout: float, deps: Deps) -> bool:
    end = deps.clock() + timeout
    while True:
        if cond():
            return True
        if deps.clock() >= end:
            return False
        deps.sleep(config.load()["process"]["poll_sec"])


def finish(code: int, outcome: str, **info: Any) -> int:  # noqa: ANN401
    print(RESULT_PREFIX + json.dumps({"exit": code, "outcome": outcome, **info}, ensure_ascii=False, default=str))
    return code


def new_start_seen(log_path: Path, mark: int, new_pid: int, deps: Deps) -> bool:
    """起こした番号の起動が、画面の表示まで進んだと確かめられたか。
    記録の、起こす直前に測った大きさ（`mark` バイト）より後ろに足された行だけを見る（起こす前から在った行＝古い起動の行は、番号や時刻が同じでも見ない。
    世代交代で新しいファイルに替わっていたら頭から。`load_events_after`）。その中で、起こした番号と同じ番号の app_start の後ろに、
    別の app_start・window_closed・shutdown・app_error・window_start_error・読めない行を挟まずに window_loaded が出たか。window_open は証拠にしない（窓を出す前に書く行）。
    時刻の文字は比べない。読めない行は、挟まっていたら確かめられない側（起きたと言わない）。
    起こした番号の app_start が見える範囲に無いとき（世代交代で前の世代へ移った）は、確かめられないので False。"""
    try:
        events = deps.read_events_after(log_path, mark)
    except OSError:
        return False
    mine = False        # いま、起こした番号の起動の途中（app_start の後ろで、起動を終わらせる行がまだ無い）
    for e in events:
        if e is None:
            mine = False
            continue
        ev = e.get("event")
        if ev == "app_start":
            mine = _int(e.get("pid")) == new_pid
        elif ev in START_BREAKERS:
            mine = False
        elif ev == "window_loaded" and mine:
            return True
    return False


def run(args: argparse.Namespace, deps: Deps) -> int:
    dist = args.dist.resolve()
    out_dir = dist / args.name
    exe = out_dir / f"{args.name}.exe"
    build_argv = ["--dist", str(dist), "--name", args.name]
    root: Path | None = None
    try:
        root = args.data_root.resolve() if args.data_root else stemplayer_exe.decide_data_root()
    except stemplayer_exe.NoDataRootError:
        root = None
    a = assess(out_dir, root, deps)
    if a.code is not None:
        print(a.message, file=sys.stderr)
        return finish(a.code, a.outcome, state=a.screen.state if a.screen else None)
    if a.outcome == "nothing_running":
        if args.no_build:
            print("動いている StemPlayer は居ない。作らない指定（--no-build）なので、何もしない")
            return finish(EXIT_OK, "nothing_to_do")
        print("動いている StemPlayer は居ない。作るだけ（起こさない）")
        rc = deps.build(build_argv)
        return finish(rc, "built_only" if rc == EXIT_OK else f"build_exit_{rc}")
    assert a.screen is not None and a.plan is not None and root is not None and a.started is not None
    if args.no_build and not exe.is_file():
        print(f"作らない指定（--no-build）だが、置き場に exe が無い: {exe}。閉じずに止まる", file=sys.stderr)
        return finish(EXIT_USAGE, "no_exe_for_no_build")
    log_path, _stems = paths(root)
    print(f"相手: 本体 番号 {a.screen.pid}・状態 {a.screen.state}・前の画面で起こす形 {a.plan.kind}" + (f"（{a.plan.note}）" if a.plan.note else ""))
    # 閉じる直前に、もう 1 度読む（同じ表。読んでから閉じるまでの間に、分離が始まっていないか。E13: これより後に始まった分離は守らない）
    b = assess(out_dir, root, deps)
    if b.code is not None:
        print(b.message, file=sys.stderr)
        return finish(b.code, b.outcome, state=b.screen.state if b.screen else None)
    if b.outcome != "ok" or fingerprint(b) != fingerprint(a):
        print("閉じる直前に、相手の状態が変わった（本体の番号・開始時刻・起動の時刻・状態・ジョブ・曲・起こす引数・戻す曲・曲なしにした理由のどれか）。閉じず・作らずに止まる", file=sys.stderr)
        return finish(EXIT_BUSY, "changed_before_close", state=getattr(b.screen, "state", None))
    main_pid, main_started = a.screen.pid, a.started
    title = config.load()["window"]["title"]
    if deps.close_window(main_pid, title) < 1:
        print(f"本体（番号 {main_pid}）の、題が「{title}」の窓が見つからない。無理に終わらせず・作らずに止まる", file=sys.stderr)
        return finish(EXIT_NOT_CLOSED, "window_not_found", state=a.screen.state)
    close_wait = config.load()["swap"]["close_wait_sec"]
    if not wait_until(lambda: not deps.is_alive(main_pid, main_started), close_wait, deps):
        print(f"窓へ閉じる合図を送ったが、{close_wait} 秒たっても本体（番号 {main_pid}）が終わらない（終わったと確かめられない場合を含む）。無理に終わらせず・作らずに止まる"
              "（ファイルを選ぶ窓などが開いているのかもしれない）", file=sys.stderr)
        return finish(EXIT_NOT_CLOSED, "close_timeout", state=a.screen.state)
    left = deps.find(out_dir)
    if left:
        print("閉じた後に、置き場の exe から起きた物が残っている。作らずに止まる: " + ", ".join(f"番号 {r['pid']}" for r in left), file=sys.stderr)
        return finish(EXIT_NOT_CLOSED, "leftover_after_close", left=[r["pid"] for r in left])
    print(f"閉じた（本体 番号 {main_pid}。置き場の exe から起きた物は 0 本）")
    if not args.no_build:
        rc = deps.build(build_argv)
        if rc != EXIT_OK:
            if rc == EXIT_BUILD_FAILED:
                print("作れなかった。前の版は閉じた。置き場の exe は壊れているかもしれない（何も戻さない・何も起こさない）。作り直しは、結果を見て手で行う", file=sys.stderr)
            return finish(rc, f"build_exit_{rc}", closed_pid=main_pid)
    env = None
    if args.data_root:
        env = {**os.environ, stemplayer_exe.ENV_DATA_ROOT: str(root)}
    info = dict(launched_with=a.plan.kind, note=a.plan.note or "")
    mark = deps.log_size(log_path)   # 起こす直前の、記録の大きさ。起こした後は、ここより後ろに足された行だけを見る
    try:
        launched = deps.launch(exe, a.plan.args, env, out_dir)
    except OSError as e:
        print(f"起こせなかった: {type(e).__name__}: {e}", file=sys.stderr)
        return finish(EXIT_NOT_STARTED, "launch_failed", closed_pid=main_pid, **info)
    if not launched.breakaway:
        print("警告: 束（Job Object）から抜ける指定を断られたので、付けずに起こした。この命令を回した側が束を閉じると、新しい窓も片付けられるかもしれない")
    start_wait = config.load()["swap"]["start_wait_sec"]
    if not wait_until(lambda: new_start_seen(log_path, mark, launched.pid, deps), start_wait, deps):
        print(f"起こしたが、{start_wait} 秒たっても、記録に、起こした番号 {launched.pid} の app_start の後ろ（別の起動・終了・エラーの行・読めない行を挟まない所）の window_loaded が出ない。"
              f"起きたと確かめられない（記録の世代交代で app_start が消えた場合を含む）（{log_path}）", file=sys.stderr)
        return finish(EXIT_NOT_STARTED, "start_not_confirmed", closed_pid=main_pid, launched_pid=launched.pid, breakaway=launched.breakaway, **info)
    print(f"入れ替えた: 新しい起動（起こした番号 {launched.pid}）の app_start と、その後の window_loaded（画面の読み込みが済んだ印）を確かめた。"
          f"渡した引数の種類: {a.plan.kind}（画面が戻った証拠ではない）")
    return finish(EXIT_OK, "swapped", closed_pid=main_pid, launched_pid=launched.pid, breakaway=launched.breakaway, state=a.screen.state, **info)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="動いている StemPlayer を新しい exe に入れ替えて、前の画面に戻す。利用者が操作していない時にだけ回す")
    p.add_argument("--dist", type=Path, default=build_exe.DEFAULT_DIST, help="置き場の親（既定: リポジトリの dist）")
    p.add_argument("--name", type=build_exe.plain_name, default=build_exe.DEFAULT_NAME, help="exe の名前（置き場の中のフォルダ名も同じ）")
    p.add_argument("--data-root", type=Path, default=None, help="画面を読む書く根（既定: exe と同じ決め方）。替えたとき、起こす exe にも同じ根を渡す（台本・試験用）")
    p.add_argument("--no-build", action="store_true", help="作る所を飛ばす（閉じて起こし直すだけ）")
    return p.parse_args(argv)


def main(argv: list[str] | None = None, deps: Deps | None = None) -> int:
    return run(parse_args(argv), deps or Deps())


if __name__ == "__main__":
    sys.exit(main())
