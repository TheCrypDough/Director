"""Explicit, static-only board snapshots for an operator-provisioned HTTPS host.

No host is provisioned, no workspace is served, and no network upload occurs.
"""
from __future__ import annotations

from datetime import datetime, timezone
import html
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import struct
import threading
from urllib.parse import urlsplit

from .catalog import MAX_IMAGE, image_extension
from .reference_privacy import is_private_shotdeck_reference

ROOT = Path(__file__).resolve().parent.parent
TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")


class SharingError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def stamp():
    return datetime.now(timezone.utc).isoformat()


def safe_link(value):
    value = str(value or "")
    try:
        parts = urlsplit(value)
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None
                and not parts.query and not parts.fragment and not re.search(r"""[\s\x00-\x1f\x7f\\<>"']""", value)):
            return value
    except ValueError:
        pass
    return None


def public_base(value):
    try:
        parts = urlsplit(value)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.query or parts.fragment
                or parts.port not in (None, 443) or re.search(r"""[\s\x00-\x1f\x7f\\<>"']""", value)):
            raise ValueError()
        host = parts.hostname.lower().rstrip(".")
        if host in ("localhost",) or "." not in host or host.endswith((".local", ".localhost", ".internal")):
            raise ValueError()
        try:
            if not ipaddress.ip_address(host).is_global:
                raise ValueError()
        except ValueError:
            if re.fullmatch(r"[\d.]+", host) or ":" in host:
                raise
        if any(piece in (".", "..") for piece in parts.path.split("/")) or "%" in parts.path or "\\" in parts.path:
            raise ValueError()
        return value.rstrip("/") + "/"
    except ValueError:
        raise SharingError("DIRECTOR_SHARE_BASE_URL must be a public HTTPS directory URL without credentials, query or fragment.") from None


def webp_chunks(data):
    position = 0
    while position + 8 <= len(data):
        kind = data[position:position + 4]
        size = int.from_bytes(data[position + 4:position + 8], "little")
        end = position + 8 + size
        if end + size % 2 > len(data):
            raise SharingError("Malformed WebP cannot be published.")
        yield kind, data[position + 8:end]
        position = end + size % 2
    if position != len(data):
        raise SharingError("Malformed WebP cannot be published.")


def webp_chunk(kind, body):
    return kind + struct.pack("<I", len(body)) + body + (b"\0" if len(body) % 2 else b"")


def public_image(data):
    """Remove embedded metadata without a third-party decoder or lossy re-encode."""
    extension = image_extension(data)
    if extension == ".jpg":
        out = bytearray(data[:2])
        position = 2
        while position < len(data):
            if data[position] != 255:
                raise SharingError("Malformed JPEG cannot be published.")
            start = position
            while position < len(data) and data[position] == 255:
                position += 1
            if position >= len(data):
                break
            marker = data[position]
            position += 1
            if marker == 0xD9:
                out += b"\xff\xd9"
                return bytes(out), extension
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                out += data[start:position]
                continue
            if position + 2 > len(data):
                break
            size = int.from_bytes(data[position:position + 2], "big")
            end = position + size
            if size < 2 or end > len(data):
                break
            # JFIF/JFXX (APP0) can include a separate private thumbnail.
            # Only the Adobe transform byte is needed for color interpretation.
            if marker == 0xEE and data[position + 2:position + 7] == b"Adobe" and size >= 14:
                out += b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00" + data[position + 13:position + 14]
            elif not 0xE0 <= marker <= 0xEF and marker != 0xFE:
                out += data[start:end]
            position = end
            if marker == 0xDA:
                # Copy entropy data; unescaped markers resume normal parsing.
                scan = position
                while scan < len(data) - 1:
                    if data[scan] == 255 and data[scan + 1] != 0 and not 0xD0 <= data[scan + 1] <= 0xD7:
                        break
                    scan += 2 if data[scan] == 255 else 1
                out += data[position:scan]
                position = scan
        raise SharingError("Malformed JPEG cannot be published.")
    if extension == ".png":
        out = bytearray(data[:8])
        position = 8
        saw_header = saw_pixels = False
        allowed = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"sRGB", b"gAMA", b"cHRM"}
        while position + 12 <= len(data):
            size = int.from_bytes(data[position:position + 4], "big")
            chunk = data[position + 4:position + 8]
            end = position + 12 + size
            if end > len(data):
                break
            saw_header |= chunk == b"IHDR"
            saw_pixels |= chunk == b"IDAT"
            if chunk in allowed:
                out += data[position:end]
            position = end
            if chunk == b"IEND" and saw_header and saw_pixels:
                return bytes(out), extension
        raise SharingError("Malformed PNG cannot be published.")
    chunks = []
    limit = int.from_bytes(data[4:8], "little") + 8
    if limit > len(data):
        raise SharingError("Malformed WebP cannot be published.")
    saw_pixels = False
    for kind, body in webp_chunks(data[12:limit]):
        if kind == b"ANIM" and len(body) != 6:
            raise SharingError("Malformed animated WebP cannot be published.")
        if kind == b"ANMF":
            if len(body) < 16:
                raise SharingError("Malformed animated WebP cannot be published.")
            # Animation frames contain their own chunk list, including optional metadata.
            pixels = [(tag, item) for tag, item in webp_chunks(body[16:]) if tag in (b"ALPH", b"VP8 ", b"VP8L")]
            if not any(tag in (b"VP8 ", b"VP8L") for tag, _ in pixels):
                raise SharingError("Malformed animated WebP cannot be published.")
            body = body[:16] + b"".join(webp_chunk(tag, item) for tag, item in pixels)
        if kind == b"VP8X":
            if len(body) != 10:
                raise SharingError("Malformed WebP cannot be published.")
            body = bytes([body[0] & ~0x2C]) + body[1:]  # remove ICC/EXIF/XMP flags
        if kind in (b"VP8X", b"VP8 ", b"VP8L", b"ALPH", b"ANIM", b"ANMF"):
            chunks.append(webp_chunk(kind, body))
            saw_pixels |= kind in (b"VP8 ", b"VP8L", b"ANMF")
    if not saw_pixels:
        raise SharingError("Malformed WebP cannot be published.")
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body, extension


STYLE = """body{margin:0;background:#f4f1ea;color:#24231f;font:16px/1.5 system-ui,sans-serif}main{max-width:1100px;margin:auto;padding:48px 24px}h1{font:52px/1.1 Georgia,serif;margin:10px 0 24px}.intro,.notes{white-space:pre-wrap}article{margin:36px 0}img{display:block;width:100%;height:auto;background:#222}h2{font:28px Georgia,serif;margin-bottom:8px}.credit{font-size:13px;color:#555}a{color:inherit}footer{margin-top:48px;border-top:1px solid #ccc;padding-top:20px;font-size:13px}"""


class Sharing:
    def __init__(self, data_dir, catalog, studio, share_dir=None, base_url=None):
        self.data_dir = Path(data_dir).resolve()
        self.path = self.data_dir / "sharing.json"
        self.catalog, self.studio = catalog, studio
        self.lock = threading.RLock()
        self.state = {"version": 1, "shares": []}
        if self.path.exists():
            try:
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
                if self.state.get("version") != 1 or not isinstance(self.state.get("shares"), list):
                    raise ValueError()
            except (ValueError, OSError):
                raise SharingError("Cannot read sharing.json; preserve it and repair before sharing.", 500) from None
        directory = share_dir if share_dir is not None else os.environ.get("DIRECTOR_SHARE_DIR")
        base = base_url if base_url is not None else os.environ.get("DIRECTOR_SHARE_BASE_URL")
        self.share_dir, self.base_url, self.reason = None, None, "Public sharing is not configured by the operator."
        if directory or base:
            try:
                if not directory or not base:
                    raise SharingError("Set both DIRECTOR_SHARE_DIR and DIRECTOR_SHARE_BASE_URL.")
                candidate = Path(directory).expanduser()
                if candidate.is_symlink() or not candidate.is_dir():
                    raise SharingError("DIRECTOR_SHARE_DIR must be an existing dedicated directory, not a symlink.")
                candidate = candidate.resolve()
                for private in (self.data_dir, ROOT):
                    if candidate == private or candidate.is_relative_to(private) or private.is_relative_to(candidate):
                        raise SharingError("The public share directory must be separate from the application and private workspace.")
                self.base_url = public_base(str(base))
                self.share_dir = candidate
                self.reason = "Configured static output; public HTTPS hosting is operated separately."
            except SharingError as error:
                self.reason = str(error)

    def _save(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, self.path)

    def _configured(self):
        if self.share_dir is None:
            raise SharingError(self.reason, 409)
        if self.share_dir.is_symlink() or not self.share_dir.is_dir():
            raise SharingError("The operator's static directory is no longer available.", 409)

    def status(self):
        return {"configured": self.share_dir is not None, "base_url": self.base_url,
                "message": self.reason, "max_frames": 50}

    def board_shares(self, board_id):
        self.studio.handle("GET", "/api/studio/boards/" + board_id)
        with self.lock:
            return {"shares": [{**{k: s.get(k) for k in ("token", "url", "published_at", "revoked_at", "frame_count", "notes_included", "revision", "status")},
                                "rotation_pending": bool(s.get("rotation_token"))}
                               for s in self.state["shares"] if s["board_id"] == board_id], **self.status()}

    def publish(self, board_id, payload):
        if payload.get("confirmed") is not True or payload.get("rights_confirmed") is not True:
            raise SharingError("Select the frames, confirm public visibility and rights, then click Publish.")
        with self.lock:
            self._configured()
            board = self.studio.handle("GET", "/api/studio/boards/" + board_id)["board"]
            if payload.get("expected_revision") != board["revision"]:
                raise SharingError("The board changed. Reopen sharing and review the latest frames.", 409)
            selected = payload.get("frame_ids")
            if not isinstance(selected, list) or not 1 <= len(selected) <= 50 or any(not isinstance(x, str) for x in selected) or len(set(selected)) != len(selected):
                raise SharingError("Choose between one and 50 distinct image frames.")
            frames = [f for f in board["frames"] if f["id"] in selected]
            if len(frames) != len(selected) or any(not f.get("shot_id") or f.get("type") == "note" for f in frames):
                raise SharingError("Only selected image frames belonging to this board can be published.")
            if sum(not s.get("revoked_at") for s in self.state["shares"]) >= 200:
                raise SharingError("There are 200 active snapshots. Revoke an old link before publishing another.")
            title = str(payload.get("title") or board["title"])[:200]
            include_notes = payload.get("include_notes") is True
            include_board_notes = payload.get("include_board_notes") is True
            esc = lambda value: html.escape(str(value or ""), quote=True)
            cards, images, total = [], [], 0
            for index, frame in enumerate(frames, 1):
                shot = self.catalog.get(frame["shot_id"])
                if shot and is_private_shotdeck_reference(shot):
                    raise SharingError("ShotDeck references are private. Deselect them before publishing a public snapshot.", 403)
                path = self.catalog.media_path(frame["shot_id"])
                if not shot or not path or not path.is_file() or path.stat().st_size > MAX_IMAGE:
                    raise SharingError("A selected image is unavailable or exceeds 16 MB.")
                if not shot.get("attribution"):
                    raise SharingError("Every selected image needs attribution. Edit its metadata before publishing.")
                if shot.get("provenance_kind") != "personal_import" and not re.fullmatch(r"(?:CC BY(?:-SA)? [1-4]\.0|CC0(?: 1\.0)?|Public domain)", shot.get("license", ""), re.I):
                    raise SharingError("A source image does not declare a supported public-redistribution license.")
                if shot.get("provenance_kind") == "personal_import" and (not shot.get("license", "").strip() or shot["license"].casefold().startswith("personal reference")):
                    raise SharingError("Record public-sharing permission for personal images before publishing.")
                data, extension = public_image(path.read_bytes())
                total += len(data)
                if total > 64 * 1024 * 1024:
                    raise SharingError("The selected images exceed the 64 MB snapshot limit.")
                name = f"frame-{index:03}" + extension
                images.append((name, data))
                def link(value, label):
                    safe = safe_link(value)
                    return f'<a href="{esc(safe)}" target="_blank" rel="noopener noreferrer">{esc(label)}</a>' if safe else esc(label)
                note = f'<p class="notes">{esc(frame.get("notes", "")[:8000])}</p>' if include_notes else ""
                cards.append(f'<article><img src="{name}" alt="{esc(frame.get("title") or shot["title"])}" loading="lazy"><h2>{index:02} / {esc(frame.get("title") or shot["title"])}</h2>{note}<p class="credit">{esc(shot.get("film"))} · {esc(shot["attribution"])}<br>{link(shot.get("license_url"), shot["license"])} · {link(shot.get("source_url"), "Source")}</p></article>')
            token = secrets.token_urlsafe(24)
            target = self.share_dir / token
            staging = self.share_dir / (".director-pending-" + token)
            if os.path.lexists(target) or os.path.lexists(staging):
                raise SharingError("Snapshot identifier collision. Try publishing again.", 409)
            intro = f'<p class="intro">{esc(str(board.get("notes", ""))[:16000])}</p>' if include_board_notes else ""
            page = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow,noarchive"><meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src \'self\'; style-src \'self\'; base-uri \'none\'; form-action \'none\'"><title>' + esc(title) + '</title><link rel="stylesheet" href="style.css"></head><body><main><p>DIRECTOR / SHARED SNAPSHOT</p><h1>' + esc(title) + '</h1>' + intro + ''.join(cards) + '<footer>A static, view-only selection. No live workspace access. Images retain the credits and rights shown above. Embedded image metadata was removed for sharing; color profiles may differ from the original.</footer></main></body></html>'
            files = ["index.html", "style.css"] + [name for name, _ in images]
            # Record revocation ownership durably BEFORE making files visible.
            # A crash or disk-full event after the atomic rename must not orphan
            # a public snapshot whose token the app no longer knows.
            record = {"token": token, "board_id": board_id, "url": self.base_url + token + "/", "published_at": None,
                      "prepared_at": stamp(), "status": "preparing", "directory": str(self.share_dir),
                      "frame_count": len(frames), "frame_ids": selected,
                      "notes_included": include_notes, "board_notes_included": include_board_notes,
                      "revision": board["revision"], "files": files}
            self.state["shares"].append(record)
            try:
                self._save()
            except Exception:
                self.state["shares"].remove(record)
                raise SharingError("Could not record snapshot ownership. Nothing was published.", 500) from None
            staging.mkdir(mode=0o700)
            try:
                (staging / "index.html").write_text(page, encoding="utf-8")
                (staging / "style.css").write_text(STYLE, encoding="utf-8")
                for name, data in images:
                    (staging / name).write_bytes(data)
                for path in staging.iterdir():
                    path.chmod(0o644)
                staging.chmod(0o755)
                os.replace(staging, target)
            except OSError as error:
                self._remove_files(staging, files)
                raise SharingError("Could not finish writing the snapshot. Check the static directory and revoke the incomplete record.", 500) from error
            record.update(published_at=stamp(), status="published")
            try:
                self._save()
            except Exception:
                raise SharingError("Snapshot files were written. Its durable ownership record remains available for revocation, but completion could not be recorded: " + record["url"], 500) from None
            return {k: record[k] for k in ("token", "url", "published_at", "frame_count", "notes_included", "revision", "status")}

    def _snapshot_paths(self, target, files):
        if target.is_symlink() or target.resolve() != target or target.parent != self.share_dir or (target.exists() and not target.is_dir()):
            raise SharingError("The snapshot directory changed. Check the static host before retrying.", 409)
        paths = []
        for name in files:
            if name not in ("index.html", "style.css") and not re.fullmatch(r"frame-\d{3}\.(?:jpg|png|webp)", name):
                raise SharingError("Invalid generated-file inventory.", 409)
            path = target / name
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise SharingError("A snapshot file changed type. Check the static host before retrying.", 409)
            paths.append(path)
        return paths

    def _remove_files(self, target, files):
        paths = self._snapshot_paths(target, files)
        if not target.is_dir():
            return []
        for path in paths:
            path.unlink(missing_ok=True)
        retained = sorted(path.name for path in target.iterdir())
        if not retained:
            target.rmdir()
        return retained

    def _require_complete_snapshot(self, target, record):
        paths = set(self._snapshot_paths(target, record["files"]))
        if len(paths) != record["frame_count"] + 2 or not {target / "index.html", target / "style.css"} <= paths:
            raise SharingError("Invalid generated-file inventory.", 409)
        if any(not path.is_file() for path in paths):
            raise SharingError("The snapshot is missing generated files. Restore the original files before rotating its link.", 409)
        if set(target.iterdir()) != paths:
            raise SharingError("The snapshot folder contains operator files. Move those files out before rotating the link.", 409)

    def rotate(self, token, payload):
        if payload.get("confirmed") is not True:
            raise SharingError("Confirm replacing this public link.")
        if not TOKEN.fullmatch(token):
            raise SharingError("Unknown share link.", 404)
        with self.lock:
            self._configured()
            shares = self.state["shares"]
            record = next((item for item in shares if item["token"] == token), None)
            if record is None:
                raise SharingError("Unknown share link.", 404)
            if record.get("directory") not in (None, str(self.share_dir)) or record["url"] != self.base_url + token + "/":
                raise SharingError("Restore the original static host settings to rotate this link.", 409)
            message = "The link was replaced. Use the new URL. Copies or caches held by others cannot be recalled."
            if record.get("revoked_at"):
                replacement = next((item for item in shares if item["token"] == record.get("rotated_to")), None)
                if replacement and not replacement.get("revoked_at") and not replacement.get("rotation_token"):
                    return {"token": replacement["token"], "url": replacement["url"], "message": message}
                raise SharingError("This snapshot link was already revoked.", 409)
            if record.get("status", "published") != "published" or not record.get("published_at"):
                raise SharingError("Only complete snapshots can have their links replaced.", 409)

            previous_path = self.share_dir / token
            next_token = record.get("rotation_token")
            if not next_token:
                self._require_complete_snapshot(previous_path, record)
                next_token = secrets.token_urlsafe(24)
                if (os.path.lexists(self.share_dir / next_token)
                        or os.path.lexists(self.share_dir / (".director-pending-" + next_token))
                        or any(next_token in (item["token"], item.get("rotation_token")) for item in shares)):
                    raise SharingError("Snapshot identifier collision. Try replacing the link again.", 409)
                # Persist ownership of both names before moving the public directory.
                record["rotation_token"] = next_token
                try:
                    self._save()
                except OSError as error:
                    record.pop("rotation_token")
                    raise SharingError("Could not record the replacement link. The existing link was preserved.", 500) from error

            if not TOKEN.fullmatch(next_token) or next_token == token:
                raise SharingError("The replacement token is invalid. Check the private snapshot record.", 409)
            next_path = self.share_dir / next_token
            old_exists, new_exists = os.path.lexists(previous_path), os.path.lexists(next_path)
            if old_exists == new_exists:
                raise SharingError("Snapshot directories changed during link replacement. Check the static host before retrying.", 409)
            self._require_complete_snapshot(previous_path if old_exists else next_path, record)
            if old_exists:
                try:
                    os.rename(previous_path, next_path)
                except OSError as error:
                    raise SharingError("The snapshot folder could not be moved. Check the static host and retry link replacement.", 500) from error

            index = shares.index(record)
            now = stamp()
            previous = {key: value for key, value in record.items() if key != "rotation_token"}
            replacement = {**previous, "token": next_token, "url": self.base_url + next_token + "/",
                           "directory": str(self.share_dir), "prepared_at": now, "published_at": now}
            shares[index] = {**previous, "revoked_at": now, "status": "revoked", "rotated_to": next_token}
            shares.append(replacement)
            try:
                self._save()
            except OSError as error:
                shares.pop()
                shares[index] = record
                raise SharingError("The public link was moved, but completion could not be recorded. Retry link replacement.", 500) from error
            return {"token": next_token, "url": replacement["url"], "message": message}

    def revoke(self, token, payload):
        if payload.get("confirmed") is not True:
            raise SharingError("Confirm revoking this public link.")
        if not TOKEN.fullmatch(token):
            raise SharingError("Unknown share link.", 404)
        with self.lock:
            self._configured()
            record = next((s for s in self.state["shares"] if s["token"] == token), None)
            if not record:
                raise SharingError("Unknown share link.", 404)
            if record.get("revoked_at"):
                return {"revoked": True, "token": token, "message": "Snapshot already revoked."}
            rotation_token = record.get("rotation_token")
            target = self.share_dir / token
            if record.get("directory") != str(self.share_dir):
                if record.get("directory") or record["url"] != self.base_url + token + "/" or not (rotation_token or target.is_dir()):
                    raise SharingError("Restore the original static directory to revoke this snapshot. Its public status has not changed.", 409)
            if rotation_token:
                if not TOKEN.fullmatch(rotation_token) or rotation_token == token:
                    raise SharingError("The replacement token is invalid. Check the private snapshot record.", 409)
                replacement = self.share_dir / rotation_token
                if os.path.lexists(replacement):
                    if os.path.lexists(target):
                        raise SharingError("Snapshot directories changed during link replacement. Check the static host before retrying.", 409)
                    target = replacement
                # The atomic move leaves at most one directory under either name.
                retained = self._remove_files(target, record["files"])
            else:
                retained = self._remove_files(target, record["files"])
                staging = self.share_dir / (".director-pending-" + token)
                retained += self._remove_files(staging, record["files"])
            previous_status = record.get("status", "published")
            record.pop("rotation_token", None)
            record["revoked_at"] = stamp()
            record["status"] = "revoked"
            try:
                self._save()
            except OSError as error:
                record.pop("revoked_at", None)
                record["status"] = previous_status
                if rotation_token:
                    record["rotation_token"] = rotation_token
                raise SharingError("Snapshot files were removed, but its private revocation record could not be saved. Retry revocation.", 500) from error
            return {"revoked": True, "token": token, "retained_unowned_files": retained,
                    "message": "Generated snapshot files removed. Copies or caches held by others cannot be recalled." + (" Unrecognized operator files were preserved in the snapshot folder." if retained else "")}

    def handle(self, method, path, payload):
        parts = path.rstrip("/").split("/")[3:]
        if parts == ["status"] and method == "GET":
            return self.status()
        if len(parts) == 2 and parts[0] == "boards":
            if method == "GET":
                return self.board_shares(parts[1])
            if method == "POST":
                return self.publish(parts[1], payload)
        if len(parts) == 2 and parts[0] == "revoke" and method == "POST":
            return self.revoke(parts[1], payload)
        if len(parts) == 2 and parts[0] == "rotate" and method == "POST":
            return self.rotate(parts[1], payload)
        raise SharingError("Unknown sharing route.", 404)
