import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
for p in (str(REPO_ROOT), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import support  # noqa: E402
from stemcore import config  # noqa: E402
from stemcore.netguard import NetGuard  # noqa: E402


DEFAULT_TEST_LANGUAGE = "ja"  # 日本語の字を期待する試験の言語。基準の辞書（config/lang/ja.toml）の名前

# 試験のファイルを集める時（import の時）から、日本語に固定する。製品と試験の道具には、import の時に辞書を引いて
# 文を定数にする物が在る（例: `app.jobs` の `MSG_CANCELLED`）。下の `_i18n_default` は試験を走らせる時にしか効かないので、
# 設定の言語が日本語でない時（既定は en）、定数だけが設定の言語の文になり、走る時の文（日本語）と食い違う（2026-12-20 の全体の試験で 20 本落ちた）
from stemcore import i18n as _i18n  # noqa: E402

_i18n.use(DEFAULT_TEST_LANGUAGE)


@pytest.fixture(scope="session")
def song() -> Path:
    return support.song_path()


@pytest.fixture(scope="session")
def cut30(song) -> Path:
    t = config.load()["tests"]
    return support.cut_mp3(song, support.CUT_DIR / "cut30.mp3", t["cut_start_sec"], t["cut_length_sec"])


@pytest.fixture(scope="session")
def cut_short(song) -> Path:
    t = config.load()["tests"]
    return support.cut_mp3(song, support.CUT_DIR / "cut_short.mp3", t["cut_start_sec"], t["short_cut_length_sec"])


@pytest.fixture
def listener():
    lis = support.Listener()
    yield lis
    lis.close()


@pytest.fixture
def settle():
    """接続が数えられるまでの短い待ち（聞き耳の取りこぼしを避ける）。"""
    return lambda: time.sleep(config.load()["tests"]["settle_sec"])


@pytest.fixture
def guard():
    g = NetGuard()
    g.install()
    yield g
    g.uninstall()


@pytest.fixture(scope="session")
def e2e(cut30, tmp_path_factory):
    """切り出しを本物の入口で 1 回だけ分離する（重い。複数の試験が結果を共有する）。結果は一時フォルダに置く。"""
    out = tmp_path_factory.mktemp("e2e") / "out"
    res = support.run_cli(["separate", "--in", str(cut30), "--out", str(out), "--job", str(support.TEST_JOB)])
    return SimpleNamespace(res=res, out=out, job=support.TEST_JOB)


@pytest.fixture(autouse=True)
def _i18n_default():
    """辞書の言語を、試験ごとに日本語（`DEFAULT_TEST_LANGUAGE`）へ固定する。置き場と記録の書き手も初期へ戻す
    （1 つの試験の差し替えを次へ持ち越さない）。

    なぜ固定か: 多くの試験が、画面・窓・エラーの日本語の字を期待している（直す前と同じ字の確認）。設定の言語（`[i18n] language`）を
    他の言語へ替えた人（README「言語を足すとき」）が、訳が完全でも全体の試験を赤くしないため。
    設定どおりの言語で動く事を見る試験は、`i18n.use()`（引数なし）で設定どおりへ戻す。足した辞書の完全さは、
    言語を明示して見る（`tests/test_i18n.py`・`tests/test_i18n_add_language.py`）。
    見ていない物: 別のプロセス（子・`python -m`）が読む言語。それは設定どおりになる（必要な試験が、言語を明示して渡す）。"""
    from stemcore import i18n

    i18n.use(DEFAULT_TEST_LANGUAGE)
    yield
    i18n.set_reporter(None)
    i18n.use(DEFAULT_TEST_LANGUAGE)


@pytest.fixture(autouse=True)
def _own_single_name(monkeypatch, tmp_path_factory):
    """二重の起動の鍵のファイルと合図の置き場を、試験ごとの一時フォルダにする。同じフォルダで、ほかの試験や開発中の
    StemPlayer が同時に動いていても、互いを持ち主と見ない（本物の置き場を使う試験は、別のプロセスで動く test_single_instance.py）。"""
    from app import single

    claim = single.claim

    def isolated_claim(root, *args, **kwargs):
        isolated_root = tmp_path_factory.mktemp("single")
        (isolated_root / "_work").mkdir()
        return claim(isolated_root, *args, **kwargs)

    monkeypatch.setattr(single, "claim", isolated_claim)


@pytest.fixture(autouse=True)
def _no_real_logs(monkeypatch, tmp_path_factory):
    """製品の入口 JobManager.for_app() の記録の置き場を、一時フォルダへ差し替える（試験が本物の _work/logs/ へ書かない）。"""
    from app import jobs

    monkeypatch.setattr(jobs, "_app_logs_dir", lambda: tmp_path_factory.mktemp("app_logs"))
