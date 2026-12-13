import json
import io
import hashlib
import math
import os
from array import array
from pathlib import Path
import subprocess
import shutil
import sys
import sqlite3
import base64
from contextlib import closing
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.server import LocalServer
from director.shotdeck import REFERENCE_RIGHTS, import_deck
from director.studio import RejectRedirects, RemoteMCP, Studio, StudioError, ffmpeg_path
from director.studio_mcp import dispatch
from media_fixtures import JPEG, PATTERN_JPEG, deck

if os.environ.get("DIRECTOR_REQUIRE_FFMPEG") == "1" and not ffmpeg_path():
    raise RuntimeError("DIRECTOR_REQUIRE_FFMPEG=1: real FFmpeg render verification is required, but FFmpeg is unavailable")


class CatalogFixture:
    def __init__(self, source=None):
        self.source = source
        self.requested = []

    def media_path(self, shot_id):
        self.requested.append(shot_id)
        return self.source if shot_id == "known-shot" else None

    def get(self, shot_id):
        return {"title": "Fixture media", "attribution": "Test artist", "license": "CC0", "source_url": "https://example.com/fixture"}


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="director-studio-test-")
        self.root = Path(self.directory.name)
        self.catalog = CatalogFixture()
        # These transport fixtures replace the legacy MCP client on the studio.
        with patch.dict(os.environ, {"DIRECTOR_HIGGSFIELD_CLIENT_ID": ""}):
            self.studio = Studio(self.root, self.catalog)
        self.board = self.studio.handle("GET", "/api/studio/boards")["boards"][0]

    def tearDown(self):
        self.directory.cleanup()

    def save(self, frames):
        self.board["frames"] = frames
        self.board = self.studio.handle("PUT", "/api/studio/boards/" + self.board["id"], {"board": self.board})["board"]
        return self.board

    def test_canvas_pin_duration_limit_and_total_render_budget(self):
        self.catalog.source = self.root / "reference.jpg"
        self.catalog.source.write_bytes(JPEG)
        frames = [{"id": str(index), "shot_id": "known-shot", "duration": 60} for index in range(10)]
        self.save(frames)
        board_path = "/api/studio/boards/" + self.board["id"]
        invalid = {**self.board, "frames": [{**frames[0], "duration": 60 + 1 / 24}]}
        with self.assertRaisesRegex(StudioError, "duration"):
            self.studio.handle("PUT", board_path, invalid)
        self.assertEqual(self.studio.handle("GET", board_path)["board"]["frames"][0]["duration"], 60)
        with patch("director.studio.ffmpeg_path", return_value="ffmpeg"):
            self.assertEqual(len(self.studio._render_options(self.board, {})["sources"]), 10)
            self.save([*frames, {"id": "11", "shot_id": "known-shot", "duration": 1 / 24}])
            with self.assertRaisesRegex(StudioError, "ten minutes"):
                self.studio._render_options(self.board, {})

    @unittest.skipUnless(shutil.which("ffmpeg"), "Desk needs FFmpeg on PATH")
    def test_long_production_clips_keep_native_pin_time_up_to_sixty_seconds(self):
        catalog = Catalog(self.root)
        desk = Desk(self.root, catalog)
        self.studio.catalog = catalog
        self.studio.clip_path = desk.clip_path
        for color, duration, expected in (("green", 30.5, 30.5), ("blue", 40, 40), ("red", 61, 60)):
            movie = self.root / f"{color}.mp4"
            subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                            f"color={color}:s=160x90:r=24:d={duration}", "-c:v", "libx264", "-threads", "1", str(movie)],
                           check=True, capture_output=True)
            imported = self.studio.import_production_clip(self.board["id"], {
                "video_base64": base64.b64encode(movie.read_bytes()).decode("ascii"),
            }, desk)
            self.board = imported["board"]
            self.assertEqual(self.board["frames"][-1]["duration"], expected)

        self.save([self.board["frames"][-1]])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 24})
        result = self.studio._render(self.board, options, {"id": "a" * 32})
        self.assertEqual((result["duration"], result["video_frames"]), (60, 1440))
        movie = self.studio.file(result["url"])
        decoded = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(movie), "-f", "framemd5", "-"],
                                 capture_output=True, text=True, check=True)
        self.assertEqual(sum(1 for line in decoded.stdout.splitlines() if line and not line.startswith("#")), 1440)

    @unittest.skipUnless(ffmpeg_path(), "Requires FFmpeg")
    def test_fit_preserves_edges_of_portrait_video_and_landscape_still_through_final_frame(self):
        # A square cut between opposite aspect ratios. Distinct color strips
        # mark all four original edges that a center crop would remove.
        video = self.root / "tall.mp4"
        image = self.root / "wide.png"
        for path, size, width, height in [(video, "90x180", "iw", "16"), (image, "180x90", "16", "ih")]:
            ends = f"drawbox=w={width}:h={height}:color=red:t=fill,drawbox=x=iw-{width}:y=ih-{height}:w={width}:h={height}:color=blue:t=fill"
            subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                            f"color=white:s={size}:d=1:r=12,{ends}", "-threads", "1",
                            *(["-frames:v", "1"] if path == image else ["-c:v", "libx264"]), str(path)], check=True)
        self.catalog.source = image
        self.studio.clip_path = lambda sid: video if sid == "clip" else None
        self.save([{"id": "a", "shot_id": "clip", "duration": 2},
                   {"id": "b", "shot_id": "known-shot", "duration": 2}])
        options = self.studio._render_options(self.board, {"width": 180, "height": 180, "fps": 12,
                                                          "framing": "fit", "include_clip_audio": True})
        result = self.studio._render(self.board, options, {"id": "9"*32})
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_bytes())
        self.assertEqual(manifest["framing"], "fit")
        self.assertEqual(result["framing"], "fit")
        raw = subprocess.check_output([ffmpeg_path(), "-v", "error", "-i", str(self.studio.file(result["url"])),
                                       "-pix_fmt", "rgb24", "-f", "rawvideo", "-threads", "1", "-"])
        self.assertEqual(len(raw), 48*180*180*3)

        def rgb(frame, x, y):
            n = ((frame*180+y)*180+x)*3
            return raw[n:n+3]

        for frame in (0, 23, 24, 47):
            a, b, bar = ((90, 3), (90, 176), (10, 90)) if frame < 24 else ((3, 90), (176, 90), (90, 10))
            self.assertGreater(rgb(frame, *a)[0], 200)
            self.assertLess(rgb(frame, *a)[2], 45)
            self.assertGreater(rgb(frame, *b)[2], 200)
            self.assertLess(rgb(frame, *b)[0], 45)
            self.assertLess(max(rgb(frame, *bar)), 20)
            self.assertGreater(min(rgb(frame, 90, 90)), 205)
        self.assertEqual(self.studio._render_options(self.board, {})["framing"], "fill")
        for invalid in ["zoom", None, [], 1]:
            with self.assertRaisesRegex(StudioError, "Fit entire shot"):
                self.studio._render_options(self.board, {"framing": invalid})

    def test_stale_link_cannot_add_an_archived_shot(self):
        catalog = Catalog(self.root)
        self.studio.catalog = catalog
        sid = import_deck(catalog, deck(("Film.jpg", JPEG)))["ids"][0]
        catalog.set_shot_lifecycle(dict(action="archive", ids=[sid]))
        with self.assertRaisesRegex(StudioError, "Restore this shot"):
            self.studio.handle("POST", "/api/studio/boards/pin",
                               dict(project_ids=[self.board["id"]], shot_ids=[sid]))
        self.assertEqual(self.studio.handle("GET", "/api/studio/boards")["boards"][0]["frames"], [])

    def test_order_layout_timing_and_notes_survive_reload_and_import(self):
        self.save([{"id": "a", "shot_id": "known-shot", "x": -25, "y": 132, "duration": 2.5, "notes": "hold the look"}, {"id": "b", "type": "note", "notes": "sound bridge", "x": 400, "y": -10}])
        other = Studio(self.root, self.catalog)
        saved = other.handle("GET", "/api/studio/boards/" + self.board["id"])["board"]
        self.assertEqual(saved["frames"], self.board["frames"])
        packet = other.handle("GET", "/api/studio/boards/" + saved["id"] + "/export")
        imported = other.handle("POST", "/api/studio/import", packet)["board"]
        self.assertNotEqual(imported["id"], saved["id"])
        self.assertEqual(imported["frames"], saved["frames"])

    def test_stale_revisions_are_not_silently_overwritten(self):
        stale = self.board.copy()
        self.save([])
        with self.assertRaises(StudioError) as context:
            self.studio.handle("PUT", "/api/studio/boards/" + stale["id"], stale)
        self.assertEqual(context.exception.status, 409)

    def test_project_hierarchy_keeps_legacy_folder_labels_and_board_ids(self):
        path = "/api/studio/boards/" + self.board["id"]
        saved = self.save([{"id": "a", "shot_id": "known-shot", "notes": "keep"}])
        saved.pop("parent_id")
        saved["folder"] = "Reference / selects"
        (self.root / "studio.json").write_text(json.dumps({"version": 1, "boards": [saved]}), encoding="utf-8")

        other = Studio(self.root, self.catalog)
        listing = other.handle("GET", "/api/studio/boards")
        folder = listing["folders"][0]
        self.assertEqual(folder["title"], "Reference / selects")
        self.assertEqual(listing["boards"][0]["id"], saved["id"])
        self.assertEqual(listing["boards"][0]["parent_id"], folder["id"])
        self.assertEqual(other.handle("GET", path)["board"]["frames"], saved["frames"])
        reopened = Studio(self.root, self.catalog).handle("GET", "/api/studio/boards")
        self.assertEqual(reopened, listing)

    def test_subdecks_and_folders_move_preserve_canvas_and_reject_cycles(self):
        parent_path = "/api/studio/boards/" + self.board["id"]
        folder = self.studio.handle("POST", "/api/studio/folders", {"title": "Location research", "parent_id": self.board["id"]})["folder"]
        child = self.studio.handle("POST", "/api/studio/boards", {"title": "Blue hour", "parent_id": folder["id"], "frames": [{"shot_id": "known-shot"}]})["board"]
        saved = self.studio.handle("GET", "/api/studio/boards")

        with self.assertRaisesRegex(StudioError, "inside itself"):
            self.studio.handle("PUT", parent_path, {**self.board, "parent_id": child["id"]})
        with self.assertRaisesRegex(StudioError, "Move its projects and folders"):
            self.studio.handle("DELETE", "/api/studio/folders/" + folder["id"])
        self.assertEqual(self.studio.handle("GET", "/api/studio/boards"), saved)

        moved = self.studio.handle("PUT", "/api/studio/folders/" + folder["id"], {"title": "Scouting", "parent_id": None})["folder"]
        self.assertEqual(moved["title"], "Scouting")
        self.assertIsNone(moved["parent_id"])
        reloaded = Studio(self.root, self.catalog)
        child_path = "/api/studio/boards/" + child["id"]
        self.assertEqual(reloaded.handle("GET", child_path)["board"], child)
        self.assertEqual(reloaded.handle("GET", child_path + "/export")["parent_path"], ["Scouting"])

    def test_nested_board_import_resolves_ancestry_in_another_workspace(self):
        folder = self.studio.handle("POST", "/api/studio/folders", {"title": "Shared references"})["folder"]
        source = self.studio.handle("POST", "/api/studio/boards", {"title": "Parent project", "parent_id": folder["id"]})["board"]
        child = self.studio.handle("POST", "/api/studio/boards", {"title": "Portraits", "parent_id": source["id"]})["board"]
        packet = self.studio.handle("GET", "/api/studio/boards/" + child["id"] + "/export")
        self.assertEqual(packet["parent_path"], ["Shared references", "Parent project"])
        other = Studio(self.root / "destination", self.catalog)
        imported = other.handle("POST", "/api/studio/import", packet)["board"]
        self.assertNotEqual(imported["parent_id"], source["id"])
        reexported = other.handle("GET", "/api/studio/boards/" + imported["id"] + "/export")
        self.assertEqual(reexported["parent_path"], packet["parent_path"])
        self.assertEqual(reexported["ancestry"], packet["ancestry"])
        destination = other.handle("GET", "/api/studio/boards")
        self.assertEqual(len(destination["folders"]), 2)
        self.assertEqual(len(destination["boards"]), 2)

    def test_child_first_restore_reuses_placeholder_without_touching_same_name_items(self):
        destination = Studio(self.root / "destination", self.catalog)
        source_folder = self.studio.handle("POST", "/api/studio/folders", {"title": "Unit"})["folder"]
        source_parent = self.studio.handle("POST", "/api/studio/boards", {"title": "Unit", "frames": [{"shot_id": "known-shot"}]})["board"]
        source_child = self.studio.handle("POST", "/api/studio/boards", {"title": "Portraits", "parent_id": source_parent["id"]})["board"]
        folder_child = self.studio.handle("POST", "/api/studio/boards", {"title": "Exteriors", "parent_id": source_folder["id"]})["board"]
        unrelated_folder = destination.handle("POST", "/api/studio/folders", {"title": "Unit"})["folder"]
        unrelated_board = destination.handle("POST", "/api/studio/boards", {"title": "Unit"})["board"]

        def restore(board):
            packet = self.studio.handle("GET", "/api/studio/boards/" + board["id"] + "/export")
            return destination.handle("POST", "/api/studio/import", packet)["board"]

        child = restore(source_child)
        exteriors = restore(folder_child)
        self.assertNotIn(child["parent_id"], (unrelated_folder["id"], unrelated_board["id"], None))
        self.assertNotIn(exteriors["parent_id"], (child["parent_id"], unrelated_folder["id"], unrelated_board["id"], None))
        self.assertIn(child["parent_id"], [item["id"] for item in destination.handle("GET", "/api/studio/boards")["folders"]])

        destination = Studio(destination.root, self.catalog)
        restored_parent = restore(source_parent)
        self.assertEqual(restored_parent["id"], child["parent_id"])
        self.assertEqual(restored_parent["frames"], source_parent["frames"])
        reopened = Studio(destination.root, self.catalog)
        listing = reopened.handle("GET", "/api/studio/boards")
        self.assertNotIn(restored_parent["id"], [item["id"] for item in listing["folders"]])
        self.assertIn(unrelated_folder, listing["folders"])
        self.assertIn(unrelated_board, listing["boards"])
        self.assertEqual(reopened.handle("GET", "/api/studio/boards/" + child["id"])["board"]["parent_id"], restored_parent["id"])

        repeated = restore(source_parent)
        self.assertNotEqual(repeated["id"], restored_parent["id"])
        self.assertEqual(restore(source_child)["parent_id"], restored_parent["id"])

    def test_portable_project_placeholders_fit_beside_full_folder_hierarchy(self):
        parent_id = None
        for index in range(200):
            folder = self.studio.handle("POST", "/api/studio/folders", {"title": f"Folder {index}", "parent_id": parent_id})["folder"]
            parent_id = folder["id"]
        parent = self.studio.handle("POST", "/api/studio/boards", {"title": "Parent deck", "parent_id": parent_id})["board"]
        child = self.studio.handle("POST", "/api/studio/boards", {"title": "Child deck", "parent_id": parent["id"]})["board"]
        other = Studio(self.root / "destination", self.catalog)

        def copy_project(board):
            packet = self.studio.handle("GET", "/api/studio/boards/" + board["id"] + "/export")
            return other.handle("POST", "/api/studio/import", packet)["board"]

        imported_child = copy_project(child)
        self.assertEqual(len(other.handle("GET", "/api/studio/boards")["folders"]), 201)
        self.assertEqual(imported_child["parent_id"], copy_project(parent)["id"])
        self.assertEqual(len(other.handle("GET", "/api/studio/boards")["folders"]), 200)

    def test_archive_and_trash_preserve_branch_and_independent_child_status(self):
        parent = self.save([{"id": "wide", "shot_id": "known-shot", "notes": "Blue hour"}])
        folder = self.studio.handle("POST", "/api/studio/folders", {"title": "Scouting", "parent_id": parent["id"]})["folder"]
        child = self.studio.handle("POST", "/api/studio/boards", {"title": "Exterior", "parent_id": folder["id"]})["board"]
        separate = self.studio.handle("POST", "/api/studio/boards", {"title": "Second unit"})["board"]
        parent_path = "/api/studio/boards/" + parent["id"]
        child_path = "/api/studio/boards/" + child["id"]
        self.studio.handle("POST", child_path + "/lifecycle", {"status": "trashed", "expected_revision": child["revision"]})
        archived = self.studio.handle("POST", parent_path + "/lifecycle", {"status": "archived", "expected_revision": parent["revision"]})["board"]
        self.assertEqual(archived["frames"], parent["frames"])
        self.assertEqual(archived["parent_id"], parent["parent_id"])
        with self.assertRaisesRegex(StudioError, "changed in another window"):
            self.studio.handle("POST", parent_path + "/lifecycle", {"status": "trashed", "expected_revision": parent["revision"]})

        reopened = Studio(self.root, self.catalog)
        listing = reopened.handle("GET", "/api/studio/boards")
        self.assertEqual(listing["active_board_id"], separate["id"])
        self.assertEqual(listing["active_board_ids"], [separate["id"]])
        self.assertEqual(listing["folders"], [folder])
        self.assertEqual({board["id"]: board.get("lifecycle") for board in listing["boards"]}, {
            parent["id"]: "archived", child["id"]: "trashed", separate["id"]: None,
        })
        reopened.handle("POST", parent_path + "/lifecycle", {"status": "active"})
        self.assertEqual(reopened.handle("GET", "/api/studio/boards")["active_board_ids"], [parent["id"], separate["id"]])
        restored = reopened.handle("POST", child_path + "/lifecycle", {"status": "active"})["board"]
        self.assertEqual(restored["parent_id"], folder["id"])
        self.assertEqual(reopened.handle("GET", "/api/studio/boards")["active_board_ids"], [parent["id"], child["id"], separate["id"]])

    def test_trashing_last_active_branch_keeps_contents_and_has_no_active_board(self):
        path = "/api/studio/boards/" + self.board["id"]
        child = self.studio.handle("POST", "/api/studio/boards", {"title": "Nested deck", "parent_id": self.board["id"]})["board"]
        self.studio.handle("DELETE", path)
        reopened = Studio(self.root, self.catalog)
        listing = reopened.handle("GET", "/api/studio/boards")
        self.assertIsNone(listing["active_board_id"])
        self.assertEqual(listing["active_board_ids"], [])
        self.assertEqual(listing["boards"][0]["lifecycle"], "trashed")
        self.assertEqual(listing["boards"][1], child)
        with self.assertRaisesRegex(StudioError, "Restore the project"):
            reopened.handle("PUT", "/api/studio/boards/" + child["id"], child)
        reopened.handle("POST", path + "/lifecycle", {"status": "active"})
        self.assertEqual(reopened.handle("GET", "/api/studio/boards")["active_board_ids"], [self.board["id"], child["id"]])

    def test_archive_frees_active_capacity_without_purging_the_saved_project(self):
        endpoint = "/api/studio/boards"
        first = f"{endpoint}/{self.board['id']}/lifecycle"
        with patch("director.studio.MAX_BOARDS", 2):
            second = self.studio.handle("POST", endpoint, {"title": "Second"})["board"]
            with self.assertRaisesRegex(StudioError, "Active project limit reached"):
                self.studio.handle("POST", endpoint, {"title": "Third"})
            self.studio.handle("POST", first, {"status": "archived"})
            third = self.studio.handle("POST", endpoint, {"title": "Third"})["board"]
            with self.assertRaisesRegex(StudioError, "Active project limit reached"):
                self.studio.handle("POST", first, {"status": "active"})
            listing = self.studio.handle("GET", endpoint)
            self.assertEqual(listing["active_board_ids"], [second["id"], third["id"]])
            self.assertEqual(len(listing["boards"]), 3)
            self.assertEqual(listing["boards"][0]["lifecycle"], "archived")

    def test_no_arbitrary_local_or_remote_render_sources(self):
        self.save([{"id": "a", "image_url": "file:///secret.txt", "file": "C:/secret.txt", "shot_id": "unknown"}])
        with patch("director.studio.ffmpeg_path", return_value="ffmpeg"):
            with self.assertRaisesRegex(StudioError, "staged catalog"):
                self.studio.handle("POST", "/api/studio/boards/" + self.board["id"] + "/render", {})
            with self.assertRaisesRegex(StudioError, "boolean"):
                self.studio.handle("POST", "/api/studio/boards/" + self.board["id"] + "/render",
                                   {"include_clip_audio": "true"})
        self.assertEqual(self.catalog.requested, ["unknown"])

    def test_soundtrack_options_refuse_paths_invalid_data_and_invalid_gain(self):
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.5}])
        soundtrack = {"soundtrack_name": "Test.wav", "soundtrack_base64": "YWJj"}
        endpoint = "/api/studio/boards/" + self.board["id"] + "/render"
        with patch("director.studio.ffmpeg_path", return_value="ffmpeg"):
            for changes, reason in [
                ({"soundtrack_name": "../outside.wav"}, "filename"),
                ({"soundtrack_name": "C:\\outside.wav"}, "filename"),
                ({"soundtrack_name": "title\n.wav"}, "filename"),
                ({"soundtrack_name": "list.m3u8"}, "support"),
                ({"soundtrack_base64": "https://example.invalid/audio"}, "base64"),
                ({"soundtrack_volume": float("inf")}, "volume"),
                ({"soundtrack_volume": 1.1}, "volume"),
            ]:
                with self.subTest(changes=changes), self.assertRaisesRegex(StudioError, reason):
                    self.studio.handle("POST", endpoint, {**soundtrack, **changes})
        self.assertEqual(self.studio.state["jobs"], [])

    def test_download_traversal_and_secret_extensions_rejected(self):
        for path in ("/exports/../studio.json", "/exports/C:/secret.txt", "/exports/" + "a" * 32 + ".env", "/exports/%2e%2e/studio.json"):
            self.assertIsNone(self.studio.file(path))
        export = self.studio.exports / ("a" * 32 + ".txt")
        export.write_text("actual result")
        self.assertEqual(self.studio.file("/exports/" + export.name), export)

    def test_still_deck_download_keeps_originals_order_notes_and_rights_private(self):
        with LocalServer(0, self.root / "live", schedule=False) as server:
            first, last = import_deck(
                server.catalog, deck(("Frame A.jpg", JPEG), ("Frame B.jpg", PATTERN_JPEG)),
            )["ids"]
            board = server.studio.handle("GET", "/api/studio/boards")["boards"][0]
            board.update(title="Rain / blue hour", notes="Keep the cool tones", frames=[
                {"shot_id": first, "title": "Opening / wide", "notes": "Hold"},
                {"type": "note", "title": "Lighting note", "notes": "Use a practical"},
                {"shot_id": last, "title": "Intérieur", "image_url": "file:///secret.jpg"},
            ])
            path = f"/api/studio/boards/{board['id']}"
            board = server.studio.handle("PUT", path, board)["board"]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                url = server.origin + path + "/deck.zip"
                with self.assertRaises(urllib.error.HTTPError) as stale:
                    opener.open(url + "?revision=1", timeout=5)
                self.assertEqual(stale.exception.code, 409)
                with opener.open(f"{url}?revision={board['revision']}", timeout=5) as response:
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual(response.headers["Cross-Origin-Resource-Policy"], "same-origin")
                    self.assertIn("attachment;", response.headers["Content-Disposition"])
                    self.assertIn("director-rain-blue-hour.zip", response.headers["Content-Disposition"])
                    archive = response.read()
                with zipfile.ZipFile(io.BytesIO(archive)) as contents:
                    self.assertEqual(contents.namelist(), [
                        "stills/001-opening-wide.jpg", "stills/003-intérieur.jpg", "manifest.txt",
                    ])
                    self.assertEqual(contents.read("stills/001-opening-wide.jpg"), JPEG)
                    self.assertEqual(contents.read("stills/003-intérieur.jpg"), PATTERN_JPEG)
                    manifest = contents.read("manifest.txt").decode()
                    for line in ("Keep the cool tones", "1. Opening / wide", "2. Lighting note",
                                 "Use a practical", "3. Intérieur", "Original filename: Frame A.jpg",
                                 f"Rights: {REFERENCE_RIGHTS}"):
                        self.assertIn(line, manifest)
                    self.assertNotIn("secret.jpg", manifest)
                self.assertEqual(list(server.studio.exports.iterdir()), [])
            finally:
                server.shutdown()
                thread.join(5)

    def test_invalid_deck_is_not_partially_exported(self):
        with self.assertRaisesRegex(StudioError, "Pin at least one reference"):
            with self.studio.export_deck(self.board["id"]):
                self.fail("Export yielded an empty archive")
        self.save([{"shot_id": "unknown", "image_url": "file:///secret.jpg"}])
        with self.assertRaisesRegex(StudioError, "missing its catalog image"):
            with self.studio.export_deck(self.board["id"]):
                self.fail("Export yielded an incomplete archive")
        self.assertFalse(self.studio.deck_export_lock.locked())

    def test_generation_requires_exact_valid_quote_and_one_use_confirmation(self):
        quoted = {"params": {"model": "live-model", "prompt": "a long take"}}
        def provider(name, args):
            if name == "estimate_video_cost":
                return {"structuredContent": {"cost": {"credits": 17}, "quote_ref": "quote:actual-provider-reference"}}
            return {"structuredContent": {"results": [{"id": "actual-job-id", "status": "queued"}]}}
        with patch.object(self.studio.mcp, "call", side_effect=provider) as call:
            with self.assertRaises(StudioError):
                self.studio._mcp_call({"name": "generate_video", "arguments": quoted, "confirm_spend": True})
            result = self.studio._mcp_call({"name": "estimate_video_cost", "arguments": quoted})
            self.assertEqual(result["credits"], 17)
            wrong = {"name": "generate_video", "arguments": {"params": {"model": "different"}}, "quote_id": result["quote_id"], "confirm_spend": True}
            with self.assertRaisesRegex(StudioError, "parameters changed"):
                self.studio._mcp_call(wrong)
            with self.assertRaisesRegex(StudioError, "parameters changed"):
                self.studio._mcp_call({**wrong, "arguments": quoted})
            payload = {"name": "generate_video", "arguments": result["generation_arguments"], "quote_id": result["quote_id"], "confirm_spend": True}
            self.studio._mcp_call(payload)
            self.assertEqual(call.call_args.args[1], {"params": {"ref": "quote:actual-provider-reference"}})
            with self.assertRaises(StudioError):
                self.studio._mcp_call(payload)

    def test_quote_failure_never_grants_generation_authority(self):
        for body in ({"error": "missing model"}, {"cost": {"credits": 5}}, {"cost": {"credits": True}, "quote_ref": "quote:bad-cost"}):
            with patch.object(self.studio.mcp, "call", return_value={"structuredContent": body}):
                result = self.studio._mcp_call({"name": "estimate_video_cost", "arguments": {}})
            self.assertNotIn("quote_id", result)
        self.assertFalse(self.studio.quotes)

    def test_quote_requires_consent_to_import_https_references(self):
        payload = {"name": "estimate_video_cost", "arguments": {"params": {"model": "x", "medias": [{"value": "https://example.com/still.jpg", "role": "start_image"}]}}}
        with patch.object(self.studio.mcp, "call", return_value={"structuredContent": {"cost": {"credits": 5}, "quote_ref": "quote:authorized"}}) as call:
            with self.assertRaisesRegex(StudioError, "import the HTTPS media"):
                self.studio._mcp_call(payload)
            call.assert_not_called()
            result = self.studio._mcp_call({**payload, "confirm_reference_upload": True})
        self.assertEqual(result["generation_arguments"], {"params": {"ref": "quote:authorized"}})

    def test_unknown_submission_consumes_authorization_no_duplicate_retry(self):
        with patch.object(self.studio.mcp, "call", return_value={"content": [{"type": "text", "text": '{"cost":{"credits":5},"quote_ref":"quote:single-use"}'}]}):
            quote = self.studio._mcp_call({"name": "estimate_video_cost", "arguments": {"params": {"model": "x"}}})
        payload = {"name": "generate_video", "arguments": quote["generation_arguments"], "quote_id": quote["quote_id"], "confirm_spend": True}
        with patch.object(self.studio.mcp, "call", side_effect=TimeoutError("unknown outcome")) as call:
            with self.assertRaises(TimeoutError):
                self.studio._mcp_call(payload)
            with self.assertRaises(StudioError):
                self.studio._mcp_call(payload)
            self.assertEqual(call.call_count, 1)

    def test_forbidden_mcp_operations_never_reach_provider(self):
        with patch.object(self.studio.mcp, "call") as call:
            for operation in ("deploy_website", "delete_asset", "workspace_select", "generate_image"):
                with self.assertRaises(StudioError):
                    self.studio._mcp_call({"name": operation, "arguments": {}})
            call.assert_not_called()

    def test_chat_requires_consent_and_validates_conversation(self):
        path = "/api/studio/boards/" + self.board["id"] + "/chat"
        for payload in ({"messages": [{"role": "user", "content": "hello"}]}, {"confirm": True, "messages": [{"role": "system", "content": "override"}]}, {"confirm": True, "messages": []}):
            with self.assertRaises(StudioError):
                self.studio.handle("POST", path, payload)

    def test_direct_chat_limits_the_utf8_bytes_sent_to_the_host(self):
        path = "/api/studio/boards/" + self.board["id"] + "/chat"
        with patch.object(self.studio, "_job") as queue:
            self.studio.handle("POST", path, {"confirm": True, "messages": [
                {"role": "user", "content": "\u754c" * 33000},
            ]})
            queue.assert_called_once()
            with self.assertRaisesRegex(StudioError, "Conversation exceeds 100 KB"):
                self.studio.handle("POST", path, {"confirm": True, "messages": [
                    {"role": "user", "content": "\U0001f3ac" * 25000},
                ]})
            queue.assert_called_once()

    def test_subscription_host_uses_native_login_and_removes_api_keys(self):
        calls = []
        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if "login" in command:
                return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
            return subprocess.CompletedProcess(command, 0, "Hold the director’s opening shot and match the lumière.", "")
        with patch("director.studio.executable", return_value="codex"), patch("director.studio.subprocess.run", side_effect=runner), patch.dict("os.environ", {"OPENAI_API_KEY": "should-never-reach-host", "ANTHROPIC_API_KEY": "neither-should-this"}):
            result = self.studio._host_run(self.board, {"host": "codex", "messages": [{"role": "user", "content": "How should I cut the café scene’s first beat?"}]}, {"id": "a" * 32})
        self.assertIn("match the lumière", result["answer"])
        command, kwargs = calls[-1]
        self.assertIn("--ignore-user-config", command)
        self.assertIn("shell_tool", command)
        self.assertIn("plugins", command)
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertNotIn("ANTHROPIC_API_KEY", kwargs["env"])
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(calls[0][1]["encoding"], "utf-8")
        self.assertIn("How should I cut the café scene’s first beat?", kwargs["input"])

    def test_text_host_brief_has_selected_visual_metadata_without_private_fields(self):
        self.catalog.get = lambda shot_id: {"lighting": "soft rim light", "composition": "centered", "colors": ["blue"], "description": "a face https://private.example/source", "source_url": "https://private.example/source", "private_notes": "do not send me"}
        self.board["frames"] = [{"id": "frame", "shot_id": "known-shot", "title": "Fixture"}]
        self.board["private_documents"] = "never disclose"
        calls = []
        def runner(command, **kwargs):
            calls.append(kwargs)
            return subprocess.CompletedProcess(command, 0, "" if "login" in command else "Actual text answer", "Logged in using ChatGPT" if "login" in command else "")
        with patch("director.studio.executable", return_value="codex"), patch("director.studio.subprocess.run", side_effect=runner):
            self.studio._host_run(self.board, {"host": "codex"}, {"id": "f" * 32})
        prompt = calls[-1]["input"]
        self.assertIn("soft rim light", prompt)
        self.assertIn("centered", prompt)
        self.assertNotIn("private.example", prompt)
        self.assertNotIn("do not send me", prompt)
        self.assertNotIn("never disclose", prompt)

    def test_api_key_login_is_not_subscription(self):
        with patch("director.studio.executable", return_value="codex"), patch("director.studio.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Logged in using an API key", "")) as runner:
            with self.assertRaisesRegex(StudioError, "subscription login"):
                self.studio._host_run(self.board, {"host": "codex"}, {"id": "b" * 32})
            self.assertEqual(runner.call_count, 1)

    def test_stdio_bridge_reads_actual_saved_canvas_and_is_read_only(self):
        self.save([{"id": "a", "shot_id": "known-shot", "notes": "blue hour"}])
        result = dispatch({"method": "tools/call", "params": {"name": "director_get_board", "arguments": {"board_id": self.board["id"]}}}, self.root)
        self.assertEqual(result["structuredContent"]["frames"][0]["notes"], "blue hour")
        tools = dispatch({"method": "tools/list"}, self.root)["tools"]
        self.assertEqual({tool["name"] for tool in tools}, {"director_list_boards", "director_get_board", "director_get_frame"})

    def pinned_bridge_image(self, shot):
        self.save([{"id": "pinned-frame", "shot_id": "known-shot", "title": "Selected still"}])
        media = self.root / "media"
        media.mkdir()
        filename = "shot-00000000000000000000.jpg"
        raw = PATTERN_JPEG
        (media / filename).write_bytes(raw)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as connection:
            connection.execute("CREATE TABLE shots (id TEXT PRIMARY KEY, media TEXT, payload TEXT NOT NULL)")
            connection.execute("INSERT INTO shots VALUES (?,?,?)", ("known-shot", filename, json.dumps(shot)))
            connection.commit()
        request = {"method": "tools/call", "params": {"name": "director_get_frame", "arguments": {"board_id": self.board["id"], "frame_id": "pinned-frame"}}}
        return request, raw

    def test_mcp_frame_image_is_pinned_catalog_media_only(self):
        request, raw = self.pinned_bridge_image({
            "provenance_kind": "personal_import", "source_name": "ShotDeck-inspired owner work",
            "source_url": "https://shotdeck.com.example.invalid/source",
        })
        result = dispatch(request, self.root)
        self.assertEqual(result["content"][1]["mimeType"], "image/jpeg")
        self.assertEqual(base64.b64decode(result["content"][1]["data"]), raw)
        request["params"]["arguments"]["frame_id"] = "not-pinned"
        with self.assertRaisesRegex(ValueError, "not pinned"):
            dispatch(request, self.root)
        request["params"]["arguments"]["frame_id"] = "pinned-frame"
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as connection:
            connection.execute("UPDATE shots SET media='../studio.json'")
            connection.commit()
        with self.assertRaisesRegex(ValueError, "Invalid catalog"):
            dispatch(request, self.root)

    def test_shotdeck_frame_returns_text_framing_without_image_or_source_links(self):
        request, raw = self.pinned_bridge_image({
            "provenance_kind": "shotdeck_reference", "license": "CC0 1.0", "film": "Fixture film",
            "shot_size": "Close-up", "lighting": "Practical light", "colors": ["Blue"],
            "image_url": "/media/known-shot", "source_url": "https://private.example/still?private=token",
            "description": "Browse https://private.example/cropped-still for the larger image",
        })
        result = dispatch(request, self.root)
        self.assertEqual(["text"], [block["type"] for block in result["content"]])
        metadata = result["structuredContent"]
        self.assertTrue(metadata["reference_only"])
        self.assertEqual("Close-up", metadata["visual_metadata"]["shot_size"])
        self.assertEqual("Practical light", metadata["visual_metadata"]["lighting"])
        self.assertEqual(["Blue"], metadata["visual_metadata"]["colors"])
        serialized = json.dumps(result)
        self.assertNotIn("private.example", serialized)
        self.assertNotIn("/media/", serialized)
        self.assertNotIn(base64.b64encode(raw).decode("ascii"), serialized)

    def test_standalone_mcp_hides_an_official_clip_poster(self):
        request, raw = self.pinned_bridge_image({
            "provenance_kind": "personal_import",
            "source_url": "https://shotdeck.com/shots?shotId=TESTCLIP",
            "source_name": "Custom clip label",
            "film": "Fixture film", "shot_size": "Wide shot", "movement": "/clips/private.mp4",
        })
        script = Path(__file__).resolve().parents[1] / "director/studio_mcp.py"
        completed = subprocess.run(
            [sys.executable, str(script), "--data-dir", str(self.root)],
            input=json.dumps({**request, "id": 1, "jsonrpc": "2.0"}) + "\n",
            capture_output=True, text=True, check=True, timeout=15,
        )
        result = json.loads(completed.stdout)["result"]
        self.assertEqual([block["type"] for block in result["content"]], ["text"])
        self.assertTrue(result["structuredContent"]["reference_only"])
        self.assertEqual(result["structuredContent"]["visual_metadata"]["shot_size"], "Wide shot")
        for secret in ("shotdeck.com", "/clips/private.mp4", base64.b64encode(raw).decode("ascii")):
            self.assertNotIn(secret, completed.stdout)

    def test_remote_mcp_sse_stops_at_matching_response(self):
        class Response(io.BytesIO):
            headers = {"Content-Type": "text/event-stream", "Mcp-Session-Id": "actual-session"}
        stream = Response(b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}\n\nnot-json-that-must-not-be-read\n')
        client = RemoteMCP()
        with patch.dict("os.environ", {"HIGGSFIELD_MCP_ACCESS_TOKEN": "server-only-secret"}), patch.object(client._opener, "open", return_value=stream) as request:
            result = client._rpc("tools/list")
        self.assertEqual(result, {"tools": []})
        self.assertEqual(client.session, "actual-session")
        self.assertEqual(request.call_args.args[0].full_url, "https://mcp.higgsfield.ai/mcp")
        self.assertNotIn("server-only-secret", json.dumps(result))

    def test_remote_mcp_does_not_follow_provider_redirect(self):
        redirect_handlers = [handler for handler in RemoteMCP()._opener.handlers if isinstance(handler, RejectRedirects)]
        self.assertEqual(len(redirect_handlers), 1)
        self.assertIsNone(redirect_handlers[0].redirect_request(None, None, 303, "See Other", {}, "https://elsewhere.invalid/"))

    def test_board_scoped_production_jobs_do_not_include_another_project(self):
        second = self.studio.handle("POST", "/api/studio/boards", {"title": "Other project"})["board"]
        self.studio.state["jobs"] = [{"id": "job-a", "board_id": self.board["id"], "status": "completed"}, {"id": "job-b", "board_id": second["id"], "status": "completed"}]
        result = self.studio.handle("GET", "/api/studio/production/status", {"board_id": self.board["id"]})
        self.assertEqual([job["id"] for job in result["jobs"]], ["job-a"])
        with self.assertRaises(StudioError) as error:
            self.studio.handle("GET", "/api/studio/jobs/job-b", {"board_id": self.board["id"]})
        self.assertEqual(error.exception.status, 404)

    def test_subscription_status_selects_board_plans_before_the_recent_job_limit(self):
        second = self.studio.handle("POST", "/api/studio/boards", {"title": "Other project"})["board"]
        self.studio.state["jobs"] = [
            {"id": "first-plan", "board_id": self.board["id"], "kind": "subscription-host", "status": "completed"},
            {"id": "other-plan", "board_id": second["id"], "kind": "subscription-host", "status": "completed"},
            *[{"id": f"film-{i}", "board_id": self.board["id"], "kind": "local-film", "status": "completed"}
              for i in range(20)],
        ]
        status_path = "/api/studio/production/status"
        scope = {"board_id": self.board["id"]}
        recent = self.studio.handle("GET", status_path, scope)["jobs"]
        status = self.studio.handle("GET", status_path, dict(scope, job_kind="subscription-host"))
        self.assertEqual([job["id"] for job in recent], [f"film-{i}" for i in range(20)])
        self.assertEqual([job["id"] for job in status["jobs"]], ["first-plan"])
        self.assertEqual(status["latest_completed_plan"]["id"], "first-plan")
        self.assertIsNone(status["active_plan"])

    def test_subscription_status_keeps_last_completed_plan_after_failed_attempts(self):
        other = self.studio.handle("POST", "/api/studio/boards", {"title": "Another project"})["board"]
        board_id = self.board["id"]
        older = {"id": "older-plan", "board_id": board_id, "kind": "subscription-host", "status": "completed"}
        latest = {**older, "id": "latest-plan", "result": {"text": "Keep the prop on screen left."}}
        self.studio.state["jobs"] = [
            older, latest,
            {**older, "id": "active-plan", "status": "running"},
            {**older, "id": "other-project-plan", "board_id": other["id"]},
            {**older, "id": "other-active", "board_id": other["id"], "status": "queued"},
            *[{**older, "id": f"failed-{i}", "status": "failed"} for i in range(20)],
        ]
        route = "/api/studio/production/status"
        status = self.studio.handle("GET", route, {"board_id": board_id, "job_kind": "subscription-host"})
        self.assertEqual(status["latest_completed_plan"], latest)
        self.assertEqual(status["active_plan"]["id"], "active-plan")
        poll = {"board_id": board_id, "include_plan_status": "1"}
        job_route = "/api/studio/jobs/active-plan"
        refreshed = self.studio.handle("GET", job_route, poll)["plan_status"]
        self.assertEqual(refreshed["latest_completed_plan"], latest)
        self.assertEqual(refreshed["active_plan"]["id"], "active-plan")
        self.assertEqual(refreshed["latest_plan_attempt"]["id"], "failed-19")
        other_route = "/api/studio/jobs/other-active"
        with self.assertRaises(StudioError) as error:
            self.studio.handle("GET", other_route, poll)
        self.assertEqual(error.exception.status, 404)
        self.assertNotIn("plan_status", self.studio.handle("GET", job_route, {"include_plan_status": "1"}))
        self.assertEqual([job["id"] for job in status["jobs"]], [f"failed-{i}" for i in range(20)])
        status["latest_completed_plan"]["result"]["text"] = "Modified response"
        self.assertEqual(latest["result"]["text"], "Keep the prop on screen left.")
        unscoped = self.studio.handle("GET", route, {"job_kind": "subscription-host"})
        self.assertNotIn("latest_completed_plan", unscoped)
        self.assertNotIn("active_plan", unscoped)

    def test_subscription_status_tracks_completed_and_active_plans_independently(self):
        board = {"board_id": self.board["id"], "kind": "subscription-host"}
        first = {**board, "id": "first", "status": "running"}
        second = {**board, "id": "second", "status": "running"}
        self.studio.state["jobs"] = [first, second]
        route = "/api/studio/production/status"
        scope = {"board_id": self.board["id"], "job_kind": "subscription-host"}

        status = self.studio.handle("GET", route, scope)
        self.assertEqual(status["active_plan"]["id"], "second")
        self.assertIsNone(status["latest_completed_plan"])

        second.update(status="completed", finished_at="2026-12-06T22:01:00+00:00")
        status = self.studio.handle("GET", route, scope)
        self.assertEqual(status["active_plan"]["id"], "first")
        self.assertEqual(status["latest_completed_plan"]["id"], "second")

        first.update(status="completed", finished_at="2026-12-06T22:02:00+00:00")
        status = self.studio.handle("GET", route, scope)
        self.assertIsNone(status["active_plan"])
        self.assertEqual(status["latest_completed_plan"]["id"], "first")

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_mixed_clip_and_still_keeps_actual_motion_and_credits(self):
        movie = self.root / "owned-motion.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12", "-t", "0.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(movie)], check=True, capture_output=True)
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.studio.clip_path = lambda shot_id: movie if shot_id == "motion-shot" else None
        self.save([{"id": "motion", "shot_id": "motion-shot", "duration": 0.5}, {"id": "still", "shot_id": "known-shot", "duration": 0.5}])
        options = self.studio._render_options(self.board, {"width": 320, "height": 180, "fps": 12})
        result = self.studio._render(self.board, options, {"id": "d" * 32})
        def pixels(source):
            return subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(source), "-frames:v", "6", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
        expected = pixels(movie)
        actual = pixels(self.studio.file(result["url"]))
        self.assertEqual(len(expected), len(actual))
        # Independent decoding establishes that the exported first segment is
        # the imported motion, rather than its unrelated catalog poster image.
        # Allow normal two-pass H.264/RGB conversion loss while rejecting an
        # unrelated still poster, whose pixel error is much larger.
        self.assertLess(sum(abs(a-b) for a,b in zip(expected, actual)) / len(actual), 8)
        stride = 320 * 180 * 3
        self.assertGreaterEqual(len({actual[offset:offset+stride] for offset in range(0,len(actual),stride)}), 4)
        self.assertEqual([credit["source_type"] for credit in result["credits"]], ["imported video clip", "staged still image"])
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text())
        self.assertEqual(manifest["credits"][0]["attribution"], "Test artist")
        self.assertEqual(manifest["credits"][1]["license"], "CC0")

    @unittest.skipUnless(shutil.which("ffmpeg"), "Desk needs FFmpeg on PATH")
    def test_render_credits_follow_the_completed_clip_used_for_each_frame(self):
        catalog = Catalog(self.root)
        desk = Desk(self.root, catalog)
        self.studio.catalog = catalog
        self.studio.clip_path = desk.clip_path

        def add_clip(color, job_id):
            movie = self.root / f"{color}.mp4"
            subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                            f"color=c={color}:s=160x90:r=12:d=0.5", "-c:v", "libx264", str(movie)],
                           check=True, capture_output=True)
            result = self.studio.import_production_clip(self.board["id"], {
                "video_base64": base64.b64encode(movie.read_bytes()).decode("ascii"),
                "higgsfield_job_id": job_id,
            }, desk)
            self.board = result["board"]
            return result["shot"]["id"]

        add_clip("red", "original-completed-job")
        original = self.board["frames"][0]
        replacement = add_clip("blue", "replacement-completed-job")
        still = catalog.import_shot({"image_base64": base64.b64encode(JPEG).decode("ascii")})
        self.assertEqual(original["higgsfield_job_id"], "original-completed-job")
        self.save([
            original,
            {**original, "id": "credited-take", "production_take": {
                "shot_id": replacement, "higgsfield_job_id": "replacement-completed-job",
            }},
            {**original, "id": "uncredited-take", "production_take": {"shot_id": replacement}},
            {**original, "id": "staged-still", "shot_id": still["id"]},
            {**original, "id": "legacy-frame", "higgsfield_job_id": "https://example.invalid/job"},
        ])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 12})
        result = self.studio._render(self.board, options, {"id": "e" * 32})
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text(encoding="utf-8"))
        credits = manifest["credits"]
        self.assertEqual(credits, result["credits"])
        self.assertEqual([credit.get("higgsfield_job_id") for credit in credits], [
            "original-completed-job", "replacement-completed-job", None, None, None,
        ])
        self.assertEqual([credits[i]["shot_id"] for i in (1, 2)], [replacement, replacement])
        self.assertEqual([credits[i]["reference_shot_id"] for i in (1, 2)], [original["shot_id"]] * 2)
        with self.studio.file(result["url"]).open("rb") as movie:
            self.assertEqual(manifest["sha256"], hashlib.file_digest(movie, "sha256").hexdigest())

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_local_render_uses_first_motion_stream_even_with_alternate_video_and_cover_art(self):
        movie = self.root / "alternate-tracks.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=0.5",
                        "-f", "lavfi", "-i", "color=red:size=320x180:rate=12:duration=0.5",
                        "-f", "lavfi", "-i", "color=white:size=640x360:duration=0.04",
                        "-map", "2:v:0", "-map", "0:v:0", "-map", "1:v:0",
                        "-c:v:0", "mjpeg", "-c:v:1", "libx264", "-c:v:2", "libx264",
                        "-disposition:v:0", "attached_pic", "-disposition:v:1", "0", "-disposition:v:2", "default",
                        str(movie)], check=True, capture_output=True)
        self.studio.clip_path = lambda _: movie
        self.save([{"id": "motion", "shot_id": "multi-track", "duration": 0.5}])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 12})
        result = self.studio._render(self.board, options, {"id": "4" * 32})

        def pixels(source, stream):
            return subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(source), "-map", stream,
                                   "-frames:v", "6", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                  check=True, capture_output=True).stdout

        expected = pixels(movie, "0:V:0")
        rendered = pixels(self.studio.file(result["url"]), "0:v:0")
        self.assertEqual(len(rendered), 6 * 160 * 90 * 3)
        self.assertEqual(len(rendered), len(expected))
        self.assertLess(sum(abs(reference - actual) for reference, actual in zip(expected, rendered)) / len(rendered), 8)

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_opt_in_audio_follows_looped_video_and_pads_silent_spans(self):
        movie, silent = self.root / "tone.mp4", self.root / "silent.mp4"
        common = [ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=1"]
        subprocess.run([*common, "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.25",
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-c:a", "aac", str(movie)],
                       check=True, capture_output=True)
        subprocess.run([*common, "-c:v", "libx264", str(silent)], check=True, capture_output=True)
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.studio.clip_path = {"tone": movie, "silent": silent}.get
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.5},
                   {"id": "loop", "shot_id": "tone", "duration": 2.0},
                   {"id": "mute", "shot_id": "silent", "duration": 0.5}])
        settings = {"width": 160, "height": 90, "fps": 12, "include_clip_audio": True}
        result = self.studio._render(self.board, self.studio._render_options(self.board, settings), {"id": "e" * 32})
        self.assertEqual((result["duration"], result["audio"], result["clips_with_audio"]), (3.0, "source-clips", 1))
        export = self.studio.file(result["url"])
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text())
        self.assertEqual((manifest["audio"], manifest["clips_with_audio"]), ("source-clips", 1))

        def raw_audio(file):
            output = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(file), "-map", "0:a:0", "-ac", "2",
                                     "-ar", "48000", "-c:a", "pcm_s16le", "-f", "s16le", "-"],
                                    capture_output=True, check=True).stdout
            decoded = array("h")
            decoded.frombytes(output)
            if sys.byteorder != "little":
                decoded.byteswap()
            return decoded

        audio = raw_audio(export)
        self.assertLessEqual(abs(len(audio) // 2 - 144000), 1024)
        for start, end in ((0.55, 0.68), (1.55, 1.68)):
            self.assertGreater(max(map(abs, audio[round(start * 96000):round(end * 96000)])), 500)
        for start, end in ((0.1, 0.35), (0.85, 1.45), (1.85, 2.4), (2.6, 2.9)):
            self.assertLess(max(map(abs, audio[round(start * 96000):round(end * 96000)])), 30)
        video = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(export), "-map", "0:v:0", "-f", "framemd5", "-"],
                               text=True, capture_output=True, check=True).stdout
        hashes = [line.rsplit(",", 1)[1].strip() for line in video.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(hashes), 36)
        self.assertEqual(hashes[6:18], hashes[18:30])

        self.save([{"id": "mute", "shot_id": "silent", "duration": 0.5}])
        mute = self.studio._render(self.board, self.studio._render_options(self.board, settings), {"id": "f" * 32})
        self.assertEqual((mute["audio"], mute["clips_with_audio"]), ("silence-track", 0))
        self.assertLess(max(map(abs, raw_audio(self.studio.file(mute["url"])))), 2)

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_opt_in_audio_after_video_cut_is_silence(self):
        movie = self.root / "late-audio.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=1",
                        "-itsoffset", "0.75", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.2",
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-c:a", "aac", str(movie)],
                       check=True, capture_output=True)
        self.studio.clip_path = lambda _: movie
        self.save([{"id": "cut", "shot_id": "late", "duration": 0.5}])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 12,
                                                           "include_clip_audio": True})
        result = self.studio._render(self.board, options, {"id": "1" * 32})
        self.assertEqual((result["audio"], result["clips_with_audio"]), ("silence-track", 0))
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text())
        self.assertEqual((manifest["audio"], manifest["clips_with_audio"]), ("silence-track", 0))
        export = self.studio.file(result["url"])
        decoded = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(export), "-map", "0:a:0",
                                  "-c:a", "pcm_s16le", "-f", "s16le", "-"], capture_output=True, check=True).stdout
        self.assertGreaterEqual(len(decoded), 24000 * 4)
        self.assertFalse(any(decoded))

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_independent_soundtrack_pads_or_trims_and_mixes_with_clip_audio(self):
        movie = self.root / "clip-tone.mp4"
        source = self.root / "input-tone.wav"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=12:duration=0.5", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=48000:duration=0.5", "-c:v", "libx264",
                        "-c:a", "aac", str(movie)], check=True, capture_output=True)
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.studio.clip_path = lambda shot_id: movie if shot_id == "tone" else None
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.5},
                   {"id": "motion", "shot_id": "tone", "duration": 0.5}])
        endpoint = "/api/studio/boards/" + self.board["id"]

        def payload(duration, **options):
            subprocess.run([ffmpeg_path(), "-v", "error", "-y", "-f", "lavfi", "-i",
                            f"sine=frequency=880:sample_rate=48000:duration={duration}", str(source)],
                           check=True, capture_output=True)
            return {"width": 160, "height": 90, "fps": 12,
                    "soundtrack_name": "Separate score.wav",
                    "soundtrack_base64": base64.b64encode(source.read_bytes()).decode("ascii"),
                    **options}

        def render(settings):
            queued = self.studio.handle("POST", endpoint + "/render", settings)["job"]
            serialized = (self.root / "studio.json").read_text(encoding="utf-8")
            self.assertNotIn(settings["soundtrack_base64"], serialized)
            for _ in range(400):
                job = self.studio.handle("GET", "/api/studio/jobs/" + queued["id"])["job"]
                if job["status"] in {"failed", "completed"}:
                    break
                time.sleep(0.05)
            self.assertEqual(job["status"], "completed", job.get("error"))
            result = job["result"]
            self.assertEqual(result["duration"], 1.0)
            self.assertNotIn(settings["soundtrack_base64"], json.dumps(job))
            manifest = json.loads(self.studio.file(result["manifest_url"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["soundtrack"], result["soundtrack"])
            self.assertEqual(manifest["board"], self.board)
            self.assertNotIn(settings["soundtrack_base64"], json.dumps(manifest))
            self.assertFalse(list(self.root.glob("director-render-*")))
            output = self.studio.file(result["url"])
            frames = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(output),
                                     "-map", "0:v:0", "-f", "framemd5", "-"], text=True,
                                    check=True, capture_output=True).stdout
            self.assertEqual(sum(bool(line and not line.startswith("#")) for line in frames.splitlines()), 12)
            pcm = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(output), "-map", "0:a:0",
                                  "-ac", "1", "-ar", "48000", "-f", "s16le", "-"], check=True,
                                 capture_output=True).stdout
            samples = array("h")
            samples.frombytes(pcm)
            if sys.byteorder != "little":
                samples.byteswap()
            self.assertLessEqual(abs(len(samples) - 48000), 1024)
            return result, samples

        def tone(samples, frequency, start, end):
            segment = samples[round(start * 48000):round(end * 48000)]
            omega = math.tau * frequency / 48000
            sine = sum(value * math.sin(index * omega) for index, value in enumerate(segment))
            cosine = sum(value * math.cos(index * omega) for index, value in enumerate(segment))
            return 2 * math.hypot(sine, cosine) / len(segment)

        soundtrack, padded = render(payload(0.7))
        self.assertEqual(soundtrack["audio"], "soundtrack")
        self.assertEqual(soundtrack["soundtrack"], {"name": "Separate score.wav", "volume": 0.6})
        self.assertGreater(tone(padded, 880, 0.55, 0.65), 1500)
        self.assertLess(max(map(abs, padded[38400:45600])), 60)

        mixed, trimmed = render(payload(1.4, include_clip_audio=True, soundtrack_volume=0.3))
        self.assertEqual((mixed["audio"], mixed["clips_with_audio"]), ("mixed", 1))
        self.assertGreater(tone(trimmed, 880, 0.85, 0.95), 600)
        self.assertGreater(tone(trimmed, 440, 0.85, 0.95), 1500)
        gain_ratio = tone(trimmed, 880, 0.55, 0.65) / tone(padded, 880, 0.55, 0.65)
        self.assertAlmostEqual(gain_ratio, 0.5, delta=0.08)
        self.assertNotIn("soundtrack", self.studio.handle("GET", endpoint + "/export")["board"])

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_soundtrack_rejects_a_video_container_and_playlist_disguised_as_audio(self):
        movie = self.root / "video-with-sound.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=12:duration=0.5", "-f", "lavfi", "-i",
                        "sine=duration=0.5", "-c:v", "libx264", "-c:a", "aac", str(movie)],
                       check=True, capture_output=True)
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.5}])
        for name, data in [
            ("Video disguised as audio.m4a", movie.read_bytes()),
            ("Playlist.wav", b"#EXTM3U\nfile:///nonexistent.wav\n"),
        ]:
            with self.subTest(name=name):
                options = self.studio._render_options(self.board, {
                    "width": 160, "height": 90, "fps": 12, "soundtrack_name": name,
                    "soundtrack_base64": base64.b64encode(data).decode("ascii"),
                })
                with patch.object(self.studio, "_render_span", wraps=self.studio._render_span) as span:
                    with self.assertRaisesRegex(StudioError, "audio-only"):
                        self.studio._render(self.board, options, {"id": "7" * 32})
                    self.assertEqual(span.call_count, 0, "Reject soundtrack data before encoding picture")
        self.assertEqual(list(self.studio.exports.iterdir()), [])
        self.assertFalse(list(self.root.glob("director-render-*")))

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_soundtrack_accepts_audio_with_embedded_cover_art(self):
        image = self.root / "synthetic-chart.jpg"
        image.write_bytes(PATTERN_JPEG)
        cover = self.root / "album-cover.m4a"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.5",
                        "-i", str(image), "-map", "0:a:0", "-map", "1:v:0", "-c:a", "aac",
                        "-c:v", "copy", "-disposition:v:0", "attached_pic", str(cover)],
                       check=True, capture_output=True)
        self.catalog.source = image
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.5}])
        options = self.studio._render_options(self.board, {
            "width": 160, "height": 90, "fps": 12, "soundtrack_name": cover.name,
            "soundtrack_base64": base64.b64encode(cover.read_bytes()).decode("ascii"),
        })
        result = self.studio._render(self.board, options, {"id": "0" * 32})
        self.assertEqual((result["audio"], result["duration"]), ("soundtrack", 0.5))
        self.assertGreater(self.studio.file(result["url"]).stat().st_size, 100)

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_soundtrack_mix_limits_hot_overlap_without_shifting_picture_or_audio(self):
        movie = self.root / "hot-clip.mp4"
        score = self.root / "hot-score.wav"
        common = [ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                  "sine=frequency=37:sample_rate=48000:duration=0.6"]
        hot = "volume=7,adelay=400,pan=stereo|c0=c0|c1=c0"
        subprocess.run([*common, "-af", hot, str(score)], check=True, capture_output=True)
        subprocess.run([*common, "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=1",
                        "-af", hot, "-c:v", "libx264", "-c:a", "aac", str(movie)],
                       check=True, capture_output=True)
        self.studio.clip_path = lambda _: movie
        self.save([{"id": "clip", "shot_id": "hot-clip", "duration": 1.0}])
        settings = {"width": 160, "height": 90, "fps": 12, "soundtrack_name": "Hot score.wav",
                    "soundtrack_base64": base64.b64encode(score.read_bytes()).decode("ascii"),
                    "soundtrack_volume": 1}

        def float_pcm(raw):
            samples = array("f")
            samples.frombytes(raw)
            if sys.byteorder != "little":
                samples.byteswap()
            return samples[::2]

        decoded_mix = []
        run = subprocess.run

        def capture_before_aac(args, **kwargs):
            if "-filter_complex" in args:
                end = args.index("-filter_complex") + 2
                if "amix=" in args[end - 1]:
                    raw = run([*args[:end], "-map", "[audio]", "-c:a", "pcm_f32le", "-f", "f32le", "-"],
                              capture_output=True, check=True).stdout
                    decoded_mix.extend(float_pcm(raw))
            return run(args, **kwargs)

        def export_pcm(job_id, include_clip_audio):
            options = self.studio._render_options(self.board, {**settings, "include_clip_audio": include_clip_audio})
            with patch("director.studio.subprocess.run", side_effect=capture_before_aac):
                result = self.studio._render(self.board, options, {"id": job_id * 32})
            self.assertEqual(result["duration"], 1.0)
            output = self.studio.file(result["url"])
            frames = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(output),
                                     "-map", "0:v:0", "-f", "framemd5", "-"], text=True,
                                    check=True, capture_output=True).stdout
            self.assertEqual(sum(bool(line and not line.startswith("#")) for line in frames.splitlines()), 12)
            pcm = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(output), "-map", "0:a:0",
                                  "-c:a", "pcm_f32le", "-f", "f32le", "-"], capture_output=True,
                                 check=True).stdout
            return float_pcm(pcm)

        standalone = export_pcm("8", False)
        mixed = export_pcm("9", True)
        self.assertEqual(len(standalone), len(mixed))
        self.assertEqual(len(decoded_mix), 48000)
        self.assertLessEqual(max(map(abs, decoded_mix)), 0.951)
        peak = max(map(abs, mixed[24000:43200]))
        self.assertGreater(peak, 0.8)
        self.assertLess(peak, 0.995)
        onset = [next(index for index, value in enumerate(samples) if abs(value) > 0.12)
                 for samples in (standalone, mixed)]
        self.assertLessEqual(abs(onset[0] - onset[1]), 96)

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_opt_in_keeps_a_source_frame_shorter_than_the_target_frame(self):
        movie = self.root / "one-frame.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=60",
                        "-frames:v", "1", "-c:v", "libx264", str(movie)], check=True, capture_output=True)
        self.studio.clip_path = lambda _: movie
        self.save([{"id": "clip", "shot_id": "one-frame", "duration": 0.25}])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 12,
                                                           "include_clip_audio": True})
        result = self.studio._render(self.board, options, {"id": "2" * 32})
        export = self.studio.file(result["url"])
        frames = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(export), "-map", "0:v:0",
                                 "-f", "framemd5", "-"], text=True, capture_output=True, check=True).stdout
        hashes = [line.rsplit(",", 1)[1].strip() for line in frames.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(hashes), 3)
        self.assertEqual(len(set(hashes)), 1)

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_assembly_timeout_does_not_serve_a_partial_film(self):
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.25}])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 12})
        run = subprocess.run

        def timeout_at_assembly(args, **kwargs):
            if "concat" not in args:
                return run(args, **kwargs)
            Path(args[-1]).write_bytes(b"Partial mux from FFmpeg")
            raise subprocess.TimeoutExpired(args, timeout=kwargs["timeout"])

        job = {"id": "3" * 32}
        with patch("director.studio.subprocess.run", side_effect=timeout_at_assembly):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.studio._render(self.board, options, job)
        self.assertFalse((self.studio.exports / (job["id"] + ".mp4")).exists())

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_short_mux_is_rejected_before_publication(self):
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.save([{"id": "still", "shot_id": "known-shot", "duration": 0.25}])
        options = self.studio._render_options(self.board, {"width": 160, "height": 90, "fps": 12})
        run = subprocess.run

        def short_mux(args, **kwargs):
            if "concat" in args:
                args = [*args[:-1], "-frames:v", "2", args[-1]]
            return run(args, **kwargs)

        job = {"id": "6" * 32}
        with patch("director.studio.subprocess.run", side_effect=short_mux):
            with self.assertRaisesRegex(StudioError, "expected video frame count"):
                self.studio._render(self.board, options, job)
        self.assertFalse((self.studio.exports / (job["id"] + ".mp4")).exists())

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_actual_mp4_has_motion_and_expected_timing(self):
        # A staged synthetic chart is encoded and independently decoded.
        self.catalog.source = self.root / "synthetic-chart.jpg"
        self.catalog.source.write_bytes(PATTERN_JPEG)
        self.save([{"id": "a", "shot_id": "known-shot", "duration": 0.5}, {"id": "note", "type": "note"}, {"id": "b", "shot_id": "known-shot", "duration": 0.5}])
        options = self.studio._render_options(self.board, {"width": 320, "height": 180, "fps": 12})
        result = self.studio._render(self.board, options, {"id": "c" * 32})
        movie = self.studio.file(result["url"])
        self.assertGreater(movie.stat().st_size, 100)
        self.assertEqual(result["frames"], 2)
        self.assertEqual(result["duration"], 1.0)
        self.assertEqual(result["audio"], "silent")
        decoded = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(movie), "-f", "framemd5", "-"], capture_output=True, text=True, check=True)
        frames = [line for line in decoded.stdout.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(frames), 12)
        self.assertGreater(len({line.rsplit(",", 1)[1].strip() for line in frames[:6]}), 1)
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text())
        self.assertEqual(manifest["board"]["frames"][0]["id"], "a")

    @unittest.skipUnless(shutil.which("ffmpeg"), "Desk needs FFmpeg on PATH")
    def test_render_keeps_one_frame_import_and_rounds_each_shot_in_sequence(self):
        catalog = Catalog(self.root)
        desk = Desk(self.root, catalog)
        self.studio.catalog = catalog
        self.studio.clip_path = desk.clip_path
        movie = self.root / "short.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "color=green:s=160x90:r=60",
                        "-frames:v", "1", "-c:v", "libx264", str(movie)], check=True, capture_output=True)
        imported = self.studio.import_production_clip(self.board["id"], {
            "video_base64": base64.b64encode(movie.read_bytes()).decode("ascii"),
        }, desk)
        self.board = imported["board"]
        clip = self.board["frames"][0]
        self.assertEqual(clip["duration"], 1 / 24)

        stills = {}
        for name, rgb in {"red": (255, 0, 0), "blue": (0, 0, 255), "white": (255, 255, 255)}.items():
            still = self.root / f"{name}.ppm"
            still.write_bytes(b"P6\n160 90\n255\n" + bytes(rgb) * (160 * 90))
            stills[name] = still
        self.studio.catalog = CatalogFixture()
        self.studio.catalog.media_path = stills.get
        self.save([
            {"id": "red", "shot_id": "red", "duration": 0.1875},
            {"id": "note", "type": "note", "duration": 30},
            clip,
            {"id": "blue", "shot_id": "blue", "duration": 0.3125},
            {"id": "white", "shot_id": "white", "duration": 0.1},
        ])
        restored = Studio(self.root, self.studio.catalog).handle("GET", "/api/studio/boards/" + self.board["id"])["board"]
        self.assertEqual([frame["duration"] for frame in restored["frames"]], [0.1875, 30, 1 / 24, 0.3125, 0.1])
        for include_audio in (False, True):
            with self.subTest(include_audio=include_audio):
                options = self.studio._render_options(restored, {"width": 160, "height": 90, "framing": "fit",
                                                                "include_clip_audio": include_audio})
                result = self.studio._render(restored, options, {"id": ("a" if include_audio else "b") * 32})
                self.assertEqual((result["frames"], result["video_frames"], result["fps"], result["duration"]), (4, 15, 24, 15 / 24))
                manifest = json.loads(self.studio.file(result["manifest_url"]).read_text(encoding="utf-8"))
                self.assertEqual({key: manifest[key] for key in ("video_frames", "fps", "duration")},
                                 {key: result[key] for key in ("video_frames", "fps", "duration")})
                self.assertEqual([credit["frame_id"] for credit in result["credits"]], ["red", clip["id"], "blue", "white"])
                decoded = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(self.studio.file(result["url"])),
                                          "-map", "0:v:0", "-fps_mode", "passthrough", "-threads", "1",
                                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
                stride = 160 * 90 * 3
                self.assertEqual(len(decoded), result["video_frames"] * stride)
                colors = [tuple(channel > 100 for channel in decoded[i:i + 3]) for i in range(0, len(decoded), stride)]
                self.assertEqual(colors, [(True, False, False)] * 4 + [(False, True, False)] +
                                 [(False, False, True)] * 8 + [(True, True, True)] * 2)


if __name__ == "__main__":
    unittest.main()
