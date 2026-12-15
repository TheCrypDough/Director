# Director

A local filmmaking workspace for Windows, macOS and Linux. Search a library of film stills, pin references to a canvas, direct a sequence with your own AI subscription, and render a film on your computer.

**Make a film or a game cinematic.** [Connect GameBrain locally](docs/combined-studio.md) to send selected canvas cues to a private storyboard, open a specific shot and return a review to its exact frame. Finished films also offer a downloadable browser game player with skip and replay. Director’s library, canvas, skills and production tools remain available without GameBrain.

**Start in the shot library.** Use **Import shot** for individual ShotDeck JPEGs or full deck ZIPs. A deck can contain both JPEG and PNG stills. Director keeps their original bytes and filenames. Set the shot type beneath each frame. Projects, reference pixels and captions stay in your local workspace.

**Cut by frame.** Open **Projects** to pick up new imports from another window. Choose a project, open **Canvas** on the right and click a shot. Enter seconds or a whole number of frames at 24 fps. The canvas shows the duration and frame count of the cut. [How timing works](docs/production.md#timing-a-cut)

**Pick up downloaded decks automatically.** In the desktop window, select **Watch ZIP folder…** and choose where your browser saves ShotDeck exports. Director watches for deck ZIPs with the numeric ShotDeck filename prefix. For a file like `My Deck.zip`, choose **Manage followed ZIPs… → Follow ZIP…** once. Director checks new exports saved under that name, including browser copies like `My Deck (1).zip`. Open **Shot sources** to check progress and **Arrivals** to see new stills. [Setup and filename requirements](docs/sources.md#watch-downloaded-deck-zips)

**Label a batch of stills.** Choose **All shot types → Needs shot type** to find frames with blank captions. Click **Set shot type** under a still, then **Suggest shot type**. Review the full frame beside three local suggestions. Pick one or type your own and save. The labeled frame leaves the filtered list. [How framing suggestions work](docs/sources.md#review-missing-shot-types)

**Save shot links.** Drop an individual ShotDeck link onto Canvas or paste a list in **ShotDeck links**. Director matches links with verified originals. Pin the ready shots together or review a title-only export in the inspector. [Saved links and exact matches](docs/sources.md#follow-selected-shotdeck-links)

**Review arrivals.** Open **Arrivals** to see new ShotDeck stills grouped by import date. Filter to unread frames, inspect a still or drag it directly onto Canvas. If a new frame arrives during review, **Mark all as read** leaves it unread until you refresh. [Arrivals and individual JPEGs](docs/sources.md#review-arrivals)

**Find a filter by name or value.** Open **Filters** and type a term such as `Anamorphic` or `people`. Select a value to narrow the contact sheet. The **Titles** browser also uses lens size, film format and optical format when choosing its covers and frames. [Camera and people filters](docs/sources.md#camera-and-people-filters)

**Follow a film in order.** Filter the library to a single title and choose **Shot time**. Source timecodes appear alongside the shot captions. Frames without a recorded time follow the timed shots.

**Add new shots as you save them.** Choose a dedicated inbox in the desktop window. Turn on **Import by filename** in **Shot sources** to pick up individual original JPEGs and connect later MP4s to stills already in your library. [Set up the watched folder](docs/sources.md#import-by-filename)

**Build a contact sheet from clips.** Choose **All references** and filter for **Local clips**. Open a clip, choose **Save a frame**, then pick a moment from the filmstrip and enter its shot type. Director saves a full-resolution PNG, links it to the source clip and lets you pin it to the canvas. [Frame selection and source credits](docs/sources.md#save-a-frame-from-a-clip)

To get a deck ZIP in ShotDeck, open the deck’s menu, choose **Export**, then choose **ZIP**. Director imports the files you select. It has no live entitlement to ShotDeck’s subscription catalog. [Official export guide](https://help.shotdeck.com/decks/export-a-deck/) · [ShotDeck image-use guidance](https://help.shotdeck.com/content/how-can-i-use-the-images-on-shotdeck/)

## Get Director

Download Director for Windows x64, macOS on Apple Silicon or Intel, and Linux x64. Extract the archive and open Director. The launcher opens your system browser and keeps the workspace running. Each download includes Python. **Open existing workspace…** can select a source checkout’s `userdata` folder. Install FFmpeg to edit clips or render movies. [Latest GitHub release](https://github.com/TheCrypDough/Director/releases/latest) · [Installation and build guide](docs/install.md)

To run from source, install Python 3.11 or later, then run these commands in a terminal.

```sh
git clone https://github.com/TheCrypDough/Director.git
cd Director
python -m director
```

Use `py -3 -m director` on Windows or `python3 -m director` on macOS and Linux if that is how Python is installed. You can also launch the platform-specific start script in the repository. The source app opens at `http://127.0.0.1:7123/`. Source runs use `userdata/` inside the checkout. Set `DIRECTOR_DATA_DIR` to reopen a different workspace.

## Make a first sequence

1. Open **Shot library**. When the workspace contains imported ShotDeck frames, it opens on **ShotDeck**. If that collection is empty, **Director originals** opens when it contains frames. Choose **All references** to see everything. Set the shot type below any unclassified frame. Search or choose several craft values inside a filter. A clean installation starts with an empty catalog.
   Choose **Contact sheet**, **Large frames**, or **List** from the shot layout control. The choice follows the workspace when you reopen it. **Full screen** keeps the Canvas and the other workspace controls accessible.
   Put new ShotDeck exports into the inbox. When an original JPEG and MP4 have matching names such as `Film_AB12CD34.jpg` and `Film_AB12CD34.mp4`, Director checks that a video frame matches the still before importing both. Open **Matching motion** in the still inspector. [ShotDeck import guide](docs/sources.md#automatically-import-matching-motion-exports)
2. Open **Projects** to create a film. **Canvas** in the top-right corner opens your project drawer from every page or dialog. Drag a shot into it, or drop on the closed **Canvas** button. Visual matches, related shots and other shots from the same title also support direct dragging. Drag a pin out onto **Drop to unpin** to remove it from the project. Dropping it into an unsent chat draft copies the frame title and keeps the pin.
3. Choose **Open full canvas** to move references, add notes and edit sequence position, duration or motion prompts. Each project keeps its own canvas. Export an editable project, a printable contact sheet, or a **Still deck (ZIP)** containing the images in sequence and a manifest with project notes and credits.
4. Open **AI chat** on the left, or **Ask Director** at the bottom. Both views use the same conversation for the current project. Choose a production skill if useful. Sending uses your selected, signed-in Codex or Claude Code CLI and shares the stated project context with that host. Choose **Use in production** on a saved reply to review it and save it to the project brief or an individual shot’s motion prompt.
5. Choose **Production** to render an MP4 locally with FFmpeg. Choose **Fit entire shot** to keep every edge of mixed landscape and portrait frames. It holds stills steady and uses black bars where needed. **Fill frame** keeps the original center crop and slow push on stills. Both landscape and portrait have 1080p options. Add a soundtrack from your computer and enable **Include audio from clips** to mix it with the sound from imported footage. Use **Sign in to Higgsfield** there to connect your account, or work through Higgsfield MCP in your own AI host. Review the quote before approving generation. Use **Add completed MP4** to bring a take back to the canvas. Choose **Library clip** to search for an already imported MP4 and attach it to its storyboard shot. [Production guide](docs/production.md)

Try a craft description such as “two people talking” or “close-up at night without handheld camera” in **Search shots**. Filter the library and **Titles** by media type when that information is available. Open a shot to browse related frames, see its recorded source timecode, or choose **Calculate still palette** to sample the local image. **Find by image** and **Find visually similar stills** compare colors and light placement with local FFmpeg. [Source and matching guide](docs/sources.md#visual-matching-and-title-discovery)

To match a look across films, choose **Color** in the library. Enter a hex value, pick a color or try one of eight lighting gel previews. Choose **Find closest shots** and drag a result to **Canvas**. You can also select any swatch from **Calculate still palette** to use a color already in your scene. [How Director matches colors](docs/sources.md#find-by-color)

In **Titles**, combine camera, lens, aspect ratio, release year and story period. Choose **Details** to compare frames and drag one onto **Canvas**. Create a collection across films by entering its name under **Collections** when you import or edit each shot. [Title filters and collections](docs/sources.md#visual-matching-and-title-discovery)

Open **Discover** to browse releases and search for directors, cinematographers or performers in the selected collection. Click a card to see its matches, or drag its image to **Canvas** to pin that frame. To explore the library in a different order, choose **Random** under **Sort shots**. The order survives page changes and reloads. **Shuffle again** starts a new order on page one.

Choose **Image content** in the library to search for what’s visible in your stills. Use **Download search model** for the one-time 155 MB download. Director then indexes and searches your stills on this computer, inside the current collection and filters. Use **Metadata** to search for a film, lens, camera or recorded shot type. [Local image search](docs/sources.md#image-content-search)

Choose **All references** and **Clip content** to find a moment inside a local MP4. Describe a visible subject such as a bird spreading its wings. Open a result to pause on its best sampled frame or preview it in the grid. You can pin the clip or save that moment as a still. Clip search uses the same model and needs FFmpeg and FFprobe. [Search inside clips](docs/sources.md#search-inside-clips)

Use **Motion availability** in the library filters to find **Local clips** or **Stills with matching clips**. Combine it with the collection, text search, and craft filters. Open a matching still to switch to its clip. You can pin either reference to Canvas and keep its original media type. Drag **Pin clip to canvas** to place the selected clip from the inspector.

To see what happens immediately before or after a still, choose **Find frame in clip** in the inspector. Director compares the image with frames in the selected local MP4, pauses on the closest verified match and shows the frame number and time within the clip. [Finding a still in a clip](docs/sources.md#find-a-still-in-a-clip)

If an imported MP4 shows a black screen or plays without sound, open the clip and choose **Make playable preview**. Director uses local FFmpeg to create a temporary H.264 copy with AAC audio when present. Your canvas and exports keep the original file. [Previewing an imported clip](docs/production.md#preview-an-imported-clip)

In **Titles → Details**, choose a release to read or edit its synopsis and watch links. You can open the shots for that release directly from the details. Drag a cover from the grid, list or details into Canvas to pin its source shot. The synopsis and links are saved in the local workspace.

Use **Organize shot** in the inspector or **Organize selected** in the library to move references to Archive or Trash. **Archive & Trash** lists references you can restore. Existing projects can still open a pinned reference while it is archived or in Trash.

Use **Projects → New folder** to organize projects and sub-decks. From a still or a selection, **Add to project** can add those references to several decks in one action or create a new deck. Search by title or folder path inside the picker. The same canvas remains active after adding to other projects. Canvas contact sheets support portrait or landscape layouts, one to four columns and optional notes.

### Download a presentation PDF

In **Shot library**, choose **Select**, pick references in the order you want them to appear and click **Download presentation PDF**. Selections carry across pages. The download leaves the current canvas unchanged.

For a sequence, choose **Export** on the full canvas. Clear **Include project and frame notes** to leave out notes and text cards. Choose **Download presentation PDF** for a widescreen slide per frame. Use the bookmarks to jump between films and the credits appendix. The PDF uses local stills and clip posters, keeps the full picture in view and includes source credits. No video or sound is embedded. Keep private references within their permitted audience.

For a multi-column printout, choose **Open print preview** or **Download contact sheet (HTML)**. Choose **Still deck (ZIP)** if you need the separate image files.

## What updates

Your workspace has a private feed of imported ShotDeck references. It lists the original images and their saved framing labels, and updates when another export arrives. [Private feed and pagination](docs/sources.md#private-shotdeck-feed)

For credited open-film stills, documentary references and Director camera studies, add the **Community Reference Feed** in Sources. Director checks for new releases on its regular refresh schedule, verifies each new image against the publisher’s SHA-256 checksum and files it under **All references**. [Setup and collection filter](docs/sources.md#community-reference-feed)

In the Field guide, drag a linked still or clip straight to the Canvas button or the open drawer. You can also open a clip and choose **Pin to canvas**. Timed excerpts work with playable previews. Pins keep the original media. [Using local references](docs/knowledge.md#organization-and-skills)

Open **Shot library**, select **ShotDeck** and choose **Browse announcements**. Search the latest ten [Tuesday Drops](https://community.shotdeck.com/tuesday-drops/) by title or release year. Filter by media type, announcement date or whether you have matching shots. **Show article images** loads public thumbnails on demand. Select a thumbnail to enlarge it. Title links open ShotDeck, while local shot counts open Director. [How matching and refresh work](docs/sources.md#browse-announced-titles)

Select one or more personal deck ZIPs in the import picker. Director keeps successful imports and lets you retry any files that fail. Use **Choose inbox folder** in the desktop window, or save exports in `shotdeck-inbox` inside your Director data folder. Director imports the ZIPs and exact-linked MP4s with metadata sidecars. Choose **Process inbox** in **Shot sources** to check a local batch immediately. Schedule `--sync --due-only` to check the inbox with the app closed and refresh remote feeds on their own schedules. Repeat exports preserve your pins and framing edits. **New on ShotDeck** opens the publisher’s current releases. Other configured feeds refresh under **All references**. [ShotDeck export and motion guide](docs/sources.md#shotdeck-references) · [Scheduling instructions](docs/sources.md#refresh-with-the-interface-closed)

## Field guide and skills

Open **Field guide for this shot** in the inspector or the canvas direction editor. Director finds passages in your imported notes and suggests skills for the selected frame. Follow a citation to read its context, or choose **Draft in AI chat** to prepare an editable question. Review the draft before sending. Source excerpts stay local, and including private skill instructions requires a separate choice.

The public installation includes **27 production skills** for direction, blocking, coverage, movement, continuity, lighting, sound, finishing and AI workflows. In **Field guide**, select a skill and choose **Use in AI chat** to apply it to the current project. Use the desktop launcher’s **Open existing workspace…** to reopen a populated Director data folder, or **Import reference folders…** to bring in source documents, diagrams and working editions. Field guide documents can open linked local stills, timed clips and companion files. Personal imports stay in the chosen data directory, outside Git. [Knowledge and import guide](docs/knowledge.md) · [Skill catalog](skills/manifest.json) · [NVIDIA SkillEvaluator results](docs/skill-evaluation.md)

## Data and sharing

For a working session on the same local network, choose **Live review** on the full canvas. Invite a viewer or editor with a private code. Editors can adjust captions, durations and order. Notes and eligible previews are optional. Two people with an identical reference can opt in to match their own local copies. [Start a live review](docs/sharing.md#live-review-on-a-local-network)

For a review link, an operator can connect Director to an existing HTTPS static host. In the canvas export dialog, select the frames and public notes, check their rights, and publish a snapshot. You can replace or revoke its link from the same project. Local file export works without a host. [Public sharing setup](docs/sharing.md)

Director binds its editor to loopback. Boards, conversations, cached stills, imported clips and exports belong to the local workspace. Close Director before copying the entire data directory for a backup. The editable project export carries the selected canvas, reference stills and imported clip media, up to 210 MiB of media per project file. Keep a workspace backup to retain every project, conversation, and private source file. [Workspace and install details](docs/install.md)

## Development and verification

The UI uses browser modules. The source runtime uses the Python standard library. Run `python -m unittest discover -s tests -v` from the repo root. Native build instructions and smoke tests are in the install guide. The product map records the design decisions, and the tool report distinguishes observed behavior, coverage gaps and checks performed with REA and Craft Anything. [Wayfinder map](https://github.com/TheCrypDough/Director/issues/1) · [Verification report](docs/tool-verification.md)

## License and credits

Director’s original software is distributed under the **PolyForm Noncommercial License 1.0.0**. This permits noncommercial use and sharing under its terms. Commercial users should arrange permission with the rights holder. Media, fonts and packaged third-party dependencies retain their respective licenses. Shot credits travel with exported contact sheets. Director is an independent community project. [Software license](LICENSE) · [Third-party notices](docs/third-party.md) · [Frame credits](docs/sources.md)

