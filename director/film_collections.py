"""Install curated frame packs into the existing library, preserving project shot IDs."""
from collections import defaultdict
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import zipfile

BUNDLED = Path(__file__).with_name("collections")
MAX_MANIFEST = 24 * 1024 * 1024
MAX_MEMBER = 16 * 1024 * 1024
CATALOG_URL = "https://raw.githubusercontent.com/TheCrypDough/Director/main/director/collections/"
SOURCE_ID = "director-film-editions"


def _install(catalog, path, namespace, *, source=None, expected_manifest=None):
    key = namespace + "/" + path.name
    marker = ("published/" + path.name) if source else key
    with zipfile.ZipFile(path) as pack:
        manifest = pack.getinfo("shots.json")
        members = pack.infolist()
        if (manifest.file_size > MAX_MANIFEST or len(members) > 20010 or
                sum(item.file_size for item in members) > 1024 ** 3):
            raise ValueError("Frame collection exceeds its size limit")
        raw = pack.read(manifest)
        signature = hashlib.sha256(raw).hexdigest()
        with catalog._lock, catalog._db() as db, ExitStack() as rollback:
            db.execute("BEGIN IMMEDIATE")
            if expected_manifest is not None and expected_manifest != signature:
                raise ValueError("Published manifest checksum mismatch")
            current = catalog._source_current(db, source) if source else None
            version = db.execute("SELECT digest FROM film_packs WHERE name=?", (marker,)).fetchone()
            if version and version[0] == signature:
                return 0
            imported = 0
            entries = json.loads(raw)
            if not isinstance(entries, list) or not 0 < len(entries) <= 20000:
                raise ValueError("Invalid frame collection manifest")
            if len({entry.filename for entry in pack.infolist()}) != len(pack.infolist()):
                raise ValueError("Duplicate archive member")
            for index, shot in enumerate(entries):
                if not isinstance(shot, dict) or not all(isinstance(shot.get(k), str) and shot[k].strip() for k in
                        ("film", "title", "shot_size", "origin", "attribution", "source_url", "license", "seed_file", "sha256")):
                    raise ValueError(f"Frame {index + 1} is missing type, identity or credit")
                filename = shot["seed_file"]
                if not re.fullmatch(r"[\w. -]+\.(?:jpg|jpeg|webp|png)", filename, re.IGNORECASE):
                    raise ValueError("Invalid frame filename")
                member = pack.getinfo(filename)
                if not 0 < member.file_size <= MAX_MEMBER:
                    raise ValueError("Invalid frame size")
                image = pack.read(member)
                if hashlib.sha256(image).hexdigest() != shot["sha256"]:
                    raise ValueError("Frame checksum mismatch: " + filename)
                _, created = catalog._store(shot, image, collection=key, db=db, rollback=rollback)
                imported += int(created)
            db.execute("INSERT OR REPLACE INTO film_packs VALUES (?,?)", (marker, signature))
            if current:
                current["imported"] = current.get("imported", 0) + imported
                catalog._write_source(db, current)
            db.commit()
            rollback.pop_all()
            return imported


def refresh_editions(catalog, source, stats):
    """Fetch only changed, SHA-pinned data archives from Director's own catalog."""
    index = catalog._json(CATALOG_URL + "index.json")
    if not isinstance(index, dict) or index.get("version") != 1 or not isinstance(index.get("collections"), list) or len(index["collections"]) > 100:
        raise ValueError("Unsupported Director film collection index")
    stats["pages"] += 1
    for entry in index["collections"]:
        if not isinstance(entry, dict):
            raise ValueError("Invalid Director collection entry")
        filename = entry.get("file", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}\.zip", filename):
            raise ValueError("Invalid collection filename")
        for field in ("sha256", "manifest_sha256"):
            if not isinstance(entry.get(field), str) or not re.fullmatch("[0-9a-f]{64}", entry[field]):
                raise ValueError("Collection index is missing a checksum")
        with catalog._db() as db:
            catalog._source_current(db, source)
            installed = db.execute("SELECT digest FROM film_packs WHERE name IN (?,?)",
                                   ("bundled/" + filename, "published/" + filename)).fetchall()
        if (entry["manifest_sha256"],) in installed:
            continue
        body, _ = catalog._fetch(CATALOG_URL + filename, 96 * 1024 * 1024, feed_page=True)
        if hashlib.sha256(body).hexdigest() != entry["sha256"]:
            raise ValueError("Downloaded film collection checksum mismatch")
        with TemporaryDirectory(prefix="director-film-update-") as directory:
            pack = Path(directory) / filename
            pack.write_bytes(body)
            stats["imported"] += _install(catalog, pack, "bundled", source=source, expected_manifest=entry["manifest_sha256"])


def install_collections(catalog):
    errors = []
    for folder, namespace in ((BUNDLED, "bundled"), (catalog.data_dir / "collections", "workspace")):
        for path in sorted(folder.glob("*.zip")):
            try:
                _install(catalog, path, namespace)
            except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as error:
                if namespace == "bundled":
                    raise ValueError(f"Cannot load bundled collection {path.name}: {error}") from error
                errors.append(f"{path.name}: {error}")
    return errors


def featured(shots):
    """Interleave editorial picks by title before general imports and feed arrivals."""
    films = defaultdict(list)
    other = []
    for shot in shots:
        if shot.get("collection"):
            films[shot["film"]].append(shot)
        else:
            other.append(shot)
    for frames in films.values():
        frames.sort(key=lambda shot: (shot.get("featured_rank", 100000), shot["id"]))
    ordered = sorted(films.values(), key=lambda frames: (frames[0].get("featured_rank", 100000), frames[0]["film"].casefold()))
    # Distribute the curated color and monochrome films across the contact sheet.
    palettes = defaultdict(list)
    neutral = {"black", "white", "gray", "grey", "black and white"}
    for frames in ordered:
        colors = {c.casefold() for c in frames[0].get("colors", [])}
        palettes[bool(colors - neutral)].append(frames)
    stripes = [(i / len(group), frames[0].get("featured_rank", 100000), frames[0]["film"].casefold(), frames)
               for group in palettes.values() for i, frames in enumerate(group)]
    groups = [entry[-1] for entry in sorted(stripes)]
    return [frames[index] for index in range(max(map(len, groups), default=0)) for frames in groups if index < len(frames)] + other
