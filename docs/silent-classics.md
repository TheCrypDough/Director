# Silent Classics

Silent Classics is an offline reference collection of 234 selected live-action frames from six silent films. The ZIP contains the local JPEGs and `shots.json`, with a source edition, exact video offset, attribution, verified rights territory and SHA-256 digest for every image. Three featured frames per film introduce the collection.

| Film | Exact edition used | Rights territory verified for original visual material | Credits |
| --- | --- | --- | --- |
| The Kid (1921) | Charles Chaplin Productions' original 1921 cut, Commons 1080p rendition. [Source and rights notice](https://commons.wikimedia.org/wiki/File:The_Kid_(1921).webm) | U.S. (country of origin) | [AFI](https://catalog.afi.com/Film/10065-THE-KID) |
| Nosferatu (1922) | Original photography from the 1947 silent English-titled reissue. [Source and rights notice](https://commons.wikimedia.org/wiki/File:Nosferatu_(1922,_English_titles_1947).webm) | Germany and U.S. | [Friedrich Wilhelm Murnau Foundation](https://www.murnau-stiftung.de/movie/674) |
| Safety Last! (1923) | 72:42 monochrome Commons transfer. [Source and rights notice](https://commons.wikimedia.org/wiki/File:Safety_Last_(1923).webm) | U.S. (country of origin) | [AFI](https://catalog.afi.com/Film/11841-SAFETY-LAST%21) |
| Sherlock Jr. (1924) | 44:06 monochrome Commons transfer with the Metro credit cards. [Source and rights notice](https://commons.wikimedia.org/wiki/File:Sherlock_Jr._(1924).webm) | U.S. (country of origin) | [AFI](https://catalog.afi.com/Film/12044-SHERLOCK-JR) |
| The General (1926) | 78:43 silent transfer linked by MIT OpenCourseWare. [Source and rights notice](https://archive.org/details/The_General_Buster_Keaton), [MIT public-domain films](https://ocw.mit.edu/courses/21l-011-the-film-experience-fall-2013/pages/films-readings/public-domain-films/#the-general) | U.S. (country of origin) | [Library of Congress](https://www.loc.gov/item/90716884/) |
| Steamboat Bill, Jr. (1928) | United Artists credit print, Commons 1080p rendition. [Source and rights notice](https://commons.wikimedia.org/wiki/File:Steamboat_Bill_Jr._(1928)_by_Charles_Riesner.webm) | U.S. (country of origin) | Opening credit cards and [International Buster Keaton Society](https://busterkeaton.org/the-films/steamboat-bill-jr/) |

Rights and edition evidence checked December 2, 2026. Each extract is an individual original image in grayscale. The pack excludes audio, title cards, contemporary retinting and other edition-specific additions. The General's source transfer has tints that are discarded during frame extraction. The Library of Congress catalog documents the scores, titles and tints introduced in later releases. The 1947 reissue of Nosferatu supplies only original photographed scenes. Other jurisdictions follow their own copyright terms. [Library of Congress edition notes](https://www.loc.gov/item/90716884/), [U.S. Copyright Office on underlying material in derivative works, §103](https://www.copyright.gov/title17/92chap1.html#103), [German copyright term, §65](https://www.gesetze-im-internet.de/urhg/__65.html)

The Cabinet of Dr. Caligari was left out while the effect of Giuseppe Becce's commissioned post-premiere accompaniment on the German copyright term remains unresolved. [Deutsche Kinemathek](https://www.deutsche-kinemathek.de/en/visit/exhibitions/be-caligari-virtual-cabinet), [Freiburg University of Music](https://www.mh-freiburg.de/fileadmin/Nachrichten/2014/140506_Man_sieht_anders_wenn_man_hoert_von_Nina_Goslar.pdf)

## Rebuild the pack

The maintained selections and visual notes live in `scripts/silent-classics-frames.txt`. Each chosen timestamp was reviewed in a film contact sheet. Extra samples around short stunts and reveals locate the specific action within the shot. Aspects approximate the transferred image bounds. The builder preserves the source frame width up to 1600 pixels and encodes grayscale quality-88 JPEGs.

Install Python 3.12 or later with `opencv-python-headless` and `Pillow` in an isolated environment. Run the first command to list the downloadable source files and expected local names. Save those exact files in a temporary directory and point the second command at that directory. The builder validates the source digests before writing each film's stills. It replaces the collection ZIP only after all captures and metadata have been written successfully.

```shell
python scripts/build_silent_classics.py --sources
python scripts/build_silent_classics.py <source-directory>
```

Frame identity is pinned by the source SHA-256 and review timestamp. Video decoder and JPEG library versions can alter the encoded image bytes on a rebuild. The release candidate used OpenCV headless 5.1.0.95 and Pillow 13.0.0.
