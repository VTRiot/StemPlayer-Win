![StemPlayer](docs/banner.png)

[日本語](README.md)

# StemPlayer

StemPlayer is a Windows tool for practicing singing or an instrument. It splits a song you already have (MP3, m4a, WAV) into four parts (vocals, drums, bass, other) and plays them back with a volume control for each part.

- Separation runs on your own PC, on the CPU only (Demucs). No GPU is needed.
- Your songs are processed on your PC only. Nothing is uploaded.
- Free for personal, non-commercial use. Commercial use is not allowed (see "License" below).

## What it does

- Separates one song into 4 parts: Vocals, Drums, Bass, Other.
- Per-part volume sliders and a mute button for each part, plus a Master Volume (0-200%).
- Plays the mix, with a position bar to jump anywhere.
- Exports the current mix to an MP3 (320 kbps) or WAV (16 bit) file.

## Requirements

| Item | Details |
|---|---|
| OS | Windows 10 or 11, 64-bit |
| WebView2 | Microsoft Edge WebView2 Runtime (already included in Windows 11) |
| ffmpeg | Must be callable from `PATH`. MP3 export needs an ffmpeg built with libmp3lame |
| Disk space | About 310 MB of results per separated song, plus the app and the model data (about 84 MB) |
| GPU | Not needed. On a CPU, one song takes roughly 2.5 minutes (it depends on your PC), and the PC is busy during that time |

## Install

### Step 1: Get StemPlayer

Download `StemPlayer-Setup-<version>.exe` from the Releases page of this repository and run it. The installer is not code-signed, so Windows SmartScreen shows "Windows protected your PC". Click "More info", then "Run anyway". (To run from source instead, see "Run from source" below.)

The installer needs no administrator rights and no Python. It installs into `%LOCALAPPDATA%\Programs\StemPlayer` (you can change the folder). It shows the license (`LICENSE`) during setup; you agree to it to continue. It adds a Start menu shortcut (a desktop shortcut is optional), and shows a folder screen: choose your songs folder and the folder exports should start in, and the song picker and the save dialog always start there (both default to your Music folder). It also offers two choices: "Download the separation model data now" (ticked by default, see Step 4) and "Launch StemPlayer" on the last page. The screens are in English or Japanese. If ffmpeg is not on `PATH`, the last page tells you (Step 2). Uninstall it from "Apps" in Windows Settings: only the install folder is removed. Your separated songs and logs (`%LOCALAPPDATA%\StemPlayer`) and the downloaded model data are kept; delete them yourself if you no longer need them.

### Step 2: Install ffmpeg

StemPlayer uses ffmpeg to read MP3, m4a and WAV files. With winget:

```powershell
winget install Gyan.FFmpeg
```

Or, with scoop: `scoop install ffmpeg`. Open a new PowerShell window afterwards and check that `ffmpeg -version` prints a version. For MP3 export, `ffmpeg -encoders` must list `libmp3lame` (both packages above include it). WAV export does not need it.

### Step 3: Check WebView2

Windows 11 already has it. On Windows 10, if the window does not open, install the Microsoft Edge WebView2 Runtime.

### Step 4: Fetch the model data (once)

The separation model data (Demucs "htdemucs", about 84 MB) is not included in this repository or in the installer. You download it once, from its original distribution site. It is the only step that connects to the Internet. If you left "Download the separation model data now" ticked in the installer, this is already done (if it failed, the installer says so and writes `%LOCALAPPDATA%\StemPlayer\fetch_model.log`). Otherwise, or to retry, run this in PowerShell, in the folder where StemPlayer is installed (the folder that contains `StemPlayer.exe`):

```powershell
.\StemPlayer.exe --stemcore-child fetch-model | Write-Output
```

It prints one line of JSON with the file names and sizes when it is done. If the data is already there it is not downloaded again. The data is stored in PyTorch's cache folder (by default `%USERPROFILE%\.cache\torch\hub\checkpoints`; set the environment variable `TORCH_HOME` to change it).

### Step 5: Start

Start "StemPlayer" from the Start menu (or run `StemPlayer.exe`).

## Usage

1. Press "Select Song" and choose a song (MP3, m4a or WAV), or drop the file onto the window.
2. Press "Separate into 4 Stems". It takes about 2.5 minutes per song; "Cancel" stops it.
3. Four sliders appear: Vocals, Drums, Bass, Other. At 100% with nothing muted (and Master Volume at 100%) you hear the original song. Move the sliders to keep only the parts you want. The "M" button left of a slider mutes that part. Opening another song resets the four parts to 100% and un-mutes them; Master Volume stays.
4. Press "Play". Use the Position bar to jump around.
5. Open another song with "Open Another Song".
6. "Export" (top of the song screen) writes the current mix to one MP3 or WAV file. When it finishes, "Open folder" opens the folder in File Explorer with the new file selected.

Separated results are kept under `_work/stems/` (installed app: `%LOCALAPPDATA%\StemPlayer`), about 310 MB per song. You can delete those folders when you no longer need them.

To change the default folders later, run the installer again, or edit `%LOCALAPPDATA%\StemPlayer\settings.json` (`music_dir` is the songs folder, `export_dir` is the export folder). There is no settings screen inside the app yet.

## Songs and copyright

StemPlayer works only on audio files that are on your PC. Use only songs you are allowed to use this way (your own recordings, or music you have the rights or a license to use). It does not handle audio from streaming services. This repository contains no songs.

## License

This software is provided under the PolyForm Noncommercial License 1.0.0.

- Personal use, hobby, study, research, and use by educational institutions and non-profit organizations are free.
- Commercial use is not allowed.

The authoritative terms are in `LICENSE` (the full text). If you are unsure what is allowed, read `LICENSE`.

## Third-party components

The third-party components bundled with StemPlayer are each under their own terms. See `THIRD_PARTY_NOTICES.md`.

Things that are not bundled (ffmpeg, the Microsoft Edge WebView2 Runtime, and the model data) follow the terms of their own distributors.

## Run from source

Requirements: Windows, [uv](https://docs.astral.sh/uv/), ffmpeg (Step 2). Python 3.11 is provided by uv. In PowerShell, in the folder that contains this README:

```powershell
uv venv --python 3.11 .venv
uv pip install -r requirements.txt --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
.venv\Scripts\python.exe -m stemcore.cli fetch-model
.venv\Scripts\python.exe -m app.main
```

Run the tests (the ones that need real songs or a window are not part of this quick run):

```powershell
.venv\Scripts\python.exe -m pytest tests -q
```

## Build the exe and the installer

Build the app folder (PyInstaller). It takes about 2.5 minutes, and the result is `dist\StemPlayer\StemPlayer.exe`:

```powershell
.venv\Scripts\python.exe tools\build_exe.py
```

Then build the installer with [Inno Setup 6](https://jrsoftware.org/isinfo.php). Pass the same version as `[window] version` in `config\default.toml`. In PowerShell, in the `installer` folder:

```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=1.0.0 /DLicenseFile=..\LICENSE StemPlayer.iss
```

The result is `installer\Output\StemPlayer-Setup-1.0.0.exe`. The license passed with `/DLicenseFile` is shown during setup and installed with the app. More details (the exe, where logs are written, replacing a running copy) are in the Japanese README, "exe で使う".

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| SmartScreen shows "Windows protected your PC" | The installer is not code-signed. Click "More info", then "Run anyway" (Step 1) |
| "ffmpeg was not found. See step 2 in the README" | ffmpeg is not on `PATH`. Redo Step 2 and open a new PowerShell window |
| "The model data is missing. Run step 4 in the README (`fetch-model`)" | The model data has not been downloaded. Do Step 4. If you changed `TORCH_HOME`, use the same value as when you downloaded |
| "Could not fetch the weights" | Check your Internet connection and run Step 4 again |
| The window does not open | The WebView2 Runtime may be missing. Install the Microsoft Edge WebView2 Runtime (Step 3) |
| MP3 export says "This ffmpeg cannot write MP3" | Your ffmpeg has no libmp3lame. Install one that has it (Step 2), or export WAV |
| "Could not start ffmpeg. Close the app, open it again, and try once more" | ffmpeg could not be started (the song is not the problem). Reopen the app and pick the same song again |
| It failed on the very first try, or the window closed | Open StemPlayer again from the Start menu and try once more |
| Separation stopped or failed | The window returns to the song screen. Pick the song again and press "Separate into 4 Stems"; it restarts from the beginning |
