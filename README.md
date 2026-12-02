# Director

A local filmmaking workspace for Windows, macOS and Linux. Search a library of film stills, pin references to a canvas, direct a sequence with your own AI subscription, and render a film on your computer.

![Director's contact sheet filtered to Tears of Steel, with references pinned to the right-hand canvas](docs/screenshots/workspace.png)

Film images from *Tears of Steel*, © Blender Foundation, used under CC BY 3.0. [Film and source credits](docs/sources.md)

## Get Director

Download the archive for your operating system from [GitHub Releases](https://github.com/TheCrypDough/Director/releases) when available, or from the artifacts of a [successful desktop build](https://github.com/TheCrypDough/Director/actions/workflows/desktop.yml). Extract the archive and open Director. It opens your system browser and keeps a small launcher window running. Native packages include Python. FFmpeg is a separate prerequisite for clip editing and rendering. The [install guide](docs/install.md) lists supported architectures, workspace locations and build instructions.

To run from source, install Python 3.11 or later, then run these commands in a terminal.

```sh
git clone https://github.com/TheCrypDough/Director.git
cd Director
python -m director
```

Use `py -3 -m director` on Windows or `python3 -m director` on macOS and Linux if that is how Python is installed. You can also launch the platform-specific start script in the repository. The source app opens at `http://127.0.0.1:7123/`. Source runs use `userdata/` inside the checkout. Set `DIRECTOR_DATA_DIR` to reopen a different workspace.

## Make a first sequence

1. Open **Shot library** and try `warm interior`. Use **Filters** to narrow by title, subject, color, camera angle, movement, lighting or composition. Open a frame for its original credit, visual notes and a full-size view. **Import shot** accepts your own stills and short MP4s.
2. Open **Projects** to create a film. Click **Canvas** at the right of the library header. Drag a shot into the drawer or use its pin button. Use **Select** to add multiple shots at once.
3. Choose **Open full canvas** to move references, add notes and edit sequence position, duration or motion prompts. Each project keeps its own canvas. Export an editable project or a standalone contact sheet that opens in any browser and prints to PDF.
4. Open **AI chat** on the left, or **Ask Director** at the bottom. Both views use the same conversation for the current project. Choose a production skill if useful. Sending uses your selected, signed-in Codex or Claude Code CLI and shares the stated project context with that host.
5. Choose **Production** to render an MP4 locally with FFmpeg. For generated footage, connect the official Higgsfield MCP in your own host, review the model and its quote, and approve generation there. The advanced direct-MCP route supports live discovery, quotes, submission and job status with an authorized token. [Production guide](docs/production.md)

## What updates

Director starts with **24 credited, offline frames** from *Sintel* and *Tears of Steel*. Two enabled Wikimedia Commons sources check for reusable film imagery every six hours while Director is open. New references appear in the library after refresh. Failed requests preserve the last successful checkpoint and retry. You can pause a source, refresh immediately, or add an authorized HTTPS JSON feed. Run `python -m director --sync` from an OS scheduler if updates must continue while the interface is closed. Shot updates and application releases are independent. [Sources, licenses and feed format](docs/sources.md)

## Field guide and skills

The public installation includes **27 production skills** for direction, blocking, coverage, movement, continuity, lighting, sound, finishing and AI workflows. In **Field guide**, select a skill and choose **Use in AI chat** to apply it to the current project. An owner can import local reference folders, browse the documents and diagrams, and inspect source-linked working editions. Personal imports stay in the chosen data directory, outside Git. [Knowledge and import guide](docs/knowledge.md) · [Skill catalog](skills/manifest.json) · [NVIDIA SkillEvaluator results](docs/skill-evaluation.md)

## Data and sharing

For a review link, an operator can connect Director to an existing HTTPS static host. In the canvas export dialog, select the frames and public notes, check their rights, and publish a snapshot. You can revoke it from the same project. Local file export works without a host. [Public sharing setup](docs/sharing.md)

Director binds its editor to loopback. Boards, conversations, cached stills, imported clips and exports belong to the local workspace. Close Director before copying the entire data directory for a backup. The editable project export carries the selected canvas, reference stills and imported clip media, up to 210 MiB of media per project file. Keep a workspace backup to retain every project, conversation, and private source file. [Workspace and install details](docs/install.md)

## Development and verification

The UI uses browser modules. The source runtime uses the Python standard library. Run `python -m unittest discover -s tests -v` from the repo root. Native build instructions and smoke tests are in the install guide. The product map records the design decisions, and the tool report distinguishes observed behavior, coverage gaps and checks performed with REA and Craft Anything. [Wayfinder map](https://github.com/TheCrypDough/Director/issues/1) · [Verification report](docs/tool-verification.md)

## License and credits

Director’s original software is distributed under the **PolyForm Noncommercial License 1.0.0**. This permits noncommercial use and sharing under its terms. Commercial users should arrange permission with the rights holder. Media, fonts and packaged third-party dependencies retain their respective licenses. Shot credits travel with exported contact sheets. Director is an independent community project. [Software license](LICENSE) · [Third-party notices](docs/third-party.md) · [Frame credits](docs/sources.md)

