# Bundled third-party notices

Director’s original source and production skills use the [PolyForm Noncommercial License 1.0.0](../LICENSE). Each third-party component and image retains its own license.

| Component | Purpose and license reference | Notices in native build |
| --- | --- | --- |
| Python / CPython | Bundled interpreter and standard library. [Python license and included third-party notices](https://docs.python.org/3/license.html) | The build places the interpreter installation’s `LICENSE.txt` or `LICENSE` under `third-party/python/`. |
| PyInstaller bootloader | Launches the packaged interpreter; [GPL with bootloader exception](https://pyinstaller.org/en/stable/license.html) | `pyinstaller-*.dist-info/licenses/COPYING.txt` records the exception and terms. The exception permits this application's independent license. |
| Tcl/Tk | Native desktop launcher window; [Tcl/Tk license](https://www.tcl-lang.org/software/tcltk/license.html) | The bundled Tcl/Tk resource directories contain their upstream license notices. |
| Certifi / Mozilla CA bundle | Public trust roots for verified HTTPS; [Certifi source and MPL 2.0 license](https://github.com/certifi/python-certifi) | `certifi-*.dist-info/licenses/` and the unmodified CA bundle accompany the frozen app. |
| Blender open-movie frame thumbnails | Twenty-four redistributed images, modified only by resizing/JPEG encoding; CC BY 3.0 | Every shot retains its attribution and license; [sources.md](sources.md) and `director/seeds/shots.json` identify original frames and rights. |
| Instrument Serif | © 2022 The Instrument Serif Project Authors, [SIL Open Font License 1.1](../static/fonts/OFL.txt) | `static/fonts/OFL.txt` accompanies the bundled font. |

FFmpeg, cloud-provider clients, private knowledge collections and account credentials are not included in the native distribution. Their installation and use remain separate from this package. Additional runtime libraries collected from the build interpreter remain subject to the upstream notices accompanying that interpreter; use a standard, authorized Python installation when building a distributable app.
