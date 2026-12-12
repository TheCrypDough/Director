"""Match a named local ShotDeck movie to an existing active library still."""

import hashlib
import json
from contextlib import ExitStack
from pathlib import PureWindowsPath

from .camera_fields import CAMERA_FIELDS, normalize_camera_field
from .catalog import MAX_IMAGE, source_timecode_metadata
from .pair_import import _import_verified_motion, _shotdeck_source_url, _source_ids
from .pair_match import verify_motion_pair
from .shotdeck import file_signature, inbox_stream


class NoMatchingStill(LookupError):
    """An exact active JPEG has not entered the local library yet."""


def _active_still(db, code):
    rows = db.execute("""SELECT id, digest, media, payload FROM active_catalog_shots
        WHERE json_extract(payload, '$.provenance_kind')='shotdeck_reference'
          AND json_extract(payload, '$.shotdeck_id')=?
          AND (lower(substr(media, -4))='.jpg' OR lower(substr(media, -5))='.jpeg')
        LIMIT 2""", (code,)).fetchall()
    if not rows:
        raise NoMatchingStill("The MP4 is waiting for an active ShotDeck JPEG with the same shot ID.")
    if len(rows) != 1:
        raise ValueError("Multiple active ShotDeck JPEGs already use this shot ID.")
    shot_id, digest, media, payload = rows[0]
    record = json.loads(payload)
    if _source_ids(record) - {code}:
        raise ValueError("The saved JPEG already has a different ShotDeck source.")
    # Carry the verified shot's camera, framing and film position to the new clip.
    # The clip retains independent notes, provenance and local playback times.
    labels = {key: record[key] for key in ("shot_size", "shot_type", "year", "media_type")
              if record.get(key)}
    labels.update({key: value for key in CAMERA_FIELDS if (value := normalize_camera_field(key, record.get(key)))})
    try:
        labels.update(source_timecode_metadata(record))
    except ValueError:
        pass  # A malformed legacy frame number cannot be used as a position.
    return shot_id, digest, media, labels


def import_library_clip(catalog, *, filename, film, code, mp4, complete):
    """Verify the saved JPEG and atomically store only the MP4 and its receipt."""
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 255 or not filename.isprintable()
            or ":" in filename or PureWindowsPath(filename).name != filename
            or PureWindowsPath(filename).suffix.lower() != ".mp4"):
        raise ValueError("Provide the original ShotDeck MP4 filename without a directory.")
    source_url = _shotdeck_source_url(film, code)
    with catalog._db() as db:
        still = _active_still(db, code)
    shot_id, digest, media, labels = still
    if not isinstance(media, str) or PureWindowsPath(media).name != media or ":" in media:
        raise ValueError("The saved JPEG must be a regular file in the workspace.")
    path = catalog.media_dir / media

    with ExitStack() as files:
        try:
            info = path.lstat()
            if not 0 < info.st_size <= MAX_IMAGE:
                raise ValueError("The saved JPEG must be 16 MiB or smaller.")
            image, check_image = files.enter_context(inbox_stream(path, file_signature(info), "saved JPEG"))
            jpeg = image.read(MAX_IMAGE + 1)
            check_image()
        except OSError as error:
            raise ValueError("The saved JPEG is unavailable or changed during import.") from error
        if len(jpeg) != info.st_size or hashlib.sha256(jpeg).hexdigest() != digest:
            raise ValueError("The saved JPEG no longer matches its catalog record.")

        verify_motion_pair(jpeg, mp4)

        def complete_import(db):
            complete(db)
            try:
                current = _active_still(db, code)
            except NoMatchingStill as error:
                raise ValueError("The saved JPEG is no longer active.") from error
            if current != still:
                raise ValueError("The saved JPEG changed during import.")
            if db.execute("SELECT 1 FROM desk.clips WHERE shot=?", (shot_id,)).fetchone():
                raise ValueError("The saved JPEG is already the poster for a Desk clip.")
            try:
                check_image()
                image.seek(0)
                unchanged = image.read(MAX_IMAGE + 1) == jpeg
                check_image()
            except OSError as error:
                raise ValueError("The saved JPEG is unavailable or changed during import.") from error
            if not unchanged:
                raise ValueError("The saved JPEG changed during import.")

        _import_verified_motion(catalog, mp4=mp4, film=film, code=code, source_url=source_url,
                                complete=complete_import, labels=labels)
    return {"imported": 0, "enriched": 0}
