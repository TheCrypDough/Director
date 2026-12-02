# A Star Is Born (1937) frame collection

Director's local collection of 115 frames from the 1937 William A. Wellman film uses an archived 1440 × 1080 scan made from an original 35 mm nitrate Technicolor print held by the George Eastman Museum. Its source is the [archived Commons media revision of 8 August 2024](https://commons.wikimedia.org/wiki/File:A_Star_Is_Born_(1937).webm#filehistory). The selections retain the color of that specific transfer. The museum's [notes on period print colors](https://www.eastman.org/event/film-screenings-special-events/program-2-nitrate-shorts) distinguish the film's subdued palette and the differences between surviving prints.

Commons records nonrenewal for the 1937 Selznick production and flags potential copyright outside the U.S. This pack covers only U.S. picture frames from this edition and stays in the local Director data directory. Credits and dates follow the [AFI Catalog](https://catalog.afi.com/Catalog/MovieDetails/5000). The archive contains JPEG extracts and exact timestamps.

## Build a local copy

Use Python 3.11 or newer and FFmpeg on your path. Set aside about 5.3 GB while building. Download the archived media from the `video_url` in [the source manifest](../scripts/a-star-is-born-sources.json) and save it as `star-born.webm` in a temporary folder. The builder checks the edition's SHA-256 before seeking to the [selected timestamps](../scripts/a-star-is-born-frames.tsv).

```sh
python scripts/build_sound_cinema.py --collection a-star-is-born --media-dir "/path/to/source-video"
```

The default output is `userdata/collections/a-star-is-born.zip`. Use `--output` to place the archive in a different Director data folder's `collections` directory. The source video can be removed after the build.
