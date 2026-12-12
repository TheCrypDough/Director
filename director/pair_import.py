"""Store a verified ShotDeck still and motion export in a single import."""

import hashlib
import json
import stat
from pathlib import Path, PureWindowsPath

from .camera_fields import missing_camera_fields
from .catalog import MAX_IMAGE, clean
from .desk import Desk
from .reference_privacy import (PRIVATE_SHOTDECK_FIELD, exact_motion_source_id,
                                is_private_shotdeck_reference, retained_shotdeck_source)
from .shotdeck import REFERENCE_RIGHTS, SOURCE_SHOT, check_jpeg, is_link


PROVENANCE_FIELDS = ("original_provenance", "prior_provenance")


def _source_ids(shot):
    ids = set()
    sources = [shot, shot.get("original_provenance"), shot.get("prior_provenance")]
    for source in sources:
        if isinstance(source, dict):
            code = source.get("shotdeck_id")
            if isinstance(code, str) and code:
                ids.add(code)
            code = exact_motion_source_id({"original_provenance": source})
            if code:
                ids.add(code)
    return ids


def _confirm_provenance(before, after):
    retained = [after[field] for field in PROVENANCE_FIELDS if isinstance(after.get(field), dict)]
    for field in PROVENANCE_FIELDS:
        previous = before.get(field)
        if isinstance(previous, dict) and previous and not is_private_shotdeck_reference(previous):
            if not any(all(source.get(key) == value for key, value in previous.items()) for source in retained):
                raise ValueError("Pairing would overwrite existing provider provenance.")


def _confirm_jpeg(catalog, media, jpeg):
    if Path(media).name != media:
        raise ValueError("The saved JPEG must be a regular file in the workspace.")
    path = catalog.media_dir / media
    info = path.lstat()
    if is_link(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError("The saved JPEG must be a regular file in the workspace.")
    if info.st_size != len(jpeg) or path.read_bytes() != jpeg:
        raise ValueError("The saved JPEG no longer matches its catalog record.")


def _link_clip(db, desk, shot_id, asset, digest, before, code, source_url, film, companion):
    row = db.execute("""SELECT clip.asset, identity.digest, shot.payload FROM desk.clips AS clip
        JOIN shots AS shot ON shot.id=clip.shot
        JOIN desk.clip_identities AS identity ON identity.shot=clip.shot WHERE clip.shot=?""",
                     (shot_id,)).fetchone()
    if not row or row[:2] != (asset, digest) or not desk._available_mp4(asset):
        raise ValueError("The saved motion clip no longer matches its Desk record.")
    shot = json.loads(row[2])
    if (_source_ids(before) | _source_ids(shot)) - {code} or shot.get("provenance_kind") == "shotdeck_reference":
        raise ValueError("This motion clip already has a different ShotDeck identity.")

    # Replaying an already linked original must work even when the user has
    # retained trims with the same source. Only new claims need a conflict check.
    if exact_motion_source_id(before) != code:
        candidates = db.execute("""SELECT shot.payload FROM desk.clips AS clip
            CROSS JOIN shots AS shot ON shot.id=clip.shot WHERE clip.shot<>?
            AND (instr(shot.payload, ?) OR instr(shot.payload, '%'))""", (shot_id, code))
        if any(code in _source_ids(json.loads(payload)) for payload, in candidates):
            raise ValueError("A different motion clip already uses this ShotDeck shot ID.")

    history = retained_shotdeck_source(shot)
    if history is None:
        raise ValueError("The saved motion clip is missing its ShotDeck provenance.")
    field = "original_provenance" if shot.get("original_provenance") is history else "prior_provenance"
    updates = {"source_url": source_url, field: dict(history, source_url=source_url), PRIVATE_SHOTDECK_FIELD: True}
    if not shot.get("film") and not shot.get("metadata_edited_at"):
        updates["film"] = film
    if companion is not None:
        updates.update(missing_camera_fields(companion, shot))
    _confirm_provenance(before, dict(shot, **updates))
    if any(shot.get(key) != value for key, value in updates.items()):
        shot.update(updates)
        db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), shot_id))


def _shotdeck_source_url(film, code):
    if not isinstance(film, str) or not 1 <= len(film) <= 300 or not film.isprintable() or not clean(film):
        raise ValueError("Provide the film title from the ShotDeck export.")
    source_url = f"https://shotdeck.com/shots?shotId={code}"
    if not isinstance(code, str) or not SOURCE_SHOT.fullmatch(source_url):
        raise ValueError("Provide the exact ShotDeck shot ID.")
    return source_url


def _import_verified_motion(catalog, *, mp4, film, code, source_url, complete, store_still=None, labels=None):
    rights = dict(source_name="ShotDeck official motion export", source_url=source_url,
                  license=REFERENCE_RIGHTS, license_url="",
                  attribution="Motion footage rights remain with the respective owners.",
                  metadata_origin="User-supplied ShotDeck motion export.")
    motion_metadata = dict(title=film, film=film, original_provenance=rights, **rights, **(labels or {}))
    movie_digest = hashlib.sha256(mp4).hexdigest()
    desk = Desk(catalog.data_dir, catalog)

    def store_companion(db, rollback, clip, asset, previous_clip):
        companion = store_still(db, rollback) if store_still is not None else None
        _link_clip(db, desk, clip["id"], asset, movie_digest, previous_clip or {}, code, source_url,
                   clean(film, 300), companion)

    desk.import_clip_bytes(motion_metadata, mp4, verify_full=True, store_companion=store_companion,
                           complete=lambda db, shot: complete(db))


def import_motion_pair(catalog, *, jpeg, mp4, filename, film, code, complete):
    """Import original media and call complete(db) before the shared commit."""
    if not isinstance(filename, str) or not 1 <= len(filename) <= 255 or not filename.isprintable():
        raise ValueError("Provide the original ShotDeck JPEG filename.")
    name = PureWindowsPath(filename)
    if name.name != filename or name.suffix.lower() not in {".jpg", ".jpeg"}:
        raise ValueError("Provide the original ShotDeck JPEG filename without a directory.")
    source_url = _shotdeck_source_url(film, code)
    if len(jpeg) > MAX_IMAGE:
        raise ValueError("Images must be 16 MB or smaller.")
    framing = check_jpeg(jpeg, filename)
    film_label = clean(film, 300)
    labels = {"film": film_label}
    if framing:
        labels["shot_size"] = framing

    jpeg_digest = hashlib.sha256(jpeg).hexdigest()
    still_metadata = dict(title=film, film=film, original_filename=filename,
                          shotdeck_id=code, source_url=source_url, original_sha256=jpeg_digest)
    imported = enriched = 0

    def store_still(db, rollback):
        nonlocal imported, enriched
        if db.execute("""SELECT 1 FROM shots
            WHERE json_extract(payload, '$.provenance_kind')='shotdeck_reference'
              AND json_extract(payload, '$.shotdeck_id')=? AND digest IS NOT ?""",
                      (code, jpeg_digest)).fetchone():
            raise ValueError("A different JPEG already uses this ShotDeck shot ID.")
        row = db.execute("SELECT id, payload FROM shots WHERE digest=?", (jpeg_digest,)).fetchone()
        before = json.loads(row[1]) if row else {}
        if _source_ids(before) - {code}:
            raise ValueError("This JPEG already has a different ShotDeck source.")
        if row and db.execute("SELECT 1 FROM desk.clips WHERE shot=?", (row[0],)).fetchone():
            raise ValueError("This JPEG is already the poster for a Desk clip.")

        still, added = catalog._store(still_metadata, jpeg, shotdeck=True, transaction=db, rollback=rollback)
        catalog._enrich_inbox_shot(db, still["id"], still_metadata, labels)
        payload, media = db.execute("SELECT payload, media FROM shots WHERE id=?", (still["id"],)).fetchone()
        after = json.loads(payload)
        _confirm_provenance(before, after)
        _confirm_jpeg(catalog, media, jpeg)
        imported = int(added)
        enriched = int(not added and after != before)
        return after

    _import_verified_motion(catalog, mp4=mp4, film=film, code=code, source_url=source_url,
                            complete=complete, store_still=store_still)
    return {"imported": imported, "enriched": enriched}
