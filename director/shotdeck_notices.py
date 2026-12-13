"""Recent editorial notices from ShotDeck's public Tuesday Drops feed."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
import json
from math import ceil
import os
from pathlib import Path
import re
from tempfile import mkstemp
from threading import Lock, Timer
from time import time
from xml.etree import ElementTree

from .runtime import stop_socket_read
from .shotdeck_titles import MAX_TITLES, parse_titles, validate_cached_title

HOST = "community.shotdeck.com"
FEED_PATH = "/feed/?post_type=tuesday-drops"
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_NOTICES = 10
MAX_CACHE_BYTES = 2 * 1024 * 1024
CACHE_VERSION = 3
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
NOTICE_LINK = re.compile(rf"https://{re.escape(HOST)}/tuesday-drops/[a-z0-9][a-z0-9-]*/?")
ETAG = re.compile(r'(?:W/)?"[\x21\x23-\x7e]{0,180}"')
REFRESH_TTL = 6 * 60 * 60
RETRY_TTL = 5 * 60
NETWORK_TIMEOUT = 6


def fetch_feed(etag):
    # A dedicated HTTPS connection follows no redirects and sends no workspace data.
    connection = HTTPSConnection(HOST, timeout=NETWORK_TIMEOUT)
    try:
        connection.connect()
        deadline = Timer(NETWORK_TIMEOUT, stop_socket_read, args=(connection.sock,))
        deadline.daemon = True
        deadline.start()
        try:
            headers = {"Accept": "application/rss+xml"}
            if etag:
                headers["If-None-Match"] = etag
            connection.request("GET", FEED_PATH, headers=headers)
            with connection.getresponse() as response:
                if response.status == 304 and etag:
                    return None, etag
                if response.status != 200:
                    raise ValueError("ShotDeck feed unavailable.")
                data = response.read(MAX_FEED_BYTES + 1)
                if len(data) > MAX_FEED_BYTES:
                    raise ValueError("ShotDeck feed exceeded its size limit.")
                return data, valid_etag(response.getheader("ETag"))
        finally:
            deadline.cancel()
    finally:
        connection.close()


def valid_notice_link(link):
    return isinstance(link, str) and len(link) <= 512 and NOTICE_LINK.fullmatch(link) is not None


def valid_etag(value):
    return value if isinstance(value, str) and ETAG.fullmatch(value) else None


def parse_feed(data):
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("ShotDeck feed exceeded its size limit.")
    xml = data.decode("utf-8-sig")
    if "<!DOCTYPE" in xml:
        raise ValueError("RSS declarations are not supported.")
    root = ElementTree.fromstring(xml)
    if root.tag != "rss":
        raise ValueError("Expected ShotDeck RSS.")
    candidates = []
    for item in root.findall("./channel/item"):
        title = " ".join((item.findtext("title") or "").split())
        link = (item.findtext("link") or "").strip()
        if not 0 < len(title) <= 300 or not valid_notice_link(link):
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            published = published.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            continue
        candidates.append((published, {"title": title, "date": published.date().isoformat(), "url": link},
                           item.findtext(CONTENT)))
    notices = {}
    for _, notice, content in sorted(candidates, key=lambda entry: entry[0], reverse=True):
        if notice["url"] in notices:
            continue
        if content:
            try:
                titles = parse_titles(content)
            except AssertionError:
                titles = []  # HTMLParser rejects some malformed markup declarations.
            if titles:
                notice["titles"] = titles
        notices[notice["url"]] = notice
        if len(notices) == MAX_NOTICES:
            break
    if not notices:
        raise ValueError("ShotDeck RSS contained no usable notices.")
    return list(notices.values())


class TuesdayDrops:
    def __init__(self, data_dir, *, refresh_enabled):
        self.path = Path(data_dir) / "shotdeck-tuesday-drops.json"
        self.refresh_enabled = refresh_enabled
        self.lock = Lock()
        self.commit_lock = Lock()
        self.closed = False
        self.cached_at, self.notices, self.etag, self.cache_version = self._read_cache()
        self.retry_at = 0

    def load_cache(self):
        return self._read_cache()[:3]

    def _read_cache(self):
        empty = (0, [], None, 0)
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(MAX_CACHE_BYTES + 1)
            if len(raw) > MAX_CACHE_BYTES:
                return empty
            body = json.loads(raw)
            checked_at = body["checked_at"]
            if (type(checked_at) not in (int, float) or not 0 < checked_at <= time()
                    or not isinstance(body["notices"], list) or not 0 < len(body["notices"]) <= MAX_NOTICES):
                return empty
            version = body.get("version", 0)
            notices = []
            for notice in body["notices"]:
                title = notice["title"]
                if not valid_notice_link(notice["url"]) or not isinstance(title, str) or not 0 < len(title) <= 300:
                    return empty
                date = datetime.fromisoformat(notice["date"]).date().isoformat()
                item = {"title": title, "date": date, "url": notice["url"]}
                if "titles" in notice:
                    titles = notice["titles"]
                    if not isinstance(titles, list) or len(titles) > MAX_TITLES:
                        version = 0
                    else:
                        valid_titles = {}
                        for candidate in titles:
                            entry = validate_cached_title(candidate)
                            if entry is None or (entry["kind"], entry["movie_id"]) in valid_titles:
                                version = 0
                                continue
                            if "preview" in candidate and "preview" not in entry:
                                version = 0
                            valid_titles[entry["kind"], entry["movie_id"]] = entry
                        if valid_titles:
                            item["titles"] = list(valid_titles.values())
                notices.append(item)
            return checked_at, notices, valid_etag(body.get("etag")), version
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return empty

    def save_cache(self):
        payload = json.dumps({"version": CACHE_VERSION, "checked_at": self.cached_at,
                              "notices": self.notices, "etag": self.etag}, ensure_ascii=False, separators=(",", ":"))
        raw = payload.encode("utf-8")
        if len(raw) > MAX_CACHE_BYTES:
            return
        fd, staged = mkstemp(dir=self.path.parent, prefix=".shotdeck-notices-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
            os.replace(staged, self.path)
        finally:
            Path(staged).unlink(missing_ok=True)

    def close(self):
        with self.commit_lock:
            self.closed = True

    def snapshot(self, status, next_check):
        delay = max(1, ceil(next_check - time())) if self.refresh_enabled and not self.closed else None
        return {"status": status, "notices": self.notices, "refresh_after": delay}

    def reload_if_newer(self):
        checked_at, notices, etag, version = self._read_cache()
        if checked_at <= self.cached_at:
            return False
        self.cached_at, self.notices, self.etag, self.cache_version = checked_at, notices, etag, version
        return True

    def recent(self):
        with self.lock:
            now = time()
            expired = not self.cached_at or now >= self.cached_at + REFRESH_TTL
            upgrade = self.cache_version != CACHE_VERSION
            if expired or upgrade:
                self.reload_if_newer()
                now = time()
            if (self.cached_at and now < self.cached_at + REFRESH_TTL and
                    (self.cache_version == CACHE_VERSION or not self.refresh_enabled or self.closed)):
                return self.snapshot("fresh", self.cached_at + REFRESH_TTL)
            if self.refresh_enabled and not self.closed and now >= self.retry_at:
                try:
                    incoming, etag = fetch_feed(self.etag)
                    if incoming is None and self.cache_version != CACHE_VERSION:
                        incoming, etag = fetch_feed(None)
                        if incoming is None:
                            raise ValueError("ShotDeck feed requires a full response to upgrade the cache.")
                    notices = self.notices if incoming is None else parse_feed(incoming)
                except (OSError, HTTPException, ValueError, ElementTree.ParseError):
                    self.retry_at = time() + RETRY_TTL
                else:
                    with self.commit_lock:
                        if not self.closed:
                            updated = self.reload_if_newer()
                            if updated and self.cached_at >= now and self.cache_version == CACHE_VERSION:
                                return self.snapshot("fresh", self.cached_at + REFRESH_TTL)
                            self.cached_at, self.notices, self.etag = time(), notices, etag
                            self.cache_version = CACHE_VERSION
                            try:
                                self.save_cache()
                            except OSError:
                                pass  # Current notices are still available for this session.
                            return self.snapshot("fresh", self.cached_at + REFRESH_TTL)
            return self.snapshot("stale" if self.notices else "unavailable", self.retry_at)
