"""Local, offline-first shot library and bounded, restart-safe public-source ingestion."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import html
import ipaddress
import json
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SEED_DIR = Path(__file__).parent / "seeds"
MAX_IMAGE = 16 * 1024 * 1024
USER_AGENT = "Director/1.0 (local open-source cinematic reference library)"
FIELDS = ("film", "year", "director", "cinematographer", "shot_size", "composition",
          "lighting", "time_of_day", "interior_exterior", "location", "aspect_ratio", "genre", "camera_angle", "lens", "camera", "movement")
LIST_FIELDS = ("tags", "colors")


def now():
    return datetime.now(timezone.utc).isoformat()


def clean(value, limit=4000):
    return html.unescape(re.sub(r"<[^>]*>", "", str(value or "")))[:limit].strip()


def image_extension(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Use a PNG, JPEG, or WebP still image.")


def public_url(url):
    """Feeds are public HTTPS only, including redirect destinations."""
    parts = urllib.parse.urlsplit(str(url))
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("Sources and remote images require a public HTTPS URL without credentials.")
    addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Private and local network source addresses are not supported.")
    return str(url)


class PublicRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Catalog:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir = self.data_dir / "media"
        self.media_dir.mkdir(exist_ok=True)
        self.db_path = self.data_dir / "catalog.sqlite3"
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS shots (id TEXT PRIMARY KEY, digest TEXT UNIQUE,
                    origin TEXT UNIQUE, payload TEXT NOT NULL, media TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            """)
            for sid, category in (("commons-screenshots", "Film screenshots"), ("commons-stills", "Film stills")):
                source = dict(id=sid, name="Wikimedia Commons · " + category, kind="commons",
                              category=category, enabled=True, interval_hours=6, cursor={},
                              next_run=0, failures=0, status="Ready", imported=0)
                db.execute("INSERT OR IGNORE INTO sources VALUES (?,?)", (sid, json.dumps(source)))
        seed_manifest = SEED_DIR / "shots.json"
        if seed_manifest.exists():
            for shot in json.loads(seed_manifest.read_text(encoding="utf-8")):
                filename = shot.get("seed_file", "")
                path = SEED_DIR / Path(filename).name
                if path.is_file():
                    self._store(shot, path.read_bytes(), seed_path=path.name)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=20)
        db.execute("PRAGMA busy_timeout=20000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _store(self, payload, data, seed_path=None, trusted_source=False):
        if not isinstance(payload, dict):
            raise ValueError("A shot must be a JSON object.")
        if len(data) > MAX_IMAGE:
            raise ValueError("Images must be 16 MB or smaller.")
        extension = image_extension(data)
        digest = hashlib.sha256(data).hexdigest()
        origin = str(payload.get("origin") or payload.get("image_url") or "")[:2000] or None
        with self._lock, self._db() as db:
            existing = db.execute("SELECT payload FROM shots WHERE digest=? OR origin=?", (digest, origin)).fetchone()
            if existing:
                return json.loads(existing[0])
            sid = "shot-" + digest[:20]
            shot = {key: clean(payload.get(key), 300) for key in FIELDS}
            for key in LIST_FIELDS:
                values = payload.get(key, [])
                if isinstance(values, str):
                    values = values.split(",")
                shot[key] = list(dict.fromkeys(clean(x, 80) for x in values if clean(x, 80)))[:40]
            shot.update(id=sid, title=clean(payload.get("title"), 300) or "Untitled still",
                        description=clean(payload.get("description")),
                        source_name=clean(payload.get("source_name"), 300) or "Personal import",
                        source_url=clean(payload.get("source_url"), 2000),
                        license=clean(payload.get("license"), 300) or "Personal reference — rights retained by owner",
                        license_url=clean(payload.get("license_url"), 2000),
                        attribution=clean(payload.get("attribution"), 2000),
                        added_at=now(), thumbnail_url="/media/" + sid,
                        image_url="/media/" + sid, metadata_origin=clean(payload.get("metadata_origin"), 300) or "User supplied",
                        provenance_kind="licensed_source" if seed_path or trusted_source else "personal_import")
            shot["original_provenance"] = {key: shot[key] for key in ("source_name", "source_url", "license", "license_url", "attribution", "metadata_origin")}
            media = "seed:" + seed_path if seed_path else sid + extension
            if not seed_path:
                # This filename is content-derived; no user supplied path reaches disk.
                (self.media_dir / media).write_bytes(data)
            db.execute("INSERT INTO shots VALUES (?,?,?,?,?)", (sid, digest, origin, json.dumps(shot), media))
            return shot

    def import_shot(self, payload: dict):
        encoded = payload.get("image_base64") or payload.get("data_url") or ""
        if not isinstance(encoded, str) or len(encoded) > (MAX_IMAGE * 4 // 3 + 4096):
            raise ValueError("Provide an image_base64 or data_url image, up to 16 MB.")
        if encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[-1]
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("The image data is not valid base64.") from exc
        return self._store(payload, data)

    def get(self, sid):
        with self._db() as db:
            row = db.execute("SELECT payload FROM shots WHERE id=?", (sid,)).fetchone()
        return json.loads(row[0]) if row else None

    def update_shot(self, sid, payload):
        """Edit local descriptive metadata without rewriting provider provenance/media."""
        if not isinstance(payload, dict):
            raise ValueError("Shot metadata must be an object.")
        rights_fields = ("source_name", "source_url", "license", "license_url", "attribution", "metadata_origin")
        with self._lock, self._db() as db:
            row = db.execute("SELECT payload,origin FROM shots WHERE id=?", (sid,)).fetchone()
            if row is None:
                raise KeyError("Shot not found.")
            shot = json.loads(row[0])
            # Older saved libraries predate provenance_kind. A retained source
            # identity makes those rows conservatively immutable as well.
            sourced = shot.get("provenance_kind") == "licensed_source" or ("provenance_kind" not in shot and bool(row[1]))
            immutable = ("id", "image_url", "thumbnail_url", "added_at", "provenance_kind", "original_provenance")
            for key in immutable + (rights_fields if sourced else ()):
                if key in payload and payload[key] != shot.get(key):
                    raise ValueError("Original source licensing, credit, provenance and image identity are read-only.")
            for key in FIELDS + ("title", "description") + (() if sourced else rights_fields):
                if key in payload:
                    shot[key] = clean(payload[key], 4000 if key == "description" else 2000 if key in rights_fields else 300)
            for key in LIST_FIELDS:
                if key in payload:
                    values = payload[key]
                    if isinstance(values, str):
                        values = values.split(",")
                    if not isinstance(values, list):
                        raise ValueError(key + " must be an array or comma-separated text.")
                    shot[key] = list(dict.fromkeys(clean(v, 80) for v in values if clean(v, 80)))[:40]
            if not shot.get("title"):
                shot["title"] = "Untitled still"
            shot.setdefault("original_provenance", {key: shot.get(key, "") for key in rights_fields})
            shot.setdefault("provenance_kind", "licensed_source" if sourced else "personal_import")
            shot["metadata_edited_at"] = now()
            db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), sid))
            return shot

    def media_path(self, sid):
        with self._db() as db:
            row = db.execute("SELECT media FROM shots WHERE id=?", (sid,)).fetchone()
        if not row:
            return None
        name = row[0]
        path = SEED_DIR / name[5:] if name.startswith("seed:") else self.media_dir / name
        return path if path.is_file() else None

    def search(self, params: dict):
        with self._db() as db:
            all_shots = [json.loads(row[0]) for row in db.execute("SELECT payload FROM shots ORDER BY rowid DESC")]
        q = str(params.get("q", "")).casefold().strip()
        stopwords = set("a an the and of with in on at to for from by is are some looking find me show shots shot still stills scene scenes cinematic film films frame frames image images".split())
        synonym_groups = (
            {"warm", "amber", "gold", "golden", "orange"},
            {"cool", "cold", "blue", "teal", "cyan"},
            {"city", "urban"}, {"gray", "grey"},
            {"closeup", "close-up", "close"},
            {"outdoor", "outside", "exterior"}, {"indoor", "inside", "interior"},
            {"lit", "light", "lighting", "illuminated"},
            {"silhouette", "silhouetted"}, {"dark", "shadow", "shadowy"},
        )
        def stem(token):
            if len(token) > 4 and token.endswith("ies"):
                return token[:-3] + "y"
            if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
                return token[:-1]
            return token
        def tokens(value):
            return [stem(t) for t in re.findall(r"[\w]+", str(value).casefold())]
        query_tokens = [t for t in tokens(q) if t not in stopwords]
        def variants(token):
            result = {token}
            for group in synonym_groups:
                if token in group:
                    result |= group
            return result
        query_variants = [variants(t) for t in query_tokens]
        selected_ids = None
        if "ids" in params:
            selected_ids = set(str(params["ids"]).split(","))
        def relevance(shot):
            # Search only visible cinematic metadata. IDs, URL plumbing, rights text,
            # timestamps and base64 data never create accidental search matches.
            sections = [(shot.get("title", ""), 5), (shot.get("description", ""), 2)]
            sections += [(shot.get(key, ""), 3) for key in FIELDS]
            sections += [(" ".join(shot.get(key, [])), 4) for key in LIST_FIELDS]
            weighted = [(set(tokens(text)), weight) for text, weight in sections]
            total = 0
            for options in query_variants:
                best = max((weight for words, weight in weighted if words & options), default=0)
                if not best:
                    return -1
                total += best
            if q and q in shot.get("title", "").casefold():
                total += 8
            return total
        def matches(shot):
            if selected_ids is not None and shot["id"] not in selected_ids:
                return False
            if query_variants and relevance(shot) < 0:
                return False
            for field in FIELDS + ("source_name",):
                value = str(params.get(field, "")).strip().casefold()
                if value and value != str(shot.get(field, "")).casefold():
                    return False
            for param, field in (("tag", "tags"), ("color", "colors")):
                value = str(params.get(param, "")).casefold()
                if value and value not in [x.casefold() for x in shot.get(field, [])]:
                    return False
            return True
        results = [shot for shot in all_shots if matches(shot)]
        sort = params.get("sort", "relevance" if query_variants else "newest")
        if sort == "relevance":
            results.sort(key=relevance, reverse=True)
        elif sort in ("title", "film", "year"):
            results.sort(key=lambda x: str(x.get(sort, "")).casefold())
        facets = {}
        for field in FIELDS + LIST_FIELDS + ("source_name",):
            values = {}
            for shot in all_shots:
                for value in shot.get(field, []) if field in LIST_FIELDS else [shot.get(field)]:
                    if value:
                        values[str(value)] = values.get(str(value), 0) + 1
            facets[field] = [{"value": v, "count": values[v]} for v in sorted(values, key=str.casefold)]
        try:
            page = max(1, int(params.get("page", 1)))
            page_size = max(1, min(100, int(params.get("page_size", params.get("limit", 36)))))
        except (ValueError, TypeError):
            raise ValueError("Page and page_size must be numbers.")
        offset = (page - 1) * page_size
        return dict(shots=results[offset:offset + page_size], total=len(results), library_total=len(all_shots),
                    page=page, page_size=page_size, pages=(len(results) + page_size - 1) // page_size, facets=facets)

    def source_status(self):
        with self._db() as db:
            sources = [json.loads(r[0]) for r in db.execute("SELECT payload FROM sources ORDER BY id")]
        return {"sources": sources, "scheduler_running": bool(self._thread and self._thread.is_alive()),
                "syncing": self._sync_lock.locked(), "privacy": "Only public source requests leave this computer. Personal stills stay local."}

    def _save_source(self, source):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (source["id"], json.dumps(source)))

    def configure_sources(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
            raise ValueError("Provide a sources array.")
        existing = {s["id"]: s for s in self.source_status()["sources"]}
        updates = []
        for entry in payload["sources"]:
            if not isinstance(entry, dict):
                raise ValueError("Every source must be an object.")
            sid = clean(entry.get("id"), 100) or "feed-" + hashlib.sha256(str(entry.get("url", "")).encode()).hexdigest()[:12]
            old = existing.get(sid, {})
            kind = entry.get("kind", old.get("kind", "json"))
            if kind not in ("json", "commons"):
                raise ValueError("Source kind must be json or commons.")
            url = str(entry.get("url", old.get("url", ""))).strip()
            if kind == "json":
                public_url(url)
            hours = max(1 / 60, min(168, float(entry.get("interval_hours", old.get("interval_hours", 6)))))
            source = dict(old, id=sid, kind=kind, url=url, name=clean(entry.get("name", old.get("name", "Custom JSON feed")), 200),
                          enabled=bool(entry.get("enabled", old.get("enabled", True))), interval_hours=hours,
                          category=clean(entry.get("category", old.get("category", "Film screenshots")), 200))
            if not old or url != old.get("url", "") or kind != old.get("kind") or source["category"] != old.get("category", "Film screenshots"):
                source.update(cursor={}, failures=0, next_run=0, status="Ready", imported=0)
            updates.append(source)
        for source in updates:
            self._save_source(source)
        return self.source_status()

    def _fetch(self, url, max_bytes=MAX_IMAGE, headers=None):
        public_url(url)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        with urllib.request.build_opener(PublicRedirect).open(request, timeout=12) as response:
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("Source response exceeds size limit.")
            return data, dict(response.headers)

    def _json(self, url):
        data, _ = self._fetch(url, 2 * 1024 * 1024)
        return json.loads(data)

    def _commons_page(self, source):
        query = dict(action="query", format="json", generator="categorymembers",
                     gcmtitle="Category:" + source["category"], gcmtype="file", gcmlimit=6,
                     gcmsort="timestamp", gcmdir="older", prop="imageinfo", iiprop="url|extmetadata|mime", iiurlwidth=960)
        query.update(source.get("cursor") or {})
        data = self._json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(query))
        if "error" in data:
            raise ValueError("Commons API: " + clean(data["error"].get("info")))
        rows = []
        for page in data.get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            def val(key):
                return clean(meta.get(key, {}).get("value", ""))
            license_name = val("LicenseShortName")
            # Require affirmative reusable rights; never infer reuse from mere hosting.
            if not re.fullmatch(r"(?:CC BY(?:-SA)? [1-4]\.0|CC0(?: 1\.0)?|Public domain)", license_name, re.I):
                continue
            if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue
            image_url = info.get("thumburl") or info.get("url")
            rows.append(dict(title=page["title"].removeprefix("File:"), film="Uncatalogued film",
                             description=val("ImageDescription"), image_url=image_url,
                             origin="commons:" + str(page["pageid"]), source_name="Wikimedia Commons",
                             source_url=info.get("descriptionurl", ""), license=license_name,
                             license_url=val("LicenseUrl"), attribution=val("Artist") + " · " + val("Credit"),
                             metadata_origin="Wikimedia file metadata; cinematic tags unreviewed", tags=["Community archive"]))
        # At the end, rewind on the next run: dedup allows newly categorised files,
        # even backdated ones, to arrive without relying on a fragile numeric offset.
        return rows, data.get("continue", {})

    def _feed_page(self, source):
        url = (source.get("cursor") or {}).get("next") or source["url"]
        document = self._json(url)
        if isinstance(document, list):
            if len(document) > 100:
                raise ValueError("A feed page may contain at most 100 shots; use next for pagination.")
            return document, {}
        if not isinstance(document, dict) or not isinstance(document.get("shots"), list):
            raise ValueError("JSON feed must contain a shots array.")
        rows = document["shots"]
        if len(rows) > 100:
            raise ValueError("A feed page may contain at most 100 shots; use next for pagination.")
        next_url = urllib.parse.urljoin(url, str(document.get("next") or "")) if document.get("next") else None
        if next_url:
            public_url(next_url)
            if urllib.parse.urlsplit(next_url).netloc != urllib.parse.urlsplit(source["url"]).netloc:
                raise ValueError("Feed pagination must stay on the configured source host.")
        return rows, {"next": next_url} if next_url else {}

    def sync(self, *, due_only=False):
        if not self._sync_lock.acquire(blocking=False):
            return {"status": "already_running", "imported": 0, "sources": []}
        result = {"status": "complete", "imported": 0, "sources": []}
        try:
            for source in self.source_status()["sources"]:
                if not source.get("enabled") or (due_only and source.get("next_run", 0) > time.time()):
                    continue
                # Respect backoff even for manually requested runs.
                if source.get("failures", 0) and source.get("next_run", 0) > time.time():
                    result["sources"].append({"id": source["id"], "status": "backoff", "next_run": source["next_run"]})
                    continue
                imported = 0
                try:
                    rows, cursor = self._commons_page(source) if source["kind"] == "commons" else self._feed_page(source)
                    for row in rows:
                        if not isinstance(row, dict):
                            raise ValueError("Feed shot must be an object.")
                        image_url = row.get("image_url") or row.get("thumbnail_url")
                        if not image_url or not row.get("license") or not row.get("attribution") or not row.get("source_url"):
                            raise ValueError("Feed shots require image_url, source_url, license and attribution.")
                        origin = row.get("origin") or image_url
                        with self._db() as db:
                            if db.execute("SELECT 1 FROM shots WHERE origin=?", (origin,)).fetchone():
                                continue
                            before = db.execute("SELECT COUNT(*) FROM shots").fetchone()[0]
                        image, _ = self._fetch(image_url)
                        self._store(dict(row, origin=origin, source_name=row.get("source_name") or source["name"]), image, trusted_source=True)
                        with self._db() as db:
                            imported += db.execute("SELECT COUNT(*) FROM shots").fetchone()[0] - before
                    source.update(cursor=cursor, failures=0, status="Up to date", last_success=now(), last_error="",
                                  next_run=time.time() + source["interval_hours"] * 3600)
                except Exception as exc:
                    failures = source.get("failures", 0) + 1
                    delay = min(21600, 60 * 2 ** min(failures - 1, 8))
                    if isinstance(exc, urllib.error.HTTPError) and exc.code in (429, 503):
                        try:
                            delay = max(delay, min(86400, int(exc.headers.get("Retry-After", "60"))))
                        except (ValueError, AttributeError):
                            pass
                    source.update(failures=failures, status="Retry scheduled", last_error=clean(str(exc), 500),
                                  next_run=time.time() + delay)
                    result["status"] = "partial"
                source["last_attempt"] = now()
                source["imported"] = source.get("imported", 0) + imported
                self._save_source(source)
                result["imported"] += imported
                result["sources"].append({"id": source["id"], "status": source["status"], "imported": imported,
                                          "error": source.get("last_error", ""), "next_run": source["next_run"]})
            return result
        finally:
            self._sync_lock.release()

    def start_scheduler(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            def worker():
                while not self._stop.wait(15):
                    self.sync(due_only=True)
            self._thread = threading.Thread(target=worker, name="director-source-refresh", daemon=True)
            self._thread.start()

    def stop_scheduler(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)
