import socket
import subprocess

import pytest

from stemcore import config, decode, errors
from stemcore.errors import StemError


FORMAT_CASES = [("x.mp3", "mp3"), ("x.m4a", "mov"), ("x.wav", "wav"), ("X.MP3", "mp3"), ("X.M4A", "mov"), ("X.WAV", "wav")]


@pytest.mark.parametrize("name,container", FORMAT_CASES)
def test_decode_args(tmp_path, name, container):
    """どの形式でも、-i の前の並びが期待とぴったり同じ（ローカルのファイルだけ・拡張子で決めた入れ物・m4a だけ外部参照を切る）。
    先頭の出現だけを見ると、後ろに別の指定が足されて上書きされても通るので、並びを丸ごと比べる（-i も 1 つだけ）。"""
    audio = config.load()["audio"]
    a = decode.build_args("ffmpeg", tmp_path / name)
    extra = ["-enable_drefs", "0"] if container == "mov" else []  # m4a: 外部参照を切る
    expected_pre = ["ffmpeg", "-v", "error", "-protocol_whitelist", "file", "-f", container, *extra]
    assert a[:len(expected_pre)] == expected_pre
    assert a[len(expected_pre):len(expected_pre) + 2] == ["-i", str(tmp_path / name)]  # -i は並びの直後
    assert a.count("-i") == 1 and "-xerror" not in a
    assert a[len(expected_pre) + 2:] == ["-f", "f32le", "-ac", str(audio["channels"]), "-ar", str(audio["sample_rate"]), "-"]


def test_decode_args_unsupported_suffix(tmp_path):
    for name in ("x.flac", "x.txt", "x"):
        with pytest.raises(StemError) as e:
            decode.build_args("ffmpeg", tmp_path / name)
        assert e.value.code == errors.DECODE_FAILED


def _make_sine(dest, codec_args):
    t = config.load()["tests"]
    cmd = [config.load()["decode"]["ffmpeg"], "-v", "error", "-y", "-f", "lavfi",
           "-i", f"sine=frequency=440:sample_rate=48000:duration={t['fmt_sine_sec']}", "-ac", "1", *codec_args, str(dest)]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=t["cut_timeout_sec"])
    assert r.returncode == 0 and dest.is_file(), r.stderr.decode(errors="replace")[-300:]
    return dest


@pytest.mark.parametrize("name,codec", [
    ("a.wav", ["-c:a", "pcm_s16le"]), ("a.m4a", ["-c:a", "aac"]), ("A.M4A", ["-c:a", "aac"]),
    ("A.WAV", ["-c:a", "pcm_s16le"]), ("a.mp3", ["-c:a", "libmp3lame", "-b:a", "128k"]), ("A.MP3", ["-c:a", "libmp3lame", "-b:a", "128k"]),
])
def test_decode_wav_m4a_readable(tmp_path, name, codec):
    """試験の中で作った数秒の m4a・wav・mp3 が、44.1 kHz・ステレオで、元の長さで読める。
    長さの許し方は形式ごと: wav はぴったり／m4a は AAC の符号化の端の分（fmt_m4a_length_tolerance_sec）／
    mp3 は実測の差 0 に小さい余裕（fmt_mp3_length_tolerance_sec。MP3 の 1 枠より小さい）。"""
    cfg = config.load()
    p = _make_sine(tmp_path / name, codec)
    d = decode.decode_audio(p)
    sr, ch, t = cfg["audio"]["sample_rate"], cfg["audio"]["channels"], cfg["tests"]
    assert d.samples.shape[1] == ch and d.samples.dtype.name == "float32"
    suffix = name.lower().rsplit(".", 1)[1]
    if suffix == "wav":
        assert d.samples.shape[0] == round(t["fmt_sine_sec"] * sr)
    else:
        tol = {"m4a": t["fmt_m4a_length_tolerance_sec"], "mp3": t["fmt_mp3_length_tolerance_sec"]}[suffix]
        assert d.samples.shape[0] / sr == pytest.approx(t["fmt_sine_sec"], abs=tol)
    assert float(abs(d.samples).max()) > t["fmt_sine_min_peak"]  # 無音ではない（音が読めている）


@pytest.mark.parametrize("suffix", [".m4a", ".wav", ".mp3"])
@pytest.mark.parametrize("name,body", [
    ("hls", "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXTINF:10.0,\n{url}\n#EXT-X-ENDLIST\n"),
    ("ffconcat", "ffconcat version 1.0\nfile '{url}'\n"),
])
def test_decode_rejects_playlists_in_any_format(tmp_path, listener, settle, suffix, name, body):
    """再生リスト・連結の台本を曲の名前で置いても、読めない文で断られ、外へ接続しない。"""
    url = f"http://127.0.0.1:{listener.port}/seg{suffix}"
    p = tmp_path / f"fake_{name}{suffix}"
    p.write_text(body.format(url=url), encoding="utf-8")
    with pytest.raises(StemError) as e:
        decode.decode_audio(p)
    assert e.value.code == errors.DECODE_FAILED
    assert errors.MSG_DECODE_FAILED in e.value.message
    settle()
    assert listener.count == 0


@pytest.mark.parametrize("name", ["a.m4a", "a.wav"])
def test_decode_rejects_mismatched_content(tmp_path, cut30, name):
    """名前と中身が違うファイル（MP3 の中身を m4a・wav と名付けた物、文章を m4a・wav と名付けた物）は、落ちずに断る。"""
    mp3_as = tmp_path / f"mp3_as_{name}"
    mp3_as.write_bytes(cut30.read_bytes())
    text_as = tmp_path / f"text_as_{name}"
    text_as.write_text("これは音ではありません\n", encoding="utf-8")
    for p in (mp3_as, text_as):
        with pytest.raises(StemError) as e:
            decode.decode_audio(p)
        assert e.value.code == errors.DECODE_FAILED, p.name
        assert errors.MSG_DECODE_FAILED in e.value.message, p.name


@pytest.fixture(scope="module")
def real_bodies(tmp_path_factory):
    """本物の MP3・WAV・m4a（数秒）と、文章・空のファイルの中身。取り違えの試験の素材。"""
    d = tmp_path_factory.mktemp("real_bodies")
    return {
        "mp3": _make_sine(d / "r.mp3", ["-c:a", "libmp3lame", "-b:a", "128k"]).read_bytes(),
        "wav": _make_sine(d / "r.wav", ["-c:a", "pcm_s16le"]).read_bytes(),
        "m4a": _make_sine(d / "r.m4a", ["-c:a", "aac"]).read_bytes(),
        "text": "これは音ではありません\n".encode("utf-8"),
        "empty": b"",
    }


MISMATCH_CASES = [
    ("mp3", ".m4a"), ("mp3", ".wav"), ("wav", ".mp3"), ("wav", ".m4a"), ("m4a", ".mp3"), ("m4a", ".wav"),  # 3 形式を互いに名付け替えた 6 通り
    ("text", ".mp3"), ("text", ".m4a"), ("text", ".wav"),  # 文章
    ("empty", ".mp3"), ("empty", ".m4a"), ("empty", ".wav"),  # 空のファイル
]


@pytest.mark.parametrize("body,suffix", MISMATCH_CASES)
def test_decode_refuses_every_mismatch(tmp_path, real_bodies, body, suffix):
    """名前と中身が違う 9 通り（+ 空のファイル）は、落ちずに「読めませんでした」で断られる（雑音として読めてしまわない）。"""
    p = tmp_path / f"{body}_as{suffix}"
    p.write_bytes(real_bodies[body])
    with pytest.raises(StemError) as e:
        decode.decode_audio(p)
    assert e.value.code == errors.DECODE_FAILED, p.name
    assert errors.MSG_DECODE_FAILED in e.value.message, p.name


@pytest.mark.parametrize("name", ["a.flac", "a.txt", "noext", "a.mp3.bak", "a.m4a.txt"])
def test_decode_unsupported_suffix_is_refused(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"fLaC")
    with pytest.raises(StemError) as e:
        decode.decode_audio(p)
    assert e.value.code == errors.DECODE_FAILED
    assert errors.MSG_DECODE_FAILED in e.value.message


def test_decode_designated_song(song):
    t = config.load()["tests"]
    d = decode.decode_mp3(song)
    assert d.samples.shape == (t["song_expected_samples"], config.load()["audio"]["channels"])
    assert d.samples.dtype.name == "float32"
    assert d.skipped == t["song_expected_skipped"]


@pytest.mark.parametrize("name,body", [
    ("hls", "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXTINF:10.0,\n{url}\n#EXT-X-ENDLIST\n"),
    ("ffconcat", "ffconcat version 1.0\nfile '{url}'\n"),
])
def test_decode_rejects_scripts_named_mp3(tmp_path, listener, settle, name, body):
    url = f"http://127.0.0.1:{listener.port}/seg.mp3"
    p = tmp_path / f"fake_{name}.mp3"
    p.write_text(body.format(url=url), encoding="utf-8")
    with pytest.raises(StemError) as e:
        decode.decode_mp3(p)
    assert e.value.code == errors.DECODE_FAILED
    assert errors.MSG_DECODE_FAILED in e.value.message
    settle()
    assert listener.count == 0


def test_decode_control_listener_sees_a_connection(listener, settle):
    """対照: 聞き耳は、本当に接続があれば数える（上の「0 回」が空振りでない証拠）。"""
    socket.create_connection(("127.0.0.1", listener.port), timeout=config.load()["tests"]["connect_timeout_sec"]).close()
    settle()
    assert listener.count == 1


def test_decode_rejects_short(cut_short):
    with pytest.raises(StemError) as e:
        decode.decode_mp3(cut_short)
    assert e.value.code == errors.TOO_SHORT
    assert errors.MSG_TOO_SHORT in e.value.message


def test_decode_missing_ffmpeg(cut30, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(StemError) as e:
        decode.decode_mp3(cut30)
    assert e.value.code == errors.FFMPEG_MISSING
    assert e.value.message == errors.MSG_FFMPEG_MISSING


def test_decode_cut_is_readable(cut30):
    """切り出し（H9）が読める。比べる元はこの読んだ物。"""
    d = decode.decode_mp3(cut30)
    sr = config.load()["audio"]["sample_rate"]
    assert d.samples.shape[0] / sr == pytest.approx(config.load()["tests"]["cut_length_sec"], abs=config.load()["tests"]["cut_length_tolerance_sec"])


def test_decode_nonexistent_file(tmp_path):
    with pytest.raises(StemError) as e:
        decode.decode_mp3(tmp_path / "nope.mp3")
    assert e.value.code == errors.DECODE_FAILED
