"""Read an owner's JPEG deck export into the local reference library."""
from contextlib import ExitStack
from pathlib import PurePosixPath
import json
import os
import re
import stat
import tempfile
import time
import zipfile
import zlib

from .framing import PHOTOSHOP_APP13, XMP_APP1, resolve_labels

MAX_ARCHIVE = 256 * 1024 * 1024
MAX_ENTRIES = 10000
REFERENCE_RIGHTS = "Private visual reference only. Rights remain with the respective copyright holders."
RIGHTS_FIELDS = ("source_name", "source_url", "license", "license_url", "attribution", "metadata_origin")
SOURCE_HOME = "https://shotdeck.com/"
SOURCE_SHOT = re.compile(r"https://shotdeck\.com/shots\?shotId=([A-Za-z0-9]{8,32})")
INBOX_NAME = "shotdeck-inbox"
INBOX_BATCH = 2
INBOX_MAX_ENTRIES = 4096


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
    from .catalog import visible_shot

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
    return dict(shots=shots, next=next_page)


def exact_source(payload, digest):
    source = payload.get("source_url") or SOURCE_HOME
    supplied_id = payload.get("shotdeck_id")
    if source == SOURCE_HOME and supplied_id in (None, ""):
        return {}
    match = SOURCE_SHOT.fullmatch(source) if isinstance(source, str) else None
    if not match or supplied_id not in (None, "", match[1]):
        raise ValueError("Provide the exact ShotDeck shot URL and, if supplied, its matching shot ID.")
    checksum = payload.get("original_sha256")
    if not isinstance(checksum, str) or checksum.lower() != digest:
        raise ValueError("The ShotDeck shot URL requires the original JPEG's matching SHA-256.")
    return {"source_url": source, "shotdeck_id": match[1]}


def reference_metadata(payload):
    filename = str(payload.get("original_filename") or "ShotDeck reference.jpg").replace("\\", "/").split("/")[-1]
    filename = "".join(ch for ch in filename if ch.isprintable())[:255] or "ShotDeck reference.jpg"
    return dict(payload, original_filename=filename, source_name="ShotDeck", source_url=SOURCE_HOME,
                license=REFERENCE_RIGHTS, license_url="", attribution="Image rights remain with the respective owners.",
                metadata_origin="User-supplied ShotDeck reference. Descriptive labels are entered by the user.")


def check_jpeg(data, framing_filename=None):
    """Validate frame and scan markers while keeping the archive's exact byte stream."""
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise ValueError("The ZIP contains an invalid or incomplete JPEG.")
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
                return resolve_labels(framing_filename, packets) if framing_filename else ""
            break
        offset = end
    raise ValueError("The ZIP contains a JPEG without a valid frame and image scan.")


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
        if file.suffix.lower() not in (".jpg", ".jpeg") or not 0 < member.file_size <= MAX_IMAGE:
            raise ValueError("Choose a JPEG-only ShotDeck ZIP with images up to 16 MiB each.")
        if member.flag_bits & 1 or name in names:
            raise ValueError("The deck contains a password-protected image or duplicate filename.")
        names.add(name)
        images.append(member)
    if not images:
        raise ValueError("The deck contains no JPEG images.")
    return images


def import_deck(catalog, archive, defaults=None, *, complete=None):
    if isinstance(archive, (str, os.PathLike)):
        with open(archive, "rb") as source:
            return import_deck(catalog, source, defaults, complete=complete)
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
            raise ValueError("Choose a complete ShotDeck JPEG ZIP.")
        if end[zipfile._ECD_ENTRIES_TOTAL] > MAX_ENTRIES or end[zipfile._ECD_SIZE] > 8 * 1024 * 1024:
            raise ValueError("The deck exceeds the ZIP directory limit.")
        with zipfile.ZipFile(archive) as pack:
            images = image_members(pack)
            ids = {}
            imported = 0
            with catalog._lock, ExitStack() as rollback:
                with catalog._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for member in images:
                        data = pack.read(member)
                        name = PurePosixPath(member.filename).name
                        row = dict(metadata, title=name, original_filename=name)
                        shot, added = catalog._store(row, data, shotdeck=True, transaction=db, rollback=rollback)
                        ids[shot["id"]] = None
                        imported += added
                    if complete:
                        complete(db)
                rollback.pop_all()
    except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error) as error:
        raise ValueError("The file is not a complete, supported ShotDeck JPEG ZIP.") from error
    return {"imported": imported, "total": len(images), "ids": list(ids)}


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


def inbox_status(catalog):
    with catalog._db() as db:
        done, retries = db.execute("SELECT count(*) FILTER (WHERE error=''), count(*) FILTER (WHERE error!='') FROM shotdeck_inbox").fetchone()
        folder = db.execute("SELECT error FROM shotdeck_inbox_status WHERE id=1").fetchone()
        failed = db.execute("SELECT name,error FROM shotdeck_inbox WHERE error!='' ORDER BY checked DESC LIMIT 1").fetchone()
    error = (folder[0] if folder else "") or (f"{failed[0]}: {failed[1]}" if failed else "")
    return dict(folder=INBOX_NAME, imported_decks=done, retrying=retries, last_error=error)


def file_signature(info):
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def inbox_files(folder):
    folder.mkdir(exist_ok=True)
    info = folder.lstat()
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("The ShotDeck inbox must be a local workspace directory.")
    files = {}
    with os.scandir(folder) as entries:
        for index, entry in enumerate(entries):
            if index >= INBOX_MAX_ENTRIES:
                raise ValueError(f"The inbox supports {INBOX_MAX_ENTRIES:,} directory entries per workspace folder.")
            if not entry.name.lower().endswith(".zip"):
                continue
            try:
                # Windows directory listings can report 0 for inode and device.
                info = os.stat(entry.path, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and not is_link(info):
                files[entry.name] = file_signature(info)
    return files


def import_inbox_file(catalog, folder, name, signature, checked):
    path = folder / name
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        initial_handle = os.fstat(stream.fileno())
        def check_signature():
            current = path.lstat()
            handle = os.fstat(stream.fileno())
            # Windows may report creation time for lstat ctime and metadata-change
            # time for fstat ctime. Compare each API's timestamps to its own baseline.
            if (is_link(folder.lstat()) or is_link(current) or file_signature(current) != signature or
                    not os.path.samestat(current, handle) or current.st_size != handle.st_size or
                    current.st_mtime_ns != handle.st_mtime_ns or file_signature(handle) != file_signature(initial_handle)):
                raise ValueError("The ZIP changed during import and will be retried.")

        def complete(db):
            check_signature()
            db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES (?,?,?,0,0,'')", (name, signature, checked))

        check_signature()
        return import_deck(catalog, stream, complete=complete)


def refresh_inbox(catalog):
    folder = catalog.data_dir / INBOX_NAME
    checked = time.time()
    result = dict(attempted=0, processed=0, imported=0, queued=0)
    try:
        files = inbox_files(folder)
    except (OSError, ValueError) as error:
        message = error.strerror if isinstance(error, OSError) else str(error)
        with catalog._db() as db:
            db.execute("INSERT OR REPLACE INTO shotdeck_inbox_status VALUES (1,?)", (message or "Inbox unavailable",))
        return dict(result, **inbox_status(catalog))
    with catalog._db() as db:
        db.execute("DELETE FROM shotdeck_inbox_status WHERE id=1")
        records = {name: (sig, failures, retry_at) for name, sig, failures, retry_at in
                   db.execute("SELECT name,signature,failures,retry_at FROM shotdeck_inbox")}
        db.executemany("DELETE FROM shotdeck_inbox WHERE name=?", ((name,) for name in records.keys() - files.keys()))
    candidates = []
    for name, signature in files.items():
        previous, failures, retry_at = records.get(name, (None, 0, 0))
        if previous != signature or (failures and retry_at <= checked):
            candidates.append((failures if previous == signature else 0, name, signature))
    result["queued"] = max(0, len(candidates) - INBOX_BATCH)
    for failures, name, signature in sorted(candidates)[:INBOX_BATCH]:
        result["attempted"] += 1
        try:
            batch = import_inbox_file(catalog, folder, name, signature, checked)
            result["imported"] += batch["imported"]
            result["processed"] += 1
        except (OSError, ValueError) as error:
            message = error.strerror if isinstance(error, OSError) else str(error)
            retry_at = checked + min(3600, 60 * 2 ** min(failures, 6))
            with catalog._db() as db:
                db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES (?,?,?,?,?,?)",
                           (name, signature, checked, failures + 1, retry_at, (message or "Inbox file unavailable")[:300]))
    return dict(result, **inbox_status(catalog))
