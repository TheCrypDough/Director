"""Private arrival state follows real ShotDeck imports and catalog visibility."""
import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from director import arrivals
from director.catalog import Catalog
from director.server import LocalServer
from director.shotdeck import import_deck, initialize_private_feed
from media_fixtures import JPEG, PATTERN_JPEG, PNG, deck


ENDPOINT = "/api/shotdeck/arrivals"
THIRD_JPEG = JPEG[:2] + b"\xff\xfe\x00\x03A" + JPEG[2:]


class ArrivalsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def run_server(self):
        self.server = LocalServer(0, self.root, schedule=False)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def request(self, path=ENDPOINT, body=None, *, method=None, headers=None):
        request_headers = {"Origin": self.server.origin, "X-Director-Token": self.server.token}
        request_headers.update(headers or {})
        if body is not None:
            request_headers.setdefault("Content-Type", "application/json")
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(self.server.origin + path, body, request_headers, method=method)
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            return json.load(response)

    def import_zip(self, *images):
        self.request("/api/shotdeck/import?shot_size=Wide+Shot", deck(*images).getvalue(),
                     headers={"Content-Type": "application/zip"})

    def test_selected_jpeg_uses_the_original_shot_id_and_deduplicates(self):
        self.run_server()
        endpoint = "/api/shotdeck/import-jpeg?filename="
        headers = {"Content-Type": "image/jpeg"}
        path = endpoint + "City+at+night_ABC12345.jpeg&shot_size=Wide+shot"
        self.assertEqual(self.request(path, JPEG, headers=headers)["imported"], 1)
        self.assertEqual(self.request(path, JPEG, headers=headers)["imported"], 0)
        item, = self.request()["items"]
        shot = item["shot"]
        self.assertEqual(shot["source_url"], "https://shotdeck.com/shots?shotId=ABC12345")
        self.assertEqual(shot["shot_size"], "Wide shot")
        self.assertEqual(shot["film"], "City at night")
        self.assertEqual(self.server.catalog.media_path(shot["id"]).read_bytes(), JPEG)
        self.assertEqual(shot["provenance_kind"], "shotdeck_reference")
        for filename in ("unlinked.jpg", "fun_ABC12345.mp4", "../fun_ABC12345.jpg",
                         "one_ABC12345.jpg&filename=two_ABC12345.jpg", "conflict_XYZ67890.jpg"):
            with self.subTest(filename=filename):
                with self.assertRaises(urllib.error.HTTPError) as invalid:
                    self.request(endpoint + filename, JPEG, headers=headers)
                with invalid.exception as response:
                    self.assertEqual(response.code, 400)
                    self.assertTrue(json.load(response)["error"])
        self.assertEqual(self.request()["unread"], 1)

    def test_selected_standalone_export_still_requires_jpeg(self):
        self.run_server()
        endpoint = "/api/shotdeck/import-jpeg?filename=Fixture_ABC12345"
        for suffix, content_type, code in ((".png", "image/png", 415),
                                           (".png", "image/jpeg", 400),
                                           (".jpg", "image/jpeg", 400)):
            with self.subTest(suffix=suffix, content_type=content_type):
                with self.assertRaises(urllib.error.HTTPError) as invalid:
                    self.request(endpoint + suffix, PNG, headers={"Content-Type": content_type})
                with invalid.exception as response:
                    self.assertEqual(response.code, code)
        self.assertEqual(self.request()["unread"], 0)

    def test_reopens_older_workspace_and_keeps_read_state_separate_from_shot(self):
        catalog = Catalog(self.root)
        initialize_private_feed(catalog)
        import_deck(catalog, deck(("Old still.jpg", JPEG)))
        self.run_server()
        row, = self.request()["items"]
        shot = self.request("/api/shots/" + row["shot"]["id"])
        self.assertEqual(shot, row["shot"])
        self.assertFalse(row["read"])
        self.assertTrue(row["added_at"])
        self.assertEqual(self.request(body={"sequence": row["sequence"], "read": True})["unread"], 0)
        reopened = Catalog(self.root)
        arrivals.initialize(reopened)
        self.assertTrue(arrivals.page(reopened, {})["items"][0]["read"])
        self.assertEqual(reopened.get(shot["id"]), shot)
        import_deck(reopened, deck(("Headless refresh.jpg", PATTERN_JPEG)))
        self.assertEqual(self.request(ENDPOINT + "?limit=0")["unread"], 1)
        newest, = self.request(ENDPOINT + "?view=unread")["items"]
        self.assertGreater(newest["sequence"], row["sequence"])

    def test_pagination_and_mark_all_acknowledge_only_the_viewed_sequence(self):
        self.run_server()
        self.assertEqual(self.request(ENDPOINT + "?limit=0"),
                         {"items": [], "total": 0, "unread": 0, "latest": 0, "next": None})
        self.import_zip(("First.jpg", JPEG), ("Second.jpg", PATTERN_JPEG))
        snapshot = self.request(ENDPOINT + "?view=unread&limit=1")
        second, = snapshot["items"]
        self.assertEqual(snapshot["next"], second["sequence"])
        self.assertEqual(snapshot["latest"], second["sequence"])
        self.assertEqual(second["shot"]["shot_size"], "Wide Shot")
        self.assertEqual(self.request(ENDPOINT + "?limit=0")["unread"], 2)

        self.import_zip(("Third.jpg", THIRD_JPEG), ("Duplicate.jpg", JPEG))
        older = self.request(ENDPOINT + f"?view=unread&limit=1&before={snapshot['next']}")
        first, = older["items"]
        self.assertLess(first["sequence"], second["sequence"])
        self.assertIsNone(older["next"])
        after = self.request(body={"through": snapshot["latest"]})
        self.assertGreater(after["latest"], snapshot["latest"])
        self.assertEqual((after["unread"], after["total"]), (1, 3))
        third, = self.request(ENDPOINT + "?view=unread")["items"]
        self.assertEqual(third["sequence"], after["latest"])
        self.assertEqual(self.request(body={"through": snapshot["latest"]}), after)

    def test_archive_trash_restore_and_promotion_keep_one_arrival_per_original(self):
        self.run_server()
        personal = self.request("/api/shots", {"title": "Personal JPEG",
                                "image_base64": base64.b64encode(JPEG).decode()})
        self.assertEqual(self.request()["total"], 0)
        self.import_zip(("Promoted.jpg", JPEG), ("Second.jpg", PATTERN_JPEG))
        newest, promoted = self.request()["items"]
        self.assertEqual(promoted["shot"]["id"], personal["id"])
        sid = promoted["shot"]["id"]
        self.request(body={"sequence": promoted["sequence"], "read": True})
        self.request("/api/shots/" + sid, {"shot_size": "Close up"}, method="PUT")
        self.request("/api/shot-lifecycle", {"action": "archive", "ids": [sid]})
        self.request("/api/shot-lifecycle", {"action": "trash", "ids": [newest["shot"]["id"]]})
        self.assertEqual(self.request()["total"], 0)
        self.assertEqual(self.request(body={"through": newest["sequence"]})["latest"], 0)
        self.request("/api/shot-lifecycle", {"action": "restore", "ids": [sid, newest["shot"]["id"]]})
        restored = self.request()["items"]
        self.assertEqual([(row["sequence"], row["read"]) for row in restored],
                         [(newest["sequence"], False), (promoted["sequence"], True)])
        self.assertEqual(restored[1]["shot"]["shot_size"], "Close up")
        self.assertEqual(self.request(body={"sequence": promoted["sequence"], "read": False})["unread"], 2)

    def test_a_jpeg_with_retained_private_provenance_is_excluded_until_promoted(self):
        self.run_server()
        copy = self.request("/api/shots", {"title": "Private clip poster",
                            "private_shotdeck_reference": True,
                            "image_base64": base64.b64encode(JPEG).decode()})
        self.assertTrue(copy["private_shotdeck_reference"])
        self.assertEqual(self.request()["total"], 0)
        self.import_zip(("Original still.jpg", JPEG))
        row, = self.request()["items"]
        self.assertEqual(row["shot"]["id"], copy["id"])
        self.assertEqual(row["shot"]["provenance_kind"], "shotdeck_reference")

    def test_rejects_malformed_cursors_and_unauthorized_updates(self):
        self.run_server()
        attempts = [(ENDPOINT + suffix, None, {}, 400) for suffix in (
            "?limit=-1", "?limit=101", "?before=0", "?limit=0&limit=1", "?view=activity")]
        attempts += [(ENDPOINT, body, {}, 400) for body in (
            {"sequence": True, "read": True}, {"sequence": 1, "read": 1}, {"through": "1"},
            {"through": 2**63}, {"sequence": 1, "read": True, "through": 1})]
        attempts += [(ENDPOINT, {"through": 0}, {"X-Director-Token": "invalid"}, 403),
                     (ENDPOINT, {"through": 0}, {"Origin": "https://other.example"}, 403),
                     (ENDPOINT, {"sequence": 1, "read": True}, {}, 404)]
        for path, body, headers, status in attempts:
            with self.subTest(path=path, body=body, headers=headers):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.request(path, body, headers=headers)
                self.assertEqual(error.exception.code, status)
                error.exception.close()
