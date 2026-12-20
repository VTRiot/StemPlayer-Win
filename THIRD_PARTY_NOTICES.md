# Third-party notices (他人の部品の表示)

StemPlayer itself is provided under the PolyForm Noncommercial License 1.0.0 (see `LICENSE`). / このソフト自身は PolyForm Noncommercial License 1.0.0 で提供します（`LICENSE` を見てください）。

The components below are third-party components bundled with StemPlayer. Each stays under its own license. / 以下は、同梱している他人の部品で、それぞれの条件のままです。

StemPlayer is built on the components below. Versions and license names are read from the package metadata of the build environment (`requirements.txt`). The license texts that ship with the packages are copied under `licenses/<component>/`. This file is a notice, not legal advice.

StemPlayer は、下の部品を使っています。版と使用条件の名前は、ビルドの環境（`requirements.txt`）のパッケージの記録から読んだ値です。パッケージに付いている許諾の文は `licenses/<部品>/` に写してあります。

## Not included (同梱しない物)

- **ffmpeg**: not included. Install it yourself (see README). It is called as a separate program. / 同梱しません。使う人が自分で入れます（別のプログラムとして呼びます）。
- **Microsoft Edge WebView2 Runtime**: not included. It uses the copy on the user's PC. / 同梱しません。使う人の PC にある物を使います。
- **Model data (Demucs "htdemucs" weights)**: not included in this repository or in the installer. The user downloads it once, from the original distribution site, on the first setup (README, Step 4). / このリポジトリにもインストーラーにも含みません。使う人が初回に、配布元から自分で取ります（README の手順 4）。

## Components (部品)

| Component | Version | License (from package metadata) | Source |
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
| setuptools | 84.2.1 | MIT | https://github.com/pypa/setuptools |
| submitit | 1.5.4 | MIT License | https://github.com/facebookincubator/submitit |
| sympy | 1.13.1 | BSD | https://sympy.org |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | https://tqdm.github.io |
| treetable | 0.2.6 | Unlicense | https://github.com/adefossez/treetable |
| typing_extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions |
| PyInstaller (build tool; its bootloader is part of `StemPlayer.exe`) | 6.22.3 | GPL-2.0-or-later with a special exception that allows using PyInstaller to build and distribute programs under any license | https://pyinstaller.org |

Build- and test-only packages (not shipped in the installed app): pytest, pluggy, iniconfig, pygments, colorama, altgraph, pefile, pywin32-ctypes, pyinstaller-hooks-contrib. / ビルド・試験だけに使う物で、インストールされるアプリには入りません。

LICENSE files: the license text shipped with each package is under `licenses/<component>/`. The following have no LICENSE file in the distributed package, so refer to the source above: proxy_tools, tqdm. / 次の 2 つは、配布物に LICENSE のファイルが無いので、出どころを参照してください: proxy_tools・tqdm。

## LGPL components (lameenc, libsndfile)

- **lameenc** (LGPL-3.0-or-later) provides MP3 encoding. In the installed app it is a separate dynamic-link module (`lameenc*.pyd`) inside the `_internal` folder, not merged into `StemPlayer.exe`, so you can replace it with your own build of the same module. Source code: https://github.com/chrisstaite/lameenc . License text: `licenses/lameenc/LICENSE`.
- **libsndfile** (LGPL; bundled by soundfile as `libsndfile_x64.dll` in `_soundfile_data`) is also a separate DLL that can be replaced. Source code: https://github.com/libsndfile/libsndfile . License text: `licenses/libsndfile/COPYING`.
- 日本語: lameenc と libsndfile は LGPL です。どちらも `StemPlayer.exe` に溶かさず、別の部品（`.pyd`・`.dll`）として `_internal` に入っています。差し替えられます。ソースの入手先は上の URL、許諾の文は `licenses/` の下にあります。

## PyInstaller

`StemPlayer.exe` is created with PyInstaller. PyInstaller's license is GPL-2.0-or-later with an exception that lets the programs it builds be distributed under any license (text: `licenses/pyinstaller/COPYING.txt`).
