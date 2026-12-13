import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from director.catalog import Catalog
from director.live_review import LiveReview
from director.server import LocalServer
from director.sharing import public_image
from director.studio import Studio, StudioError
from media_fixtures import JPEG, PATTERN_JPEG


class LiveReviewTests(unittest.TestCase):
    salt = "a0" * 16

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.catalog = Catalog(self.root)
        self.studio = Studio(self.root, self.catalog)
        self.review = LiveReview(self.studio, self.catalog)
        self.private_metadata = b"PRIVATE JPEG COMMENT"
        comment = b"\xff\xfe" + (len(self.private_metadata) + 2).to_bytes(2, "big") + self.private_metadata
        self.image = PATTERN_JPEG[:2] + comment + PATTERN_JPEG[2:]
        self.shot = self.import_image(self.image)
        self.shotdeck = self.import_image(JPEG, source_url="https://shotdeck.com/shots?shotId=PRIVATE_DECK_LINK")
        self.unlicensed = self.import_image(JPEG + b"different file", license="All rights reserved")
        self.uncredited = self.import_image(JPEG + b"uncredited", attribution="")
        board = self.studio.handle("GET", "/api/studio/boards")["boards"][0]
        self.board_path = "/api/studio/boards/" + board["id"]
        board.update(title="Review cut", notes="PRIVATE BOARD BRIEF", internal={"key": "PRIVATE PROJECT KEY"})
        board["frames"] = [
            {"id": "one", "shot_id": self.shot["id"], "title": "First frame", "notes": "Optional frame note",
             "prompt": "PRIVATE FRAME PROMPT", "image_url": "https://local.example/private.png", "duration": 2, "x": 55,
             "production_take": {"shot_id": "shot-01234567890123456789"}},
            {"id": "card", "type": "note", "title": "Optional note card", "notes": "Optional card body"},
            {"id": "deck", "shot_id": self.shotdeck["id"], "title": "Reference caption"},
            {"id": "legacy-card", "title": "Optional legacy card"},
            {"id": "license", "shot_id": self.unlicensed["id"], "title": "Unlicensed caption"},
            {"id": "credit", "shot_id": self.uncredited["id"], "title": "Uncredited caption"},
        ]
        self.board = self.studio.handle("PUT", self.board_path, board)["board"]

    def import_image(self, image, **changes):
        fields = {"image_base64": base64.b64encode(image).decode(), "title": "Library title", "film": "Public film",
                  "shot_size": "Close-up", "attribution": "Credit name", "license": "CC BY 4.0",
                  "source_url": "https://example.org/credited-shot", "license_url": "https://creativecommons.org/licenses/by/4.0/"}
        return self.catalog.import_shot({**fields, **changes})

    def project(self, **updates):
        return self.review.board({"board_id": self.board["id"], "include_notes": False, "images": False, **updates})

    def frame_payload(self, frame_id="one", **updates):
        return {"board_id": self.board["id"], "revision": self.board["revision"], "frame_id": frame_id, **updates}

    def edit(self, changes, frame_id="one", include_notes=False, **updates):
        return self.review.edit(self.frame_payload(frame_id, include_notes=include_notes, changes=changes, **updates))["board"]

    def error_status(self, status, operation, *args, **kwargs):
        with self.assertRaises(StudioError) as error:
            operation(*args, **kwargs)
        self.assertEqual(status, error.exception.status)

    def test_projection_uses_only_review_fields_and_opt_in_notes(self):
        result = self.project()
        self.assertEqual({"title", "revision", "frames"}, result.keys())
        self.assertEqual("Review cut", result["title"])
        self.assertEqual(["one", "deck", "license", "credit"], [frame["id"] for frame in result["frames"]])
        first, private, _, _ = result["frames"]
        self.assertEqual({"id": "one", "title": "First frame", "duration": 2, "shot_size": "Close-up", "film": "Public film",
                          "attribution": "Credit name", "license": "CC BY 4.0", "source_url": "https://example.org/credited-shot",
                          "license_url": "https://creativecommons.org/licenses/by/4.0/"}, first)
        self.assertIsNone(private["source_url"])
        self.assertIsNone(private["license_url"])
        with_notes = self.project(include_notes=True, images=True)
        self.assertEqual(["one", "card", "deck", "legacy-card", "license", "credit"], [frame["id"] for frame in with_notes["frames"]])
        self.assertEqual("Optional frame note", with_notes["frames"][0]["notes"])
        self.assertEqual("Optional card body", with_notes["frames"][1]["notes"])
        self.assertIsNone(with_notes["frames"][1]["duration"])
        self.assertIsNone(with_notes["frames"][3]["duration"])
        self.assertEqual([self.shot["id"]], [frame["image_id"] for frame in with_notes["frames"] if "image_id" in frame])
        serialized = json.dumps(with_notes)
        for secret in ("PRIVATE", "private.png", "production_take", "shot-01234567890123456789", self.board["id"]):
            self.assertNotIn(secret, serialized)

    def test_image_endpoint_strips_metadata_and_rechecks_permissions(self):
        data_url = self.review.image(self.frame_payload())["data_url"]
        prefix, body = data_url.split(",", 1)
        self.assertEqual("data:image/jpeg;base64", prefix)
        decoded = base64.b64decode(body)
        self.assertEqual(public_image(PATTERN_JPEG)[0], decoded)
        self.assertNotIn(self.private_metadata, decoded)
        for frame in ("card", "deck", "license", "credit", "elsewhere", self.shot["id"]):
            with self.subTest(frame=frame):
                self.error_status(404, self.review.image, self.frame_payload(frame))
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [self.shot["id"]]})
        self.assertNotIn("image_id", self.project(images=True)["frames"][0])
        self.error_status(404, self.review.image, self.frame_payload())

    def test_matching_is_opt_in_salted_and_independent_of_image_redistribution(self):
        default = self.project(include_notes=True)
        self.assertTrue(all("match_key" not in frame for frame in default["frames"]))
        digest = sha256(self.image).hexdigest()
        key = sha256(f"{self.salt}:{digest}".encode("ascii")).hexdigest()
        expected_shotdeck = sha256(f"{self.salt}:{sha256(JPEG).hexdigest()}".encode("ascii")).hexdigest()
        response = self.project(include_notes=True, match_salt=self.salt)
        projected = {frame["id"]: frame.get("match_key") for frame in response["frames"]}
        self.assertEqual(key, projected["one"])
        self.assertEqual(expected_shotdeck, projected["deck"])
        self.assertIsNone(projected["card"])
        self.assertIsNone(projected["legacy-card"])
        self.assertIsNotNone(projected["license"])
        self.assertIsNotNone(projected["credit"])
        self.assertNotEqual(key, self.project(match_salt="b0" * 16)["frames"][0]["match_key"])
        self.assertNotIn(digest, json.dumps(response))
        self.assertNotIn(self.shot["id"], json.dumps(response))
        self.assertNotIn(self.salt, json.dumps(response))

        # The guest can resolve a reference with only the copied media in its library.
        guest_root = self.root / "guest"
        guest_catalog = Catalog(guest_root)
        guest = LiveReview(Studio(guest_root, guest_catalog), guest_catalog)
        query = {"match_salt": self.salt, "keys": [key, expected_shotdeck]}
        self.assertEqual({"matches": {}}, guest.matches(query))
        same_media = guest_catalog.import_shot({"image_base64": base64.b64encode(self.image).decode(), "title": "Guest's still"})
        self.assertEqual({"matches": {key: same_media["id"]}}, guest.matches(query))
        guest_catalog.set_shot_lifecycle({"action": "trash", "ids": [same_media["id"]]})
        self.assertEqual({"matches": {}}, guest.matches(query))
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [self.shot["id"]]})
        self.assertNotIn("match_key", self.project(match_salt=self.salt)["frames"][0])

    def test_matching_validates_the_entire_request(self):
        key = "a1" * 32
        for salt in (None, True, "A0" * 16, "a" * 31, "a" * 33, "g" * 32):
            with self.subTest(salt=salt):
                self.error_status(400, self.project, match_salt=salt)
                self.error_status(400, self.review.matches, {"match_salt": salt, "keys": [key]})
        for keys in ([], key, [key] * 201, [key, "A1" * 32], [key, "a" * 63], [key, 123], [key, None]):
            with self.subTest(keys=str(keys)[:80]):
                self.error_status(400, self.review.matches, {"match_salt": self.salt, "keys": keys})
        self.error_status(400, self.review.matches, {"keys": [key]})
        self.error_status(400, self.review.matches, {"match_salt": self.salt, "keys": [key], "board_id": self.board["id"]})
        self.assertEqual({"matches": {}}, self.review.matches({"match_salt": self.salt, "keys": [key] * 200}))

    def test_review_reports_oversized_visible_text_instead_of_truncating(self):
        frame = self.board["frames"][0]
        frame["title"] = "x" * 301
        self.studio.handle("PUT", self.board_path, self.board)
        with self.assertRaisesRegex(StudioError, "Frame 1.*caption over 300 characters"):
            self.project()
        latest = self.studio.handle("GET", self.board_path)["board"]
        latest["frames"][0].update(title="x" * 300, notes="y" * 8001)
        self.studio.handle("PUT", self.board_path, latest)
        self.assertEqual("x" * 300, self.project()["frames"][0]["title"])
        with self.assertRaisesRegex(StudioError, "Frame 1.*notes over 8000 characters"):
            self.project(include_notes=True)
        latest = self.studio.handle("GET", self.board_path)["board"]
        latest["frames"][0]["notes"] = "y" * 8000
        self.studio.handle("PUT", self.board_path, latest)
        self.assertEqual("y" * 8000, self.project(include_notes=True)["frames"][0]["notes"])

    def test_review_excludes_private_address_and_signed_links(self):
        for url in ("http://127.0.0.1/file", "https://10.0.0.1/file", "http://0x7f.0.0.1/file", "https://work.internal/file", "file:///secret",
                    "https://user:password@example.org/file", "https://example.org/file?token=PRIVATE", "https://example.org/file#PRIVATE"):
            with self.subTest(url=url):
                self.catalog.update_shot(self.shot["id"], {"source_url": url, "license_url": url})
                frame = self.project(images=True)["frames"][0]
                self.assertIsNone(frame["source_url"])
                self.assertIsNone(frame["license_url"])

    def test_edit_changes_only_visible_fields_and_keeps_hidden_card_slots(self):
        updated = self.edit({"title": "Revised frame", "duration": 7.25, "position": 4})
        self.assertEqual(self.board["revision"] + 1, updated["revision"])
        self.assertEqual(["deck", "card", "license", "legacy-card", "credit", "one"], [frame["id"] for frame in updated["frames"]])
        originals = {frame["id"]: frame for frame in self.board["frames"]}
        originals["one"] = {**originals["one"], "title": "Revised frame", "duration": 7.25}
        self.assertEqual(originals, {frame["id"]: frame for frame in updated["frames"]})
        self.assertEqual(self.board["internal"], updated["internal"])
        self.assertEqual(self.board["notes"], updated["notes"])
        stored = json.loads(self.studio.path.read_text(encoding="utf-8"))
        self.assertIn(updated, stored["boards"])
        self.error_status(409, self.edit, {"title": "Stale"})
        self.error_status(409, self.review.image, self.frame_payload())

    def test_note_card_can_be_edited_and_reordered_when_visible(self):
        self.error_status(403, self.edit, {"notes": "Hidden"})
        self.error_status(404, self.edit, {"title": "Hidden"}, frame_id="card")
        self.error_status(400, self.edit, {"duration": 4}, frame_id="card", include_notes=True)
        updated = self.edit({"title": "Note heading", "notes": "Revised note", "position": 1}, frame_id="card", include_notes=True)
        self.assertEqual(["card", "one", "deck", "legacy-card", "license", "credit"], [frame["id"] for frame in updated["frames"]])
        self.assertEqual("Revised note", updated["frames"][0]["notes"])

    def test_review_round_trips_minimum_and_maximum_durations(self):
        for duration in (1 / 24, 60):
            with self.subTest(duration=duration):
                self.board = self.edit({"duration": duration})
                self.assertEqual(self.board["frames"][0]["duration"], duration)
                self.assertEqual(self.project()["frames"][0]["duration"], duration)
                saved = json.loads(self.studio.path.read_text(encoding="utf-8"))
                self.assertIn(self.board, saved["boards"])

    def test_invalid_edits_are_atomic(self):
        for changes in ({}, {"x": 3}, {"prompt": "Injected"}, {"title": 5}, {"title": "x" * 301}, {"title": ""}, {"title": " \t"},
                        {"notes": "x" * 8001}, {"notes": "\ud800"},
                        {"duration": True}, {"duration": "2"}, {"duration": float("nan")}, {"duration": float("inf")},
                        {"duration": 0}, {"duration": 1 / 48}, {"duration": 60 + 1 / 24},
                        {"position": 1.0}, {"position": True}, {"position": 0}, {"position": 7}):
            with self.subTest(changes=str(changes)[:80]):
                self.error_status(400, self.edit, changes, include_notes=True)
        self.error_status(400, self.edit, {"title": "Changed"}, revision=True)
        self.error_status(400, self.project, include_notes=1)
        self.error_status(400, self.project, extra="unexpected")
        self.assertEqual(self.board, self.studio.handle("GET", self.board_path)["board"])

    def test_competing_edits_cannot_both_use_the_same_revision(self):
        thread_ready = threading.Barrier(2)

        def change(title):
            thread_ready.wait(timeout=5)
            try:
                return self.edit({"title": title})["revision"]
            except StudioError as error:
                return error.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(change, ("Edit one", "Edit two")))
        self.assertCountEqual([self.board["revision"] + 1, 409], outcomes)

    def test_archived_project_rejects_every_review_operation(self):
        archived = self.studio.handle("POST", self.board_path + "/lifecycle", {"status": "archived"})["board"]
        self.error_status(409, self.project)
        self.error_status(409, self.review.image, self.frame_payload(revision=archived["revision"]))
        self.error_status(409, self.edit, {"title": "Hidden"}, revision=archived["revision"])

    def test_http_routes_use_existing_local_session_authentication(self):
        with LocalServer(0, self.root, schedule=False) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                routes = {
                    "board": ({"board_id": self.board["id"], "images": False, "include_notes": False}, "frames"),
                    "image": (self.frame_payload(), "data_url"),
                    "matches": ({"match_salt": self.salt, "keys": ["f" * 64]}, "matches"),
                    "edit": (self.frame_payload(include_notes=False, changes={"title": "Local HTTP edit"}), "board"),
                }
                for action, (payload, result_key) in routes.items():
                    with self.subTest(action=action):
                        url = f"{server.origin}/api/live/{action}"
                        request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
                        with self.assertRaises(urllib.error.HTTPError) as error:
                            urllib.request.urlopen(request, timeout=5)
                        self.assertEqual(403, error.exception.code)
                        request.add_header("X-Director-Token", server.token)
                        request.add_header("Origin", "https://other.example.org")
                        with self.assertRaises(urllib.error.HTTPError) as error:
                            urllib.request.urlopen(request, timeout=5)
                        self.assertEqual(403, error.exception.code)
                        request.add_header("Origin", server.origin)
                        with urllib.request.urlopen(request, timeout=5) as response:
                            self.assertEqual("no-store", response.headers["Cache-Control"])
                            self.assertIn(result_key, json.load(response))
            finally:
                server.shutdown()
                thread.join(timeout=5)
