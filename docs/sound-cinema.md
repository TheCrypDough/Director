# Sound cinema frame collection

This local Director collection contains 302 hand-selected live-action frames from six films released between 1940 and 1968. The emphasis is on legible examples of framing, lighting, blocking, and color. Each shot includes its source timestamp and picture credit. Featured picks for each film lead the catalog.

The picture rights assessment covers the United States. Keep the generated archive in your Director data directory. Check the rules where you access or distribute the frames. The source catalog entries identify the specific editions used and the rights evidence. The collection contains JPEG extracts of the film images. It excludes the soundtracks, subtitles, opening titles, added credits, and bonus material.

| Film | Frames | JPEG dimensions | Source and U.S. rights basis | Film credits |
| --- | ---: | --- | --- | --- |
| His Girl Friday (1940) | 49 | 968 × 720 | [Commons featured WebM](https://commons.wikimedia.org/wiki/File:His_Girl_Friday.webm#Licensing), sourced from Internet Archive. Commons records nonrenewal. | [AFI](https://catalog.afi.com/Film/4331-HIS-GIRLFRIDAY) |
| Detour (1945) | 41 | 1480 × 1080 | [Commons exact upload](https://commons.wikimedia.org/wiki/File:Detour_(1945)_by_Edgar_G._Ulmer.webm#Licensing), 1080p VP9 derivative. Commons records nonrenewal. AFI identifies an underlying 1939 novel with its own rights history. | [AFI](https://catalog.afi.com/Film/24756-) |
| The Stranger (1946) | 47 | 958 × 720 | [Commons exact PBS-sourced upload](https://commons.wikimedia.org/wiki/File:The_Stranger_(1946)_by_Orson_Welles.webm#Licensing), 720p VP9 derivative. Commons records nonrenewal. | [AFI](https://catalog.afi.com/Film/24989-THE-STRANGER) |
| The Hitch-Hiker (1953) | 37 | 1504 × 1080 | [National Screening Room digital viewing copy](https://www.loc.gov/item/2023602025/). The Library of Congress includes this copy in its [Free to Use and Reuse public-domain film selection](https://www.loc.gov/free-to-use/public-domain-films-from-the-national-film-registry/). | [Library of Congress](https://www.loc.gov/item/2023602025/) |
| Charade (1963) | 73 | 1920 × 1038 | [Commons exact widescreen upload](https://commons.wikimedia.org/wiki/File:Charade_(Stanley_Donen,_1963).webm#Licensing), 1080p VP9 derivative. Commons records a defective U.S. copyright notice and includes a [frame of the notice](https://commons.wikimedia.org/wiki/File:Charade_(Stanley_Donen,_1963)_-_defective_copyright_notice.png). The record flags limits in jurisdictions such as Canada, Germany, Mexico and Switzerland. | [AFI](https://catalog.afi.com/Catalog/moviedetails/23175) |
| Night of the Living Dead (1968) | 55 | 1440 × 1080 | [Commons exact monochrome upload](https://commons.wikimedia.org/wiki/File:Night_of_the_Living_Dead_(1968).webm#Licensing), 1080p VP9 derivative. Commons records initial release without a U.S. copyright notice. The Library of Congress distinguishes [later versions and colorization records](https://www.loc.gov/item/91783945/). | [Library of Congress](https://www.loc.gov/item/91783945/) |

*The Stranger* and *The Hitch-Hiker* have their transfer's fixed side borders trimmed. The other four retain the source's frame dimensions. JPEGs use the source rendition's native picture resolution with no upscaling.

## Build a local copy

Use Python 3.11 or newer and FFmpeg on your path. Download the six listed editions to a temporary folder, using the `video_url` and `local_filename` fields in [the source manifest](../scripts/sound-cinema-sources.json). Please allow roughly 9 GB for the films while building. The script checks the imported edition's SHA-256 before using its timestamps. If a host replaces a derivative, check the source designation and timestamps before adopting a substitute.

From the Director source directory, run:

```sh
python scripts/build_sound_cinema.py --media-dir "/path/to/source-videos"
```

The output defaults to `userdata/collections/sound-cinema.zip`. Use `--output` to point at `collections/sound-cinema.zip` inside a different Director data directory. Launch Director to index the pack. You can remove the downloaded source videos after the build. Director reads the installed JPEGs offline.

The [timestamp selections](../scripts/sound-cinema-frames.tsv), source manifest, and builder are versioned with the project. The generated archive stays in local Director data.
