"""Personal bookmarks, saved searches, and user-supplied reference clips."""
import base64
import hashlib
import json
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import uuid
from collections import defaultdict
from contextlib import ExitStack, closing, contextmanager, nullcontext
from fractions import Fraction
from pathlib import Path
from threading import Lock

from . import clip_cuts, clip_frame, clip_preview, pair_match, shot_lifecycle
from .catalog import (DIRECTOR_ORIGINAL, FIELDS, LIST_FIELDS, MAX_IMAGE, SOURCE_TIMECODE_FIELDS,
                      clean, store_media, visible_shot)
from .reference_privacy import (PRIVATE_SHOTDECK_FIELD, exact_motion_source_id,
                                is_private_shotdeck_reference, retained_shotdeck_source)
from .shotdeck import RIGHTS_FIELDS, file_signature, inbox_stream, is_link


MAX_CLIP_BYTES = 32 * 1024 * 1024
POSTER_IDENTITY_MARKER = b"\xff\xd8\xff\xfe\x00\x42"
_MATCHED_FRAME_LOCK = Lock()
_CLIP_PREVIEW_LOCK = Lock()
_CLIP_FRAME_LOCK = Lock()
_CLIP_CUTS_LOCK = Lock()
CLIP_METADATA_FIELDS = ("film", "year", "media_type", "director", "cinematographer", "genre", "time_period")


class Desk:
    def __init__(self, data_dir, catalog):
        self.catalog = catalog
        self.dir = Path(data_dir) / "clips"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = Path(data_dir) / "desk.sqlite3"
        with closing(sqlite3.connect(self.db, timeout=20)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS favorites (shot TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS searches (query TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS clips (shot TEXT PRIMARY KEY, asset TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS clip_asset ON clips(asset);
                CREATE TABLE IF NOT EXISTS clip_identities (shot TEXT PRIMARY KEY, digest TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS clip_identity_digest ON clip_identities(digest);
                CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)

    def file(self, path):
        name = path.removeprefix("/clips/")
        if re.fullmatch(r"[0-9a-f]{32}\.(mp4|gif)", name):
            return self.dir / name
        return None

    def clip_path(self, shot_id):
        with closing(sqlite3.connect(self.db)) as db:
            row = db.execute("SELECT asset FROM clips WHERE shot=?", (shot_id,)).fetchone()
        return self.file("/clips/" + row[0]) if row else None

    def _available_mp4(self, asset):
        url = "/clips/" + asset if isinstance(asset, str) else ""
        path = self.file(url)
        if path is None or path.suffix != ".mp4":
            return None
        try:
            info = path.lstat()
        except OSError:
            return None
        if is_link(info) or not stat.S_ISREG(info.st_mode) or not info.st_size:
            return None
        return url, file_signature(info)

    def active_clip(self, shot_id):
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
            row = db.execute("""SELECT shot.payload, clip.asset
                FROM desk.clips AS clip JOIN active_catalog_shots AS shot ON shot.id=clip.shot
                WHERE clip.shot=?""", (shot_id,)).fetchone()
        if row and self._available_mp4(row[1]):
            return visible_shot(json.loads(row[0]))
        return None

    def _active_clip_records(self, db, provenance=None):
        db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
        return db.execute("""SELECT shot.id, clip.asset, shot.payload
            FROM desk.clips AS clip CROSS JOIN active_catalog_shots AS shot ON shot.id=clip.shot
            WHERE ? IS NULL OR json_extract(shot.payload, '$.provenance_kind')=?
            ORDER BY shot.library_order DESC""", (provenance, provenance))

    def clip_members(self, db, provenance):
        return {sid: available for sid, asset, _ in self._active_clip_records(db, provenance)
                if (available := self._available_mp4(asset))}

    @staticmethod
    def motion_revision(members):
        return hashlib.sha256(json.dumps(members, sort_keys=True).encode()).hexdigest()

    def motion_availability(self, motion, db, provenance):
        urls = {}
        if motion == "clip":
            members = self.clip_members(db, provenance)
            urls = {sid: url for sid, (url, _) in members.items()}
        elif provenance == DIRECTOR_ORIGINAL:
            members = {}
        else:
            sources = defaultdict(dict)
            for sid, asset, payload in self._active_clip_records(db):
                source_id = exact_motion_source_id(json.loads(payload))
                if source_id:
                    sources[source_id][sid] = asset
            # Find matching stills by index before checking their candidate files.
            stills = dict(db.execute("""SELECT still.id, source.value
                FROM json_each(?) AS source CROSS JOIN active_catalog_shots AS still
                    ON json_extract(still.payload, '$.shotdeck_id')=source.value
                WHERE json_extract(still.payload, '$.provenance_kind')='shotdeck_reference'
                  AND json_extract(still.payload, '$.shotdeck_id') IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM desk.clips AS clip WHERE clip.shot=still.id)""",
                                      (json.dumps(list(sources)),)))
            available = {}
            for source_id in set(stills.values()):
                available[source_id] = {sid: movie for sid, asset in sources[source_id].items()
                                        if (movie := self._available_mp4(asset))}
            members = {sid: available[source_id] for sid, source_id in stills.items() if available[source_id]}
        return set(members), urls, self.motion_revision(members)

    def guide_media(self, payload):
        """Resolve only the local media referenced on one page of a guide."""
        shots, clips = payload.get("shots", []), payload.get("clips", [])
        if (not isinstance(shots, list) or not isinstance(clips, list)
                or len(shots) + len(clips) > 5000
                or any(not isinstance(value, str) or len(value) > 100 for value in shots + clips)):
            raise ValueError("Provide the shot IDs and clip paths for one guide page.")
        ids = sorted({sid for sid in shots if re.fullmatch(r"[a-zA-Z0-9_-]+", sid)})
        assets = sorted({path[7:] for path in clips if re.fullmatch(r"/clips/[0-9a-f]{32}\.mp4", path)})
        result = {"shots": [], "clips": {}}
        if not ids and not assets:
            return result
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
            db.execute("BEGIN")
            for sid, media in db.execute("""SELECT s.id, s.media FROM json_each(?) AS requested
                    CROSS JOIN active_catalog_shots AS s ON s.id=requested.value""", (json.dumps(ids),)):
                if Path(media).name != media or media.startswith("seed:"):
                    continue
                try:
                    info = (self.catalog.media_dir / media).lstat()
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode) and not is_link(info) and info.st_size:
                    result["shots"].append(sid)
            # A path shared by two active records has no unambiguous pin target.
            rows = db.execute("""SELECT c.asset, MIN(s.id) FROM json_each(?) AS requested
                CROSS JOIN desk.clips AS c ON c.asset=requested.value
                CROSS JOIN active_catalog_shots AS s ON s.id=c.shot
                GROUP BY c.asset HAVING COUNT(*)=1""", (json.dumps(assets),))
            for asset, sid in rows:
                if available := self._available_mp4(asset):
                    result["clips"][available[0]] = sid
        return result

    def handle(self, method, path, payload):
        if method == "POST" and path == "/api/desk/guide-media":
            return self.guide_media(payload)
        if method == "GET" and path == "/api/desk/matched-clips":
            return {"clips": self.matched_clips(payload.get("id"))}
        if method == "POST" and path == "/api/desk/matched-frame":
            return self.matched_frame(payload.get("id"), payload.get("clip_id"))
        if method == "POST" and path == "/api/desk/import-clip":
            return self.import_clip(payload)
        if method == "POST" and path == "/api/desk/trim":
            return self.trim(payload)
        with closing(sqlite3.connect(self.db, timeout=15)) as db, db:
            if path == "/api/desk/state" and method == "GET":
                layout = db.execute("SELECT value FROM preferences WHERE name='shot_layout'").fetchone()
                return {
                    "favorites": [r[0] for r in db.execute("SELECT shot FROM favorites ORDER BY rowid DESC")],
                    "searches": [r[0] for r in db.execute("SELECT query FROM searches ORDER BY rowid DESC")],
                    "clips": dict(db.execute("SELECT shot, '/clips/' || asset FROM clips")),
                    "shot_layout": layout[0] if layout else "contact",
                }
            if path == "/api/desk/shot-layout" and method == "POST":
                layout = payload.get("layout")
                if layout not in ("contact", "large", "list"):
                    raise ValueError("Choose Contact sheet, Large frames or List.")
                db.execute("INSERT INTO preferences VALUES ('shot_layout', ?) "
                           "ON CONFLICT(name) DO UPDATE SET value=excluded.value", (layout,))
                return {"shot_layout": layout}
            if path == "/api/desk/favorite" and method == "POST":
                shot = str(payload.get("id", ""))
                if not self.catalog.get(shot):
                    raise ValueError("Shot is missing.")
                if payload.get("saved") is True:
                    db.execute("INSERT OR IGNORE INTO favorites VALUES (?)", (shot,))
                else:
                    db.execute("DELETE FROM favorites WHERE shot=?", (shot,))
                return {"saved": payload.get("saved") is True}
            if path == "/api/desk/search" and method == "POST":
                query = str(payload.get("query", ""))[:2048].strip()
                if not query:
                    raise ValueError("Choose a search or filter first.")
                if payload.get("saved") is True:
                    db.execute("INSERT OR IGNORE INTO searches VALUES (?)", (query,))
                else:
                    db.execute("DELETE FROM searches WHERE query=?", (query,))
                return {"saved": payload.get("saved") is True}
        raise KeyError("Unknown desk action")

    def matched_clips(self, still_id):
        still = self.catalog.get(still_id)
        if not still or still.get("provenance_kind") != "shotdeck_reference" or not still.get("shotdeck_id"):
            return []
        with self.catalog._db() as db:
            pairs, edits = [], []
            for sid, asset, payload in self._active_clip_records(db):
                shot = json.loads(payload)
                if sid == still_id or exact_motion_source_id(shot) != still["shotdeck_id"]:
                    continue
                available = self._available_mp4(asset)
                if available:
                    # Prefer the source take over a newer crop or split-screen comparison.
                    credit = retained_shotdeck_source(shot)
                    comparison = str(credit.get("source_name", "")).strip().casefold().endswith(" + private comparison edit")
                    target = edits if comparison else pairs
                    target.append({"id": sid, "title": visible_shot(shot)["title"], "url": available[0]})
            return pairs + edits

    @staticmethod
    def _read_frame_asset(path, limit, digest, label):
        try:
            info = path.lstat()
            if not 0 < info.st_size <= limit:
                raise ValueError("Invalid file size.")
            with inbox_stream(path, file_signature(info), label) as (source, check):
                data = source.read(limit + 1)
                check()
        except (OSError, ValueError):
            raise ValueError(f"The saved {label} is unavailable or changed. Check the local media.") from None
        if len(data) != info.st_size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"The saved {label} no longer matches its catalog record.")
        return data

    def _verified_clip_digest(self, shot_id, poster, poster_digest, movie_digest):
        if movie_digest is not None:
            return movie_digest
        # Older imports recorded the MP4 identity inside the cataloged poster.
        if poster == shot_id + ".jpg":
            cover = self._read_frame_asset(self.catalog.media_dir / poster, MAX_IMAGE, poster_digest, "clip poster")
            offset = len(POSTER_IDENTITY_MARKER)
            legacy_digest = cover[offset:offset + 64]
            if cover.startswith(POSTER_IDENTITY_MARKER) and re.fullmatch(rb"[0-9a-f]{64}", legacy_digest):
                return legacy_digest.decode("ascii")
        raise ValueError("The saved MP4 is missing its verified identity.")

    def _clip_source(self, db, shot_id):
        return db.execute("""SELECT clip.asset, shot.media, shot.digest, identity.digest, shot.payload
            FROM active_catalog_shots AS shot
            JOIN desk.clips AS clip ON clip.shot=shot.id
            LEFT JOIN desk.clip_identities AS identity ON identity.shot=shot.id
            WHERE shot.id=?""", (shot_id,)).fetchone()

    def _verified_motion(self, shot_id):
        if not isinstance(shot_id, str) or not re.fullmatch(r"shot-[0-9a-f]{20}", shot_id):
            raise ValueError("Choose an active imported MP4.")
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
            row = self._clip_source(db, shot_id)
        if not row:
            raise ValueError("Choose an active imported MP4.")
        asset, poster, poster_digest, movie_digest, _ = row
        available = self._available_mp4(asset)
        workspace = self.catalog.data_dir.absolute()
        try:
            if (not available or str(workspace).startswith(("//", "\\\\"))
                    or workspace.resolve(strict=True) != workspace):
                raise ValueError("The saved MP4 is unavailable. Check the local media.")
        except (OSError, RuntimeError):
            raise ValueError("The saved MP4 is unavailable. Check the local media.") from None
        digest = self._verified_clip_digest(shot_id, poster, poster_digest, movie_digest)
        raw = self._read_frame_asset(self.file(available[0]), MAX_CLIP_BYTES, digest, "MP4")
        return raw, row[:4], available

    @contextmanager
    def _motion_snapshot(self, shot_id):
        raw, identity, available = self._verified_motion(shot_id)
        # The decoder reads a private snapshot of the exact bytes whose digest was checked.
        with tempfile.TemporaryDirectory(prefix="director-clip-") as directory:
            path = Path(directory) / "input.mp4"
            path.write_bytes(raw)
            del raw
            yield path, identity, available

    def clip_cuts(self, shot_id):
        if not _CLIP_CUTS_LOCK.acquire(blocking=False):
            raise ValueError("Director is checking another clip for cuts. Try again in a moment.")
        try:
            with self._motion_snapshot(shot_id) as (path, _, _):
                return clip_cuts.find_cuts(path)
        finally:
            _CLIP_CUTS_LOCK.release()

    def capture_frame(self, shot_id, payload):
        if not isinstance(payload, dict) or set(payload) - {"time_ms", "shot_size", "title"}:
            raise ValueError("Provide a playhead position, shot type and optional title.")
        time_ms = payload.get("time_ms")
        if type(time_ms) is not int or not 0 <= time_ms <= clip_frame.MAX_TIME_MS:
            raise ValueError("Choose a playhead position within the clip's video in whole milliseconds.")
        size = payload.get("shot_size")
        if not isinstance(size, str) or len(size) > 300 or not (shot_size := clean(size, 300)):
            raise ValueError("Enter a shot type up to 300 characters.")
        title = payload.get("title", "")
        if not isinstance(title, str) or len(title) > 300:
            raise ValueError("Enter a title up to 300 characters.")
        if not _CLIP_FRAME_LOCK.acquire(blocking=False):
            raise ValueError("Director is saving another clip frame. Try again in a moment.")
        try:
            with self._motion_snapshot(shot_id) as (path, identity, available):
                image, index, start = clip_frame.extract(path, time_ms)
            origin = f"director:clip-frame:{shot_id}:{index}"
            image = clip_frame.stamp_image(image, hashlib.sha256(origin.encode()).digest())

            with self.catalog._lock, self.catalog._media_transaction(None, None) as (db, rollback):
                db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
                db.execute("BEGIN IMMEDIATE")
                current = self._clip_source(db, shot_id)
                if not current or current[:4] != identity or self._available_mp4(current[0]) != available:
                    raise ValueError("The source clip changed. Reopen the clip and try again.")
                source = json.loads(current[4])
                metadata = {key: source.get(key, "") for key in CLIP_METADATA_FIELDS + RIGHTS_FIELDS}
                metadata.update(origin=origin, shot_size=shot_size,
                                title=clean(title, 300) or f"{source.get('title') or 'Clip'} · Frame",
                                metadata_origin="Local clip frame with shot type chosen at capture.")
                capture = {"source_clip_id": shot_id, "source_clip_time_ms": time_ms,
                           "source_clip_frame_ms": float(start * 1000)}
                for field in ("original_provenance", "prior_provenance"):
                    if isinstance(source.get(field), dict):
                        metadata[field] = capture[field] = source[field]
                if is_private_shotdeck_reference(source):
                    metadata[PRIVATE_SHOTDECK_FIELD] = True
                shot, created = self.catalog._store(metadata, image, user_import=True,
                                                    transaction=db, rollback=rollback, capture=capture)
                state = db.execute("SELECT state, changed_at FROM shot_lifecycle WHERE id=?", (shot["id"],)).fetchone()
                if state:
                    shot_lifecycle.with_state(shot, *state)
            return {"shot": shot, "created": created}
        finally:
            _CLIP_FRAME_LOCK.release()

    @contextmanager
    def clip_preview(self, shot_id):
        if not _CLIP_PREVIEW_LOCK.acquire(blocking=False):
            raise ValueError("Director is preparing another preview. Try again in a moment.")
        try:
            raw, _, _ = self._verified_motion(shot_id)
            with clip_preview.encode(raw) as preview:
                yield preview
        finally:
            _CLIP_PREVIEW_LOCK.release()

    def matched_frame(self, still_id, clip_id):
        if (still_id == clip_id or any(not isinstance(sid, str) or not re.fullmatch(r"shot-[0-9a-f]{20}", sid)
                                       for sid in (still_id, clip_id))):
            raise ValueError("Choose a ShotDeck still and its matched local clip.")
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
            row = db.execute("""SELECT still.media, still.digest, json_extract(still.payload, '$.shotdeck_id'),
                    movie.media, movie.digest, movie.payload, clip.asset, identity.digest
                FROM active_catalog_shots AS still
                CROSS JOIN desk.clips AS clip ON clip.shot=?
                JOIN active_catalog_shots AS movie ON movie.id=clip.shot
                LEFT JOIN desk.clip_identities AS identity ON identity.shot=clip.shot
                WHERE still.id=? AND json_extract(still.payload, '$.provenance_kind')='shotdeck_reference'
                  AND json_extract(still.payload, '$.original_sha256')=still.digest
                  AND NOT EXISTS (SELECT 1 FROM desk.clips WHERE shot=still.id)""", (clip_id, still_id)).fetchone()
        if not row:
            raise ValueError("Choose an active original ShotDeck still and its matched local clip.")
        media, digest, source_id, poster, poster_digest, movie, asset, movie_digest = row
        if media != still_id + ".jpg" or not source_id or exact_motion_source_id(json.loads(movie)) != source_id:
            raise ValueError("Choose an original ShotDeck JPEG and a clip with the same ShotDeck ID.")
        movie_path = self.file("/clips/" + asset) if isinstance(asset, str) else None
        if movie_path is None or movie_path.suffix != ".mp4":
            raise ValueError("The matched local MP4 is unavailable.")

        if not _MATCHED_FRAME_LOCK.acquire(blocking=False):
            raise ValueError("Director is checking another frame. Try again in a moment.")
        try:
            movie_digest = self._verified_clip_digest(clip_id, poster, poster_digest, movie_digest)
            jpeg = self._read_frame_asset(self.catalog.media_dir / media, MAX_IMAGE, digest, "ShotDeck JPEG")
            mp4 = self._read_frame_asset(movie_path, MAX_CLIP_BYTES, movie_digest, "MP4")
            return pair_match.locate_motion_frame(jpeg, mp4)
        finally:
            _MATCHED_FRAME_LOCK.release()

    @staticmethod
    def ffmpeg(args, *, failure="FFmpeg could not read this clip or encode the chosen range."):
        binary = shutil.which("ffmpeg")
        if not binary:
            raise ValueError("Install FFmpeg and restart Director to work with clips.")
        try:
            result = subprocess.run([binary, "-hide_banner", "-nostdin", "-loglevel", "error",
                                     "-protocol_whitelist", "file", *args],
                                    capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Video took too long to process. Try a shorter clip.") from exc
        if result.returncode:
            raise ValueError(failure)

    def import_clip(self, payload):
        raw = base64.b64decode(payload.get("video_base64", ""), validate=True)
        return self.import_clip_bytes(payload, raw)

    def _saved_clip(self, db, digest, size):
        marker = POSTER_IDENTITY_MARKER + digest.encode("ascii")
        rows = db.execute("""
            SELECT c.asset,s.media,s.digest,i.digest
            FROM desk.clips c JOIN shots s ON s.id=c.shot
            LEFT JOIN desk.clip_identities i ON i.shot=c.shot
            WHERE i.digest=? OR i.digest IS NULL
            ORDER BY i.digest IS NULL,c.rowid
        """, (digest,))
        for asset, media, poster_digest, known_digest in rows:
            path = self.catalog.media_dir / media
            if Path(media).name != media or path.is_symlink():
                if known_digest:
                    raise ValueError("The clip poster must be a regular file in the workspace.")
                continue
            try:
                with path.open("rb") as source:
                    header = source.read(len(marker))
                    if header != marker and not known_digest:
                        continue
                    poster = header + source.read(MAX_IMAGE + 1 - len(header))
            except FileNotFoundError:
                # Without a legacy poster, check only candidate movies of the same size.
                if not known_digest:
                    previous = self.file("/clips/" + asset)
                    if not previous or previous.is_symlink() or not previous.is_file() or previous.stat().st_size != size:
                        continue
                    with previous.open("rb") as source:
                        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                            continue
                poster = None
            if poster is not None and (len(poster) > MAX_IMAGE or hashlib.sha256(poster).hexdigest() != poster_digest):
                raise ValueError("The saved clip poster no longer matches its catalog record.")
            return asset, poster_digest, poster
        return None

    @staticmethod
    def _decoded_video_duration(timestamps):
        timebase = None
        first_pts = end_pts = None
        try:
            with timestamps.open("rb") as records:
                for record in records:
                    if record.startswith(b"#tb 0: "):
                        timebase = Fraction(record.removeprefix(b"#tb 0: ").decode().strip())
                    elif record.startswith(b"0,"):
                        _, _, pts, duration, _ = record.split(b",", 4)
                        start = int(pts)
                        end = start + int(duration)
                        first_pts = start if first_pts is None else min(first_pts, start)
                        end_pts = end if end_pts is None else max(end_pts, end)
        except (ValueError, ZeroDivisionError) as error:
            raise ValueError("FFmpeg could not measure this MP4's video duration.") from error
        if not timebase or first_pts is None or end_pts <= first_pts:
            raise ValueError("FFmpeg could not measure this MP4's video duration.")
        return float((end_pts - first_pts) * timebase)

    def _prepare_poster(self, raw, digest, poster, *, verify_full, measure_duration):
        if poster is not None and not (verify_full or measure_duration):
            return poster, None
        with tempfile.TemporaryDirectory(dir=self.dir) as temp:
            original = Path(temp) / "input.mp4"
            original.write_bytes(raw)
            video_stream = "0:V:0" if measure_duration else "0:v:0"
            video = ["-f", "mov", "-i", str(original), "-map", video_stream]
            duration = None
            if measure_duration:
                # Decode the complete video and audio once. Frame records retain
                # the final frame's duration and keep the audio clock separate.
                timestamps = Path(temp) / "timestamps.crc"
                self.ffmpeg(["-xerror", "-abort_on", "empty_output", *video, "-map", "0:a?",
                             "-c:v", "wrapped_avframe", "-fps_mode", "passthrough", "-enc_time_base:v", "demux",
                             "-c:a", "pcm_s16le", "-f", "framecrc", str(timestamps)],
                            failure="FFmpeg could not decode the complete MP4.")
                duration = self._decoded_video_duration(timestamps)
            elif verify_full:
                self.ffmpeg(["-xerror", "-abort_on", "empty_output", *video, "-f", "null", "-"],
                            failure="FFmpeg could not decode the complete MP4.")
            if poster is not None:
                return poster, duration
            cover = Path(temp) / "poster.jpg"
            self.ffmpeg([*video, "-frames:v", "1", "-vf", "scale=960:-2", str(cover)])
            # Embed the movie identity so clips starting on the same frame have distinct posters.
            image = cover.read_bytes()
            if not image.startswith(b"\xff\xd8\xff"):
                raise ValueError("FFmpeg did not return a JPEG clip poster.")
            return POSTER_IDENTITY_MARKER + digest.encode("ascii") + image[2:], duration

    def import_clip_bytes(self, payload, raw, *, check=None, complete=None, verify_full=False,
                          measure_duration=False, commit_scope=nullcontext, store_companion=None):
        if len(raw) > MAX_CLIP_BYTES or raw[4:8] != b"ftyp":
            raise ValueError("Choose an MP4 under 32 MiB.")
        digest = hashlib.sha256(raw).hexdigest()
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
            saved = self._saved_clip(db, digest, len(raw))
        poster, duration = self._prepare_poster(raw, digest, saved[2] if saved else None,
                                               verify_full=verify_full, measure_duration=measure_duration)
        retained = FIELDS + LIST_FIELDS + SOURCE_TIMECODE_FIELDS + (
            "title", "attribution", "license", "description", "source_name", "source_url", "license_url",
        )
        metadata = {key: payload[key] for key in retained if key in payload}
        if is_private_shotdeck_reference(payload):
            metadata[PRIVATE_SHOTDECK_FIELD] = True
            history = retained_shotdeck_source(payload)
            supplied = {key: metadata[key] for key in RIGHTS_FIELDS if key in metadata}
            if not history or (not exact_motion_source_id(payload)
                               and exact_motion_source_id({"original_provenance": supplied})):
                history = supplied
            if history:
                metadata["original_provenance"] = history
        with commit_scope(), self.catalog._lock, ExitStack() as rollback:
            with self.catalog._db() as db:
                # Commit the catalog and playable asset record together, including concurrent imports.
                db.execute("ATTACH DATABASE ? AS desk", (str(self.db),))
                db.execute("BEGIN IMMEDIATE")
                current = self._saved_clip(db, digest, len(raw))
                asset = uuid.uuid4().hex + ".mp4"
                if current:
                    asset, poster_digest, saved_poster = current
                    poster = saved_poster if saved_poster is not None else poster
                    if hashlib.sha256(poster).hexdigest() != poster_digest:
                        raise ValueError("The saved clip poster is missing and could not be reproduced.")
                target = self.file("/clips/" + asset)
                if not target or target.suffix != ".mp4" or target.is_symlink():
                    raise ValueError("The clip asset must be a regular MP4 in the workspace.")
                if check is not None:
                    check()
                store_media(target, raw, rollback)
                previous = None
                if store_companion is not None:
                    row = db.execute("SELECT payload FROM shots WHERE digest=?",
                                     (hashlib.sha256(poster).hexdigest(),)).fetchone()
                    previous = json.loads(row[0]) if row else None
                shot, _ = self.catalog._store(metadata, poster, user_import=True, transaction=db, rollback=rollback)
                db.execute("INSERT OR IGNORE INTO desk.clips VALUES (?,?)", (shot["id"], asset))
                db.execute("INSERT OR IGNORE INTO desk.clip_identities VALUES (?,?)", (shot["id"], digest))
                if store_companion is not None:
                    store_companion(db, rollback, shot, asset, previous)
                if complete is not None:
                    complete(db, shot)
            rollback.pop_all()
        if duration is not None:
            shot["clip_duration"] = duration
        return shot

    def trim(self, payload):
        with closing(sqlite3.connect(self.db)) as db:
            row = db.execute("SELECT asset FROM clips WHERE shot=?", (payload.get("id"),)).fetchone()
        if not row:
            raise ValueError("Select an imported clip.")
        start = float(payload.get("start", 0))
        duration = float(payload.get("duration", 3))
        fmt = payload.get("format", "mp4")
        if not (0 <= start <= 86400 and .1 <= duration <= 30 and fmt in {"mp4", "gif"}):
            raise ValueError("Select a valid start and a duration from 0.1 to 30 seconds.")
        target = self.dir / (uuid.uuid4().hex + "." + fmt)
        options = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart"] if fmt == "mp4" else ["-loop", "0"]
        width = 960 if fmt == "mp4" else 480
        try:
            self.ffmpeg(["-ss", str(start), "-f", "mov", "-i", str(self.dir / row[0]),
                         "-map", "0:v:0", "-an", "-t", str(duration), "-vf",
                         f"fps={24 if fmt == 'mp4' else 12},scale={width}:-2", *options, str(target)])
            if not target.exists() or target.stat().st_size < 1024:
                raise ValueError("No frames in that range. Move the start earlier.")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return {"url": "/clips/" + target.name}

