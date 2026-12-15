"""Local Director sequence snapshots and review receipts for file exchange."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid


FPS = 24
MAX_FRAMES = 1440
MAX_PLACEMENTS = 12
TEXT_LIMITS = {"title": 80, "picture": 380, "sound": 240}
REVIEW_TEXT_LIMIT = 1500
OPAQUE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
# Match JavaScript trim() for review text on both sides of the exchange.
REVIEW_WHITESPACE = (
    " \t\n\v\f\r\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
LOCAL_PATH = re.compile(
    r"\bfile:/|(?<!\w)[a-z]:[\\/]|\\\\[^\s]|(?<![\w:/])(?:~|\.{1,2})[\\/]|(?<![\w:/])/[^/\s]",
    re.IGNORECASE,
)
REVIEW_IDS = ("note", "project", "sequence", "revision", "storyboard", "version", "placement", "shot")
REVIEW_FIELDS = {"schema", "sha256", "offset", "text", *REVIEW_IDS}
RECOVERY_SCHEMA = """CREATE TABLE IF NOT EXISTS exchange_review_recovery (
    board TEXT NOT NULL,
    digest TEXT NOT NULL,
    cursor TEXT,
    rejected INTEGER NOT NULL,
    PRIMARY KEY(board, digest)
)"""

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS exchange_identities (
        board TEXT NOT NULL,
        kind TEXT NOT NULL,
        local TEXT NOT NULL,
        opaque TEXT NOT NULL UNIQUE,
        PRIMARY KEY(board, kind, local)
    )""",
    """CREATE TABLE IF NOT EXISTS exchange_snapshots (
        board TEXT NOT NULL,
        revision TEXT NOT NULL,
        board_revision INTEGER NOT NULL,
        fingerprint TEXT NOT NULL,
        digest TEXT NOT NULL,
        content TEXT NOT NULL,
        frame_ids TEXT NOT NULL,
        PRIMARY KEY(board, revision),
        UNIQUE(board, board_revision, fingerprint)
    )""",
    """CREATE TABLE IF NOT EXISTS exchange_notes (
        board TEXT NOT NULL,
        note TEXT NOT NULL,
        content TEXT NOT NULL,
        PRIMARY KEY(board, note)
    )""",
    RECOVERY_SCHEMA,
)


def _board_id(board):
    board_id = board.get("id") if isinstance(board, dict) else None
    if not isinstance(board_id, str) or not board_id:
        raise ValueError("Choose a Director project for this exchange.")
    return board_id


def _text(value, field, limit, *, required=False):
    message = f"Use up to {limit} characters of plain text for {field}."
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(message)
    try:
        # Match GameBrain's JavaScript string limits, including astral characters.
        length = len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        raise ValueError(message) from None
    if length > limit or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", value):
        raise ValueError(message)
    if required and not value.strip():
        raise ValueError(f"Enter {field} before saving the exchange.")
    return value


def _freeze_fields(board, payload):
    if not isinstance(payload, dict) or payload.keys() != {"revision", "format", "placements"}:
        raise ValueError("Provide only the project revision, frame format and approved placements.")
    revision = payload["revision"]
    if type(revision) is not int or not 1 <= revision < 2**53 or revision != board.get("revision"):
        raise ValueError("The Director project has changed. Refresh before freezing the snapshot.")
    if payload["format"] not in ("16:9", "9:16"):
        raise ValueError("Choose the 16:9 or 9:16 frame format.")
    selected = payload["placements"]
    if not isinstance(selected, list) or not 1 <= len(selected) <= MAX_PLACEMENTS:
        raise ValueError(f"Approve between 1 and {MAX_PLACEMENTS} placements.")

    frames = {frame["id"]: frame for frame in board.get("frames", ()) if frame.get("type") != "note"}
    placements = []
    frame_ids = set()
    for entry in selected:
        if not isinstance(entry, dict) or entry.keys() != {"id", *TEXT_LIMITS}:
            raise ValueError("Provide only the placement ID, title, picture and sound.")
        frame_id = entry["id"]
        if not isinstance(frame_id, str) or not frame_id or frame_id not in frames or frame_id in frame_ids:
            raise ValueError("Each selected placement must be a different shot card on this project.")
        frame_ids.add(frame_id)
        frame = frames[frame_id]
        shot_id = frame.get("shot_id")
        if not isinstance(shot_id, str) or not shot_id:
            raise ValueError("Each selected placement needs a pinned shot.")
        duration = frame.get("duration")
        if type(duration) not in (float, int) or not 1 / FPS <= duration <= MAX_FRAMES / FPS:
            raise ValueError("Each selected placement needs a valid duration from 1 frame to 60 seconds.")
        count = round(duration * FPS)
        fields = {
            name: _text(entry[name], name, limit, required=name != "sound")
            for name, limit in TEXT_LIMITS.items()
        }
        if any(LOCAL_PATH.search(value) for value in fields.values()):
            raise ValueError("Remove local file paths from the approved placement text.")
        placements.append((frame_id, shot_id, count, fields))

    # A full edit stays the same sequence as shots are added or removed. Each
    # subset has its own stable identity independent of ordering or cue edits.
    sequence_key = "full" if frame_ids == frames.keys() else json.dumps(sorted(frame_ids))
    return sequence_key, placements


def _review_id(value, field):
    if not isinstance(value, str) or not OPAQUE_ID.fullmatch(value):
        raise ValueError(f"The review note has an invalid {field} ID.")


def _review_draft(note):
    if "note" in note:
        _review_id(note["note"], "note")
    offset = note.get("offset")
    if type(offset) is not int or not 0 <= offset < MAX_FRAMES:
        raise ValueError("The review note offset must be a nonnegative integer within the placement.")
    text = _text(note.get("text"), "review note", REVIEW_TEXT_LIMIT)
    if not text.strip(REVIEW_WHITESPACE):
        raise ValueError("Enter a review note before saving the exchange.")


def _review_fields(note):
    if (not isinstance(note, dict) or (note.keys() - {"review"}) != REVIEW_FIELDS
            or note["schema"] != "gamebrain.review/1"):
        raise ValueError("Use the GameBrain review note format gamebrain.review/1.")
    fields = REVIEW_IDS[1:] + (("review",) if "review" in note else ())
    for field in fields:
        _review_id(note[field], field)
    if not isinstance(note["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", note["sha256"]):
        raise ValueError("The review note has an invalid snapshot digest.")
    _review_draft(note)
    return json.dumps(note, ensure_ascii=False, sort_keys=True)


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _snapshot(content, digest):
    if _digest(content) != digest:
        raise ValueError("The saved GameBrain snapshot digest is invalid. Preserve the workspace for recovery.")
    return {"packet": json.loads(content), "sha256": digest, "content": content}


class Exchange:
    """Private sidecar for approvals. Call freeze with the live board lock held."""

    def __init__(self, data_dir):
        self.path = Path(data_dir).resolve() / "gamebrain-exchange.sqlite3"

    @staticmethod
    def validate_review_draft(payload):
        _review_draft(payload)

    @contextmanager
    def _database(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _identity(db, board, kind, local):
        saved = db.execute(
            "SELECT opaque FROM exchange_identities WHERE board = ? AND kind = ? AND local = ?",
            (board, kind, local),
        ).fetchone()
        if saved:
            return saved[0]
        opaque = f"{kind}_{uuid.uuid4().hex}"
        db.execute("INSERT INTO exchange_identities VALUES (?, ?, ?, ?)", (board, kind, local, opaque))
        return opaque

    def freeze(self, board, payload):
        board_id = _board_id(board)
        sequence_key, placements = _freeze_fields(board, payload)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # SQLite's default creation mode follows the process umask. Give new
        # local files owner-only permissions where the OS supports POSIX modes.
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._database(write=True) as db:
            for statement in SCHEMA:
                db.execute(statement)
            sequence = self._identity(db, board_id, "sq", sequence_key)
            packet = {
                "schema": "director.sequence/1",
                "project": self._identity(db, board_id, "pr", "board"),
                "sequence": sequence,
                "revision": "",
                "fps": {"numerator": FPS, "denominator": 1},
                "format": payload["format"],
                "placements": [
                    {
                        "placement": self._identity(db, board_id, "plc", frame_id),
                        "shot": self._identity(db, board_id, "sh", shot_id),
                        "frames": count,
                        **fields,
                    }
                    for frame_id, shot_id, count, fields in placements
                ],
            }
            fingerprint = _digest(json.dumps(packet, ensure_ascii=False, sort_keys=True))
            saved = db.execute(
                "SELECT content, digest FROM exchange_snapshots WHERE board = ? AND board_revision = ? AND fingerprint = ?",
                (board_id, payload["revision"], fingerprint),
            ).fetchone()
            if saved:
                return _snapshot(*saved)
            packet["revision"] = f"r_{uuid.uuid4().hex}"
            content = json.dumps(packet, ensure_ascii=False, indent=2) + "\n"
            digest = _digest(content)
            db.execute(
                "INSERT INTO exchange_snapshots VALUES (?, ?, ?, ?, ?, ?, ?)",
                (board_id, packet["revision"], payload["revision"], fingerprint, digest,
                 content, json.dumps([frame_id for frame_id, *_ in placements])),
            )
            return {"packet": packet, "sha256": digest, "content": content}

    @staticmethod
    def _has_snapshots(db):
        return db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'exchange_snapshots'",
        ).fetchone() is not None

    def source_board(self, digest):
        if self.path.is_file():
            with self._database() as db:
                if self._has_snapshots(db):
                    row = db.execute("SELECT board FROM exchange_snapshots WHERE digest = ?", (digest,)).fetchone()
                    if row:
                        return row[0]
        raise ValueError("This cut belongs to another Director workspace.")

    def history(self, board):
        board_id = _board_id(board)
        history = {"snapshots": [], "notes": []}
        if not self.path.is_file():
            return history
        with self._database() as db:
            if self._has_snapshots(db):
                rows = db.execute(
                    "SELECT content, digest, board_revision, frame_ids FROM exchange_snapshots WHERE board = ? ORDER BY rowid",
                    (board_id,),
                )
                history["snapshots"] = [
                    {**_snapshot(content, digest), "board_revision": revision, "frame_ids": json.loads(frame_ids)}
                    for content, digest, revision, frame_ids in rows
                ]
                history["notes"] = [json.loads(content) for (content,) in db.execute(
                    "SELECT content FROM exchange_notes WHERE board = ? ORDER BY rowid", (board_id,),
                )]
        return history

    def review_recovery(self, board, digest):
        board_id = _board_id(board)
        with self._database() as db:
            present = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'exchange_review_recovery'",
            ).fetchone()
            if present:
                result = db.execute(
                    "SELECT cursor, rejected FROM exchange_review_recovery WHERE board = ? AND digest = ?",
                    (board_id, digest),
                ).fetchone()
                if result:
                    return result
        return None, 0

    def save_review_recovery(self, board, digest, cursor, rejected):
        board_id = _board_id(board)
        with self._database(write=True) as db:
            db.execute(RECOVERY_SCHEMA)
            db.execute("""
                INSERT INTO exchange_review_recovery (board, digest, cursor, rejected) VALUES (?, ?, ?, ?)
                ON CONFLICT(board, digest) DO UPDATE SET cursor = excluded.cursor, rejected = excluded.rejected
            """, (board_id, digest, cursor, rejected))

    def receive(self, board, note):
        board_id = _board_id(board)
        content = _review_fields(note)
        unknown = "The review note does not identify a saved snapshot for this Director project."
        if not self.path.is_file():
            raise ValueError(unknown)
        with self._database(write=True) as db:
            if not self._has_snapshots(db):
                raise ValueError(unknown)
            saved = db.execute(
                "SELECT content, digest FROM exchange_snapshots WHERE board = ? AND revision = ?",
                (board_id, note["revision"]),
            ).fetchone()
            if not saved or saved[1] != note["sha256"]:
                raise ValueError(unknown)
            packet = _snapshot(*saved)["packet"]
            if any(note[field] != packet[field] for field in ("project", "sequence")):
                raise ValueError(unknown)
            frame = 0
            for placement in packet["placements"]:
                if placement["placement"] == note["placement"]:
                    if placement["shot"] != note["shot"] or note["offset"] >= placement["frames"]:
                        raise ValueError("The review note shot or frame does not match the saved placement.")
                    frame += note["offset"]
                    break
                frame += placement["frames"]
            else:
                raise ValueError("The review note placement is missing from the saved snapshot.")

            receipt = db.execute(
                "SELECT content FROM exchange_notes WHERE board = ? AND note = ?", (board_id, note["note"]),
            ).fetchone()
            if receipt and receipt[0] != content:
                raise ValueError("The review note ID was already received with different content.")
            if not receipt:
                db.execute("INSERT INTO exchange_notes VALUES (?, ?, ?)", (board_id, note["note"], content))
            return {"duplicate": bool(receipt), "frame": frame}
