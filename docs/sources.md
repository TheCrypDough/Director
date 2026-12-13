# Director shot sources

Updated December 12, 2026. This is the canonical source, attribution, and refresh reference for the shot library.

## Browse announced titles

Choose **ShotDeck** in the shot library and follow **Browse announcements**. You can also scroll to **ShotDeck Tuesday Drops** under **Shot sources**. Director reads the publisher's [public editorial RSS](https://community.shotdeck.com/feed/?post_type=tuesday-drops). It uses individual title links in the ten most recent announcements. The selection changes as the publisher issues new posts. Only titles linked in a supported format appear. **Drop articles** opens the full posts.

- Search for a film or choose a release year, media type or drop date. Drop date means the publication date of a recap. A year can be unlisted even on the most recent recap.
- **Show article images** requests public thumbnails as their rows enter view. Select a thumbnail for a larger view. The online app contacts the publisher's community site without account credentials or cookies. Thumbnails use a small memory cache and stay out of your catalog, arrival count and project exports. Offline mode keeps cached titles available.
- Choose **With local shots** to find a reference you already imported. The local count opens that film in the ShotDeck collection. The thumbnail next to the count can be dragged to Canvas. Each match uses the film name, year when listed and compatible media type. If a year is missing, only a single unambiguous release can match. A matching title does not certify a particular frame. **No local match** can also mean different spelling or incomplete metadata.
- A title opens the publisher's website in a separate tab. Access there depends on your account. To bring personal stills into Director, use the export and inbox workflow below.

Opening Shot sources checks the saved announcement index. While the page stays visible, the online app checks for updates every six hours. On a network error, Director shows its last saved notices and retries after five minutes. For an unattended check, add `--tuesday-drops` to your existing `--sync --due-only` [scheduled command](#refresh-with-the-interface-closed). It checks the same six-hour cache even with the app closed. The optional JSON summary lists announcement status and counts separately from media imports.

## ShotDeck references

The **ShotDeck** view shows original stills imported into this workspace. To use specific contemporary film frames, export the corresponding personal deck as a ZIP in ShotDeck. In **Shot library → ShotDeck**, select **Import from ShotDeck** or **Choose JPEGs or ZIPs**. Select one or several ZIPs, including exports with plain names like `My Deck.zip`. A deck can contain JPEGs and PNGs together, up to 256 MiB total and 16 MiB per image. Director preserves the original bytes and filenames. **Download still** in the inspector saves the image in its original format. Duplicate imports keep their existing IDs. A still with no supplied framing shows **Set shot type**. [Export guide](https://help.shotdeck.com/decks/export-a-deck/) · [Use of images](https://help.shotdeck.com/content/how-can-i-use-the-images-on-shotdeck/)

Director imports each selected ZIP independently and lists any that failed. Retry those files to finish the batch. The picker also accepts individual original JPEGs. To import a PNG as a ShotDeck still, select the ZIP it came in. Editable Director projects also carry the imported stills and their ShotDeck provenance.

**How shot types appear.** A shot type you enter for the deck takes priority. Otherwise Director reads explicit filename labels such as `scene [Close-up].jpg`, `scene - full shot - 002.jpg`, `scene__shot-size=MCU__002.jpg` and `clip_07_medium_close_up.jpg`. It also recognizes whole framing keywords in a JPEG’s XMP Dublin Core subject list or Photoshop IPTC Keywords, and framing values in the XMP Dynamic Media `shotSize` field. Short codes such as `MCU` require a named framing field. [Adobe shot-size field](https://developer.adobe.com/xmp/docs/xmp-namespaces/xmp-dm/) · [IPTC keyword specification](https://iptc.org/std/photometadata/specification/IPTC-PhotoMetadata-2025.1.html)

Recognized sizes range from extreme wide shot to extreme close-up. Other supported labels include full shots, cowboy shots, inserts, two-shots, three-shots, establishing shots, over-the-shoulder shots and point-of-view shots. A single consistent label appears at the start of the title. Missing or conflicting cues leave **Set shot type** available. Film titles and free-text captions are not analyzed for framing. Your later edits survive reimport.

Use **Shot classifications** in the full metadata editor for additional descriptions such as establishing shot or over the shoulder. The classification facet is independent of the existing framing filter. A frame can be **Extreme wide shot** and **Establishing shot** at the same time.

Record **Media type** and **Source timecode** in the same editor when the source supplies them. Media types include Movie, TV, Commercial and Music video. Frames without a recorded type appear as **Unclassified**. Source timecode accepts `HH:MM:SS` or non-drop-frame `HH:MM:SS:FF` with a nominal frame rate. The source position stays with editable project transfers. Clip trim fields still measure seconds from the start of the local clip.

Save subsequent exports in `shotdeck-inbox` in your Director data folder. The normal scheduler checks up to two exports on its 15-second cycle. **Refresh now** and the native `--sync` command also check up to two per pass. Incomplete copies stay in place and are retried. A completed replacement becomes eligible on the next pass. Director keeps the ZIPs, stores each unique frame once and retains framing edits and canvas pins. **New on ShotDeck** opens the publisher’s [Tuesday Drops](https://community.shotdeck.com/tuesday-drops/) for contemporary titles.

For a batch of local exports, open **Shot sources** and select **Process inbox**. It checks up to 32 ready exports and works in offline mode. A deck ZIP, a JPEG and MP4 pair, or an MP4 with its metadata file each count as one export. Director finishes the current export if the batch exceeds 30 seconds. It skips web feeds and shows completed work, ready exports left, and files awaiting retry. Select it again if more exports are ready.

To save exports directly to a different folder, create a folder dedicated to ShotDeck exports. In the Director desktop window, select **Choose inbox folder** and choose that folder. Select it as the save destination when you download a deck in your browser. **Shot sources** shows the selected folder name and any import errors. If the folder becomes unavailable, Director retries it when it returns. **Use workspace inbox** switches back to `shotdeck-inbox`. Previously imported frames, metadata and canvas pins stay in the workspace.

For a headless workspace, use the desktop command listed below with `--set-shotdeck-inbox` followed by the absolute folder path, and `--data-dir` followed by the workspace path. For example, on Windows run `Director-MCP.exe --set-shotdeck-inbox "C:\ShotDeck exports" --data-dir "C:\Director workspace"`. In a source checkout, use `python desktop_launcher.py` with those arguments. Use `--reset-shotdeck-inbox` with the same data directory to restore the workspace inbox. The choice persists across restarts and applies to `--sync`, **Refresh now**, and scheduled refreshes.

### Watch downloaded deck ZIPs

In the desktop window, choose **Watch ZIP folder…** and select the folder where your browser saves exported decks. Review the folder before confirming. This adds a second, local source alongside your ShotDeck inbox. Director leaves the original downloads in place. The setting applies to this workspace and starts off disabled.

1. Export a deck as a ZIP and keep the filename supplied by ShotDeck. The watcher recognizes structured names like `1234567~1700000000_abcdef12_My_Deck.zip` with consecutive numbered JPEG or PNG stills at the top level, such as `01 - Film.jpg` and `02 - Film.png`. Selection is based on those archive and frame names. [Export a deck as a ZIP](https://help.shotdeck.com/decks/export-a-deck/)
2. Let the next automatic refresh run or select **Shot sources → Process inbox**. **Downloaded deck ZIPs** shows the folder name, the latest check, and counts for processed ZIPs, remaining work and retries. These are archive counts. The same image in multiple ZIPs adds only one still.
3. Open **Arrivals** to see the new stills. You can still select a ZIP in the ShotDeck library for a one-time import. Use the dedicated inbox for metadata files, individual JPEGs and MP4s.

#### Follow a deck by name

If the exported file is named after the deck, choose **Manage followed ZIPs… → Follow ZIP…** in the desktop window. Select the original ZIP in your watched folder, for example `City Lights.zip`. The archive must contain consecutively numbered images as described above. **Shot sources** lists the filenames you follow.

Each time you export that deck again, save it to the same folder. Director checks replacements and numbered browser copies such as `City Lights (1).zip`. It skips shots already stored and keeps your captions and pins. A similar name such as `City Lights Notes.zip` stays outside this selection. Choosing a file already named `City Lights (1).zip` follows that specific name, so select the unnumbered original when possible.

Use **Manage followed ZIPs…** to select a name and choose **Stop following**. Changing the watched folder or choosing **Stop watching** clears all selected names. The ZIP files and imported shots stay in place. The desktop commands `--follow-shotdeck-zip FILE` and `--forget-shotdeck-zip NAME` take an absolute path to an existing ZIP and a filename including the extension, respectively.

The desktop command also accepts `--watch-shotdeck-zips FOLDER` with an absolute local folder path, or `--stop-watching-shotdeck-zips`. Specify `--data-dir WORKSPACE` with the same workspace path as your scheduled refresh. Run the configuration command separately from `--sync`. This watches files already saved to your computer. Exporting selected decks still happens in ShotDeck.

### Review missing shot types

In the shot library, choose **Needs shot type** under **All shot types**. This option appears when the collection has blank framing labels. Combine it with a film or project, or use it after a deck import. Choose **Set shot type** below a still to see the whole frame. To revisit an existing label, click that label.

**Suggest shot type** returns three possible sizes, from extreme wide shot through extreme close-up. Selecting one fills the editable field. **Save shot type** applies the label to the card. Closing the editor discards the draft. When the last unlabeled card leaves the filtered list, clear the filter to see everything again. You can enter a different term at any time. Use the manual editor for clips, camera angles, inserts and other classifications.

Suggestions run on this computer using the optional [image search model](#image-content-search). Install it once from **Image content → Download search model**. The same library works without the model for manual labeling. The model compares the image to eight framing descriptions. With enough labeled images it also uses up to 1,024 recent, indexed stills in this workspace, across collections. The current still, clip posters and inactive shots are excluded from the examples. Director fits the comparison in memory for this request. It sends no frames to a provider.

The image model looks at a center crop. Check off-center subjects, group shots and very wide frames against the uncropped preview. The suggestions cannot establish a camera, focal length or an original production label.

### Follow selected ShotDeck links

Open **ShotDeck links** in the ShotDeck library or the right Canvas drawer. **Open ShotDeck** opens the live catalog in a separate browser tab. Sign in there if needed. Open an individual shot and copy the address. Paste up to 200 shot addresses, one per line, then choose **Save links**. You can also drag a browser link onto the **Canvas** button, the open drawer or the full canvas. Review the draft before saving. Save or close any open edit dialog first.

Director keeps the shot ID and strips the movie filter, search terms and other browser state. The saved list belongs to this workspace and persists across restarts. Director never requests the linked page to fill the list. A saved link uses no image storage and adds nothing to a project's production inputs.

- **Waiting** means Director needs an original still with the exact link. Import an individually exported JPEG with its original filename, import a deck and attach the link to the matching frame, or use an inbox deck with an exact metadata entry. For an individual JPEG in the inbox, use [filename import](#import-by-filename). Return to the tab or reopen the list to check matches. The list also refreshes when Director announces new arrivals.
- **Ready** means one active local ShotDeck still with the same case-sensitive ID and exact source address has an available file. Drag its preview onto **Canvas** or into the open drawer. To add a batch, select the shots and choose **Pin selected**. The project name appears beside the button. Repeat pins leave the existing project frames in place.
- **Needs review** appears under **Waiting** when multiple active originals carry the same ID. Compare the images before moving any duplicates to Archive. A matching video alone cannot stand in for a still.
- **Forget link** removes the bookmark from this workspace.

Some decks contain stills with numbered names like `01 - Film.jpg` or `02 - Film.png` without a shot ID. Open the imported still in Director and expand **Attach ShotDeck link** below the credit. Paste the shot address, open the comparison link and check the exact frame. Confirm only when the image matches. Director checks the local original against its SHA-256 before recording the source. The link is permanent once attached and belongs to one still.

### Add exact links and framing to an inbox deck

For a deck named `my-deck.zip`, put optional `my-deck.zip.metadata.json` beside it in the inbox. Use the SHA-256 of each original JPEG or PNG inside the ZIP as the key. The sidecar supplies exact shot links you already verified and optional labels. It can cover any subset of the deck's stills.

```json
{
  "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef": {
    "source_url": "https://shotdeck.com/shots?shotId=AbCd1234",
    "shot_size": "Close-up",
    "shot_type": ["Single", "Profile"],
    "film": "Your title",
    "year": "2026",
    "media_type": "Movie",
    "time_period": "1940s",
    "people_count": "1",
    "lighting_type": "Practical light",
    "lens_size": "Long Lens",
    "film_format": "Film - 35mm",
    "optical_format": "Spherical",
    "lens": "85 mm",
    "aspect_ratio": "1.85:1",
    "tags": ["Collection: Night interiors"]
  }
}
```

Replace the example key with the original image file’s hash. On Windows, use `Get-FileHash -Algorithm SHA256`. On macOS and Linux, use `shasum -a 256`. Each entry requires the canonical shot URL. You can also supply `shotdeck_id` when it matches that URL. The optional `shot_size` takes a recognized framing label such as `Close-up` or `MCU`, and `shot_type` takes an array of one to 40 nonempty classifications up to 80 characters each. Director accepts UTF-8 JSON up to 4 MiB and 10,000 keys.

Sidecars for decks, individual JPEGs and MP4s can include a title, film, year, media_type, time_period, director, cinematographer, genre, camera, lens, lens_size, film_format, optical_format, people_count, lighting_type, aspect_ratio, composition, lighting, time_of_day, interior_exterior, location, camera_angle, movement, description, tags, colors, source_timecode and source_timecode_fps.

Use four digits for the release year. The period describes when the depicted action takes place. Use Movie, TV, Commercial or Music video for media type. The source timecode uses HH:MM:SS or HH:MM:SS:FF with an integer nominal frame rate. Keep each text field within 300 printable characters, with up to 4,000 for the description. Use arrays of up to 40 strings each for tags and colors, with at most 80 characters per entry. Omit unknown fields.

When transferring to an empty workspace, put the metadata file in the inbox first, then the matching archive or clip. The title applies when the media is first imported. Keep the metadata beside the ZIP.

The inbox detects a sidecar even when it arrives after the ZIP. It fills missing source links, plus missing descriptive labels on unedited shots. The open ShotDeck gallery picks up the saved changes at its next refresh, including when the number of shots stays the same. Invalid or conflicting entries put the ZIP and sidecar in retry. Correct the file or move it out of the inbox to let Director retry. Removing a processed sidecar preserves metadata already saved in the catalog.

For a selected JPEG whose exact ShotDeck link you already have, the authenticated local `POST /api/shots` accepts the original `image_base64`, `provenance_kind` set to `shotdeck_reference`, the JPEG's `original_sha256`, and a `source_url` of the form `https://shotdeck.com/shots?shotId=AbCd1234`. Director checks the checksum and records `shotdeck_id` from the URL. An explicitly supplied `shotdeck_id` must match the link. This attaches the link you provide without contacting ShotDeck. Importing the same bytes enriches the existing record while retaining its ID and local annotations. Use this route only for authorized images you can match to their ShotDeck page.

Import an MP4 exported from ShotDeck to play and trim it locally. Director keeps the clip's poster private when the import or its saved catalog record identifies ShotDeck. Remove protected references from the selection before publishing a public snapshot. The canvas bridge gives the AI host framing text for those references. The editable project format retains the source restriction for local transfers. The ShotDeck collection and feed count original stills from individual JPEG and deck imports.

When a private still and imported MP4 carry the same exact ShotDeck shot ID, the still inspector offers **Matching motion**. In **Import a shot**, paste the clip's original ShotDeck shot URL into **Source link**. You can switch between the original still and the local clip, pin the clip separately, or open its trim tools. The match uses the saved publisher link on the movie import. Saved pins of the still continue to render the still. Archive and Trash hide the clip from new matches until it is restored.

In the library, open **Motion availability** and choose **Local clips** for imported MP4s or **Stills with matching clips** for original ShotDeck stills with an active exact-ID match in the workspace. The filter composes with text, framing, and the current collection. Choose **All references** to find local clips across collections. For the associated stills, choose **ShotDeck** and **Stills with matching clips**. **Movement** filters written camera-movement metadata.

### Find a still in a clip

1. In **Shot library**, select **ShotDeck** and set **Motion availability** to **Stills with matching clips**.
2. Open the still. Under **Matching motion**, choose a take if several are available.
3. For an original JPEG, choose **Find frame in clip**. Director pauses at the closest verified visual match. For a PNG, choose **Show clip** to play the linked motion. Choose **Show still** to return to the image.

The first local frame is frame 1. The displayed seconds mark the start of the matched frame inside this MP4. **Source timecode** is the separately recorded position in the film. The lookup leaves that field, the clip and the canvas sequence unchanged.

This operation uses local FFmpeg and the same file and image checks as automatic pairing. A matching shot ID identifies a candidate clip. A crop, grade, title card or shortened edit may omit the matching frame. Try the source take if available. Very similar frames can be visually indistinguishable. **Show clip** lets you review the footage from the beginning even when a match cannot be verified.

### Save a frame from a clip

1. Install FFmpeg and open **Shot library → All references**. Choose **Local clips** under **Motion availability**. Open the clip by its title or still. If you started on a matching ShotDeck still, open the linked clip itself.
2. Choose **Save a frame**. The player pauses. **Suggested shots** shows moments on either side of likely cuts. **Across the clip** samples one continuous take at intervals. Select a thumbnail, drag the slider or enter a position in milliseconds. Use the large paused image to judge framing.
3. Enter a shot type and optionally a title. Choose **Save still**. Use **Pin saved shot to canvas** or **Open saved shot**. The inspector lists its position within the source MP4 and can reopen that clip.

The scan runs on this computer and creates no library entries. It examines up to 1,200 decoded frames in a complete single-video-track MP4 and shows up to 12 suggestions. Camera movement can resemble an edit, and dissolves can go undetected. When a filmstrip is unavailable you can still try the playhead. Previews use reduced color and resolution. Saving reads the original file, including when you use a temporary playback preview.

Director stores the selected video frame as a native-size RGB PNG under **All references**. The 12-megapixel and 16 MiB limits apply. Choosing the same frame of the same clip again reopens the existing entry with its first title and labels. The frame keeps the film credits and source restrictions. It has its own shot type and clip position. A clip position is independent of the film's timecode. The ShotDeck collection and feed count original stills separately from frames saved from clips.

### Automatically import matching motion exports

**When both original filenames include the shot ID**, save the JPEG and MP4 together in the dedicated inbox. For example, `Film_AB12CD34.jpg` and `Film_AB12CD34.mp4` share the same title and eight-character suffix. Keep the ID as exported, using uppercase letters and digits. Either file can arrive first. Director waits for a unique pair with identical stems. It ignores unmatched files, ambiguous extensions and browser copy suffixes such as ` (1)`.

Director reads the ID from the names and uses FFmpeg to compare the JPEG with decoded frames. The check runs locally. It can detect a mismatched video but cannot establish who produced a file or authenticate a renamed ID. Use the original files and review the source link. The two originals are stored together or neither is added. If a file changes or verification fails, **Shot sources** reports the error and retries. Replacing either file triggers a new check. Select **View stills with matching clips** after import. Add the shot type in the inspector if the JPEG lacks a framing label.

Automatic pairing accepts JPEGs up to 16 MiB and non-fragmented MP4s up to 32 MiB with one video track, no embedded cover art and 3 to 1,200 frames. The decoder limits each image to 12 megapixels and each verification pass to eight seconds. The still and clip must have similar aspect ratios, and the clip must show motion. Director compares brightness, color and image structure. It declines ambiguous images and conflicting shot IDs. It never changes the files in your inbox.

**When an MP4 lacks a matching JPEG filename**, [match it to a saved still](#import-by-filename) or use a metadata file. This also works for a shot that is too dark or static to verify visually. For `council.mp4`, name the sidecar `council.mp4.metadata.json`. Place the sidecar in the inbox **before the first import** to override filename matching. A later sidecar cannot replace a saved source ID. If you imported a misnamed pair, move those files out of the inbox and archive the incorrect entries. Keep the original workspace intact. Use the desktop workspace selector to open a fresh workspace, then import the correctly named originals there. If you have a workspace backup from before the import, you can open a separate copy of that backup instead.

```json
{
  "original_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "source_url": "https://shotdeck.com/shots?shotId=AbCd1234",
  "title": "Council group shot",
  "shot_size": "Medium wide shot",
  "shot_type": ["Group shot"]
}
```

Use the hash of the original MP4 and the verified source link for that export. You can also provide `shotdeck_id`, `film`, and `year`. A corrected sidecar makes the clip eligible again. Director uses FFmpeg to check the video, keeps the original bytes, and applies the same private-reference controls as a manual import. Shot sources counts clips separately from deck ZIPs. A still and its clip can arrive in either order. Open the still inspector after both have arrived to see **Matching motion**.

## Review arrivals

Choose **Arrivals** in the navigation rail. The count shows unread original ShotDeck stills in this workspace. The dates indicate when Director received them. **All** includes earlier imports, which start unread the first time you open this version. **Unread** narrows the list to frames you have yet to mark as read. Click a still to inspect it or drag it directly to Canvas.

**Mark all as read** applies through the newest arrival in the loaded list, including older pages. If new frames arrive while you review, select **Refresh arrivals** to include them. You can mark any still unread again. Read status persists in the workspace. Moving a shot to Archive or Trash hides it and restoring it retains its read status. A file removed manually outside Director can still appear in the history as unavailable. The list tracks imports here, independently of Tuesday Drops announcements and notifications in a ShotDeck account.

### Individual JPEGs

For a manual import, select **Shot library** and **ShotDeck**, then **Import from ShotDeck** or **Choose JPEGs or ZIPs**. Select one or more JPEGs in the same picker as deck ZIPs. Keep the original filename with the eight-character shot ID, such as `Film_AB12CD34.jpg`. Director records the ID from the filename and computes the checksum locally. A filename is a label supplied by the user. Director makes no request to the publisher to authenticate it. Renamed JPEGs without the ID require the inbox method below or a deck ZIP.

For unattended intake with custom labels or a renamed file, save an original JPEG and its metadata file in the inbox. Use the complete filename plus `.metadata.json`, for example `scene.jpg.metadata.json`. Replace the example checksum and shot link with the values for your file. An ID in the original filename must agree with the link. The same optional fields used for deck frames are available.

```json
{
  "original_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "source_url": "https://shotdeck.com/shots?shotId=AB12CD34",
  "film": "Your film title",
  "shot_size": "Wide shot"
}
```

With **Import by filename** off, the inbox waits for a metadata file when a still arrives alone. For automatic pairing with a matching MP4, omit both metadata files and keep the two original names. If you provide separate metadata files for both, Director processes each export independently. A single original JPEG is limited to 16 MiB. Repeated imports of identical bytes preserve the existing record and read status.

### Import by filename

1. Use the workspace inbox or select **Choose inbox folder** in the desktop window. Choose a dedicated folder, since this option also processes matching files already there.
2. In **Shot sources**, turn on **Import by filename**. The choice starts off and resets when you switch folders. The current folder keeps its setting across desktop restarts and scheduled checks.
3. Save the original `Film_AB12CD34.jpg` there. Keep the underscore and eight uppercase letters or digits. Director imports it without a metadata file. Check **Arrivals** and add any missing framing in the inspector.
4. Save the original `Film_AB12CD34.mp4` in the inbox when available. If the JPEG is already in the library, Director can match the MP4 even when the JPEG is no longer in the inbox. It checks the exact ID and compares decoded frames with the saved original. A new standalone clip inherits known framing, shot classifications, release year, media type and source timecode from the matching still. It has its own playback position and notes.

**If the MP4 arrives first**, it waits without holding up other files. If the two originals are present together, Director verifies them as a pair before saving either one. Select **Process inbox** to check now. When a deck or a JPEG with metadata provides a missing original JPEG, the next check can match the waiting clip. Restore an archived still before trying to link another clip.

**When you supply metadata**, copy it into the folder before the corresponding media. Director uses those instructions during import. Late metadata can fill gaps, but it does not replace saved titles or user edits. Use **Edit shot metadata** for corrections. Resolve duplicate filenames and ambiguous IDs before importing. A filename alone cannot authenticate a source.

Turning off **Import by filename** keeps the saved library and leaves the originals in place. Deck ZIPs, explicit metadata imports and matching JPEG/MP4 pairs still work. No option signs in to the publisher or retrieves member files.

### Camera and people filters

Open **Filters** and type a name or value in **Find a filter**. Typing narrows the controls. Choosing an option filters the shots. Clear the lookup to see all available controls again. **Reset filters** removes the applied choices. Filters appear when at least one record in the collection has the relevant information.

Use **Edit shot metadata**, **People, lighting and optics** on an individual import, or include the same values in an inbox metadata file. Each field is optional. Use one consistent term for each value across your project.

| Filter | JSON field | What to record |
| --- | --- | --- |
| Number of people | `people_count` | Use `0`, `1`, `2`, `3`, `4`, `5` or `"6+"`. Leave it blank if the count is unknown. |
| Lighting type | `lighting_type` | The light source, such as daylight or practical light. Keep the effect, such as hard backlight, in `lighting`. A combination of sources is a single filter value. |
| Lens size | `lens_size` | The reported category, such as Wide Lens or Long Lens. Keep the model in `lens`. |
| Film format | `film_format` | The capture medium, such as Digital or Film - 35mm. |
| Optical format | `optical_format` | A recorded optical description such as Anamorphic or Spherical. |

In the main search bar, try **no people**, **two people at night** or **six or more people**. A recorded count takes priority over the framing label. For an uncounted reference, a two-shot or three-shot annotation can still match the corresponding search. Use the **Number of people** filter to require an explicit count.

The camera fields belong to the reference frame. A verified matching clip can inherit these details from its JPEG when imported. A newly captured frame can show a different composition. Review that frame separately. Director does not infer lens type from the shape of a frame or count people from performer credits.

### Sort by shot time

Filter to a film and select **Shot time** in the library sort menu. Director orders recorded positions from earliest to latest and shows them under the images. Frame numbers are compared using the nominal rate saved with each shot. Equal positions show newer imports first. Untimed and invalid positions follow the timed shots. Use **Find frame in clip** for the corresponding position within a local MP4.

## Private ShotDeck feed

From **Shot sources**, select **Open private ShotDeck feed** to view the current workspace’s imported frames as JSON. The feed starts empty and updates as Director imports new deck exports, including those picked up from `shotdeck-inbox`.

For a local script, request `/api/shotdeck/feed?limit=50` from the running workspace’s origin. The `shots` array lists frames newest first. Follow `next` for older pages until it returns `null`. Each frame’s `image_url` is relative to the same local origin. Entries with a supplied exact link include `source_url` and `shotdeck_id`. Check the first page again for new arrivals and use each frame’s `id` to recognize entries you already received.

The feed includes its `revision`. Poll `/api/shotdeck/status` for the latest revision. A different value signals that the active collection changed, including an update to an existing frame’s labels or source link. Re-read the relevant pages and update matching IDs in your local cache. The shot count can stay the same.

The server listens on loopback. Programs running on your computer can read the feed without a token. On first upgrade, Director orders existing frames by their original library import. Subsequent frames enter the feed when they join the ShotDeck collection.

## Director originals

**Director originals** contains AI-generated frames staged for fictional projects. The generated origin stays attached when you edit craft labels, pin a frame or restore an editable project. **Titles** groups the frames by project. If the ShotDeck collection is empty, the library opens to this collection when it has frames.

Authenticated local imports can set `provenance_kind` to `director_original` on `POST /api/shots`. Include a title, a fictional project in `film`, the framing in `shot_size`, and any visually verified craft metadata. Search this collection using `collection=director_originals`. Supply repeated query keys for multiple choices. A shot can match any value within the same facet and must match each active facet.

For a batch of finished original images, place each `path`, `title`, `film`, and `shot_size` in a JSON array. Add an optional `sha256` and any available craft labels. Relative paths resolve from the manifest directory. From a source checkout, run `python tools/import_originals.py originals.json --check` to validate the files, then `python tools/import_originals.py originals.json --origin http://127.0.0.1:7123` to import into the running workspace and verify the served bytes. Replays keep existing IDs and edited labels.

## Find by color

Choose **Color** in the shot library. Sample a custom color, enter six hex digits or choose a gel preview. The eight gels approximate an on-screen look. Actual lighting depends on the source, filter and camera. To start from a reference, open its inspector, choose **Calculate still palette**, then select a swatch.

**Find closest shots** keeps the current collection. In the library, **Keep library filters** also applies the active metadata search, shot filters and motion availability. Uncheck it to widen the search without clearing the library. Image descriptions are excluded. A clip is represented by its poster frame. Select a result to inspect it, or drag it onto **Canvas** in the dialog header.

Director samples up to five representative colors from visible pixels using local FFmpeg. It ranks each shot by the nearest sample in OKLab color space. **Close colors only** limits results to a distance of 0.10 or less. A color occupying a very small part of the frame may be missing from its palette. Catalog color tags remain unchanged.

The first search reads 32 frames at a time and saves palettes in this workspace. A later search reuses them while the source file is unchanged. Large JPEGs over 40 and up to 100 megapixels use half-resolution decoding for palette extraction. The original stays untouched. **Stop and show results** finishes the current group and labels the results as partial. Run the search again to finish checking the collection.

## Visual matching and title discovery

In **Search shots**, describe the framing, light or camera movement you want. Use an exclusion such as `close-up at night without handheld camera` or `two people outside after dark, not backlit`. Director shows the interpreted exclusion beneath the search field. Craft exclusions use affirmative craft labels and tags. A frame with no movement or lighting label can still appear. Exact film and shot titles remain searchable.

Use **Find by image** in the library with a JPEG, PNG, or WebP up to 16 MiB. From a shot, use **Find visually similar stills** to compare it with the selected reference collection. Director uses local FFmpeg to compare color distributions and the placement of light and dark areas. The first search can take longer while Director indexes the collection. The query image stays in memory on your computer. Director caches descriptors for library files in the workspace.

Choose **Calculate still palette** in the inspector to sample the saved image with local FFmpeg. The palette shows representative hex colors alongside any catalog color annotations. The image stays in the workspace.

Choose a collection in **Shot library**, then open **Discover**. Releases with a known year appear newest first. Cards separate media types. A card with no year opens every edition of that title and media type. **Find people** searches credits, with the most represented people first. A card opens its matching shots. Dragging it onto **Canvas** pins the pictured frame. Scroll down for recent additions and craft studies.

Use **Edit shot metadata → Performers in this shot** to enter one name per line. Keep a suffix such as “Jr.” on the same line. Each name travels with the shot as a `Performer: Name` tag, including in editable project files. A cast list alone does not establish who appears in a frame. Director reads the names you supply and does no face recognition. For directors and cinematographers, separate shared credits with semicolons.

In **Titles**, choose a release year, media type, camera, lens, lens size, film format, optical format, aspect ratio, time period or collection. A single shot must match every one of these filters. The cover, count and credits use the matching shots. The filters follow you into **Shot library**, including when you choose **Browse selected**. Title search and genre narrow the title list itself. **Reset filters** clears the search and filter controls.

Use **Collections** when importing or editing a shot. Enter one name per line. Each is saved as a tag such as `Collection: Night interiors`. Select that collection in **Titles** to browse it across films. A shot can belong to several collections.

Choose **Details** to see up to six local frames for the selected release. Open a frame to inspect it or drag it to **Canvas**. The preview favors different shot sizes among the first 24 matches. For a release without a recorded year, it looks for undated frames among up to 192 matches. The title's main browse button opens the full filtered selection.

In **Details**, choose a release when a title has more than one edition. Use **Add synopsis or links** to write a synopsis and save up to six named HTTPS links to a distributor, streaming service, or other source. The details stay in your local workspace and follow the release across collection views. Director opens a link only when you select it. Check availability on the linked site.

Choose **Organize shot** in the inspector, or select a batch and open **Organize selected**, to archive a reference or move it to Trash. Both actions remove it from active browsing, search, title counts, and the private ShotDeck feed. Existing canvas pins and local media remain available. Open **Archive & Trash** from the library to restore a reference to its original collection. A batch can contain up to 100 shots.

## Image content search

In the library, choose **Image content** and describe the visible subject, scene, or composition. Director ranks stills from the current collection and respects the active filters. Choose **Stills with matching clips** to narrow the results to stills that have motion counterparts. Use **Metadata** for exact titles, equipment, and other written craft details.

On first use, **Download search model** installs a verified 155 MB CLIP model in the local workspace. The download uses fixed, checksum-verified model files. After installation, image decoding, indexing, and text matching run on the CPU without a connection to a provider. Director keeps the image index in the local catalog. Image queries stay in session memory. Indexing runs in batches and reports progress before showing the ranked results.

The native desktop packages include the inference runtime. For a Python source install, use `python -m pip install -r requirements-image-search.txt` in the same environment used to run Director. [Model source](https://huggingface.co/Xenova/clip-vit-base-patch32/tree/6b7c523703ae26e39be4b03774966f8571c7f523) · [Third-party notices](third-party.md)

For JPEGs above 40 and up to 85 megapixels, Director requests a smaller decode before running the model. The 40 megapixel decoded image limit, 18,000 pixel edge limit and 16 MiB file limit still apply. Installing an update rechecks previously skipped stills once. Original files stay unchanged.

## Search inside clips

1. In **Shot library**, choose **All references** and switch **Metadata** to **Clip content**. ShotDeck has its own collection of stills. Its matching MP4s are in All references.
2. Type what you expect to see, such as a blue car under streetlights. Add a film or framing filter to narrow the candidates. The app uses the same one-time model download as Image content, plus local FFmpeg and FFprobe.
3. The first search samples local MP4s in small batches. **Stop and show indexed clips** ranks the clips already processed. **Resume indexing** continues from saved progress. Closing the view also stops new interactive batches.
4. Each card shows **Best match** in local playback time. Preview starts there. Opening a card pauses at that moment, including after making a compatible preview. Drag the clip to Canvas for the full take. Use **Save a frame** for a separate still.

Director checks each MP4 against its stored identity before decoding. It samples up to four frames near 10%, 37%, 63% and 90% of the video, retains timestamps and numerical image features in the local catalog, and removes the temporary files. It ranks each clip by its strongest visual match and shows that clip once. Brief events between samples can be missed. The model compares individual images, so it cannot distinguish the direction of motion or search audio. Use the movement filter for camera moves. Search text stays out of URLs and saved searches.

## Fresh installations and upgrades

Reference collections start empty on fresh installations. **All references** contains the frames you import and any material from feeds you configure. A newer export of a personal deck adds new ShotDeck frames without replacing older pins. A publisher-authorized integration is required for live access to its complete catalog.

Upgrading an older workspace retires the introductory catalog and its default feeds from browsing. Existing canvas references retain their identities. If the previous installation’s image folder is available, Director preserves the original bytes for older pins. [Upgrade instructions](install.md)

## Owner-configured sources

The in-app scheduler checks every 15 seconds. An enabled custom feed uses its saved refresh interval. Opening the app checks sources that are due. **Refresh now** requests another batch.

Every refresh starts at the current first page. After the initial refresh, a run may also read one continuation from a newer batch and one page from the saved historical position, for up to three pages per source. Fresh discovery and the historical sweep keep separate positions in SQLite. An older sweep restarts at the current first page after reaching the end. This picks up new additions and gives older entries another pass. Cinematic metadata for community images is unreviewed.

Page positions advance after processing completes. If a request fails, committed images remain usable and the failed page can be retried. Director records each new image and its source count in the same database transaction. Content hashes and saved source identities deduplicate repeated images, including byte-identical copies from different URLs. Failed sources record the error and a persistent exponential delay between one minute and six hours. An HTTP 429 or 503 `Retry-After` header can extend that delay up to one day. Manual and scheduled refreshes both respect it. Network requests use a 12-second timeout, and response limits are 16 MiB for images and 2 MiB for feed documents. Images, credits, and progress persist in the local data directory.



## Refresh with the interface closed

To prepare new shots for visual search, add `--index-search` to the scheduled command below. This requires the search model already installed from the library. The command never downloads a model. It alternates still and clip batches for about a minute, finishing work in the current batch. The next run resumes unfinished indexing. The JSON report lists search progress under `search_index` separately from new imports. Counts are measured at the start of each batch. If the tools are missing, install FFmpeg and FFprobe and restart Director. The command supports `--tuesday-drops` and `--index-search` together.

Run the native executable with `--sync` for a single refresh without opening a window or browser. For repeated runs with your OS scheduler, use `--sync --due-only` to check the inbox every time and refresh enabled remote feeds only when they are due. Pass `--data-dir` with the folder shown by **Open my data folder** to keep the task tied to that workspace. Without that argument, both launchers use `DIRECTOR_DATA_DIR` when set. Otherwise, the native launcher uses the remembered desktop workspace if valid, then falls back to its default. The Python source launcher uses its default.

| Installation | Program or script | Arguments |
| --- | --- | --- |
| Windows Task Scheduler | `C:\Apps\Director\Director-MCP.exe` | `--sync --due-only --data-dir "C:\Director workspace"` |
| macOS launchd | `/Applications/Director.app/Contents/MacOS/Director-MCP` | `--sync`, `--due-only`, `--data-dir`, `/path/to/Director workspace` as separate `ProgramArguments` entries after the executable |
| Linux cron or systemd | `/opt/director/Director/Director` | `--sync --due-only --data-dir "/path/to/Director workspace"` |
| Python source installation | Your Python executable with the repository as its working directory | `-m director --sync --due-only --data-dir "/path/to/Director workspace"` |

Use plain `--sync` or **Refresh now** to check enabled feeds ahead of their normal schedule. Both scheduled and manual refreshes respect retry delays. A single process lock coordinates the app's scheduler, manual refresh and the headless command for each data folder. If another refresh owns the lock, the command reports `already_running` and leaves that refresh in progress. The native executable exits `0` for a completed check or a lock skip, `1` for an incomplete refresh or startup failure, and `2` for invalid arguments. It writes the result as JSON when a console stream is available. On Windows Task Scheduler, inspect **Last Run Result** for the exit code. Director's **Sources** view shows the saved per-source status and retry information.

## Community Reference Feed

Add the [public feed](https://raw.githubusercontent.com/TheCrypDough/Director/main/reference-feed/index.json) in **Shot sources → Add a shot feed**. Use **Community Reference Feed** as the name. Connect it once and choose how often Director should check. **Refresh now** checks for a new release on demand. Browse **All references** and select the **Community reference feed** tag to see its stills. Each still identifies the production, framing and reuse terms. [Feed credits and curation](https://github.com/TheCrypDough/Director/tree/main/reference-feed)

## Optional JSON feeds

Include `source_timecode` for a known source position. Use `HH:MM:SS` or supply both `HH:MM:SS:FF` and a whole-number `source_timecode_fps` from 1 to 100. Director preserves valid timing on new imports. It skips invalid or unsupported timing while importing the rest of the frame. Local edits survive later refreshes.

For each image, the publisher can include a `sha256` field containing the 64 hexadecimal characters of the file’s SHA-256 digest. Use the bytes served by `image_url`, or by `thumbnail_url` when that is the only image provided. Director checks each new download against that value before saving it. A mismatch stops the current page and schedules a retry. Earlier imports stay available. Feeds without a checksum still work, and Director skips previously imported origins.

Add a public HTTPS JSON feed in Sources. Use an authorized feed with explicit image rights and credit. The feed must work without account credentials, cookies, API keys, or secret query parameters. Director checks resolved addresses before network requests and validates redirects. Feed pages and feed redirects stay on the configured hostname. Images may come from a separate public HTTPS host.

```json
{
  "shots": [
    {
      "title": "Canal at dusk",
      "film": "Your authorized film",
      "year": "2026",
      "image_url": "https://your-public-host.example/frame-001.jpg",
      "source_url": "https://your-public-host.example/film-and-rights",
      "license": "CC BY 4.0",
      "license_url": "https://creativecommons.org/licenses/by/4.0/",
      "attribution": "Film author; thumbnail resized by publisher",
      "tags": ["Canal", "Reflection"],
      "colors": ["Blue", "Amber"],
      "shot_size": "Wide shot",
      "composition": "Leading lines",
      "lighting": "Practical light",
      "time_of_day": "Dusk",
      "interior_exterior": "Exterior"
    }
  ],
  "next": null
}
```

Each page accepts up to 100 shots. Put the newest entries first so updates appear promptly. Set `next` to a relative path or same-host HTTPS URL and omit it at the final page. A single-page feed can also use a top-level array of up to 100 items. Every remote item requires `image_url` (or `thumbnail_url`), `source_url`, `license`, and `attribution`. The configured URL is checked on every refresh, and the historical position is tracked separately.

`Catalog.configure_sources({"sources": [...]})` accepts `id`, `name`, `kind` (`json` or `commons`), `url` (JSON feeds), `category` (Commons), `enabled`, and `interval_hours`. Name, interval, and enabled changes preserve saved positions and counts. Changing the URL of a JSON feed, the Commons category, or the kind starts a new source position and counter while preserving images already in the library. Owner edits take precedence over in-progress refreshes. Omitted sources remain configured and can be paused by setting `enabled` to `false`.

## Local imports, search, and storage

Local import accepts a browser-selected PNG, JPEG, or WebP up to 16 MiB, as `image_base64` or `data_url`. It never dereferences an arbitrary filesystem path and never uploads the image. An existing image's content hash returns its existing record. User-provided rights are retained; if omitted, the image is labeled as personal reference with rights retained by its owner. Import only material you are authorized to hold and use.

`Catalog.update_shot(id, payload)` edits local titles, descriptions, camera/lens/movement, lighting, other cinematic fields, tags and colors. It preserves the shot ID and image asset, so saved references remain stable. Seeded and downloaded content keeps immutable provider licensing, attribution, source links and original provenance; attempts to rewrite them are rejected. Personal imports can update their own rights/credit fields, while the original import provenance remains recorded. Local metadata edits survive source refresh and restart.

Search accepts `q`, `page`, `page_size`, `sort`, and `ids`. Exact filters accept `film`, `year`, `director`, `cinematographer`, `shot_size`, `shot_type`, `composition`, `lighting`, `time_of_day`, `interior_exterior`, `location`, `aspect_ratio`, `genre`, `camera_angle`, `lens`, `camera`, `movement`, `source_name`, `tag`, and `color`. `ids` is a comma-separated set of shot IDs, useful for favorites. An explicitly empty value matches nothing. Exact filters combine with offline concept matching. Phrases such as “lit from behind,” “two people talking,” and “from above outside after dark” map to craft labels and caption terms. Exact title and film matches remain discoverable. Search uses only the stored annotations and captions. Unknown query terms constrain the results. `sort` supports `relevance`, `newest`, `title`, `film`, and `year`.

The current API returns `shots`, `total` (filtered), `library_total`, `page`, `page_size`, `pages`, and `facets`. Each facet contains `{value, count}` options for the whole library. Image URLs are local `/media/<shot-id>` routes. Personal metadata and imported images belong in the runtime data directory, not this public repository. Keep that directory out of Git.
