"""Read an owner's ShotDeck exports into the local reference library."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
import errno
import hashlib
import json
import lzma
import os
import re
import stat
import tempfile
import time
import zipfile
import zlib

from . import browse_index, inbox_options
from .camera_fields import CAMERA_FIELDS, normalize_camera_field
from .framing import PHOTOSHOP_APP13, XMP_APP1, label, resolve_labels

ZIP_READ_ERRORS = (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error, lzma.LZMAError)
try:
    from compression.zstd import ZstdError
except ImportError:
    pass
else:
    ZIP_READ_ERRORS += (ZstdError,)

MAX_ARCHIVE = 256 * 1024 * 1024
MAX_ENTRIES = 10000
REFERENCE_RIGHTS = "Private visual reference only. Rights remain with the respective copyright holders."
RIGHTS_FIELDS = ("source_name", "source_url", "license", "license_url", "attribution", "metadata_origin")
SOURCE_HOME = "https://shotdeck.com/"
SOURCE_SHOT = re.compile(r"https://shotdeck\.com/shots\?shotId=([A-Za-z0-9]{8,32})")
INBOX_NAME = "shotdeck-inbox"
INBOX_BATCH = 2
MANUAL_INBOX_BATCH = 32
MANUAL_INBOX_SECONDS = 30
INBOX_MAX_ENTRIES = 4096
SIDECAR_SUFFIX = ".metadata.json"
JPEG_SUFFIXES = (".jpg", ".jpeg")
DECK_IMAGE_SUFFIXES = (*JPEG_SUFFIXES, ".png")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_SIDECAR = 4 * 1024 * 1024
SHA256 = re.compile(r"[0-9a-fA-F]{64}")
REFERENCE_TEXT = ("film", "year", "media_type", "time_period", "camera", "lens", "aspect_ratio",
                  "director", "cinematographer", "genre", "composition", "lighting", "time_of_day",
                  "interior_exterior", "location", "camera_angle", "movement", "description")
REFERENCE_LABELS = (*REFERENCE_TEXT, *CAMERA_FIELDS, "shot_size", "shot_type", "tags", "colors",
                    "source_timecode", "source_timecode_fps")
REFERENCE_FIELDS = {"source_url", "shotdeck_id", *REFERENCE_LABELS}
PAIR_NAME = re.compile(r"([^./\\][^/\\]*)_([A-Z0-9]{8})\.(?i:jpg|jpeg|mp4)")


@dataclass(frozen=True)
class MotionPair:
    """One inbox item, keyed by the MP4, with a receipt covering both files."""
    filename: str
    film: str
    code: str
    jpeg_signature: str
    video_signature: str


@dataclass(frozen=True)
class OriginalExport:
    film: str
    code: str
    signature: str
    companion: tuple[str, tuple[str, str]] | None = None


def initialize_private_feed(catalog):
    """Sequence a reference when it first enters the deck collection, including promotions."""
    with catalog._db() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shotdeck_feed'").fetchone():
            return
        db.execute("""CREATE TABLE shotdeck_feed (
            sequence INTEGER PRIMARY KEY, shot TEXT UNIQUE NOT NULL, added_at TEXT NOT NULL)""")
        db.execute("""INSERT INTO shotdeck_feed (shot,added_at)
            SELECT id,COALESCE(json_extract(payload,'$.added_at'),'') FROM shots
            WHERE json_extract(payload,'$.provenance_kind')='shotdeck_reference' ORDER BY rowid""")
        db.execute("""CREATE TRIGGER shotdeck_feed_insert AFTER INSERT ON shots
            WHEN json_extract(NEW.payload,'$.provenance_kind')='shotdeck_reference' BEGIN
                INSERT INTO shotdeck_feed (shot,added_at) VALUES (NEW.id,json_extract(NEW.payload,'$.added_at'));
            END""")
        db.execute("""CREATE TRIGGER shotdeck_feed_promote AFTER UPDATE OF payload ON shots
            WHEN json_extract(NEW.payload,'$.provenance_kind')='shotdeck_reference'
                AND json_extract(OLD.payload,'$.provenance_kind') IS NOT 'shotdeck_reference' BEGIN
                INSERT OR IGNORE INTO shotdeck_feed (shot,added_at) VALUES (NEW.id,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
            END""")


def private_feed(catalog, params):
    """Read actual local media newest first. Continuations remain stable as decks arrive."""
    from .catalog import browse_projection, visible_shot

    def integer(name, default, maximum):
        value = params.get(name, str(default))
        if not value.isascii() or not value.isdecimal() or len(value) > 19 or not 1 <= int(value) <= maximum:
            raise ValueError(f"{name} must be a positive integer no larger than {maximum}.")
        return int(value)

    limit = integer("limit", 50, 100)
    before = integer("cursor", 2**63 - 1, 2**63 - 1)
    shots = []
    next_page = None
    with catalog._db() as db:
        browse_index.snapshot(db, browse_projection)
        revision = browse_index.shotdeck_revision(db)
        rows = db.execute("""SELECT f.sequence,f.added_at,s.id,s.media,s.payload
            FROM shotdeck_feed f CROSS JOIN active_catalog_shots s ON s.id=f.shot
            WHERE f.sequence<? AND json_extract(s.payload,'$.provenance_kind')='shotdeck_reference'
            ORDER BY f.sequence DESC""", (before,))
        for sequence, added_at, sid, media, raw in rows:
            if PurePosixPath(media).name != media or "\\" in media or media.startswith("seed:"):
                continue
            file = catalog.media_dir / media
            if not file.is_file() or file.is_symlink():
                continue
            if len(shots) == limit:
                next_page = f"/api/shotdeck/feed?limit={limit}&cursor={last_sequence}"
                break
            shot = visible_shot(json.loads(raw))
            item = dict(id=sid, title=shot["title"], shot_size=shot.get("shot_size", ""),
                        film=shot.get("film", ""), year=shot.get("year", ""), added_at=added_at,
                        image_url="/media/" + sid)
            if shot.get("shotdeck_id"):
                item.update(shotdeck_id=shot["shotdeck_id"], source_url=shot["source_url"])
            shots.append(item)
            last_sequence = sequence
    return dict(shots=shots, next=next_page, revision=revision)


def exact_source(payload, digest, *, kind="JPEG"):
    source = payload.get("source_url") or SOURCE_HOME
    supplied_id = payload.get("shotdeck_id")
    if source == SOURCE_HOME and supplied_id in (None, ""):
        return {}
    match = SOURCE_SHOT.fullmatch(source) if isinstance(source, str) else None
    if not match or supplied_id not in (None, "", match[1]):
        raise ValueError("Provide the exact ShotDeck shot URL and, if supplied, its matching shot ID.")
    checksum = payload.get("original_sha256")
    if not isinstance(checksum, str) or checksum.lower() != digest:
        raise ValueError(f"The ShotDeck shot URL requires the original {kind}'s matching SHA-256.")
    return {"source_url": source, "shotdeck_id": match[1]}


def reference_metadata(payload):
    filename = str(payload.get("original_filename") or "ShotDeck reference.jpg").replace("\\", "/").split("/")[-1]
    filename = "".join(ch for ch in filename if ch.isprintable())[:255] or "ShotDeck reference.jpg"
    return dict(payload, original_filename=filename, source_name="ShotDeck", source_url=SOURCE_HOME,
                license=REFERENCE_RIGHTS, license_url="", attribution="Image rights remain with the respective owners.",
                metadata_origin="User-supplied ShotDeck reference. Descriptive labels are entered by the user.")


def unique_metadata_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("The ShotDeck metadata sidecar contains a duplicate key.")
        result[key] = value
    return result


def read_sidecar(stream):
    data = stream.read(MAX_SIDECAR + 1)
    if len(data) > MAX_SIDECAR:
        raise ValueError("The ShotDeck metadata sidecar exceeds 4 MiB.")
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_metadata_keys)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("The ShotDeck metadata sidecar must contain valid UTF-8 JSON.") from error


def inbox_reference_metadata(row, digest, *, kind="JPEG"):
    from .catalog import clean, media_type_metadata, source_timecode_metadata

    item = exact_source(row, digest, kind=kind)
    if not item:
        raise ValueError("Each ShotDeck metadata entry requires an exact ShotDeck shot URL.")
    if "shotdeck_id" in row and row["shotdeck_id"] != item["shotdeck_id"]:
        raise ValueError("An explicit shotdeck_id must match the ShotDeck shot URL.")
    if "shot_size" in row:
        value = row["shot_size"]
        size = label(value, explicit=True) if isinstance(value, str) else None
        if size in (None, "?"):
            raise ValueError("ShotDeck metadata shot_size must be a recognized framing label.")
        item["shot_size"] = size
    for key in REFERENCE_TEXT:
        if key not in row:
            continue
        value = row[key]
        if key == "year":
            if type(value) is int:
                value = str(value)
            if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{3}", value):
                raise ValueError(f"ShotDeck {kind} metadata year must contain four digits.")
        limit = 4000 if key == "description" else 300
        if not isinstance(value, str) or not 1 <= len(value) <= limit or not clean(value) or not (
                value.isprintable() or (key == "description" and value.replace("\n", "").replace("\r", "").isprintable())):
            raise ValueError(f"ShotDeck {kind} metadata {key} must contain 1–{limit} printable characters.")
        item[key] = media_type_metadata(value, strict=True) if key == "media_type" else value.strip()
    item.update({key: normalize_camera_field(key, row[key], strict=True) for key in CAMERA_FIELDS if key in row})
    item.update(source_timecode_metadata(row))
    for key in ("shot_type", "tags", "colors"):
        if key not in row:
            continue
        values = row[key]
        if (not isinstance(values, list) or not 1 <= len(values) <= 40 or
                any(not isinstance(value, str) or not 1 <= len(value) <= 80
                    or not value.isprintable() or not value.strip() for value in values)):
            raise ValueError(f"ShotDeck metadata {key} must contain 1–40 text labels up to 80 characters each.")
        if any(not clean(value) for value in values):
            raise ValueError(f"ShotDeck metadata {key} must contain a nonempty classification.")
        item[key] = list(dict.fromkeys(value.strip() for value in values))
    return item


def read_inbox_metadata(stream):
    document = read_sidecar(stream)
    if not isinstance(document, dict) or len(document) > MAX_ENTRIES:
        raise ValueError("The ShotDeck metadata sidecar must map up to 10,000 image SHA-256 keys to metadata.")
    metadata = {}
    for key, row in document.items():
        if not SHA256.fullmatch(key):
            raise ValueError("ShotDeck metadata keys must be 64-character image SHA-256 hashes.")
        digest = key.lower()
        if digest in metadata:
            raise ValueError("The ShotDeck metadata sidecar contains a duplicate image SHA-256.")
        if not isinstance(row, dict) or row.keys() - (REFERENCE_FIELDS | {"title"}):
            raise ValueError("ShotDeck metadata entries accept only title, " + ", ".join(sorted(REFERENCE_FIELDS)) + ".")
        item = inbox_reference_metadata(dict(row, original_sha256=digest), digest, kind="image")
        if "title" in row:
            title = row["title"]
            if not isinstance(title, str) or not 1 <= len(title) <= 300 or not title.isprintable() or not title.strip():
                raise ValueError("ShotDeck image metadata title must contain 1–300 printable characters.")
            item["title"] = title.strip()
        metadata[digest] = dict(item, original_sha256=digest)
    return metadata


def read_media_inbox_metadata(stream, digest, *, kind):
    row = read_sidecar(stream)
    required = {"original_sha256", "source_url"}
    if (not isinstance(row, dict) or not required <= row.keys()
            or row.keys() - (REFERENCE_FIELDS | required | {"title"})):
        raise ValueError(f"Provide original_sha256 and source_url in the {kind} metadata sidecar. "
                         "Use title and supported shot labels for optional metadata.")
    item = inbox_reference_metadata(row, digest, kind=kind)
    if "title" in row:
        value = row["title"]
        if not isinstance(value, str) or not 1 <= len(value) <= 300 or not value.isprintable() or not value.strip():
            raise ValueError(f"ShotDeck {kind} metadata title must contain 1–300 printable characters.")
        item["title"] = value.strip()
    return item


def check_jpeg(data, framing_filename=None):
    """Validate frame and scan markers without altering the original bytes."""
    return _inspect_jpeg(data, framing_filename)[0]


def jpeg_dimensions(data):
    return _inspect_jpeg(data, None)[1:]


def _inspect_jpeg(data, framing_filename):
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise ValueError("The JPEG is invalid or incomplete.")
    offset = 2
    has_frame = False
    packets = []
    metadata_size = 0
    while offset < len(data) - 2 and data[offset] == 255:
        while offset < len(data) and data[offset] == 255:
            offset += 1
        if offset + 3 > len(data):
            break
        marker = data[offset]
        length = int.from_bytes(data[offset + 1:offset + 3], "big")
        end = offset + 1 + length
        if length < 2 or end > len(data) - 2:
            break
        if framing_filename and ((marker == 0xE1 and data.startswith(XMP_APP1, offset + 3, end))
                                 or (marker == 0xED and data.startswith(PHOTOSHOP_APP13, offset + 3, end))):
            metadata_size += length
            if metadata_size <= 128 * 1024 and len(packets) < 8:
                packets.append((marker, data[offset + 3:end]))
            else:
                framing_filename = None
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if length < 11:
                break
            height = int.from_bytes(data[offset + 4:offset + 6], "big")
            width = int.from_bytes(data[offset + 6:offset + 8], "big")
            has_frame = 0 < height * width <= 100_000_000
        if marker == 0xDA:
            if has_frame and length >= 8 and end < len(data) - 2:
                label = resolve_labels(framing_filename, packets) if framing_filename else ""
                return label, width, height
            break
        offset = end
    raise ValueError("The JPEG lacks a valid frame and image scan.")


def check_reference_image(data, extension, framing_filename=None):
    if extension == ".jpg":
        return check_jpeg(data, framing_filename)
    if extension != ".png":
        raise ValueError("Choose an original ShotDeck JPEG or PNG still.")
    # Check the PNG header, chunk boundaries, and CRCs without decoding or rewriting pixels.
    invalid = "The PNG is invalid or incomplete."
    if len(data) < 57 or not data.startswith(PNG_SIGNATURE + b"\x00\x00\x00\x0dIHDR"):
        raise ValueError(invalid)
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    depth, color, compression, filtering, interlace = data[24:29]
    depths_by_color = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    if (not 0 < width * height <= 100_000_000 or depth not in depths_by_color.get(color, ())
            or compression != 0 or filtering != 0 or interlace not in (0, 1)):
        raise ValueError(invalid)
    view = memoryview(data)
    offset = len(PNG_SIGNATURE)
    image_bytes = 0
    while offset + 12 <= len(data):
        length = int.from_bytes(view[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8]
        end = offset + 8 + length
        if end + 4 > len(data) or zlib.crc32(view[offset + 4:end]) != int.from_bytes(view[end:end + 4], "big"):
            break
        if kind == b"IDAT":
            image_bytes += length
        elif kind == b"IEND":
            if length == 0 and end + 4 == len(data) and image_bytes:
                return resolve_labels(framing_filename, ()) if framing_filename else ""
            break
        elif kind == b"IHDR" and offset != len(PNG_SIGNATURE):
            break
        offset = end + 4
    raise ValueError(invalid)


def image_members(pack):
    from .catalog import MAX_IMAGE
    members = pack.infolist()
    if len(members) > MAX_ENTRIES or sum(item.file_size for item in members) > MAX_ARCHIVE:
        raise ValueError("The deck exceeds 10,000 entries or 256 MiB of uncompressed files.")
    images = []
    names = set()
    for member in members:
        name = member.filename
        file = PurePosixPath(name)
        if (name != member.orig_filename or "\\" in name or not file.parts or file.is_absolute() or
                ".." in file.parts or ":" in file.parts[0] or
                any(not ch.isprintable() for ch in name) or stat.S_ISLNK(member.external_attr >> 16)):
            raise ValueError("The deck contains an invalid member name or link.")
        if member.is_dir():
            continue
        if file.suffix.lower() not in DECK_IMAGE_SUFFIXES or not 0 < member.file_size <= MAX_IMAGE:
            raise ValueError("Choose a ShotDeck ZIP containing JPEG or PNG images up to 16 MiB each.")
        if member.flag_bits & 1 or name in names:
            raise ValueError("The deck contains a password-protected image or duplicate filename.")
        names.add(name)
        images.append(member)
    if not images:
        raise ValueError("The deck contains no JPEG or PNG images.")
    return images


def store_reference_image(catalog, db, rollback, name, data, defaults, entry):
    from .catalog import image_extension

    expected = ".png" if name.lower().endswith(".png") else ".jpg"
    if image_extension(data) != expected:
        raise ValueError("The ShotDeck image bytes must match the filename's JPEG or PNG extension.")
    labels = {key: entry[key] for key in REFERENCE_LABELS if entry and key in entry}
    row = {**labels, **defaults, "title": entry.get("title", name) if entry else name, "original_filename": name}
    shot, added = catalog._store(row, data, shotdeck=True, transaction=db, rollback=rollback)
    changed = catalog._enrich_inbox_shot(db, shot["id"], entry, labels) if entry else False
    return shot["id"], added, changed and not added


def original_jpeg_metadata(film, code, digest, shot_size=None):
    fields = dict(original_sha256=digest, source_url=SOURCE_HOME + "shots?shotId=" + code, film=film)
    if shot_size:
        fields["shot_size"] = shot_size
    return dict(inbox_reference_metadata(fields, digest), original_sha256=digest, title=film)


def import_deck(catalog, archive, defaults=None, *, complete=None, deck_metadata=None):
    if isinstance(archive, (str, os.PathLike)):
        with open(archive, "rb") as source:
            return import_deck(catalog, source, defaults, complete=complete, deck_metadata=deck_metadata)
    defaults = defaults or {}
    metadata = {key: defaults[key] for key in ("film", "year", "shot_size") if defaults.get(key)}
    try:
        # ZipFile reads the complete directory into memory. Bound it before it materializes members.
        # CPython's end-record reader also resolves ZIP64 sizes on the bundled desktop runtimes.
        archive.seek(0, 2)
        if archive.tell() > MAX_ARCHIVE:
            raise ValueError("Choose a ZIP up to 256 MiB.")
        end = zipfile._EndRecData(archive)
        if end is None:
            raise ValueError("Choose a complete ShotDeck ZIP.")
        if end[zipfile._ECD_ENTRIES_TOTAL] > MAX_ENTRIES or end[zipfile._ECD_SIZE] > 8 * 1024 * 1024:
            raise ValueError("The deck exceeds the ZIP directory limit.")
        with zipfile.ZipFile(archive) as pack:
            images = image_members(pack)
            ids = {}
            imported = 0
            enriched = 0
            pending_metadata = dict(deck_metadata or {})
            with catalog._lock, ExitStack() as rollback:
                with catalog._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for member in images:
                        data = pack.read(member)
                        name = PurePosixPath(member.filename).name
                        entry = pending_metadata.pop(hashlib.sha256(data).hexdigest(), None) if pending_metadata else None
                        sid, added, changed = store_reference_image(catalog, db, rollback, name, data, metadata, entry)
                        ids[sid] = None
                        imported += added
                        enriched += changed
                    if pending_metadata:
                        raise ValueError("The ShotDeck metadata sidecar lists hashes that do not match any image in this ZIP.")
                    if complete:
                        complete(db)
                rollback.pop_all()
    except ZIP_READ_ERRORS as error:
        raise ValueError("The file is not a complete, supported ShotDeck ZIP.") from error
    result = {"imported": imported, "total": len(images), "ids": list(ids)}
    if deck_metadata is not None:
        result["enriched"] = enriched
    return result


def receive_reference_jpeg(catalog, stream, size, params):
    """Read an explicitly selected original export. Never infer its ID from an unrelated image."""
    from .catalog import MAX_IMAGE

    # Closing with unread upload bytes can reset the Windows socket before
    # the client receives the filename error. Keep the size gate first.
    if not 0 < size <= MAX_IMAGE:
        raise ValueError("Choose a JPEG up to 16 MiB.")
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("The JPEG upload was incomplete.")
    fields = dict(params)
    if len(fields) != len(params) or fields.keys() - {"filename", "shot_size"}:
        raise ValueError("Supply a single filename and optional shot size.")
    filename = fields.get("filename", "")
    name = PAIR_NAME.fullmatch(filename)
    if (not name or not filename.lower().endswith(JPEG_SUFFIXES) or not name[1].strip()
            or len(filename) > 255 or not filename.isprintable()):
        raise ValueError("Choose a JPEG with its original ShotDeck filename, such as Film_AB12CD34.jpg.")
    entry = original_jpeg_metadata(name[1].strip(), name[2], hashlib.sha256(data).hexdigest(), fields.get("shot_size"))
    with catalog._lock, ExitStack() as rollback:
        with catalog._db() as db:
            db.execute("BEGIN IMMEDIATE")
            sid, added, changed = store_reference_image(catalog, db, rollback, filename, data, {}, entry)
        rollback.pop_all()
    return {"ids": [sid], "imported": int(added), "enriched": int(changed)}


def receive_deck(catalog, stream, size, defaults=None):
    if not 0 < size <= MAX_ARCHIVE:
        raise ValueError("Choose a ZIP between 1 byte and 256 MiB.")
    with tempfile.TemporaryFile(dir=catalog.data_dir) as archive:
        remaining = size
        while remaining:
            data = stream.read(min(remaining, 1024 * 1024))
            if not data:
                raise ValueError("The ZIP upload was incomplete.")
            archive.write(data)
            remaining -= len(data)
        archive.seek(0)
        return import_deck(catalog, archive, defaults)


def inbox_location(catalog, db):
    row = db.execute("SELECT folder FROM shotdeck_inbox_settings WHERE id=1").fetchone()
    return (Path(row[0]), True) if row else (catalog.data_dir / INBOX_NAME, False)


def inbox_status(catalog, *, transaction=None):
    with ExitStack() as scope:
        db = transaction
        if db is None:
            db = scope.enter_context(catalog._db())
            db.execute("BEGIN")
        path, custom = inbox_location(catalog, db)
        filename_imports = inbox_options.enabled(db)
        folder_token = inbox_options.token(db)
        decks, clips, clip_receipts, retries, pairs, jpegs = db.execute("""SELECT
            count(*) FILTER (WHERE error='' AND lower(substr(name,-4))='.zip'),
            count(*) FILTER (WHERE error='' AND lower(substr(name,-4))='.mp4'),
            count(*) FILTER (WHERE lower(substr(name,-4))='.mp4'),
            count(*) FILTER (WHERE error!=''),
            count(*) FILTER (WHERE error='' AND signature LIKE 'pair-v1|%'),
            count(*) FILTER (WHERE error='' AND (lower(substr(name,-4))='.jpg' OR lower(substr(name,-5))='.jpeg'))
            FROM shotdeck_inbox""").fetchone()
        folder = db.execute("SELECT error FROM shotdeck_inbox_status WHERE id=1").fetchone()
        failed = db.execute("SELECT name,error FROM shotdeck_inbox WHERE error!='' ORDER BY checked DESC LIMIT 1").fetchone()
    error = (folder[0] if folder else "") or (f"{failed[0]}: {failed[1]}" if failed else "")
    result = dict(folder=path.name, custom_folder=custom, folder_token=folder_token,
                  imported_decks=decks, retrying=retries, last_error=error)
    if filename_imports:
        result["filename_imports"] = True
    if clip_receipts:
        result["imported_clips"] = clips
    if pairs:
        result["imported_pairs"] = pairs
    if jpegs:
        result["imported_jpegs"] = jpegs
    return result


def file_signature(info):
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def check_inbox_directory(folder, *, canonical=False, expected=None):
    info = folder.lstat()
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("The ShotDeck inbox must be a regular local directory.")
    if (canonical and folder.resolve(strict=True) != folder
            or expected is not None and not os.path.samestat(expected, info)):
        raise ValueError("The ShotDeck inbox changed during refresh and will be checked again.")
    return info


def custom_inbox_path(folder):
    def check_local(path):
        if not path.is_absolute() or path == Path(path.anchor) or str(path).startswith(("//", "\\\\")):
            raise ValueError("Choose a local ShotDeck inbox folder with an absolute path below a drive or filesystem root.")

    path = Path(folder)
    check_local(path)
    try:
        check_inbox_directory(path)
        path = path.resolve(strict=True)
        check_local(path)
        check_inbox_directory(path)
    except (OSError, RuntimeError) as error:
        raise ValueError("Choose an existing local ShotDeck inbox folder.") from error
    return path


def inbox_files(folder, *, custom=False, filename_imports=False):
    if not custom:
        folder.mkdir(exist_ok=True)
    directory = check_inbox_directory(folder, canonical=custom)
    files = {}
    pairs = {}
    originals = {}
    with os.scandir(folder) as entries:
        for index, entry in enumerate(entries):
            if index >= INBOX_MAX_ENTRIES:
                raise ValueError(f"The inbox supports {INBOX_MAX_ENTRIES:,} directory entries per workspace folder.")
            lower_name = entry.name.lower()
            extension = lower_name[-4:]
            jpeg = lower_name.endswith(JPEG_SUFFIXES) and entry.name.isprintable()
            pair = PAIR_NAME.fullmatch(entry.name) if entry.name.isprintable() else None
            if extension not in {".zip", ".mp4"} and not jpeg:
                continue
            try:
                # Windows directory listings can report 0 for inode and device.
                info = os.stat(entry.path, follow_symlinks=False)
            except FileNotFoundError:
                continue
            regular = stat.S_ISREG(info.st_mode) and not is_link(info)
            signature = file_signature(info) if regular else None
            sidecar = None
            sidecar_fits = True
            if regular:
                try:
                    sidecar = file_signature((folder / (entry.name + SIDECAR_SUFFIX)).lstat())
                except FileNotFoundError:
                    pass
                except OSError as error:
                    # A long JPEG filename can fit even when appending the sidecar suffix cannot.
                    if not jpeg or error.errno != errno.ENAMETOOLONG:
                        raise
                    sidecar_fits = False
                if extension == ".zip" or sidecar is not None:
                    files[entry.name] = (signature, sidecar)
            if pair and pair[1].strip():
                # Never guess between multiple extensions or bypass explicit metadata.
                group = pairs.setdefault(os.path.splitext(entry.name)[0], [])
                group.append((entry.name, signature if sidecar is None else None))
                if filename_imports:
                    original = None
                    if (signature and sidecar is None and sidecar_fits and len(entry.name) <= 255
                            and ":" not in entry.name and PureWindowsPath(entry.name).name == entry.name):
                        original = OriginalExport(pair[1].strip(), pair[2], signature)
                    originals.setdefault(pair[2], []).append((entry.name, original))
    for group in pairs.values():
        if len(group) != 2 or not all(sig for _, sig in group):
            continue
        pictures = [(name, sig) for name, sig in group if not name.lower().endswith(".mp4")]
        if len(pictures) == 1:
            (filename, jpeg_signature), = pictures
            (video, video_signature), = [item for item in group if item[0] != filename]
            film, code = PAIR_NAME.fullmatch(filename).groups()
            files[video] = MotionPair(filename, film.strip(), code, jpeg_signature, video_signature)
    for group in originals.values():
        if len(group) == 1:
            (name, original), = group
            if original:
                files[name] = original
        elif len(group) == 2:
            pictures = [name for name, _ in group if name.lower().endswith(JPEG_SUFFIXES)]
            if len(pictures) != 1:
                continue
            (jpeg_name,) = pictures
            (video, original), = [item for item in group if item[0] != jpeg_name]
            jpeg_signatures = files.get(jpeg_name)
            # An explicit JPEG record binds its ID and image checksum. The
            # receipt and frame check still apply if the title prefixes differ.
            if original and jpeg_signatures and jpeg_signatures[1] is not None:
                files[video] = OriginalExport(original.film, original.code, original.signature,
                                              (jpeg_name, jpeg_signatures))
    check_inbox_directory(folder, canonical=custom, expected=directory)
    return directory, files


@contextmanager
def inbox_stream(path, signature, kind):
    def check_path():
        current = path.lstat()
        if (is_link(path.parent.lstat()) or is_link(current) or not stat.S_ISREG(current.st_mode)
                or file_signature(current) != signature):
            raise ValueError(f"The {kind} must be a regular local file and must stay unchanged during import.")
        return current

    check_path()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        initial_handle = os.fstat(stream.fileno())

        def check_signature():
            current = check_path()
            handle = os.fstat(stream.fileno())
            # Windows may report creation time for lstat ctime and metadata-change
            # time for fstat ctime. Compare each API's timestamps to its own baseline.
            if (not os.path.samestat(current, handle) or current.st_size != handle.st_size or
                    current.st_mtime_ns != handle.st_mtime_ns or file_signature(handle) != file_signature(initial_handle)):
                raise ValueError(f"The {kind} changed during import and will be retried.")

        check_signature()
        yield stream, check_signature


def combined_signature(signatures):
    if isinstance(signatures, MotionPair):
        return f"pair-v1|{signatures.video_signature}|{signatures.jpeg_signature}|{signatures.filename}"
    if isinstance(signatures, OriginalExport):
        signature = f"original-v1|{signatures.signature}"
        if signatures.companion:
            name, jpeg_signatures = signatures.companion
            signature += f"|{combined_signature(jpeg_signatures)}|{name}"
        return signature
    archive, sidecar = signatures
    return archive if sidecar is None else archive + "|" + sidecar


def check_no_sidecar(folder, name):
    try:
        (folder / (name + SIDECAR_SUFFIX)).lstat()
    except FileNotFoundError:
        return
    raise ValueError("Metadata arrived during the import. Director will check the files again.")


def import_inbox_pair(catalog, folder, name, pair, checked, check_folder):
    from .catalog import MAX_IMAGE
    from .desk import MAX_CLIP_BYTES
    from .pair_import import import_motion_pair
    from .pair_match import verify_motion_pair

    check_folder()
    with (inbox_stream(folder / pair.filename, pair.jpeg_signature, "JPEG") as (image, check_image),
          inbox_stream(folder / name, pair.video_signature, "MP4") as (video, check_video)):
        def check_sources():
            check_folder()
            check_image()
            check_video()
            for filename in (name, pair.filename):
                check_no_sidecar(folder, filename)

        def complete(db):
            check_sources()
            db.execute("INSERT OR REPLACE INTO main.shotdeck_inbox VALUES (?,?,?,0,0,'')",
                       (name, combined_signature(pair), checked))

        jpeg = image.read(MAX_IMAGE + 1)
        mp4 = video.read(MAX_CLIP_BYTES + 1)
        if not 0 < len(jpeg) <= MAX_IMAGE or not 0 < len(mp4) <= MAX_CLIP_BYTES:
            raise ValueError("Choose a JPEG up to 16 MiB and an MP4 up to 32 MiB.")
        try:
            check_jpeg(jpeg)
        except ValueError as error:
            raise ValueError("The paired JPEG is invalid or incomplete.") from error
        verify_motion_pair(jpeg, mp4)
        check_sources()
        return import_motion_pair(catalog, jpeg=jpeg, mp4=mp4, filename=pair.filename,
                                  film=pair.film, code=pair.code, complete=complete)


def import_inbox_file(catalog, folder, name, signatures, checked, check_folder):
    archive, sidecar = signatures
    check_folder()
    with ExitStack() as files:
        stream, check_zip = files.enter_context(inbox_stream(folder / name, archive, "ZIP"))
        metadata = None
        if sidecar is not None:
            sidecar_path = folder / (name + SIDECAR_SUFFIX)
            source, check_sidecar = files.enter_context(inbox_stream(sidecar_path, sidecar, "ShotDeck metadata sidecar"))
            metadata = read_inbox_metadata(source)

        def complete(db):
            check_folder()
            check_zip()
            if sidecar is not None:
                check_sidecar()
            db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES (?,?,?,0,0,'')",
                       (name, combined_signature(signatures), checked))

        return import_deck(catalog, stream, complete=complete, deck_metadata=metadata)


def import_inbox_jpeg(catalog, folder, name, signatures, checked, check_folder):
    from .catalog import MAX_IMAGE

    if not 1 <= len(name) <= 255 or not name.isprintable() or ":" in name or PureWindowsPath(name).name != name:
        raise ValueError("Provide the original ShotDeck JPEG filename without a directory.")
    original = isinstance(signatures, OriginalExport)
    image_signature, sidecar_signature = (signatures.signature, None) if original else signatures
    check_folder()
    with ExitStack() as files:
        image, check_image = files.enter_context(inbox_stream(folder / name, image_signature, "JPEG"))
        data = image.read(MAX_IMAGE + 1)
        if not 0 < len(data) <= MAX_IMAGE:
            raise ValueError("Choose a JPEG up to 16 MiB.")
        digest = hashlib.sha256(data).hexdigest()
        if original:
            entry = original_jpeg_metadata(signatures.film, signatures.code, digest)
            check_no_sidecar(folder, name)
        else:
            sidecar, check_sidecar = files.enter_context(inbox_stream(
                folder / (name + SIDECAR_SUFFIX), sidecar_signature, "ShotDeck metadata sidecar"))
            entry = read_media_inbox_metadata(sidecar, digest, kind="JPEG")
            canonical = PAIR_NAME.fullmatch(name)
            if canonical and canonical[2] != entry["shotdeck_id"]:
                raise ValueError("The ShotDeck shot URL must match the shot ID in the original JPEG filename.")
            entry["original_sha256"] = digest
        with catalog._lock, ExitStack() as rollback:
            with catalog._db() as db:
                db.execute("BEGIN IMMEDIATE")
                if original and db.execute("""SELECT 1 FROM shots
                    WHERE json_extract(payload, '$.provenance_kind')='shotdeck_reference'
                      AND json_extract(payload, '$.shotdeck_id')=? AND digest IS NOT ?""",
                    (signatures.code, digest)).fetchone():
                    raise ValueError("A different JPEG already uses this ShotDeck shot ID.")
                _, added, enriched = store_reference_image(catalog, db, rollback, name, data, {}, entry)
                check_folder()
                check_image()
                if original:
                    check_no_sidecar(folder, name)
                else:
                    check_sidecar()
                db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES (?,?,?,0,0,'')",
                           (name, combined_signature(signatures), checked))
            rollback.pop_all()
    return {"imported": added, "enriched": enriched}


def import_inbox_clip(catalog, folder, name, signatures, checked, check_folder):
    from .desk import Desk, MAX_CLIP_BYTES

    video_signature, sidecar_signature = signatures
    check_folder()
    with (inbox_stream(folder / name, video_signature, "MP4") as (video, check_video),
          inbox_stream(folder / (name + SIDECAR_SUFFIX), sidecar_signature,
                       "ShotDeck metadata sidecar") as (sidecar, check_sidecar)):
        def check_sources():
            check_folder()
            check_video()
            check_sidecar()

        raw = video.read(MAX_CLIP_BYTES + 1)
        if not 0 < len(raw) <= MAX_CLIP_BYTES:
            raise ValueError("Choose an MP4 up to 32 MiB.")
        metadata = read_media_inbox_metadata(sidecar, hashlib.sha256(raw).hexdigest(), kind="MP4")
        title = "".join(ch for ch in name if ch.isprintable()) or "ShotDeck motion reference"
        rights = dict(source_name="ShotDeck official motion export", source_url=metadata["source_url"],
                      license=REFERENCE_RIGHTS, license_url="",
                      attribution="Motion footage rights remain with the respective owners.",
                      metadata_origin="User-supplied ShotDeck MP4 paired with hash-bound inbox metadata.")
        payload = {"title": title, **metadata, **rights, "original_provenance": rights}
        check_sources()
        desk = Desk(catalog.data_dir, catalog)

        def complete(db, shot):
            row = db.execute("SELECT asset FROM desk.clips WHERE shot=?", (shot["id"],)).fetchone()
            asset = desk.file("/clips/" + row[0]) if row else None
            if asset is None or asset.suffix != ".mp4":
                raise ValueError("The imported MP4 is unavailable and will be retried.")
            info = asset.lstat()
            if is_link(info) or not stat.S_ISREG(info.st_mode) or not info.st_size:
                raise ValueError("The imported MP4 is unavailable and will be retried.")
            check_sources()
            db.execute("INSERT OR REPLACE INTO main.shotdeck_inbox VALUES (?,?,?,0,0,'')",
                       (name, combined_signature(signatures), checked))

        desk.import_clip_bytes(payload, raw, check=check_sources, complete=complete, verify_full=True)


def import_original_clip(catalog, folder, name, original, checked, check_folder):
    from .desk import MAX_CLIP_BYTES
    from .inbox_motion import NoMatchingStill, import_library_clip

    check_folder()
    with ExitStack() as files:
        video, check_video = files.enter_context(inbox_stream(folder / name, original.signature, "MP4"))
        if original.companion:
            jpeg_name, (jpeg_signature, sidecar_signature) = original.companion
            _, check_image = files.enter_context(inbox_stream(folder / jpeg_name, jpeg_signature, "JPEG"))
            _, check_sidecar = files.enter_context(inbox_stream(folder / (jpeg_name + SIDECAR_SUFFIX),
                                                               sidecar_signature, "ShotDeck metadata sidecar"))

        def check_sources():
            check_folder()
            check_video()
            check_no_sidecar(folder, name)
            if original.companion:
                check_image()
                check_sidecar()

        def complete(db):
            check_sources()
            db.execute("INSERT OR REPLACE INTO main.shotdeck_inbox VALUES (?,?,?,0,0,'')",
                       (name, combined_signature(original), checked))

        raw = video.read(MAX_CLIP_BYTES + 1)
        if not 0 < len(raw) <= MAX_CLIP_BYTES:
            raise ValueError("Choose an MP4 up to 32 MiB.")
        check_sources()
        try:
            return import_library_clip(catalog, filename=name, film=original.film, code=original.code,
                                       mp4=raw, complete=complete)
        except NoMatchingStill:
            return None


def active_still_codes(db, codes):
    if not codes:
        return set()
    return {code for code, in db.execute("""SELECT DISTINCT json_extract(payload, '$.shotdeck_id')
        FROM active_catalog_shots
        WHERE json_extract(payload, '$.provenance_kind')='shotdeck_reference'
          AND json_extract(payload, '$.shotdeck_id') IN (SELECT value FROM json_each(?))
          AND (lower(substr(media,-4))='.jpg' OR lower(substr(media,-5))='.jpeg')""",
        (json.dumps(sorted(codes)),))}


def ready_original_clip(original, active_codes, records):
    if original.code not in active_codes:
        return False
    if not original.companion:
        return True
    name, signatures = original.companion
    previous, failures, _ = records.get(name, (None, 0, 0))
    return not failures and previous == combined_signature(signatures)


def refresh_inbox(catalog, *, manual=False):
    batch_size = MANUAL_INBOX_BATCH if manual else INBOX_BATCH
    deadline = time.monotonic() + MANUAL_INBOX_SECONDS if manual else None
    with catalog._db() as db:
        folder, custom = inbox_location(catalog, db)
        filename_imports = inbox_options.enabled(db)
    checked = time.time()
    result = dict(attempted=0, processed=0, imported=0, enriched=0, queued=0)
    try:
        directory, files = inbox_files(folder, custom=custom, filename_imports=filename_imports)
    except (OSError, ValueError) as error:
        message = error.strerror if isinstance(error, OSError) else str(error)
        with catalog._db() as db:
            db.execute("INSERT OR REPLACE INTO shotdeck_inbox_status VALUES (1,?)", (message or "Inbox unavailable",))
        return dict(result, **inbox_status(catalog))
    candidates = []
    waiting = 0
    with catalog._db() as db:
        db.execute("DELETE FROM shotdeck_inbox_status WHERE id=1")
        records = {name: (sig, failures, retry_at) for name, sig, failures, retry_at in
                   db.execute("SELECT name,signature,failures,retry_at FROM shotdeck_inbox")}
        db.executemany("DELETE FROM shotdeck_inbox WHERE name=?", ((name,) for name in records.keys() - files.keys()))
        ready_codes = active_still_codes(db, {item.code for name, item in files.items()
                                             if isinstance(item, OriginalExport) and name.lower().endswith(".mp4")})
        waiting_failures = []
        for name, signatures in files.items():
            signature = combined_signature(signatures)
            previous, failures, retry_at = records.get(name, (None, 0, 0))
            if previous == signature and not failures:
                continue
            if (isinstance(signatures, OriginalExport) and name.lower().endswith(".mp4")
                    and not ready_original_clip(signatures, ready_codes, records)):
                waiting += 1
                if failures:
                    waiting_failures.append((name,))
            elif previous != signature or retry_at <= checked:
                candidates.append((failures if previous == signature else 0, name, signatures))
        db.executemany("DELETE FROM shotdeck_inbox WHERE name=?", waiting_failures)
    if any(name.lower().endswith(".mp4") for name in files):
        result["processed_clips"] = 0
        result["imported_clips"] = 0
    if any(name.lower().endswith(JPEG_SUFFIXES) for name in files):
        result["processed_jpegs"] = 0

    def check_folder():
        check_inbox_directory(folder, canonical=custom, expected=directory)

    departed = 0
    for failures, name, signatures in sorted(candidates):
        if result["attempted"] + departed >= batch_size:
            break
        if (result["attempted"] or departed) and deadline is not None and time.monotonic() >= deadline:
            break
        result["attempted"] += 1
        try:
            if isinstance(signatures, MotionPair):
                batch = import_inbox_pair(catalog, folder, name, signatures, checked, check_folder)
                result["imported"] += batch["imported"]
                result["enriched"] += batch["enriched"]
                result["processed_pairs"] = result.get("processed_pairs", 0) + 1
                result["processed_clips"] += 1
            elif name.lower().endswith(".mp4"):
                if isinstance(signatures, OriginalExport):
                    batch = import_original_clip(catalog, folder, name, signatures, checked, check_folder)
                    if batch is None:
                        result["attempted"] -= 1
                        departed += 1
                        waiting += 1
                        if name in records and records[name][1]:
                            with catalog._db() as db:
                                db.execute("DELETE FROM shotdeck_inbox WHERE name=?", (name,))
                        continue
                    result["imported"] += batch["imported"]
                    result["enriched"] += batch["enriched"]
                else:
                    import_inbox_clip(catalog, folder, name, signatures, checked, check_folder)
                result["processed_clips"] += 1
            elif name.lower().endswith(JPEG_SUFFIXES):
                batch = import_inbox_jpeg(catalog, folder, name, signatures, checked, check_folder)
                result["imported"] += batch["imported"]
                result["enriched"] += batch["enriched"]
                result["processed_jpegs"] += 1
            else:
                batch = import_inbox_file(catalog, folder, name, signatures, checked, check_folder)
                result["imported"] += batch["imported"]
                result["enriched"] += batch.get("enriched", 0)
                result["processed"] += 1
        except (OSError, ValueError) as error:
            message = error.strerror if isinstance(error, OSError) else str(error)
            failed_at = time.time()
            retry_at = failed_at + min(3600, 60 * 2 ** min(failures, 6))
            with catalog._db() as db:
                db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES (?,?,?,?,?,?)",
                           (name, combined_signature(signatures), failed_at, failures + 1, retry_at, (message or "Inbox file unavailable")[:300]))
    result["queued"] = len(candidates) - result["attempted"] - departed
    if waiting:
        result["waiting_for_still"] = waiting
    return dict(result, **inbox_status(catalog))
