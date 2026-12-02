"""Read an owner's JPEG deck export into the local reference library."""
from contextlib import ExitStack
from pathlib import PurePosixPath
import os
import stat
import tempfile
import zipfile
import zlib


MAX_ARCHIVE = 256 * 1024 * 1024
MAX_ENTRIES = 10000
REFERENCE_RIGHTS = "Private visual reference only. Rights remain with the respective copyright holders."
RIGHTS_FIELDS = ("source_name", "source_url", "license", "license_url", "attribution", "metadata_origin")


def reference_metadata(payload):
    filename = str(payload.get("original_filename") or "ShotDeck reference.jpg").replace("\\", "/").split("/")[-1]
    filename = "".join(ch for ch in filename if ch.isprintable())[:255] or "ShotDeck reference.jpg"
    return dict(payload, original_filename=filename, source_name="ShotDeck", source_url="https://shotdeck.com/",
                license=REFERENCE_RIGHTS, license_url="", attribution="Image rights remain with the respective owners.",
                metadata_origin="User-supplied ShotDeck reference. Descriptive labels are entered by the user.")


def check_jpeg(data):
    """Validate frame and scan markers while keeping the archive's exact byte stream."""
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise ValueError("The ZIP contains an invalid or incomplete JPEG.")
    offset = 2
    has_frame = False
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
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if length < 11:
                break
            height = int.from_bytes(data[offset + 4:offset + 6], "big")
            width = int.from_bytes(data[offset + 6:offset + 8], "big")
            has_frame = 0 < height * width <= 100_000_000
        if marker == 0xDA:
            if has_frame and length >= 8 and end < len(data) - 2:
                return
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


def import_deck(catalog, archive, defaults=None):
    if isinstance(archive, (str, os.PathLike)):
        with open(archive, "rb") as source:
            return import_deck(catalog, source, defaults)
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
            with catalog._lock, ExitStack() as rollback, catalog._db() as db:
                db.execute("BEGIN IMMEDIATE")
                for member in images:
                    data = pack.read(member)
                    name = PurePosixPath(member.filename).name
                    row = dict(metadata, title=name, original_filename=name)
                    shot, added = catalog._store(row, data, shotdeck=True, transaction=db, rollback=rollback)
                    ids[shot["id"]] = None
                    imported += added
                db.commit()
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
