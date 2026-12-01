# Director shot sources

Current version: 2026-12-01 UTC. This is the canonical source, attribution, and refresh reference for the shot library.

## Offline starter library

Director includes **24 real movie frames**: 12 from *Sintel* (2010) and 12 from *Tears of Steel* (2012). The bundled JPEGs are 960 pixels wide and total approximately 1.16 MiB. They are usable without an account or an Internet connection. These are film frames, not generated images or stock-photo stand-ins.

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

Each source refresh processes up to six files in timestamp order, newest first, requesting image thumbnails and extended rights metadata. It accepts only PNG, JPEG, or WebP files with explicit CC BY, CC BY-SA, CC0, or public-domain labels. A file's presence on Commons alone is insufficient. Attribution and file-description links remain attached to every imported image. Rights metadata is supplied by Commons contributors and should be checked at the linked file page before publication or commercial reuse.

The scheduler runs in the application process, checks every 15 seconds, and refreshes each source at its configured interval (six hours initially). It **does not run when the application is closed**. Opening the app catches up sources whose next refresh is due. Use manual refresh for another bounded batch. New community content is subject to upstream availability and is not guaranteed on a particular schedule.

Pagination uses MediaWiki continuation tokens persisted in SQLite. The token advances only after a whole page has been processed; a failed page is replayed safely after restart. At the end of a category, the next pass begins at its newest files, picking up new and newly categorized items. Content hashes and stable source identities prevent duplicates. New community images have unreviewed cinematic metadata, so Director does not invent rich tags or film credits for them.

An offline or failed request leaves all existing images usable. Failed sources record the error and a persistent exponential retry delay starting at one minute, capped at six hours. HTTP 429/503 `Retry-After` seconds extend the delay (up to one day). Manual refresh respects the failure delay. A synchronization lock prevents overlapping refresh jobs. A single request has a 12-second timeout; image downloads are bounded to 16 MiB and feed documents to 2 MiB. Source pages, metadata, and imported thumbnails persist in the selected local data directory.

Fresh verification on 2026-12-01 UTC: a clean temporary catalog started with 24 bundled images. An actual online refresh imported 11 reusable Commons images (five screenshots and six film stills), producing 35 entries and storing continuation tokens for both sources without errors. That verification database and its downloaded images were temporary; the packaged offline library remains the curated 24 images.

## Optional JSON feeds

Add a public HTTPS JSON feed in Sources. Use an authorized source that provides explicit image rights; the supplied attribution and licensing are source assertions. No API key is required. The feed must be accessible without secrets or cookies; credentials in URLs, local/private addresses, non-HTTPS URLs, and pagination to another host are rejected. Redirect destinations receive the same checks.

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

Each page accepts at most 100 shots. Set `next` to a same-host HTTPS URL, or omit it at the final page. A top-level array is also accepted for a single page of at most 100 items. Every remote item requires `image_url`, `source_url`, `license`, and `attribution`. A failed image preserves the page checkpoint; earlier successful items on that page are deduplicated during retry. At the feed's end, the next refresh begins again at the configured root URL, enabling updated feeds to add images.

Sources are configured through `Catalog.configure_sources({"sources": [...]})`; each entry accepts `id`, `name`, `kind` (`json` or `commons`), `url` (JSON feeds), `category` (Commons), `enabled`, and `interval_hours`. Updating an existing source preserves its checkpoint unless its URL changes. Omitted sources remain configured; disable a source explicitly rather than expecting omission to remove it.

## Local imports, search, and storage

Local import accepts a browser-selected PNG, JPEG, or WebP up to 16 MiB, as `image_base64` or `data_url`. It never dereferences an arbitrary filesystem path and never uploads the image. An existing image's content hash returns its existing record. User-provided rights are retained; if omitted, the image is labeled as personal reference with rights retained by its owner. Import only material you are authorized to hold and use.

`Catalog.update_shot(id, payload)` edits local titles, descriptions, camera/lens/movement, lighting, other cinematic fields, tags and colors. It preserves the shot ID and image asset, so saved references remain stable. Seeded and downloaded content keeps immutable provider licensing, attribution, source links and original provenance; attempts to rewrite them are rejected. Personal imports can update their own rights/credit fields, while the original import provenance remains recorded. Local metadata edits survive source refresh and restart.

Search parameters include `q`, all metadata field names, `tag`, `color`, `page`, `page_size`, `sort`, and `ids`. `ids` is a comma-separated set of shot IDs, useful for favorites; an explicitly empty value matches nothing. Exact metadata filters combine with natural-language search. Search uses visible cinematic metadata, omitting IDs, URLs, timestamps and licensing plumbing. It ignores common stopwords, handles ordinary plurals, and uses a small, explicit set of filmmaking color and location synonyms; it is local lexical matching rather than a paid embedding or vision service. Results rank title/tag matches above broader metadata. Unknown terms remain unmatched. `sort` supports `relevance`, `newest`, `title`, `film`, and `year`.

The current API returns `shots`, `total` (filtered), `library_total`, `page`, `page_size`, `pages`, and `facets`. Each facet contains `{value, count}` options for the whole library. Image URLs are local `/media/<shot-id>` routes. Personal metadata and imported images belong in the runtime data directory, not this public repository. Keep that directory out of Git.
