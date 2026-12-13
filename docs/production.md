# Director production

The production implementation lives in `director/studio.py`, `director/studio_mcp.py`, and `static/studio.js`.

## Saved canvases

The local data directory holds the current `studio.json`. Atomic saves and revision checks protect changes made in another window. Up to 100 boards retain ordered frames, spatial positions and sizes, shot links, prompts, notes and durations. Choose **Editable Director project** in the canvas export menu to move a board between computers. This portable JSON includes reference images and imported clips up to a combined 210 MiB. Import creates a new board ID and preserves the original board. The underlying board API also supports a lightweight version 1 JSON document that refers to media already present in the receiving library.

`GET /api/studio/boards`, `POST /api/studio/boards`, `GET|PUT|DELETE /api/studio/boards/{id}`, `GET /api/studio/boards/{id}/export`, and `POST /api/studio/import` implement this contract. GET/PUT/POST return `{board: ...}` except the list route, which returns `{boards: [...], active_board_id: ...}`. A PUT accepts `{board, expected_revision}`. Frame order is array order; `x`, `y`, `width`, `height` preserve layout independently. Notes use `type: "note"`; film frames use the library `shot_id`.

## Timing a cut

Open **Projects** to refresh the list. Director also checks for changes when you return to a window with Projects open. The current canvas stays in place until you select a project. Select the project to load its clips, then click a shot on the canvas or in **Sequence**. **Play pinned clip** previews an imported clip.

Enter **Frames at 24 fps** for an exact cut from 1 to 1,440 frames. You can also enter seconds up to 60. Director keeps the original seconds when you change a caption or reorder a shot. At export it rounds each shot to the nearest frame, with ties going to the even number and a minimum of one frame. Notes take no screen time. For example, a 65-frame shot followed by a one-second shot plays for 89 frames. The canvas shows 3.708 seconds, rounded only for display.

The canvas and live review use the desktop rate of 24 fps. API clients requesting another rate get a new frame count at that rate. Check the render result or manifest for `fps`, `video_frames` and `duration` in seconds. The result field `frames` still counts shots.

## A real local motion picture

Install FFmpeg on PATH, or install the optional `imageio-ffmpeg` package. Director discovers the executable without downloading one. Stage library images or imported MP4 shots, set each shot's duration, and choose **Render local MP4**. FFmpeg preserves imported video motion and creates a slow centered camera push across still images, assembling both in board order. Short clips loop to fill their selected timing. Longer clips are trimmed. The default H.264 MP4 is silent. Enable **Include audio from clips** for an AAC soundtrack using the first audio stream from each imported clip. Still images, clips without sound, and gaps in a clip's audio are silent. The local render can sequence owned footage downloaded from a video provider.

Open **Add a soundtrack** under **Local motion picture** to bring your own score, narration, or audio mix into the export. Choose an audio-only WAV, MP3, M4A, AAC, FLAC, OGG, or Opus file up to 24 MiB. Set **Soundtrack level**. At the default 60%, Director plays the soundtrack at 0.6 times its original level. Turn on **Include audio from clips** to hear the soundtrack alongside clip audio. The soundtrack begins at the first frame. Shorter soundtracks leave silence after their last sample, while longer ones end with the picture. Its original file stays local and applies to the current export.

Only catalog images and clips resolved by `Catalog.media_path(shot_id)` and the injected `Desk.clip_path(shot_id)` can be rendered as picture. Arbitrary URLs and local filenames from board JSON are never passed to FFmpeg. Export is capped at 1920 pixels per dimension, 30 fps, 60 seconds per shot and ten minutes per film. Two production jobs can be active, with local encoding serialized and limited to two threads. Temporary shot clips and soundtrack files are removed after successful or failed assembly. Retained exports have an accompanying JSON manifest containing the saved board snapshot, dimensions, timing, SHA-256 and per-shot attribution, license and source credits. When a soundtrack is present, the manifest also records its basename and level.

`POST /api/studio/boards/{id}/render` accepts `{width:1280,height:720,fps:24,include_clip_audio:false}` and returns a queued job. Supply `soundtrack_name` and `soundtrack_base64` for a soundtrack, with optional `soundtrack_volume` from 0 to 1. `GET /api/studio/jobs/{id}` returns the actual state. Completed jobs report `audio` as `silent`, `source-clips`, `silence-track`, `soundtrack`, or `mixed`. Only a successful FFmpeg exit and a created MP4 establish completion. Restarted pending jobs become interrupted. Download files through returned `/exports/{id}.mp4` and `.json` URLs.

## Bring your AI subscription

Install the official Codex CLI or Claude Code and sign in using its native account login. Director never extracts account tokens. **Plan with my subscription** sends the board and instruction to the selected installed CLI only after the checkbox is selected. It returns and retains the real text response; it never describes that response as generated film. Model access, subscription eligibility and usage limits remain those of the installed host. Login failures are reported.

In **Production**, the latest completed plan for the current project appears under **Bring your subscription**, including after newer requests fail. Choose **Use plan in production** to review and save its text to the **Director’s brief** or one shot’s **Motion prompt**. The next film handoff and local render manifest use the saved project text. Reviewing and saving the plan makes no additional host requests.

In **AI chat**, choose **Use in production** on a saved reply. Choose the **Director’s brief** or a shot’s **Motion prompt**. The editable preview starts with the text already saved in that field followed by the reply. **Save and open Production** applies your edits locally and makes them available in the film handoff. This action sends no message and consumes no generation credits.

For video production, **Copy film brief for my AI host** creates a complete ordered brief suitable for an existing ChatGPT, Claude, Codex or other MCP conversation. Connect the official Higgsfield integration in that host. In Codex CLI:

```sh
codex mcp add higgsfield --url https://mcp.higgsfield.ai/mcp
codex mcp login higgsfield
```

For Claude Code, add the HTTP connector, then open `/mcp` in Claude Code to authorize:

```sh
claude mcp add --transport http higgsfield https://mcp.higgsfield.ai/mcp
```

From January 1, 2027, Higgsfield requires MCP clients to identify themselves with a Client ID Metadata Document. Use a current version of your host that supports this connection method. [Higgsfield’s client migration guide](https://higgsfield.ai/blog/higgsfield-mcp-moves-to-cimd)

### Connect an approved Higgsfield client directly

Open **Production → Higgsfield account**, choose **Sign in to Higgsfield**, then choose **Continue on Higgsfield** to review the provider’s consent screen. Return to Director when the callback finishes. The connected account can discover models, check existing jobs, and bring completed MP4s into the canvas. Quoting and submitting a new generation retain their separate approval controls. Director’s standard installation uses its [GitHub Pages client metadata](https://thecrypdough.github.io/Director/oauth/client-metadata.json).

To provision a separate Director deployment, publish a Client ID Metadata Document on an authorized public HTTPS host. The host must serve it as `application/json`, and the `client_id` value must match the exact document URL. This example uses a reserved placeholder domain.

```json
{
  "client_id": "https://director.example.com/oauth/client-metadata.json",
  "client_name": "Director",
  "redirect_uris": ["http://127.0.0.1:17843/oauth/higgsfield/callback"],
  "grant_types": ["authorization_code", "refresh_token"],
  "response_types": ["code"],
  "token_endpoint_auth_method": "none"
}
```

Set `DIRECTOR_HIGGSFIELD_CLIENT_ID` to your deployment's published URL in the environment that starts Director. Set it to an empty value to disable direct OAuth. The default callback uses port 17843. If the deployment uses a different port, set `DIRECTOR_HIGGSFIELD_REDIRECT_URI` to its exact `http://127.0.0.1:<port>/oauth/higgsfield/callback` URL and register the same URL in the metadata. The OAuth callback has a dedicated listener, independent of the port of the main workspace.

Higgsfield needs to admit a separate deployment’s client ID and accept its registered redirect. Director’s standard client and loopback callback were exercised against the live provider. [Higgsfield’s metadata requirements](https://higgsfield.ai/blog/higgsfield-mcp-moves-to-cimd) · [Native app loopback redirects](https://datatracker.ietf.org/doc/html/rfc8252#section-7.3)

Director exchanges the code with PKCE and holds its tokens in memory for the current workspace session. Direct sign-in takes precedence when configured. **Disconnect Director** clears the local connection and its outstanding quotes. To withdraw account consent, use the authorized-app controls on Higgsfield.

Open **Generate video in Higgsfield** and choose **Discover live video models**. Pick a text-to-video model to see the duration, resolution and aspect ratio it offers. Write a prompt, or select a canvas shot and choose **Use saved motion prompt**. Those controls prepare a text-only request. **Quote these video parameters** shows the cost, request and any provider adjustments. Changing the request clears its approval. Choose **Use advanced video parameters** for other models, media references or options the guided form leaves to the provider.

To give a local host live access to saved Director canvases, add Director as a second MCP server using stdio. The host uses an absolute executable path and launches it with `--mcp --data-dir` followed by the absolute path to the chosen workspace. Use **Open my data folder** in Director to find that path. For example, in Codex:

```sh
codex mcp add director -- "/Applications/Director.app/Contents/MacOS/Director-MCP" --mcp --data-dir "/absolute/path/to/Director workspace"
```

On Windows, use `Director-MCP.exe` beside the desktop executable. On Linux, use the extracted `Director/Director` executable. For a source checkout, keep using `python -m director.studio_mcp --data-dir "/absolute/path/to/Director workspace"` with the repository as the working directory, or pass the absolute path to `director/studio_mcp.py` to Python. [Packaged executable paths](install.md#local-movie-rendering-and-connected-tools)

This real stdio MCP server implements initialize, ping, tools/list and tools/call. Its `director_list_boards` and `director_get_board` tools read the current atomically saved data. ShotDeck personal references provide text-only framing context. `director_get_frame` sends exactly one eligible still already pinned to the requested board/frame to the AI host as an MCP image content block; it resolves that image through a read-only catalog lookup, validates the trusted media directory, and caps it at 16 MiB. Arbitrary filenames and unpinned images are refused. These tools cannot spend, generate or modify your board. Ask your connected host to read a board, inspect selected stills, discover live Higgsfield video models, prepare and quote the exact request, then wait for approval. Confirm separately before the host uploads your still to Higgsfield. The host calls Higgsfield's real `generate_video` tool after approval and checks its returned job IDs with `jobs_wait`. Local `/media/` addresses are not public references. Preserve existing job IDs after an uncertain submission; do not resubmit blindly.

Higgsfield also publishes an official cross-platform CLI, installed through `npm install -g @higgsfield/cli`, with native `higgsfield auth login`, live `higgsfield model list`, and `higgsfield generate create`, `cost`, `get` and `wait` commands. Director does not install or authenticate this CLI automatically. [Official CLI source and command documentation](https://github.com/higgsfield-ai/cli).

ShotDeck clip posters also return framing text when their stored source identifies ShotDeck. This applies to earlier imports with the original source in their catalog record and to clips transferred in an editable Director project.

## Bring a finished clip back to the canvas

Save the completed MP4 from your production service. In the destination project, open **Production** and choose **Add completed MP4**. Pick the local file and optionally enter its title and Higgsfield job ID. Director validates the video and audio using FFmpeg on PATH and saves the complete MP4 in the library.

Under **Use clip for**, select a planned shot and choose **Link take to shot**. The reference stays visible on the canvas and keeps its notes, timing and position. A local film render uses the linked motion for that shot, and an editable project package includes the reference and the original take. Use **Play linked take** to review the footage or **Unlink take** to return to the reference. You can also choose **Add as new shot**. This creates a pin at the end of the canvas with the measured video duration capped at 60 seconds.

When the MP4 is already in Director, choose **Library clip** under **Clip source**. Search the library and select the saved clip. Drag **Pin clip to canvas** into the right Canvas, or click it to add a separate storyboard shot. To attach the clip to a storyboard shot you already pinned, select that shot under **Use clip for** and choose **Link take to shot**. Restore an archived or trashed clip to make it available for a new link.

You can edit or rearrange shots in the right Canvas while Production is open. The shot menu updates and keeps your clip search and selection. If you remove the destination shot, choose another pinned shot before linking the take.

The MP4 limit is 32 MiB. Import runs locally, and the optional job ID is recorded as supplied. Repeating the same file reuses the library clip. If the library saves the clip and the canvas save fails, retry with the same MP4 and select the same shot.

With the direct Higgsfield connection active, set **Clip source** to **Completed Higgsfield job**. Choose **Browse recent completed videos** to request one page of regular video history from the connected account. Choose a result to fill the job ID, or enter a known ID. Director displays the job ID, model, creation time and duration when available. The history list stays in the picker until you close it. Director returns only those metadata fields to the browser. [Higgsfield integration guide](https://higgsfield.ai/enterprise-help-center/platform/integrations)

Choose a destination with **Use clip for**, then submit the import. Director checks the exact job through the authenticated MCP account and validates the completed MP4 with FFmpeg. You can link the take to a storyboard shot or append it as a new pin. The 32 MiB limit applies. For EXR results and clips stored outside regular video history, use **Local MP4** after saving the finished video from Higgsfield. Browsing and importing completed videos use zero generation credits.

`POST /api/studio/boards/{id}/import-clip` accepts `video_base64`, optional `title`, and optional `higgsfield_job_id`. The append result is `{board, shot, added}` and `added` is `1` for a new pin. Supply `frame_id` and `expected_revision` to link a take to a specific frame. This returns `added: 0` and `linked` indicating whether the selected frame changed. The frame’s `production_take` holds the clip’s `shot_id` and its optional `higgsfield_job_id`. Render manifests credit the take and record its reference ID. Private render credits include a clip pin’s saved Higgsfield job ID when that clip supplies the picture, or the overriding take’s own job ID when available.

`POST /api/studio/boards/{id}/import-higgsfield-clip` uses the same response and destination fields. Send a nonempty `higgsfield_job_id` in place of `video_base64`. The browser uses the current local Director origin.

On December 12, 2026, a live transfer check used the signed-in desktop session for the read-only `jobs_wait` request. An isolated Director 0.3.44 workspace downloaded the completed 1080p HEVC MP4, verified its original bytes, pinned it to a test canvas and decoded all 121 frames. The temporary workspace was removed. No new video generation was requested.

`POST /api/studio/boards/{id}/attach-library-clip` accepts the saved `shot_id`, destination `frame_id` and current `expected_revision`. The response contains the updated board, the clip and whether the link changed. The project keeps one planned frame and uses the saved MP4 for its local render.

### Preview an imported clip

An MP4 can contain video that the browser cannot decode. Open the clip in the library and choose **Make playable preview**. For a clip linked to a storyboard frame, choose **Play linked take** in Canvas or Production first. For a direct video pin, choose **Play pinned clip** in the Canvas editor. Press Play when the temporary preview is ready.

Director uses FFmpeg locally to create an H.264 preview that fits within 1280 × 720. If the file includes audio, the preview carries the first audio track as stereo AAC. Previewing requires an active library clip and an FFmpeg build with the source decoder, libx264 and AAC. Director makes one preview at a time. The output must fit within 32 MiB and encoding must finish within 90 seconds.

The player releases the temporary copy when you leave it. Previewing keeps the original MP4, the saved canvas and production settings unchanged. Use **Download original clip** in the clip inspector for the source file. Trims, editable project exports and film renders continue to read the original.

## Optional direct remote MCP

For an already authorized server-side integration, set `HIGGSFIELD_MCP_ACCESS_TOKEN` in the process environment before starting Director. This value is never accepted or returned by browser endpoints and is never saved in boards, manifests or host prompts. This optional bearer route does not provide token refresh; use your OAuth-capable host for account sign-in and renewal. The fixed remote destination is `https://mcp.higgsfield.ai/mcp`.

The advanced panel discovers `tools/list`, displays live model metadata, accepts the provider's current JSON tool arguments, and calls `estimate_video_cost`. A successful numerical credit quote with a provider `quote_ref` issues a ten-minute in-memory authorization handle. The panel shows the quote for review. Submission requires the spending checkbox and uses the exact `quote_ref`. Director atomically consumes the handle before network IO. A timeout has an unknown outcome. Check status with returned job IDs before a new attempt.

The direct route permits catalog, quote and job-status tools plus `generate_video`, and rejects HTTP redirects at the fixed official endpoint. Provider responses remain visible, including rejected requests, incomplete reference checks and unlimited-generation choices. Returned job IDs and job statuses establish submission and completion. If the quote contains HTTPS media references in `params.medias`, check the import authorization before requesting the quote. Quote approval and credit spending approval are separate actions. No generation was submitted during development or verification.

## In-product AI chat

The app's chat interface uses `POST /api/studio/boards/{id}/chat` with `{host:"codex"|"claude",messages:[{role:"user"|"assistant",content:"..."}],confirm:true}`. It returns the same queued job shape as local rendering. Poll `GET /api/studio/jobs/{id}` for `result.answer` and `result.text` containing the actual host answer. The endpoint allows up to 50 messages and 100 KB of conversation JSON in UTF-8 per invocation. Director keeps the full history on the project and sends your latest question with as many recent completed exchanges as fit from the last 12 turns. Each CLI invocation is ephemeral.

The server checks native login status before invoking the host and requires an account subscription login. API keys and alternative cloud-provider environment routing are removed for this route. Codex runs with user configuration ignored and shell, apps, plugins, browser, code execution, hooks and agent delegation disabled; Claude runs with an empty tool set and strict empty MCP configuration. In-app chat discusses and plans; billable Higgsfield production happens through the separately connected host or explicit quoted direct-MCP action. Missing login or unsupported CLI flags fail with an actionable error instead of inventing an answer.

The text-only brief includes selected catalog description, lighting, composition, color and camera metadata, alongside shot notes and timing. It excludes source URLs, arbitrary board fields and private production documents. A genuine native ChatGPT-account Codex invocation was verified with only a synthetic nonpersonal fixture and returned `DIRECTOR_SUBSCRIPTION_SMOKE_OK`; this establishes that tested installation's text path, not video generation entitlement.

The 0.3.0 Windows release check sent a synthetic canvas prompt with Unicode punctuation through the live Codex subscription. The reply recovered metadata from the pinned frame. Director saved the result as a motion prompt and rendered a two-second local MP4. The read-only MCP bridge separately returned the fixture JPEG byte for byte.

## Sources and verification

On 2026-12-01, the official MCP protected-resource endpoint advertised header bearer authentication and account authorization. The connected Higgsfield `models_list` call with `type: "video"` and `input: "image"` returned live Seedance 2.5 and 2.0 schemas with media-reference inputs. On 2026-12-03, the connected MCP `estimate_video_cost` tool returned 12 credits, an exact cost of 12 credits, and a quote reference for a synthetic Seedance 2.5 text prompt at four seconds, 480p, 16:9, and audio off. The check requested an estimate with zero media references. Director’s optional direct bearer route uses a simulated provider response in tests for exact quote binding, one-use authorization, and the HTTPS-reference confirmation gate. FFmpeg rendered actual mixed-media MP4s and the frame bridge returned a pinned catalog JPEG in the tests. The installed Codex CLI reported a ChatGPT account login.

- [Higgsfield official integration guide](https://higgsfield.ai/enterprise-help-center/platform/integrations): account OAuth, official MCP endpoint, host integration and workspace credit usage.
- [Higgsfield official CLI](https://github.com/higgsfield-ai/cli): cross-platform install, native login, live model catalog, generation, cost and job status commands.
- [Official OAuth migration guidance](https://higgsfield.ai/blog/higgsfield-mcp-moves-to-cimd): CIMD uses a public HTTPS metadata document. Both Director and supported MCP hosts can open Higgsfield’s consent flow.
- [Live protected-resource metadata](https://mcp.higgsfield.ai/.well-known/oauth-protected-resource) and [authorization-server metadata](https://mcp.higgsfield.ai/.well-known/oauth-authorization-server) document the provider’s current OAuth endpoints.
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference): native subscription authentication status, empty tool-set execution and strict MCP configuration.
