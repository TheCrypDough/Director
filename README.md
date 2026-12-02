# Director

A local filmmaking workspace for Windows, macOS and Linux. Search a library of film stills, pin references to a canvas, direct a sequence with your own AI subscription, and render a film on your computer.

![Director’s library of featured film frames with reviewed shot types and a pinned reference](docs/screenshots/workspace.png)

Featured frames include *Nosferatu*, *Safety Last!*, *Sherlock Jr.* and films photographed in early two-color Technicolor. Each frame retains its edition, rights, credit and source. [Silent film editions](docs/silent-classics.md) · [Early Technicolor editions](docs/early-color.md)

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

1. Open **Shot library** and try `warm interior`. Use **Filters** to narrow by title, subject, color, camera angle, movement, lighting or composition. Open a frame for its original credit, visual notes and a full-size view. **Import shot** accepts your own stills and short MP4s.
2. Open **Projects** to create a film. Click **Canvas** at the right of the library header. Drag a shot into the drawer or use its pin button. Use **Select** to add multiple shots at once.
3. Choose **Open full canvas** to move references, add notes and edit sequence position, duration or motion prompts. Each project keeps its own canvas. Export an editable project or a standalone contact sheet that opens in any browser and prints to PDF.
4. Open **AI chat** on the left, or **Ask Director** at the bottom. Both views use the same conversation for the current project. Choose a production skill if useful. Sending uses your selected, signed-in Codex or Claude Code CLI and shares the stated project context with that host.
5. Choose **Production** to render an MP4 locally with FFmpeg. For generated footage, connect the official Higgsfield MCP in your own host, review the model and its quote, and approve generation there. The advanced direct-MCP route supports live discovery, quotes, submission and job status with an authorized token. [Production guide](docs/production.md)

## What updates

**The U.S. film edition includes 328 offline stills from 11 films.** Copyright terms for historical films differ by territory. Each film page links the exact edition’s rights notice. The opening sheet draws from 234 reviewed silent-classic frames and 70 early Technicolor frames. The existing 24 open-movie frames remain available. Use **Film** or **Shot type** above the sheet to compare subjects and framing. Each reviewed title names its shot type and what is on screen.

Director checks its maintained editions index and two Wikimedia Commons sources every six hours while open. New or revised public frame packs are verified before installation. An interrupted refresh preserves the current catalog. Use the native `--sync` command with an OS scheduler for updates while Director is closed. [Sources and scheduler](docs/sources.md)

Build optional, territory-specific collections for your own workspace where permitted. The sound-era selection includes *Charade*, *Detour*, *His Girl Friday*, *Night of the Living Dead*, *The Hitch-Hiker* and *The Stranger*. A separate working edition covers the 1937 three-strip Technicolor *A Star Is Born*. [Edition details](docs/a-star-is-born.md). REA can bring verified publisher stills or an authorized local export into the same library. [Sound-era editions](docs/sound-cinema.md) · [REA import](docs/rea-shot-import.md)

## Field guide and skills

The public installation includes **27 production skills** for direction, blocking, coverage, movement, continuity, lighting, sound, finishing and AI workflows. In **Field guide**, select a skill and choose **Use in AI chat** to apply it to the current project. An owner can import local reference folders, browse the documents and diagrams, and inspect source-linked working editions. Personal imports stay in the chosen data directory, outside Git. [Knowledge and import guide](docs/knowledge.md) · [Skill catalog](skills/manifest.json) · [NVIDIA SkillEvaluator results](docs/skill-evaluation.md)

## Data and sharing

For a review link, an operator can connect Director to an existing HTTPS static host. In the canvas export dialog, select the frames and public notes, check their rights, and publish a snapshot. You can revoke it from the same project. Local file export works without a host. [Public sharing setup](docs/sharing.md)

Director binds its editor to loopback. Boards, conversations, cached stills, imported clips and exports belong to the local workspace. Close Director before copying the entire data directory for a backup. The editable project export carries the selected canvas, reference stills and imported clip media, up to 210 MiB of media per project file. Keep a workspace backup to retain every project, conversation, and private source file. [Workspace and install details](docs/install.md)

## Development and verification

The UI uses browser modules. The source runtime uses the Python standard library. Run `python -m unittest discover -s tests -v` from the repo root. Native build instructions and smoke tests are in the install guide. The product map records the design decisions, and the tool report distinguishes observed behavior, coverage gaps and checks performed with REA and Craft Anything. [Wayfinder map](https://github.com/TheCrypDough/Director/issues/1) · [Verification report](docs/tool-verification.md)

## License and credits

Director’s original software is distributed under the **PolyForm Noncommercial License 1.0.0**. This permits noncommercial use and sharing under its terms. Commercial users should arrange permission with the rights holder. Media, fonts and packaged third-party dependencies retain their respective licenses. Shot credits travel with exported contact sheets. Director is an independent community project. [Software license](LICENSE) · [Third-party notices](docs/third-party.md) · [Frame credits](docs/sources.md)

