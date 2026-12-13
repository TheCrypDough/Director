# REA and Craft Anything verification

Version 12 · 2026-12-12. Canonical record of the member-screen walkthrough and local tool runs. The earlier REA runs on publisher documentation used inert local HTML with outbound requests blocked. The member observations come from the signed-in browser's visible controls. REA inspected Director separately on loopback.

## Scope and provenance

ShotDeck's November 18, 2026 product announcement describes natural-language search with craft filters, clip trimming and MP4/GIF export, curated discovery, favorites and deck organization, PDF export, public links and mobile access. The Help Center article documents deck-level viewer and editor roles, a public view limited to 50 images, link rotation, and folder sharing with an independently copied folder structure. These are the publisher's workflow descriptions. [Product announcement](https://community.shotdeck.com/introducing-the-all-new-shotdeck/), [Help Center article](https://help.shotdeck.com/decks/share-you-decks/).

The small [public-reference-workflow.js](evidence/public-reference-workflow.js) artifact is Director's earlier requirement model of the announcement. REA parsed it as a separate check. The newer document runs used the publisher's actual prose and heading structure, and the resulting workflow comparison is a manual assessment.

## Public release discovery

Director 0.3.57 reads individual title links in the publisher's ten most recent Tuesday Drops. The December 12 check found 606 distinct entries across four media types. Of those entries, 560 linked to a supported public article thumbnail. Those counts describe a rolling editorial feed. They do not measure subscriber catalog size or original JPEG imports.

REA inspected Director's local Shot sources page in an isolated workspace. It identified the search, year and date controls, the article image option and the local link for *The Odyssey*. The local link opened the 2026 release in the ShotDeck collection. Layout checks covered six widths from 320 to 1440 pixels. The browser connected only to Director. The server read the public feed and requested visible thumbnails when enabled. No member session was used for this check.

## Signed-in screen inventory

The paid walkthrough followed the main navigation and opened title, shot, deck, export, sharing, notifications and account surfaces. The descriptions below record behavior observed on December 2. Screen arrangements, graphics and publisher content belong to ShotDeck. Director implements its workflows in the contact-sheet, project and canvas interface described in [Director's design](../DESIGN.md).

| Screen or state | Observed member behavior | Director coverage and gaps |
| --- | --- | --- |
| Discover | Images lead into current titles. Separate sections surface trending films and role-based filmmaker and performer lists. | Discover groups local releases by year and media type. It searches director, cinematographer and shot-specific performer credits, with links to filtered shots and draggable covers. Recent stills and craft shortcuts use the selected collection. Publisher trends and curation need a source. |
| Titles | Search, poster, list and text views, multi-select, and filters for release year, genre, media type, time period, technical specifications and curated collections. | Grid, list and text modes support camera, lens, lens size, film format, optical format, aspect ratio and story-period filters, named local collections, release year, media type, genre and multi-title browsing. Title covers use actual local frames with shot sizes. Publisher posters and editorial groupings remain outstanding. |
| Title details | Credits and featured frames in a detail sheet. **See all shots** opens a title-filtered library with a synopsis and provider links. | Title details show up to six local frames from the selected release, local credits, a synopsis and named watch or source links. Choose a release to scope its details, cover and shot results. Director reads links saved in the workspace. Publisher-featured selections and automatic provider availability remain outstanding. |
| Shots | Search and visual-query button, active filters, several grid and list modes, a full-screen control, multi-select and release, popularity, recent and random sort choices. | Contact sheet, large frames and list preserve framing captions and selection. Full screen retains the canvas and the workspace controls. Local metadata and craft-phrase search, visual matching, multi-select, facets and sorting remain available across layouts. Random keeps a reproducible order through paging, filtering and reload. Shuffle again starts a new order. **Shot time** sorts the local gallery by recorded source position and displays timecodes below the frames. **Find a filter** searches labels and options. Number of people, lighting type, lens size, film format and optical format use recorded values. **Color** ranks representative pixel colors across filtered shots. A custom picker, hex input and eight approximate lighting gel previews are available. Publisher popularity and demographic filters remain outstanding. |
| Shot inspector | Large still, deck and favorite actions, color palette, tags, distinct frame size and shot classification, crew and timecode. Separate tabs show related compositions and more frames from the same title. Motion controls offer play, edit and download where available. | The inspector includes still details, pinning, favorites, ownership labels, a local palette, visual matching and clip trimming. It opens same-title frames and related craft metadata. Separate classifications are editable, filterable and shown beneath framing. **Find frame in clip** seeks within an imported MP4 with the same shot ID using local image matching. The film's recorded timecode and the local playback position are separate. |
| Saved links | A shot address can include both a movie filter and a shot ID. | Save individual addresses, import selected originals, visually confirm a title-only deck frame and pin the matches. The [isolated browser test](../tests/shotdeck_links_browser.cjs) covers these actions at desktop and phone widths using synthetic images. The official catalog opens separately in the browser. |
| Add to deck | A searchable picker carries the current single or multi-shot selection into one or more destinations. | Search local project and deck names by path, select several destinations and add shots in one action. The active canvas stays open and a repeat submission preserves existing pins. |
| Decks and Favorites | Search deck names, create decks or folders, browse favorites, sort and select deck contents, and add an individual caption. | Projects, nested decks, favorites, sequence ordering and shot notes work locally. The project sidebar and canvas provide the workflow. |
| Archive and Trash | Separate lists for folders, decks and shots. Deck actions include archive and trash, and the Trash view exposes permanent emptying. | Project, deck and individual shot lifecycle with restore. Hidden references leave active library and feed results. Their existing pins and original media remain usable. Permanent purge remains outstanding. |
| Export | The paid account offered full-size JPG ZIP or presentation PDF for the selected deck. | Private ShotDeck ZIP intake, Director still ZIPs, presentation PDFs from selected shots and canvases, printable contact sheets and editable project files. Select multiple source ZIPs to import independently in order. Opt in to automatic import of individual original JPEGs and matching MP4s from a dedicated local inbox. |
| Share | The dialog exposes account invitations with access roles and a view-only link. | Revocable static snapshots and one-to-one live review with viewer and editor roles on the local network. Account invitations, persistent memberships and hosted multi-user editing remain outstanding. |
| Community | A separate public editorial site covers news, Tuesday Drops, articles, interviews and recreations. | The sources screen links to the publisher's drop announcements. Director's field guide contains local craft resources. |
| Notifications and account menu | All/Unread views and routes to account, help, title suggestions and gifting. | Arrivals provides All and Unread views for imported original stills. Read status persists across restarts and restores. The badge follows local imports. Publisher account notifications, suggestions and gifting are outside the workspace. |

On December 12, the signed-in title view opened a gallery in **Shot time** order with a collapsible title summary. The export menu offered JPG, MP4 and GIF. Director uses the recorded source time for chronological browsing. Individual clip downloads remain a publisher-side action. A second inspection confirmed separate controls for lens size, lighting type, film format, optical format and number of people, with a six-or-more group. The inspector can omit lens size or the optical description. Director keeps those fields blank when the source is silent.

On December 12, the signed-in shot inspector offered a JPEG export separately from the MP4. The selected still matched the source ID, film timecode and a decoded frame in an existing clip. The original JPEG and account details stay outside the repository. REA observed the Arrivals heading, read controls, unread filter and framing in an isolated Director workspace. The [browser regression](../tests/browser_smoke.cjs) exercises an additional inbox arrival during bulk review and verifies that it stays unread.

REA 7.0.0 observed the 0.3.2 inspector and destination picker on a clean loopback fixture. The inspector showed its same-title comparison, return control, library link, the source timecode 00:01:04 and the swatch #554E76 calculated from a synthetic still. In Chromium, the comparison included another frame from the matching release year and omitted a different-year film with the same name. The picker exposed its search control, both selected projects and the two-destination status. The [browser regression](../tests/browser_smoke.cjs) also checks media-type selection, visual search across filtered views and opening the full canvas while a pin request completes.

In 0.3.3, REA also observed the accessible shot layout selector, all three layout options, full-screen action, framing labels and Canvas control. Chromium verified that layout changes keep keyboard focus and selected shots, persist across a delayed save and navigation, and leave Canvas usable in full screen. The masthead keeps the exit action available when leaving the gallery. Large frames use a single column on narrow screens and when a drawer would otherwise make the two layouts the same size.

### Color search

REA inspected the local color picker and results using an isolated copy of the library. A steel blue search ranked all 80 imported stills and narrowed to 26 close matches. The [browser regression](../tests/color_search_browser.cjs) uses generated JPEGs. It checks ranking past the first 32 candidates, keyboard selection, filtering, narrow screens, inspector swatches and dragging a result to the Canvas. No subscriber image is part of the test data.

### Filmstrip and frame capture

On 0.3.51, REA inspected Titles and the release gallery on a separate copy of the local catalog. Across 22 overlapping collections, all title counts agreed with the corresponding library results. Together the collections covered 79 distinct original stills. The gallery displayed six labeled frames. A browser drag to the dialog's Canvas saved the selected shot ID. The same frame opened in the inspector at a viewport width of 390 pixels with no horizontal overflow. The automated browser journey also checked the separate story-period and release-year fields on synthetic data.

On 0.3.50, REA inspected Discover, a performer search at 390 pixels and Random sorting in Chrome on an isolated copy of a local library. The browser opened a title and each of the three roles, dragged a performer cover onto a temporary canvas and verified the saved shot ID. Paging returned all 79 selected references exactly once across four pages. Pages two through four retained the same order on reload. Shuffle again returned to page one with a different order. The [Discover tests](../tests/test_discover.py) and [shuffle tests](../tests/test_shuffle.py) use synthetic fixtures.

On 0.3.49, REA recorded the frame chooser and the saved still inspector in an isolated local Chrome session. The test used a synthetic clip with an abrupt color inversion at one second. It checked both suggested shots, selected the second, pinned the saved still, verified duplicate handling and reopened the source clip. The 390-pixel dialog fit without horizontal overflow. The [browser journey](../tests/browser_smoke.cjs) covers the private source flag and actual clip position. The [decoder tests](../tests/test_clip_frames.py) check variable-rate boundaries and decoded pixels.

### Live review

On 0.3.48, the [two-workspace test](../tests/live_review_browser.cjs) uses separate Director data directories, loopback servers and Chrome contexts. The host shares an eligible preview and the guest independently renders an identical local reference. The test covers viewer and editor roles, direct edit requests without editor access, hidden note cards, simultaneous drafts, changing permissions, ending access and an outside change to the project. Both browsers ran on one machine. A connection between separate physical computers remains unverified. See [setup and limits](sharing.md#live-review-on-a-local-network).

### Presentation export

On 0.3.47, REA observed **Download presentation PDF** and the selected count in the local shot library. A Chromium check selected 79 references across four pages in film order on an isolated workspace. An independent PDF reader rendered each slide and checked the destinations of all 21 film bookmarks and the appendix. The [browser regression](../tests/browser_smoke.cjs) checks library selection, Canvas with and without notes, and the cross-reference offsets of each downloaded PDF. No private media or local project data is included in the release.

### Paid deck import

A new reference deck contained three selected frames from *The History of Sound*. The browser's official export produced a ZIP of three JPGs. Director's local import kept their filenames and served each image byte for byte. Replaying the ZIP added zero duplicates. Framing and classifications were checked against the three member inspector views. Director records the distributor's 2025 release year. These selected images live in the owner's workspace. Only code and documentation belong in the repository. [Export guide](https://help.shotdeck.com/decks/export-a-deck/) · [ShotDeck terms](https://crunch.shotdeck.com/welcome/terms) · [Distributor credits and release year](https://mubi.com/en/gb/films/the-history-of-sound)

### REA browser measurements

The official REA 7.0.0 `inspect-web-page` command ran against three states of a temporary Director workspace. Chromium was limited to that workspace's loopback origin. The title preview used a synthetic fixture still. The member account was observed separately using the in-app browser, and these tool records contain only local Director evidence.

| Director screen | DOM nodes | Accessibility nodes | Verified controls |
| --- | ---: | ---: | --- |
| Deck ZIP picker | 241 | 52 | Accessible file input and import action. Playwright confirmed the input accepts more than one file. |
| Titles | 271 | 163 | Title search, release year and browsing the selected titles. |
| Projects | 311 | 199 | Archive and Trash views. |

## REA on the publisher's documents

On December 2 UTC, `Invoke-WebRequest` retrieved the public Help Center article with HTTP 200. The saved publisher HTML was 72,454 bytes with SHA-256 `17d3ef0df81db0bb62924dcd6bc063ae4cc4c3b9a31d8c5f88503f68d8db7a73`. A local Python HTML parser extracted the `<article>` element into 3,660 bytes of inert HTML, preserving headings, paragraphs, lists, emphasis and link destinations. It discarded scripts, styles, form controls and media. The projected input SHA-256 was `158ca7d4cd68206e8046e6cb3bcae6395a9a2bc7e0b57973cb6cfb139f32ac09`.

For the announcement, the direct HTTP client received 403. The December 1 UTC run used the indexed, readable publisher text and rendered the article portion as local headings and paragraphs. The readable capture SHA-256 was `ec93a473fb998b3a5df524deca19b4acd386fccbaea840528e703fb79831d41a`. The rendered projection SHA-256 was `d694fc7af0d4fc15f1abc1206f1a9f78c3ea5644408338ed9604416c6a7c2123`.

For each input a task-owned Chromium instance opened the projection on an ephemeral loopback port, with outbound requests blocked. REA attached only to that tab. Angle-bracket arguments stand for the generated local origins and task-local paths.

```sh
rea inspect-web-page <local-CDP-origin> <local-page-target-id> --allowed-origins <local-document-origin> --include-accessibility-text --observation-ms 100 --detail summary --evidence_output <local-evidence.json> --json --no-retain
```

| Publisher input | REA DOM nodes | REA accessibility nodes | Independent DOM check |
| --- | ---: | ---: | --- |
| Direct Help Center article projection | 204 | 247 | 5 headings, 4 links, 12 paragraphs, 17 list items |
| Indexed announcement projection | 158 | 172 | 8 headings, 43 paragraphs |

Both REA observations recorded zero script, resource and network-request entries. The Help Center accessibility headings distinguish account-based sharing, public viewing and sharing multiple decks. The announcement headings group search, motion, discovery, organization and mobile access. The node counts describe the projections. The [sanitized measurement record](evidence/release-tool-measurements.json) includes both evidence IDs, raw output hashes and capture windows.

## Tools and actual commands

REA came from the official [`morluto/rea`](https://github.com/morluto/rea) repository's `rea-agents@7.0.0` npm distribution. A task-local installation used `npm install --prefix <temporary-tools> --ignore-scripts --no-audit --no-fund rea-agents@7.0.0`. The machine's Node 24.18.1 failed the package's declared engine range; the actual analysis used an isolated official Node 24.22.1 executable. No global Node, npm configuration, agent registration, plugins or harness settings were changed.

The `rea` commands below mean `<isolated-node> <temporary-tools>/node_modules/rea-agents/scripts/rea.mjs`. Evidence was directed to explicit local files and `--no-retain` avoided the tool's over-budget result cache.

```sh
rea --help
rea analyze-javascript-application <Director/static> --semantic-analysis structure-only --max-heap-mb 256 --analysis-timeout-ms 20000 --detail summary --evidence_output <director-rea-evidence.json> --json --no-retain
rea analyze-javascript-application <reference-model-directory> --semantic-analysis structure-only --max-heap-mb 256 --analysis-timeout-ms 20000 --detail summary --evidence_output <reference-rea-evidence.json> --json --no-retain
```

The earlier Director analysis returned the following statistics.

```json
{"parsed_javascript_files":5,"skipped_javascript_files":0,"parse_failures":0,"relevant_files":6,"text_bytes_read":51062,"visited_ast_nodes":7832,"findings":13}
```

Reference-model result: one JavaScript file, 803 bytes, 56 AST nodes, zero parse failures. Director graph evidence ID: `ev_18217f16faf0b9ecf99225c54e6271e7aeaad643ca6fae3cc7e3b8b0837a80de`. Reference-model evidence ID: `ev_c0d186830d451b223d4668fb1c88dffb6918a1a2fee46666b433f0888ed4dbf9`.

Craft Anything came from the official [`storytold/craft-anything`](https://github.com/storytold/craft-anything) release `v0.6.1`, using its portable Windows x64 CLI. The archive's SHA-256 matched its release's `SHA256SUMS.txt`:

```text
bd370fbaa2b44dbc13581db5ffd2bf66924ed40e433c7902212aa17ca781de54
```

```sh
craft-anything-cli --help
craft-anything-cli --deep --project <temporary-project.cany> core-archive-show --path <Director/static> --limit 30 --max-depth 0 --max-entries 100 --max-total-bytes 3000000
craft-anything-cli --deep --project <temporary-project.cany> js-app-map --input-path <Director/static> --max-files 30 --max-file-bytes 200000 --max-total-bytes 3000000 --max-nodes 10000 --limit 20
```

Craft's inventory counted eight regular files in nine entries and hashed 110,651 bytes without truncation. Its later application map returned six source modules, 79 functions, 137 nodes and 224 edges, with three endpoint records. Summary text counted two resolved endpoints; the remaining fetch target was dynamic. This distinction is visible in the retained JSON.

One bounded probe was unsuitable: `core-feature-find <Director/static/studio.js> --query "Render local MP4"` returned `not_supported`, explaining that a script is not native machine code. We switched to the documented `js-app-map` tool; the failed probe is retained instead of being counted as a successful trace.

## Director release snapshot

The same bounded commands were rerun on Director's expanded public UI on December 2 UTC. REA parsed nine JavaScript files and reported 13,397 AST nodes, 21 findings and zero parse failures. Its graph remains partial. Craft's inventory hashed 185,677 bytes over 14 files. Its map reported 10 modules, 136 functions, 242 nodes and 396 edges. Its summary lists four endpoint observations while the detailed inventory contains five, including three expressions with a dynamic component and the literal Higgsfield help link. The [sanitized measurement record](evidence/release-tool-measurements.json) preserves the observations and hashes for the scanned assets.

## ShotDeck import and caption verification

On December 2 at 14:02 UTC, a fresh offline Director workspace opened the empty ShotDeck library. The browser imported a ZIP containing one synthetic 120 × 80 JPEG and assigned **Wide shot** using Director's editor. REA 7.0.0 ran `inspect-web-page` against that loopback tab and observed the locally served `IMG` and a non-ignored accessibility button named **Wide shot**. Chromium measured the shot-type line 8 CSS pixels below the image, with the subject title underneath. The served JPEG matched the input byte for byte.

This run verified Director's local implementation with a synthetic fixture. It involved no real ShotDeck deck or catalog access. REA evidence ID `ev_b488cf7e4eccb3b11bea0f36c52ad2cf69cac84e17705da3a03d6bdb0f73d5c5`. Raw evidence SHA-256 `223413311305ed09b4a9d11de68eb2200cac5e6be051f4286e4f7625b5f00214`. The temporary workspace and fixture were removed after capture.

## ShotDeck export inbox verification

On December 2, the inbox flow passed on Windows with Python 3.12.10 and 3.14.2. In a fresh workspace with public feeds disabled, the desktop launcher’s `--sync` command ran while the Director server was closed. It reported a retry for an incomplete synthetic JPEG ZIP, then imported one shot after the same file was completed. The reopened loopback gallery reported one ShotDeck shot and served the original JPEG byte for byte. A second ZIP containing those JPEG bytes under a different filename kept the same shot ID, caption, film and manually entered **Wide shot** type. Both ZIPs remained intact. The fixture used a synthetic JPEG and the test removed its temporary workspace. [Inbox flow test](../tests/test_export_inbox_flow.py)

The eight existing runtime checks passed locally, including the empty native `--sync` response. The existing desktop CI workflow discovers the inbox test on Windows, macOS and Ubuntu with Python 3.11 and 3.13. [Desktop CI workflow](../.github/workflows/desktop.yml)

## Empty library and private project verification

On December 2, all 24 Chromium journeys passed against a fresh loopback workspace. Both library views started with zero shots and the source list started with zero feeds. The test generated its own JPEGs and exercised local ZIP upload, scheduled inbox import, framing immediately below the still, and editable project JSON export and import. The restored project preserved the JPEG bytes, ShotDeck provenance and **Wide shot** framing. [Chromium journeys](../tests/browser_smoke.cjs)

A pointer drag from the Field guide drawer removed a pin from the restored project while preserving the library image and the original project's pin. Dropping a favorite onto the collapsed masthead **Canvas** button opened the drawer and saved a new pin. The drawer also accepted a still dragged from an open detail dialog. Dropping a pin into the unsent AI chat draft appended the title and preserved the canvas pins and chat history. The masthead Canvas control worked at desktop width and at 390 CSS pixels. The test observed zero chat sends and zero outbound browser requests. [Chromium journeys](../tests/browser_smoke.cjs)

**Use in production** applied reviewed text from a synthetic saved reply to the project brief and one shot’s motion prompt. A concurrent edit caused a revision conflict and preserved the reviewed draft without overwriting the project. After reopening the preview, both reviewed fields appeared in the saved handoff. [Chromium journeys](../tests/browser_smoke.cjs)

The 102-test Python suite passed on Windows with Python 3.12.10 and 3.14.2. The local media and workspace tests use synthetic fixtures in temporary directories. [Inbox flow test](../tests/test_export_inbox_flow.py)

## What the artifacts establish

Both tools recognized the application's shared `api(path)` request wrapper. REA represented its fetch target as unresolved `path`; Craft represented it as `{path}`. They also found the literal `/api/session` request. Consequently their endpoint totals do not inventory every application's dynamic API call. We confirmed this by reading `static/ui.js` and the explicit `api('/api/studio/...')` call sites. The correct follow-up is affected API/browser tests, not an inference that only two application endpoints exist.

The full intermediate outputs remain available to explain the earlier measurements. The release run's hashes and measurements apply to that captured tree. REA's graph coverage and Craft's application coverage are partial, and structure-only analysis omits semantic execution. Director's runtime and authorization behavior are covered by separate browser and backend tests.

## Workflow comparison

| Published workflow | Director implementation assessed locally |
| --- | --- |
| Find visual references using descriptive search and craft filters | A local library searches supplied metadata and provides cinematography facets, including camera movement. This is bounded local matching rather than proof of the reference's semantic engine. |
| Inspect and work with moving references | The owned-media path supports importing clips and trimming MP4/GIF output; its library detail view exposes the controls. No protected movie clips are supplied. |
| Discover titles and save collections | Title browsing, favorites and selection operate on the references imported into the workspace. A fresh library is empty, and the default ShotDeck view shows only privately imported deck images. |
| Organize and share reference decks | Persisted multi-board canvas supports shot order, spatial arrangement, notes, timing and JSON transfer. Optional static publishing makes a deliberately selected read-only snapshot and supports revocation. It requires an already configured host and carries the attribution for selected images. |
| Take inspiration into production | Director adds an actual local motion-storyboard renderer and an official-Higgsfield-MCP host handoff, with live schema/quote/status support for an already authorized remote connection. No AI video generation was run. |
| Use on mobile | Responsive browser access is a separate implementation concern; these static analysis runs do not verify native iOS/Android delivery. |

The recorded workflows informed Director's sequence from discovery to inspection, collection and production. The local library, export manifests and share snapshots include source and ownership information.

## Retained evidence and cleanup

Four JSON files are explicitly labeled **sanitized public derivatives**, rather than byte-identical raw tool outputs. Their `public_derivative` record lists the replaced field paths and the SHA-256 of the untouched raw output. Absolute account/workspace paths were replaced with the repository-relative `static` resource or the `<reference-model>` alias. The source tool IDs, analyzed-asset hashes and other observations are unchanged; they describe the original tool run, not the bytes of the sanitized JSON. Untouched originals remain outside the public repository in the task-scoped `work/public-evidence-originals/` folder for local audit. No raw private paths or personal source content are required to use the public artifacts.

The `docs/evidence/` files retain provenance and observations so this report can be checked without reinstalling tools.

- `release-tool-measurements.json` records the latest Director scans and both publisher document runs. Full publisher article HTML, accessible text and temporary browser origin details remain under `work/tool-verification/reference-document/`.
- `director-rea-evidence.json`: full bounded Director static-analysis evidence from the intermediate run.
- `reference-rea-evidence.json`: separately parsed authored requirement model.
- `public-reference-workflow.js`: the exact reference-model source.
- `director-craft-evidence.json`: content-addressed inventory snapshot.
- `director-craft-app-map.json`: module/endpoint graph and limitations.
- `director-craft-feature.json`: the unsupported-probe result.

Downloaded portable binaries, package dependencies, task-local Node and the Craft project remain scoped under `work/tool-verification/`. Automatic policy review rejected the earlier recursive cleanup with `blocked by policy`. The loopback helpers and Chromium processes used to inspect the documents were closed after their captures.
