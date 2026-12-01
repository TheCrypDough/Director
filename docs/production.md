# Director production

Current version: 1.0 · 2026-12-01. Canonical implementation: `director/studio.py`, `director/studio_mcp.py`, and `static/studio.js`.

## Saved canvases

The local data directory contains one current `studio.json`. Writes replace that file atomically; revisions reject stale browser saves. Up to 100 boards retain ordered frames, spatial positions and sizes, shot links, prompts, notes and durations. Board export/import uses version 1 JSON. Import creates a new board ID, preserving the original board. JSON does not bundle image bytes: transfer the corresponding library images as well when moving between computers.

`GET /api/studio/boards`, `POST /api/studio/boards`, `GET|PUT|DELETE /api/studio/boards/{id}`, `GET /api/studio/boards/{id}/export`, and `POST /api/studio/import` implement this contract. GET/PUT/POST return `{board: ...}` except the list route, which returns `{boards: [...], active_board_id: ...}`. A PUT accepts `{board, expected_revision}`. Frame order is array order; `x`, `y`, `width`, `height` preserve layout independently. Notes use `type: "note"`; film frames use the library `shot_id`.

## A real local motion picture

Install FFmpeg on PATH, or install the optional `imageio-ffmpeg` package. Director discovers the executable without downloading one. Stage library images, set each shot's duration, and choose **Render local MP4**. FFmpeg creates a slow centered camera push for each shot and assembles them in board order. The resulting H.264 MP4 is silent; this is an animated storyboard using staged stills. It does not synthesize new action or claim AI video generation.

Only images resolved by `Catalog.media_path(shot_id)` can be rendered. Arbitrary URLs and local filenames from board JSON are never passed to FFmpeg. Export is capped at 1920 pixels per dimension, 30 fps, 30 seconds per shot and ten minutes per film. Two production jobs can be active, with local encoding serialized and limited to two threads. Temporary shot clips are removed after successful or failed assembly. Retained exports have an accompanying JSON manifest containing the saved board snapshot, dimensions, timing and SHA-256. These are user deliverables and are not automatically pruned.

`POST /api/studio/boards/{id}/render` accepts `{width:1280,height:720,fps:24}` and returns a queued job. `GET /api/studio/jobs/{id}` returns the actual state. Only a successful FFmpeg exit and a created MP4 establish completion. Restarted pending jobs become interrupted. Download files through returned `/exports/{id}.mp4` and `.json` URLs.

## Bring your AI subscription

Install the official Codex CLI or Claude Code and sign in using its native account login. Director never extracts account tokens. **Plan with my subscription** sends the board and instruction to the selected installed CLI only after the checkbox is selected. It returns and retains the real text response; it never describes that response as generated film. Model access, subscription eligibility and usage limits remain those of the installed host. Login failures are reported.

For video production, **Copy film brief for my AI host** creates a complete ordered brief suitable for an existing ChatGPT, Claude, Codex or other MCP conversation. Connect the official Higgsfield integration in that host. In Codex CLI:

```sh
codex mcp add higgsfield --url https://mcp.higgsfield.ai/mcp
codex mcp login higgsfield
```

For Claude Code, add the HTTP connector, then open `/mcp` in Claude Code to authorize:

```sh
claude mcp add --transport http higgsfield https://mcp.higgsfield.ai/mcp
```

To give a host live access to saved Director canvases, add the read-only stdio bridge as a second MCP server. Use an absolute path to the Python executable, bridge script and data directory. Example, adjusted for your installation:

```sh
codex mcp add director -- python /absolute/path/Director/director/studio_mcp.py --data-dir /absolute/path/Director/userdata
```

This real stdio MCP server implements initialize, ping, tools/list and tools/call. Its `director_list_boards` and `director_get_board` tools read the current atomically saved data. They cannot spend, generate or modify your board. Ask your connected host to read a board, discover live Higgsfield video models, prepare and quote the exact request, then wait for approval. The host calls Higgsfield's real `generate_video` tool after approval and checks its returned job IDs with `jobs_wait`. Local `/media/` addresses are not public references: use the provider's confirmed upload flow when image references are required. Preserve existing job IDs after an uncertain submission; do not resubmit blindly.

Higgsfield also publishes an official cross-platform CLI, installed through `npm install -g @higgsfield/cli`, with native `higgsfield auth login`, live `higgsfield model list`, and `higgsfield generate create`, `cost`, `get` and `wait` commands. Director does not install or authenticate this CLI automatically. [Official CLI source and command documentation](https://github.com/higgsfield-ai/cli).

## Optional direct remote MCP

For an already authorized server-side integration, set `HIGGSFIELD_MCP_ACCESS_TOKEN` in the process environment before starting Director. This value is never accepted or returned by browser endpoints and is never saved in boards, manifests or host prompts. This optional bearer route does not provide token refresh; use your OAuth-capable host for account sign-in and renewal. The fixed remote destination is `https://mcp.higgsfield.ai/mcp`.

The advanced panel discovers `tools/list`, displays live model metadata, accepts the provider's current JSON tool arguments, and calls `estimate_video_cost`. A successful numerical credit quote issues a ten-minute in-memory authorization handle for those exact parameters. If the provider returns `quote_ref`, Director submits that exact provider reference. Submission requires the spending checkbox and consumes the handle before network IO, so a lost response cannot reuse that authorization. A timeout has an unknown outcome. Check status with returned job IDs before a new quote or attempt.

The direct route exposes an explicit small allowlist of catalog, quote and job-status tools plus `generate_video`; it does not expose deployment, deletion or workspace-changing tools. Provider responses remain visible, including rejected requests, incomplete reference checks and unlimited-generation choices. A provider response by itself is not proof that a job was submitted or finished. Quotes may import HTTPS media references according to Higgsfield's current tool contract; include only references you authorize the provider to read. No generation was submitted during development or verification.

## In-product AI chat

The app's chat interface uses `POST /api/studio/boards/{id}/chat` with `{host:"codex"|"claude",messages:[{role:"user"|"assistant",content:"..."}],confirm:true}`. It returns the same queued job shape as local rendering; poll `GET /api/studio/jobs/{id}`. A completed job has `result.answer` and `result.text` containing the actual host answer. There is a limit of 50 messages and 100 KB per invocation. Conversation storage belongs to the app's saved board; the CLI invocation is ephemeral.

The server checks native login status before invoking the host and requires an account subscription login. API keys and alternative cloud-provider environment routing are removed for this route. Codex runs with user configuration ignored and shell, apps, plugins, browser, code execution, hooks and agent delegation disabled; Claude runs with an empty tool set and strict empty MCP configuration. In-app chat discusses and plans; billable Higgsfield production happens through the separately connected host or explicit quoted direct-MCP action. Missing login or unsupported CLI flags fail with an actionable error instead of inventing an answer.

## Sources and verification

Official documentation was checked on 2026-12-01, with non-spending live discovery. The MCP protected-resource endpoint advertised header bearer authentication and account authorization. Live connected `models_list` returned video model schemas; no generation or cost request was made. Installed Codex CLI `exec --help`, `mcp --help` and `login status` were inspected; the local installation reported a ChatGPT account login. Local FFmpeg is present. An installed executable or login is not proof of remaining model entitlement or successful video generation.

- [Higgsfield official integration guide](https://higgsfield.ai/enterprise-help-center/platform/integrations): account OAuth, official MCP endpoint, host integration and workspace credit usage.
- [Higgsfield official CLI](https://github.com/higgsfield-ai/cli): cross-platform install, native login, live model catalog, generation, cost and job status commands.
- [Official OAuth migration guidance](https://higgsfield.ai/blog/higgsfield-mcp-moves-to-cimd): DCR is deprecated and scheduled to stop January 1, 2027; CIMD requires a developer-controlled public HTTPS metadata document. Director avoids an expiring custom DCR implementation and delegates interactive authorization to the host.
- [Live protected-resource metadata](https://mcp.higgsfield.ai/.well-known/oauth-protected-resource) and [authorization-server metadata](https://mcp.higgsfield.ai/.well-known/oauth-authorization-server): observed non-spending discovery. Discovery metadata can change; the host's current supported OAuth flow is authoritative.
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference): native subscription authentication status, empty tool-set execution and strict MCP configuration.
