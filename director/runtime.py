"""Desktop paths and process-owned workspace locks; no external dependencies."""
import json
import os
from pathlib import Path
import sys


def configure_frozen_certificates():
    # A target Mac/Linux machine may have no Python certificate installation.
    # Retain any owner-supplied trust-store override; never disable verification.
    if getattr(sys, "frozen", False) and not os.environ.get("SSL_CERT_FILE"):
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()


def default_data_dir(source_root):
    override = os.environ.get("DIRECTOR_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if not getattr(sys, "frozen", False):
        return Path(source_root) / "userdata"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Director"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Director"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "director"


class WorkspaceInUse(RuntimeError):
    def __init__(self, url=None):
        self.url = url
        super().__init__("This Director workspace is already open" + (" at " + url if url else "") + ".")


class WorkspaceLock:
    """The OS releases this advisory lock on exit, including an unexpected exit."""
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "desktop.lock"
        self.stream = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        stream = os.fdopen(fd, "r+b")
        if stream.seek(0, 2) == 0:
            stream.write(b"\n")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            return False
        try:
            # A previous process may have left its port in this file. Publish the
            # new owner's URL only after its server is ready.
            stream.truncate(1)
            stream.flush()
        except OSError:
            stream.close()
            raise
        self.stream = stream
        return True

    def record(self, url):
        if self.stream is None:
            raise RuntimeError("Workspace lock is not held.")
        self.stream.seek(1)
        self.stream.write(json.dumps({"pid": os.getpid(), "url": url}).encode())
        self.stream.truncate()
        self.stream.flush()

    def existing_url(self):
        try:
            with self.path.open("rb") as stream:
                stream.seek(1)
                record = json.loads(stream.read(2000))
            url = str(record.get("url", ""))
            # Never open a user-edited arbitrary URL from a lock file.
            from urllib.parse import urlsplit
            parsed = urlsplit(url)
            if parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port and parsed.path in ("", "/") and not parsed.username and not parsed.password:
                return url
        except (OSError, ValueError, TypeError):
            pass
        return None

    def release(self):
        if self.stream is not None:
            stream = self.stream
            self.stream = None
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
