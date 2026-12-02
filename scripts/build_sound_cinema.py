"""Build a Director film collection from the listed exact editions."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
COLLECTIONS = {
    "sound-cinema": ("sound", ROOT / "userdata" / "collections"),
    "early-color": ("early-color", ROOT / "director" / "collections"),
    "a-star-is-born": ("a-star-is-born", ROOT / "userdata" / "collections"),
}


def curated_frames(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        film, time, shot_type, subject, composition, lighting, time_of_day, setting, location, tags = fields[:10]
        notes, colors = (fields[10:] + ["", ""])[:2]
        yield film, int(time), shot_type, subject, composition, lighting, time_of_day, setting, location, tags, notes, colors


def extract_frame(source, timestamp, media_dir):
    video = media_dir / source["local_filename"]
    args = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(timestamp), "-threads", "2", "-i", str(video),
            "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn"]
    if source.get("crop"):
        args.extend(["-vf", f'crop={source["crop"]},setsar=1'])
    args.extend(["-c:v", "mjpeg", "-threads", "1", "-q:v", "2", "-f", "image2pipe", "pipe:1"])
    result = subprocess.run(args, capture_output=True)
    if result.returncode or not result.stdout.startswith(b"\xff\xd8\xff"):
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Could not extract {video.name} at {timestamp}s. {error}")
    return result.stdout


def build(args):
    prefix, output_directory = COLLECTIONS[args.collection]
    source_path = SCRIPTS / f"{args.collection}-sources.json"
    frames_path = SCRIPTS / f"{args.collection}-frames.tsv"
    rights_path = ROOT / "docs" / f"{args.collection}.md"
    output = args.output or output_directory / f"{args.collection}.zip"
    sources = json.loads(source_path.read_text(encoding="utf-8"))
    for source in sources.values():
        video = args.media_dir / source["local_filename"]
        if not video.is_file():
            raise ValueError(f'Missing {video.name}. Download {source["video_url"]}')
        with video.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != source["source_sha256"]:
                raise ValueError(f"{video.name} differs from the edition used for the frame selections")

    counters = dict.fromkeys(sources, 0)
    used_origins = set()
    manifest = []
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{args.collection}-", dir=output.parent) as temp:
        temp_zip = Path(temp) / output.name

        def make_frame(frame):
            key, timestamp = frame[:2]
            source = sources[key]
            image = extract_frame(source, timestamp, args.media_dir)
            return frame, source, image

        with ZipFile(temp_zip, "w", compression=ZIP_STORED) as pack, ThreadPoolExecutor(max_workers=args.workers) as workers:
            for frame, source, image in workers.map(make_frame, curated_frames(frames_path)):
                key, timestamp, shot_type, subject, composition, lighting, time, setting, location, tags, notes, colors = frame
                counters[key] += 1
                filename = f"{prefix}-{key}-{timestamp:05d}.jpg"
                origin = f'{source["video_url"]}#t={timestamp}'
                if origin in used_origins:
                    raise ValueError(f"Duplicate source timestamp {origin}")
                used_origins.add(origin)
                stamp = f"{timestamp // 3600:02d}:{timestamp % 3600 // 60:02d}:{timestamp % 60:02d}"
                shot = {
                    "title": f"{shot_type} · {subject}", "film": source["film"], "year": source["year"],
                    "director": source["director"], "cinematographer": source["cinematographer"], "genre": source["genre"],
                    "shot_size": shot_type, "composition": composition, "lighting": lighting, "time_of_day": time,
                    "interior_exterior": setting, "location": location, "description": notes, "aspect_ratio": source["aspect_ratio"],
                    "colors": colors.split(",") if colors else ([] if source["color"] else ["Black", "White", "Gray"]),
                    "tags": [*tags.split(","), "Live action", source["genre"], "Color" if source["color"] else "Black and white",
                             *source.get("tags", [])],
                    "source_name": source["source_name"], "source_url": source["source_url"], "origin": origin, "image_url": origin,
                    "license": source.get("license", "Public domain (United States)"), "license_url": source["rights_url"],
                    "attribution": f'{source["film"]} ({source["year"]}), directed by {source["director"]}, cinematography by '
                                   f'{source["cinematographer"]}. {source["source_name"]}, {source["edition"]}, at {stamp}. '
                                   f'JPEG frame extraction by Director. {source["rights_basis"]} {source["territorial_note"]}',
                    "metadata_origin": "Original film screen credits or source catalog for credits. Framing, lighting, color and location are Director visual annotations.",
                    "source_edition_sha256": source["source_sha256"], "source_timestamp_seconds": timestamp,
                    "rights_scope": source.get("rights_scope", "United States"), "rights_basis": source["rights_basis"],
                    "rights_note": source["territorial_note"], "featured_rank": counters[key],
                    "seed_file": filename, "sha256": sha256(image).hexdigest(),
                }
                manifest.append(shot)
                pack.writestr(ZipInfo(filename), image)
            pack.writestr(ZipInfo("shots.json"), json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
            pack.writestr(ZipInfo("sources.json"), source_path.read_bytes())
            rights_intro = rights_path.read_text(encoding="utf-8").partition("## Build a local copy")[0]
            pack.writestr(ZipInfo("RIGHTS.md"), rights_intro)

        temp_zip.replace(output)
    for key, count in counters.items():
        print(f'{sources[key]["film"]}: {count} frames')
    print(f"{len(manifest)} frames written to {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media-dir", type=Path, required=True, help="Directory containing the exact source editions")
    parser.add_argument("--collection", default="sound-cinema", choices=COLLECTIONS, help="Collection to build")
    parser.add_argument("--output", type=Path, help="Override the selected collection's default archive path")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 9))
    build(parser.parse_args())


if __name__ == "__main__":
    main()
