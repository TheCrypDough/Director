"""Download media returned for an authenticated Higgsfield job."""

from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException
import ipaddress
import socket
import ssl
from threading import Timer
from time import monotonic
from urllib.parse import urljoin, urlunsplit

from .catalog import https_address
from .desk import MAX_CLIP_BYTES


def _interrupt_read(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _public_address(address):
    address = ipaddress.ip_address(address)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


@contextmanager
def _pinned_get(parts, deadline):
    host = parts.hostname.encode("idna").decode("ascii")
    candidates = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not candidates or any(not _public_address(info[4][0]) for info in candidates):
        raise ValueError("Higgsfield media must use public HTTPS hosting.")
    context = ssl.create_default_context()
    # Resolve once and connect to the checked address while verifying TLS for
    # the original hostname. A redirect is resolved and checked separately.
    for family, kind, protocol, _, endpoint in candidates:
        raw = socket.socket(family, kind, protocol)
        try:
            raw.settimeout(min(5, _remaining(deadline)))
            raw.connect(endpoint)
            raw.settimeout(_remaining(deadline))
            secured = context.wrap_socket(raw, server_hostname=host)
        except OSError:
            raw.close()
            continue
        break
    else:
        raise OSError("Could not connect to the media host")
    with secured, closing(HTTPConnection(host, port=443, timeout=_remaining(deadline))) as connection:
        connection.sock = secured
        timer = Timer(_remaining(deadline), _interrupt_read, args=(secured,))
        timer.daemon = True
        timer.start()
        try:
            path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
            connection.request("GET", path, headers={
                "Accept": "video/mp4, application/octet-stream", "Accept-Encoding": "identity", "Connection": "close",
            })
            with connection.getresponse() as response:
                yield response
        finally:
            timer.cancel()


def fetch_completed_mp4(url):
    """Keep signed URLs in memory and send no provider token, cookies or proxy headers."""
    deadline = monotonic() + 30
    try:
        for _ in range(3):
            if not isinstance(url, str) or len(url) > 8192 or any(ord(char) <= 32 or ord(char) == 127 for char in url):
                raise ValueError("Higgsfield did not return a usable video link.")
            try:
                parts = https_address(url)
            except ValueError:
                raise ValueError("Higgsfield media must use public HTTPS hosting.") from None
            if parts.fragment:
                raise ValueError("Higgsfield did not return a usable video link.")
            with _pinned_get(parts, deadline) as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        break
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise ValueError(f"Higgsfield video download returned HTTP {response.status}. Check the job and try again.")
                size = response.getheader("Content-Length")
                if size is not None and (len(size) > 8 or not size.isascii() or not size.isdecimal() or int(size) > MAX_CLIP_BYTES):
                    raise ValueError("Choose a Higgsfield MP4 up to 32 MiB.")
                data = response.read(MAX_CLIP_BYTES + 1)
                _remaining(deadline)
                if len(data) > MAX_CLIP_BYTES:
                    raise ValueError("Choose a Higgsfield MP4 up to 32 MiB.")
                if size is not None and len(data) != int(size):
                    raise ValueError("The Higgsfield MP4 download was incomplete. Try the same job again.")
                if data[4:8] != b"ftyp":
                    raise ValueError("The completed Higgsfield result is not an MP4.")
                return data
    except (OSError, HTTPException, UnicodeError):
        raise ValueError("Could not download the completed Higgsfield video. Check the job and try again.") from None
    raise ValueError("The Higgsfield video did not resolve within the allowed redirects.")
