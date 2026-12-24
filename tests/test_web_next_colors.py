"""Phase 038 A1–A5. Measure the real markup and CSS with headless Edge."""

import colorsys
import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "app/web"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
TARGETS = ("btn-pick", "btn-library-select", "playlist-open-file")
MAIN = ("btn-open-other", "btn-library-main")

PROBE = r"""
const sheet = document.querySelector('link[rel=stylesheet]');
const buttons = [...document.querySelectorAll('.btn')];
const start = document.querySelector('#btn-start');
const root = document.documentElement;
const pixel = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
const props = ['backgroundColor', 'color', 'borderTopColor', 'opacity',
               'fontWeight', 'backgroundImage', 'borderTopWidth', 'borderRadius'];
const tokens = ['--next-song', '--next-library', '--next-list'];
const ids = ['btn-pick', 'btn-library-select', 'playlist-open-file'];
const mainIds = ['btn-open-other', 'btn-library-main'];
const srgb = color => {
    pixel.clearRect(0, 0, 1, 1);
    pixel.fillStyle = color;
    pixel.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = pixel.getImageData(0, 0, 1, 1).data;
    return a === 255 ? `rgb(${r}, ${g}, ${b})` : color;
};
const sample = b => Object.fromEntries(props.map(p => {
    const value = getComputedStyle(b)[p];
    return [p, p.toLowerCase().endsWith('color') ? srgb(value) : value];
}));
const swatch = document.createElement('span');
document.body.append(swatch);
const resolve = name => {
    swatch.style.color = 'var(' + name + ')';
    return srgb(getComputedStyle(swatch).color);
};
const states = () => [true, false].map(hidden => {
    start.hidden = hidden;
    return [false, true].map(disabled => {
        buttons.forEach(b => b.disabled = disabled);
        return buttons.map((b, i) => [b.id || '@' + i, sample(b)]);
    });
});
// Replace :hover with an equally specific class, keeping the cascade and
// :not(:disabled) intact. This exercises hover styles without moving the mouse.
function* rules(container) {
    for (const rule of container.cssRules) {
        yield rule;
        if (rule.cssRules) yield* rules(rule);
    }
}
function hoverStates(css) {
    const changed = [...rules(css)].filter(r => r.selectorText?.includes(':hover'));
    const original = changed.map(r => r.selectorText);
    changed.forEach((r, i) => r.selectorText = original[i].replaceAll(':hover', '.__p038_hover'));
    buttons.forEach(b => b.classList.add('__p038_hover'));
    const result = states();
    buttons.forEach(b => b.classList.remove('__p038_hover'));
    changed.forEach((r, i) => r.selectorText = original[i]);
    return result;
}
const current = states();
const hover = hoverStates(sheet.sheet);
const definitions = tokens.map(token => [...rules(sheet.sheet)]
    .filter(r => r.style?.getPropertyValue(token)).map(r => r.selectorText));
const panel = resolve('--panel');
const tokenColors = tokens.map(resolve);
start.hidden = true;
buttons.forEach(b => b.disabled = false);
const tokenConsumers = tokens.map((token, i) => {
    root.style.setProperty(token, 'rgb(17, 91, 163)');
    const value = [ids[i], mainIds[i]].filter(Boolean)
        .map(id => sample(document.getElementById(id)));
    root.style.removeProperty(token);
    return value;
});
// 比べる相手: いまの CSS から、--next-* の色を使う規則だけを抜いた物（足した規則が、ほかのボタンに効いていない事を見る）
const baseline = document.createElement('style');
baseline.textContent = BASELINE;
sheet.disabled = true;
document.head.append(baseline);
const strip = container => {
    for (let i = container.cssRules.length - 1; i >= 0; i--) {
        const rule = container.cssRules[i];
        if (rule.style && rule.cssText.includes('var(--next-')) container.deleteRule(i);
        else if (rule.cssRules && rule.cssRules.length) strip(rule);
    }
};
strip(baseline.sheet);
const before = states();
const beforeHover = hoverStates(baseline.sheet);
root.dataset.measure = JSON.stringify({
    current, hover, definitions, panel, tokenColors, tokenConsumers, before, beforeHover
});
"""


@pytest.fixture(scope="module")
def styles(tmp_path_factory):
    edge = str(EDGE) if EDGE.is_file() else shutil.which("msedge")
    if not edge:
        pytest.skip("Microsoft Edge is not installed")
    work = tmp_path_factory.mktemp("next-colors")
    page = work / "index.html"
    markup = (WEB / "index.html").read_text(encoding="utf-8-sig")
    markup = re.sub(r"<script\b[^>]*>.*?</script\s*>", "", markup, flags=re.I | re.S)
    markup = markup.replace("<head>", '<head><meta http-equiv="Content-Security-Policy" '
                            'content="default-src file:; script-src \'unsafe-inline\'; '
                            'style-src file: \'unsafe-inline\'; connect-src \'none\'">', 1)
    (work / "style.css").write_bytes((WEB / "style.css").read_bytes())
    probe = PROBE.replace("BASELINE", json.dumps((WEB / "style.css").read_text(encoding="utf-8-sig")))
    page.write_text(markup.replace("</body>", f"<script>{probe}</script></body>"), encoding="utf-8")
    completed = subprocess.run(
        [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--mute-audio",
         "--disable-background-networking", "--disable-component-update",
         "--host-resolver-rules=MAP * ~NOTFOUND", "--allow-file-access-from-files",
         f"--user-data-dir={work / 'profile'}", "--window-size=1280,800",
         "--virtual-time-budget=7000", "--dump-dom", page.as_uri()],
        capture_output=True, timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    diagnostic = completed.stderr.decode("utf-8", errors="replace")
    assert completed.returncode == 0, f"Headless Edge exit {completed.returncode}: {diagnostic}"
    match = re.search(r'data-measure="([^"]*)"', completed.stdout.decode("utf-8"))
    assert match, diagnostic
    return json.loads(html.unescape(match[1]))


def rgb(value):
    match = re.fullmatch(r"rgb\(\s*(\d+),\s*(\d+),\s*(\d+)\s*\)", value)
    assert match, f"Expected an opaque sRGB color, got {value}"
    return tuple(int(channel) / 255 for channel in match.groups())


def hue_between(value, low, high):
    hue, saturation, _ = colorsys.rgb_to_hsv(*rgb(value))
    assert saturation > 0 and low <= hue * 360 <= high, (value, hue * 360, low, high)


def luminance(color):
    channels = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb(color)]
    return sum(x * weight for x, weight in zip(channels, (0.2126, 0.7152, 0.0722)))


@pytest.mark.parametrize("name,low,high", [(TARGETS[0], 155, 205), (TARGETS[1], 75, 154)])
def test_a1_next_button_fill_and_dark_text(styles, name, low, high):
    button = dict(styles["current"][0][0])[name]
    hue_between(button["backgroundColor"], low, high)
    assert luminance(button["color"]) < luminance(button["backgroundColor"])


def test_a2_song_selected_restores_plain_buttons_and_keeps_blue_start(styles):
    baseline_buttons = dict(styles["before"][1][0])
    current = dict(styles["current"][1][0])
    for name in TARGETS[:2]:
        assert current[name] == baseline_buttons[name], name
    assert current["btn-start"] == baseline_buttons["btn-start"]
    hue_between(current["btn-start"]["backgroundColor"], 195, 255)


@pytest.mark.parametrize("selected", [0, 1], ids=["before-selection", "after-selection"])
def test_a3_playlist_button_keeps_panel_with_warm_text_and_border(styles, selected):
    button = dict(styles["current"][selected][0])[TARGETS[2]]
    assert button["backgroundColor"] == styles["panel"]
    assert button["backgroundImage"] == "none"
    for prop in ("color", "borderTopColor"):
        hue_between(button[prop], 25, 65)


def test_a4_root_tokens_drive_the_button_colors(styles):
    assert styles["definitions"] == [[":root"], [":root"], [":root"]]
    current = dict(styles["current"][0][0])
    for i, name in enumerate(TARGETS):
        props = ("backgroundColor",) if i < 2 else ("color", "borderTopColor")
        for prop in props:
            assert current[name][prop] == styles["tokenColors"][i]
            assert styles["tokenConsumers"][i][0][prop] == "rgb(17, 91, 163)"


@pytest.mark.parametrize("selected", [0, 1], ids=["before-selection", "after-selection"])
def test_a5_contrast(styles, selected):
    current = dict(styles["current"][selected][0])
    names = (*TARGETS, "btn-start") if selected else TARGETS
    for name in names:
        button = current[name]
        dark, light = sorted(luminance(button[prop]) for prop in ("color", "backgroundColor"))
        assert (light + 0.05) / (dark + 0.05) >= 4.5, name


def test_a5_disabled_opacity_and_hover_border(styles):
    for state, hovered, reference in zip(styles["current"], styles["hover"], styles["beforeHover"]):
        enabled, disabled = map(dict, state)
        hover_enabled, hover_disabled = map(dict, hovered)
        for name in (*TARGETS, *MAIN):
            assert disabled[name]["opacity"] == "0.4"
            assert hover_disabled[name]["borderTopColor"] == disabled[name]["borderTopColor"]
            assert hover_enabled[name]["borderTopColor"] != enabled[name]["borderTopColor"]
            assert hover_enabled[name]["borderTopColor"] == dict(reference[0])[name]["borderTopColor"]


def test_a5_other_buttons_keep_baseline_appearance(styles):
    for current_key, baseline_key in (("current", "before"), ("hover", "beforeHover")):
        for current, before in zip(styles[current_key], styles[baseline_key]):
            for buttons, baseline_buttons in zip(current, before):
                assert {k: v for k, v in buttons if k not in (*TARGETS, *MAIN)} == {
                    k: v for k, v in baseline_buttons if k not in (*TARGETS, *MAIN)
                }


@pytest.mark.parametrize("index,name", list(enumerate(MAIN)))
def test_f6_main_buttons_reuse_startup_fill_and_tokens(styles, index, name):
    startup = dict(styles["current"][0][0])[TARGETS[index]]
    for enabled, _disabled in styles["current"]:
        button = dict(enabled)[name]
        assert button["backgroundColor"] == startup["backgroundColor"] == styles["tokenColors"][index]
        dark, light = sorted(luminance(button[prop]) for prop in ("color", "backgroundColor"))
        assert (light + 0.05) / (dark + 0.05) >= 4.5
    assert styles["tokenConsumers"][index][1]["backgroundColor"] == "rgb(17, 91, 163)"
