"""On-demand public article thumbnails. No member session or disk cache."""
import base64
from collections import OrderedDict
from http.client import HTTPException, HTTPSConnection
import struct
from threading import BoundedSemaphore, Lock, Timer
from urllib.parse import urlsplit

from .runtime import stop_socket_read
from .shotdeck import jpeg_dimensions
from .shotdeck_notices import HOST, NETWORK_TIMEOUT
from .shotdeck_titles import valid_preview_url

MAX_BYTES = 2 * 1024 * 1024
CACHE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 4096 * 2160


def fetch_thumbnail(url):
    # The only permitted source is a validated WordPress upload in public RSS.
    # Do not follow redirects or forward browser cookies and workspace headers.
    if not valid_preview_url(url):
        raise ValueError("Invalid article image link.")
    connection = HTTPSConnection(HOST, timeout=NETWORK_TIMEOUT)
    try:
        connection.connect()
        deadline = Timer(NETWORK_TIMEOUT, stop_socket_read, args=(connection.sock,))
        deadline.daemon = True
        deadline.start()
        try:
            connection.request("GET", urlsplit(url).path, headers={"Accept": "image/jpeg, image/png"})
            with connection.getresponse() as response:
                mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
                if response.status != 200 or mime not in {"image/jpeg", "image/png"}:
                    raise ValueError("Article thumbnail unavailable.")
                data = response.read(MAX_BYTES + 1)
        finally:
            deadline.cancel()
    except (OSError, HTTPException):
        raise ValueError("Could not load the public article thumbnail.") from None
    finally:
        connection.close()
    if len(data) > MAX_BYTES:
        raise ValueError("Article thumbnail exceeds the size limit.")
    if mime == "image/jpeg":
        width, height = jpeg_dimensions(data)
    else:
        if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or not data.endswith(b"IEND\xaeB\x60\x82") or len(data) < 45:
            raise ValueError("Invalid article PNG.")
        width, height = struct.unpack(">II", data[16:24])
    if not width or not height or width * height > MAX_PIXELS or max(width, height) > 8192:
        raise ValueError("Invalid article thumbnail dimensions.")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


class ArticlePreviews:
    def __init__(self, feed):
        self.feed = feed
        self.slots = BoundedSemaphore(3)
        self.lock = Lock()
        self.cache = OrderedDict()
        self.size = 0

    def get(self, params):
        if set(params) != {"kind", "movie_id"} or not all(isinstance(v, str) for v in params.values()):
            raise ValueError("Choose an announced title.")
        with self.feed.commit_lock:
            if not self.feed.refresh_enabled or self.feed.closed:
                raise ValueError("Article previews require an online workspace.")
            url = next((item["preview"] for notice in self.feed.notices
                        for item in notice.get("titles", ()) if item.get("preview")
                        and item["kind"] == params["kind"] and item["movie_id"] == params["movie_id"]), None)
        if not url:
            raise ValueError("The current announcements have no image for this title.")
        with self.lock:
            if url in self.cache:
                self.cache.move_to_end(url)
                return {"data_url": self.cache[url]}
        if not self.slots.acquire(timeout=NETWORK_TIMEOUT):
            raise ValueError("Article previews are busy. Try again.")
        try:
            data = fetch_thumbnail(url)
            with self.lock:
                if url not in self.cache:
                    self.cache[url] = data
                    self.size += len(data)
                    while self.size > CACHE_BYTES or len(self.cache) > 48:
                        self.size -= len(self.cache.popitem(last=False)[1])
            return {"data_url": data}
        finally:
            self.slots.release()
