# Director

A local filmmaking workspace for Windows, macOS and Linux. Search a library of film stills, pin references to a canvas, direct a sequence with your own AI subscription, and render a film on your computer.

**The shot library opens on your own ShotDeck deck exports.** Import a deck ZIP to see its original JPEGs and set the framing beneath each image. Projects, reference pixels and captions stay in your local workspace.

To get a deck ZIP in ShotDeck, open the deck’s menu, choose **Export**, then choose **ZIP**. Director imports the files you select. It has no live entitlement to ShotDeck’s subscription catalog. [Official export guide](https://help.shotdeck.com/decks/export-a-deck/) · [ShotDeck image-use guidance](https://help.shotdeck.com/content/how-can-i-use-the-images-on-shotdeck/)

## Get Director

Download Director 0.2.0 for Windows x64, Apple Silicon macOS or Linux x64 from [GitHub Releases](https://github.com/TheCrypDough/Director/releases/tag/v0.2.0). Extract the archive and open Director. The launcher opens your system browser and keeps the workspace running. Each download includes Python. Install FFmpeg to edit clips or render movies. [Installation and build guide](docs/install.md)

To run from source, install Python 3.11 or later, then run these commands in a terminal.

```sh
git clone https://github.com/TheCrypDough/Director.git
cd Director
python -m director
```

Use `py -3 -m director` on Windows or `python3 -m director` on macOS and Linux if that is how Python is installed. You can also launch the platform-specific start script in the repository. The source app opens at `http://127.0.0.1:7123/`. Source runs use `userdata/` inside the checkout. Set `DIRECTOR_DATA_DIR` to reopen a different workspace.

## Make a first sequence

1. Open **Shot library**, choose **Import a ShotDeck deck** and select your exported ZIP. A private import preserves the original JPEG bytes. Set the shot type under a frame, then search or filter the collection. **All references** opens your other imports and sample sources.
2. Open **Projects** to create a film. Click **Canvas** at the right of the library header. Drag a shot into the drawer or use its pin button. Use **Select** to add multiple shots at once.
3. Choose **Open full canvas** to move references, add notes and edit sequence position, duration or motion prompts. Each project keeps its own canvas. Export an editable project or a standalone contact sheet that opens in any browser and prints to PDF.
4. Open **AI chat** on the left, or **Ask Director** at the bottom. Both views use the same conversation for the current project. Choose a production skill if useful. Sending uses your selected, signed-in Codex or Claude Code CLI and shares the stated project context with that host.
5. Choose **Production** to render an MP4 locally with FFmpeg. For generated footage, connect the official Higgsfield MCP in your own host, review the model and its quote, and approve generation there. The advanced direct-MCP route supports live discovery, quotes, submission and job status with an authorized token. [Production guide](docs/production.md)

## What updates

The ShotDeck view changes when you import a deck. Import a newer export to add new frames. The local catalog deduplicates matching images. Other authorized feeds and the existing sample library are available in **All references**. Feed refreshes run every six hours by default and never add their imagery to the ShotDeck view. You can schedule the native `--sync` command to refresh configured feeds while the interface is closed. [Sources and scheduler commands](docs/sources.md#refresh-with-the-interface-closed)

## Field guide and skills

The public installation includes **27 production skills** for direction, blocking, coverage, movement, continuity, lighting, sound, finishing and AI workflows. In **Field guide**, select a skill and choose **Use in AI chat** to apply it to the current project. An owner can import local reference folders, browse the documents and diagrams, and inspect source-linked working editions. Personal imports stay in the chosen data directory, outside Git. [Knowledge and import guide](docs/knowledge.md) · [Skill catalog](skills/manifest.json) · [NVIDIA SkillEvaluator results](docs/skill-evaluation.md)

## Data and sharing

For a review link, an operator can connect Director to an existing HTTPS static host. In the canvas export dialog, select the frames and public notes, check their rights, and publish a snapshot. You can revoke it from the same project. Local file export works without a host. [Public sharing setup](docs/sharing.md)

Director binds its editor to loopback. Boards, conversations, cached stills, imported clips and exports belong to the local workspace. Close Director before copying the entire data directory for a backup. The editable project export carries the selected canvas, reference stills and imported clip media, up to 210 MiB of media per project file. Keep a workspace backup to retain every project, conversation, and private source file. [Workspace and install details](docs/install.md)

## Development and verification

The UI uses browser modules. The source runtime uses the Python standard library. Run `python -m unittest discover -s tests -v` from the repo root. Native build instructions and smoke tests are in the install guide. The product map records the design decisions, and the tool report distinguishes observed behavior, coverage gaps and checks performed with REA and Craft Anything. [Wayfinder map](https://github.com/TheCrypDough/Director/issues/1) · [Verification report](docs/tool-verification.md)

## License and credits

Director’s original software is distributed under the **PolyForm Noncommercial License 1.0.0**. This permits noncommercial use and sharing under its terms. Commercial users should arrange permission with the rights holder. Media, fonts and packaged third-party dependencies retain their respective licenses. Shot credits travel with exported contact sheets. Director is an independent community project. [Software license](LICENSE) · [Third-party notices](docs/third-party.md) · [Frame credits](docs/sources.md)

