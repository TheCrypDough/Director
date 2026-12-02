# Install and distribute Director

Director 0.2.0 · December 2, 2026. This guide covers native packages, local data locations and building from source.

## Desktop download

The native downloads are the U.S. film edition. Check each archival film’s linked rights record for use in your jurisdiction. The build packages Python, Director's interface, 328 offline movie stills with per-edition rights and credits, public workflow skills, source attribution and documentation. No Python installation or paid API key is needed to open the app. Director uses the system browser as its workspace and a small native window to control its lifetime. Director’s original code and production skills use the [PolyForm Noncommercial License 1.0.0](../LICENSE). The packaged interpreter, libraries, font and images retain their own [third-party notices](third-party.md).

Get the archive and matching `.sha256` file for your system from the [Director 0.2.0 release](https://github.com/TheCrypDough/Director/releases/tag/v0.2.0). The public release downloads work without a GitHub account. Development builds are also available from the **Artifacts** section of each successful [desktop workflow](https://github.com/TheCrypDough/Director/actions/workflows/desktop.yml).

| System | Native download | Open |
| --- | --- | --- |
| Windows x64 | `Director-windows-x64.zip` | Extract the entire archive, then double-click `Director/Director.exe`. Keep its `_internal` folder beside the executable. |
| macOS Apple Silicon | `Director-macos-arm64.zip` | Extract and move `Director.app` to Applications or another chosen folder, then open it. Intel Macs can run from source using a compatible Python installation. |
| Linux | `Director-linux-x64.tar.gz` | Extract, then run `Director/Director` in a desktop session. The tar archive preserves executable permissions. |

The builds are unsigned development distributions. Normal operating-system trust checks still apply. Code signing and Apple notarization require the owner or release maintainer's separate credentials and release process; no signing credentials are included or requested here. The Linux target is Ubuntu 24.04 and newer compatible desktops; older glibc distributions may need a native rebuild. A build is specific to its OS and architecture, not a universal executable.

The native window offers **Open Director**, **Open my data folder**, and **Stop Director**. Keep it open while working. Closing it stops this local app instance. Launching it again while that workspace is open reopens the existing browser URL; native OS locks prevent two desktop instances from owning the same data folder. An unexpected process exit releases the lock automatically; the harmless `desktop.lock` record can remain on disk.

## Where personal work lives

Native builds store personal work outside the installed application:

| System | Default data directory |
| --- | --- |
| Windows | `%LOCALAPPDATA%\Director` |
| macOS | `~/Library/Application Support/Director` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/director` |

The data directory contains imported personal stills, the shot database, favorites, clips, production canvases, exports, and any imported knowledge. Back it up as one unit while Director is stopped. Replacing the downloaded app preserves this directory. Removing the app does not remove personal work. `DIRECTOR_DATA_DIR` can select another folder before launch. Source runs continue using repository-local `userdata/` unless this variable or `--data-dir` overrides it; moving a source workspace into the native app is a deliberate copy of that stopped workspace's data folder, not an automatic migration.

Public images and HTTPS feed updates are built in. The native app includes [Certifi's Mozilla CA bundle](https://github.com/certifi/python-certifi) for TLS verification on machines without Python installed; an existing `SSL_CERT_FILE` override is preserved. Source runs use Python's normal trust store.

## Local movie rendering and connected tools

FFmpeg is a separate, optional renderer. The download does not redistribute FFmpeg or change system software. Install an authorized [FFmpeg build](https://ffmpeg.org/download.html), place its executable on your `PATH`, and restart Director to enable MP4 storyboard rendering and clip tools. On a Mac, apps opened through Finder may not inherit your shell's PATH; launch Director's executable from a terminal with your FFmpeg PATH, or use the source launcher in that terminal. FFmpeg is unnecessary for browsing shots, canvases, favorites, or image imports. The app shows whether it detects a renderer.

Subscription and cloud production routes use the owner's separately installed and signed-in Codex, Claude or Higgsfield host. Native packaging does not bundle those tools, an account, a subscription entitlement, or automatic spending authorization. See [production.md](production.md) for the real generation and local rendering workflows.

## Run directly from source

Install Python **3.11 or newer**, then use the platform launcher in the repository, or run:

```sh
python -m director
```

On macOS/Linux your command may be `python3`. Windows can use `py -3 -m director`. Source mode needs only Python's standard library; Tk is used by the optional desktop wrapper rather than the browser server. Helpful options:

```sh
python -m director --port 0
python -m director --data-dir /your/chosen/director-data
python -m director --offline
python -m director --sync
python -m director --no-browser
```

The server binds to loopback only. `--offline` disables scheduled public-source updates; the bundled images remain available. `--sync` refreshes configured feeds once and exits. No cloud account is required for local library work.

## Build a native app

Build on the target operating system using Python 3.11+. [PyInstaller does not cross-compile](https://pyinstaller.org/en/stable/usage.html). Create one scoped build environment; the resulting app includes its own Python runtime:

```sh
python -m venv .venv-build
# Windows:
.venv-build\Scripts\python -m pip install -r requirements-build.txt
.venv-build\Scripts\python -m PyInstaller --noconfirm Director.spec
# macOS/Linux:
.venv-build/bin/python -m pip install -r requirements-build.txt
.venv-build/bin/python -m PyInstaller --noconfirm Director.spec
```

On Linux, the Python used for packaging must include Tk support (for example the appropriate `python3-tk` system package). The spec explicitly includes `static/`, `director/seeds/`, `skills/`, `docs/`, licensing and the TLS trust bundle. It excludes private runtime data and optional imageio dependencies. The resource layout follows [PyInstaller's runtime file guidance](https://pyinstaller.org/en/stable/runtime-information.html), so the same package-relative paths work in source and frozen builds.

Verify and archive the actual build:

```sh
python tools/check_bundle.py --dist dist --output frozen-smoke.json
python tools/package_desktop.py --dist dist
```

The bundle check launches the real executable with an internal non-GUI test mode, starts its actual loopback server, checks the bundled interface, loads all 24 seeded shots, retrieves an image, and checks bundled public skills and attribution. It does not upload anything, start a feed refresh, or touch a personal data directory. The archive tool packages the Windows directory, macOS app, or Linux directory and writes a SHA-256 sidecar. It refuses a bundle containing runtime database or workspace-lock files.

Windows archives use ZIP, macOS uses the native `ditto` archiver to preserve app structure, and Linux uses tar/gzip to preserve modes and symlinks. Build intermediates and archives are ignored by Git. Retain one current archive per target platform; the source, manifest and pinned direct build dependencies reproduce it.

## CI and verification boundary

`.github/workflows/desktop.yml` runs tests on Windows, macOS and Linux with Python 3.11 and 3.13. Every matrix job installs FFmpeg, checks its real executable and runs the entire test suite. Python 3.11 jobs also build and smoke-test a frozen app, then upload a downloadable native archive and checksum with 14-day retention. Workflow permissions are read-only; publishing, signing and deployment are separate actions.

The [first six-platform-job build](https://github.com/TheCrypDough/Director/actions/runs/46580859640) passed on Windows x64, macOS arm64 and Ubuntu x64. Each native runner built and smoke-tested its own application package. The desktop smoke exercises the local HTTP service, the offline film library, media and bundled resources. The Tk launcher uses a system browser for interaction. Later release checks and per-archive checksums accompany the [downloadable builds](https://github.com/TheCrypDough/Director/releases).
