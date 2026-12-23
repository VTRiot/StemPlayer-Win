"""Phase 038 r2 Y1–Y5. Read Inno Setup source without compiling or executing it."""

import re
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "installer" / "StemPlayer.iss"
MANUAL = r"winget\s+install\s+Gyan\.FFmpeg\.Essentials\b"


@pytest.fixture
def sections():
    source = SOURCE.read_text(encoding="utf-8-sig")
    parts = re.split(r"(?m)^\[([^\]]+)\]\s*$", source)
    return {
        name.casefold(): re.sub(r"(?m)^\s*;[^\n]*", "", body)
        for name, body in zip(parts[1::2], parts[2::2])
    }


def matches(pattern, source):
    assert re.search(pattern, source, re.I | re.S), pattern


def task(sections, name):
    for line in sections["tasks"].splitlines():
        fields = {
            key.casefold(): quoted or bare.strip()
            for key, quoted, bare in re.findall(r'(\w+)\s*:\s*(?:"([^"]*)"|([^;]*))', line)
        }
        if fields.get("name", "").casefold() == name:
            return fields
    pytest.fail(f"[Tasks] is missing {name}")


def messages(sections, key):
    for language in ("english", "japanese"):
        match = re.search(rf"^\s*{language}\.{re.escape(key)}\s*=\s*(.+)$",
                          sections["custommessages"], re.I | re.M)
        assert match, f"Missing message {language}.{key}"
        yield match[1]


def routine(sections, name):
    for header, body in routines(sections):
        if header.casefold() == name.casefold():
            return body
    pytest.fail(f"[Code] is missing {name}")


def routines(sections):
    code = re.sub(r"(?m)^\s*//[^\n]*|\(\*.*?\*\)|(?m:^[ \t]*\{[^}]*\})",
                  "", sections["code"], flags=re.S)
    parts = re.split(r"(?im)^\s*(?:function|procedure)\s+(\w+)\b", code)
    return zip(parts[1::2], parts[2::2])


def test_y1_found_is_only_used_for_task_visibility(sections):
    entry = task(sections, "fetchffmpeg")
    assert entry["groupdescription"] == task(sections, "fetchmodel")["groupdescription"]
    assert "unchecked" not in entry.get("flags", "").lower().split()
    matches(r"^not\s*\(?\s*FfmpegFound\s*(?:\(\s*\))?\s*\)?$", entry["check"])
    for name, body in routines(sections):
        assert not re.search(r"\bFfmpegFound\b", body, re.I), name


# Read the Exec call and its result variable together. FetchModel's cmd use is out of scope.
def exe_call(body, flag):
    call = re.search(
        r"\bExec\s*\(\s*ExpandConstant\s*\(\s*'\{app\}\\StemPlayer\.exe'\s*\)"
        rf"\s*,\s*'{re.escape(flag)}'\s*,\s*[^,;]+,\s*SW_HIDE\s*,"
        r"\s*ewWaitUntilTerminated\s*,\s*(\w+)\s*\)", body, re.I
    )
    assert call, f"Missing direct, hidden, synchronous StemPlayer.exe {flag} call"
    return call


def test_y2_selected_task_runs_setup_and_warns_on_failure(sections):
    post = routine(sections, "CurStepChanged")
    selected = re.search(
        r"\bssPostInstall\b.*?\bif\s+WizardIsTaskSelected\s*\(\s*'fetchffmpeg'\s*\)"
        r"\s+then\s*(?:begin\s+)?(\w+)", post, re.I | re.S
    )
    assert selected, "fetchffmpeg is not dispatched from ssPostInstall"
    body = post if selected[1].casefold() == "if" else routine(sections, selected[1])
    call = exe_call(body, "--setup-ffmpeg")
    matches(r"\bif\s+\(?\s*not\s*\(?\s*$", body[:call.start()])
    assert not re.search(r"\{cmd\}|\bcmd\.exe\b|['\"]/c\s", body, re.I)
    warning = re.search(
        rf"^\s*\)?\s+or\s+\(?\s*{re.escape(call[1])}\s*<>\s*0\s*\)?"
        r"\s+then\s*(?:begin\s+)?SuppressibleMsgBox\s*\(\s*FmtMessage\s*\("
        r"\s*CustomMessage\s*\(\s*'(\w+)'\s*\)\s*,\s*\[\s*(\w+)\s*\]",
        body[call.end():], re.I | re.S
    )
    assert warning, "Launch failure or nonzero setup exit must show the suppressible warning"
    matches(rf"\b{re.escape(warning[2])}\s*:=\s*DataRoot(?:\s*\(\s*\))?\s*\+\s*'\\fetch_ffmpeg\.log'",
            body)
    assert not re.search(r"\b(?:Abort|RaiseException)\b", body, re.I)
    english, japanese = messages(sections, warning[1])
    for value in (english, japanese):
        matches(MANUAL, value)
        assert "%1" in value
    matches(r"StemPlayer\s+(?:itself\s+)?(?:is|was|has been)\s+installed", english)
    matches(r"README.*Step\s*2|Step\s*2.*README", english)
    matches(r"StemPlayer[^。]*(?:入りました|インストール済み|インストールされ|インストールは完了)", japanese)
    matches(r"README.*手順\s*2", japanese)


def test_y3_finished_warning_depends_on_check_exit_status(sections):
    page = routine(sections, "CurPageChanged")
    finished = re.search(r"\bif\s+CurPageID\s*=\s*wpFinished\s+then\s*(?:begin\s+)?", page, re.I)
    assert finished, "No wpFinished handler"
    # Follow the check if the page handler delegates it to a named helper.
    check_body = page[finished.end():]
    if "--check-ffmpeg" not in check_body:
        helper = re.search(r"\bif\s+not\s*\(?\s*(\w+)", check_body, re.I)
        assert helper, "Finished page does not call an ffmpeg check"
        check_body = routine(sections, helper[1])
    call = exe_call(check_body, "--check-ffmpeg")
    status = rf"\b{re.escape(call[1])}\s*=\s*0\b"
    if check_body != page[finished.end():]:
        matches(rf"\bResult\s*:=\s*.*{status}", check_body[call.end():])
        warning_body = page[finished.end():]
        prefix = rf"\bif\s+not\s*\(?\s*{re.escape(helper[1])}(?:\s*\(\s*\))?\s*\)?"
    else:
        warning_body = check_body[call.end():]
        prefix = rf"\b{re.escape(call[1])}\s*<>\s*0\s*\)?"
    warning = re.search(
        prefix + r"\s+then\s*(?:begin\s+)?WizardForm\.FinishedLabel\.Caption\s*:=\s*"
        r"[^;]*CustomMessage\s*\(\s*'(\w+)'\s*\)", warning_body, re.I | re.S
    )
    assert warning, "Finished-page text must be conditional on the check result"
    for value in messages(sections, warning[1]):
        matches(r"ffmpeg", value)


def test_y4_uninstall_text_is_conditional_in_both_languages(sections):
    matches(r"usDone[^;]*CustomMessage\s*\(\s*'UninstallKeeps'",
            routine(sections, "CurUninstallStepChanged"))
    english, japanese = messages(sections, "UninstallKeeps")
    matches(r"ffmpeg[^.!]*\b(?:remain|stay|kept|left)\b[^.!]*\bif\b|"
            r"\bif\b[^.!]*ffmpeg[^.!]*(?:remain|stay|kept|left)|"
            r"ffmpeg[^.!]*\bif\b[^.!]*(?:remain|stay|kept|left)", english)
    matches(r"ffmpeg[^。]*(?:場合|なら|あれば|いれば)[^。]*(?:残|削除しません|消しません)", japanese)


def test_y5_task_discloses_115_mb_in_both_languages(sections):
    key = re.fullmatch(r"\{cm:(\w+)\}", task(sections, "fetchffmpeg")["description"])[1]
    english, japanese = messages(sections, key)
    for value in (english, japanese):
        for pattern in (r"(?<!\d)115\s*MB\b", r"winget", r"GPL[ -]?3\.0"):
            matches(pattern, value)
    matches(r"(?:about|approximately|around|~)\s*115", english)
    matches(r"約\s*115", japanese)
    matches(r"internet|network|online|connect|download", english)
    matches(r"接続|通信|インターネット|ダウンロード|外へ", japanese)
    if re.search(r"(?im)^\s*(?:english|japanese)\.FetchingFfmpeg\s*=", sections["custommessages"]):
        for value in messages(sections, "FetchingFfmpeg"):
            assert not re.search(r"\b114\s*MB\b", value), value
