"""Build Director's offline reference collection from verified source editions."""

import argparse
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import quote
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import cv2
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SELECTIONS = Path(__file__).with_name('silent-classics-frames.txt')
COLLECTION = ROOT / 'director' / 'collections' / 'silent-classics.zip'
COMMONS_ITEM = 'https://commons.wikimedia.org/wiki/File:'
COMMONS_MEDIA = 'https://upload.wikimedia.org/wikipedia/commons/'
SETTINGS = {
    'I': ('Interior', ''), 'ID': ('Interior', 'Day'), 'IN': ('Interior', 'Night'),
    'E': ('Exterior', ''), 'ED': ('Exterior', 'Day'), 'EN': ('Exterior', 'Night'),
}


def commons(film, year, director, camera, genre, company, jurisdiction, filename, media,
            digest, edition, featured, credits):
    item = COMMONS_ITEM + quote(filename)
    return {
        'film': film, 'year': year, 'director': director, 'cinematographer': camera,
        'genre': genre, 'company': company, 'jurisdiction': jurisdiction,
        'source_name': 'Wikimedia Commons', 'source_url': item, 'rights_url': item + '#Licensing',
        'video_url': COMMONS_MEDIA + media, 'source_sha256': digest,
        'edition': edition, 'featured': featured, 'credit_source_url': credits,
    }


FILMS = {
    'kid': commons(
        'The Kid', '1921', 'Charlie Chaplin', 'Rollie Totheroh',
        'Comedy-drama', 'Charles Chaplin Productions', 'U.S. (country of origin)',
        'The_Kid_(1921).webm',
        'transcoded/e/ea/The_Kid_%281921%29.webm/The_Kid_%281921%29.webm.1080p.vp9.webm',
        '81a887a73eb6e1a05cfa5b7863846be79f3bb2c0ac0a50790e8454a8f71a12b5',
        'Original 1921 cut from Charles Chaplin Productions, Commons 1080p rendition',
        (3193, 2148, 3060), 'https://catalog.afi.com/Film/10065-THE-KID',
    ),
    'nosferatu': commons(
        'Nosferatu', '1922', 'F. W. Murnau', 'Fritz Arno Wagner',
        'Horror', 'Prana-Film', 'Germany and U.S.',
        'Nosferatu_(1922,_English_titles_1947).webm',
        '0/02/Nosferatu_%281922%2C_English_titles_1947%29.webm',
        '0c2907f816e1b85e8c09565aa9a2f1e97f4b06920e5accde773c9fb85d2cd556',
        'Original 1922 images from the 1947 English-titled edition', (4786, 1882, 3176),
        'https://www.murnau-stiftung.de/movie/674',
    ),
    'safety': commons(
        'Safety Last!', '1923', 'Fred Newmeyer, Sam Taylor', 'Walter Lundin',
        'Comedy', 'Hal Roach Studios', 'U.S. (country of origin)',
        'Safety_Last_(1923).webm', 'd/d0/Safety_Last_%281923%29.webm',
        'dd9e874a9002feedbf92d020b9d5831221d0b480d7acaf883fc18d616d5a2945',
        'Commons 72:42 monochrome transfer', (3820, 514, 3687),
        'https://catalog.afi.com/Film/11841-SAFETY-LAST%21',
    ),
    'sherlock': commons(
        'Sherlock Jr.', '1924', 'Buster Keaton', 'Elgin Lessley, Byron Houck',
        'Comedy', 'Buster Keaton Productions / Metro Pictures Corp.', 'U.S. (country of origin)',
        'Sherlock_Jr._(1924).webm', '9/95/Sherlock_Jr._%281924%29.webm',
        '0ca9ede7c4596bc5633bae663625fc7a8717bafd5eedd125acbca430d8698e3a',
        'Commons 44:06 monochrome transfer with the Metro credit cards', (1168, 2208, 2568),
        'https://catalog.afi.com/Film/12044-SHERLOCK-JR',
    ),
    'general': {
        'film': 'The General', 'year': '1926', 'director': 'Buster Keaton, Clyde Bruckman',
        'cinematographer': 'Dev Jennings, Bert Haines', 'genre': 'Comedy',
        'company': 'Buster Keaton Productions / United Artists', 'jurisdiction': 'U.S. (country of origin)',
        'source_name': 'Internet Archive', 'source_url': 'https://archive.org/details/The_General_Buster_Keaton',
        'rights_url': 'https://archive.org/details/The_General_Buster_Keaton',
        'video_url': 'https://archive.org/download/The_General_Buster_Keaton/The_General.mp4',
        'source_sha256': 'a92854b4d68581cc9a5a8d648abe1b21e4e0938d90cc6a70f6cc18a5bf4417ad',
        'edition': 'Internet Archive 78:43 silent transfer, original imagery in grayscale',
        'featured': (4104, 1580, 3136), 'credit_source_url': 'https://www.loc.gov/item/90716884/',
        'local_name': 'general-silent.mp4',
    },
    'steamboat': commons(
        'Steamboat Bill, Jr.', '1928', 'Charles Reisner', 'Dev Jennings, Bert Haines',
        'Comedy', 'Joseph M. Schenck Productions / United Artists', 'U.S. (country of origin)',
        'Steamboat_Bill_Jr._(1928)_by_Charles_Riesner.webm',
        'transcoded/9/92/Steamboat_Bill_Jr._%281928%29_by_Charles_Riesner.webm/'
        'Steamboat_Bill_Jr._%281928%29_by_Charles_Riesner.webm.1080p.vp9.webm',
        'b72eca656d29f80cccbdb06919af729d63214438982c542e77cbbc7b4cc9ff6c',
        'United Artists credit print, Commons 1080p rendition', (3542.625, 77, 3440),
        'https://busterkeaton.org/the-films/steamboat-bill-jr/',
    ),
}
FILMS['kid']['local_name'] = 'kid-1080.webm'
FILMS['safety']['aspect'] = '1.37:1'
FILMS['steamboat']['aspect'] = '1.32:1'
FILMS['steamboat']['local_name'] = 'steamboat-1080.webm'


def selections():
    film = None
    for line in SELECTIONS.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            film = line[1:-1]
            continue
        second, size, composition, lighting, setting, location, name, note, tags = line.split('|')
        interior_exterior, time_of_day = SETTINGS[setting]
        timestamp = float(second) if '.' in second else int(second)
        yield film, timestamp, {
            'title': f'{size} · {name}', 'shot_size': size, 'composition': composition,
            'lighting': lighting, 'time_of_day': time_of_day,
            'interior_exterior': interior_exterior, 'location': location,
            'description': note, 'colors': ['Black', 'White', 'Gray'],
            'tags': ['Silent film', 'Monochrome', *tags.split(',')],
        }


def open_reel(path, expected_sha256):
    with path.open('rb') as source:
        if file_digest(source, 'sha256').hexdigest() != expected_sha256:
            raise ValueError(f'Unexpected source bytes for {path}')
    reel = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
    if not reel.isOpened():
        raise ValueError(f'Unable to decode {path}')
    return reel


def extract(reel, second):
    reel.set(cv2.CAP_PROP_POS_MSEC, second * 1000)
    ok, frame = reel.read()
    if not ok or abs(reel.get(cv2.CAP_PROP_POS_MSEC) / 1000 - second) > 0.12:
        raise ValueError(f'Cannot seek to {second} seconds')
    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    output = BytesIO()
    image.save(output, format='JPEG', quality=88, optimize=True)
    return output.getvalue()


def clock(second):
    whole = int(second)
    millis = round((second - whole) * 1000)
    stamp = f'{whole // 3600:02d}:{whole // 60 % 60:02d}:{whole % 60:02d}'
    return stamp + (f'.{millis:03d}' if millis else '')


def record(film, second, editorial, data, filename, aspect):
    stamp = clock(second)
    origin = f'{film["video_url"]}#t={second}'
    shot = {**editorial, **{key: film[key] for key in (
        'film', 'year', 'director', 'cinematographer', 'genre', 'source_name', 'source_url', 'credit_source_url',
    )}}
    shot.update(
        source_edition=film['edition'], image_url=origin, origin=origin,
        source_seconds=second, source_timecode=stamp, aspect_ratio=aspect,
        license=f'Public domain · {film["jurisdiction"]} · original film image',
        license_url=film['rights_url'],
        attribution=f'{film["film"]} ({film["year"]}), {film["company"]}. '
                    f'{film["edition"]} via {film["source_name"]}, {stamp}. '
                    'Frame extracted and JPEG encoded by Director.',
        metadata_origin='Film credits from the credited edition or film archives. Director editorial framing and visual tags.',
        seed_file=filename, sha256=sha256(data).hexdigest(),
    )
    if second in film['featured']:
        shot['featured_rank'] = 1 + film['featured'].index(second)
    return shot


def build(source_directory, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix('.tmp')
    reels = {}
    records = []
    digests = set()
    try:
        with ZipFile(partial, 'w', compression=ZIP_STORED) as archive:
            for key, second, editorial in selections():
                film = FILMS[key]
                if key not in reels:
                    source = source_directory / film.get('local_name', f'{key}.webm')
                    reels[key] = open_reel(source, film['source_sha256'])
                data = extract(reels[key], second)
                suffix = f'{second:08.3f}'.replace('.', '-') if isinstance(second, float) else f'{second:04d}'
                filename = f'{key}-{suffix}.jpg'
                shot = record(film, second, editorial, data, filename, film.get('aspect', '4:3'))
                if shot['sha256'] in digests:
                    raise ValueError(f'Duplicate frame at {filename}')
                digests.add(shot['sha256'])
                records.append(shot)
                archive.writestr(ZipInfo(filename), data)
            archive.writestr(ZipInfo('shots.json'), json.dumps(records, ensure_ascii=False, indent=2) + '\n')
        partial.replace(destination)
    finally:
        for reel in reels.values():
            reel.release()
        partial.unlink(missing_ok=True)
    print(f'{len(records)} reviewed frames in {destination}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_directory', type=Path, nargs='?')
    parser.add_argument('--output', type=Path, default=COLLECTION)
    parser.add_argument('--sources', action='store_true', help='List exact downloadable source files')
    args = parser.parse_args()
    if args.sources:
        for key, film in FILMS.items():
            print(f'{film.get("local_name", f"{key}.webm")}  {film["video_url"]}')
        return
    if args.source_directory is None:
        parser.error('Provide the directory holding the source files or pass --sources.')
    build(args.source_directory, args.output)


if __name__ == '__main__':
    main()
