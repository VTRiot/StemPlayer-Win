# Third-party notices (他人の部品の表示)

StemPlayer itself is provided under the PolyForm Noncommercial License 1.0.0 (see `LICENSE`). / このソフト自身は PolyForm Noncommercial License 1.0.0 で提供します（`LICENSE` を見てください）。

The components below are third-party components bundled with StemPlayer. Each stays under its own license. / 以下は、同梱している他人の部品で、それぞれの条件のままです。

StemPlayer is built on the components below. Versions are taken from the package metadata of the build environment (`requirements.txt`), from the version information of the DLL files, from strings inside the binaries, from what the upstream build files specify, or are the versions bundled with CPython or torch. License names are taken from the package metadata or from the distributor's page. The license texts that ship with the packages are copied under `licenses/<component>/`. Texts that do not ship with the packages were copied from the distributors' repositories or pages. This file is a notice, not legal advice.

StemPlayer は、下の部品を使っています。版は、ビルドの環境（`requirements.txt`）のパッケージの記録・DLL のファイルの版の情報・ファイルの中の文字列・上流の指定から読んだ値、または CPython や torch に同梱の版です。使用条件の名前は、パッケージの記録か配布元の頁から取っています。パッケージに付いている許諾の文は `licenses/<部品>/` に写してあります。パッケージに付いていない文は、配布元のリポジトリか頁から写しました。

## Not included (同梱しない物)

- **ffmpeg**: not included. When it is missing, the installer can install it with winget from its distributor (package `Gyan.FFmpeg.Essentials`, GPL-3.0), or you install it yourself (see README). It is called as a separate program. / 同梱しません。無いときは、インストーラーが winget で配布元の物（`Gyan.FFmpeg.Essentials`、GPL-3.0）を入れられます。使う人が自分で入れることもできます（別のプログラムとして呼びます）。
- **Microsoft Edge WebView2 Runtime**: not included. It uses the copy on the user's PC. / 同梱しません。使う人の PC にある物を使います。
- **Model data (Demucs "htdemucs" weights)**: not included in this repository or in the installer. The user downloads it once, from the original distribution site, on the first setup (README, Step 4). / このリポジトリにもインストーラーにも含みません。使う人が初回に、配布元から自分で取ります（README の手順 4）。

## Components (部品)

| Component | Version | License (from package metadata or the distributor's page) | Source |
|---|---|---|---|
| Demucs | 4.0.1 | MIT | https://github.com/facebookresearch/demucs |
| PyTorch (torch) | 2.5.1+cpu | BSD-3-Clause | https://pytorch.org/ |
| torchaudio | 2.5.1+cpu | BSD License | https://github.com/pytorch/audio |
| numpy | 2.4.6 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | https://numpy.org |
| lameenc | 1.9.0 | LGPL-3.0-or-later (see below) | https://github.com/chrisstaite/lameenc |
| soundfile | 0.14.0 | BSD 3-Clause (its bundled libsndfile is LGPL, see below) | https://github.com/bastibe/python-soundfile |
| libsndfile (bundled in soundfile as `_soundfile_data`) | as bundled with soundfile 0.14.0 | LGPL (text in `licenses/libsndfile/COPYING`) | https://github.com/libsndfile/libsndfile |
| pywebview | 6.2.1 | BSD 3-Clause | https://pywebview.flowrl.com/ |
| pythonnet | 3.2.1 | MIT | https://pythonnet.github.io/ |
| clr_loader | 0.3.1 | MIT (LICENSE file in package) | https://github.com/pythonnet/clr-loader |
| proxy_tools | 0.1.0 | MIT | http://github.com/jtushman/proxy_tools |
| bottle | 0.13.5 | MIT | http://bottlepy.org/ |
| cffi | 2.1.1 | MIT-0 | https://cffi.readthedocs.io/ |
| pycparser | 3.12 | BSD-3-Clause | https://github.com/eliben/pycparser |
| cloudpickle | 3.1.3 | BSD-3-Clause | https://github.com/cloudpipe/cloudpickle |
| dora_search | 0.1.13 | MIT | https://github.com/kyutai-labs/dora |
| einops | 0.8.2 | MIT | https://github.com/arogozhnikov/einops |
| filelock | 4.2.4 | MIT | https://py-filelock.readthedocs.io |
| fsspec | 2026.9.0 | BSD-3-Clause | https://filesystem-spec.readthedocs.io |
| Jinja2 | 3.1.6 | BSD License | https://jinja.palletsprojects.com/ |
| MarkupSafe | 3.0.3 | BSD-3-Clause | https://palletsprojects.com/ |
| julius | 0.2.8 | MIT | https://github.com/adefossez/julius |
| mpmath | 1.3.0 | BSD | http://mpmath.org/ |
| networkx | 3.6.1 | BSD-3-Clause | https://networkx.org/ |
| omegaconf | 2.4.0 | BSD License | https://github.com/hydra-ecosystem/omegaconf |
| openunmix | 1.3.0 | MIT | https://github.com/sigsep/open-unmix-pytorch |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | https://packaging.pypa.io/ |
| psutil | 7.2.2 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| PyYAML | 6.0.5 | MIT | https://pyyaml.org/ |
| retrying | 1.4.2 | Apache-2.0 | https://github.com/groodt/retrying |
| submitit | 1.5.4 | MIT License | https://github.com/facebookincubator/submitit |
| sympy | 1.13.1 | BSD | https://sympy.org |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | https://tqdm.github.io |
| treetable | 0.2.6 | Unlicense | https://github.com/adefossez/treetable |
| typing_extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions |
| Signalsmith Stretch (web build, one UMD file with embedded wasm: `app/web/SignalsmithStretch.js`; unmodified) | upstream commit `222093b4cc13ddb4d07c826bc3c1559326091731` (no version string in the file); retrieved 2026-12-20; file sha256 `fe0e23b6bb5dbffb231a91e7dc39f9d2a7d10c7f793fb0237d819ca748f7f778` | MIT (Copyright (c) 2022 Geraint Luff / Signalsmith Audio Ltd.; text in `licenses/signalsmith-stretch/LICENSE`, sha256 `ee2ef82481ffb445ecdd4b3a4c1f82c0cddb2da8fe39d8e8dc384fffb3e7f06f`) | https://github.com/Signalsmith-Audio/signalsmith-stretch (file: https://raw.githubusercontent.com/Signalsmith-Audio/signalsmith-stretch/main/web/release/SignalsmithStretch.js ; license: https://raw.githubusercontent.com/Signalsmith-Audio/signalsmith-stretch/main/LICENSE.txt) |
| CPython (`python3.dll`, `python311.dll`, standard-library modules) | 3.11.9 | PSF-2.0, plus the licenses of the software incorporated in it (text in `licenses/python/LICENSE.txt` and `licenses/python/license.html`) | https://www.python.org/ |
| OpenSSL (`libcrypto-3.dll`, `libssl-3.dll`) | 3.0.13 | Apache-2.0 (text in `licenses/python/LICENSE.txt` and `licenses/python/license.html`) | https://www.openssl.org/ |
| libffi (`libffi-8.dll`) | as bundled with CPython 3.11.9 | MIT (text in `licenses/python/LICENSE.txt`) | https://github.com/libffi/libffi |
| bzip2 / libbzip2 (in `_bz2.pyd`) | as bundled with CPython 3.11.9 | bzip2 license, BSD style (text in `licenses/python/LICENSE.txt`) | https://sourceware.org/bzip2/ |
| zlib, Expat, libmpdec (in CPython) | as bundled with CPython 3.11.9 | zlib / MIT / BSD-2-Clause (texts in `licenses/python/license.html`) | https://docs.python.org/3.11/license.html |
| SQLite (`sqlite3.dll`) | 3.45.1 | Public domain (no license text required) | https://sqlite.org/copyright.html |
| XZ Utils liblzma (in `_lzma.pyd`) | as bundled with CPython 3.11.9 | Public domain or 0BSD depending on the liblzma release; which applies to this build is not confirmed. Neither requires a notice. `licenses/xz/COPYING` (from the current release) | https://tukaani.org/xz/ |
| Microsoft Visual C++ runtime, OpenMP runtime (`vcruntime140*.dll`, `msvcp140*.dll`, `VCOMP140.DLL`) and Universal CRT (`ucrtbase.dll`, `api-ms-win-*.dll`) | 14.x / 10.0 | Microsoft redistributable code, under Microsoft's terms; see the Microsoft Distributable Code section in `licenses/python/LICENSE.txt`. See also Microsoft's page on the right | https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files |
| Microsoft Edge WebView2 SDK (`Microsoft.Web.WebView2.*.dll`, `WebView2Loader.dll`; bundled by pywebview. Not the Runtime) | 1.0.3856.49 | BSD style, Copyright (C) Microsoft Corporation. `licenses/webview2-sdk/LICENSE.txt` | https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49/License |
| Intel OpenMP runtime (`libiomp5md.dll`, `libiompstubs5md.dll`; bundled by torch) | 5.0 | Copyright (C) Intel Corporation; it is the file contained in the official PyTorch wheel; the wheel has no separate text for it, and the terms that apply to this build are not confirmed | https://pypi.org/project/intel-openmp/ ; https://github.com/llvm/llvm-project/blob/main/openmp/LICENSE.TXT |
| AsmJit (`asmjit.dll`; bundled by torch) | as bundled with torch 2.5.1 | Zlib. `licenses/asmjit/LICENSE.md` | https://github.com/asmjit/asmjit |
| libogg, libvorbis (inside `libsndfile_x64.dll`) | libvorbis 1.3.7 | BSD style, Xiph.Org Foundation. `licenses/libogg/COPYING`, `licenses/libvorbis/COPYING` | https://xiph.org/licenses/bsd/ |
| libFLAC (inside `libsndfile_x64.dll`) | 1.4.3 | BSD-3-Clause. `licenses/flac/COPYING.Xiph` | https://xiph.org/flac/license.html |
| libopus (inside `libsndfile_x64.dll`) | 1.5.2 | BSD-3-Clause. `licenses/opus/COPYING` | https://opus-codec.org/license/ |
| LAME (inside `libsndfile_x64.dll`, and also statically inside lameenc's `lameenc*.pyd`) | 3.100 in `libsndfile_x64.dll`; the version inside the `.pyd` is not confirmed | LGPL (the LAME 3.100 source ships with the GNU Library General Public License, version 2; see below). `licenses/lame/COPYING` | https://lame.sourceforge.io/ |
| mpg123 (inside `libsndfile_x64.dll`) | as bundled with soundfile 0.14.0 | LGPL-2.1. The LGPL-2.1 text is in `licenses/libsndfile/COPYING` | https://mpg123.de/ |
| Signalsmith Linear (included by the Signalsmith Stretch source, so presumably compiled into its wasm) | 0.1.2 | MIT, Copyright (c) 2025 Signalsmith Audio. `licenses/signalsmith-linear/LICENSE.txt` | https://github.com/Signalsmith-Audio/linear |
| Emscripten runtime code (inside `app/web/SignalsmithStretch.js`) | not recorded in the file | MIT or University of Illinois/NCSA. `licenses/emscripten/LICENSE` | https://github.com/emscripten-core/emscripten |
| PyInstaller (build tool; its bootloader is part of `StemPlayer.exe`) | 6.22.3 | GPL-2.0-or-later with a special exception that allows using PyInstaller to build and distribute programs under any license | https://pyinstaller.org |

Build- and test-only packages (not shipped in the installed app): pytest, pluggy, iniconfig, pygments, colorama, altgraph, pefile, pywin32-ctypes, pyinstaller-hooks-contrib, setuptools. / ビルド・試験だけに使う物で、インストールされるアプリには入りません。

LICENSE files: the license text shipped with each package is under `licenses/<component>/`. The following has no LICENSE file in the distributed package, so refer to the source above: proxy_tools. / 次の 1 つは、配布物に LICENSE のファイルが無いので、出どころを参照してください: proxy_tools。

## LGPL components (lameenc, libsndfile, LAME and mpg123)

- **lameenc** (LGPL-3.0-or-later) provides MP3 encoding. In the installed app it is a separate dynamic-link module (`lameenc*.pyd`) inside the `_internal` folder, not merged into `StemPlayer.exe`, so you can replace it with your own build of the same module. Source code: https://github.com/chrisstaite/lameenc . License text: `licenses/lameenc/LICENSE`.
- **libsndfile** (LGPL; bundled by soundfile as `libsndfile_x64.dll` in `_soundfile_data`) is also a separate DLL that can be replaced. Source code: https://github.com/libsndfile/libsndfile . License text: `licenses/libsndfile/COPYING`.
- **LAME** and **mpg123** (both LGPL) are statically built into `libsndfile_x64.dll`; you can replace that DLL with your own build. LAME is also statically built into lameenc's `lameenc*.pyd` (the module that writes MP3 files); you can replace that module with your own build. Sources: https://lame.sourceforge.io/ , https://mpg123.de/ , and the libsndfile build scripts at https://github.com/bastibe/libsndfile-binaries .
- 日本語: lameenc と libsndfile は LGPL です。この 2 つはどちらも `StemPlayer.exe` に溶かさず、別の部品（`.pyd`・`.dll`）として `_internal` に入っています。差し替えられます。ソースの入手先は上の URL、この 2 つの許諾の文は `licenses/` の下にあります。LAME と mpg123（どちらも LGPL）は `libsndfile_x64.dll` の中に静的に入っています。この DLL ごと差し替えられます。LAME は、lameenc の `lameenc*.pyd`（MP3 を書き出す部品）の中にも静的に入っています。この部品ごと差し替えられます。

## PyInstaller

`StemPlayer.exe` is created with PyInstaller. PyInstaller's license is GPL-2.0-or-later with an exception that lets the programs it builds be distributed under any license (text: `licenses/pyinstaller/COPYING.txt`).
