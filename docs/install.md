# Install and distribute Director

This is the canonical installation and build guide. The app reports its version through the local session endpoint, and the build verification report checks that version against the source.

## Desktop download

The native build packages Python, Director's interface, 27 public production skills and the installation guides. A fresh workspace has zero images and zero remote feeds. The app opens in the system browser and the native window controls its lifetime. Original code and skills use the [PolyForm Noncommercial License 1.0.0](../LICENSE). The bundled interpreter, libraries and font retain their [third-party notices](third-party.md).

Get the archive and matching `.sha256` file for your system from the latest release. The public release downloads work without a GitHub account. Development builds are available from **Artifacts** on a successful desktop workflow run. [Latest Director release](https://github.com/TheCrypDough/Director/releases/latest) · [Desktop workflow](https://github.com/TheCrypDough/Director/actions/workflows/desktop.yml)

| System | Native download | Open |
| --- | --- | --- |
| Windows x64 | `Director-windows-x64.zip` | Extract the entire archive, then double-click `Director/Director.exe`. Keep its `_internal` folder beside the executable. |
| macOS Apple Silicon | `Director-macos-arm64.zip` | Extract and open `Director.app`. |
| macOS Intel | `Director-macos-x64.zip` | Extract and open `Director.app`. |
| Linux | `Director-linux-x64.tar.gz` | Extract, then run `Director/Director` in a desktop session. The tar archive preserves executable permissions. |

The builds are unsigned development distributions. Normal operating-system trust checks still apply. Code signing and Apple notarization require the owner or release maintainer's separate credentials and release process; no signing credentials are included or requested here. The Linux target is Ubuntu 24.04 and newer compatible desktops; older glibc distributions may need a native rebuild. A build is specific to its OS and architecture, not a universal executable.

Keep the native window open while working. **Open Director** opens the active workspace in your browser. **Open my data folder** opens that workspace in your file manager. **Stop Director** closes the local server. A second launch of the same version reopens the running workspace in your browser. OS locks keep two instances from writing to the same workspace.

Choose **Open existing workspace…** to use a populated Director data folder, such as the checkout's `Director/userdata`. Open that folder directly to see its Knowledge files, private skills, projects and boards in the downloaded app. The launcher shows the current folder and remembers the selection for future desktop launches and native `--sync` runs. An explicit `DIRECTOR_DATA_DIR` or `--data-dir` override still takes precedence where supported.

If a different version already owns the chosen workspace, the desktop launcher shows its running version and waits for your choice. **Open running workspace** returns to the current session. To upgrade, close the older Director using **Stop Director** or `Ctrl+C` in its source terminal, then choose **Retry** in the new launcher. If the other instance is still starting and its version is unavailable, choose **Retry** to check again. If the running version is newer, **Open running workspace** returns to that version. **Cancel** closes the prompt. The source launcher prints a version conflict and exits with code `2`.

The first open of an older workspace builds or upgrades the catalog's browse and search indexes. That work takes longer and uses additional SQLite storage for large existing catalogs. With the previous version closed, a [headless refresh](sources.md#refresh-with-the-interface-closed) with the new executable can build the indexes before opening the desktop window. Director uses SQLite FTS5 for narrowly targeted keyword queries when the installed SQLite build supports it. Other queries use the full catalog scorer.

To build a new Knowledge library, choose **Import reference folders…**. Select one source folder and choose **Yes** to add another or **No** to start importing. Director copies the originals into the current workspace, reports file and private skill counts, and opens Knowledge in your browser.

## Where personal work lives

Native builds store personal work outside the installed application:

| System | Default data directory |
| --- | --- |
| Windows | `%LOCALAPPDATA%\Director` |
| macOS | `~/Library/Application Support/Director` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/director` |

The data directory contains imported personal stills, the shot database, favorites, clips, production canvases, exports, and imported knowledge. Back it up as one unit while Director is stopped. Replacing or removing the downloaded app preserves this directory. The command-line source server starts in repository-local `userdata/` unless `DIRECTOR_DATA_DIR` or `--data-dir` overrides it.

If an existing board or edited reference uses a still from a previous bundled catalog, copy the old app's `director/seeds` directory into your stopped workspace as `legacy-seeds` before replacing the app. Director checks each referenced JPEG against its saved hash and copies matching files into the workspace's media folder.

The native app includes Certifi's Mozilla CA bundle for TLS verification when you configure an HTTPS feed. Director honors an existing `SSL_CERT_FILE` override. Source runs use Python's normal trust store. [Certifi](https://github.com/certifi/python-certifi)

## Local movie rendering and connected tools

FFmpeg is a separate, optional renderer. The download does not redistribute FFmpeg or change system software. Install an authorized [FFmpeg build](https://ffmpeg.org/download.html), place its executable on your `PATH`, and restart Director to enable MP4 storyboard rendering and clip tools. On a Mac, apps opened through Finder may not inherit your shell's PATH; launch Director's executable from a terminal with your FFmpeg PATH, or use the source launcher in that terminal. FFmpeg is unnecessary for browsing shots, canvases, favorites, or image imports. The app shows whether it detects a renderer.

Subscription and cloud production routes use the owner's separately installed and signed-in Codex, Claude or Higgsfield host. Native packaging does not bundle those tools, an account, a subscription entitlement, or automatic spending authorization. See [production.md](production.md) for the real generation and local rendering workflows.

The desktop download includes Director's read-only canvas MCP server. Add it to a local MCP host as a stdio server, using the executable below and the arguments `--mcp --data-dir "/absolute/path/to/your/workspace"`. Use the workspace shown by **Open my data folder**. The host starts the bridge as needed with no separate Python installation or Director window.

| System | Executable inside the extracted download |
| --- | --- |
| Windows | `Director\Director-MCP.exe` |
| macOS | `Director.app/Contents/MacOS/Director-MCP` |
| Linux | `Director/Director` |

On Windows, keep both executables beside their shared `_internal` folder. On macOS, point the host at the executable inside the app bundle.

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

The server binds to loopback. The default scheduler checks the workspace’s `shotdeck-inbox` folder for new personal deck exports and [matching JPEG and MP4 files](sources.md#automatically-import-matching-motion-exports). It refreshes configured sources when due. `--offline` disables the scheduler. `--sync` checks both the inbox and configured feeds once and exits. To refresh the public title index as part of a scheduled run, add `--tuesday-drops` to `--sync --due-only`. The command fetches title metadata only. [Announcements and previews](sources.md#browse-announced-titles)

For local motion search, install both FFmpeg and FFprobe, then choose **Download search model** in the library. Include `--index-search` with `--sync --due-only` to prepare new stills and MP4s without opening the interface. [How clip search works](sources.md#search-inside-clips)

Source installations use Python’s SQLite module with JSON support, included in the native downloads.

## Build a native app

Build on the target operating system using Python 3.11, the version used by the native build matrix. Create a scoped build environment for the target platform. The resulting app includes its own Python runtime. [PyInstaller platform support](https://pyinstaller.org/en/stable/usage.html)

```sh
python -m venv .venv-build
# Windows:
.venv-build\Scripts\python -m pip install -r requirements-build.txt
.venv-build\Scripts\python -m PyInstaller --noconfirm Director.spec
# macOS/Linux:
.venv-build/bin/python -m pip install -r requirements-build.txt
.venv-build/bin/python -m PyInstaller --noconfirm Director.spec
```

On Linux, the Python used for packaging must include Tk support, such as the appropriate `python3-tk` system package. The spec bundles the web interface, skills, Markdown documentation, license notices, TLS trust bundle and image-search runtimes. Director downloads the optional model separately when you choose to install it. Fresh installations start with an empty shot library and disabled public feeds. The same package-relative paths work in source and frozen builds. [PyInstaller runtime file guidance](https://pyinstaller.org/en/stable/runtime-information.html)

Verify and archive the actual build:

```sh
python tools/check_bundle.py --dist dist --output frozen-smoke.json
python tools/package_desktop.py --dist dist
```

The bundle check starts the executable's loopback server in a temporary workspace and checks the bundled interface, skills and license notices. It verifies the empty library and disabled feeds, checks the workspace switch and two-folder reference import, and checks that both ZIP upload and headless inbox sync preserve a synthetic JPEG byte for byte. It exercises the frozen image-search runtimes with synthetic inputs and checks for accidentally bundled model files. It also starts the packaged MCP server through stdio and checks an eligible synthetic frame and the text-only behavior for a protected frame. The JSON report records these results. The archive tool packages the Windows directory, macOS app, or Linux directory and writes a SHA-256 sidecar. It rejects packages containing workspace data or legacy sample assets.

Windows archives use ZIP, macOS uses the native `ditto` archiver to preserve app structure, and Linux uses tar/gzip to preserve modes and symlinks. Build intermediates and archives are ignored by Git. Retain one current archive per target platform. Use the source and pinned build dependencies to reproduce it.

## CI and verification boundary

`.github/workflows/desktop.yml` runs tests on Windows, macOS and Linux with Python 3.11 and 3.13. Every matrix job installs FFmpeg, checks its real executable and runs the entire test suite. Python 3.11 jobs also build and smoke-test a frozen app, then upload a downloadable native archive and checksum with 14-day retention. Workflow permissions are read-only; publishing, signing and deployment are separate actions.

The first six-platform-job build passed on Windows x64, macOS arm64 and Ubuntu x64. Each runner built and smoke-tested its own native package. The Tk launcher uses a system browser for interaction. Release checks and per-archive checksums accompany the downloads. [First desktop CI run](https://github.com/TheCrypDough/Director/actions/runs/46580859640), [Downloadable builds](https://github.com/TheCrypDough/Director/releases)
