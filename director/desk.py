"""Personal bookmarks, saved searches, and user-supplied reference clips."""
import base64
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

from .catalog import FIELDS, LIST_FIELDS, SOURCE_TIMECODE_FIELDS
from .reference_privacy import (PRIVATE_SHOTDECK_FIELD, exact_motion_source_id,
                                is_private_shotdeck_reference, retained_shotdeck_source)
from .shotdeck import RIGHTS_FIELDS


class Desk:
    def __init__(self, data_dir, catalog):
        self.catalog = catalog
        self.dir = Path(data_dir) / "clips"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = Path(data_dir) / "desk.sqlite3"
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS favorites (shot TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS searches (query TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS clips (shot TEXT PRIMARY KEY, asset TEXT NOT NULL);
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

    def handle(self, method, path, payload):
        if method == "GET" and path == "/api/desk/matched-clips":
            return {"clips": self.matched_clips(payload.get("id"))}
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
        with closing(sqlite3.connect(self.db)) as db:
            assets = dict(db.execute("SELECT shot, asset FROM clips"))
        pairs = []
        for shot in self.catalog.active_shots(list(assets)):
            if exact_motion_source_id(shot) != still["shotdeck_id"]:
                continue
            url = "/clips/" + assets[shot["id"]]
            clip = self.file(url)
            if clip and clip.is_file():
                pairs.append({"id": shot["id"], "title": shot["title"], "url": url})
        return pairs

    @staticmethod
    def ffmpeg(args):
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
            raise ValueError("FFmpeg could not read this clip or encode the chosen range.")

    def import_clip(self, payload):
        raw = base64.b64decode(payload.get("video_base64", ""), validate=True)
        if len(raw) > 32 * 1024 * 1024 or raw[4:8] != b"ftyp":
            raise ValueError("Choose an MP4 under 32 MiB.")
        asset = uuid.uuid4().hex + ".mp4"
        with tempfile.TemporaryDirectory(dir=self.dir) as temp:
            original = Path(temp) / "input.mp4"
            original.write_bytes(raw)
            cover = Path(temp) / "poster.jpg"
            self.ffmpeg(["-f", "mov", "-i", str(original), "-map", "0:v:0", "-frames:v", "1",
                         "-vf", "scale=960:-2", str(cover)])
            # Two clips can open on exactly the same frame. Preserve the movie's
            # identity with a standards-compliant JPEG comment before image data.
            image = cover.read_bytes()
            identity = hashlib.sha256(raw).hexdigest().encode("ascii")
            poster = image[:2] + bytes([255, 254, 0, len(identity) + 2]) + identity + image[2:]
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
            shot = self.catalog.import_shot({**metadata, "image_base64": base64.b64encode(poster).decode()})
            with closing(sqlite3.connect(self.db)) as db, db:
                prior = db.execute("SELECT asset FROM clips WHERE shot=?", (shot["id"],)).fetchone()
                if not prior:
                    os.replace(original, self.dir / asset)
                    db.execute("INSERT INTO clips VALUES (?,?)", (shot["id"], asset))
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

