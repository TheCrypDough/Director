"""Search local motion by the strongest of a clip's sampled visual moments."""
import json
import math
import struct
from time import monotonic

from . import browse_index, clip_samples
from .catalog import browse_projection, browse_summary, search_scope, visible_shot
from .semantic_model import MAX_TEXT_LENGTH, MODEL_FINGERPRINT, VECTOR_LENGTH, SemanticModelError


BATCH_SIZE = 4
MOMENT = struct.Struct(f"<d{VECTOR_LENGTH}f")
FINGERPRINT = MODEL_FINGERPRINT + "-motion-4-v1"


class ClipContentSearch:
    def __init__(self, desk, search):
        self.desk = desk
        self.catalog = desk.catalog
        self.model = search.model
        self.lock = search.lock
        with self.catalog._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS clip_content_index (
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, identity TEXT NOT NULL,
                moments BLOB NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS clip_content_delete AFTER DELETE ON shots BEGIN
                DELETE FROM clip_content_index WHERE id=OLD.id;
            END""")

    def search(self, params):
        query = params.get("q")
        query = query.strip() if isinstance(query, str) else ""
        if not 0 < len(query) <= MAX_TEXT_LENGTH:
            raise ValueError(f"Enter a clip description of up to {MAX_TEXT_LENGTH} characters.")
        if params.get("motion") not in (None, "", "clip"):
            raise ValueError("Clip content search applies to local clips.")
        indexed_only = params.get("indexed_only", False)
        if type(indexed_only) is not bool:
            raise ValueError("Choose whether to search only indexed clips.")
        if not self.lock.acquire(blocking=False):
            raise SemanticModelError("A visual search is running. Try again in a moment.", 409)
        try:
            result, batch = self._evaluate(params, query, indexed_only)
            if batch:
                self._index(batch)
                result, _ = self._evaluate(params, query, indexed_only)
            return result
        finally:
            self.lock.release()

    def prepare(self):
        """Advance one local batch, reporting the counts before this batch."""
        result, batch = self._evaluate({}, None, False)
        if batch:
            self._index(batch)
        return result["semantic"]

    def _evaluate(self, params, query, indexed_only):
        ids, facets, page, page_size = search_scope(params)
        provenance = self.catalog._collection_provenance(params.get("collection"))
        with self.catalog._db() as db:
            browse_index.snapshot(db, browse_projection)
            library_total, facet_summary = browse_summary(db, provenance)
            revision = self.catalog._browse_revision(db, provenance)
            members = self.desk.clip_members(db, provenance)
            revision["motion_revision"] = self.desk.motion_revision(members)
            selected = set(members) if ids is None else ids.intersection(members)
            orders, bindings = browse_index.candidate_orders(db, provenance, facets, selected)
            # Compare identities using only the small headers. Read embeddings only when ranking.
            rows = db.execute(f"""SELECT s.rowid, s.id, c.asset, s.media, s.digest, m.digest,
                        i.identity, length(i.moments)
                    FROM ({orders}) AS e
                    CROSS JOIN shots AS s ON s.rowid=e.library_order
                    JOIN desk.clips AS c ON c.shot=s.id
                    LEFT JOIN desk.clip_identities AS m ON m.shot=s.id
                    LEFT JOIN clip_content_index AS i ON i.id=s.id AND i.fingerprint=:fingerprint
                    ORDER BY s.rowid DESC""", dict(bindings, fingerprint=FINGERPRINT))
            batch, cached = [], []
            skipped = eligible = 0
            for order, sid, asset, poster, digest, movie, stored, size in rows:
                available = members[sid]
                identity = json.dumps([asset, poster, digest, movie, available[1]])
                eligible += 1
                if identity == stored and size == 0:
                    skipped += 1
                elif identity == stored and size % MOMENT.size == 0 and 0 < size <= 4 * MOMENT.size:
                    cached.append((order, sid))
                elif len(batch) < BATCH_SIZE:
                    batch.append((sid, identity, (asset, poster, digest, movie), available))
            state = ("partial" if indexed_only else "indexing") if batch else "ready"
            result = dict(shots=[], total=0, library_total=library_total, page=page, page_size=page_size,
                          pages=0, facets=facet_summary, **revision)
            if query and cached and (not batch or indexed_only):
                self._rank(db, query, result, cached)
            result["semantic"] = dict(state=state, indexed=len(cached), eligible=eligible, skipped=skipped)
            return result, [] if indexed_only else batch

    def _rank(self, db, query, result, cached):
        text = tuple(map(float, self.model.encode_text(query)))
        ranked = []
        for order, sid in cached:
            raw, = db.execute("SELECT moments FROM clip_content_index WHERE id=?", (sid,)).fetchone()
            # One result per clip. On ties, prefer its earliest matching moment.
            score, negative_time = max(
                (sum(a * b for a, b in zip(text, vector)), -seconds)
                for seconds, *vector in MOMENT.iter_unpack(raw)
            )
            if math.isfinite(score) and math.isfinite(negative_time) and negative_time <= 0:
                ranked.append((score, order, sid, -negative_time))
        ranked.sort(reverse=True)
        size = result["page_size"]
        offset = (result["page"] - 1) * size
        result.update(total=len(ranked), pages=(len(ranked) + size - 1) // size)
        for _, order, sid, seconds in ranked[offset:offset + size]:
            row = db.execute("""SELECT s.payload, c.asset FROM active_catalog_shots AS s
                JOIN desk.clips AS c ON c.shot=s.id WHERE s.library_order=? AND s.id=?""", (order, sid)).fetchone()
            if row:
                result["shots"].append(dict(visible_shot(json.loads(row[0])), match_seconds=seconds,
                                            motion_clip_url="/clips/" + row[1]))

    def _index(self, batch):
        start = monotonic()
        for sid, identity, source, available in batch:
            try:
                with self.desk._motion_snapshot(sid) as (path, actual, current):
                    if actual != source or current != available:
                        continue
                    samples = clip_samples.sample(path)
                packed = b"".join(MOMENT.pack(second, *self.model.encode_image(data))
                                  for second, data in samples)
            except SemanticModelError as error:
                if error.status not in (400, 413):
                    raise
                packed = b""
            except ValueError:
                packed = b""
            # Never hold a database transaction during decoding or inference.
            with self.catalog._db() as db:
                db.execute("ATTACH DATABASE ? AS desk", (str(self.desk.db),))
                current = self.desk._clip_source(db, sid)
                if current and current[:4] == source and self.desk._available_mp4(source[0]) == available:
                    db.execute("""INSERT INTO clip_content_index VALUES (?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET fingerprint=excluded.fingerprint,
                            identity=excluded.identity, moments=excluded.moments""",
                               (sid, FINGERPRINT, identity, packed))
            if monotonic() - start > 4:
                break
