"""Watch one owner-designated folder for original ShotDeck deck downloads."""
from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import time
import zipfile

from . import shotdeck


DECK_NAME = re.compile(r"[0-9]{1,12}~[0-9]{10}_[0-9a-fA-F]{8}_[^\s/\\:*?\"<>|][^/\\:*?\"<>|]*\.(?i:zip)")
ZIP_NAME = re.compile(r"[^/\\:*?\"<>|]+\.(?i:zip)")
BROWSER_COPY = re.compile(r"(.+) \([1-9][0-9]*\)(\.(?i:zip))")
FRAME_NAME = re.compile(r"([0-9]{2,5}) - [^\s/\\:*?\"<>|][^/\\:*?\"<>|]*\.(?i:jpg|jpeg|png)")
AUTO_BATCH = 2
MANUAL_BATCH = 12
AUTO_SECONDS = 2
MANUAL_SECONDS = 10


@dataclass(frozen=True)
class Selection:
    path: Path
    device: str
    inode: str
    revision: str


class WatchChanged(ValueError):
    """A selected folder changed while its files were being inspected."""


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS shotdeck_deck_watch (
        id INTEGER PRIMARY KEY CHECK (id=1), folder TEXT NOT NULL, device TEXT NOT NULL,
        inode TEXT NOT NULL, revision TEXT NOT NULL, queued INTEGER NOT NULL DEFAULT 0,
        last_checked REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '')""")
    db.execute("""CREATE TABLE IF NOT EXISTS shotdeck_deck_watch_receipts (
        name TEXT PRIMARY KEY, signature TEXT NOT NULL, checked REAL NOT NULL,
        failures INTEGER NOT NULL, retry_at REAL NOT NULL, error TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS shotdeck_deck_watch_followed (name TEXT PRIMARY KEY)""")


def _selection(db):
    row = db.execute("SELECT folder,device,inode,revision FROM shotdeck_deck_watch WHERE id=1").fetchone()
    return Selection(Path(row[0]), *row[1:]) if row else None


def _check_directory(path, *, canonical=False):
    if any(shotdeck.is_link(parent.lstat()) for parent in path.parents):
        raise ValueError("Choose a folder without links or redirected parent folders.")
    return shotdeck.check_inbox_directory(path, canonical=canonical)


def _directory_id(info):
    return str(info.st_dev), str(info.st_ino)


def _same_as_inbox(catalog, db, path, info):
    inbox, _ = shotdeck.inbox_location(catalog, db)
    if path == inbox.absolute():
        return True
    try:
        return os.path.samestat(info, inbox.stat())
    except OSError:
        return False


def configure(catalog, path_or_none):
    """Persist explicit consent for one local directory or revoke it across processes."""
    selected = None
    if path_or_none is not None:
        try:
            path = Path(path_or_none)
            if not path.is_absolute() or path == Path(path.anchor) or str(path).startswith(("//", "\\\\")):
                raise ValueError
            before = _check_directory(path)
            selected = shotdeck.custom_inbox_path(path)
            info = _check_directory(selected, canonical=True)
            if not os.path.samestat(before, info) or not selected.name.isprintable():
                raise ValueError
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            raise ValueError("Choose an existing absolute local folder for ShotDeck deck downloads without links.") from error
    with catalog._inbox_settings() as db:
        current = _selection(db)
        if selected is not None:
            try:
                if not os.path.samestat(info, _check_directory(selected, canonical=True)):
                    raise ValueError
            except (OSError, RuntimeError, ValueError) as error:
                raise ValueError("The selected folder changed. Choose it again.") from error
            if _same_as_inbox(catalog, db, selected, info):
                raise ValueError("Choose a different folder from the existing ShotDeck inbox.")
            if current and current.path == selected and (current.device, current.inode) == _directory_id(info):
                return _status(db)
        db.execute("DELETE FROM shotdeck_deck_watch_receipts")
        db.execute("DELETE FROM shotdeck_deck_watch_followed")
        db.execute("DELETE FROM shotdeck_deck_watch WHERE id=1")
        if selected is not None:
            db.execute("""INSERT INTO shotdeck_deck_watch (id,folder,device,inode,revision)
                          VALUES (1,?,?,?,lower(hex(randomblob(16))))""", (str(selected), *_directory_id(info)))
        return _status(db)


def folder(catalog):
    """Return the private local path for native folder operations."""
    with catalog._db() as db:
        selected = _selection(db)
    return selected.path if selected else None


def _followed(db):
    return [name for (name,) in db.execute("SELECT name FROM shotdeck_deck_watch_followed ORDER BY name")]


def _zip_name(name):
    return isinstance(name, str) and len(name) <= 255 and name.isprintable() and ZIP_NAME.fullmatch(name)


def _candidate_name(name, followed):
    if not _zip_name(name):
        return False
    if DECK_NAME.fullmatch(name) or name in followed:
        return True
    copy = BROWSER_COPY.fullmatch(name)
    return bool(copy and copy[1] + copy[2] in followed)


def _change_followed(db):
    # Invalidate in-flight scans before they can write receipts or repopulate the queue.
    db.execute("UPDATE shotdeck_deck_watch SET revision=lower(hex(randomblob(16))),queued=0 WHERE id=1")


def follow(catalog, path):
    """Approve a named ZIP by validating the selected file in the watched folder."""
    with catalog._db() as db:
        selected = _selection(db)
    if selected is None:
        raise ValueError("Choose a ShotDeck deck watch folder before following a ZIP.")
    try:
        path = Path(path)
        if not path.is_absolute() or path.parent != selected.path or not _zip_name(path.name):
            raise ValueError
        directory = _check_selected_directory(selected)
        with catalog._db() as db:
            _require_selection(catalog, db, selected, directory)
        if not os.path.samestat(directory, path.parent.lstat()):
            raise ValueError
        info = path.lstat()
        if not _regular_download(info):
            raise ValueError
        canonical = path.resolve(strict=True)
        if canonical != path or not _zip_name(canonical.name):
            raise ValueError
        path = selected.path / canonical.name
        signature = shotdeck.file_signature(info)
        if shotdeck.file_signature(path.lstat()) != signature:
            raise ValueError
    except (OSError, RuntimeError, TypeError, ValueError):
        raise ValueError("Choose an existing regular ZIP directly in the ShotDeck deck watch folder.") from None
    if DECK_NAME.fullmatch(path.name):
        raise ValueError("This ShotDeck ZIP filename is already watched automatically.")

    with ExitStack() as stack:
        try:
            _check_selected_directory(selected)
            source, check_signature = stack.enter_context(
                shotdeck.inbox_stream(path, signature, "ShotDeck deck"))
        except (OSError, RuntimeError):
            raise ValueError("The selected ShotDeck ZIP could not be opened. Choose it again.") from None
        try:
            _validate_deck(source, check_images=True)
        except (OSError, RuntimeError, ValueError, *shotdeck.ZIP_READ_ERRORS):
            raise ValueError("Choose a complete ShotDeck ZIP containing numbered JPEG or PNG frames.") from None
        with catalog._inbox_settings() as db:
            _require_selection(catalog, db, selected, directory)
            try:
                _check_selected_directory(selected)
                if not _regular_download(path.lstat()):
                    raise ValueError
                check_signature()
            except (OSError, RuntimeError, ValueError):
                raise ValueError("The selected ShotDeck ZIP changed. Choose it again.") from None
            inserted = db.execute("INSERT OR IGNORE INTO shotdeck_deck_watch_followed VALUES (?)", (path.name,))
            if inserted.rowcount:
                _change_followed(db)
            return _status(db)


def forget(catalog, name):
    """Stop following an explicitly approved filename and its browser copies."""
    if not _zip_name(name):
        raise ValueError("Enter the followed ZIP filename, including its extension.")
    with catalog._inbox_settings() as db:
        deleted = db.execute("DELETE FROM shotdeck_deck_watch_followed WHERE name=?", (name,))
        if deleted.rowcount:
            followed = set(_followed(db))
            receipts = db.execute("SELECT name FROM shotdeck_deck_watch_receipts").fetchall()
            db.executemany("DELETE FROM shotdeck_deck_watch_receipts WHERE name=?",
                           (row for row in receipts if not _candidate_name(row[0], followed)))
            _change_followed(db)
        return _status(db)


def _status(db):
    row = db.execute("SELECT folder,queued,last_checked,error FROM shotdeck_deck_watch WHERE id=1").fetchone()
    if not row:
        return dict(enabled=False, folder_name="", processed=0, failed=0, queued=0, last_error="", last_checked=0.0,
                    followed=[])
    selected, queued, last_checked, error = row
    processed = failed = 0
    if not error:
        processed, failed = db.execute("""SELECT count(*) FILTER (WHERE failures=0),
                                                 count(*) FILTER (WHERE failures>0)
                                          FROM shotdeck_deck_watch_receipts""").fetchone()
        if failed:
            error, = db.execute("""SELECT error FROM shotdeck_deck_watch_receipts WHERE failures>0
                                   ORDER BY checked DESC, name LIMIT 1""").fetchone()
    return dict(enabled=True, folder_name=Path(selected).name, processed=processed, failed=failed,
                queued=queued, last_error=error, last_checked=last_checked, followed=_followed(db))


def status(catalog):
    """Report the last bounded pass using the folder's display name only."""
    with catalog._db() as db:
        db.execute("BEGIN")
        return _status(db)


def _require_selection(catalog, db, selected, directory):
    if _selection(db) != selected or _same_as_inbox(catalog, db, selected.path, directory):
        raise WatchChanged("The ShotDeck deck watch folder selection changed.")


def _check_selected_directory(selected):
    directory = _check_directory(selected.path, canonical=True)
    if _directory_id(directory) != (selected.device, selected.inode):
        raise WatchChanged("The ShotDeck deck watch folder changed. Choose it again.")
    return directory


def _regular_download(info):
    return stat.S_ISREG(info.st_mode) and not shotdeck.is_link(info) and info.st_nlink == 1


def _scan(selected, followed):
    files = {}
    with os.scandir(selected.path) as entries:
        for index, entry in enumerate(entries):
            if index >= shotdeck.INBOX_MAX_ENTRIES:
                raise ValueError("The ShotDeck deck watch folder has too many entries. Choose a smaller folder.")
            name = entry.name
            if not _candidate_name(name, followed):
                continue
            try:
                # Windows directory entries can omit inode and device information.
                info = Path(entry.path).lstat()
            except OSError:
                # A single locked or disappearing download can wait for the next scan.
                continue
            if _regular_download(info):
                files[name] = shotdeck.file_signature(info)
    _check_selected_directory(selected)
    return files


def _validate_deck(stream, *, check_images=False):
    stream.seek(0, os.SEEK_END)
    if stream.tell() > shotdeck.MAX_ARCHIVE:
        raise ValueError("The ShotDeck deck exceeds 256 MiB.")
    stream.seek(0)
    if stream.read(4) != b"PK\x03\x04":
        raise ValueError("Choose a complete original ShotDeck deck ZIP.")
    # Bound the directory before ZipFile allocates its entries, as in the inbox importer.
    end = zipfile._EndRecData(stream)
    if (end is None or end[zipfile._ECD_ENTRIES_TOTAL] > shotdeck.MAX_ENTRIES
            or end[zipfile._ECD_SIZE] > 8 * 1024 * 1024):
        raise ValueError("The ShotDeck deck ZIP is incomplete or exceeds the directory limit.")
    with zipfile.ZipFile(stream) as pack:
        images = shotdeck.image_members(pack)
        numbers = set()
        for member in images:
            match = FRAME_NAME.fullmatch(member.filename)
            mode = stat.S_IFMT(member.external_attr >> 16)
            if not match or mode not in (0, stat.S_IFREG) or member.external_attr & 0x410:
                raise ValueError("The ShotDeck deck must contain numbered JPEG or PNG images at the top level.")
            numbers.add(int(match[1]))
        if len(images) != len(pack.infolist()) or numbers != set(range(1, len(images) + 1)):
            raise ValueError("The ShotDeck deck must contain one numbered image per frame in sequence.")
        if check_images:
            for member in images:
                extension = ".png" if member.filename.lower().endswith(".png") else ".jpg"
                shotdeck.check_reference_image(pack.read(member), extension)


def _write_receipt(db, name, signature, failures, error):
    checked = time.time()
    retry = checked + min(3600, 60 * 2 ** min(failures - 1, 6)) if failures else 0
    db.execute("INSERT OR REPLACE INTO shotdeck_deck_watch_receipts VALUES (?,?,?,?,?,?)",
               (name, signature, checked, failures, retry, error))
    db.execute("UPDATE shotdeck_deck_watch SET queued=max(0,queued-1) WHERE id=1")


def _import(catalog, selected, directory, name, signature):
    path = selected.path / name

    def check_file():
        _check_selected_directory(selected)
        if not _regular_download(path.lstat()):
            raise ValueError("The ShotDeck deck is no longer a regular local file.")

    with catalog._db() as db:
        _require_selection(catalog, db, selected, directory)
    check_file()
    with shotdeck.inbox_stream(path, signature, "ShotDeck deck") as (source, check_signature):
        _validate_deck(source)
        check_file()
        check_signature()
        with catalog._db() as db:
            _require_selection(catalog, db, selected, directory)

        def complete(db):
            _require_selection(catalog, db, selected, directory)
            check_file()
            check_signature()
            _write_receipt(db, name, signature, 0, "")

        return shotdeck.import_deck(catalog, source, complete=complete)


def _record_scan_error(catalog, selected, message):
    with catalog._db() as db:
        db.execute("""UPDATE shotdeck_deck_watch SET queued=0,last_checked=?,error=?
                      WHERE id=1 AND revision=?""", (time.time(), message, selected.revision))


def refresh(catalog, *, manual=False):
    """Handle an intentionally small batch of candidate archives, without altering downloads."""
    result = dict(attempted=0, imported=0, enriched=0)
    with catalog._db() as db:
        db.execute("BEGIN")
        selected = _selection(db)
        followed = set(_followed(db))
    if selected is None:
        return dict(result, **status(catalog))

    deadline = time.monotonic() + (MANUAL_SECONDS if manual else AUTO_SECONDS)
    limit = MANUAL_BATCH if manual else AUTO_BATCH
    try:
        directory = _check_selected_directory(selected)
        with catalog._db() as db:
            if _selection(db) != selected:
                raise WatchChanged("The ShotDeck deck watch folder selection changed.")
            if _same_as_inbox(catalog, db, selected.path, directory):
                raise ValueError("The deck watch folder is already handled by the ShotDeck inbox.")
        files = _scan(selected, followed)
    except (OSError, RuntimeError, ValueError) as error:
        message = "The ShotDeck deck watch folder is unavailable. Check the selected folder."
        if isinstance(error, ValueError):
            message = str(error)
        _record_scan_error(catalog, selected, message)
        return dict(result, **status(catalog))

    candidates = []
    checked = time.time()
    try:
        with catalog._db() as db:
            db.execute("BEGIN IMMEDIATE")
            _require_selection(catalog, db, selected, directory)
            records = {name: (sig, failures, retry) for name, sig, failures, retry in db.execute(
                "SELECT name,signature,failures,retry_at FROM shotdeck_deck_watch_receipts")}
            db.executemany("DELETE FROM shotdeck_deck_watch_receipts WHERE name=?",
                           ((name,) for name, (sig, _, _) in records.items() if files.get(name) != sig))
            for name, signature in files.items():
                previous, failures, retry = records.get(name, (None, 0, 0))
                if previous != signature or failures and retry <= checked:
                    candidates.append((failures if previous == signature else 0, name, signature))
            db.execute("UPDATE shotdeck_deck_watch SET queued=?,last_checked=?,error='' WHERE id=1",
                       (len(candidates), checked))
    except WatchChanged:
        return dict(result, **status(catalog))

    for failures, name, signature in sorted(candidates):
        if result["attempted"] >= limit or (result["attempted"] and time.monotonic() >= deadline):
            break
        result["attempted"] += 1
        try:
            counts = _import(catalog, selected, directory, name, signature)
        except WatchChanged:
            break
        except (OSError, RuntimeError, ValueError, *shotdeck.ZIP_READ_ERRORS):
            with catalog._db() as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    _require_selection(catalog, db, selected, directory)
                except WatchChanged:
                    break
                _write_receipt(db, name, signature, failures + 1,
                               "A candidate deck could not be imported as a complete original ShotDeck ZIP.")
        else:
            result["imported"] += counts["imported"]
            result["enriched"] += counts.get("enriched", 0)
    return dict(result, **status(catalog))
