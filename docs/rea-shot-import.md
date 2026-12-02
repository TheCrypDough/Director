# REA-observed film stills

Version 1 · December 2, 2026

Director's six-frame National Film Registry collection uses original JPEGs supplied with six Library of Congress moving-image records. The Library lists all six films in its U.S. public-domain reuse selection. The images retain the archive's original framing, including any black borders. [Library of Congress rights selection](https://www.loc.gov/free-to-use/public-domain-films-from-the-national-film-registry/)

| Film | Reviewed shot title |
| --- | --- |
| *The Great Train Robbery* (1903) | Medium close-up · The outlaw aims at the audience |
| *The Hitch-Hiker* (1953) | Medium close-up · The passenger in the back seat |
| *The House I Live In* (1945) | Medium close-up · Sinatra addresses the group |
| *St. Louis Blues* (1929) | Wide shot · An outstretched hand across the room |
| *Under Western Stars* (1938) | Medium close-up · Roy Rogers at the microphone |
| *May Irwin Kiss* (1896) | Medium close-up · Irwin and Rice lean together |

REA is an observation tool. For each of these shots, a fresh Chromium tab loaded the archive's full-resolution JPEG directly from its public server. REA 7.0.0 recorded the approved image element and its source URL. The browser's response bytes matched the saved image SHA-256. Director supplied the framing and scene captions after visual review. The Library supplies film credits and the actual frames. It does not give these JPEGs an exact movie timecode. [Official REA project](https://github.com/morluto/rea) · [Image URLs, SHA-256 digests, credits and six REA evidence records](evidence/rea-film-images.json)

The owner workspace loads these six from `userdata/collections/rea-observed.zip`. This is a workspace collection for U.S. use. A personal ShotDeck or REA export has to supply its own media files and permission for the intended use. The earlier ShotDeck help-page observations captured its published text. The [earlier verification record](tool-verification.md) describes those inputs.

## Import a collection in the desktop app

1. Open the Director desktop launcher and choose **Import film collection…**.
2. Select a local Director collection ZIP containing `shots.json` and the referenced frame images. This includes ZIPs made by the importer below. The picker accepts ZIPs up to 1 GiB.
3. The launcher reports how many new frames it added. Refresh **Shot library** in your browser to see their typed titles and credits.

Director stores the collection inside the active workspace. Identical images keep their existing shot IDs and edits. The original ZIP stays where you selected it. You can use this picker offline.

## Rebuild the Registry collection

The capture script uses an isolated browser session and the six exact JPEG URLs listed in the reviewed evidence. It checks each file against the recorded SHA-256, writes the unedited original bytes and captures fresh REA evidence for that same image. It stops if the publisher changes an image. New runs have their own observation times and evidence IDs.

Use a Node version supported by `rea-agents@7.0.0` (the verified version was Node 24.22.1), Chrome or Chromium, and Python 3.11 or later. From the Director source checkout, the commands below use a temporary npm installation and a new output directory. Substitute the executable path for your installation. [REA package](https://www.npmjs.com/package/rea-agents)

```sh
npm install --prefix ./work/rea-tools --ignore-scripts --no-audit --no-fund rea-agents@7.0.0
node scripts/observe_registry_stills.cjs ./work/rea-tools/node_modules/rea-agents "/path/to/chrome" ./work/registry-run
python scripts/import_rea_shots.py ./work/registry-run/manifest.json ./userdata/collections/my-registry-run.zip
```

Restart Director and search for one of the film names. A packaged desktop installation uses its active data directory in place of `./userdata`. Catalog records deduplicate by origin and image digest. The capture directory contains the six JPEGs and the complete observation bundles for independent review.

## Import an existing authorized bundle

Place the manifest beside the local image files. For an REA import, add the original `inspect-web-page` JSON saved with `--evidence_output`. Use `"format": "rea"` and supply each shot's `evidence_file` and `observed_url`. The importer checks for that exact approved `IMG src` in the evidence. For a user-supplied local export, use `"format": "local-export"`. Use the film and source credit from the export, enter its applicable license or permission, and supply a framing label after inspecting the image.

```json
{
  "format": "local-export",
  "shots": [
    {
      "file": "frame.jpg",
      "sha256": "<64 lowercase SHA-256 digits for frame.jpg>",
      "film": "<film title>",
      "title": "<brief scene caption>",
      "shot_size": "Wide shot",
      "source_name": "<archive or provider>",
      "source_url": "https://example.org/film",
      "license": "<permission covering this use>",
      "attribution": "<required credit>"
    }
  ]
}
```

The importer reads local PNG, JPEG and WebP files and makes a flat collection ZIP. It verifies signatures and digests, prefixes the reviewed shot type, and keeps source and rights metadata. Optional fields include `year`, `director`, `composition`, `description`, `license_url` and `origin` (a public source link for the exact frame). On a desktop install, choose the `collections` subdirectory of the workspace you intend to update.

```sh
python scripts/import_rea_shots.py /path/to/bundle/manifest.json /path/to/director-data/collections/my-private-frames.zip
```

Keep that ZIP in the private workspace for material licensed for personal reference. The links in the manifest serve as attribution. The import step works offline.

## Verified in the running shot library

At 13:46 UTC on December 2, Director 0.2.0 served 802 shots. The first page displayed 24 cards across 21 films, starting with Esther at the makeup table in *A Star Is Born* (1937). REA found all 24 corresponding image elements. A separate Chromium check decoded each image, measured the rendered dimensions, matched the bytes to the catalog ID, and confirmed that each visible title began with its shot type. Five first-page images matched the archive JPEGs above. The other nineteen were selected from the films. [First-page titles, image hashes, dimensions and REA evidence ID](evidence/rea-library-first-page.json)
