# REA and Craft Anything verification

Version 1 Â· 2026-12-01 UTC. Canonical record of bounded, local tool runs against Director's own public application assets. These tools were actually executed. No target account, private service protocol, protected catalog, licensed still, or external generation endpoint was inspected. No application source was uploaded to an AI service for these checks.

## Scope and provenance

The reference is ShotDeck's own [November 18, 2026 product announcement](https://community.shotdeck.com/introducing-the-all-new-shotdeck/). Its published workflow describes natural-language search plus filters; clip preview, trim and MP4/GIF export; motion filters; curated discovery and titles; favorites, folders, selection and PDF export; public deck links; and mobile access. This is authored feature evidence, not an observation of the signed-in product.

The small [public-reference-workflow.js](evidence/public-reference-workflow.js) artifact is our explicit requirement model of that article. It contains no ShotDeck code, media, styles or network capture. REA parsed this model separately from Director. The comparison below is a human assessment of published workflow versus our local implementation, not an automated equivalence score or recovered proprietary design.

## Tools and actual commands

REA came from the official [`morluto/rea`](https://github.com/morluto/rea) repository's `rea-agents@7.0.0` npm distribution. A task-local installation used `npm install --prefix <temporary-tools> --ignore-scripts --no-audit --no-fund rea-agents@7.0.0`. The machine's Node 24.18.1 failed the package's declared engine range; the actual analysis used an isolated official Node 24.22.1 executable. No global Node, npm configuration, agent registration, plugins or harness settings were changed.

The `rea` commands below mean `<isolated-node> <temporary-tools>/node_modules/rea-agents/scripts/rea.mjs`. Evidence was directed to explicit local files and `--no-retain` avoided the tool's over-budget result cache.

```sh
rea --help
rea analyze-javascript-application <Director/static> --semantic-analysis structure-only --max-heap-mb 256 --analysis-timeout-ms 20000 --detail summary --evidence_output <director-rea-evidence.json> --json --no-retain
rea analyze-javascript-application <reference-model-directory> --semantic-analysis structure-only --max-heap-mb 256 --analysis-timeout-ms 20000 --detail summary --evidence_output <reference-rea-evidence.json> --json --no-retain
```

The real Director analysis returned:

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

## What the artifacts establish

Both tools recognized the application's shared `api(path)` request wrapper. REA represented its fetch target as unresolved `path`; Craft represented it as `{path}`. They also found the literal `/api/session` request. Consequently their endpoint totals do not inventory every application's dynamic API call. We confirmed this by reading `static/ui.js` and the explicit `api('/api/studio/...')` call sites. The correct follow-up is affected API/browser tests, not an inference that only two application endpoints exist.

These are intermediate development snapshots: the inventory preceded the application-map run, and `canvas.js` and other files were still being completed. Source hashes, evidence IDs and counts describe those exact snapshots, not an immutable claim about the final tree. REA's graph coverage and Craft's application coverage are expressly partial. Structure-only analysis omits semantic execution. Neither tool ran the app, proved behavioral parity, tested server authorization, or certified security.

## Workflow comparison

| Published workflow | Director implementation assessed locally |
| --- | --- |
| Find visual references using descriptive search and craft filters | A local library searches supplied metadata and provides cinematography facets, including camera movement. This is bounded local matching rather than proof of the reference's semantic engine. |
| Inspect and work with moving references | The owned-media path supports importing clips and trimming MP4/GIF output; its library detail view exposes the controls. No protected movie clips are supplied. |
| Discover titles and save collections | Title browsing, favorites and selection operate over Director's own catalog. The starter collection is explicitly licensed open-film media. |
| Organize and share reference decks | Persisted multi-board canvas supports shot order, spatial arrangement, notes, timing and JSON transfer. Local JSON/print export does not establish hosted public-link collaboration. |
| Take inspiration into production | Director adds an actual local motion-storyboard renderer and an official-Higgsfield-MCP host handoff, with live schema/quote/status support for an already authorized remote connection. No AI video generation was run. |
| Use on mobile | Responsive browser access is a separate implementation concern; these static analysis runs do not verify native iOS/Android delivery. |

The useful design conclusion is to preserve the sequence from reference discovery to inspection, collection and production, while making the provenance, owned-media limits and actual output type visible. Matching a workflow does not establish catalog equivalence or identical search quality.

## Retained evidence and cleanup

Four JSON files are explicitly labeled **sanitized public derivatives**, rather than byte-identical raw tool outputs. Their `public_derivative` record lists the replaced field paths and the SHA-256 of the untouched raw output. Absolute account/workspace paths were replaced with the repository-relative `static` resource or the `<reference-model>` alias. The source tool IDs, analyzed-asset hashes and other observations are unchanged; they describe the original tool run, not the bytes of the sanitized JSON. Untouched originals remain outside the public repository in the task-scoped `work/public-evidence-originals/` folder for local audit. No raw private paths or personal source content are required to use the public artifacts.

The `docs/evidence/` files are compact provenance records (approximately 210 KiB total), retained so this report can be checked without reinstalling tools:

- `director-rea-evidence.json`: full bounded Director static-analysis evidence.
- `reference-rea-evidence.json`: separately parsed authored requirement model.
- `public-reference-workflow.js`: the exact reference-model source.
- `director-craft-evidence.json`: content-addressed inventory snapshot.
- `director-craft-app-map.json`: module/endpoint graph and limitations.
- `director-craft-feature.json`: the unsupported-probe result.

Downloaded portable binaries, package dependencies, task-local Node and the disposable Craft project are reproducible tools rather than product dependencies. They are scoped under `work/tool-verification`; all unique analysis evidence was copied to this canonical location. Automatic policy review rejected the exact-directory recursive cleanup with `blocked by policy`. No deletion occurred; that cleanup remains pending. No helper service or browser was started by these verification runs. No generated media, account history, chat data, user library or source work was deleted.
