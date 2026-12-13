"""HTTP integration tests through the same entry points used by the browser."""
import base64
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.server import LocalServer
from director.shotdeck_notices import MAX_FEED_BYTES, REFRESH_TTL, RETRY_TTL, TuesdayDrops
from media_fixtures import JPEG, PATTERN_JPEG


class WorkspaceHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Completed-job fixtures replace the legacy MCP client on this server.
        with patch.dict(os.environ, {"DIRECTOR_HIGGSFIELD_CLIENT_ID": ""}):
            self.server = LocalServer(0, Path(self.temp.name), schedule=False)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.token = self.fetch("/api/session")["token"]

    def fetch(self, path, data=None, method=None, *, origin=None):
        headers = {}
        if data is not None:
            headers = {"Content-Type": "application/json", "X-Director-Token": self.token}
        if origin is not None:
            headers["Origin"] = origin
        request = urllib.request.Request(self.server.origin + path,
                                         data=None if data is None else json.dumps(data).encode(),
                                         method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=20) as result:
            return json.load(result)

    def test_shotdeck_editorial_notices_are_bounded_and_survive_feed_failure(self):
        rss = (Path(__file__).parent / "fixtures" / "shotdeck_tuesday_drops.xml").read_bytes()
        path = "/api/shotdeck/tuesday-drops"
        feed_clock = 1_800_000_000
        etag = 'W/"fixture"'
        with patch("director.shotdeck_notices.time", return_value=feed_clock) as clock, \
             patch("director.shotdeck_notices.fetch_feed", return_value=(rss, etag)) as fetch_feed:
            self.assertEqual(self.fetch(path, {}), {"status": "unavailable", "notices": [], "refresh_after": None})
            fetch_feed.assert_not_called()
            self.server.shotdeck_notices.refresh_enabled = True
            with self.assertRaises(urllib.error.HTTPError) as denied:
                self.fetch(path, {}, origin="https://unrelated.example")
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            fetch_feed.assert_not_called()

            fresh = self.fetch(path, {})
            self.assertEqual(fresh["status"], "fresh")
            self.assertEqual(fresh["refresh_after"], REFRESH_TTL)
            self.assertEqual(fresh["notices"], [
                {"title": "Studio stories & screen tests", "date": "2026-12-01",
                 "url": "https://community.shotdeck.com/tuesday-drops/studio-stories/"},
                {"title": "Last month's notice", "date": "2026-11-03",
                 "url": "https://community.shotdeck.com/tuesday-drops/last-month/"},
            ])
            self.assertEqual(self.fetch(path, {}), fresh)
            self.assertEqual(self.fetch("/api/shots")["total"], 0)
            fetch_feed.assert_called_once_with(None)

            clock.return_value += REFRESH_TTL
            fetch_feed.return_value = (None, etag)
            self.assertEqual(self.fetch(path, {}), fresh)
            fetch_feed.assert_called_with(etag)

            clock.return_value += REFRESH_TTL
            fetch_feed.return_value = (b"<!DOCTYPE rss [<!ENTITY blocked SYSTEM 'https://example.invalid'>]><rss/>", None)
            stale = dict(fresh, status="stale", refresh_after=RETRY_TTL)
            self.assertEqual(self.fetch(path, {}), stale)
            self.assertEqual(self.fetch(path, {}), stale)
            self.assertEqual(fetch_feed.call_count, 3)
            self.server.shotdeck_notices = TuesdayDrops(self.server.catalog.data_dir, refresh_enabled=False)
            self.assertEqual(self.fetch(path, {}), dict(stale, refresh_after=None))
            self.assertEqual(fetch_feed.call_count, 3)

            clock.return_value += RETRY_TTL
            self.server.shotdeck_notices.refresh_enabled = True
            fetch_feed.return_value = (b" " * (MAX_FEED_BYTES + 1), None)
            self.assertEqual(self.fetch(path, {}), stale)
            fetch_feed.assert_called_with(etag)

            clock.return_value += RETRY_TTL
            fetch_feed.return_value = (rss.replace(b"Studio stories", b"New studio stories"), None)
            self.assertEqual(self.fetch(path, {})["notices"][0]["title"], "New studio stories & screen tests")

    def test_article_preview_requires_a_cached_title_and_never_enters_the_catalog(self):
        path = "/api/shotdeck/tuesday-drops"
        endpoint = path + "/preview"
        key = {"kind": "movie", "movie_id": "42"}
        url = "https://community.shotdeck.com/wp-content/uploads/2026/12/night.jpeg"
        feed = self.server.shotdeck_notices
        feed.notices = [{"titles": [dict(key, title="Fog", preview=url)]}]
        feed.cached_at = time.time()
        with patch("director.drop_previews.fetch_thumbnail", return_value="data:image/jpeg;base64,YWJj") as load:
            with self.assertRaises(urllib.error.HTTPError):
                self.fetch(endpoint, key)
            self.assertNotIn("preview", self.fetch(path, {})["notices"][0]["titles"][0])
            feed.refresh_enabled = True
            with patch.object(feed, "recent", return_value={"notices": feed.notices}):
                self.assertIs(self.fetch(path, {})["notices"][0]["titles"][0]["preview"], True)
            for payload in (dict(key, url=url), dict(key, movie_id="43"), dict(key, kind="tv"), {}):
                with self.assertRaises(urllib.error.HTTPError):
                    self.fetch(endpoint, payload)
            load.assert_not_called()
            first = self.fetch(endpoint, key)
            self.assertEqual(first, self.fetch(endpoint, key))
            load.assert_called_once_with(url)
            self.assertEqual(self.fetch("/api/shots")["total"], 0)
            feed.notices = []
            with self.assertRaises(urllib.error.HTTPError):
                self.fetch(endpoint, key)

    def test_drop_titles_match_only_active_local_releases_without_changing_the_cache(self):
        def still(number, year, media_type="Movie", provenance="shotdeck_reference"):
            image = JPEG[:2] + b"\xff\xfe\x00\x03" + bytes([number]) + JPEG[2:]
            return self.fetch("/api/shots", {
                "title": f"Frame {number}", "provenance_kind": provenance, "media_type": media_type,
                "film": "Tide Line", "year": year, "image_base64": base64.b64encode(image).decode()})

        older = still(1, "1980")
        current = still(2, "2026")
        newest = still(3, "2026")
        still(4, "2026", provenance="director_original")
        titles = [{"title": "TIDE LINE", "year": year, "kind": kind, "movie_id": identity,
                   "url": f"https://shotdeck.com/shots?{kind}={identity}~Tide+Line"}
                  for identity, year, kind in [("1", "1980", "movie"), ("2", "2026", "movie"),
                                               ("3", "", "movie"), ("4", "2008", "tv")]]
        snapshot = {"status": "fresh", "notices": [{"titles": titles}], "refresh_after": 200}
        path = "/api/shotdeck/tuesday-drops"
        with patch.object(self.server.shotdeck_notices, "recent", return_value=snapshot):
            matches = self.fetch(path, {})["notices"][0]["titles"]
            self.assertEqual(matches[0]["local"]["cover"], older["id"])
            self.assertEqual(matches[1]["local"], {"count": 2, "cover": newest["id"],
                                                  "year": "2026", "film": "Tide Line"})
            self.assertEqual(matches[2:], titles[2:])
            self.assertTrue(all("local" not in item for item in titles))
            self.fetch("/api/shot-lifecycle", {"ids": [newest["id"]], "action": "archive"})
            matches = self.fetch(path, {})["notices"][0]["titles"]
            self.assertEqual(matches[1]["local"]["count"], 1)
            self.assertEqual(matches[1]["local"]["cover"], current["id"])
            still(5, "2008", "Movie")
            self.assertNotIn("local", self.fetch(path, {})["notices"][0]["titles"][3])
            still(6, "2026", "TV")
            self.assertNotIn("local", self.fetch(path, {})["notices"][0]["titles"][1])
            titles.append(dict(titles[0], movie_id="5", url="https://shotdeck.com/shots?movie=5~Tide+Line"))
            self.assertNotIn("local", self.fetch(path, {})["notices"][0]["titles"][0])

    def test_yearless_drop_links_a_single_release_and_withholds_ambiguous_ones(self):
        shot = self.fetch("/api/shots", {
            "title": "Frame", "film": "Straße", "year": "2026", "provenance_kind": "shotdeck_reference",
            "image_base64": base64.b64encode(JPEG).decode()})
        titles = [{"title": "STRASSE", "year": "", "kind": "tv", "movie_id": "1",
                   "url": "https://shotdeck.com/shots?tv=1~Strasse"}]
        snapshot = {"notices": [{"titles": titles}]}
        path = "/api/shotdeck/tuesday-drops"
        with patch.object(self.server.shotdeck_notices, "recent", return_value=snapshot):
            self.assertEqual(self.fetch(path, {})["notices"][0]["titles"][0]["local"]["cover"], shot["id"])
            titles.append(dict(titles[0], movie_id="2"))
            self.assertEqual(self.fetch(path, {}), snapshot)

    def test_shotdeck_editorial_refresh_cannot_write_after_workspace_closes(self):
        feed = self.server.shotdeck_notices
        feed.refresh_enabled = True
        rss = (Path(__file__).parent / "fixtures" / "shotdeck_tuesday_drops.xml").read_bytes()
        started = threading.Event()
        release = threading.Event()

        def delayed_fetch(etag):
            started.set()
            if not release.wait(5):
                raise TimeoutError("Fixture was not released.")
            return rss, None

        with patch("director.shotdeck_notices.fetch_feed", side_effect=delayed_fetch), ThreadPoolExecutor() as workers:
            future = workers.submit(self.fetch, "/api/shotdeck/tuesday-drops", {})
            try:
                self.assertTrue(started.wait(5))
                feed.close()
            finally:
                release.set()
            self.assertEqual(future.result()["notices"], [])
        self.assertFalse(feed.path.exists())

    def test_image_search_download_requires_local_origin_and_explicit_action(self):
        endpoint = self.server.origin + "/api/semantic-model/install"
        content = {"Content-Type": "application/json", "X-Director-Token": self.token}
        with patch.object(self.server.semantic_model, "install", return_value={"model_state": "ready"}) as install:
            for origin in (None, "https://unrelated.example"):
                headers = dict(content, Origin=origin) if origin else content
                request = urllib.request.Request(endpoint, data=b'{"confirmed":true}', headers=headers)
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    urllib.request.urlopen(request, timeout=20)
                self.assertEqual(denied.exception.code, 403)
            self.assertEqual(install.call_count, 0)
            headers = dict(content, Origin=self.server.origin)
            request = urllib.request.Request(endpoint, data=b"{}", headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as malformed:
                urllib.request.urlopen(request, timeout=20)
            self.assertEqual(malformed.exception.code, 400)
            self.assertEqual(install.call_count, 0)
            request = urllib.request.Request(endpoint, data=b'{"confirmed":true}', headers=headers)
            with urllib.request.urlopen(request, timeout=20) as result:
                self.assertEqual(json.load(result), {"model_state": "ready"})
            install.assert_called_once_with()

    def test_shot_lifecycle_keeps_pins_pixels_and_attribution_and_filters_active_views(self):
        endpoint = "/api/shot-lifecycle"
        payload = dict(image_base64=base64.b64encode(JPEG).decode(), title="Rare lantern",
                       film="Night Passage", provenance_kind="shotdeck_reference", shot_size="Wide shot",
                       lifecycle_state="trashed")
        reference = self.fetch("/api/shots", payload)
        original = self.fetch("/api/shots", dict(image_base64=base64.b64encode(PATTERN_JPEG).decode(),
                                               title="Morning view", film="Original frames",
                                               provenance_kind="director_original"))
        sid, other = reference["id"], original["id"]
        board = self.fetch("/api/studio/boards", {"title": "Existing board", "frames": [{"shot_id": sid}]})["board"]
        self.assertEqual(self.fetch("/api/shots?q=lantern")["total"], 1)
        self.assertEqual(self.fetch("/api/shotdeck/status")["total"], 1)

        raw = urllib.request.Request(self.server.origin + endpoint, data=json.dumps(
            {"ids": [sid], "action": "archive"}).encode(), headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(raw, timeout=20)
        self.assertEqual(denied.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.fetch(endpoint, {"ids": [sid, "missing"], "action": "archive"})
        self.assertEqual(missing.exception.code, 404)
        self.assertEqual(self.fetch("/api/shots?q=lantern")["total"], 1)
        with self.assertRaises(urllib.error.HTTPError) as malformed:
            self.fetch(endpoint, {"ids": [sid, {}], "action": "trash"})
        self.assertEqual(malformed.exception.code, 400)

        result = self.fetch(endpoint, {"ids": [sid, other, sid], "action": "archive"})
        self.assertEqual(result, {"ids": [sid, other], "state": "archived", "changed": 2})
        query = endpoint + "?state=archived&page_size=1"
        first, second = self.fetch(query), self.fetch(query + "&page=2")
        self.assertEqual((first["total"], first["pages"], second["page"]), (2, 2, 2))
        self.assertEqual({first["shots"][0]["id"], second["shots"][0]["id"]}, {sid, other})
        self.assertEqual(first["shots"][0]["lifecycle_state"], "archived")
        self.assertTrue(first["shots"][0]["lifecycle_at"])
        self.assertEqual(first["counts"], {"archived": 2, "trashed": 0})
        self.assertEqual(self.fetch(query + "&page=1000")["shots"], [])
        self.assertEqual(self.fetch("/api/shots?q=lantern")["total"], 0)
        self.assertEqual(self.fetch("/api/shots?film=Night+Passage")["total"], 0)
        self.assertEqual(self.fetch("/api/shots?ids=" + sid)["total"], 0)
        self.assertEqual(self.fetch("/api/library-size")["count"], 0)
        self.assertEqual(self.fetch("/api/titles")["titles"], [])
        self.assertEqual(self.fetch("/api/title-details?film=Night+Passage")["editions"], [])
        self.assertEqual(self.fetch("/api/shotdeck/status")["total"], 0)
        self.assertEqual(self.fetch("/api/shotdeck/feed")["shots"], [])

        duplicate = self.fetch("/api/shots", payload)
        self.assertEqual(duplicate["id"], sid)
        edited = self.fetch("/api/shots/" + sid, {"description": "An edited lamp", "lifecycle_state": "active",
                                                  "lifecycle_at": "fake"}, "PUT")
        self.assertEqual(edited["lifecycle_state"], "archived")
        self.assertNotEqual(edited["lifecycle_at"], "fake")
        self.assertEqual(self.fetch("/api/shots?q=lamp")["total"], 0)
        unchanged = self.fetch(endpoint, {"ids": [sid], "action": "archive"})
        self.assertEqual(unchanged["changed"], 0)
        self.fetch(endpoint, {"ids": [sid], "action": "trash"})
        trash = self.fetch(endpoint + "?state=trashed")
        self.assertEqual(trash["counts"], {"archived": 1, "trashed": 1})
        self.assertEqual(trash["shots"][0]["original_provenance"], reference["original_provenance"])
        inspected = self.fetch("/api/shots/" + sid)
        self.assertEqual(inspected["id"], sid)
        self.assertEqual(inspected["lifecycle_state"], "trashed")
        self.assertEqual(inspected["lifecycle_at"], trash["shots"][0]["lifecycle_at"])
        self.assertEqual(self.fetch("/api/studio/boards/" + board["id"])["board"]["frames"], board["frames"])
        with urllib.request.urlopen(self.server.origin + "/media/" + sid, timeout=20) as stream:
            self.assertEqual(stream.read(), JPEG)

        resumed = self.fetch(endpoint, {"ids": [sid], "action": "restore"})
        self.assertEqual(resumed["state"], "active")
        self.assertNotIn("lifecycle_state", self.fetch("/api/shots/" + sid))
        self.assertEqual(self.fetch("/api/shots?q=lamp")["shots"][0]["id"], sid)
        self.assertEqual(self.fetch("/api/shotdeck/feed")["shots"][0]["id"], sid)
        self.assertEqual(self.fetch("/api/shotdeck/status")["total"], 1)
        self.assertEqual(self.fetch("/api/titles")["titles"][0]["title"], "Night Passage")
        self.assertEqual(self.fetch("/api/title-details?film=Night+Passage")["editions"][0]["cover"], "/media/" + sid)
        self.assertEqual(self.fetch(endpoint + "?state=trashed")["total"], 0)

    def test_title_details_are_persistent_and_scoped_to_the_catalog_edition(self):
        fixtures = (
            ("a" * 20, "Straße", "1997", "Movie", "shotdeck_reference"),
            ("b" * 20, "STRASSE", "2026", "Movie", "shotdeck_reference"),
            ("c" * 20, "Straße", "2026", "TV", "shotdeck_reference"),
            ("d" * 20, "Straße", "2026", "Movie", "director_original"),
            ("e" * 20, "Straße", "", "", "director_original"),
        )
        with self.server.catalog._db() as db:
            for suffix, film, year, media_type, provenance_kind in fixtures:
                sid = "shot-" + suffix
                db.execute("INSERT INTO shots VALUES (?, NULL, NULL, ?, 'reference.jpg')",
                           (sid, json.dumps(dict(id=sid, film=film, title=film, year=year,
                                                 media_type=media_type, provenance_kind=provenance_kind, shot_size="",
                                                 added_at="2026-12-03T09:00:00Z"))))
        old_titles = self.fetch("/api/titles")
        endpoint = "/api/title-details"

        def list_details(collection):
            result = self.fetch(endpoint + "?" + urllib.parse.urlencode({"collection": collection, "film": "STRASSE"}))
            return {(edition["year"], edition["media_type"]): edition for edition in result["editions"]}

        initial = list_details("all")
        self.assertEqual(set(initial), {("1997", "Movie"), ("2026", "Movie"), ("2026", "TV"), ("", "Unclassified")})
        self.assertEqual(initial["2026", "Movie"]["cover"], "/media/shot-" + "d" * 20)
        self.assertEqual(initial["1997", "Movie"]["synopsis"], "")
        self.assertEqual(initial["1997", "Movie"]["links"], [])
        self.assertEqual(initial["1997", "Movie"]["revision"], 0)
        payload = dict(collection="shotdeck", film="  Straße ", year="2026", media_type="Movie",
                       synopsis="First line.\nSecond line.", links=[{"label": "Official source", "url": "https://watch.example.com/t/26"}],
                       revision=0)
        saved = self.fetch(endpoint, payload)
        self.assertEqual(saved, {"year": "2026", "media_type": "Movie", "revision": 1, "synopsis": payload["synopsis"],
                                 "links": payload["links"], "cover": "/media/shot-" + "b" * 20})
        with self.server.catalog._db() as db:
            self.assertEqual(db.execute("SELECT film_key, year_key FROM title_details").fetchall(), [("Straße", "2026")])
        originals = list_details("director_originals")
        self.assertEqual(originals["2026", "Movie"]["synopsis"], saved["synopsis"])
        self.assertEqual(originals["2026", "Movie"]["cover"], "/media/shot-" + "d" * 20)
        self.assertEqual(originals["", "Unclassified"]["links"], [])
        self.assertEqual(list_details("shotdeck")["2026", "TV"]["revision"], 0)
        self.assertEqual(list_details("shotdeck")["1997", "Movie"]["synopsis"], "")
        self.assertEqual(self.fetch("/api/titles"), old_titles)
        self.assertEqual(self.fetch(endpoint + "?collection=all&film=Unknown"), {"editions": []})
        with self.assertRaises(urllib.error.HTTPError) as stale:
            self.fetch(endpoint, dict(payload, synopsis="Overwrite attempt"))
        self.assertEqual(stale.exception.code, 409)
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.fetch(endpoint, dict(payload, collection="director_originals", year="1997"))
        self.assertEqual(missing.exception.code, 404)
        reopened = self.server.title_details.__class__(Catalog(Path(self.temp.name)))
        reopened_editions = reopened.list({"collection": "shotdeck", "film": "straße"})["editions"]
        self.assertIn(saved, reopened_editions)
        cleared = self.fetch(endpoint, dict(payload, synopsis="", links=[], revision=1))
        self.assertEqual((cleared["synopsis"], cleared["links"], cleared["revision"]), ("", [], 2))
        ready = threading.Barrier(2)

        def compete(synopsis, collection):
            ready.wait(timeout=5)
            try:
                return self.fetch(endpoint, dict(payload, collection=collection, synopsis=synopsis, revision=2))
            except urllib.error.HTTPError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(compete, "First draft", "shotdeck")
            second = pool.submit(compete, "Second draft", "director_originals")
            outcomes = first.result(), second.result()
        self.assertIn(409, outcomes)
        winner, = (outcome for outcome in outcomes if isinstance(outcome, dict))
        latest = list_details("all")["2026", "Movie"]
        self.assertEqual((latest["synopsis"], latest["revision"]), (winner["synopsis"], 3))

    def test_title_details_preserve_a_legacy_alias_and_require_exact_spelling_on_ambiguity(self):
        self.fetch("/api/shots", {"title": "Still", "film": "Straße", "year": "Edition A", "media_type": "Movie",
                                  "image_base64": base64.b64encode(JPEG).decode()})
        endpoint = "/api/title-details"
        with self.server.catalog._db() as db:
            db.execute("INSERT INTO title_details VALUES (?,?,?,?,'[]',?)",
                       ("strasse", "edition a", "Movie", "Legacy synopsis", 7))

        def details(film):
            return self.fetch(endpoint + "?" + urllib.parse.urlencode({"film": film}))["editions"][0]

        body = dict(film="Straße", year="Edition A", media_type="Movie", synopsis="Edited legacy synopsis",
                    links=[], revision=7)
        legacy = details("Straße")
        self.assertEqual((legacy["synopsis"], legacy["revision"]), ("Legacy synopsis", 7))
        self.assertEqual(self.fetch(endpoint, body)["revision"], 8)
        with self.server.catalog._db() as db:
            self.assertEqual(db.execute("SELECT film_key, year_key, revision FROM title_details").fetchall(),
                             [("strasse", "edition a", 8)])
            db.execute("INSERT INTO title_details VALUES (?,?,?,?,'[]',?)",
                       ("Straße", "Edition A", "Movie", "Exact spelling synopsis", 3))

        self.assertEqual(details("Straße")["synopsis"], "Exact spelling synopsis")
        with self.assertRaises(urllib.error.HTTPError) as ambiguous:
            self.fetch(endpoint, dict(body, film="STRASSE", revision=0))
        self.assertEqual(ambiguous.exception.code, 409)
        edited = self.fetch(endpoint, dict(body, synopsis="Updated exact spelling", revision=3))
        self.assertEqual(edited["revision"], 4)
        with self.server.catalog._db() as db:
            self.assertEqual(db.execute("SELECT revision FROM title_details ORDER BY revision").fetchall(), [(4,), (8,)])

    def test_title_details_reject_unsafe_links_and_unauthenticated_writes(self):
        self.fetch("/api/shots", {"title": "Still", "film": "Test title", "year": "2004", "media_type": "Movie",
                                  "image_base64": base64.b64encode(JPEG).decode()})
        endpoint = "/api/title-details"
        body = dict(collection="all", film="Test title", year="2004", media_type="Movie",
                    synopsis="Locally written.", revision=0, links=[])
        request = urllib.request.Request(self.server.origin + endpoint, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as unauthenticated:
            urllib.request.urlopen(request, timeout=20)
        self.assertEqual(unauthenticated.exception.code, 403)
        invalid = ("http://watch.example.com/", "javascript:alert(1)", "//watch.example.com",
                   "https://user@watch.example.com/", "https://@watch.example.com/", "https://localhost/",
                   "https://127.0.0.1/", "https://[::1]/", "https://172.16.0.5/",
                   "https://127.0.0.0x1/", "https://2130706433/", "https://label.local/",
                   "https://site.internal/", "https://placeholder.example/", "https://watch.example.com../",
                   "https://watch.example.com\\@localhost/", "https://exa\nmple.com/",
                   "https://examp\u200dle.com/a", "https://example.com/a\ud800")
        for url in invalid:
            with self.subTest(url=url):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.fetch(endpoint, dict(body, links=[{"label": "Official", "url": url}]))
                self.assertEqual(error.exception.code, 400)
        for change in ({"synopsis": "x" * 2001}, {"collection": "misspelled"},
                       {"links": [{"label": "x" * 101, "url": "https://example.com"}]},
                       {"links": [{"label": "Label", "url": "https://example.com/" + "x" * 2048}]},
                       {"links": [{"label": "Label", "url": "https://example.com"}] * 7}):
            with self.subTest(change=tuple(change)), self.assertRaises(urllib.error.HTTPError) as error:
                self.fetch(endpoint, dict(body, **change))
            self.assertEqual(error.exception.code, 400)
        saved = self.fetch(endpoint, dict(body, links=[{"label": "Watch here", "url": "https://watch.example.com/items?q=a%20b#start"}]))
        self.assertEqual(saved["revision"], 1)
        self.assertEqual(saved["links"][0]["url"], "https://watch.example.com/items?q=a%20b#start")

    def test_blank_favorites_and_bookmarks(self):
        self.assertEqual(self.fetch("/api/shots?ids=")["total"], 0)
        shot = self.fetch("/api/shots", {
            "image_base64": base64.b64encode(JPEG).decode(), "title": "Synthetic favorite",
        })
        self.fetch("/api/desk/favorite", {"id": shot["id"], "saved": True})
        self.assertIn(shot["id"], self.fetch("/api/desk/state")["favorites"])
        self.assertEqual(self.fetch("/api/shots?ids=" + shot["id"])["total"], 1)
        self.fetch("/api/desk/search", {"saved": True, "query": "q=teal"})
        self.assertIn("q=teal", self.fetch("/api/desk/state")["searches"])

    def test_shot_layout_persists_when_a_workspace_reopens(self):
        self.assertEqual(self.fetch("/api/desk/state")["shot_layout"], "contact")
        self.assertEqual(self.fetch("/api/desk/shot-layout", {"layout": "list"}), {"shot_layout": "list"})
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            self.fetch("/api/desk/shot-layout", {"layout": "invalid"})
        self.assertEqual(rejected.exception.code, 400)
        reopened = Desk(Path(self.temp.name), self.server.catalog)
        self.assertEqual(reopened.handle("GET", "/api/desk/state", {})["shot_layout"], "list")

    def import_pin_shot(self, image=JPEG, title="Lantern", shot_size="Wide shot"):
        return self.fetch("/api/shots", {"image_base64": base64.b64encode(image).decode(),
                                        "title": title, "shot_size": shot_size})["id"]

    def test_pin_selected_shots_to_multiple_projects_without_switching_the_active_board(self):
        active = self.fetch("/api/studio/boards")["boards"][0]
        first = self.fetch("/api/studio/boards", {"title": "Scouting"})["board"]
        wide = self.import_pin_shot()
        close = self.import_pin_shot(PATTERN_JPEG, "Close-up · Red door", "Close-up")
        second = self.fetch("/api/studio/boards", {"title": "Lighting", "parent_id": first["id"], "frames": [
            {"shot_id": wide, "notes": "Preserve this direction"},
            {"shot_id": wide, "x": 333, "y": 225, "notes": "Intentional repeated reference"},
        ]})["board"]
        payload = {"project_ids": [second["id"], first["id"], second["id"]], "shot_ids": [wide, close, wide]}
        result = self.fetch("/api/studio/boards/pin", payload)
        self.assertEqual(result["added"], 3)
        self.assertEqual([board["id"] for board in result["boards"]], [second["id"], first["id"]])
        self.assertEqual([frame["shot_id"] for frame in result["boards"][0]["frames"]], [wide, wide, close])
        self.assertEqual([frame["shot_id"] for frame in result["boards"][1]["frames"]], [wide, close])
        self.assertEqual(result["boards"][0]["frames"][:2], second["frames"])
        for board in result["boards"]:
            self.assertEqual(board["frames"][-1]["title"], "Close-up · Red door")
        new_frame = result["boards"][1]["frames"][0]
        self.assertEqual(new_frame["title"], "Wide shot · Lantern")
        self.assertEqual((new_frame["x"], new_frame["y"], new_frame["image_url"]), (40, 40, "/media/" + wide))

        self.assertEqual(self.fetch("/api/studio/boards/pin", payload), {"boards": result["boards"], "added": 0})
        listing = self.fetch("/api/studio/boards")
        self.assertEqual(listing["active_board_id"], active["id"])
        self.assertEqual(listing["boards"], [active, *reversed(result["boards"])])
        saved = json.loads(self.server.studio.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["boards"], listing["boards"])

    def test_pin_selection_rolls_back_for_ineligible_destinations(self):
        active = self.fetch("/api/studio/boards")["active_board_id"]
        archived = self.fetch("/api/studio/boards", {"title": "Archived"})["board"]
        subdeck = self.fetch("/api/studio/boards", {"title": "Subdeck", "parent_id": archived["id"]})["board"]
        trashed = self.fetch("/api/studio/boards", {"title": "Trashed"})["board"]
        full = self.fetch("/api/studio/boards", {"title": "Full", "frames": [{"type": "note"} for _ in range(200)]})["board"]
        self.fetch(f"/api/studio/boards/{archived['id']}/lifecycle", {"status": "archived"})
        self.fetch(f"/api/studio/boards/{trashed['id']}/lifecycle", {"status": "trashed"})
        saved = self.fetch("/api/studio/boards")
        shot_id = self.import_pin_shot()

        for target, status in [("missing", 404), (archived["id"], 409), (subdeck["id"], 409),
                               (trashed["id"], 409), (full["id"], 400)]:
            with self.subTest(target=target):
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    self.fetch("/api/studio/boards/pin", {"project_ids": [active, target], "shot_ids": [shot_id]})
                self.assertEqual(rejected.exception.code, status)
                rejected.exception.close()
                self.assertEqual(self.fetch("/api/studio/boards"), saved)
                self.assertEqual(json.loads(self.server.studio.path.read_text(encoding="utf-8"))["boards"], saved["boards"])

    def test_pin_selection_rejects_unknown_shots_and_invalid_selections(self):
        listing = self.fetch("/api/studio/boards")
        active = listing["active_board_id"]
        shot_id = self.import_pin_shot()
        for projects, shots, status in [([active], [shot_id, "shot-missing"], 404),
                                         ([], [shot_id], 400), ([active], [], 400),
                                         (active, [shot_id], 400), ([active], [None], 400)]:
            with self.subTest(projects=projects, shots=shots):
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    self.fetch("/api/studio/boards/pin", {"project_ids": projects, "shot_ids": shots})
                self.assertEqual(rejected.exception.code, status)
                rejected.exception.close()
                self.assertEqual(self.fetch("/api/studio/boards"), listing)

    def test_title_index_uses_the_same_case_matching_as_the_library(self):
        for data, film, director in [(JPEG, "Tide Line", "Andrea West"),
                                     (PATTERN_JPEG, "TIDE LINE", "Avery Hart")]:
            self.fetch("/api/shots", {"image_base64": base64.b64encode(data).decode(),
                                     "film": film, "year": "2026", "director": director})
        titles = self.fetch("/api/titles")["titles"]
        self.assertEqual(len(titles), 1)
        title, = titles
        self.assertEqual(title["title"], "TIDE LINE")
        self.assertEqual(title["count"], self.fetch("/api/shots?film=Tide+Line")["total"])
        self.assertEqual(set(title["directors"]), {"Avery Hart", "Andrea West"})

    def test_title_filters_scope_covers_counts_and_credits_to_matching_active_shots(self):
        period = dict(year="1984", camera="Straße Vista", lens="Master Prime", aspect_ratio="2.39:1",
                      time_period="1940s", tags=["Car, rain", "Night"])
        rows = [
            dict(period, media_type="Movie", shot_size="Close-up", director="First director"),
            dict(period, film="TIDE LINE", camera="STRASSE VISTA", shot_size="Medium shot", director="Other director"),
            dict(year="2024", media_type="Movie", shot_size="Wide shot", director="Remake director",
                 camera="Alexa 35", lens="Signature Prime", aspect_ratio="1.85:1", time_period="Present day", tags=["Traffic"]),
            dict(year="2028", camera="Archived camera"),
            dict(year="2029", camera="Off-collection camera", provenance_kind="director_original"),
            dict(film="", year="2030", camera="Titleless camera"),
        ]
        shots = []
        for index, row in enumerate(rows):
            image = JPEG[:2] + b"\xff\xfe\x00\x03" + bytes([index]) + JPEG[2:]
            payload = dict(film="Tide Line", title=f"Frame {index}", provenance_kind="shotdeck_reference",
                           image_base64=base64.b64encode(image).decode())
            shots.append(self.fetch("/api/shots", dict(payload, **row)))
        self.fetch("/api/shot-lifecycle", {"ids": [shots[3]["id"]], "action": "archive"})

        all_titles = self.fetch("/api/titles?collection=shotdeck")
        self.assertEqual(set(all_titles), {"titles"})
        title, = all_titles["titles"]
        self.assertEqual((title["count"], title["cover"]), (3, shots[2]["thumbnail_url"]))
        self.assertNotIn("cover_size", title)
        self.assertNotIn("cover_size", title["by_media_type"]["Movie"])

        path = "/api/titles?collection=shotdeck&facets=1"
        picked = dict(year="1984", camera=" strasse vista ", lens="master PRIME", aspect_ratio="2.39:1",
                      time_period="1940S", tag="car, rain")
        for field, value in picked.items():
            with self.subTest(field=field):
                query = urllib.parse.urlencode({field: value})
                title, = self.fetch(path + "&" + query)["titles"]
                matching = self.fetch("/api/shots?collection=shotdeck&film=Tide+Line&" + query)
                self.assertEqual(title["count"], matching["total"])
                self.assertEqual(title["cover"], matching["shots"][0]["thumbnail_url"])

        matches = self.fetch(path + "&" + urllib.parse.urlencode(picked))
        self.assertEqual(matches["facets"], {
            "year": ["1984", "2024"], "camera": ["Alexa 35", "STRASSE VISTA", "Straße Vista"],
            "lens": ["Master Prime", "Signature Prime"], "aspect_ratio": ["1.85:1", "2.39:1"],
            "time_period": ["1940s", "Present day"], "tag": ["Car, rain", "Night", "Traffic"],
            "media_type": ["Movie", "Unclassified"],
            "lens_size": [], "film_format": [], "optical_format": [],
        })
        title, = matches["titles"]
        self.assertEqual((title["title"], title["count"], title["year"]), ("TIDE LINE", 2, "1984"))
        self.assertEqual((title["cover"], title["cover_size"]), (shots[1]["thumbnail_url"], "Medium shot"))
        self.assertEqual(title["directors"], ["Other director", "First director"])
        movie = title["by_media_type"]["Movie"]
        self.assertEqual((movie["count"], movie["cover"], movie["cover_size"]), (1, shots[0]["thumbnail_url"], "Close-up"))
        self.assertLess(movie["recent_order"], title["recent_order"])

        unclassified, = self.fetch(path + "&media_type=UNCLASSIFIED")["titles"]
        self.assertEqual(set(unclassified["by_media_type"]), {"Unclassified"})
        self.assertEqual(unclassified["count"], self.fetch(
            "/api/shots?collection=shotdeck&film=Tide+Line&media_type=UNCLASSIFIED")["total"])
        self.assertEqual(unclassified["cover"], shots[1]["thumbnail_url"])
        self.assertEqual(self.fetch(path + "&year=1984&time_period=Present+day"), dict(matches, titles=[]))

    def test_title_filters_reject_invalid_query_parameters(self):
        for query in ("facets=true", "camera=A&camera=B", "media_type=Podcast", "genre=Drama", "collection=unknown"):
            with self.subTest(query=query):
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    self.fetch("/api/titles?" + query)
                self.assertEqual(rejected.exception.code, 400)
                rejected.exception.close()

    def test_source_timecode_round_trips_with_the_original_still(self):
        image = base64.b64encode(JPEG).decode()
        shot = self.fetch("/api/shots", {"image_base64": image, "title": "Lantern",
                                         "provenance_kind": "shotdeck_reference"})
        self.assertNotIn("source_timecode", shot)
        endpoint = "/api/shots/" + shot["id"]
        edited = self.fetch(endpoint, {"source_timecode": "00:01:04"}, method="PUT")
        self.assertEqual(edited.get("source_timecode"), "00:01:04")
        self.assertNotIn("source_timecode_fps", edited)
        self.assertEqual(edited["original_provenance"], shot["original_provenance"])
        self.assertEqual(self.fetch(endpoint), edited)
        self.assertEqual(self.fetch("/api/shots")["shots"], [edited])

        framed = self.fetch(endpoint, {"source_timecode": "00:01:04:23", "source_timecode_fps": "24"},
                            method="PUT")
        restored = Catalog(Path(self.temp.name) / "portable")
        copy = restored.import_shot(dict(framed, data_url="data:image/jpeg;base64," + image))
        self.assertEqual(copy["id"], shot["id"])
        self.assertEqual(copy.get("source_timecode"), "00:01:04:23")
        self.assertEqual(copy.get("source_timecode_fps"), 24)
        self.assertEqual(restored.media_path(copy["id"]).read_bytes(), JPEG)

        seconds = self.fetch(endpoint, {"source_timecode": "00:01:05"}, method="PUT")
        self.assertEqual(seconds.get("source_timecode"), "00:01:05")
        self.assertNotIn("source_timecode_fps", seconds)
        cleared = self.fetch(endpoint, {"source_timecode": ""}, method="PUT")
        self.assertNotIn("source_timecode", cleared)

    def test_source_timecode_rejects_unrepresentable_frame_numbers(self):
        endpoint = "/api/shots/" + self.import_pin_shot()
        saved = self.fetch(endpoint, {"source_timecode": "00:01:04"}, method="PUT")
        for timecode, fps in [("00:60:04", None), ("00:01:60", None), ("00:01:04;01", 30),
                              ("00:01:04:00", None), ("00:01:04:24", 24), ("00:01:04:00", 0),
                              ("00:01:04:00", 101), ("00:01:04:12", 29.97), ("00:01:04:00", True),
                              ("00:01:04", 24), ("", 24)]:
            with self.subTest(timecode=timecode, fps=fps):
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    self.fetch(endpoint, {"source_timecode": timecode, "source_timecode_fps": fps}, method="PUT")
                self.assertEqual(rejected.exception.code, 400)
                rejected.exception.close()
        self.assertEqual(self.fetch(endpoint), saved)

    def test_director_originals_scope_and_portable_provenance(self):
        scope = "/api/shots?collection=director_originals"
        count = "/api/library-size?collection=director_originals"
        self.assertEqual(self.fetch(count), {"count": 0})
        image = base64.b64encode(PATTERN_JPEG).decode()
        self.fetch("/api/shots", {"image_base64": base64.b64encode(JPEG).decode(),
                                 "source_name": "Director originals", "film": "Personal project"})
        original = self.fetch("/api/shots", {"image_base64": image, "title": "Lantern in the corridor",
                              "provenance_kind": "director_original", "film": "The Lantern Room",
                              "shot_size": "Wide shot", "lighting": "Practical light", "colors": ["Amber"]})
        self.assertEqual(self.fetch(count), {"count": 1})
        self.assertEqual(self.fetch("/api/library-size"), {"count": 2, "shotdeck_revision": 0})
        self.assertEqual(self.fetch("/api/shots?collection=shotdeck")["total"], 0)
        found = self.fetch(scope + "&q=lantern&lighting=Practical+light&color=Amber")
        self.assertNotIn("shotdeck_revision", found)
        self.assertEqual(found["shots"], [original])
        self.assertEqual(found["facets"]["film"], [{"value": "The Lantern Room", "count": 1}])
        self.assertEqual(found["facets"]["source_name"], [{"value": "Director originals", "count": 1}])
        self.assertEqual(original["source_name"], "Director originals")
        self.assertIn("AI-generated", original["metadata_origin"])
        endpoint = "/api/shots/" + original["id"]
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            self.fetch(endpoint, {"source_name": "Other"}, method="PUT")
        self.assertEqual(rejected.exception.code, 400)
        rejected.exception.close()
        edited = self.fetch(endpoint, {"title": "Warm corridor"}, method="PUT")
        self.assertEqual(self.fetch(scope + "&q=warm+corridor")["shots"], [edited])
        with urllib.request.urlopen(self.server.origin + edited["image_url"], timeout=20) as media:
            self.assertEqual(media.read(), PATTERN_JPEG)
        restored = Catalog(Path(self.temp.name) / "portable")
        shot = restored.import_shot(dict(edited, data_url="data:image/jpeg;base64," + image))
        self.assertEqual(shot["id"], edited["id"])
        self.assertEqual(shot["title"], "Warm corridor")
        self.assertEqual(shot["original_provenance"], original["original_provenance"])
        self.assertEqual(restored.count("director_originals"), 1)
        self.assertEqual(restored.media_path(shot["id"]).read_bytes(), PATTERN_JPEG)

    def test_repeated_shot_facets_use_union_within_each_field(self):
        for index, (title, light, color) in enumerate((
            ("Teal corridor", "Soft, window light", "Teal"),
            ("Blue corridor", "Practical light", "Blue"),
            ("Red corridor", "Practical light", "Red"),
            ("Hard teal corridor", "Hard light", "Teal"),
        )):
            image = JPEG[:2] + b"\xff\xfe\x00\x03" + bytes([index]) + JPEG[2:]
            self.fetch("/api/shots", {"image_base64": base64.b64encode(image).decode(),
                                     "title": title, "lighting": light, "colors": [color]})
        result = self.fetch("/api/shots?q=corridor&lighting=Soft%2C+window+light&lighting=Practical+light&color=Teal&color=blue")
        self.assertEqual({shot["title"] for shot in result["shots"]}, {"Teal corridor", "Blue corridor"})
        self.assertEqual(self.fetch("/api/shots?lighting=Practical+light")["total"], 2)
        self.assertEqual(self.fetch("/api/shots?lighting=&lighting=Practical+light&lighting=Practical+light")["total"], 2)

    def test_private_writes_require_session_and_index_is_available(self):
        self.token = ""
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.fetch("/api/desk/search", {"saved": True, "query": "q=teal"})
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        with urllib.request.urlopen(self.server.origin + "/") as page:
            self.assertIn(b"Director", page.read())
            self.assertEqual(page.getheader("Cross-Origin-Resource-Policy"), "same-origin")

    def test_frozen_mac_static_link_serves_app_without_exposing_sibling_resources(self):
        contents = Path(self.temp.name) / "Director.app" / "Contents"
        frameworks = contents / "Frameworks"
        resources = contents / "Resources"
        static = resources / "static"
        static.mkdir(parents=True)
        frameworks.mkdir()
        (static / "index.html").write_text("<html>Director fixture</html>", encoding="utf-8")
        (static / "app.js").write_text("/* Director fixture */", encoding="utf-8")
        (resources / "private.txt").write_text("Sibling resource", encoding="utf-8")

        def link_directory(link, destination):
            if os.name == "nt":
                subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
                               check=True, capture_output=True)
            else:
                link.symlink_to(destination, target_is_directory=True)

        link_directory(frameworks / "static", static)
        link_directory(static / "outside", resources)
        with patch("director.server.ROOT", frameworks):
            with urllib.request.urlopen(self.server.origin + "/") as page:
                self.assertIn(b"Director fixture", page.read())
                self.assertIsNone(page.getheader("Content-Disposition"))
            with urllib.request.urlopen(self.server.origin + "/app.js") as script:
                self.assertEqual("text/javascript; charset=utf-8", script.getheader("Content-Type"))
            for path in ("/outside/private.txt", "/%2e%2e/private.txt"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.fetch(path)
                self.assertEqual(404, error.exception.code)
                error.exception.close()

    def test_chat_persists_answer_in_its_project_and_loads_public_skill(self):
        board = self.fetch("/api/studio/boards")["boards"][0]["id"]
        other = self.fetch("/api/studio/boards", {"title": "Second"})["board"]["id"]
        endpoint = "/api/chat/" + board
        skill = self.fetch("/api/chat-skills")["skills"][0]
        def offline_response(board, options, job):
            self.assertIn("Use this Director workflow", options["messages"][-1]["content"])
            return {"answer": "Use an establishing shot."}
        with patch.object(self.server.studio, "_host_run", side_effect=offline_response):
            self.fetch(endpoint, {"host":"codex", "question":"How should we open?", "skill":skill, "confirm":True})
            import time
            deadline = time.monotonic()+5
            while time.monotonic()<deadline:
                turns = self.fetch(endpoint)["turns"]
                if turns[0]["answer"] is not None:
                    break
                time.sleep(.02)
        self.assertEqual(turns[0]["answer"], "Use an establishing shot.")
        self.assertEqual(self.fetch("/api/chat/" + other)["turns"], [])

    def test_chat_keeps_saved_turns_and_sends_recent_complete_pairs_within_budget(self):
        board = self.fetch("/api/studio/boards")["boards"][0]["id"]
        endpoint = "/api/chat/" + board
        fixture = "\U0001f3ac" * 3000
        questions = [f"Question {index} {fixture}" for index in range(8)]
        answers = [f"Answer {index} {fixture}" for index in range(8)]
        with closing(sqlite3.connect(self.server.chats.db)) as db, db:
            db.executemany("INSERT INTO turns(board,question,job,answer,host) VALUES (?,?,?,?,?)",
                           [(board, question, f"saved-{index}", answer, "codex")
                            for index, (question, answer) in enumerate(zip(questions, answers))])

        with patch.object(self.server.studio, "_host_run", return_value={"answer": "Fixture reply"}) as host_run:
            self.fetch(endpoint, {"host": "claude", "question": "What should I cut next?", "confirm": True})
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                turns = self.fetch(endpoint)["turns"]
                if turns[-1]["answer"] is not None:
                    break
                time.sleep(.02)

        self.assertEqual(turns[-1]["answer"], "Fixture reply")
        self.assertEqual([turn["question"] for turn in turns[:-1]], questions)
        self.assertEqual([turn["answer"] for turn in turns[:-1]], answers)
        host_run.assert_called_once()
        options = host_run.call_args.args[1]
        self.assertEqual(options["host"], "claude")
        expected = []
        for question, answer in zip(questions[-4:], answers[-4:]):
            expected.extend([{"role": "user", "content": question[:3000]},
                             {"role": "assistant", "content": answer[:3000]}])
        self.assertEqual(options["messages"], [*expected, {"role": "user", "content": "What should I cut next?"}])

    def test_chat_prioritizes_full_latest_question_with_maximum_private_guidance(self):
        board = self.fetch("/api/studio/boards")["boards"][0]["id"]
        endpoint = "/api/chat/" + board
        question = "\U0001f3ac" * 10000
        guidance = "\u754c" + "\x01" * 15999
        with patch.object(self.server.knowledge, "private_skill_guidance", return_value=guidance), \
             patch.object(self.server.studio, "_host_run", return_value={"answer": "Fixture reply"}) as host_run:
            self.fetch(endpoint, {"host": "codex", "question": question, "skill": "private-fixture",
                                  "confirm": True, "confirm_private_skill": True})
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                turns = self.fetch(endpoint)["turns"]
                if turns[-1]["answer"] is not None:
                    break
                time.sleep(.02)

        self.assertEqual(turns[-1]["answer"], "Fixture reply")
        self.assertEqual(turns[-1]["question"], question)
        host_run.assert_called_once()
        messages = host_run.call_args.args[1]["messages"]
        self.assertEqual(len(messages), 1)
        self.assertTrue(messages[0]["content"].endswith("\n\nMy request:\n" + question))
        self.assertIn("\u754c" + "\x01" * 100, messages[0]["content"])
        self.assertLessEqual(len(json.dumps(messages, ensure_ascii=False).encode("utf-8")), 100_000)

    def motion_clip(self, name, color, source_id=None):
        path = Path(self.temp.name) / (name + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        f"color={color}:size=96x64:rate=12", "-t", "0.25",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
        payload = {"title": name, "film": "Night Passage", "movement": "Handheld",
                   "video_base64": base64.b64encode(path.read_bytes()).decode()}
        if source_id is not None:
            payload["source_url"] = "https://shotdeck.com/shots?shotId=" + source_id
        return self.fetch("/api/desk/import-clip", payload)

    def motion_still(self, image, source_id, title="Lantern"):
        return self.fetch("/api/shots", {
            "image_base64": base64.b64encode(image).decode(),
            "original_sha256": hashlib.sha256(image).hexdigest(),
            "provenance_kind": "shotdeck_reference", "title": title,
            "film": "Night Passage", "movement": "Handheld",
            "source_url": "https://shotdeck.com/shots?shotId=" + source_id,
        })

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_motion_availability_composes_before_counting_and_pagination(self):
        still = self.motion_still(JPEG, "Lantern8")
        near_match = self.motion_still(PATTERN_JPEG, "LANTERN8")
        linked = self.motion_clip("Lantern take", "red", "Lantern8")
        unlinked = self.motion_clip("Lantern test", "blue")
        query = "/api/shots?film=Night+Passage&movement=Handheld&page_size=1&motion="

        clips = self.fetch(query + "clip")
        self.assertEqual((clips["total"], clips["pages"], clips["library_total"]), (2, 2, 4))
        self.assertEqual(clips["shots"][0]["id"], unlinked["id"])
        second = self.fetch(query + "clip&page=2")["shots"][0]
        self.assertEqual(second["id"], linked["id"])
        self.assertEqual(second["motion_clip_url"], self.fetch("/api/desk/state")["clips"][linked["id"]])
        self.assertEqual(self.fetch(query + "clip&collection=shotdeck")["total"], 0)
        self.assertEqual(self.fetch(query + "matched&ids=" + near_match["id"])["total"], 0)
        self.assertEqual(self.fetch(query + "matched&ids=")["total"], 0)

        text_query = query + "matched&q=lantern&collection=shotdeck&ids=" + still["id"] + "," + near_match["id"]
        matched = self.fetch(text_query)
        self.assertEqual([shot["id"] for shot in matched["shots"]], [still["id"]])
        self.assertEqual((matched["total"], matched["pages"], matched["library_total"]), (1, 1, 2))
        self.assertNotIn("motion_clip_url", matched["shots"][0])
        with patch.object(self.server.catalog, "_search_index_enabled", False):
            self.assertEqual(self.fetch(text_query), matched)
        self.assertEqual(matched["motion_revision"], self.fetch(
            "/api/library-size?collection=shotdeck&motion=matched")["motion_revision"])
        observed = self.fetch("/api/library-size?collection=shotdeck&motion=matched")
        clip_bytes = self.server.desk.clip_path(unlinked["id"]).read_bytes()
        updated = self.fetch("/api/desk/import-clip", {
            "video_base64": base64.b64encode(clip_bytes).decode(),
            "source_url": "https://shotdeck.com/shots?shotId=LANTERN8",
        })
        self.assertEqual(updated["id"], unlinked["id"])
        after_enrichment = self.fetch("/api/library-size?collection=shotdeck&motion=matched")
        self.assertEqual(after_enrichment["count"], observed["count"])
        self.assertEqual(after_enrichment["shotdeck_revision"], observed["shotdeck_revision"])
        self.assertNotEqual(after_enrichment["motion_revision"], observed["motion_revision"])
        self.assertEqual(self.fetch(query + "matched&ids=" + near_match["id"])["total"], 1)
        self.assertNotIn("motion_revision", self.fetch("/api/shots?motion="))
        for path in ("/api/shots?motion=video", "/api/library-size?motion=video"):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.fetch(path)
            self.assertEqual(invalid.exception.code, 400)
            invalid.exception.close()

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_last_exact_motion_match_follows_archive_and_available_mp4(self):
        still = self.motion_still(JPEG, "Lantern8")
        first = self.motion_clip("First clip", "red", "Lantern8")
        last = self.motion_clip("Second clip", "blue", "Lantern8")
        plain = self.motion_clip("Another clip", "green")
        catalog_count = self.fetch("/api/library-size?collection=shotdeck")["count"]
        clips = "/api/shots?motion=clip"
        matched = "/api/shots?collection=shotdeck&motion=matched"
        status = "/api/library-size?collection=shotdeck&motion=matched"

        initial = self.fetch(matched)
        self.assertEqual([shot["id"] for shot in initial["shots"]], [still["id"]])
        self.fetch("/api/shot-lifecycle", {"action": "archive", "ids": [first["id"]]})
        one_left = self.fetch(matched)
        self.assertEqual(one_left["total"], 1)
        self.assertNotEqual(one_left["motion_revision"], initial["motion_revision"])
        self.assertTrue(self.server.desk.clip_path(first["id"]).is_file())

        last_file = self.server.desk.clip_path(last["id"])
        saved_bytes = last_file.read_bytes()
        last_file.unlink()
        absent = self.fetch(status)
        self.assertEqual(absent["count"], catalog_count)
        self.assertNotEqual(absent["motion_revision"], one_left["motion_revision"])
        self.assertEqual(self.fetch(matched)["total"], 0)
        self.assertEqual([shot["id"] for shot in self.fetch(clips)["shots"]], [plain["id"]])
        self.assertEqual(self.fetch("/api/desk/matched-clips?id=" + still["id"]), {"clips": []})
        last_file.touch()
        self.assertEqual(self.fetch(status), absent)
        last_file.write_bytes(saved_bytes)
        self.assertEqual(self.fetch(matched)["total"], 1)

        self.fetch("/api/shot-lifecycle", {"action": "trash", "ids": [last["id"]]})
        self.assertEqual(self.fetch(matched)["total"], 0)
        self.fetch("/api/shot-lifecycle", {"action": "restore", "ids": [first["id"]]})
        self.assertEqual(self.fetch(matched)["total"], 1)
        self.fetch("/api/shot-lifecycle", {"action": "archive", "ids": [still["id"]]})
        self.assertEqual(self.fetch(matched)["total"], 0)
        details = self.fetch("/api/desk/matched-clips?id=" + still["id"])["clips"]
        self.assertEqual([clip["id"] for clip in details], [first["id"]])
        self.fetch("/api/shot-lifecycle", {"action": "restore", "ids": [still["id"]]})
        self.assertEqual(self.fetch(matched)["total"], 1)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Clip indexing needs FFmpeg and FFprobe")
    def test_content_search_reads_video_and_seeks_local_time_with_exact_scope(self):
        endpoint = "/api/clip-content-search"
        request = urllib.request.Request(self.server.origin + endpoint, b'{"q":"blue"}',
                                         {"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(error.exception.code, 403)
        clip = self.motion_clip("Blue lamp", "blue")
        self.motion_still(JPEG, "Lantern7")
        # Use the real MP4 decoder and timestamp mapping. Stub only the embedding runtime.
        vectors = [[level] + [0.] * 511 for level in (.05, .55, .95)]
        with patch.object(self.server.semantic_model, "encode_image", side_effect=vectors) as encode, \
                patch.object(self.server.semantic_model, "encode_text", return_value=[1.] + [0.] * 511):
            result = self.fetch(endpoint, {"q": "blue", "film": "Night Passage"})
            self.assertEqual(result["semantic"], dict(eligible=1, indexed=1, state="ready", skipped=0))
            hit, = result["shots"]
            self.assertEqual(hit["id"], clip["id"])
            self.assertEqual(hit["motion_clip_url"], "/clips/" + self.server.desk.clip_path(clip["id"]).name)
            self.assertAlmostEqual(hit["match_seconds"], 2 / 12, delta=.002)
            self.assertEqual(encode.call_count, 3)
            self.assertEqual(self.fetch(endpoint, {"q": "blue", "collection": "shotdeck"})["total"], 0)
            self.assertEqual(self.fetch(endpoint, {"q": "blue", "film": "Other"})["total"], 0)
            again = self.fetch(endpoint, {"q": "water", "indexed_only": True})
            self.assertEqual(again["shots"], result["shots"])
            self.assertEqual(encode.call_count, 3)

    def production_clip(self):
        path = Path(self.temp.name) / "production-clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=128x96:rate=12:duration=4.5",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=5.5", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", str(path)], check=True)
        return path.read_bytes()

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_library_clip_attaches_to_one_pinned_frame_and_retries_without_rewriting(self):
        still = self.motion_still(JPEG, "Lantern8")
        previous = self.motion_clip("Previous take", "red")
        selected = self.motion_clip("Selected take", "blue")
        movie = self.server.desk.clip_path(selected["id"])
        original_bytes = movie.read_bytes()
        board = self.fetch("/api/studio/boards", {"title": "Film", "frames": [
            {"id": "opening", "shot_id": still["id"], "title": "Opening", "notes": "Hold on the light",
             "prompt": "Track slowly", "x": 72, "y": 96, "duration": 1.5,
             "production_take": {"shot_id": previous["id"], "higgsfield_job_id": "first-job"}},
            {"id": "closing", "shot_id": still["id"], "title": "Closing"},
        ]})["board"]
        route = "/api/studio/boards/" + board["id"]
        endpoint = route + "/attach-library-clip"
        payload = {"shot_id": previous["id"], "frame_id": "opening", "expected_revision": board["revision"]}

        same = self.fetch(endpoint, payload, origin=self.server.origin)
        self.assertEqual(same, {"board": board, "shot": self.fetch("/api/shots/" + previous["id"]),
                                "added": 0, "linked": False})
        payload["shot_id"] = selected["id"]
        with patch.object(self.server.desk, "ffmpeg", side_effect=AssertionError("Cannot decode again")):
            attached = self.fetch(endpoint, payload, origin=self.server.origin)
            replay = self.fetch(endpoint, payload, origin=self.server.origin)
        expected = dict(board["frames"][0], production_take={"shot_id": selected["id"]})
        saved = self.fetch(route)["board"]
        self.assertEqual(saved["frames"], [expected, board["frames"][1]])
        self.assertEqual(saved["revision"], board["revision"] + 1)
        self.assertEqual(attached, {"board": saved, "shot": self.fetch("/api/shots/" + selected["id"]),
                                    "added": 0, "linked": True})
        self.assertEqual(replay, dict(attached, linked=False))
        with self.assertRaises(urllib.error.HTTPError) as conflict:
            self.fetch(endpoint, dict(payload, shot_id=previous["id"]), origin=self.server.origin)
        with conflict.exception as response:
            self.assertEqual(response.code, 409)
        self.assertEqual(self.fetch(route)["board"], saved)
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 2)
        self.assertEqual(self.fetch("/api/desk/matched-clips?id=" + still["id"]), {"clips": []})
        self.assertEqual(movie.read_bytes(), original_bytes)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_library_clip_attach_rejects_unavailable_clips_and_destinations(self):
        still = self.motion_still(JPEG, "Lantern8")
        clip = self.motion_clip("Library take", "blue", "Lantern8")
        board = self.fetch("/api/studio/boards", {"title": "Film", "frames": [
            {"id": "opening", "shot_id": still["id"]}, {"id": "note", "type": "note"},
        ]})["board"]
        route = "/api/studio/boards/" + board["id"]
        endpoint = route + "/attach-library-clip"
        payload = {"shot_id": clip["id"], "frame_id": "opening", "expected_revision": board["revision"]}

        for request in (dict(payload, shot_id=still["id"]), dict(payload, shot_id="shot-" + "a" * 20),
                        dict(payload, frame_id="note"), dict(payload, frame_id="missing")):
            with self.subTest(request=request), self.assertRaises(urllib.error.HTTPError) as missing:
                self.fetch(endpoint, request, origin=self.server.origin)
            with missing.exception as response:
                self.assertEqual(response.code, 404)
        self.fetch("/api/shot-lifecycle", {"action": "archive", "ids": [clip["id"]]})
        with self.assertRaises(urllib.error.HTTPError) as archived_clip:
            self.fetch(endpoint, payload, origin=self.server.origin)
        with archived_clip.exception as response:
            self.assertEqual(response.code, 404)
        self.fetch("/api/shot-lifecycle", {"action": "restore", "ids": [clip["id"]]})
        movie = self.server.desk.clip_path(clip["id"])
        original_bytes = movie.read_bytes()
        movie.unlink()
        for file_state in ("missing", "empty", "directory"):
            if file_state == "empty":
                movie.touch()
            elif file_state == "directory":
                movie.unlink()
                movie.mkdir()
            with self.subTest(file_state=file_state), self.assertRaises(urllib.error.HTTPError) as unavailable:
                self.fetch(endpoint, payload, origin=self.server.origin)
            with unavailable.exception as response:
                self.assertEqual(response.code, 404)
        movie.rmdir()
        movie.write_bytes(original_bytes)
        self.assertEqual(self.fetch(route)["board"], board)
        archived = self.fetch(route + "/lifecycle", {"status": "archived"})["board"]
        with self.assertRaises(urllib.error.HTTPError) as archived_board:
            self.fetch(endpoint, dict(payload, expected_revision=archived["revision"]), origin=self.server.origin)
        with archived_board.exception as response:
            self.assertEqual(response.code, 409)
        self.assertEqual(self.fetch(route)["board"], archived)

    def test_library_clip_attach_requires_same_origin_token_and_exact_payload(self):
        board = self.fetch("/api/studio/boards")["boards"][0]
        endpoint = "/api/studio/boards/" + board["id"] + "/attach-library-clip"
        payload = {"shot_id": "shot-" + "a" * 20, "frame_id": "opening", "expected_revision": board["revision"]}

        for origin in (None, "https://unrelated.example"):
            with self.subTest(origin=origin), self.assertRaises(urllib.error.HTTPError) as denied:
                self.fetch(endpoint, payload, origin=origin)
            with denied.exception as response:
                self.assertEqual(response.code, 403)
        request = urllib.request.Request(self.server.origin + endpoint, data=json.dumps(payload).encode(),
                                         headers={"Origin": self.server.origin, "Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as missing_token:
            urllib.request.urlopen(request, timeout=20)
        with missing_token.exception as response:
            self.assertEqual(response.code, 403)
        invalid = [{key: value for key, value in payload.items() if key != omitted} for omitted in payload]
        invalid += [dict(payload, shot_id="/clips/file.mp4"), dict(payload, frame_id=""),
                    dict(payload, expected_revision=True), dict(payload, expected_revision=0),
                    dict(payload, higgsfield_job_id="unrelated-job")]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(urllib.error.HTTPError) as rejected:
                self.fetch(endpoint, data, origin=self.server.origin)
            with rejected.exception as response:
                self.assertEqual(response.code, 400)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_concurrent_import_appends_once_and_keeps_original_bytes(self):
        raw = self.production_clip()
        first = self.fetch("/api/studio/boards")["boards"][0]
        target = self.fetch("/api/studio/boards", {"title": "Target project", "frames": [
            {"id": "existing-note", "type": "note", "notes": "Keep the existing canvas"},
        ]})["board"]
        route = "/api/studio/boards/" + target["id"]
        payload = {"video_base64": base64.b64encode(raw).decode(), "title": "Street tracking",
                   "higgsfield_job_id": "job-street-22"}
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.fetch(route + "/import-clip", payload), range(2)))
        self.assertEqual(sorted(result["added"] for result in results), [0, 1])
        saved = self.fetch(route)["board"]
        self.assertEqual(saved["revision"], target["revision"] + 1)
        self.assertEqual(saved["frames"][0], target["frames"][0])
        self.assertEqual(len(saved["frames"]), 2)
        frame = saved["frames"][1]
        self.assertEqual(frame["higgsfield_job_id"], "job-street-22")
        self.assertEqual(frame["title"], "Street tracking")
        self.assertAlmostEqual(frame["duration"], 4.5, delta=0.02)
        self.assertEqual(frame["shot_id"], results[0]["shot"]["id"])
        self.assertEqual([result["board"] for result in results], [saved, saved])
        self.assertEqual(self.fetch("/api/studio/boards/" + first["id"])["board"], first)
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 1)
        self.assertEqual(self.server.desk.clip_path(frame["shot_id"]).read_bytes(), raw)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_explicit_pin_title_preserves_existing_library_title(self):
        raw = self.production_clip()
        payload = {"video_base64": base64.b64encode(raw).decode()}
        existing = self.fetch("/api/desk/import-clip", dict(payload, title="Original archive label"))
        board = self.fetch("/api/studio/boards")["boards"][0]
        route = "/api/studio/boards/" + board["id"] + "/import-clip"
        pinned = self.fetch(route, dict(payload, title="Bright opening"))
        self.assertEqual(pinned["shot"]["id"], existing["id"])
        self.assertEqual(pinned["shot"]["title"], "Original archive label")
        self.assertEqual(pinned["board"]["frames"][0]["title"], "Bright opening")
        repeated = self.fetch(route, dict(payload, title="Different opening title"))
        self.assertEqual(repeated["board"], pinned["board"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_can_record_job_id_on_an_existing_pin_without_replacing_it(self):
        board = self.fetch("/api/studio/boards")["boards"][0]
        route = "/api/studio/boards/" + board["id"]
        payload = {"video_base64": base64.b64encode(self.production_clip()).decode()}
        saved = self.fetch(route + "/import-clip", payload)["board"]
        saved["frames"][0].update(notes="Hold the wide shot", duration=2.25)
        saved = self.fetch(route, {"board": saved}, method="PUT")["board"]
        linked = self.fetch(route + "/import-clip", dict(payload, higgsfield_job_id="original-job"))
        self.assertEqual(linked["added"], 0)
        self.assertEqual(linked["board"]["frames"], [dict(saved["frames"][0], higgsfield_job_id="original-job")])
        self.assertEqual(linked["board"]["revision"], saved["revision"] + 1)
        edited = linked["board"]
        edited["frames"][0]["x"] = 320
        edited = self.fetch(route, {"board": edited}, method="PUT")["board"]
        self.assertEqual(edited["frames"][0]["higgsfield_job_id"], "original-job")
        with self.assertRaises(urllib.error.HTTPError) as conflict:
            self.fetch(route + "/import-clip", dict(payload, higgsfield_job_id="another-job"))
        with conflict.exception as response:
            self.assertEqual(response.code, 409)
        self.assertEqual(self.fetch(route)["board"], edited)
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 1)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_linked_take_retains_reference_and_renders_motion(self):
        still = self.fetch("/api/shots", {"image_base64": base64.b64encode(JPEG).decode(), "title": "Planned shot"})
        board = self.fetch("/api/studio/boards", {"title": "Source sequence", "frames": [
            {"id": "planned-1", "shot_id": still["id"], "title": "Opening", "notes": "Cut on the turn",
             "prompt": "Track slowly", "x": 72, "y": 96, "duration": 1.5},
            {"id": "director-note", "type": "note", "title": "Hold"},
        ]})["board"]
        route = "/api/studio/boards/" + board["id"]
        raw = self.production_clip()
        payload = {"video_base64": base64.b64encode(raw).decode(), "frame_id": "planned-1",
                   "expected_revision": board["revision"], "higgsfield_job_id": "take-job-1"}
        linked = self.fetch(route + "/import-clip", payload)
        take_id = linked["shot"]["id"]
        take = {"shot_id": take_id, "higgsfield_job_id": "take-job-1"}
        self.assertEqual(linked["board"]["frames"], [dict(board["frames"][0], production_take=take), board["frames"][1]])
        self.assertTrue(linked["linked"])
        self.assertEqual(self.server.desk.clip_path(take_id).read_bytes(), raw)
        replay = self.fetch(route + "/import-clip", payload)
        self.assertFalse(replay["linked"])
        self.assertEqual(replay["board"], linked["board"])
        for invalid, status in ((dict(payload, higgsfield_job_id="another-job"), 409),
                                (dict(payload, frame_id="director-note", expected_revision=linked["board"]["revision"]), 404)):
            with self.assertRaises(urllib.error.HTTPError) as failure:
                self.fetch(route + "/import-clip", invalid)
            with failure.exception as response:
                self.assertEqual(response.code, status)
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 1)
        self.assertEqual(self.fetch(route)["board"], linked["board"])

        job = self.fetch(route + "/render", {"width": 160, "height": 90, "fps": 12})["job"]
        for _ in range(160):
            result = self.fetch("/api/studio/jobs/" + job["id"])["job"]
            if result["status"] not in ("queued", "running"):
                break
            time.sleep(.05)
        self.assertEqual(result["status"], "completed", result.get("error"))
        movie = result["result"]
        self.assertAlmostEqual(movie["duration"], 1.5)
        self.assertEqual([(row["shot_id"], row["reference_shot_id"], row["higgsfield_job_id"], row["source_type"])
                          for row in movie["credits"]], [(take_id, still["id"], "take-job-1", "imported video clip")])
        self.assertTrue(self.server.studio.file(movie["url"]).is_file())
        self.server.desk.clip_path(take_id).unlink()
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.fetch(route + "/render", {})
        with failure.exception as response:
            self.assertEqual(response.code, 400)
            self.assertIn("linked take is missing", json.load(response)["error"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_completed_higgsfield_job_imports_exact_mp4_into_one_planned_shot(self):
        raw = self.production_clip()
        still = self.fetch("/api/shots", {"image_base64": base64.b64encode(JPEG).decode(), "title": "Plan"})
        board = self.fetch("/api/studio/boards", {"title": "Film", "frames": [
            {"id": "planned", "shot_id": still["id"], "notes": "Hold after the turn", "duration": 2.5},
        ]})["board"]
        route = "/api/studio/boards/" + board["id"]
        endpoint = route + "/import-higgsfield-clip"
        payload = {"title": "Completed take", "higgsfield_job_id": "finished-1", "frame_id": "planned",
                   "expected_revision": board["revision"]}
        url = "https://example.org/clip.mp4?Signature=private-fixture"
        job = {"index": 0, "job_id": "finished-1", "status": "completed", "result_url": url}

        with patch.object(self.server.studio.mcp, "call", return_value={"structuredContent": {"jobs": [job]}}) as status, \
                patch("director.studio.fetch_completed_mp4", return_value=raw) as download:
            for invalid, origin, code in ((payload, None, 403), (dict(payload, result_url=url), self.server.origin, 400)):
                with self.assertRaises(urllib.error.HTTPError) as failure:
                    self.fetch(endpoint, invalid, origin=origin)
                with failure.exception as response:
                    self.assertEqual(response.code, code)
            status.assert_not_called()
            download.assert_not_called()
            imported = self.fetch(endpoint, payload, origin=self.server.origin)
            status.assert_called_once_with("jobs_wait", {"jobs": [{"index": 0, "job_id": "finished-1"}], "timeout_seconds": 0})
            download.assert_called_once_with(url)
            self.assertEqual(imported["added"], 0)
            self.assertTrue(imported["linked"])
            shot = imported["shot"]
            self.assertEqual(shot["source_name"], "Higgsfield")
            self.assertEqual(shot["source_url"], "")
            self.assertNotIn("private-fixture", json.dumps(imported))
            expected = dict(board["frames"][0], production_take={"shot_id": shot["id"], "higgsfield_job_id": "finished-1"})
            self.assertEqual(imported["board"]["frames"], [expected])
            self.assertEqual(self.server.desk.clip_path(shot["id"]).read_bytes(), raw)
            retry = self.fetch(endpoint, payload, origin=self.server.origin)
            self.assertFalse(retry["linked"])
            self.assertEqual(retry["board"], imported["board"])
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 1)

    def test_higgsfield_jobs_that_do_not_identify_a_completed_video_leave_the_library_unchanged(self):
        board = self.fetch("/api/studio/boards")["boards"][0]
        route = "/api/studio/boards/" + board["id"]
        endpoint = route + "/import-higgsfield-clip"
        payload = {"higgsfield_job_id": "finished-1"}
        job = {"index": 0, "job_id": "finished-1", "status": "completed", "type": "video",
               "result_url": "https://example.org/clip.mp4?Signature=private-fixture"}
        cases = (
            ({"jobs": [dict(job, status="in_progress")]}, 409),
            ({"jobs": [dict(job, job_id="another-job")]}, 502),
            ({"jobs": [dict(job, type="image")]}, 400),
            ({"jobs": [dict(job, exr_url="https://example.org/output.zip")]}, 400),
            ({"jobs": [dict(job, result_url=None)]}, 400),
            ({"jobs": [job, job]}, 502),
        )
        with patch("director.studio.fetch_completed_mp4") as download:
            for result, code in cases:
                mcp_result = {"content": [{"type": "text", "text": json.dumps(result)}]}
                with patch.object(self.server.studio.mcp, "call", return_value=mcp_result):
                    with self.assertRaises(urllib.error.HTTPError) as failure:
                        self.fetch(endpoint, payload, origin=self.server.origin)
                    with failure.exception as response:
                        self.assertEqual(response.code, code)
                        self.assertNotIn("private-fixture", response.read().decode())
            download.assert_not_called()
        self.assertEqual(self.fetch(route)["board"], board)
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_requires_complete_decode_and_active_destination(self):
        raw = self.production_clip()
        active = self.fetch("/api/studio/boards")["boards"][0]
        former = self.fetch("/api/studio/boards", {"title": "Inactive production"})["board"]
        former_route = "/api/studio/boards/" + former["id"]
        payload = {"video_base64": base64.b64encode(raw).decode()}
        self.fetch(former_route + "/lifecycle", {"status": "archived"})
        missing = "/api/studio/boards/" + "a" * 32
        active_route = "/api/studio/boards/" + active["id"]
        truncated = {"video_base64": base64.b64encode(raw[:-178]).decode()}
        for route, request, status in ((former_route, payload, 409), (missing, payload, 404),
                                       (active_route, truncated, 400)):
            with self.subTest(route=route), self.assertRaises(urllib.error.HTTPError) as failure:
                self.fetch(route + "/import-clip", request)
            with failure.exception as response:
                self.assertEqual(response.code, status)
                if request is truncated:
                    self.assertIn("decode the complete MP4", json.load(response)["error"])
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 0)
        self.assertEqual(self.fetch(active_route)["board"], active)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_requires_video_beyond_attached_cover_art(self):
        path = Path(self.temp.name) / "audio-with-cover.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                        "-f", "lavfi", "-i", "color=red:size=96x64", "-map", "0:a:0", "-map", "1:v:0",
                        "-c:v", "mjpeg", "-frames:v", "1", "-disposition:v:0", "attached_pic", str(path)], check=True)
        board = self.fetch("/api/studio/boards")["boards"][0]
        route = "/api/studio/boards/" + board["id"] + "/import-clip"
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.fetch(route, {"video_base64": base64.b64encode(path.read_bytes()).decode()})
        with failure.exception as response:
            self.assertEqual(response.code, 400)
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_rechecks_destination_before_committing_media(self):
        board = self.fetch("/api/studio/boards")["boards"][0]
        route = "/api/studio/boards/" + board["id"]
        payload = {"video_base64": base64.b64encode(self.production_clip()).decode()}
        decoded = threading.Event()
        resume = threading.Event()
        prepare = self.server.desk._prepare_poster

        def pause_after_decode(*args, **kwargs):
            poster = prepare(*args, **kwargs)
            decoded.set()
            if not resume.wait(10):
                raise RuntimeError("Timed out waiting for the project change")
            return poster

        with patch.object(self.server.desk, "_prepare_poster", side_effect=pause_after_decode):
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(self.fetch, route + "/import-clip", payload)
                try:
                    self.assertTrue(decoded.wait(10))
                    self.fetch(route, {}, method="DELETE")
                finally:
                    resume.set()
                with self.assertRaises(urllib.error.HTTPError) as failure:
                    pending.result(timeout=10)
                with failure.exception as response:
                    self.assertEqual(response.code, 409)
        saved = self.fetch(route)["board"]
        self.assertEqual(saved["lifecycle"], "trashed")
        self.assertEqual(saved["frames"], [])
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_take_does_not_link_after_a_concurrent_edit(self):
        shot = self.fetch("/api/shots", {"image_base64": base64.b64encode(JPEG).decode(), "title": "Plan"})
        board = self.fetch("/api/studio/boards", {"title": "Editable", "frames": [{"id": "planned", "shot_id": shot["id"]}]})["board"]
        route = "/api/studio/boards/" + board["id"]
        payload = {"video_base64": base64.b64encode(self.production_clip()).decode(),
                   "frame_id": "planned", "expected_revision": board["revision"]}
        prepare = self.server.desk._prepare_poster
        latest = []

        def edit_after_decode(*args, **kwargs):
            decoded = prepare(*args, **kwargs)
            updated = dict(board, frames=[dict(board["frames"][0], notes="Revised timing", duration=2)])
            latest.append(self.fetch(route, {"board": updated, "expected_revision": board["revision"]}, method="PUT")["board"])
            return decoded

        with patch.object(self.server.desk, "_prepare_poster", side_effect=edit_after_decode):
            with self.assertRaises(urllib.error.HTTPError) as failure:
                self.fetch(route + "/import-clip", payload)
            with failure.exception as response:
                self.assertEqual(response.code, 409)
        self.assertEqual(self.fetch(route)["board"], latest[0])
        self.assertEqual(self.fetch("/api/shots?motion=clip")["total"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_production_clip_saved_in_library_can_finish_pinning_after_canvas_write_failure(self):
        raw = self.production_clip()
        board = self.fetch("/api/studio/boards")["boards"][0]
        route = "/api/studio/boards/" + board["id"]
        payload = {"video_base64": base64.b64encode(raw).decode()}
        with patch.object(self.server.studio, "_save", side_effect=OSError("disk unavailable")):
            with self.assertRaises(urllib.error.HTTPError) as failure:
                self.fetch(route + "/import-clip", payload)
            with failure.exception as response:
                self.assertEqual(response.code, 500)
                self.assertIn("All references", json.load(response)["error"])
        self.assertEqual(self.fetch(route)["board"], board)
        existing = self.fetch("/api/shots?motion=clip")["shots"]
        self.assertEqual(len(existing), 1)
        result = self.fetch(route + "/import-clip", payload)
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["shot"]["id"], existing[0]["id"])
        self.assertEqual(result["board"]["frames"][0]["shot_id"], existing[0]["id"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_import_and_trim_real_clip(self):
        path = Path(self.temp.name) / "sample.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=128x96:rate=12",
                        "-t","1","-pix_fmt","yuv420p",str(path)],check=True)
        video = base64.b64encode(path.read_bytes()).decode()
        unlinked = self.fetch("/api/desk/import-clip", {"video_base64": video, "title": "Camera test"})
        shot = self.fetch("/api/desk/import-clip", {
            "video_base64": video, "title": "Suggested replacement caption",
            "source_name": "ShotDeck official motion export",
            "source_url": "https://shotdeck.com/shots?search=Camera+test&shotId=TESTCLIP",
        })
        self.assertEqual(shot["id"], unlinked["id"])
        self.assertEqual(shot["title"], "Camera test")
        with self.assertRaises(urllib.error.HTTPError) as conflicting_link:
            self.fetch("/api/desk/import-clip", {"video_base64": video,
                       "source_url": "https://shotdeck.com/shots?shotId=OTHERREF"})
        self.assertEqual(conflicting_link.exception.code, 400)
        self.assertEqual(self.fetch("/api/shots/" + shot["id"])["source_url"], shot["source_url"])
        self.assertEqual(self.fetch("/api/shots?collection=shotdeck")["total"], 0)
        with self.assertRaises(urllib.error.HTTPError) as changed_source:
            self.fetch("/api/shots/" + shot["id"], {"source_name": "Unrelated source"}, method="PUT")
        self.assertEqual(changed_source.exception.code, 400)
        self.assertNotIn("source_timecode", shot)
        edited = self.fetch("/api/shots/" + shot["id"], {"source_timecode": "00:01:04"}, method="PUT")
        portable = Path(self.temp.name) / "portable"
        copy = Desk(portable, Catalog(portable)).import_clip(dict(edited, video_base64=video))
        self.assertEqual(copy.get("source_timecode"), "00:01:04")
        self.assertEqual(copy["source_url"], shot["source_url"])
        legacy_payload = dict(edited, source_name="Personal import", source_url="", video_base64=video)
        legacy_payload.pop("private_shotdeck_reference")
        fresh_destination = Path(self.temp.name) / "legacy-fresh"
        fresh = Desk(fresh_destination, Catalog(fresh_destination)).import_clip(legacy_payload)
        self.assertTrue(fresh["private_shotdeck_reference"])
        self.assertEqual(fresh["source_name"], "Personal import")
        self.assertEqual(fresh["original_provenance"], shot["original_provenance"])
        legacy_destination = Path(self.temp.name) / "legacy-portable"
        legacy_catalog = Catalog(legacy_destination)
        legacy_desk = Desk(legacy_destination, legacy_catalog)
        duplicate = legacy_desk.import_clip({"title": "Existing poster", "video_base64": video})
        legacy_catalog.update_shot(duplicate["id"], {"title": "My caption"})
        legacy = legacy_desk.import_clip(legacy_payload)
        self.assertEqual(legacy["id"], duplicate["id"])
        self.assertEqual(legacy["title"], "My caption")
        self.assertTrue(legacy["private_shotdeck_reference"])
        self.assertEqual(legacy["original_provenance"], shot["original_provenance"])
        with self.assertRaisesRegex(ValueError, "read-only"):
            legacy_catalog.update_shot(legacy["id"], {"license": "CC0 1.0"})
        url = self.fetch("/api/desk/state")["clips"][shot["id"]]
        def original_still(image, source_id):
            return self.fetch("/api/shots", {"image_base64": base64.b64encode(image).decode(),
                              "original_sha256": hashlib.sha256(image).hexdigest(),
                              "provenance_kind": "shotdeck_reference", "title": "Camera test",
                              "source_url": "https://shotdeck.com/shots?shotId=" + source_id})

        still = original_still(JPEG, "TESTCLIP")
        same_title = original_still(PATTERN_JPEG, "OTHERREF")
        endpoint = "/api/desk/matched-clips?id="
        expected = {"clips": [{"id": shot["id"], "title": "Camera test", "url": url}]}
        self.assertEqual(self.fetch(endpoint + still["id"]), expected)
        self.assertEqual(self.fetch(endpoint + same_title["id"]), {"clips": []})
        self.assertIsNone(self.server.desk.clip_path(still["id"]))
        request = urllib.request.Request(self.server.origin+url, headers={"Range":"bytes=0-11"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 206)
            self.assertIn(b"ftyp",response.read())
        trimmed = self.fetch("/api/desk/trim", {"id":shot["id"],"start":0,"duration":.5,"format":"gif"})
        with urllib.request.urlopen(self.server.origin+trimmed["url"]) as response:
            self.assertEqual(response.read(3),b"GIF")
        self.fetch("/api/shot-lifecycle", {"ids": [shot["id"]], "action": "archive"})
        self.assertEqual(self.fetch(endpoint + still["id"]), {"clips": []})
        self.fetch("/api/shot-lifecycle", {"ids": [shot["id"]], "action": "restore"})
        self.assertEqual(self.fetch(endpoint + still["id"]), expected)

