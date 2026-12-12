"""Validate the public Director reference feed and every image it links."""

from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit

from PIL import Image


ROOT = Path(__file__).resolve().parents[1] / "reference-feed"
PUBLIC = "https://raw.githubusercontent.com/TheCrypDough/Director/main/reference-feed/"
MAX_IMAGE = 16 * 1024 * 1024
REQUIRED_TEXT = ("title", "film", "year", "shot_size", "license", "attribution", "source_name")
HTTPS_EVIDENCE = ("source_url", "license_url")
COMMUNITY_TAG = "Community reference feed"


def local_path(reference, *, directory="", extension=""):
    path = PurePosixPath(reference)
    if (path.is_absolute() or ".." in path.parts or str(path) != reference
            or not reference.endswith(extension) or (directory and not reference.startswith(directory + "/"))
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]*(/[a-z0-9][a-z0-9-]*)*\.[a-z0-9]+", reference)):
        raise ValueError(f"Invalid feed path: {reference}")
    result = ROOT.joinpath(*path.parts)
    if not result.resolve().is_relative_to(ROOT.resolve()) or not result.is_file():
        raise ValueError(f"Missing feed file: {reference}")
    return result


def public_https(value):
    parts = urlsplit(value)
    return bool(parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                and not parts.fragment and parts.port in (None, 443))


def validate_shot(shot, origins, media, digests):
    if not isinstance(shot, dict) or any(not isinstance(shot.get(key), str) or not shot[key].strip()
                                         for key in REQUIRED_TEXT + HTTPS_EVIDENCE):
        raise ValueError("Each reference needs framing, title, film, date, credits and evidence.")
    if not re.fullmatch(r"(19|20)[0-9]{2}", shot["year"]) or any(not public_https(shot[key]) for key in HTTPS_EVIDENCE):
        raise ValueError(f"Invalid year or provenance on {shot['title']}")
    if not isinstance(shot.get("tags"), list) or COMMUNITY_TAG not in shot["tags"]:
        raise ValueError(f"Missing collection tag on {shot['title']}")
    if not isinstance(shot.get("shot_type"), list) or shot["shot_size"] not in shot["shot_type"]:
        raise ValueError(f"Missing matching shot type on {shot['title']}")
    if "source_timecode" in shot or "source_timecode_fps" in shot:
        rate = shot.get("source_timecode_fps")
        position = re.fullmatch(r"[0-9]{2}:[0-5][0-9]:[0-5][0-9](?::([0-9]{2}))?", str(shot.get("source_timecode")))
        if not position or (position[1] is None and rate is not None) or (
                position[1] is not None and (type(rate) is not int or not int(position[1]) < rate <= 100)):
            raise ValueError(f"Invalid source timecode on {shot['title']}")
    origin = shot.get("origin", "")
    if not isinstance(origin, str) or not re.fullmatch(r"community:[a-z0-9-]+:[a-z0-9-]+", origin) or origin in origins:
        raise ValueError(f"Invalid or repeated origin: {origin}")
    origins.add(origin)
    url = shot.get("image_url", "")
    if not isinstance(url, str) or not url.startswith(PUBLIC):
        raise ValueError(f"Image URL must use the public reference feed: {url}")
    path = local_path(url.removeprefix(PUBLIC), directory="media")
    if path in media or path.stat().st_size > MAX_IMAGE:
        raise ValueError(f"Repeated or oversized image: {path.name}")
    with Image.open(path) as image:
        if path.suffix.lower() != ".jpg" or image.format != "JPEG":
            raise ValueError(f"Feed images must be JPEGs: {path.name}")
        image.load()
    with path.open("rb") as image:
        digest = file_digest(image, "sha256").hexdigest()
    if shot.get("sha256") != digest:
        raise ValueError(f"Image checksum differs for {path.name}")
    if digest in digests:
        raise ValueError(f"Image bytes repeat an existing still: {path.name}")
    digests.add(digest)
    media.add(path)


def main():
    page = "index.json"
    seen, origins, media, digests = set(), set(), set(), set()
    while page is not None:
        if not isinstance(page, str) or page in seen:
            raise ValueError(f"Invalid feed continuation: {page}")
        seen.add(page)
        document = json.loads(local_path(page, extension=".json").read_text(encoding="utf-8"))
        if not isinstance(document, dict) or not isinstance(document.get("shots"), list) or not 1 <= len(document["shots"]) <= 100:
            raise ValueError(f"Expected 1–100 shots in {page}")
        for shot in document["shots"]:
            validate_shot(shot, origins, media, digests)
        following = document.get("next")
        if following is not None and (not isinstance(following, str) or "/" in following):
            raise ValueError(f"Feed continuations must be adjacent JSON pages: {following}")
        page = following
    if media != {path for path in (ROOT / "media").rglob("*") if path.is_file()}:
        raise ValueError("The media folder has files outside the feed.")
    print(f"Verified {len(media)} reference frames across {len(seen)} pages.")


if __name__ == "__main__":
    main()
