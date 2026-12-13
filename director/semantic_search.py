"""Use the local semantic image index for still searches and framing suggestions."""
import json
import math
import os
import re
import stat
import struct
import threading

from . import browse_index, framing_suggestions
from .catalog import MAX_IMAGE, browse_projection, browse_summary, search_scope, visible_shot
from .semantic_model import MAX_TEXT_LENGTH, MODEL_FINGERPRINT, VECTOR_LENGTH, SemanticModelError
from .shotdeck import file_signature, is_link


INDEX_BATCH_SIZE = 12
FRAMING_EXAMPLE_LIMIT = 1024
VECTOR = struct.Struct(f"<{VECTOR_LENGTH}f")
MEDIA_NAME = re.compile(r"[\w .-]+\.(?:jpe?g|png|webp)", re.I)


def _regular_media_stat(path):
    if path is not None:
        try:
            folder = path.parent.lstat()
            if is_link(folder) or not stat.S_ISDIR(folder.st_mode):
                return None
            info = path.lstat()
            if not is_link(info) and stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_IMAGE:
                return info
        except OSError:
            pass
    return None


def _cache_identity(info):
    return f"{file_signature(info)}:{info.st_mode}" if info is not None else ""


def _file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _read_media(path, expected):
    """Read a stable local file, or return None if its identity changed mid-read."""
    identity = _cache_identity(expected)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as source:
            before = os.fstat(source.fileno())
            # Windows can report different ctimes for a path and its open descriptor.
            if (not stat.S_ISREG(before.st_mode) or _file_identity(before) != _file_identity(expected)
                    or _cache_identity(_regular_media_stat(path)) != identity):
                return None
            data = source.read(MAX_IMAGE + 1)
            after = os.fstat(source.fileno())
            if (len(data) != expected.st_size or _cache_identity(after) != _cache_identity(before)
                    or _cache_identity(_regular_media_stat(path)) != identity):
                return None
            return data
    except OSError:
        return b""


def _cached_framing_vector(info, identity, packed):
    if (info is not None and identity == _cache_identity(info)
            and isinstance(packed, bytes) and len(packed) == VECTOR.size):
        vector = VECTOR.unpack(packed)
        if 0.99 ** 2 < sum(value * value for value in vector) < 1.01 ** 2:
            return vector
    return None


class SemanticSearch:
    def __init__(self, catalog, model, *, desk_db=None):
        self.catalog = catalog
        self.model = model
        self.desk_db = desk_db
        self.lock = threading.Lock()
        with catalog._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS semantic_image_index (
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, media TEXT NOT NULL, digest TEXT,
                file_identity TEXT NOT NULL, vector BLOB NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS semantic_image_delete AFTER DELETE ON shots BEGIN
                DELETE FROM semantic_image_index WHERE id=OLD.id;
            END""")

    def search(self, params, *, motion_availability=None):
        query = params.get("q")
        query = query.strip() if isinstance(query, str) else ""
        if not 0 < len(query) <= MAX_TEXT_LENGTH:
            raise ValueError(f"Enter an image description of up to {MAX_TEXT_LENGTH} characters.")
        if not self.lock.acquire(blocking=False):
            raise SemanticModelError("An image content search is already running. Try again in a moment.", 409)
        try:
            result, batch = self._evaluate(params, query, motion_availability)
            if batch:
                self._index(batch)
                result, _ = self._evaluate(params, query, motion_availability)
            return result
        finally:
            self.lock.release()

    def prepare(self):
        """Advance one local batch without creating a query or ranking results."""
        result, batch = self._evaluate({}, None, None)
        if batch:
            self._index(batch)
        return result["semantic"]

    def suggest_framing(self, params):
        sid = params.get("id")
        if params.keys() != {"id"} or not isinstance(sid, str) or not re.fullmatch(r"shot-[0-9a-f]{20}", sid):
            raise ValueError("Choose one library still.")
        if not self.lock.acquire(blocking=False):
            raise SemanticModelError("A visual search is running. Try again in a moment.", 409)
        try:
            target = self._framing_target(sid)
            if not target:
                raise SemanticModelError("Choose a still in the active library.", 404)
            media, digest, identity, packed = target
            path, info = self._media(media, digest)
            if info is None:
                raise SemanticModelError("A local still is unavailable for this shot.", 404)
            status = self.model.status()
            if status["model_state"] == "missing":
                raise SemanticModelError("Open Library, choose Image content, then select Download search model.", 503)
            if status["model_state"] != "ready":
                raise SemanticModelError(status["message"], 503)
            vector = _cached_framing_vector(info, identity, packed)
            if vector is None:
                data = _read_media(path, info)
                if data is None:
                    raise SemanticModelError("This still changed. Try again.", 409)
                if not data:
                    raise SemanticModelError("A local still is unavailable for this shot.", 404)
                vector = tuple(map(float, self.model.encode_image(data)))
            suggestions = framing_suggestions.suggest(vector, self._framing_examples(sid), self.model)
            latest = self._framing_target(sid)
            new_path, new_info = self._media(media, digest)
            if (not latest or latest[:2] != (media, digest) or new_path != path
                    or _cache_identity(new_info) != _cache_identity(info)):
                raise SemanticModelError("This still changed. Try again.", 409)
            return {"suggestions": suggestions}
        finally:
            self.lock.release()

    def _framing_target(self, sid):
        with self.catalog._db() as db:
            still = self._exclude_clips(db)
            return db.execute(f"""SELECT s.media, s.digest, i.file_identity, i.vector
                FROM active_catalog_shots AS s
                LEFT JOIN semantic_image_index AS i ON i.id=s.id AND i.media=s.media AND i.digest IS s.digest
                    AND i.fingerprint=? AND length(i.vector)=?
                WHERE s.id=? AND {still}""", (MODEL_FINGERPRINT, VECTOR.size, sid)).fetchone()

    def _framing_examples(self, sid):
        with self.catalog._db() as db:
            still = self._exclude_clips(db)
            rows = db.execute(f"""SELECT json_extract(s.payload, '$.shot_size'), s.media, s.digest,
                    i.file_identity, i.vector
                FROM active_catalog_shots AS s JOIN semantic_image_index AS i
                    ON i.id=s.id AND i.media=s.media AND i.digest IS s.digest
                WHERE s.id<>? AND {still} AND i.fingerprint=? AND length(i.vector)=?
                    AND json_extract(s.payload, '$.shot_size') IN (SELECT value FROM json_each(?))
                ORDER BY s.library_order DESC LIMIT ?""",
                              (sid, MODEL_FINGERPRINT, VECTOR.size, json.dumps(framing_suggestions.SIZES),
                               FRAMING_EXAMPLE_LIMIT)).fetchall()
        examples = []
        for size, media, digest, identity, packed in rows:
            _, info = self._media(media, digest)
            vector = _cached_framing_vector(info, identity, packed)
            if vector is not None:
                examples.append((size, vector))
        return examples

    def _evaluate(self, params, query, motion_availability):
        selected_ids, facets, page, page_size = search_scope(params)
        provenance = self.catalog._collection_provenance(params.get("collection"))
        with self.catalog._db() as db:
            browse_index.snapshot(db, browse_projection)
            library_total, facet_summary = browse_summary(db, provenance)
            revision = self.catalog._browse_revision(db, provenance)
            if motion_availability is not None:
                matched, _, revision["motion_revision"] = motion_availability(db, provenance)
                selected_ids = matched if selected_ids is None else selected_ids & matched
            candidates, bindings = self._candidates(db, provenance, facets, selected_ids)
            eligible, indexed, skipped = db.execute(candidates + """
                SELECT count(*), count(CASE WHEN length(vector)=:vector_size THEN 1 END),
                    count(CASE WHEN length(vector)=0 THEN 1 END) FROM candidates""", bindings).fetchone()
            result = dict(shots=[], total=0, library_total=library_total, page=page, page_size=page_size,
                          pages=0, facets=facet_summary, **revision)
            if not eligible:
                batch = []
            elif indexed + skipped < eligible:
                batch = db.execute(candidates + """
                    SELECT id, media, digest FROM candidates WHERE vector IS NULL
                    ORDER BY library_order DESC LIMIT :batch""", bindings).fetchall()
            else:
                indexed, skipped, batch = self._rank(db, candidates, bindings, query, indexed, result)
            result["semantic"] = dict(state="indexing" if batch else "ready", indexed=indexed,
                                      eligible=eligible, skipped=skipped)
            return result, batch

    def _exclude_clips(self, db):
        attached = db.execute("SELECT 1 FROM pragma_database_list WHERE name='desk'").fetchone()
        if self.desk_db is not None and not attached:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.desk_db),))
        if attached or self.desk_db is not None:
            return "NOT EXISTS (SELECT 1 FROM desk.clips WHERE shot=s.id)"
        return "1"

    def _candidates(self, db, provenance, facets, selected_ids):
        still = self._exclude_clips(db)
        orders, bindings = browse_index.candidate_orders(db, provenance, facets, selected_ids)
        bindings.update(fingerprint=MODEL_FINGERPRINT, vector_size=VECTOR.size, batch=INDEX_BATCH_SIZE)
        candidates = f"""WITH eligible_orders AS ({orders}), candidates AS (
            SELECT s.rowid AS library_order, s.id, s.media, s.digest, i.file_identity, i.vector
            FROM eligible_orders AS e CROSS JOIN shots AS s ON s.rowid=e.library_order
            LEFT JOIN semantic_image_index AS i ON i.id=s.id AND i.media=s.media AND i.digest IS s.digest
                AND i.fingerprint=:fingerprint AND length(i.vector) IN (0, :vector_size)
            WHERE {still}
        ) """
        return candidates, bindings

    def _rank(self, db, candidates, bindings, query, cached_count, result):
        # Keep the full order in a temporary SQLite table and hydrate only the requested page.
        db.execute("CREATE TEMP TABLE semantic_rank (library_order INTEGER PRIMARY KEY, score REAL NOT NULL)")
        text_vector = tuple(map(float, self.model.encode_text(query))) if query and cached_count else ()
        rows = db.execute(candidates + "SELECT * FROM candidates", bindings)
        indexed = skipped = 0
        batch = []
        while block := rows.fetchmany(256):
            scores = []
            for order, sid, media, digest, cached_identity, vector in block:
                _, info = self._media(media, digest)
                identity = _cache_identity(info)
                # Retry old skips once after adding native JPEG reduction. Keep successful vectors.
                if "skip-v2:" + identity == cached_identity and not vector:
                    skipped += 1
                    continue
                if identity == cached_identity and vector:
                    if query is None:
                        indexed += 1
                        continue
                    score = sum(left * right for left, right in zip(text_vector, VECTOR.unpack(vector)))
                    if math.isfinite(score):
                        scores.append((order, score))
                        indexed += 1
                        continue
                if len(batch) < INDEX_BATCH_SIZE:
                    batch.append((sid, media, digest))
            db.executemany("INSERT INTO semantic_rank VALUES (?, ?)", scores)
        if query is not None and not batch:
            page_size = result["page_size"]
            offset = (result["page"] - 1) * page_size
            shots = []
            if offset < indexed:
                ranked = db.execute("""SELECT s.payload FROM (
                    SELECT library_order, score FROM semantic_rank
                    ORDER BY score DESC, library_order DESC LIMIT ? OFFSET ?
                ) AS page CROSS JOIN shots AS s ON s.rowid=page.library_order
                ORDER BY page.score DESC, page.library_order DESC""", (page_size, offset))
                shots = [visible_shot(json.loads(raw)) for raw, in ranked]
            result.update(shots=shots, total=indexed, pages=(indexed + page_size - 1) // page_size)
        return indexed, skipped, batch

    def _media(self, media, digest):
        if media.startswith("seed:"):
            path, _ = self.catalog._legacy_seed(media[5:], digest, regular_only=True)
        else:
            path = self.catalog.media_dir / media if MEDIA_NAME.fullmatch(media) else None
        return path, _regular_media_stat(path)

    def _index(self, batch):
        updates = []
        for sid, media, digest in batch:
            path, expected = self._media(media, digest)
            identity = _cache_identity(expected)
            vector = b""
            if expected is not None:
                data = _read_media(path, expected)
                if data is None:
                    continue
                if data:
                    try:
                        vector = VECTOR.pack(*self.model.encode_image(data))
                    except SemanticModelError as error:
                        if error.status not in (400, 413):
                            # Retain completed items if a model or runtime outage interrupts this batch.
                            self._save(updates)
                            raise
            if not vector:
                identity = "skip-v2:" + identity
            updates.append((sid, MODEL_FINGERPRINT, media, digest, identity, vector))
        self._save(updates)

    def _save(self, updates):
        if updates:
            with self.catalog._db() as db:
                db.executemany("""INSERT INTO semantic_image_index (id, fingerprint, media, digest, file_identity, vector)
                    SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM shots WHERE id=? AND media=? AND digest IS ?)
                    ON CONFLICT(id) DO UPDATE SET fingerprint=excluded.fingerprint, media=excluded.media,
                        digest=excluded.digest, file_identity=excluded.file_identity, vector=excluded.vector""",
                               ((*entry, entry[0], entry[2], entry[3]) for entry in updates))
