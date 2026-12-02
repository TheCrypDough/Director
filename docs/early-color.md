# Early color film collection

Selected frames from three American films that used two-color Technicolor in the 1920s. The shots retain the color of the listed transfers. Each frame includes the edition, timestamp, and film credits. The original film imagery was published in the United States and has entered the U.S. public domain. Local copyright terms may differ elsewhere.

| Film | JPEG dimensions | Edition and picture rights | Film credits |
| --- | --- | --- | --- |
| The Toll of the Sea (1922) | 640 × 480 | [Commons transfer and rights](https://commons.wikimedia.org/wiki/File:The_Toll_of_the_Sea_(1922).webm#Licensing), native 480p VP9 derivative. The National Film Preservation Foundation identifies its source as a transfer of the [35 mm two-color print preserved by UCLA Film & Television Archive](https://www.filmpreservation.org/preserved-films/screening-room/the-toll-of-the-sea-1922). The [1922 copyright registration](https://www.loc.gov/item/s1229l18473/) confirms the date and U.S. origin. All selections precede the modern ending and its 1985 sunset inserts. | [NFPF](https://www.filmpreservation.org/preserved-films/screening-room/the-toll-of-the-sea-1922), [AFI](https://catalog.afi.com/Catalog/moviedetails/12755) |
| The Ten Commandments (1923) | 1440 × 1080 | [Commons two-minute sequence and rights](https://commons.wikimedia.org/wiki/File:The_Ten_Commandments_(1923,_technicolor_scene).webm#Licensing), excerpt from its complete 1923 file. The selected 1923 Exodus images show two-color Technicolor and wides of the procession. [MoMA identifies the original film among its early-color screenings](https://press.moma.org/wp-content/uploads/2023/05/MoMA_EyeCandy_Screening_Schedule-1.pdf). | [AFI](https://catalog.afi.com/Film/12569-THE-TEN-COMMANDMENTS) |
| The Phantom of the Opera (1925) | 1440 × 1080 | [Commons ballet and masquerade fragment with rights](https://commons.wikimedia.org/wiki/File:The_Phantom_of_the_Opera_(1925)_Color_Ballet.webm#Licensing), digitized from [Eye Filmmuseum's archival fragment FLM7638](https://www.youtube.com/watch?v=M8HoMzh5jhY). The film was originally published by Universal in the United States. The selected scenes use the surviving Technicolor material, including the Phantom's red costume. | [Eye Filmmuseum](https://www.youtube.com/watch?v=M8HoMzh5jhY), [AFI](https://catalog.afi.com/Catalog/MovieDetails/11345) |

The selects cover original picture imagery. The collection excludes new intertitles and soundtracks. The native 480p presentation of *The Toll of the Sea* retains its transfer borders, grain, and color. The two archival fragments are excerpts and their timestamps start at the beginning of each fragment.

## Build a local copy

Use Python 3.11 or newer and FFmpeg on your path. Download the three exact source editions into a temporary directory using the `video_url` and `local_filename` values in [the source manifest](../scripts/early-color-sources.json). Allow about 550 MB for the videos while building. Director's builder verifies each source SHA-256 before seeking to the [curated timestamps](../scripts/early-color-frames.tsv).

From the Director source directory, run the builder.

```sh
python scripts/build_sound_cinema.py --collection early-color --media-dir "/path/to/source-videos"
```

The builder writes `director/collections/early-color.zip` by default. To install the archive into an existing Director data folder, point `--output` to `collections/early-color.zip` within that folder. The videos can be removed after producing the archive.
