"""Desktop paths and process-owned workspace locks; no external dependencies."""
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import socket
import sys
from threading import Timer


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

    def running_version(self):
        port = _loopback_port(self.url)
        if port is None:
            return None
        # Legacy lock records contain a port but no version. Use a direct
        # connection without proxies or redirects and keep only the version.
        connection = HTTPConnection("127.0.0.1", port, timeout=0.5)
        deadline = None
        try:
            connection.connect()
            deadline = Timer(0.5, stop_socket_read, args=(connection.sock,))
            deadline.daemon = True
            deadline.start()
            connection.request("GET", "/api/session")
            with connection.getresponse() as response:
                if response.status != 200:
                    return None
                body = response.read(1025)
            if len(body) > 1024:
                return None
            session = json.loads(body)
            version = session.get("version") if isinstance(session, dict) else None
            if isinstance(version, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
                return version
        except (OSError, HTTPException, RecursionError, ValueError):
            pass
        finally:
            if deadline is not None:
                deadline.cancel()
            connection.close()
        return None

    def handoff_message(self, running_version, requested_version):
        if running_version is None:
            return ("This Director workspace is already open, but its running version could not be verified. "
                    f"Close the running Director normally, then try Director {requested_version} again.")
        message = f"Director {running_version} is already open at {self.url}."
        if is_newer_version(running_version, requested_version):
            return message + f" Continue there to keep working with the newer version. This launcher is {requested_version}."
        if running_version != requested_version:
            message += f" Close it normally, then try Director {requested_version} again."
        return message


def is_newer_version(running_version, requested_version):
    return running_version is not None and (
        tuple(map(int, running_version.split("."))) > tuple(map(int, requested_version.split(".")))
    )


def stop_socket_read(sock):
    # The standard HTTP timeout applies to each read. Stop the whole request
    # on schedule even if some bytes keep arriving.
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _loopback_port(url):
    if isinstance(url, str):
        match = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", url)
        if match and 0 < (port := int(match[1])) <= 65535:
            return port
    return None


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
            # Never open a user-edited arbitrary URL from a lock file.
            port = _loopback_port(record.get("url")) if isinstance(record, dict) else None
            if port is not None:
                return f"http://127.0.0.1:{port}"
        except (OSError, ValueError, TypeError, RecursionError):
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
