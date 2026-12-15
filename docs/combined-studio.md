# Make a film or game cinematic with Director and GameBrain

Director opens on your stills. The **GameBrain** control in the left rail connects a canvas to a private production workspace in the same tab. [The shared Wayfinder](https://github.com/TheCrypDough/GameBrain/issues/341) tracks the wider studio design and the tests required before retiring either interface.

## Connect the local workspace

Install Node.js 24 with npm. Use a trusted GameBrain checkout. Director runs JavaScript from that directory under your account. The following steps use [the revision tested with Director](https://github.com/TheCrypDough/GameBrain/commit/955f8e5cea7557157d43699834a6bd4ca38cdb40). Start in the Director source directory. If you already have that revision installed, skip cloning and point the environment variable to it.

```sh
git clone https://github.com/TheCrypDough/GameBrain.git ../GameBrain
git -C ../GameBrain checkout --detach 955f8e5cea7557157d43699834a6bd4ca38cdb40
npm ci --prefix ../GameBrain --ignore-scripts
```

On Windows, run in PowerShell with the same Python installation you use for Director.

```powershell
$env:DIRECTOR_GAMEBRAIN_ROOT = (Resolve-Path ../GameBrain).Path
python desktop_launcher.py
```

On macOS and Linux, use a terminal.

```sh
export DIRECTOR_GAMEBRAIN_ROOT="$(cd ../GameBrain && pwd)"
python3 desktop_launcher.py
```

The desktop executable accepts the same environment variable. Start it from the configured shell. The separate GameBrain checkout and Node runtime are required for local production. Without them, you can still freeze sequences, download JSON, read saved revisions and import returned notes. FFmpeg on PATH enables local MP4 renders. Keep your usual Director image-search dependencies and models.

Use a recent browser that resolves private subdomains of localhost. The GameBrain host listens on loopback while Director is running. A single-use link expires in 30 seconds. If it expires, use **Open GameBrain** again. The browser receives a host-only HttpOnly session on a random local hostname. The underlying access key stays in the local processes. No second account or remote login is required for this handoff.

## Try the round trip

1. Make a project, open **Canvas** and pin a wide shot, a detail, then the wide shot again. Give them 48, 72 and 36 frames respectively. Canvas order determines the edit.
2. Open **GameBrain**. Select the three placements. Preview the titles, picture directions and optional sound cues. Enter only what the team should see. The title-copy control is optional. Freeze a revision to preserve its exact text and timing.
3. Choose **Standalone film** or **Game cinematic** and send the revision. The first send sets that Director project's destination. Another subset creates its own storyboard in the same project. Use a separate project for an independent destination.
4. Open the storyboard, or expand **Write a review note**, select placement three and open that shot in GameBrain. **Production canvas** opens the project. From a linked GameBrain project, **Open Director canvas** returns to its library with the right panel open. **Finish in Director** opens its production tools. The native Artist and Editor discussion needs a configured specialist runner. An import does not launch a mission, spend provider credits or publish work.
5. Use **Review frames 120–155 in Director** on the second wide. Enter offset 7 and approve a note. It lands on source frame 127. **Open canvas placement** finds that particular occurrence. After moving it to the start and freezing another revision, the same offset is frame 7. The earlier review stays on its original revision.
6. Expand **Draft a coaching question**. Choose editing, sound, cinematography, art direction, continuity or gameplay. The editable chat draft uses approved text and the matching review. Confirm what you want to send through your chosen Director chat provider. A text-only specialist cannot verify the actual picture or soundtrack.

### What moves

Only the selected titles, typed cues, integer frames, aspect ratio, opaque identifiers and revision information go to the storyboard. Board files, chat, knowledge sources, original media, provider sessions and private file paths stay out of the sequence. **Download exact JSON** preserves the bytes under the displayed SHA-256 digest. Treat that file as private if its text is private.

A storyboard supports 1–12 placements at 24 fps in 16:9 or 9:16. Split longer boards into sequences. A placement can hold 1–1,440 frames. Notes are excluded from shot selection. Reusing a shot preserves two distinct placement IDs. GameBrain converts cumulative boundaries to milliseconds. Rough cuts require pinned footage matching the order and trim durations, with at least 100 ms per clip.

### Turn a finished Director render into an editable GameBrain cut

Render the whole board at 24 fps in Director. Use the same saved board revision, aspect ratio, shot order and durations as the frozen sequence. In **GameBrain**, choose **Check again**, then **Review a matching Director render**. Play the film and verify the picture and sound. **Copy film and pin footage** copies that entire MP4 into the private project. GameBrain stores one trim per placement in a new storyboard version. Choose **Open GameBrain storyboard** and **Create rough cut**. Reviews can still refer back to the original frames.

This optional step accepts a verified MP4 up to 512 MiB and 10 minutes. It cannot replace partial or different pins. If the canvas has changed or only a subset was sent, use the native footage controls or render and freeze a matching sequence. One continuous soundtrack stays baked into the MP4. The original edit, credits and manifest stay in Director.

When a local edit overlaps a new Director revision, inspect both versions and reconcile the cue before resending. If a receipt is interrupted, reopen its revision and use **Check again**. This checks up to 25 confirmed notes at once and reports any incompatible notes kept in GameBrain. Repeating a receipt cannot create a second copy.

## Deliver the scene

Render from Director as usual. Keep the MP4 and its manifest for credits. **Download game cinematic** packages the verified MP4, a local test page, a JavaScript module and a guide. Extract the ZIP and open `index.html` in a browser. Trigger a scene, skip it and play again to completion. The kit includes finished picture and sound. Check permissions and credits before sharing it.

For a browser game, import `bindCinematic` from `cinematic.js`. The example page connects a player action to the `director:play` event. Replace the demo button with your game trigger and have `onControl` suspend and restore game input. Keep the skip button outside the disabled gameplay controls. Call the returned cleanup function on scene exit. The module supports normal finish, skip and media failure. It does not alter or deploy an existing game.

To review the exported player inside GameBrain, open the private game project and expand **Upload a browser build**. Select the entire cinematic ZIP, give the revision a label and notes, then choose **Upload to review queue**. Open the private play page to test the scene. This creates a review version in the local studio. Publication is separate.

## Recovery and scope

Close Director before backing up the **whole** data directory. Keep the original intact. Include all catalog, knowledge, chat, board, media, clip, export and provider files alongside `gamebrain-exchange.sqlite3` and the entire `gamebrain/` directory, including its hidden marker and native database. Preserve external watched paths and linked files separately. Keep backups private. Test a stopped copy with `DIRECTOR_DATA_DIR` pointing to that copy. Compare media digests and version history before resuming. To roll back, stop the copy and reopen the original with its matching executable. Keep any later edits in the copy.

The local host leaves standalone GameBrain projects alone. It does not pair a phone, migrate an owner’s live workspace or remove either interface. A narrow desktop viewport tests layout only.

## Verify changes

Set `DIRECTOR_GAMEBRAIN_ROOT` as above. Use Python 3.11+, Node 24, Chrome, FFmpeg and ffprobe. Set `PLAYWRIGHT_MODULE` to an installed playwright-core directory and `BROWSER_EXECUTABLE` to the Chrome executable. The tests use temporary synthetic data.

```sh
python -m unittest discover -s tests -p test_gamebrain.py
python -m unittest discover -s tests -p test_combined_recovery.py
node --test tests/gamebrain-host.test.mjs tests/cinematic.test.mjs
node tests/combined_studio.cjs
node tests/combined_studio.cjs --game
```
