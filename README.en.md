![StemPlayer](docs/banner.png)

[日本語](README.md)

# StemPlayer

StemPlayer is a tool for practicing singing or an instrument. It splits a song you already have (MP3, m4a, WAV) into four parts (vocals, drums, bass, other) and plays them back with a volume control for each part.

- Separation runs on your own PC, on the CPU only (Demucs). No GPU is needed.
- Your songs are processed on your PC only. Nothing is uploaded.
- Free for personal, non-commercial use. Commercial use is not allowed (see "License" below).

## What it does

- Separates one song into 4 parts: Vocals, Drums, Bass, Other.
- Per-part volume sliders and a mute button for each part, plus a Master Volume (0-200%).
- Lets you play the original song right away, without waiting for separation.
- Plays the mix, with a position bar to jump anywhere.
- Changes the playback speed from 50% to 150% without changing the pitch.
- Repeats a part of a song (from A to B).
- Keeps a song list and plays through it, with previous and next. Repeat can be off, all, one, or shuffle.
- Exports the current mix to an MP3 (320 kbps) or WAV (16 bit) file, or only the section between A and B.
- Keeps separated songs in the "Separated songs" window so you can open them without separating again, and delete the ones you no longer need.
- Remembers the four part volumes, the mutes and the A-B section for each song. A song opens at the beginning, or at A if a section is remembered.

## Requirements

| Item | Details |
|---|---|
| OS | Windows 10 or 11, 64-bit |
| WebView2 | Microsoft Edge WebView2 Runtime (already included in Windows 11) |
| ffmpeg | The installer can install it if it is missing. If you install it by hand, it must be callable from `PATH`. MP3 export needs an ffmpeg built with libmp3lame |
| Disk space | About 310 MB of results per separated song, plus the app and the model data (about 84 MB) |
| GPU | Not needed. On a CPU, one song takes roughly 2.5 minutes (it depends on your PC), and the PC is busy during that time |

## Install

### Step 1: Get StemPlayer

Close StemPlayer before you install (also when you install a newer version over it) and before you uninstall.

Download `StemPlayer-Setup-<version>.exe` from the Releases page of this repository and run it. The installer is not code-signed, so Windows SmartScreen shows "Windows protected your PC". Click "More info", then "Run anyway". (To run from source instead, see "Run from source" below.)

The installer needs no administrator rights and no Python. It installs into `%LOCALAPPDATA%\Programs\StemPlayer` (you can change the folder). It shows the license (`LICENSE`) during setup; you agree to it to continue. It adds a Start menu shortcut, and shows a folder screen: choose your songs folder and the folder exports should start in, and the song picker and the save dialog always start there (both default to your Music folder). It also offers these choices: a desktop shortcut (not ticked by default), "Download the separation model data now" (ticked by default, see Step 4), "Install ffmpeg now" (shown only when ffmpeg is not found; ticked by default, see Step 2), and "Launch StemPlayer" on the last page. The installer screens are in English or Japanese (the app itself is in English). If ffmpeg is still not found when setup ends, the last page tells you (Step 2). To uninstall, close StemPlayer and remove it from "Apps" in Windows Settings: only the install folder is removed. ffmpeg is not removed, even if the installer installed it. What you made while using it (under `%LOCALAPPDATA%\StemPlayer`) is kept:

| Kept | Contents |
|---|---|
| `_work\stems_cache\` | Separated results (about 310 MB per song) |
| `_work\logs\`, `fetch_model.log`, `fetch_ffmpeg.log`, `launch_error.txt` (only if it was written) | Logs |
| `memory.json` | The remembered volumes, mutes and A-B section of each song (the last position is recorded too, but not used when opening), plus Master Volume and the repeat mode |
| `playlists\` | Song lists you saved with a name (`.stemlist`) |
| `settings.json` | Your songs folder and export folder |

Deleting the `%LOCALAPPDATA%\StemPlayer` folder removes all of these, including your saved lists and remembered values. The downloaded model data is not in this folder but in PyTorch's cache folder (Step 4); delete it yourself if you no longer need it.

### Step 2: Install ffmpeg

StemPlayer uses ffmpeg to read MP3, m4a and WAV files. On a PC without ffmpeg, the installer can install it with winget (the choice in Step 1; it connects to the Internet and downloads about 115 MB; ffmpeg is distributed under GPL-3.0). If that did not work, or if you run from source, install it by hand. With winget (if winget is missing or old, install or update "App Installer" from the Microsoft Store):

```powershell
winget install Gyan.FFmpeg.Essentials
```

If you cannot use winget, download the "release essentials" zip from https://www.gyan.dev/ffmpeg/builds/ , extract it, and add its `bin` folder to your user PATH (the `Path` environment variable).

Or, with scoop: `scoop install ffmpeg`. Open a new PowerShell window afterwards and check that `ffmpeg -version` prints a version. For MP3 export, `ffmpeg -encoders` must list `libmp3lame` (the packages above include it); without it, the "Export" window says "This ffmpeg cannot write MP3 (the libmp3lame encoder is missing). See step 2 in the README". WAV export does not need it.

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

### What is on each screen

The numbers in the pictures match the numbers in the tables.

#### The song selection screen

<!-- shot:select -->
<img src="docs/screen_select.png" alt="The song selection screen" width="820">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | Drop area | Drop a song file (MP3, m4a or WAV) here from File Explorer. The name of the chosen song is shown here too. |
| <img src="docs/num_02.png" alt="2" width="56"> | **Select Song** | Opens a window to choose a song file. |
| <img src="docs/num_03.png" alt="3" width="56"> | **Separate into 4 Stems** | Starts separating the song into 4 parts (shown once a song is chosen). A song you separated before opens from its kept result, without separating again. |
| <img src="docs/num_04.png" alt="4" width="56"> | **Play without separating** | Opens the original song as it is, without separating (shown once a song is chosen). |
| <img src="docs/num_05.png" alt="5" width="56"> | **Separated songs** | Opens the list of songs you have separated (see "The Separated songs window" below). |
| <img src="docs/num_06.png" alt="6" width="56"> | **Settings** | Opens the settings window (see "The Settings window" below). The button shows only a gear. |
<!-- /shot -->

#### The screen while separating

<!-- shot:wait -->
<img src="docs/screen_wait.png" alt="The screen while separating" width="820">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | Current step and progress | Moves through "Reading the song", "Separating" and "Writing". |
| <img src="docs/num_02.png" alt="2" width="56"> | Estimated time left | Depends on the speed of your PC. |
| <img src="docs/num_03.png" alt="3" width="56"> | **Cancel** | Stops separating and goes back to the song selection screen. |
<!-- /shot -->

#### The song screen

<!-- shot:main -->
<img src="docs/screen_main.png" alt="The song screen" width="820">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | **Settings** | Opens the settings window (see "The Settings window" below). The button shows only a gear. |
| <img src="docs/num_02.png" alt="2" width="56"> | **Export** | Saves the current mix as an MP3 or WAV file (see "The Export window" below). |
| <img src="docs/num_03.png" alt="3" width="56"> | **Separated** | Opens the list of songs you have separated (hover shows "Separated songs"). |
| <img src="docs/num_04.png" alt="4" width="56"> | **Open** | Opens a window to choose another song file (hover shows "Open Another Song"). Once you choose one, the song selection screen appears. |
| <img src="docs/num_05.png" alt="5" width="56"> | **Vocals**, **Drums**, **Bass**, **Other** | The 4 separated parts. |
| <img src="docs/num_06.png" alt="6" width="56"> | **Mute** | Silences that part (red while silenced). Press again to return to the previous volume. |
| <img src="docs/num_07.png" alt="7" width="56"> | Part volume | Sets the volume of that part, from 0 to 100%. |
| <img src="docs/num_08.png" alt="8" width="56"> | **Master Volume** | Sets the overall volume, from 0 to 200%. Going above 100% may cause distortion. |
| <img src="docs/num_09.png" alt="9" width="56"> | **Speed** | Changes the playback speed from 50 to 150%. The pitch stays the same. |
| <img src="docs/num_10.png" alt="10" width="56"> | **100%** | Returns the speed to the original 100% (shown only while the speed is changed). |
| <img src="docs/num_11.png" alt="11" width="56"> | Position bar | Drag it to jump anywhere in the song. The A and B flags show the section that repeats. |
| <img src="docs/num_12.png" alt="12" width="56"> | **Set A**, **Set B** | Sets the current position as the start (A) or the end (B) of the section to repeat. |
| <img src="docs/num_13.png" alt="13" width="56"> | **Clear** | Clears the section and stops repeating it. The remembered section of the song is forgotten too (not while playing without separating). |
| <img src="docs/num_14.png" alt="14" width="56"> | **Previous**, **Next** | Moves to the previous or next song in the song list (with Shuffle: the song played before, or a random next one). Dimmed when there is nowhere to go. |
| <img src="docs/num_15.png" alt="15" width="56"> | **Play**, **Pause** | Starts playback. While playing, it becomes "Pause"; press it to pause. |
| <img src="docs/num_16.png" alt="16" width="56"> | **Repeat: Off**, **Repeat All**, **Repeat One**, **Shuffle** | Each press moves to the next mode: off, all songs, one song, shuffle. |
<!-- /shot -->

#### The song list (left side of the window)

<!-- shot:songlist -->
<img src="docs/screen_songlist.png" alt="The song list (left side of the window)" width="300">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | List name | Shown once the list has been saved or opened. "(edited)" appears in front when the list differs from the saved file. |
| <img src="docs/num_02.png" alt="2" width="56"> | **Open** | Opens a saved list. |
| <img src="docs/num_03.png" alt="3" width="56"> | **Save** | Saves the list. The first time, you choose a name and a place. |
| <img src="docs/num_04.png" alt="4" width="56"> | **Save as** | Saves the list under another name (shown once the list has been saved or opened). |
| <img src="docs/num_05.png" alt="5" width="56"> | Play mark (▶) | Opens that song. It does not start playing until you press "Play". |
| <img src="docs/num_06.png" alt="6" width="56"> | Song name | Click once to select, or double-click to open. A green dot marks a separated song. |
| <img src="docs/num_07.png" alt="7" width="56"> | **(not separated)**, **File missing** | The song is not separated yet, or its file cannot be found. |
| <img src="docs/num_08.png" alt="8" width="56"> | **Up**, **Down** | Moves the selected song up or down. |
| <img src="docs/num_09.png" alt="9" width="56"> | **Remove** | Takes the selected song off the list. The song file is not deleted. |
| <img src="docs/num_10.png" alt="10" width="56"> | **Add songs** | Opens a window to choose song files to add (up to 50 at once). |
<!-- /shot -->

#### The Separated songs window

<!-- shot:library -->
<img src="docs/screen_library.png" alt="The Separated songs window" width="820">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | Search box | Filters by title, artist, album or folder name. |
| <img src="docs/num_02.png" alt="2" width="56"> | Number of songs and total size | The size of a separated result depends on the length of the song (about 310 MB for a three-and-a-half-minute song). |
| <img src="docs/num_03.png" alt="3" width="56"> | **Open** | Opens the song without separating it again. |
| <img src="docs/num_04.png" alt="4" width="56"> | **Add to list** | Adds the song to the song list on the left (dimmed if it is already there; not shown while the list is empty). |
| <img src="docs/num_05.png" alt="5" width="56"> | **Delete** | Deletes the separated result, after asking you to confirm. The original song file is not deleted. The song that is open now cannot be deleted here. |
| <img src="docs/num_06.png" alt="6" width="56"> | **Open now**, **In the list** | Marks the song that is open now, and songs that are in the song list. |
| <img src="docs/num_07.png" alt="7" width="56"> | **Close** | Closes this window. |
<!-- /shot -->

#### The Export window

<!-- shot:export -->
<img src="docs/screen_export.png" alt="The Export window" width="820">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | **Current mix** | The volumes and mutes used for the file. The speed is always 100%. |
| <img src="docs/num_02.png" alt="2" width="56"> | **MP3**, **WAV** | Chooses the file format. |
| <img src="docs/num_03.png" alt="3" width="56"> | **Export only the chosen section** | While on, only the part from A to B is exported. It is already on when the window opens with a section set (available once A and B are set on the song screen). |
| <img src="docs/num_04.png" alt="4" width="56"> | **Choose…** | Chooses where to save the file, and its name. "Export" stays dimmed until you do this. |
| <img src="docs/num_05.png" alt="5" width="56"> | **Export** | Starts exporting. |
| <img src="docs/num_06.png" alt="6" width="56"> | **Close** | Closes this window. |
<!-- /shot -->

#### The Settings window

<!-- shot:settings -->
<img src="docs/screen_settings.png" alt="The Settings window" width="820">

| No. | Name | What it does |
|---|---|---|
| <img src="docs/num_01.png" alt="1" width="56"> | **Change…** (Songs folder) | The window for choosing a song always starts in this folder. Your choice is saved right away. |
| <img src="docs/num_02.png" alt="2" width="56"> | **Change…** (Export folder) | The window for saving an export always starts in this folder. Your choice is saved right away. |
| <img src="docs/num_03.png" alt="3" width="56"> | **Close** | Closes this window (Esc does too). |
<!-- /shot -->

### Step by step

After choosing a song, you can press "Play without separating" to hear the original right away, or press "Separate into 4 Stems". While playing the original, per-stem volume, mute, and export are unavailable. Master volume, speed, section looping, and repeat are available (a section set while playing the original is not remembered). To separate the song, press "Separate" to return to the selection screen, then press "Separate into 4 Stems".

1. Press "Select Song" and choose a song (MP3, m4a or WAV), or drop the file onto the window.
2. Press "Separate into 4 Stems". It takes about 2.5 minutes per song; "Cancel" stops it.
3. Four sliders appear: Vocals, Drums, Bass, Other. At 100% with nothing muted (and Master Volume at 100%) you hear the original song. Move the sliders to keep only the parts you want. The "Mute" button left of a slider mutes that part (it turns red); press it again to restore the previous volume. Moving the slider of a muted part un-mutes it at that volume. When you open another song, a song with nothing remembered starts with all four parts at 100% and un-muted, and a remembered song (see "Remembered for each song" below), when opened from its separated result, has its saved volumes and mutes (with "Play without separating" all four parts are at 100%). Master Volume (0-200%, 100% at first) comes after the four part volumes and stays as it is. If the overall sound gets quieter because you muted or lowered parts, raise it above 100%, up to 200%, to hear it louder (whether it reaches the original loudness depends on the parts you kept and on that limit). Above 100% the sound may distort (nothing limits it).
4. Press "Play". Use the position bar to jump around.
   - "Speed" changes the playback speed from 50% to 150% in 5% steps without changing the pitch. "100%" on the right returns to the original speed. The first time you move it away from 100% for a song, it takes a moment to get ready ("Preparing…"); the song keeps playing at the original speed until then. Opening another song returns the speed to 100%.
   - If the speed part does not work, "Could not change the speed. Move the slider to try once more" appears; moving the slider again retries once. If it still fails, "Not available on this machine" appears and that song plays at 100% only. If it stops while playing at another speed, playback pauses there, and "Play" resumes at 100%.
   - While the speed is not 100%, the sound is stretched, so the four parts no longer add up to the original sample for sample. Exported files are always at 100% speed.
   - "Song list" on the left holds the songs you want to practice in a row (up to 200). "Add songs" adds up to 50 files at once; separated songs can also be added with "Add to list" in the "Separated songs" window (the button appears once the list has at least one song). Songs you open on the right are added to the end of the list automatically.
   - The list starts empty each time you start StemPlayer. To keep it, press "Save" and give it a name; press "Open" to bring it back later. "(edited)" in front of the name means the list has changed since you saved it. "Save" writes to the same file again, and "Save as" saves under another name. If the file was changed elsewhere, or some of its songs could not be loaded, "Save" asks where to save instead of overwriting it. If the list has unsaved songs, "Open" asks before replacing it.
   - Do not open a list file (`.stemlist`) you received from someone you do not know: StemPlayer goes looking for the files at the places written in the list.
   - A list that an earlier version kept automatically is now saved as "Previous list". Use "Open" to get it back.
   - Click a song name once to select it (the playing song does not change). "Up", "Down" and "Remove" act on the selected song; "Remove" does not delete the file. Press the play mark in a row, or double-click the name, to open that song.
   - "(not separated)" marks a song that has not been separated yet; opening it plays the original. "File missing" means the file is no longer where it was.
   - "Previous" and "Next" move through the list. They are disabled when there is nowhere to go.
   - The button next to "Next" switches what happens at the end of a song each time you press it: "Repeat: Off" (go on to the next song and stop at the end of the list; a song that is not in the list just stops), "Repeat All" (go back to the top after the last song), "Repeat One" (play the same song again), and "Shuffle" (pick from the list in no fixed order, without repeating a song until all have played).
   - To repeat only part of a song, press "Set A" where it should start and "Set B" where it should end (while playing or stopped). Flags A and B appear on the position bar with a band between them. Playback repeats from A to B and does not go past B (moving the bar past B returns to A). "Clear" removes the section.
   - The section must be at least 0.5 seconds long. If you place a point too close to the other, the newer one stays and the other is removed. While a section is set, it takes priority over the repeat button (the song does not go on to the next one at its end). Opening another song removes the section from the screen; it comes back when you open that song again (see "Remembered for each song" below).
   - The section stays at the same place in the song when you change the speed. While the speed is changed, the sound overlaps very briefly where it jumps from B back to A.
   - Remembered for each song: the four part volumes, the mutes and the A-B section. When you choose the same song with "Select Song" and press "Separate into 4 Stems" (it is not separated again if the result is still there), or open a separated song from a row of the list, it gets those volumes and mutes and starts from the beginning; a song with a remembered section gets the same A and B and starts from A (it does not start playing; press "Play"). The same goes for another song you move to with "Previous" or "Next" (if the list has only one song and the repeat mode is "Repeat All" or "Shuffle", they return to A of the section shown, or to the beginning if there is none). A song reached by the automatic advance at the end of a song plays from the beginning without the section (the remembered section is kept; pressing "Set A" or "Set B" on that song starts remembering anew; to forget the remembered section, open the song again yourself and press "Clear"). It keeps playing if you moved with "Previous" or "Next" while playing, or through the automatic advance. Master Volume and the repeat mode are the same for all songs. The section is remembered only while both A and B are set; "Clear", or being left with only one of them, forgets it. If you use an earlier version (1.1.0 or older) with the same data, the remembered sections of all songs are lost once that version saves. Speed is not remembered, and the volumes of a song played without separating are not remembered.
   - Songs are told apart by their file contents, so a copy under another folder or name keeps the same values, and a different song with the same name does not.
   - Values are saved shortly after you move a control or set or clear a section, when you pause, about every 5 seconds while playing, and when you open another song. Changes made in the last few seconds before closing the window may be lost. They are stored in `%LOCALAPPDATA%\StemPlayer\memory.json` (up to 200 songs; the oldest are forgotten). Deleting that file clears them all.
5. Open another song with "Open" on the song screen.
6. To take the mix you set on screen with you as one file, press "Export" at the top of the song screen. The window shows the current mix (the four parts, mutes and Master Volume). Choose the format (MP3 or WAV), choose where to save and the name with "Choose…", then press "Export". A progress bar appears, and "Cancel" stops it. When it is done, "Export finished" and the location appear, and "Open folder" opens the folder in File Explorer with the new file selected. If it fails, the reason is shown. Esc also closes this window (while exporting, Esc cancels the export). The sliders behind the window cannot be moved while it is open. To change the mix, close the window, adjust it, and press "Export" again. The four parts are added into one with the same mix you hear. If Master Volume above 100% made some parts too loud, they are clipped, and you are told at the end. A song that was playing keeps playing while it exports. When A and B make a section, "Export only the chosen section" is already on when the window opens, so only the part from A to B is exported (handy for trimming the start and end); the window shows the start, end and length. To export the whole song, turn it off; that lasts only while this window is open, and it is on again when you reopen it. MP3 is 320 kbps and WAV is 16 bit. MP3 needs ffmpeg's MP3 encoder (libmp3lame; see Step 2). If export is not available in your version, the "Export" button is disabled and shows a lock mark with "Not available".
7. Separated songs are listed in the "Separated songs" window. Open it with the "Separated songs" button on the selection screen or the "Separated" button on the song screen. Type in the box at the top to filter by title, artist, album or folder name. Separate words with spaces to keep only the songs that match all of them (upper and lower case are treated the same).
   - Esc also closes this window (if you are typing in the search box and it has text, Esc clears the text first; on the delete confirmation, Esc goes back to the list). Other windows and confirmations that appear on top can be closed with Esc too.
   - The number of songs and the total size are shown at the top. A notice appears when the total is over 6 GB (nothing is deleted automatically).
   - "Open" opens a song without separating it again (it does not start playing). "Add to list" adds it to the song list (the button is not shown while the list is empty).
   - "Delete" asks first; press "Delete" again to remove that song's separated result. Your original song file and the remembered volumes, mutes and section are kept. The result of the song that is open now cannot be deleted.
   - "Open now" marks the song that is open, "Older result of the same song" an older result of one song, and "Damaged result" a result that cannot be opened (delete it and separate again).

Separated results are kept per song under `_work\stems_cache\` (installed app: `%LOCALAPPDATA%\StemPlayer\_work\stems_cache\`), about 310 MB per song. When you no longer need them, use "Delete" in the "Separated songs" window. To delete the folders by hand, close StemPlayer first and delete `stems_cache`. `_work\stems\` is a working folder that is emptied every time the app starts.

To change the default folders later, press the gear button ("Settings": left of "Export" on the song screen, top right on the song selection screen). Choose a folder with "Change…" next to "Songs folder" or "Export folder"; it is saved right away and applies to the next dialog you open.

## Songs and copyright

StemPlayer works only on audio files that are on your PC. Use only songs you are allowed to use this way (your own recordings, or music you have the rights or a license to use). It does not handle audio from streaming services. This repository contains no songs.

## License

This software is provided under the PolyForm Noncommercial License 1.0.0.

- Personal use, hobby, study, research, and use by educational institutions and non-profit organizations are free.
- Commercial use is not allowed.

The authoritative terms are in `LICENSE` (the full text). If you are unsure what is allowed, read `LICENSE`.

## Third-party components

The third-party components bundled with StemPlayer are each under their own terms. See `THIRD_PARTY_NOTICES.md`.

The web build of Signalsmith Stretch (MIT License), used to change playback speed while keeping pitch, is bundled unmodified as `app/web/SignalsmithStretch.js`. Its source, license text and sha256 are in `THIRD_PARTY_NOTICES.md`.

Things that are not bundled (ffmpeg, the Microsoft Edge WebView2 Runtime, and the model data) follow the terms of their own distributors.

## Run from source

Requirements: Windows, [uv](https://docs.astral.sh/uv/), ffmpeg (Step 2). Python 3.11 is provided by uv. In PowerShell, in the folder that contains this README:

```powershell
uv venv --python 3.11 .venv
uv pip install -r requirements.txt --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
.venv\Scripts\python.exe -m stemcore.cli fetch-model
.venv\Scripts\python.exe -m app.main
```

Run the tests. Some of them use the song named by `song` in `[tests]` of `config/default.toml` and fail if that file is not in place (the song is not in this repository). No window opens:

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
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=<version> /DLicenseFile=..\LICENSE StemPlayer.iss
```

The result is `installer\Output\StemPlayer-Setup-<version>.exe`. The license passed with `/DLicenseFile` is shown during setup and installed with the app. More details (the exe, where logs are written, replacing a running copy) are in the Japanese README, "exe で使う".

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| SmartScreen shows "Windows protected your PC" | The installer is not code-signed. Click "More info", then "Run anyway" (Step 1) |
| "ffmpeg was not found. See step 2 in the README" | ffmpeg was not found. Install it (Step 2), then start StemPlayer again (when running from source, open a new PowerShell window too) |
| "The model data is missing. Run step 4 in the README (`fetch-model`)" | The model data has not been downloaded. Do Step 4. If you changed `TORCH_HOME`, use the same value as when you downloaded |
| "Could not fetch the weights" | Check your Internet connection and run Step 4 again |
| The window does not open | The WebView2 Runtime may be missing. Install the Microsoft Edge WebView2 Runtime (Step 3) |
| MP3 export says "This ffmpeg cannot write MP3" | Your ffmpeg has no libmp3lame. Install one that has it (Step 2), or export WAV |
| "Could not start ffmpeg. Close the app, open it again, and try once more" | ffmpeg could not be started (the song is not the problem). Reopen the app and pick the same song again |
| It failed on the very first try, or the window closed | Open StemPlayer again from the Start menu and try once more |
| Separation stopped or failed (also when it could not start, was cancelled, or could not be loaded) | The window returns to the screen before a song is chosen, and the chosen song is cleared (except for the reload case below). Read the message and the logs in `_work/logs/` (for the installed app, under `%LOCALAPPDATA%\StemPlayer`), pick the song again and press "Separate into 4 Stems"; it restarts from the beginning |
| After reloading the window (Ctrl+R and so on) once separation had finished, the four parts could not be loaded: a message appears on the selection screen, the song name stays, and "Separate into 4 Stems" is visible but cannot be pressed | Press "Select Song" and choose the song again. The message goes away and the button works. Separation of that song starts from the beginning |
| "Could not stop the separation process. Please reopen the app" (you cannot choose a song) | StemPlayer cannot tell whether separation stopped. Close the window and open it again (Step 5) |
