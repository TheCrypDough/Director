"""Local, offline-first shot library and bounded, restart-safe public-source ingestion."""
from __future__ import annotations

import base64
from contextlib import contextmanager, ExitStack
import errno
import hashlib
import html
import ipaddress
import json
import math
import os
import re
import socket
import sqlite3
import stat
import threading
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from . import browse_index, deck_watch, inbox_options, search_index, shot_lifecycle
from .camera_fields import CAMERA_FIELDS, TITLE_CAMERA_FIELDS, missing_camera_fields, normalize_camera_field
from .reference_privacy import (PRIVATE_SHOTDECK_FIELD, exact_motion_source_id,
                                is_private_shotdeck_reference, retained_shotdeck_source)
from .search import CatalogQuery, annotation_words
from .shotdeck import (INBOX_NAME, PNG_SIGNATURE, RIGHTS_FIELDS, SOURCE_HOME,
                       check_reference_image, custom_inbox_path, exact_source, inbox_location, inbox_status,
                       is_link, reference_metadata, refresh_inbox)

SEED_DIR = Path(__file__).parent / "seeds"
MAX_IMAGE = 16 * 1024 * 1024
USER_AGENT = "Director/0.1 (+https://github.com/TheCrypDough/Director)"
SHOT_FIELDS = ("film", "media_type", "year", "time_period", "director", "cinematographer", "shot_size", "composition",
               "lighting", "time_of_day", "interior_exterior", "location", "aspect_ratio", "genre", "camera_angle", "lens", "camera", "movement")
FIELDS = SHOT_FIELDS + CAMERA_FIELDS
LIST_FIELDS = ("tags", "colors", "shot_type")
BROWSE_FIELDS = SHOT_FIELDS + LIST_FIELDS + ("source_name",)
FACET_OUTPUT_FIELDS = BROWSE_FIELDS + CAMERA_FIELDS
SEARCH_FIELDS = ("title", "description") + FIELDS + LIST_FIELDS
FACET_FIELDS = {**{name: name for name in FIELDS + ("source_name", "shot_type")}, "tag": "tags", "color": "colors"}
DIRECTOR_ORIGINAL = "director_original"
CLIP_FRAME = "clip_frame"
CLIP_FRAME_FIELDS = ("source_clip_id", "source_clip_time_ms", "source_clip_frame_ms")
ORIGINALS_SOURCE = "Director originals"
ORIGINALS_METADATA = "AI-generated with OpenAI ImageGen; cinematic metadata annotated for Director"
COLLECTION_PROVENANCE = {"shotdeck": "shotdeck_reference", "director_originals": DIRECTOR_ORIGINAL}
LEGACY_COMMONS = {"commons-screenshots": "Film screenshots", "commons-stills": "Film stills"}
LEGACY_EDITORIAL = "Original film screen credits or source catalog for credits. Framing, lighting, color and location are Director visual annotations."
SOURCE_TIMECODE_FIELDS = ("source_timecode", "source_timecode_fps")
MEDIA_TYPES = {label.casefold(): label for label in ("Movie", "TV", "Commercial", "Music video")}
UNCLASSIFIED_MEDIA = "Unclassified"
TITLE_FRAME_FILTER_FIELDS = ("camera", "lens", "aspect_ratio", "time_period", "tag") + TITLE_CAMERA_FIELDS
TITLE_FILTER_FIELDS = ("year", "media_type") + TITLE_FRAME_FILTER_FIELDS


def now():
    return datetime.now(timezone.utc).isoformat()


def clean(value, limit=4000):
    return html.unescape(re.sub(r"<[^>]*>", "", str(value or "")))[:limit].strip()


def source_timecode_metadata(payload, existing=None):
    """Store a displayed source position independent of any imported clip timeline."""
    existing = {} if existing is None else existing
    timecode = payload.get("source_timecode", existing.get("source_timecode"))
    timecode = "" if timecode is None else timecode
    if not isinstance(timecode, str):
        raise ValueError("Source timecode must be text.")
    timecode = timecode.strip()
    match = re.fullmatch(r"[0-9]{2}:[0-5][0-9]:[0-5][0-9](?::([0-9]{2}))?", timecode)
    if timecode and match is None:
        raise ValueError("Use HH:MM:SS or non-drop-frame HH:MM:SS:FF for source timecode.")

    frame = match[1] if match else None
    rate = payload.get("source_timecode_fps", existing.get("source_timecode_fps") if frame is not None else None)
    if isinstance(rate, str):
        rate = rate.strip()
        if re.fullmatch(r"[0-9]{1,3}", rate):
            rate = int(rate)
    if frame is None:
        if rate not in (None, ""):
            raise ValueError("A nominal frame rate requires an HH:MM:SS:FF source timecode.")
        return {"source_timecode": timecode} if timecode else {}
    if type(rate) is not int or not 1 <= rate <= 100:
        raise ValueError("Enter a whole-number nominal frame rate from 1 to 100 for source timecode with frames.")
    if int(frame) >= rate:
        raise ValueError("The source timecode frame number must be smaller than its nominal frame rate.")
    return {"source_timecode": timecode, "source_timecode_fps": rate}


def _source_timecode_seconds(timecode, nominal_fps):
    try:
        metadata = source_timecode_metadata({"source_timecode": timecode, "source_timecode_fps": nominal_fps})
    except ValueError:
        return None
    if not metadata:
        return None
    hours, minutes, seconds, *frames = map(int, metadata["source_timecode"].split(":"))
    position = (hours * 60 + minutes) * 60 + seconds
    if frames:
        position += frames[0] / metadata["source_timecode_fps"]
    return position


def list_metadata(key, values):
    if isinstance(values, str):
        values = values.split(",")
    if not isinstance(values, list):
        raise ValueError(key + " must be an array or comma-separated text.")
    cleaned = (clean(value, 80) for value in values)
    return list(dict.fromkeys(value for value in cleaned if value))[:40]


def media_type_metadata(value, *, strict=False):
    if value is None:
        return ""
    key = value.strip().casefold() if isinstance(value, str) else None
    if key in MEDIA_TYPES or key == "":
        return MEDIA_TYPES.get(key, "")
    if strict:
        raise ValueError("Media type must be Movie, TV, Commercial, Music video, or blank.")
    return ""


def visible_shot(shot):
    shot.pop("lifecycle_state", None)
    shot.pop("lifecycle_at", None)
    shot.setdefault("shot_type", [])
    shot["media_type"] = media_type_metadata(shot.get("media_type"))
    for field in CAMERA_FIELDS:
        shot[field] = normalize_camera_field(field, shot.get(field))
    if shot.get("provenance_kind") == "shotdeck_reference":
        shot["subject_title"] = shot["title"]
        if shot["shot_size"]:
            shot["title"] = shot["shot_size"] + " · " + shot["title"]
    elif is_private_shotdeck_reference(shot):
        shot[PRIVATE_SHOTDECK_FIELD] = True
    return shot


def facet_values(shot, field, *, indexing=False):
    if field in LIST_FIELDS:
        return shot.get(field, [])
    if field == "media_type":
        return [shot["media_type"] or UNCLASSIFIED_MEDIA]
    if field == "shot_size" and not indexing:
        return [shot.get(field) or browse_index.MISSING_SIZE]
    if field in CAMERA_FIELDS:
        return [normalize_camera_field(field, shot.get(field))]
    return [shot.get(field)]


def browse_projection(raw):
    shot = visible_shot(json.loads(raw))
    terms = {}
    for field in BROWSE_FIELDS:
        for position, value in enumerate(facet_values(shot, field, indexing=True)):
            if value:
                key = (field, str(value))
                amount, first_position = terms.get(key, (0, position))
                terms[key] = (amount + 1, first_position)
    return shot.get("provenance_kind"), terms


def search_projection(raw):
    shot = visible_shot(json.loads(raw))
    return search_index.document(token for field in SEARCH_FIELDS
                                 for tokens in annotation_words(shot, field) for token in tokens)


def browse_summary(db, provenance):
    facets = {field: [] for field in FACET_OUTPUT_FIELDS}
    for field, value, amount, _, _ in browse_index.rows(db, provenance):
        facets[field].append({"value": value, "count": amount})
    for values in facets.values():
        values.sort(key=lambda choice: choice["value"].casefold())
    total = browse_index.count(db, provenance)
    sizes = facets["shot_size"]
    missing = total - sum(choice["count"] for choice in sizes)
    if missing > 0:
        # Keep blank sizes out of the stored metadata and the searchable text.
        for choice in sizes:
            if choice["value"] == browse_index.MISSING_SIZE:
                choice["count"] += missing
                break
        else:
            sizes.insert(0, {"value": browse_index.MISSING_SIZE, "count": missing})
    return total, facets


def search_scope(params):
    selected_ids = set(str(params["ids"]).split(",")) if "ids" in params else None
    chosen_facets = {}
    for key, field in FACET_FIELDS.items():
        value = params.get(key, "")
        values = value if isinstance(value, (list, tuple)) else (value,)
        chosen = {value.strip().casefold() for value in values if isinstance(value, str) and value.strip()}
        if chosen:
            chosen_facets[field] = chosen
    try:
        page = max(1, int(params.get("page", 1)))
        page_size = max(1, min(100, int(params.get("page_size", params.get("limit", 36)))))
    except (ValueError, TypeError):
        raise ValueError("Page and page_size must be numbers.")
    return selected_ids, chosen_facets, page, page_size


def image_extension(data):
    if data.startswith(PNG_SIGNATURE):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Use a PNG, JPEG, or WebP still image.")


def store_media(destination, data, rollback=None):
    if destination.exists():
        if destination.stat().st_size != len(data) or destination.read_bytes() != data:
            raise ValueError("Existing media does not match its image identity.")
        return
    fd, staged = tempfile.mkstemp(dir=destination.parent, prefix=".new-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        try:
            if os.name == "nt":
                os.rename(staged, destination)  # Windows rename refuses an occupied target.
            else:
                os.link(staged, destination)
        except FileExistsError:
            if destination.stat().st_size != len(data) or destination.read_bytes() != data:
                raise ValueError("Existing media does not match its image identity.") from None
            return
        if rollback is not None:
            rollback.callback(destination.unlink, missing_ok=True)
    finally:
        Path(staged).unlink(missing_ok=True)


def is_old_default(source):
    if source.get("owner_configured") or source.get("url"):
        return False
    sid = source.get("id")
    if sid == "director-film-editions":
        return source.get("kind") == "editions"
    return sid in LEGACY_COMMONS and source.get("kind") == "commons" and source.get("category") == LEGACY_COMMONS[sid]


def https_address(url):
    parts = urllib.parse.urlsplit(str(url))
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("Sources and remote images require a public HTTPS URL without credentials.")
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ValueError("Private and local network source addresses are not supported.")
    return parts


def public_url(url):
    """Feeds are public HTTPS only, including redirect destinations."""
    parts = https_address(url)
    addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Private and local network source addresses are not supported.")
    return str(url)


class PublicRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, feed_host=None):
        self.feed_host = feed_host

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.feed_host and urllib.parse.urlsplit(newurl).hostname != self.feed_host:
            raise ValueError("Feed redirects must stay on the configured source host.")
        public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class SyncLease:
    """A process-owned OS lock shared by app schedulers and one-shot CLI runs."""
    def __init__(self, directory):
        self.path = Path(directory) / "catalog-sync.lock"
        self.stream = None

    def acquire(self):
        stream = os.fdopen(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600), "r+b")
        try:
            if os.name == "nt":
                import msvcrt
                # Windows permits locking a byte beyond the end of an empty file.
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            return False
        self.stream = stream
        return True

    def release(self):
        if self.stream is not None:
            stream, self.stream = self.stream, None
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()


class SourceChanged(Exception):
    """An owner changed this source while its current request was in flight."""


class Catalog:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir = self.data_dir / "media"
        self.media_dir.mkdir(exist_ok=True)
        self.db_path = self.data_dir / "catalog.sqlite3"
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._sync_lease = SyncLease(self.data_dir)
        self._stop = threading.Event()
        self._thread = None
        self._search_index_enabled = False
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS shots (id TEXT PRIMARY KEY, digest TEXT UNIQUE,
                    origin TEXT UNIQUE, payload TEXT NOT NULL, media TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS shots_provenance ON shots(json_extract(payload, '$.provenance_kind'));
                CREATE INDEX IF NOT EXISTS shots_shotdeck_id ON shots(json_extract(payload, '$.shotdeck_id'))
                    WHERE json_extract(payload, '$.provenance_kind')='shotdeck_reference'
                      AND json_extract(payload, '$.shotdeck_id') IS NOT NULL;
                CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS shot_origins (origin TEXT PRIMARY KEY, shot TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS retired_catalog_shots (id TEXT PRIMARY KEY);
                CREATE VIEW IF NOT EXISTS active_catalog_shots AS
                    SELECT rowid AS library_order, * FROM shots WHERE id NOT IN (SELECT id FROM retired_catalog_shots);
                CREATE TABLE IF NOT EXISTS shotdeck_inbox (
                    name TEXT PRIMARY KEY, signature TEXT NOT NULL, checked REAL NOT NULL,
                    failures INTEGER NOT NULL, retry_at REAL NOT NULL, error TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS shotdeck_inbox_status (id INTEGER PRIMARY KEY, error TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS shotdeck_inbox_settings (
                    id INTEGER PRIMARY KEY CHECK (id=1), folder TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            inbox_options.initialize(db)
            deck_watch.initialize(db)
            shot_lifecycle.initialize(db)
            inbox, custom = inbox_location(self, db)
            if not custom:
                try:
                    inbox.mkdir(exist_ok=True)
                except OSError as error:
                    db.execute("INSERT OR REPLACE INTO shotdeck_inbox_status VALUES (1,?)", (error.strerror or "Inbox unavailable",))
            self._retire_legacy_defaults(db)
            browse_index.initialize(db, browse_projection)
            self._search_index_enabled = search_index.initialize(db, search_projection)

    def _retire_legacy_defaults(self, db):
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        sources = [json.loads(raw) for raw, in db.execute("SELECT payload FROM sources")]
        old_commons = False
        custom_commons = False
        for source in sources:
            if is_old_default(source):
                old_commons |= source.get("kind") == "commons"
                if not source.get("retired_default") or source.get("enabled"):
                    source.update(retired_default=True, enabled=False, status="Retired",
                                  config_revision=source.get("config_revision", 0) + 1)
                    self._write_source(db, source)
            elif source.get("kind") == "commons":
                custom_commons = True

        # The old release didn't store source IDs on downloaded frames. If a custom
        # Commons feed also existed, protect ambiguous items from that workspace.
        commons = old_commons and not custom_commons
        db.execute("""INSERT OR IGNORE INTO retired_catalog_shots
            SELECT id FROM shots WHERE
                COALESCE(json_extract(payload,'$.provenance_kind'),'') NOT IN ('personal_import','shotdeck_reference','director_original')
                AND NOT COALESCE(json_extract(payload,'$.owner_retained'),0)
                AND json_extract(payload,'$.metadata_edited_at') IS NULL
                AND (media LIKE 'seed:%'
                  OR json_extract(payload,'$.collection') IN ('bundled/early-color.zip','bundled/silent-classics.zip')
                  OR (json_extract(payload,'$.collection') IN ('workspace/sound-cinema.zip','workspace/a-star-is-born.zip')
                      AND json_extract(payload,'$.metadata_origin')=?)
                  OR (json_extract(payload,'$.collection')='workspace/rea-observed.zip'
                      AND json_extract(payload,'$.metadata_origin') LIKE 'REA observed image URL in ev_%'
                      AND json_extract(payload,'$.source_name')='Library of Congress · National Film Registry')
                  OR (origin GLOB 'commons:[0-9]*' AND substr(origin,9) NOT GLOB '*[^0-9]*'
                      AND ((? AND json_extract(payload,'$.source_id') IS NULL) OR
                        json_extract(payload,'$.source_id') IN (
                          SELECT id FROM sources WHERE json_extract(payload,'$.retired_default')=1
                            AND json_extract(payload,'$.kind')='commons'))
                      AND json_extract(payload,'$.source_name')='Wikimedia Commons'
                      AND json_extract(payload,'$.metadata_origin')='Wikimedia file metadata; cinematic tags unreviewed'))
            """, (LEGACY_EDITORIAL, commons))
        db.execute("""DELETE FROM retired_catalog_shots WHERE id IN (
            SELECT id FROM shots WHERE json_extract(payload,'$.metadata_edited_at') IS NOT NULL
                OR json_extract(payload,'$.owner_retained')=1
                OR json_extract(payload,'$.provenance_kind') IN ('personal_import','shotdeck_reference','director_original'))""")
        for sid, digest, media in db.execute("SELECT id,digest,media FROM shots WHERE media LIKE 'seed:%'").fetchall():
            if not re.fullmatch(r"shot-[0-9a-f]{20}", sid):
                continue
            source, data = self._legacy_seed(media[5:], digest)
            if source:
                destination = self.media_dir / (sid + ".jpg")
                try:
                    store_media(destination, data)
                except (OSError, ValueError):
                    # Preserve conflicting owner files and the original lookup for a later recovery.
                    continue
                db.execute("UPDATE shots SET media=? WHERE id=?", (destination.name, sid))

    def _legacy_seed(self, name, digest, *, regular_only=False):
        if re.fullmatch(r"[\w .-]+\.jpe?g", name, re.I):
            for folder in (self.data_dir / "legacy-seeds", SEED_DIR):
                path = folder / name
                try:
                    info = path.lstat() if regular_only else path.stat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_IMAGE:
                        continue
                    if regular_only and (is_link(info) or is_link(folder.lstat())):
                        continue
                    with path.open("rb") as source:
                        data = source.read(MAX_IMAGE + 1)
                except OSError:
                    continue
                if len(data) <= MAX_IMAGE and hashlib.sha256(data).hexdigest() == digest:
                    return path, data
        return None, None

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=20)
        db.execute("PRAGMA busy_timeout=20000")
        try:
            with db:
                yield db
                if db.in_transaction and db.total_changes:
                    browse_index.flush(db, browse_projection)
                    if self._search_index_enabled:
                        search_index.flush(db, search_projection)
        finally:
            db.close()

    @contextmanager
    def _media_transaction(self, transaction, rollback):
        if transaction is not None:
            yield transaction, rollback
            return
        with ExitStack() as files:
            with self._db() as db:
                yield db, files
            files.pop_all()

    def _enrich_shotdeck(self, db, shot, source, labels=None):
        if (shot.get("source_url") not in (None, "", SOURCE_HOME, source["source_url"])
                or shot.get("shotdeck_id") not in (None, "", source["shotdeck_id"])):
            raise ValueError("This still already has a different ShotDeck source.")
        updates = {key: value for key, value in source.items() if shot.get(key) != value}
        if updates:
            provenance = shot.get("original_provenance")
            if not isinstance(provenance, dict):
                provenance = {key: shot.get(key, "") for key in RIGHTS_FIELDS}
            updates["original_provenance"] = dict(provenance, source_url=source["source_url"])
        if labels and not shot.get("metadata_edited_at"):
            updates.update(missing_camera_fields(labels, shot))
            for key, value in labels.items():
                if key in CAMERA_FIELDS or shot.get(key) or (key in SOURCE_TIMECODE_FIELDS and shot.get("source_timecode")):
                    continue
                if key in LIST_FIELDS:
                    value = list_metadata(key, value)
                elif key not in SOURCE_TIMECODE_FIELDS:
                    value = clean(value, 4000 if key == "description" else 300)
                updates[key] = value
        if updates:
            shot.update(updates)
            db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), shot["id"]))
        return bool(updates)

    def _enrich_inbox_shot(self, db, sid, metadata, labels):
        raw, digest = db.execute("SELECT payload,digest FROM shots WHERE id=?", (sid,)).fetchone()
        return self._enrich_shotdeck(db, json.loads(raw), exact_source(metadata, digest, kind="image"), labels)

    @staticmethod
    def _restrict_clip_frames(db, clip_id):
        db.execute("""UPDATE shots SET payload=json_set(payload, '$.private_shotdeck_reference', json('true'))
            WHERE json_extract(payload, '$.provenance_kind')=?
              AND json_extract(payload, '$.source_clip_id')=?
              AND json_extract(payload, '$.private_shotdeck_reference') IS NOT 1""", (CLIP_FRAME, clip_id))

    def _store(self, payload, data, source=None, *, shotdeck=False, user_import=False, transaction=None,
               rollback=None, capture=None):
        if not isinstance(payload, dict):
            raise ValueError("A shot must be a JSON object.")
        if len(data) > MAX_IMAGE:
            raise ValueError("Images must be 16 MB or smaller.")
        extension = image_extension(data)
        digest = hashlib.sha256(data).hexdigest()
        private_shotdeck = user_import and not shotdeck and is_private_shotdeck_reference(payload)
        private_history = retained_shotdeck_source(payload) if private_shotdeck else None
        if private_history:
            private_history = {key: clean(private_history.get(key), 2000) for key in RIGHTS_FIELDS}
        original = (user_import and not source and not private_shotdeck
                    and payload.get("provenance_kind") == DIRECTOR_ORIGINAL)
        if original:
            payload = dict(payload, source_name=ORIGINALS_SOURCE, metadata_origin=ORIGINALS_METADATA)
        shotdeck_source = {}
        if shotdeck:
            shotdeck_source = exact_source(payload, digest, kind="PNG" if extension == ".png" else "JPEG")
            payload = reference_metadata(payload)
            payload.update(shotdeck_source)
            inspect_framing = not user_import and not clean(payload.get("shot_size"), 300)
            detected = check_reference_image(data, extension, payload["original_filename"] if inspect_framing else None)
            if detected:
                payload["shot_size"] = detected
                payload["metadata_origin"] = (
                    "Shot type from an explicit filename or embedded JPEG metadata label in the imported deck."
                    if extension == ".jpg" else "Shot type from an explicit filename label in the imported deck."
                )
        media_type = media_type_metadata(payload.get("media_type"), strict=source is None)
        camera = {name: normalize_camera_field(name, payload.get(name), strict=source is None)
                  for name in CAMERA_FIELDS}
        timecode = source_timecode_metadata(payload) if user_import else {}
        if source and source["kind"] == "json":
            # A publisher may use unsupported timecode notation. Keep the frame
            # without inventing a playback position or blocking the next shot.
            try:
                timecode = source_timecode_metadata(payload)
            except ValueError:
                timecode = {}
        origin = None if shotdeck else (str(payload.get("origin") or payload.get("image_url") or "")[:2000] or None)
        with self._lock, self._media_transaction(transaction, rollback) as (db, rollback):
            # Serialize lookup + insert across Catalog instances/processes too.
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            current = self._source_current(db, source) if source else None
            existing = db.execute("""
                SELECT payload,digest,media FROM shots WHERE id=COALESCE(
                    (SELECT id FROM shots WHERE origin=?),
                    (SELECT shot FROM shot_origins WHERE origin=?),
                    (SELECT id FROM shots WHERE digest=?))
            """, (origin, origin, digest)).fetchone()
            if existing:
                shot = json.loads(existing[0])
                if capture and (shot.get("provenance_kind") != CLIP_FRAME
                                or shot.get("source_clip_id") != capture["source_clip_id"]):
                    raise ValueError("This clip frame conflicts with an existing library record.")
                if origin:
                    db.execute('INSERT OR IGNORE INTO shot_origins VALUES (?,?)', (origin, shot['id']))
                if existing[1] == digest and (existing[2].startswith("seed:") or not (self.media_dir / existing[2]).is_file()):
                    media = "shot-" + digest[:20] + extension
                    store_media(self.media_dir / media, data, rollback)
                    db.execute("UPDATE shots SET media=? WHERE id=?", (media, shot["id"]))
                if (user_import or shotdeck) and existing[1] == digest:
                    retired = db.execute("DELETE FROM retired_catalog_shots WHERE id=?", (shot["id"],)).rowcount
                    if retired:
                        shot["owner_retained"] = True
                    restored_metadata = {}
                    if private_shotdeck and not is_private_shotdeck_reference(shot):
                        restored_metadata[PRIVATE_SHOTDECK_FIELD] = True
                    if private_history:
                        previous = retained_shotdeck_source(shot)
                        previous_id = exact_motion_source_id(shot)
                        supplied_id = exact_motion_source_id({"original_provenance": private_history})
                        if previous_id and supplied_id and previous_id != supplied_id:
                            raise ValueError("This motion clip already has a different ShotDeck source.")
                        if not previous or (supplied_id and not previous_id):
                            original_rights = shot.get("original_provenance")
                            if original_rights and not shot.get("prior_provenance"):
                                restored_metadata["prior_provenance"] = original_rights
                            restored_metadata["original_provenance"] = private_history
                            if supplied_id and not shot.get("source_url"):
                                restored_metadata["source_url"] = private_history["source_url"]
                    if user_import and not shot.get("metadata_edited_at"):
                        if media_type and not shot.get("media_type"):
                            restored_metadata["media_type"] = media_type
                        if not shot.get("source_timecode"):
                            restored_metadata.update(timecode)
                    restored_metadata.update(missing_camera_fields(camera, shot))
                    if retired or restored_metadata:
                        shot.update(restored_metadata)
                        db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), shot["id"]))
                        if private_shotdeck:
                            self._restrict_clip_frames(db, shot["id"])
                if shotdeck and shot.get("provenance_kind") != "shotdeck_reference":
                    # Keep existing board pins, descriptive edits and the earlier credit record.
                    shot["prior_provenance"] = dict(shot.get("original_provenance", {}))
                    shot["prior_provenance"]["provenance_kind"] = shot.get("provenance_kind", "personal_import")
                    shot.update({key: payload[key] for key in RIGHTS_FIELDS})
                    shot.update(provenance_kind="shotdeck_reference", original_sha256=digest,
                                original_filename=payload["original_filename"], **shotdeck_source)
                    shot["original_provenance"] = {key: shot[key] for key in RIGHTS_FIELDS}
                    for key in ("film", "year", "shot_size"):
                        if not shot.get(key) and not shot.get("metadata_edited_at"):
                            shot[key] = clean(payload.get(key), 300)
                    if media_type and not shot.get("media_type") and not shot.get("metadata_edited_at"):
                        shot["media_type"] = media_type
                    if not shot.get("shot_type") and not shot.get("metadata_edited_at"):
                        shot["shot_type"] = list_metadata("shot_type", payload.get("shot_type", []))
                    if not shot.get("title") or shot["title"] == "Untitled still":
                        shot["title"] = clean(payload.get("title"), 300) or shot["original_filename"]
                    db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), shot["id"]))
                    self._restrict_clip_frames(db, shot["id"])
                    return visible_shot(shot), True
                if shotdeck_source:
                    self._enrich_shotdeck(db, shot, shotdeck_source)
                if (original and existing[1] == digest and shot.get("provenance_kind") == "personal_import"
                        and not is_private_shotdeck_reference(shot)):
                    shot["prior_provenance"] = dict(shot.get("original_provenance", {}), provenance_kind="personal_import")
                    shot.update(provenance_kind=DIRECTOR_ORIGINAL, source_name=ORIGINALS_SOURCE,
                                metadata_origin=ORIGINALS_METADATA)
                    shot["original_provenance"] = {key: shot.get(key, "") for key in RIGHTS_FIELDS}
                    db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), shot["id"]))
                return visible_shot(shot), False
            sid = "shot-" + digest[:20]
            shot = {key: clean(payload.get(key), 300) for key in SHOT_FIELDS}
            shot.update(camera)
            shot["media_type"] = media_type
            for key in LIST_FIELDS:
                shot[key] = list_metadata(key, payload.get(key, []))
            shot.update(id=sid, title=clean(payload.get("title"), 300) or "Untitled still",
                        description=clean(payload.get("description")),
                        source_name=clean(payload.get("source_name"), 300) or "Personal import",
                        source_url=clean(payload.get("source_url"), 2000),
                        license=clean(payload.get("license"), 300) or "Personal reference — rights retained by owner",
                        license_url=clean(payload.get("license_url"), 2000),
                        attribution=clean(payload.get("attribution"), 2000),
                        added_at=now(), thumbnail_url="/media/" + sid,
                        image_url="/media/" + sid, metadata_origin=clean(payload.get("metadata_origin"), 300) or "User supplied",
                        provenance_kind="licensed_source" if source else "personal_import")
            if source:
                shot["source_id"] = source["id"]
            if original:
                shot["provenance_kind"] = DIRECTOR_ORIGINAL
            if shotdeck:
                shot.update(provenance_kind="shotdeck_reference", original_sha256=digest,
                            original_filename=payload["original_filename"], **shotdeck_source)
            if private_shotdeck:
                shot[PRIVATE_SHOTDECK_FIELD] = True
            shot.update(timecode)
            shot["original_provenance"] = private_history or {key: shot[key] for key in RIGHTS_FIELDS}
            if capture:
                shot.update(capture, provenance_kind=CLIP_FRAME)
            media = sid + extension
            store_media(self.media_dir / media, data, rollback)
            db.execute("INSERT INTO shots VALUES (?,?,?,?,?)", (sid, digest, origin, json.dumps(shot), media))
            if origin:
                db.execute('INSERT OR IGNORE INTO shot_origins VALUES (?,?)', (origin, sid))
            if current is not None:
                current["imported"] = current.get("imported", 0) + 1
                self._write_source(db, current)
            return visible_shot(shot), True

    def import_shot(self, payload: dict):
        encoded = payload.get("image_base64") or payload.get("data_url") or ""
        if not isinstance(encoded, str) or len(encoded) > (MAX_IMAGE * 4 // 3 + 4096):
            raise ValueError("Provide an image_base64 or data_url image, up to 16 MB.")
        if encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[-1]
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("The image data is not valid base64.") from exc
        restricted = payload.get("provenance_kind") == "shotdeck_reference"
        if restricted:
            subject = clean(payload.get("subject_title") or payload.get("title"), 300)
            framing = clean(payload.get("shot_size"), 300)
            if framing and "subject_title" not in payload:
                subject = subject.removeprefix(framing + " · ")
            payload = dict(payload, title=subject or payload.get("original_filename") or "ShotDeck reference")
        shot, _ = self._store(payload, data, shotdeck=restricted, user_import=True)
        return shot

    def get(self, sid):
        with self._db() as db:
            row = db.execute("""SELECT shots.payload, lifecycle.state, lifecycle.changed_at
                FROM shots LEFT JOIN shot_lifecycle AS lifecycle USING (id)
                WHERE shots.id=?""", (sid,)).fetchone()
        return shot_lifecycle.with_state(visible_shot(json.loads(row[0])), row[1], row[2]) if row else None

    def active_shots(self, ids):
        with self._db() as db:
            return [visible_shot(json.loads(raw)) for raw, in db.execute("""SELECT s.payload
                FROM json_each(?) AS requested CROSS JOIN active_catalog_shots AS s ON s.id=requested.value
                ORDER BY s.library_order DESC""", (json.dumps(ids),))]

    def count(self, collection=None):
        return self.library_size(collection)["count"]

    def library_size(self, collection=None, *, motion_availability=None):
        provenance = self._collection_provenance(collection)
        with self._db() as db:
            browse_index.snapshot(db, browse_projection)
            result = {"count": browse_index.count(db, provenance)}
            if provenance is None or (motion_availability is not None and provenance != DIRECTOR_ORIGINAL):
                result["shotdeck_revision"] = browse_index.shotdeck_revision(db)
            if motion_availability is not None:
                _, _, result["motion_revision"] = motion_availability(db, provenance)
            return result

    def shotdeck_count(self):
        return self.count("shotdeck")

    def shotdeck_status(self):
        with self._db() as db:
            browse_index.snapshot(db, browse_projection)
            return dict(total=browse_index.count(db, COLLECTION_PROVENANCE["shotdeck"]),
                        revision=browse_index.shotdeck_revision(db))

    def set_shot_lifecycle(self, params):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            return shot_lifecycle.transition(db, params, now())

    def shot_lifecycle_page(self, params):
        with self._db() as db:
            db.execute("BEGIN")
            return shot_lifecycle.page(db, params, visible_shot)

    def attach_shot_link(self, params):
        """Bind an individually reviewed deck still to a shot address, once."""
        sid = params.get("id")
        if (params.keys() != {"id", "original_sha256", "source_url", "confirmed"}
                or params["confirmed"] is not True or not isinstance(sid, str)):
            raise ValueError("Confirm that the link shows this exact still.")
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload,digest,media FROM active_catalog_shots WHERE id=?", (sid,)).fetchone()
            if not row:
                raise ValueError("Choose a ShotDeck still in the active library.")
            raw, digest, name = row
            shot = json.loads(raw)
            if (shot.get("provenance_kind") != "shotdeck_reference" or shot.get("original_sha256") != digest
                    or name not in (sid + ".jpg", sid + ".png") or Path(name).name != name):
                raise ValueError("Only an original ShotDeck still can receive a shot link.")
            source = exact_source(params, digest, kind="image")
            if not source:
                raise ValueError("Enter a link to an individual shot.")
            duplicate = db.execute("""SELECT id FROM shots WHERE id<>?
                AND json_extract(payload, '$.provenance_kind')='shotdeck_reference'
                AND json_extract(payload, '$.shotdeck_id')=? LIMIT 1""", (sid, source["shotdeck_id"])).fetchone()
            if duplicate:
                raise ValueError("This link already belongs to another still. Check the library, Archive and Trash.")
            path = self.media_dir / name
            try:
                info = path.lstat()
                if is_link(self.media_dir.lstat()) or is_link(info) or not stat.S_ISREG(info.st_mode):
                    raise ValueError("The original image must be a regular file in this workspace.")
                with path.open("rb") as stream:
                    data = stream.read(MAX_IMAGE + 1)
            except OSError as exc:
                raise ValueError("Restore the original image before attaching a link.") from exc
            if len(data) > MAX_IMAGE or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("The local image no longer matches the imported original.")
            check_reference_image(data, path.suffix)
            self._enrich_shotdeck(db, shot, source)
            return visible_shot(shot)

    def update_shot(self, sid, payload):
        """Edit local descriptive metadata without rewriting provider provenance/media."""
        if not isinstance(payload, dict):
            raise ValueError("Shot metadata must be an object.")
        rights_fields = RIGHTS_FIELDS
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT shots.payload, shots.origin, lifecycle.state, lifecycle.changed_at
                FROM shots LEFT JOIN shot_lifecycle AS lifecycle USING (id)
                WHERE shots.id=?""", (sid,)).fetchone()
            if row is None:
                raise KeyError("Shot not found.")
            shot = json.loads(row[0])
            # Older saved libraries predate provenance_kind. A retained source
            # identity makes those rows conservatively immutable as well.
            sourced = (shot.get("provenance_kind") in {"shotdeck_reference", "licensed_source", DIRECTOR_ORIGINAL, CLIP_FRAME}
                       or ("provenance_kind" not in shot and bool(row[1])))
            rights_locked = sourced or is_private_shotdeck_reference(shot)
            immutable = ("id", "image_url", "thumbnail_url", "added_at", "provenance_kind", "original_provenance",
                         "original_sha256", "original_filename", "prior_provenance", "shotdeck_id",
                         PRIVATE_SHOTDECK_FIELD, *CLIP_FRAME_FIELDS)
            for key in immutable + (rights_fields if rights_locked else ()):
                if key in payload and payload[key] != shot.get(key):
                    raise ValueError("Original source licensing, credit, provenance and image identity are read-only.")
            if shot.get("provenance_kind") == "shotdeck_reference" and ("title" in payload or "subject_title" in payload):
                subject = clean(payload.get("subject_title", payload.get("title")), 300)
                if "subject_title" not in payload and shot["shot_size"]:
                    subject = subject.removeprefix(shot["shot_size"] + " · ")
                payload = dict(payload, title=subject)
            for key in SHOT_FIELDS + ("title", "description") + (() if rights_locked else rights_fields):
                if key in payload:
                    shot[key] = (media_type_metadata(payload[key], strict=True) if key == "media_type" else
                                 clean(payload[key], 4000 if key == "description" else 2000 if key in rights_fields else 300))
            for key in CAMERA_FIELDS:
                if key in payload:
                    shot[key] = normalize_camera_field(key, payload[key], strict=True)
            for key in LIST_FIELDS:
                if key in payload:
                    shot[key] = list_metadata(key, payload[key])
            if any(key in payload for key in SOURCE_TIMECODE_FIELDS):
                timecode = source_timecode_metadata(payload, shot)
                for key in SOURCE_TIMECODE_FIELDS:
                    shot.pop(key, None)
                shot.update(timecode)
            if not shot.get("title"):
                shot["title"] = "Untitled still"
            shot.setdefault("original_provenance", {key: shot.get(key, "") for key in rights_fields})
            shot.setdefault("provenance_kind", "licensed_source" if sourced else "personal_import")
            shot["metadata_edited_at"] = now()
            db.execute("DELETE FROM retired_catalog_shots WHERE id=?", (sid,))
            db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), sid))
            if not rights_locked and is_private_shotdeck_reference(shot):
                self._restrict_clip_frames(db, sid)
            return shot_lifecycle.with_state(visible_shot(shot), row[2], row[3])

    def media_path(self, sid):
        with self._db() as db:
            row = db.execute("SELECT media,digest FROM shots WHERE id=?", (sid,)).fetchone()
        if not row:
            return None
        name = row[0]
        if name.startswith("seed:"):
            return self._legacy_seed(name[5:], row[1])[0]
        path = self.media_dir / name
        return path if path.is_file() else None

    @staticmethod
    def _collection_provenance(collection):
        return COLLECTION_PROVENANCE.get(collection) if isinstance(collection, str) else None

    @classmethod
    def _collection_filter(cls, collection):
        provenance = cls._collection_provenance(collection)
        return (" WHERE json_extract(payload, '$.provenance_kind') = ?", (provenance,)) if provenance else ("", ())

    @staticmethod
    def _browse_revision(db, provenance):
        if provenance == DIRECTOR_ORIGINAL:
            return {}
        return {"shotdeck_revision": browse_index.shotdeck_revision(db)}

    def shotdeck_releases(self, film_keys):
        """Group active subscriber stills by the same film and year facets used in the library."""
        releases = {}
        if not film_keys:
            return releases
        with self._db() as db:
            browse_index.snapshot(db, browse_projection)
            matches, args = browse_index.candidate_orders(
                db, COLLECTION_PROVENANCE["shotdeck"], {"film": film_keys}, None)
            for film, year, media_type, sid in db.execute(f"""
                    WITH matches AS ({matches})
                    SELECT json_extract(s.payload, '$.film'), json_extract(s.payload, '$.year'),
                           json_extract(s.payload, '$.media_type'), s.id
                    FROM matches CROSS JOIN shots AS s ON s.rowid=matches.library_order
                    ORDER BY s.rowid DESC""", args):
                editions = releases.setdefault(film.casefold(), {})
                release = editions.setdefault(year or "", {
                    "cover": sid, "count": 0, "film": film, "year": year or "", "types": set()})
                release["count"] += 1
                if kind := media_type_metadata(media_type):
                    release["types"].add(kind)
        return releases

    def titles(self, collection=None, *, filters=None, include_facets=False):
        where, args = self._collection_filter(collection)
        _, chosen_facets, _, _ = search_scope(filters or {})
        available_facets = {key: set() for key in TITLE_FILTER_FIELDS} if include_facets else {}
        groups = {}

        def summary(shot, order):
            entry = {"cover": shot.get("thumbnail_url", ""), "count": 0, "recent_order": order,
                     "year": "", "directors": [], "cinematographers": [], "genres": []}
            if include_facets:
                entry["cover_size"] = str(shot.get("shot_size") or "")
            return entry

        def accumulate(entry, shot):
            entry["count"] += 1
            entry["year"] = entry["year"] or shot.get("year", "")
            for source, target in (("director", "directors"), ("cinematographer", "cinematographers"), ("genre", "genres")):
                value = shot.get(source)
                if value and value not in entry[target] and len(entry[target]) < 12:
                    entry[target].append(value)

        with self._db() as db:
            query = "SELECT payload, library_order FROM active_catalog_shots" + where + " ORDER BY library_order DESC"
            for raw, order in db.execute(query, args):
                shot = json.loads(raw)
                title = shot.get("film")
                if not title:
                    continue
                shot["media_type"] = media_type_metadata(shot.get("media_type"))
                for key, values in available_facets.items():
                    values.update(str(value) for value in facet_values(shot, FACET_FIELDS[key]) if value)
                if any(chosen.isdisjoint(str(value).casefold() for value in facet_values(shot, field) if value)
                       for field, chosen in chosen_facets.items()):
                    continue
                media_type = shot["media_type"] or UNCLASSIFIED_MEDIA
                entry = groups.setdefault(title.casefold(), dict(summary(shot, order), title=title, by_media_type={}))
                variant = entry["by_media_type"].setdefault(media_type, summary(shot, order))
                accumulate(entry, shot)
                accumulate(variant, shot)
        result = {"titles": list(groups.values())}
        if include_facets:
            result["facets"] = {key: sorted(values, key=lambda value: (value.casefold(), value))
                                for key, values in available_facets.items()}
        return result

    def search(self, params: dict, *, motion_availability=None):
        collection = params.get("collection")
        provenance = self._collection_provenance(collection)
        where, args = self._collection_filter(collection)
        newest_sql = "SELECT payload FROM active_catalog_shots" + where + " ORDER BY library_order DESC"
        query = CatalogQuery(str(params.get("q", "")))
        selected_ids, chosen_facets, page, page_size = search_scope(params)
        offset = (page - 1) * page_size
        sort = params.get("sort", "relevance" if query else "newest")
        shuffle_seed = None
        if sort == "random":
            seed = params.get("seed")
            shuffle_seed = bytes(8)
            if isinstance(seed, str) and re.fullmatch("[0-9a-f]{16}", seed):
                shuffle_seed = bytes.fromhex(seed)
        shot_time_key = _source_timecode_seconds if sort == "shot_time" else None
        browse = not query and sort in ("newest", "relevance", "random", "shot_time")
        with self._db() as db:
            browse_index.snapshot(db, browse_projection)
            orders = None if browse else self._search_candidate_orders(db, query)
            library_total, facets = browse_summary(db, provenance)
            revision = self._browse_revision(db, provenance)
            clip_urls = {}
            if motion_availability is not None:
                eligible, clip_urls, revision["motion_revision"] = motion_availability(db, provenance)
                selected_ids = eligible if selected_ids is None else selected_ids & eligible
            if browse:
                filtered = selected_ids is not None or bool(chosen_facets)
                if filtered or shuffle_seed is not None or shot_time_key is not None:
                    total, payloads = browse_index.filter_page(db, provenance, chosen_facets,
                                                               selected_ids, offset, page_size,
                                                               shuffle_seed=shuffle_seed, shot_time_key=shot_time_key,
                                                               total=None if filtered else library_total)
                else:
                    total = library_total
                    payloads = (db.execute(newest_sql + " LIMIT ? OFFSET ?", (*args, page_size, offset))
                                if offset < total else ())
                shots = [visible_shot(json.loads(row[0])) for row in payloads]
            else:
                if orders is not None:
                    candidates = self._indexed_shots(db, orders, where, args)
                elif selected_ids is not None:
                    candidates = db.execute(f"""SELECT shot.payload FROM json_each(?) AS wanted
                        CROSS JOIN active_catalog_shots AS shot ON shot.id=wanted.value
                        {where} ORDER BY library_order DESC""", (json.dumps(sorted(selected_ids)), *args))
                else:
                    candidates = db.execute(newest_sql, args)
                candidates = [visible_shot(json.loads(raw)) for raw, in candidates]
        if not browse:
            results = self._rank_shots(candidates, selected_ids, chosen_facets, query, sort)
            if shuffle_seed is not None:
                results.sort(key=lambda shot: (browse_index.shuffle_key(shuffle_seed, shot["id"]), shot["id"]))
            total = len(results)
            shots = results[offset:offset + page_size]
        for shot in shots:
            if shot["id"] in clip_urls:
                shot["motion_clip_url"] = clip_urls[shot["id"]]
        exclusions = {"query_exclusions": [phrase for _, phrase in query.exclusions]} if query.exclusions else {}
        return dict(shots=shots, total=total, library_total=library_total, page=page, page_size=page_size,
                    pages=(total + page_size - 1) // page_size, facets=facets, **revision, **exclusions)

    def _search_candidate_orders(self, db, query):
        if not self._search_index_enabled or not (query.terms or query.concepts):
            return None
        if search_index.has_pending(db):
            # Old writers can advance either index's journal between
            # requests. Refresh both before reading postings or facets.
            db.rollback()
            db.execute("BEGIN IMMEDIATE")
            browse_index.flush(db, browse_projection)
            search_index.flush(db, search_projection)
        return search_index.candidates(db, query) if search_index.current(db) else None

    @staticmethod
    def _indexed_shots(db, orders, where, args):
        for start in range(0, len(orders), 512):
            batch = orders[start:start + 512]
            markers = ",".join("(?)" for _ in batch)
            # Lead with the bounded IDs so the collection index cannot
            # turn a selective request into a scan of the entire scope.
            sql = f"""WITH candidates(idx) AS (VALUES {markers})
                SELECT payload FROM candidates CROSS JOIN active_catalog_shots
                ON candidates.idx=library_order {where} ORDER BY library_order DESC"""
            yield from db.execute(sql, (*batch, *args))

    @staticmethod
    def _rank_shots(shots, selected_ids, chosen_facets, query, sort):
        def matches(shot):
            if selected_ids is not None and shot["id"] not in selected_ids:
                return False
            return all(not chosen.isdisjoint(str(value).casefold() for value in facet_values(shot, field) if value)
                       for field, chosen in chosen_facets.items())

        scored = [(query.score(shot, SEARCH_FIELDS), shot) for shot in shots if matches(shot)]
        if sort == "relevance":
            scored.sort(key=lambda pair: pair[0], reverse=True)
        results = [shot for score, shot in scored if score >= 0]
        if sort in ("title", "film", "year"):
            results.sort(key=lambda shot: str(shot.get(sort, "")).casefold())
        elif sort == "shot_time":
            def position(shot):
                seconds = _source_timecode_seconds(shot.get("source_timecode"), shot.get("source_timecode_fps"))
                return math.inf if seconds is None else seconds

            # Both text candidate paths arrive newest first, including ties.
            results.sort(key=position)
        return results

    def _sources(self):
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM sources WHERE NOT COALESCE(json_extract(payload,'$.retired_default'),0) ORDER BY id")]

    def shotdeck_inbox_path(self) -> Path:
        with self._db() as db:
            folder, _ = inbox_location(self, db)
            return folder

    @contextmanager
    def _inbox_settings(self):
        busy = "Wait for the current shot source refresh to finish before changing the inbox."
        with ExitStack() as locks:
            if not self._sync_lock.acquire(blocking=False):
                raise ValueError(busy)
            locks.callback(self._sync_lock.release)
            if not self._sync_lease.acquire():
                raise ValueError(busy)
            locks.callback(self._sync_lease.release)
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def configure_inbox(self, payload):
        with self._inbox_settings() as db:
            inbox_options.configure(db, payload)
            return {"shotdeck_inbox": inbox_status(self, transaction=db)}

    def set_shotdeck_inbox(self, folder: str | Path | None) -> None:
        default = (self.data_dir / INBOX_NAME).absolute()
        selected = custom_inbox_path(folder) if folder is not None else default
        with self._inbox_settings() as db:
            current, _ = inbox_location(self, db)
            if selected == current.absolute():
                return
            if selected == default:
                db.execute("DELETE FROM shotdeck_inbox_settings WHERE id=1")
            else:
                db.execute("INSERT OR REPLACE INTO shotdeck_inbox_settings VALUES (1,?)", (str(selected),))
            # The inbox receipts are keyed by filename within its currently selected folder.
            db.execute("DELETE FROM shotdeck_inbox")
            db.execute("DELETE FROM shotdeck_inbox_status WHERE id=1")

    def source_status(self):
        probe = SyncLease(self.data_dir)
        syncing = self._sync_lock.locked() or not probe.acquire()
        probe.release()
        return {"sources": self._sources(), "shotdeck_inbox": inbox_status(self),
                "deck_watch": deck_watch.status(self),
                "scheduler_running": bool(self._thread and self._thread.is_alive()),
                "syncing": syncing, "privacy": "Only public source requests leave this computer. Personal stills stay local."}

    @staticmethod
    def _write_source(db, source):
        db.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (source["id"], json.dumps(source)))

    def configure_sources(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
            raise ValueError("Provide a sources array.")
        # One transaction prevents concurrent owners/CLI writers from restoring
        # stale settings or losing another source's progress between read/write.
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = {sid: json.loads(raw) for sid, raw in db.execute("SELECT id,payload FROM sources")}
            for entry in payload["sources"]:
                if not isinstance(entry, dict):
                    raise ValueError("Every source must be an object.")
                sid = clean(entry.get("id"), 100) or "feed-" + hashlib.sha256(str(entry.get("url", "")).encode()).hexdigest()[:12]
                old = existing.get(sid, {})
                kind = entry.get("kind", old.get("kind", "json"))
                if kind not in ("json", "commons"):
                    raise ValueError("Source kind must be json or commons.")
                url = str(entry.get("url", old.get("url", ""))).strip()
                if kind == "json":
                    https_address(url)
                hours = max(1 / 60, min(168, float(entry.get("interval_hours", old.get("interval_hours", 6)))))
                settings = dict(id=sid, kind=kind, url=url, name=clean(entry.get("name", old.get("name", "Custom JSON feed")), 200),
                                enabled=bool(entry.get("enabled", old.get("enabled", True))), interval_hours=hours,
                                category=clean(entry.get("category", old.get("category", "Film screenshots")), 200))
                if all(old.get(key, "" if key == "url" else None) == value for key, value in settings.items()):
                    continue
                source = dict(old, **settings, owner_configured=True, config_revision=old.get("config_revision", 0) + 1)
                source.pop("retired_default", None)
                identity_changed = (not old or kind != old["kind"] or
                                    (kind == "json" and url != old.get("url", "")) or
                                    (kind == "commons" and source["category"] != old.get("category")))
                if identity_changed:
                    for key in ("last_success", "last_head_success", "last_error", "last_attempt"):
                        source.pop(key, None)
                    source.update(cursor={}, fresh_cursors=[], initialized=False, failures=0, next_run=0, status="Ready", imported=0)
                elif not source.get("failures"):
                    if source["enabled"] and not old["enabled"]:
                        source["next_run"] = 0
                    elif hours != old["interval_hours"] and source.get("last_success"):
                        source["next_run"] = datetime.fromisoformat(source["last_success"]).timestamp() + hours * 3600
                self._write_source(db, source)
                existing[sid] = source
        return self.source_status()

    @staticmethod
    def _source_current(db, source):
        row = db.execute("SELECT payload FROM sources WHERE id=?", (source["id"],)).fetchone()
        current = json.loads(row[0]) if row else {}
        if not current.get("enabled") or current.get("config_revision", 0) != source.get("config_revision", 0):
            raise SourceChanged()
        return current

    def _save_progress(self, source, **changes):
        """Merge a checkpoint into the current settings for this refresh."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._source_current(db, source)
            current.update(changes)
            self._write_source(db, current)

    def _known_origin(self, row):
        origin = str(row.get("origin") or row.get("image_url") or row.get("thumbnail_url") or "")[:2000]
        with self._db() as db:
            return db.execute("SELECT 1 FROM shots WHERE origin=? UNION SELECT 1 FROM shot_origins WHERE origin=? LIMIT 1", (origin, origin)).fetchone() is not None

    def _read_page(self, source, cursor):
        with self._db() as db:
            self._source_current(db, source)
        request = dict(source, cursor=cursor)
        rows, following = self._commons_page(request) if source["kind"] == "commons" else self._feed_page(request)
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError("Feed shot must be an object.")
        known_page = bool(rows) and all(self._known_origin(row) for row in rows)
        return rows, following, known_page

    def _consume_page(self, source, rows, stats):
        for position, row in enumerate(rows, start=1):
            image_url = row.get("image_url") or row.get("thumbnail_url")
            if not image_url or any(not clean(row.get(key)) for key in ("license", "attribution", "source_url")):
                raise ValueError("Feed shots require image_url, source_url, license and attribution.")
            if self._known_origin(row):
                continue
            expected_digest = None
            if source["kind"] == "json" and "sha256" in row:
                checksum = row["sha256"]
                if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
                    raise ValueError(f"Feed item {position} on this page requires a 64-character hexadecimal SHA-256.")
                expected_digest = checksum.lower()
            with self._db() as db:
                self._source_current(db, source)
            image, _ = self._fetch(image_url)
            if expected_digest is not None and hashlib.sha256(image).hexdigest() != expected_digest:
                raise ValueError(f"Feed item {position} on this page has a SHA-256 that differs from the download.")
            _, created = self._store(dict(row, origin=row.get("origin") or image_url,
                                          source_name=row.get("source_name") or source["name"]),
                                     image, source=source)
            stats["imported"] += int(created)

    def _refresh_source(self, source, stats):
        """Check the current head before moving through saved continuations."""
        backfill = source.get("cursor") or {}
        was_initialized = source.get("initialized", bool(backfill or source.get("last_success")))
        pending = list(source.get("fresh_cursors") or [])
        rows, head_next, head_known = self._read_page(source, {})
        # Record a new range before importing any of its head rows. After a
        # crash or partial failure, those rows no longer identify a new range.
        if was_initialized and backfill and head_next and not head_known and head_next != backfill and head_next not in pending:
            pending.append(head_next)
            self._save_progress(source, fresh_cursors=pending)
        self._consume_page(source, rows, stats)
        stats["pages"] += 1
        head_checkpoint = dict(last_head_success=now(), initialized=True)
        if not backfill:
            head_checkpoint["cursor"] = head_next
        self._save_progress(source, **head_checkpoint)
        if not was_initialized:
            return
        if pending:
            fresh = pending[0]
            rows, following, known = self._read_page(source, fresh)
            self._consume_page(source, rows, stats)
            stats["pages"] += 1
            if known or not following or following == fresh or following in pending:
                pending.pop(0)
            else:
                pending[0] = following
            checkpoint = dict(fresh_cursors=pending)
            if backfill == fresh:
                checkpoint["cursor"] = following
                backfill = {}
            self._save_progress(source, **checkpoint)
        if backfill:
            rows, following, _ = self._read_page(source, backfill)
            self._consume_page(source, rows, stats)
            stats["pages"] += 1
            self._save_progress(source, cursor=following if following != backfill else {})

    def _fetch(self, url, max_bytes=MAX_IMAGE, *, feed_page=False):
        url = public_url(url)
        feed_host = urllib.parse.urlsplit(url).hostname if feed_page else None
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.build_opener(PublicRedirect(feed_host)).open(request, timeout=12) as response:
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("Source response exceeds size limit.")
            return data, dict(response.headers)

    def _json(self, url):
        data, _ = self._fetch(url, 2 * 1024 * 1024, feed_page=True)
        return json.loads(data)

    def _commons_page(self, source):
        query = dict(action="query", format="json", generator="categorymembers",
                     gcmtitle="Category:" + source["category"], gcmnamespace=6, gcmlimit=6,
                     gcmsort="timestamp", gcmdir="older", prop="imageinfo", iiprop="url|extmetadata|mime", iiurlwidth=960)
        query.update(source.get("cursor") or {})
        data = self._json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(query))
        if "error" in data:
            raise ValueError("Commons API: " + clean(data["error"].get("info")))
        rows = []
        for page in data.get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            def val(key):
                return clean(meta.get(key, {}).get("value", ""))
            license_name = val("LicenseShortName")
            # Require affirmative reusable rights; never infer reuse from mere hosting.
            if not re.fullmatch(r"(?:CC BY(?:-SA)? [1-4]\.0|CC0(?: 1\.0)?|Public domain)", license_name, re.I):
                continue
            if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue
            image_url = info.get("thumburl") or info.get("url")
            source_url = info.get("descriptionurl", "")
            license_url = val("LicenseUrl")
            artist, credit = val("Artist"), val("Credit")
            if not image_url or not source_url or (license_name.upper().startswith("CC BY") and (not artist or not license_url)):
                continue
            attribution = " · ".join(dict.fromkeys(filter(None, (artist, credit)))) or "Wikimedia Commons file record"
            rows.append(dict(title=page["title"].removeprefix("File:"), film="Uncatalogued film",
                             description=val("ImageDescription"), image_url=image_url,
                             origin="commons:" + str(page["pageid"]), source_name="Wikimedia Commons",
                             source_url=source_url, license=license_name,
                             license_url=license_url, attribution=attribution,
                             metadata_origin="Wikimedia file metadata; cinematic tags unreviewed", tags=["Community archive"]))
        return rows, data.get("continue", {})

    def _feed_page(self, source):
        url = (source.get("cursor") or {}).get("next") or source["url"]
        document = self._json(url)
        if isinstance(document, list):
            if len(document) > 100:
                raise ValueError("A feed page may contain at most 100 shots; use next for pagination.")
            return document, {}
        if not isinstance(document, dict) or not isinstance(document.get("shots"), list):
            raise ValueError("JSON feed must contain a shots array.")
        rows = document["shots"]
        if len(rows) > 100:
            raise ValueError("A feed page may contain at most 100 shots; use next for pagination.")
        next_url = urllib.parse.urljoin(url, str(document.get("next") or "")) if document.get("next") else None
        if next_url:
            if https_address(next_url).hostname != urllib.parse.urlsplit(source["url"]).hostname:
                raise ValueError("Feed pagination must stay on the configured source host.")
        return rows, {"next": next_url} if next_url else {}

    def sync(self, *, due_only=False, inbox_only=False):
        if not self._sync_lock.acquire(blocking=False):
            return {"status": "already_running", "imported": 0, "sources": []}
        try:
            if not self._sync_lease.acquire():
                return {"status": "already_running", "imported": 0, "sources": []}
            result = {"status": "complete", "imported": 0, "sources": []}
            inbox = refresh_inbox(self, manual=inbox_only)
            if inbox_only or inbox["attempted"] or inbox["queued"] or inbox["last_error"]:
                result["shotdeck_inbox"] = inbox
                result["imported"] += inbox["imported"]
                if inbox["last_error"]:
                    result["status"] = "partial"
            watched = deck_watch.refresh(self, manual=inbox_only)
            if watched["enabled"]:
                result["deck_watch"] = watched
                result["imported"] += watched["imported"]
                if watched["last_error"] or watched["failed"]:
                    result["status"] = "partial"
            if inbox_only:
                return result
            for source in self._sources():
                if not source.get("enabled") or (due_only and source.get("next_run", 0) > time.time()):
                    continue
                # Respect backoff even for manually requested runs.
                if source.get("failures", 0) and source.get("next_run", 0) > time.time():
                    result["sources"].append({"id": source["id"], "status": "backoff", "next_run": source["next_run"]})
                    continue
                stats = {"imported": 0, "pages": 0}
                try:
                    try:
                        self._refresh_source(source, stats)
                        progress = dict(failures=0, status="Up to date", last_success=now(), last_error="",
                                        next_run=time.time() + source["interval_hours"] * 3600)
                    except SourceChanged:
                        raise
                    except Exception as exc:
                        failures = source.get("failures", 0) + 1
                        delay = min(21600, 60 * 2 ** min(failures - 1, 9))
                        if isinstance(exc, urllib.error.HTTPError) and exc.code in (429, 503):
                            retry_after = (exc.headers or {}).get("Retry-After", "")
                            try:
                                seconds = int(retry_after)
                            except ValueError:
                                try:
                                    seconds = parsedate_to_datetime(retry_after).timestamp() - time.time()
                                except (ValueError, TypeError, OverflowError):
                                    seconds = 0
                            delay = max(delay, min(86400, seconds))
                        progress = dict(failures=failures, status="Retry scheduled", last_error=clean(str(exc), 500),
                                        next_run=time.time() + delay)
                        result["status"] = "partial"
                    self._save_progress(source, last_attempt=now(), **progress)
                except SourceChanged:
                    progress = dict(status="Configuration changed", last_error="", next_run=0)
                    result["status"] = "partial"
                result["imported"] += stats["imported"]
                result["sources"].append(dict(id=source["id"], status=progress["status"], **stats,
                                              error=progress["last_error"], next_run=progress["next_run"]))
            return result
        finally:
            try:
                self._sync_lease.release()
            finally:
                self._sync_lock.release()

    def start_scheduler(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            def worker():
                while not self._stop.wait(15):
                    self.sync(due_only=True)
            self._thread = threading.Thread(target=worker, name="director-source-refresh", daemon=True)
            self._thread.start()

    def stop_scheduler(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)
