"""Saved ShotDeck URLs stay private and follow the local original's availability."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from director.catalog import Catalog
from director.server import LocalServer
from director.shotdeck import import_deck
from media_fixtures import JPEG, PATTERN_JPEG, deck


ENDPOINT = "/api/shotdeck/links"
SOURCE = "https://shotdeck.com/shots?shotId="
EXACT, OTHER_CASE, UNMATCHED, DUPLICATE, MOTION, PERSONAL, RETIRED = (
    SOURCE + code for code in ("AbC12345", "ABC12345", "Waiting1", "Dup12345", "Motion01", "Person01", "Retired1")
)


class ShotLinkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def run_server(self):
        server = LocalServer(0, self.root, schedule=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server, server, thread)
        self.server = server
        return server, thread

    @staticmethod
    def stop_server(server, thread):
        server.shutdown()
        thread.join(5)
        server.server_close()

    def request(self, path=ENDPOINT, body=None, *, headers=None):
        request_headers = {"Origin": self.server.origin, "X-Director-Token": self.server.token}
        request_headers.update(headers or {})
        if body is not None:
            request_headers.setdefault("Content-Type", "application/json")
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        with urlopen(Request(self.server.origin + path, body, request_headers), timeout=5) as response:
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            return json.load(response)

    def rejected(self, code, *args, **kwargs):
        with self.assertRaises(HTTPError) as rejected:
            self.request(*args, **kwargs)
        rejected.exception.close()
        self.assertEqual(rejected.exception.code, code)

    @staticmethod
    def import_original(catalog, url, data):
        digest = hashlib.sha256(data).hexdigest()
        imported = import_deck(catalog, deck(("Original still.jpg", data)),
                               deck_metadata={digest: {"source_url": url, "original_sha256": digest}})
        return imported["ids"][0]

    def test_reopens_older_workspace_and_preserves_first_link_order(self):
        catalog = Catalog(self.root)
        sid = self.import_original(catalog, EXACT, JPEG)
        server, thread = self.run_server()
        self.assertEqual(self.request(), dict(total=0, ready=0, waiting=0, ambiguous=0, items=[], next=None))
        self.assertEqual(self.request(body={"links": [EXACT, OTHER_CASE, EXACT]}), {"added": 2})
        self.assertEqual(self.request(body={"links": [UNMATCHED, OTHER_CASE]}), {"added": 1})
        self.stop_server(server, thread)
        self.run_server()

        page = self.request(ENDPOINT + "?offset=0&limit=2")
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["next"], 2)
        self.assertEqual([item["source_url"] for item in page["items"]], [UNMATCHED, EXACT])
        self.assertEqual(page["items"][1]["shotdeck_id"], "AbC12345")
        self.assertEqual(page["items"][1]["shot"], self.request("/api/shots/" + sid))
        last = self.request(ENDPOINT + "?offset=2&limit=2")
        self.assertEqual(last["items"], [dict(source_url=OTHER_CASE, shotdeck_id="ABC12345", status="waiting", shot=None)])
        self.assertIsNone(last["next"])
        self.assertEqual(self.request(ENDPOINT + "?view=ready")["items"], [page["items"][1]])
        self.assertEqual(self.request(ENDPOINT + "/remove", {"links": [EXACT, EXACT]}), {"removed": 1})
        self.assertEqual(self.request(ENDPOINT + "/remove", {"links": [EXACT]}), {"removed": 0})
        self.assertEqual(self.request("/api/shots/" + sid), catalog.get(sid))
        self.assertEqual(catalog.media_path(sid).read_bytes(), JPEG)
        self.assertEqual(self.request(body={"links": [EXACT]}), {"added": 1})
        self.assertEqual(self.request()["items"][0]["shot"]["id"], sid)

    def test_follows_inbox_import_and_archive_trash_restore(self):
        self.run_server()
        self.request(body={"links": [OTHER_CASE, UNMATCHED]})
        self.assertEqual(self.request()["waiting"], 2)

        inbox = self.server.catalog.shotdeck_inbox_path()
        (inbox / "Still.jpeg").write_bytes(JPEG)
        (inbox / "Still.jpeg.metadata.json").write_text(
            json.dumps({"source_url": OTHER_CASE, "original_sha256": hashlib.sha256(JPEG).hexdigest()}),
            encoding="utf-8",
        )
        self.request("/api/shotdeck/inbox/process", {})
        item, = self.request(ENDPOINT + "?view=ready")["items"]
        self.assertEqual(item["source_url"], OTHER_CASE)
        sid = item["shot"]["id"]
        for action in ("archive", "trash", "restore"):
            self.request("/api/shot-lifecycle", {"action": action, "ids": [sid]})
            current = self.request()["items"][0]
            self.assertEqual(current["status"], "ready" if action == "restore" else "waiting")
            if action != "restore":
                self.assertIsNone(current["shot"])

        saved = self.server.catalog.media_path(sid)
        moved = saved.with_suffix(".missing")
        saved.rename(moved)
        self.assertEqual(self.request()["waiting"], 2)
        moved.rename(saved)
        self.assertEqual(self.request()["ready"], 1)

    def test_duplicate_candidates_never_guess_and_waiting_includes_ambiguous(self):
        self.run_server()
        catalog = self.server.catalog
        sid = self.import_original(catalog, DUPLICATE, JPEG)
        other = self.import_original(catalog, DUPLICATE, PATTERN_JPEG)
        self.request(body={"links": [DUPLICATE, UNMATCHED]})
        page = self.request(ENDPOINT + "?view=waiting&limit=1")
        self.assertEqual((page["total"], page["ready"], page["waiting"], page["ambiguous"], page["next"]),
                         (2, 0, 1, 1, 1))
        self.assertEqual(page["items"], [dict(source_url=DUPLICATE, shotdeck_id="Dup12345",
                                             status="ambiguous", shot=None)])
        self.assertEqual(self.request(ENDPOINT + "?view=waiting&offset=1&limit=1")["items"][0]["status"], "waiting")
        self.assertEqual(self.request(ENDPOINT + "?view=ready")["items"], [])
        duplicate_file = catalog.media_path(other)
        duplicate_file.rename(duplicate_file.with_suffix(".missing"))
        self.assertEqual(self.request()["ambiguous"], 1)
        self.request("/api/shot-lifecycle", {"action": "trash", "ids": [other]})
        item, = self.request(ENDPOINT + "?view=ready")["items"]
        self.assertEqual(item["shot"]["id"], sid)

    def test_other_sources_retired_shots_and_motion_posters_do_not_match(self):
        self.run_server()
        catalog = self.server.catalog
        catalog.import_shot({"source_url": PERSONAL, "source_name": "ShotDeck",
                             "image_base64": base64.b64encode(JPEG).decode()})
        sid = self.import_original(catalog, RETIRED, PATTERN_JPEG)
        with catalog._db() as db:
            db.execute("INSERT INTO retired_catalog_shots VALUES (?)", (sid,))

        def decode(args):
            Path(args[-1]).write_bytes(JPEG)

        with patch.object(self.server.desk, "ffmpeg", side_effect=decode):
            clip = self.server.desk.import_clip_bytes({"source_url": MOTION},
                                                      b"\x00\x00\x00\x18ftypfixture MP4 bytes")
        poster = catalog.media_path(clip["id"]).read_bytes()
        self.assertEqual(self.import_original(catalog, MOTION, poster), clip["id"])
        self.request(body={"links": [PERSONAL, RETIRED, MOTION]})
        self.assertEqual([item["status"] for item in self.request()["items"]], ["waiting"] * 3)

    def test_rejects_entire_bad_batch_and_bounds_mutations_and_queries(self):
        self.run_server()
        self.request(body={"links": [EXACT]})
        invalid_urls = (None, {"url": EXACT}, SOURCE, EXACT + "&foo=1", EXACT + "#x",
                        EXACT + "\n", " " + EXACT, EXACT.replace("https", "http"),
                        EXACT.replace("shotdeck.com", "shotdeck.com.other.example"),
                        EXACT.replace("shotdeck.com", "shotdeck.com@other.example"),
                        EXACT.replace("shotdeck.com", "shotdeck.com:443"),
                        EXACT.replace("AbC", "%41bC"), SOURCE + "a" * 33)
        for path in (ENDPOINT, ENDPOINT + "/remove"):
            for invalid in invalid_urls:
                with self.subTest(path=path, invalid=invalid):
                    self.rejected(400, path, {"links": [EXACT if path.endswith("/remove") else OTHER_CASE, invalid]})
            for body in ({}, {"links": EXACT}, {"links": []}, {"links": [EXACT] * 201},
                         b'{"links":["bad"],"links":[]}', b"[" * 2000):
                self.rejected(400, path, body)
            self.rejected(403, path, {"links": [UNMATCHED]}, headers={"Origin": "https://other.example"})
            self.rejected(403, path, {"links": [UNMATCHED]}, headers={"X-Director-Token": ""})
            self.rejected(413, path, b"", headers={"Content-Length": str(128 * 1024 + 1)})
        for query in ("?offset=-1", "?offset=9223372036854775808", "?limit=0", "?limit=101",
                      "?limit=1&limit=2", "?view=unknown", "?unknown=1"):
            self.rejected(400, ENDPOINT + query)
        self.assertEqual([item["source_url"] for item in self.request()["items"]], [EXACT])
        self.assertEqual(self.request(ENDPOINT + "?offset=99")["items"], [])
        links = [SOURCE + f"AB{index:06}" for index in range(200)]
        self.assertEqual(self.request(body={"links": links}), {"added": 200})
        self.assertEqual([item["source_url"] for item in self.request()["items"]], links[:50])

    def test_concurrent_saves_of_same_link_are_idempotent(self):
        self.run_server()
        with ThreadPoolExecutor(max_workers=4) as workers:
            counts = list(workers.map(lambda _: self.request(body={"links": [EXACT]})["added"], range(8)))
        self.assertEqual(sum(counts), 1)
        self.assertEqual(self.request()["total"], 1)
