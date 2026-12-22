"""README の「exe で使う」の節の、中に書いた名前（作る命令・置き場・環境変数・記録のファイル名・終了コード）が、実物と同じ（010-B3b。条件 15）。

見る物:
- 節の中の、バッククォートで囲んだ名前の全部が、「実物と突き合わせる物」か「見ない物の一覧（NOT_CHECKED）」のどちらかに入っている事
  （README に名前を足すと、この試験が気付いて落ちる。足した名前を、突き合わせるか、見ない物の一覧へ理由つきで足す）
- 作る命令のスクリプトが在る・`requirements.txt` に pyinstaller の版の行がある・`dist\\StemPlayer\\StemPlayer.exe` の文字が build_exe の既定の置き場と名前から組んだ形と同じ・
  `dist\\`・`build\\` が .gitignore に在る・`%LOCALAPPDATA%\\StemPlayer` が入口の ENV_LOCALAPPDATA・APP_DIR_NAME と同じ・
  `STEMPLAYER_DATA_ROOT` が stemcore.config と入口の両方の環境変数名と同じ・記録と結果の置き場と 3 つのファイル名が設定の値と同じ・
  `launch_error.txt` が入口の STARTUP_ERROR_NAME と同じ・節に書いた「終了コード N」の数字が build_exe.EXIT_RUNNING と EXIT_BUILD_FAILED の 2 つだけと同じで、
  「動いている」の文の数字が 3（EXIT_RUNNING）・「作れなかった」の文の数字が 4（EXIT_BUILD_FAILED）という対応（C2 [7]）・
  `--open` の文字が app/main.py に在る
入れ替えの命令の小節（「開いている StemPlayer を、新しい版に入れ替える」。011-B2b）で見る物（作る命令の小節とは分けて見る）:
- 囲みのコードの命令が `tools\\swap_exe.py` 自身（作る命令の囲みは `tools\\build_exe.py`）
- `--no-build`・`--dist`・`--data-root` が、実物の引数の読み取り（swap_exe.parse_args）で通り、値が入る・`SWAP_RESULT` が swap_exe の最後の行の頭と同じ
- 「終了コード N: …」の行の番号の全部が、swap_exe の EXIT_ の定数の全部（0・2・3・4・5・6・7・8）と同じで、各番号の意味の語が、
  README の行と swap_exe の頭の説明の同じ番号の行の両方に在る（番号と意味の入れ替え・足りない番号・増えた定数に気付く）
- 戻る 3 つ（曲なし・曲を選んだ所・分離が済んだ所）と戻らない 4 つ（再生の位置・再生中か・パートごとの音量とミュート・全体の音量）の語が、README と swap_exe の頭の説明の両方に在る
見ていない物（見ない物の一覧にも理由を書いた）:
- 入れ替えの命令の文の意味（順番・「強制では終わらせません」・「作るだけで、起こしません」・作れなかったときの exe の状態）。実物の動きは tests/test_swap_exe.py と、
  窓の台本（_work/m7swap/check_m7swap_through.py）が見る。ここは名前・番号・語の突き合わせだけ
- 名前以外の文の意味: 相対のパスを起こした所から解く・次の置き場の順（LOCALAPPDATA → ユーザーのフォルダ）・「動いているとみなす」条件・
  `--open` が実際に引数として登録されている事（app/main.py に `"--open"` の文字がある事だけ）・launcher が実際に書く先（README の文は、実物を読んで書いた。試験は見ない）
- `dist\\StemPlayer\\StemPlayer.exe` が実際に在る事（exe は作った後にだけ在る。作って確かめる）
- 作る命令が実際に通る事・初回と 2 回目の秒・約 408 MB・2287 ファイルの値（実測の目安。変わる）
- 手順の文章の意味・exe の絵・窓が出る事
窓も PyInstaller も回さない。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path, PureWindowsPath

from stemcore import config

REPO = config.REPO_ROOT
sys.path.insert(0, str(REPO / "tools"))
import build_exe  # noqa: E402
import stemplayer_exe  # noqa: E402
import swap_exe  # noqa: E402

SWAP_HEADING = "### 開いている StemPlayer を、新しい版に入れ替える"
# 入れ替えの命令の終了コードの番号 → (swap_exe の定数の名前, 意味の語。README の行と swap_exe の頭の説明の同じ番号の行の両方に在る)
SWAP_CODES = {0: ("EXIT_OK", "入れ替え"), 2: ("EXIT_USAGE", "使い方"), 3: ("EXIT_RUNNING", "見分けられない"), 4: ("EXIT_BUILD_FAILED", "作れなかった"),
              5: ("EXIT_BUSY", "作業中"), 6: ("EXIT_NOT_CLOSED", "閉じられなかった"), 7: ("EXIT_NOT_STARTED", "起こせない"), 8: ("EXIT_UNREADABLE", "読み取れない")}
SWAP_BACK = ("曲なし", "曲を選んだ所", "分離が済んだ所")
SWAP_NOT_BACK = ("再生の位置", "再生中か", "パートごとの音量とミュート", "全体の音量")

# 実物と突き合わせない名前。1 行ごとに理由
NOT_CHECKED = {
    "_internal\\": "PyInstaller が exe の隣に作る束のフォルダの名前。作った後にだけ在る（作って確かめる）",
}


def readme_section() -> str:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    m = re.search(r"^## exe で使う\n(.*?)(?=^## )", text, re.S | re.M)
    assert m, "README に「exe で使う」の節が在る"
    return m.group(1)


def split_section(sec: str) -> tuple[list[str], str]:
    """(囲みのコードの中身の一覧, 囲みを除いた本文)。"""
    blocks = re.findall(r"```[a-z]*\n(.*?)```", sec, re.S)
    prose = re.sub(r"```[a-z]*\n.*?```", "", sec, flags=re.S)
    return blocks, prose


def win(rel: str) -> str:
    return str(PureWindowsPath(rel))


def split_parts(sec: str) -> tuple[str, str]:
    """(作る命令の小節まで, 入れ替えの命令の小節)。"""
    assert sec.count(SWAP_HEADING) == 1, "README に入れ替えの命令の小節が 1 つ在る"
    head, tail = sec.split(SWAP_HEADING)
    return head, SWAP_HEADING + tail


def test_readme_exe_section_names_exist_in_the_real_files():
    sec = readme_section()
    blocks, prose = split_section(sec)
    build_blocks, build_prose = split_section(split_parts(sec)[0])
    swap_ns = swap_exe.parse_args(["--no-build", "--dist", "D", "--data-root", "R"])
    names = set(re.findall(r"`([^`]+)`", prose))
    cfg = config.load()

    exe_path = str(PureWindowsPath(build_exe.DEFAULT_DIST.relative_to(REPO)) / build_exe.DEFAULT_NAME / f"{build_exe.DEFAULT_NAME}.exe")
    exe_folder = str(PureWindowsPath(exe_path).parent) + "\\"
    logs_dir = win(cfg["separate"]["logs_dir"]) + "\\"
    stems_dir = win(cfg["app"]["stems_dir"]) + "\\"
    cache_dir = win(cfg["app"]["cache_dir"]) + "\\"
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    requirements = (REPO / "requirements.txt").read_text(encoding="utf-8").splitlines()
    app_main = (REPO / "app" / "main.py").read_text(encoding="utf-8")

    checked = {
        "requirements.txt": (REPO / "requirements.txt").is_file(),
        "pyinstaller": any(line.startswith("pyinstaller==") for line in requirements),
        exe_path: exe_path == f"dist\\{build_exe.DEFAULT_NAME}\\{build_exe.DEFAULT_NAME}.exe",
        exe_folder: exe_path.startswith(exe_folder),
        "dist\\": "dist/" in ignore and build_exe.DEFAULT_DIST == REPO / "dist",
        "build\\": "build/" in ignore,
        "--open": '"--open"' in app_main,
        f"%{stemplayer_exe.ENV_LOCALAPPDATA}%\\{stemplayer_exe.APP_DIR_NAME}": True,
        stemplayer_exe.ENV_DATA_ROOT: stemplayer_exe.ENV_DATA_ROOT == config.ENV_DATA_ROOT,
        logs_dir: logs_dir == "_work\\logs\\",
        stems_dir: stems_dir == "_work\\stems\\",
        cache_dir: cache_dir == "_work\\stems_cache\\",
        cfg["app"]["log_file"]: True,
        cfg["icon"]["launch_log"]: True,
        stemplayer_exe.STARTUP_ERROR_NAME: True,
        "_work\\": logs_dir.startswith("_work\\") and stems_dir.startswith("_work\\"),
        # 窓の題のバージョンの番号（README の例の番号が、設定の番号・製品が組む題と同じ。番号を上げたら README の例も上げる）
        "config\\default.toml": (REPO / "config" / "default.toml").is_file(),
        "[window]": "version" in cfg["window"],
        "version": isinstance(cfg["window"]["version"], str),
        f'{cfg["window"]["title"]} {cfg["window"]["version"]}': "window_title(cfg)" in app_main,
        # 入れ替えの命令の小節（実物は tools/swap_exe.py の引数と、最後の行の頭）
        "--no-build": swap_ns.no_build is True,
        "--dist": swap_ns.dist == Path("D"),
        "--data-root": swap_ns.data_root == Path("R"),
        "SWAP_RESULT": swap_exe.RESULT_PREFIX == "SWAP_RESULT ",
    }
    for name, ok in checked.items():
        assert ok, f"実物と合わない名前: {name}"
        assert f"`{name}`" in prose, f"README に無い名前（試験が古い）: {name}"
    # README の名前の全部が、突き合わせるか、見ない物の一覧に在る（足した名前に試験が気付く）
    assert names == set(checked) | set(NOT_CHECKED), sorted(names ^ (set(checked) | set(NOT_CHECKED)))

    # 囲みのコード: 作る命令（build_exe 自身）と、入れ替えの命令（swap_exe 自身）。スクリプトが在り、同じファイル
    cmds = [b.strip() for b in blocks]
    assert len(cmds) == 2 and len(build_blocks) == 1
    scripts = []
    for cmd in cmds:
        m = re.fullmatch(r"\.venv\\Scripts\\python\.exe (tools\\\S+\.py)", cmd)
        assert m, cmd
        scripts.append(REPO / m.group(1).replace("\\", "/"))
    assert all(s.is_file() for s in scripts)
    assert scripts[0].resolve() == (REPO / "tools" / "build_exe.py").resolve() == Path(build_exe.__file__).resolve()
    assert scripts[1].resolve() == (REPO / "tools" / "swap_exe.py").resolve() == Path(swap_exe.__file__).resolve()

    # 終了コード（作る命令の小節）: 動いている物が居た＝EXIT_RUNNING・作れなかった＝EXIT_BUILD_FAILED（この 2 つだけを書く）
    codes = [int(c) for c in re.findall(r"終了コード (\d+)", build_prose)]
    assert sorted(codes) == sorted([build_exe.EXIT_RUNNING, build_exe.EXIT_BUILD_FAILED]), codes
    # 数字と意味の対応: 「作れなかった」の文に書いた数字が EXIT_BUILD_FAILED（4）・「動いている」の文に書いた数字が EXIT_RUNNING（3）。入れ替えると落ちる
    by_meaning = {}
    for sentence in build_prose.split("。"):
        found = re.findall(r"終了コード (\d+)", sentence)
        if found:
            by_meaning["failed" if "作れなかった" in sentence else "running" if "動いている" in sentence else "other"] = [int(c) for c in found]
    assert by_meaning == {"running": [build_exe.EXIT_RUNNING], "failed": [build_exe.EXIT_BUILD_FAILED]}, by_meaning
    assert (build_exe.EXIT_RUNNING, build_exe.EXIT_BUILD_FAILED) == (3, 4)


def test_readme_swap_section_codes_and_lists_match_swap_exe():
    """入れ替えの命令の小節の、終了コードの行と、戻る物・戻らない物の語が、tools/swap_exe.py（定数と頭の説明）と同じ。"""
    swap_part = split_parts(readme_section())[1]
    readme_pairs = [(int(n), text) for n, text in re.findall(r"^- 終了コード (\d+): (.+)$", swap_part, re.M)]
    readme_codes = dict(readme_pairs)
    doc = swap_exe.__doc__
    doc_pairs = [(int(n), text) for n, text in re.findall(r"^ {2}(\d)  (.+)$", doc, re.M)]
    doc_codes = dict(doc_pairs)
    consts = {name: v for name, v in vars(swap_exe).items() if name.startswith("EXIT_") and isinstance(v, int)}
    # 同じ番号の重複行・同じ値の定数を、集合にして見失わない（[13]）: 行の数と番号の数が同じ・定数の数と値の数が同じ
    assert len(readme_pairs) == len(readme_codes) and len(doc_pairs) == len(doc_codes), "README か頭の説明に、同じ番号の行が重なっている"
    assert len(consts) == len(set(consts.values())), "EXIT_ の定数に、同じ値が重なっている"
    # 番号の全部: README の行・頭の説明・定数が同じ集合（足りない番号・増えた定数に気付く）
    assert set(readme_codes) == set(doc_codes) == set(consts.values()) == set(SWAP_CODES), (sorted(readme_codes), sorted(doc_codes), sorted(consts.values()))
    for code, (name, word) in SWAP_CODES.items():
        assert consts[name] == code, (name, code)                      # 番号と定数の名前の対応
        assert word in readme_codes[code], (code, word, readme_codes[code])   # README の同じ番号の行に意味の語
        assert word in doc_codes[code], (code, word, doc_codes[code])         # 頭の説明の同じ番号の行に意味の語
    assert (swap_exe.EXIT_RUNNING, swap_exe.EXIT_BUILD_FAILED) == (3, 4)       # build_exe と同じ値（頭の説明のとおり）
    for word in SWAP_BACK + SWAP_NOT_BACK:
        assert word in swap_part, f"README の入れ替えの小節に無い語: {word}"
        assert word in doc, f"swap_exe の頭の説明に無い語: {word}"
    # 分類（戻る / 戻らない）の入れ替えに気付く（[13]）: 「戻る物は」から「戻らない物」までの間に、戻る 3 つの語が全部在り、戻らない 4 つの語が 1 つも無い。
    # 「戻らない物」から最初の「。」（README）か行の終わり（頭の説明）までに、戻らない 4 つの語が全部在り、戻る 3 つの語が 1 つも無い
    readme_back = swap_part.split("戻る物は", 1)[1].split("戻らない物は", 1)[0]
    readme_not_back = swap_part.split("戻らない物は", 1)[1].split("。", 1)[0]
    doc_back = doc.split("戻る物は", 1)[1].split("戻らない物", 1)[0]
    doc_not_back = doc.split("戻らない物", 1)[1].split("\n", 1)[0]
    for where, back, not_back in (("README", readme_back, readme_not_back), ("頭の説明", doc_back, doc_not_back)):
        assert all(w in back for w in SWAP_BACK) and not any(w in back for w in SWAP_NOT_BACK), (where, "戻る物の側", back)
        assert all(w in not_back for w in SWAP_NOT_BACK) and not any(w in not_back for w in SWAP_BACK), (where, "戻らない物の側", not_back)


def test_readme_swap_section_writes_the_unprotected_cases_and_the_operating_rule():
    """受け入れ条件 14（README）: 利用者が操作していない時にだけ回す事と、E13・E14 で「守らない」とした場合が、入れ替えの小節に書いてある。語の有無だけを見る
    （意味は読んで確かめる）。終了コードごとの「前の版が閉じているか・作ったか」の言い方（[8]）の語（閉じてあり・作って・--help・SWAP_RESULT）も在る事。"""
    swap_part = split_parts(readme_section())[1]
    for phrase in ("利用者が操作していない時", "守りません", "守らない場合", "分離を押した場合", "記録の行が書かれなかった場合", "閉じてあり", "作って", "--help", "SWAP_RESULT", "launched_with", "window_loaded", "cache_hit"):
        assert phrase in swap_part, f"README の入れ替えの小節に無い語: {phrase}"
