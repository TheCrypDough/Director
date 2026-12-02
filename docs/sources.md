# Director shot sources

Current version: 2026-12-02 UTC. This is the canonical source, attribution, and refresh reference for the shot library.

## Offline starter library

The U.S. film edition of Director includes **328 offline stills from 11 films**. Director preserves the complete image composition when showing references in the contact sheet. The live-action collections contain 234 individually selected and labeled frames from six silent classics, and 70 frames from three early Technicolor films. The underlying films have different copyright terms abroad. For example, the exact [*The Kid* file record](https://commons.wikimedia.org/wiki/File:The_Kid_(1921).webm#Licensing) identifies continuing protection in several countries. The collection pages identify the exact source editions, timestamps and rights. [Silent classics](silent-classics.md) · [Early color](early-color.md)

The two Blender films supply an additional 24 frames, 12 from *Sintel* (2010) and 12 from *Tears of Steel* (2012). Their 960-pixel JPEGs total approximately 1.16 MiB.

`director/seeds/shots.json` is the asset index and reproduction manifest. Each entry records the original frame URL, original frame number, JPEG filename, SHA-256, film credit, license, and attribution. The retained binary images are the optimized offline viewing assets. Full-resolution PNG originals and contact sheets are not required at runtime and are not bundled.

| Film | Image license and attribution | Primary project evidence | Original frame collection |
| --- | --- | --- | --- |
| Sintel | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). © copyright Blender Foundation \| durian.blender.org. Thumbnails resized and JPEG encoded by Director. | [Official sharing policy](https://durian.blender.org/sharing/), [official film description and director credit](https://durian.blender.org/about/) | [Xiph lossless frame collection](https://media.xiph.org/sintel/sintel-1080-png/), [collection README with explicit film-image licensing](https://media.xiph.org/sintel/sintel-1080-png/README.txt) |
| Tears of Steel | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). (CC) Blender Foundation \| mango.blender.org. Thumbnails resized and JPEG encoded by Director. | [Official project description](https://mango.blender.org/about/), [official director and cinematographer credits](https://mango.blender.org/team/) | [Xiph lossless frame collection](https://media.xiph.org/tearsofsteel/tearsofsteel-1080-png/), [collection README with explicit film-image licensing](https://media.xiph.org/tearsofsteel/tearsofsteel-1080-png/README.txt) |

Xiph identifies these as lossless copies of the Blender open movies; it hosts individual frame files, so no multi-gigabyte film download is needed. Blender also maintains an [official movie download index](https://download.blender.org/demo/movies/). Be careful with its soundtrack copyright notice: the soundtrack has a different license. This project distributes still images only.

Film logos and trademarks are excluded from the open-movie license. The actors' image and privacy rights remain applicable; image copyright permission does not imply endorsement or waive personality rights. The starter selection contains scene imagery rather than logos, posters, or credit screens.

Director and cinematographer credits come from the official project pages. The visual labels (shot size, lighting, color, time of day, composition, location, and descriptions) are **Director editorial observations**, not assertions about camera settings or production records. Unknown cameras, lenses, and unverified cinematographer credits are left blank. In the animation, a label such as “day” describes the depicted scene.

## Enabled recurring sources

Two Wikimedia Commons sources are enabled on first launch:

- [Film screenshots](https://commons.wikimedia.org/wiki/Category:Film_screenshots)
- [Film stills](https://commons.wikimedia.org/wiki/Category:Film_stills)

These are public, changing community categories accessed through the [official Commons API](https://commons.wikimedia.org/w/api.php), using [Categorymembers](https://www.mediawiki.org/wiki/API:Categorymembers) and [Imageinfo](https://www.mediawiki.org/wiki/API:Imageinfo). Refresh does not scrape commercial film libraries. The source host sees normal public download requests, including the computer's IP address. User images and searches are never transmitted to Commons or custom feeds.

Each Commons page requests up to six files in category timestamp order, newest first, along with thumbnails and rights metadata. Director accepts PNG, JPEG, and WebP files with explicit CC BY, CC BY-SA, CC0, or public-domain labels and a file-description link. CC BY and CC BY-SA entries also require a creator credit and license link. Published credits and source links stay with the local image. Check the linked Commons page for applicable terms and attribution before reusing an image. [Wikimedia Commons reuse guidance](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia)

The in-app scheduler checks every 15 seconds and refreshes enabled sources at their configured intervals, initially six hours. Opening the app refreshes sources that are due. Refresh now requests another batch. Community content changes according to upstream availability.

Every refresh starts at the current first page. After the initial refresh, a run may also read one continuation from a newer batch and one page from the saved historical position, for up to three pages per source. Fresh discovery and the historical sweep keep separate positions in SQLite. An older sweep restarts at the current first page after reaching the end. This picks up new additions and gives older entries another pass. Cinematic metadata for community images is unreviewed.

Page positions advance after processing completes. If a request fails, committed images remain usable and the failed page can be retried. Director records each new image and its source count in the same database transaction. Content hashes and saved source identities deduplicate repeated images, including byte-identical copies from different URLs. Failed sources record the error and a persistent exponential delay between one minute and six hours. An HTTP 429 or 503 `Retry-After` header can extend that delay up to one day. Manual and scheduled refreshes both respect it. Network requests use a 12-second timeout, and response limits are 16 MiB for images and 2 MiB for feed documents. Images, credits, and progress persist in the local data directory.

An online verification on 2026-12-01 UTC started with 24 bundled images. The first refresh imported 11 Commons images. After restarting the catalog, a due-only check found both sources were current. A second manual refresh checked both first pages, advanced both historical positions, and added 11 images, for 46 entries. All 22 imports had a local media file, source link, credit, and license label. The temporary catalog and downloads were removed after verification.

## Refresh with the interface closed

Run the native executable with `--sync` for a single refresh without opening a window or browser. Use your OS scheduler if you want it to repeat. The packaged command uses Director's bundled Python. Use the same data folder shown by **Open my data folder** in the native window. Omit `--data-dir` to use the native default or the scheduler's `DIRECTOR_DATA_DIR` environment value.

| Installation | Program or script | Arguments |
| --- | --- | --- |
| Windows Task Scheduler | `C:\Apps\Director\Director.exe` | `--sync --data-dir "C:\Director workspace"` |
| macOS launchd | `/Applications/Director.app/Contents/MacOS/Director` | `--sync`, `--data-dir`, `/path/to/Director workspace` as separate `ProgramArguments` entries after the executable |
| Linux cron or systemd | `/opt/director/Director/Director` | `--sync --data-dir "/path/to/Director workspace"` |
| Python source installation | Your Python executable with the repository as its working directory | `-m director --sync --data-dir "/path/to/Director workspace"` |

Each command checks enabled sources and respects retry delays. A single process lock coordinates the app's scheduler, manual refresh and the headless command for each data folder. If another refresh owns the lock, the command reports `already_running` and leaves that refresh in progress. The native executable exits `0` for a completed check or a lock skip, `1` for an incomplete refresh or startup failure, and `2` for invalid arguments. It writes the result as JSON when a console stream is available. On Windows Task Scheduler, inspect **Last Run Result** for the exit code. Director's **Sources** view shows the saved per-source status and retry information.

## Maintained film collections

Director checks the [public editions index](https://github.com/TheCrypDough/Director/blob/main/director/collections/index.json) on the same schedule as its other sources. It fetches changed data packs from the Director repository, verifies the archive, manifest and frame checksums, and installs the frames locally. An unchanged manifest requires no image download. Earlier pins and local metadata edits survive a refresh. Maintainers run `python scripts/index_collections.py` after changing public packs. Workspace-only packs and their media are excluded from the public index.

A film’s page and the shot’s original source link identify the print or image used. Descriptive titles combine the recorded shot size with the editor’s subject caption. For an imported image, set **Shot type** when adding the shot or use **Edit shot metadata** afterward. Camera equipment and unreviewed shot types can be left blank.

## Optional JSON feeds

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

Search parameters include `q`, all metadata field names, `tag`, `color`, `page`, `page_size`, `sort`, and `ids`. `ids` is a comma-separated set of shot IDs, useful for favorites; an explicitly empty value matches nothing. Exact metadata filters combine with natural-language search. Search uses visible cinematic metadata, omitting IDs, URLs, timestamps and licensing plumbing. It ignores common stopwords, handles ordinary plurals, and uses a small, explicit set of filmmaking color and location synonyms; it is local lexical matching rather than a paid embedding or vision service. Results rank title/tag matches above broader metadata. Unknown terms remain unmatched. `sort` supports `relevance`, `newest`, `title`, `film`, and `year`.

The current API returns `shots`, `total` (filtered), `library_total`, `page`, `page_size`, `pages`, and `facets`. Each facet contains `{value, count}` options for the whole library. Image URLs are local `/media/<shot-id>` routes. Personal metadata and imported images belong in the runtime data directory, not this public repository. Keep that directory out of Git.
