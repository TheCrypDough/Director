"""HTTP integration tests through the same entry points used by the browser."""
import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.server import LocalServer
from media_fixtures import JPEG, PATTERN_JPEG


class WorkspaceHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = LocalServer(0, Path(self.temp.name), schedule=False)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.token = self.fetch("/api/session")["token"]

    def fetch(self, path, data=None, method=None):
        headers = {}
        if data is not None:
            headers = {"Content-Type": "application/json", "X-Director-Token": self.token}
        request = urllib.request.Request(self.server.origin + path,
                                         data=None if data is None else json.dumps(data).encode(),
                                         method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=20) as result:
            return json.load(result)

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
        self.assertEqual(self.fetch("/api/library-size"), {"count": 2})
        self.assertEqual(self.fetch("/api/shots?collection=shotdeck")["total"], 0)
        found = self.fetch(scope + "&q=lantern&lighting=Practical+light&color=Amber")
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

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_import_and_trim_real_clip(self):
        path = Path(self.temp.name) / "sample.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=128x96:rate=12",
                        "-t","1","-pix_fmt","yuv420p",str(path)],check=True)
        video = base64.b64encode(path.read_bytes()).decode()
        shot = self.fetch("/api/desk/import-clip", {
            "video_base64": video, "title": "Camera test",
            "source_name": "ShotDeck official motion export",
            "source_url": "https://shotdeck.com/shots?shotId=TESTCLIP",
        })
        self.assertEqual(self.fetch("/api/shots?collection=shotdeck")["total"], 0)
        with self.assertRaises(urllib.error.HTTPError) as changed_source:
            self.fetch("/api/shots/" + shot["id"], {"source_name": "Personal import"}, method="PUT")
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
        request = urllib.request.Request(self.server.origin+url, headers={"Range":"bytes=0-11"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 206)
            self.assertIn(b"ftyp",response.read())
        trimmed = self.fetch("/api/desk/trim", {"id":shot["id"],"start":0,"duration":.5,"format":"gif"})
        with urllib.request.urlopen(self.server.origin+trimmed["url"]) as response:
            self.assertEqual(response.read(3),b"GIF")

