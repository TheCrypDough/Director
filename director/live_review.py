"""The local Director host's bounded board review surface."""

import base64
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from .catalog import MAX_IMAGE
from .reference_privacy import is_private_shotdeck_reference
from .sharing import SharingError, public_base, public_image, safe_link
from .studio import DEFAULT_FPS, MAX_FRAME_DURATION, MIN_FRAME_DURATION, StudioError, bounded_number


TITLE_LIMIT = 300
NOTES_LIMIT = 8000
PUBLIC_LICENSE = re.compile(r"(?:CC BY(?:-SA)? [1-4]\.0|CC0(?: 1\.0)?|Public domain)", re.I)
MIME_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
MATCH_SALT = re.compile(r"[0-9a-f]{32}")
MATCH_KEY = re.compile(r"[0-9a-f]{64}")


def shot_frame(frame):
    shot_id = frame.get("shot_id")
    return frame.get("type") != "note" and isinstance(shot_id, str) and bool(shot_id)


def public_link(value):
    link = safe_link(value)
    if link is None:
        return None
    try:
        parts = urlsplit(link)
        host = parts.hostname.rstrip(".")
        if host == "shotdeck.com" or host.endswith(".shotdeck.com"):
            return None
        # A browser may canonicalize hexadecimal or shortened IPv4 spellings.
        if re.search(r"(?:^|\.)0x[0-9a-f]+(?:\.|$)", host, re.I):
            return None
        # Apply Director's public-host URL rules to a source/credit link.
        public_base(parts._replace(scheme="https").geturl())
    except SharingError:
        return None
    return link


def redistributable(shot):
    credit = shot.get("attribution")
    license_name = shot.get("license")
    return (isinstance(credit, str) and bool(credit.strip()) and isinstance(license_name, str)
            and bool(PUBLIC_LICENSE.fullmatch(license_name.strip())) and not is_private_shotdeck_reference(shot))


def match_prefix(salt):
    if not isinstance(salt, str) or not MATCH_SALT.fullmatch(salt):
        raise StudioError("Reference matching requires a valid review salt.")
    return (salt + ":").encode("ascii")


def reference_key(prefix, digest):
    if isinstance(digest, str) and MATCH_KEY.fullmatch(digest):
        return sha256(prefix + digest.encode("ascii")).hexdigest()
    return None


class LiveReview:
    def __init__(self, studio, catalog):
        self.studio = studio
        self.catalog = catalog

    def _board(self, board_id, revision=None):
        if not isinstance(board_id, str) or not re.fullmatch(r"[0-9a-f]{32}", board_id):
            raise StudioError("Choose a Director project.")
        path = "/api/studio/boards/" + board_id
        result = self.studio.handle("GET", path)
        board = result["board"]
        if not result["active"]:
            raise StudioError("Restore the project before reviewing it.", 409)
        if revision is not None and revision != board["revision"]:
            raise StudioError("The project changed. Refresh the review before continuing.", 409)
        return path, board

    def _media(self, shot):
        if not redistributable(shot):
            return None
        path = self.catalog.media_path(shot["id"])
        try:
            return path if path and 0 < path.stat().st_size <= MAX_IMAGE else None
        except OSError:
            return None

    def board(self, payload):
        if (payload.keys() - {"match_salt"} != {"board_id", "include_notes", "images"}
                or type(payload["include_notes"]) is not bool or type(payload["images"]) is not bool):
            raise StudioError("Choose a project and whether to include notes and images.")
        prefix = match_prefix(payload["match_salt"]) if "match_salt" in payload else None
        _, board = self._board(payload["board_id"])
        shot_ids = sorted({frame["shot_id"] for frame in board["frames"] if shot_frame(frame)})
        shots = {shot["id"]: shot for shot in self.catalog.active_shots(shot_ids)}
        matching = {}
        if prefix and shot_ids:
            with self.catalog._db() as db:
                rows = db.execute("""SELECT s.id, s.digest
                    FROM json_each(?) AS requested CROSS JOIN active_catalog_shots AS s ON s.id=requested.value""",
                                  (json.dumps(shot_ids),))
                matching = {shot_id: reference_key(prefix, digest) for shot_id, digest in rows}
        frames = []
        for frame in board["frames"]:
            is_shot = shot_frame(frame)
            if not is_shot and not payload["include_notes"]:
                continue
            shot = shots.get(frame["shot_id"], {}) if is_shot else {}
            title = frame.get("title", "")
            if len(title) > TITLE_LIMIT:
                raise StudioError(f"Frame {len(frames) + 1} has a caption over {TITLE_LIMIT} characters. Shorten it on the canvas before reviewing.")
            public = redistributable(shot)
            result = {
                "id": frame["id"],
                "title": title,
                "duration": frame.get("duration", 3) if is_shot else None,
                "shot_size": shot.get("shot_size", ""),
                "film": shot.get("film", ""),
                "attribution": shot.get("attribution", ""),
                "license": shot.get("license", ""),
                "source_url": public_link(shot.get("source_url")) if public else None,
                "license_url": public_link(shot.get("license_url")) if public else None,
            }
            if payload["include_notes"]:
                notes = frame.get("notes", "")
                if len(notes) > NOTES_LIMIT:
                    raise StudioError(f"Frame {len(frames) + 1} has notes over {NOTES_LIMIT} characters. Shorten them on the canvas or review with notes hidden.")
                result["notes"] = notes
            if payload["images"] and self._media(shot):
                result["image_id"] = shot["id"]
            if key := matching.get(shot.get("id")):
                result["match_key"] = key
            frames.append(result)
        return {"title": board["title"], "revision": board["revision"], "frames": frames}

    def matches(self, payload):
        if payload.keys() != {"match_salt", "keys"}:
            raise StudioError("Provide a review salt and reference keys.")
        prefix = match_prefix(payload["match_salt"])
        keys = payload["keys"]
        if (not isinstance(keys, list) or not 1 <= len(keys) <= 200
                or any(not isinstance(key, str) or not MATCH_KEY.fullmatch(key) for key in keys)):
            raise StudioError("Reference matching requires between 1 and 200 valid keys.")
        remaining = set(keys)
        matches = {}
        with self.catalog._db() as db:
            for shot_id, digest in db.execute("SELECT id, digest FROM active_catalog_shots"):
                key = reference_key(prefix, digest)
                if key in remaining:
                    matches[key] = shot_id
                    remaining.remove(key)
                    if not remaining:
                        break
        return {"matches": matches}

    def image(self, payload):
        self._require_frame(payload, {"board_id", "revision", "frame_id"})
        _, board = self._board(payload["board_id"], payload["revision"])
        frame = next((item for item in board["frames"] if item["id"] == payload["frame_id"] and shot_frame(item)), None)
        if frame is None:
            raise StudioError("Review image unavailable.", 404)
        shots = self.catalog.active_shots([frame["shot_id"]])
        path = self._media(shots[0]) if shots else None
        if path is None:
            raise StudioError("Review image unavailable.", 404)
        try:
            with path.open("rb") as source:
                data = source.read(MAX_IMAGE + 1)
            if len(data) > MAX_IMAGE:
                raise ValueError("Review image is too large.")
            pixels, extension = public_image(data)
        except (OSError, ValueError):
            raise StudioError("Review image unavailable.", 404) from None
        return {"data_url": f"data:{MIME_TYPES[extension]};base64," + base64.b64encode(pixels).decode("ascii")}

    @staticmethod
    def _require_frame(payload, fields):
        if (payload.keys() != fields or type(payload["revision"]) is not int
                or payload["revision"] < 1 or not isinstance(payload["frame_id"], str)):
            raise StudioError("Choose a frame and its current project revision.")

    def edit(self, payload):
        self._require_frame(payload, {"board_id", "revision", "frame_id", "include_notes", "changes"})
        include_notes = payload["include_notes"]
        changes = payload["changes"]
        if (type(include_notes) is not bool or not isinstance(changes, dict) or not changes
                or changes.keys() - {"title", "notes", "duration", "position"}):
            raise StudioError("Review edits can change the caption, notes, duration, or position.")
        if not include_notes and "notes" in changes:
            raise StudioError("Notes are hidden in this review.", 403)
        for key, limit in (("title", TITLE_LIMIT), ("notes", NOTES_LIMIT)):
            if key in changes and (not isinstance(changes[key], str) or len(changes[key]) > limit
                                   or re.search(r"[\ud800-\udfff]", changes[key])):
                raise StudioError(f"Frame {key} must contain at most {limit} characters.")
        if "title" in changes and not changes["title"].strip():
            raise StudioError("Enter a caption before saving.")
        with self.studio.lock:
            path, board = self._board(payload["board_id"], payload["revision"])
            frames = board["frames"]
            slots = [index for index, frame in enumerate(frames) if include_notes or shot_frame(frame)]
            ordered = [frames[index] for index in slots]
            source = next((index for index, frame in enumerate(ordered) if frame["id"] == payload["frame_id"]), None)
            if source is None:
                raise StudioError("Frame unavailable in this review.", 404)
            frame = ordered[source]
            position = changes.get("position", source + 1)
            if type(position) is not int or not 1 <= position <= len(ordered):
                raise StudioError("Choose a position within the visible frames.")
            if "duration" in changes:
                duration = changes["duration"]
                if (not shot_frame(frame) or type(duration) not in (int, float)
                        or not MIN_FRAME_DURATION <= duration <= MAX_FRAME_DURATION):
                    raise StudioError(f"A visible shot's duration must be between one frame at {DEFAULT_FPS} fps and {MAX_FRAME_DURATION} seconds.")
                frame["duration"] = bounded_number(duration, MIN_FRAME_DURATION, MAX_FRAME_DURATION, "Duration")
            for key in ("title", "notes"):
                if key in changes:
                    frame[key] = changes[key]
            ordered.insert(position - 1, ordered.pop(source))
            for slot, frame in zip(slots, ordered):
                frames[slot] = frame
            return self.studio.handle("PUT", path, {"board": board, "expected_revision": payload["revision"]})
