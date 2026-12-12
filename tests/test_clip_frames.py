"""Exercise local frame capture through the workspace API and existing privacy gates."""

import base64
import json
import shutil
import struct
import subprocess
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from director import clip_frame
from director.catalog import Catalog
from director.desk import Desk
from director.live_review import LiveReview
from director.reference_privacy import is_private_shotdeck_reference
from director.sharing import Sharing, SharingError
from director.studio import Studio
from director.studio_mcp import dispatch as mcp_dispatch
from media_fixtures import JPEG
from test_export_inbox_flow import LOOPBACK, fetch, request_json, running_workspace


DETAILS = {"title": "Opening clip", "film": "Fixture Film", "year": "2001", "media_type": "Movie",
           "director": "Test Director", "cinematographer": "Test DP", "attribution": "Fixture author",
           "license": "CC BY 4.0", "shot_size": "Medium shot", "lens": "75 mm", "camera": "Camera A",
           "movement": "Pan", "colors": ["Blue"], "source_timecode": "00:02:00"}
CAPTURE = {"time_ms": 500, "shot_size": "Wide shot", "title": "First beat"}
SHOTDECK = {"source_name": "ShotDeck official motion export + private comparison edit",
            "source_url": "https://shotdeck.com/shots?shotId=TESTCLIP"}


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional")
class ClipFramesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        media = TemporaryDirectory(prefix="director-capture-fixture-")
        cls.addClassCleanup(media.cleanup)
        cls.original = Path(media.name) / "uneven.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=1010x560:rate=5:duration=1", "-vf", "setpts=N*N",
                        "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-fps_mode", "vfr",
                        str(cls.original)], check=True, timeout=20)
        cls.raw = cls.original.read_bytes()

    def setUp(self):
        temp = TemporaryDirectory(prefix="director-capture-workspace-")
        self.addCleanup(temp.cleanup)
        # Mirror LocalServer's canonical workspace path. CI temporary roots
        # may use /var aliases on macOS or short directory names on Windows.
        self.workspace = Path(temp.name).resolve(strict=True)
        self.catalog = Catalog(self.workspace)
        self.desk = Desk(self.workspace, self.catalog)

    def test_http_capture_keeps_native_pixels_and_deduplicates_by_presented_frame(self):
        with running_workspace(self.workspace) as origin:
            clip = request_json(origin, "/api/desk/import-clip",
                                dict(DETAILS, video_base64=base64.b64encode(self.raw).decode()), "POST")
            route = f"/api/shots/{clip['id']}/frame"
            with fetch(origin, route, CAPTURE, "POST") as response:
                self.assertEqual(response.status, 201)
                first = json.load(response)
            shot = first["shot"]
            self.assertTrue(first["created"])
            self.assertEqual(shot["source_clip_id"], clip["id"])
            self.assertEqual(shot["source_clip_time_ms"], 500)
            self.assertEqual(shot["source_clip_frame_ms"], 200)
            self.assertEqual(shot["provenance_kind"], "clip_frame")
            self.assertEqual(shot["title"], "First beat")
            self.assertEqual(shot["shot_size"], "Wide shot")
            for field in ("film", "year", "media_type", "director", "cinematographer", "attribution", "license"):
                self.assertEqual(shot[field], DETAILS[field])
            for field in ("lens", "camera", "movement", "description"):
                self.assertEqual(shot[field], "")
            self.assertEqual(shot["colors"], [])
            self.assertNotIn("source_timecode", shot)
            with fetch(origin, shot["image_url"]) as response:
                self.assertEqual(response.headers["Content-Type"], "image/png")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(struct.unpack_from("!II", response.read(), 16), (1010, 560))
            frame = self.catalog.media_path(shot["id"])
            def pixels(path, *filters):
                return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
                                                *filters, "-frames:v", "1", "-threads", "1", "-pix_fmt", "rgb24",
                                                "-f", "rawvideo", "-"], timeout=20)
            self.assertEqual(pixels(frame), pixels(self.original, "-vf", r"select=eq(n\,1)"))
            with fetch(origin, route, dict(CAPTURE, time_ms=799, title="A retry"), "POST") as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response), {"shot": shot, "created": False})
            result = request_json(origin, route, {"time_ms": 800, "shot_size": "Close-up"}, "POST")
            self.assertTrue(result["created"])
            self.assertEqual(result["shot"]["source_clip_frame_ms"], 800)
            self.assertNotEqual(result["shot"]["id"], shot["id"])
            matches = request_json(origin, "/api/shots?film=Fixture+Film&shot_size=Wide+shot")
            self.assertEqual(matches["shots"], [shot])
            self.assertEqual(request_json(origin, f"/api/shots/{shot['id']}"), shot)
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                request_json(origin, route, dict(CAPTURE, time_ms=3400), "POST")
            self.assertEqual(invalid.exception.code, 400)

    def test_shotdeck_derivative_keeps_private_controls_after_capture(self):
        clip = self.desk.import_clip_bytes(dict(DETAILS, **SHOTDECK), self.raw)
        shot = self.desk.capture_frame(clip["id"], CAPTURE)["shot"]
        self.assertTrue(is_private_shotdeck_reference(shot))
        self.assertTrue(shot["private_shotdeck_reference"])
        self.assertEqual(shot["source_url"], SHOTDECK["source_url"])
        self.assertEqual(shot["original_provenance"], clip["original_provenance"])
        self.assertNotIn("shotdeck_id", shot)
        self.assertNotIn("original_sha256", shot)
        self.assertEqual(self.catalog.shotdeck_count(), 0)
        self.assertEqual(self.desk.matched_clips(shot["id"]), [])
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.catalog.update_shot(shot["id"], {"private_shotdeck_reference": False, "license": "Public domain"})
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.catalog.update_shot(shot["id"], {"source_clip_time_ms": 301})

        studio = Studio(self.workspace, self.catalog)
        board = studio.handle("GET", "/api/studio/boards")["boards"][0]
        board_id, frame_id = board["id"], "captured"
        board["frames"] = [{"id": frame_id, "shot_id": shot["id"]}]
        board = studio.handle("PUT", "/api/studio/boards/" + board_id, board)["board"]
        metadata = mcp_dispatch({"method": "tools/call", "params": {"name": "director_get_frame", "arguments": {
            "board_id": board_id, "frame_id": frame_id}}}, self.workspace)
        self.assertTrue(metadata["structuredContent"]["reference_only"])
        self.assertEqual([item["type"] for item in metadata["content"]], ["text"])
        self.assertFalse(LiveReview(studio, self.catalog)._media(shot))
        with TemporaryDirectory(prefix="director-capture-share-") as hosted:
            sharing = Sharing(self.workspace, self.catalog, studio, Path(hosted), "https://example.org/shares")
            with self.assertRaisesRegex(SharingError, "ShotDeck"):
                sharing.publish(board_id, {"frame_ids": [frame_id], "confirmed": True,
                                           "rights_confirmed": True, "expected_revision": board["revision"]})
            self.assertEqual(list(Path(hosted).iterdir()), [])

    def test_known_capture_inherits_later_private_source_identification(self):
        clip = self.desk.import_clip_bytes(DETAILS, self.raw)
        shot = self.desk.capture_frame(clip["id"], CAPTURE)["shot"]
        self.assertFalse(is_private_shotdeck_reference(shot))
        private = self.desk.import_clip_bytes(dict(DETAILS, **SHOTDECK), self.raw)
        self.assertEqual(private["id"], clip["id"])
        self.assertTrue(is_private_shotdeck_reference(self.catalog.get(shot["id"])))

    def test_same_pixels_from_distinct_sources_keep_independent_rights(self):
        first = self.desk.import_clip_bytes(dict(DETAILS, **SHOTDECK), self.raw)
        # An empty MP4 box changes source identity without changing any decoded frame.
        second = self.desk.import_clip_bytes(DETAILS, self.raw + b"\x00\x00\x00\x08free")
        a = self.desk.capture_frame(first["id"], CAPTURE)["shot"]
        b = self.desk.capture_frame(second["id"], CAPTURE)["shot"]
        self.assertNotEqual(a["id"], b["id"])
        self.assertTrue(is_private_shotdeck_reference(a))
        self.assertFalse(is_private_shotdeck_reference(b))
        self.catalog.update_shot(second["id"], SHOTDECK)
        self.assertTrue(is_private_shotdeck_reference(self.catalog.get(b["id"])))

    def test_invalid_requests_and_modified_media_never_reach_decoder(self):
        clip = self.desk.import_clip_bytes(DETAILS, self.raw)
        still = self.catalog.import_shot({"image_base64": base64.b64encode(JPEG).decode()})
        with patch("director.clip_frame.extract") as extract, running_workspace(self.workspace) as origin:
            route = f"/api/shots/{clip['id']}/frame"
            token = request_json(origin, "/api/session")["token"]
            for headers in ({"Origin": origin}, {"Origin": "https://example.com", "X-Director-Token": token}):
                request = urllib.request.Request(origin + route, data=b"{}", method="POST", headers=headers)
                with self.assertRaises(urllib.error.HTTPError) as invalid:
                    LOOPBACK.open(request, timeout=5)
                self.assertEqual(invalid.exception.code, 403)
            for payload in ({}, dict(CAPTURE, time_ms=True), dict(CAPTURE, time_ms=-1),
                            dict(CAPTURE, time_ms=5.0), dict(CAPTURE, time_ms=86_400_001),
                            dict(CAPTURE, shot_size="  "), dict(CAPTURE, shot_size=12),
                            dict(CAPTURE, title=[]), dict(CAPTURE, source="/a/random/file.mp4")):
                with self.subTest(payload=payload), self.assertRaises(urllib.error.HTTPError) as invalid:
                    request_json(origin, route, payload, "POST")
                self.assertEqual(invalid.exception.code, 400)
            with self.assertRaises(urllib.error.HTTPError) as large:
                request_json(origin, route, dict(CAPTURE, title="x" * 5096), "POST")
            self.assertEqual(large.exception.code, 413)
            with self.assertRaises(urllib.error.HTTPError) as no_video:
                request_json(origin, f"/api/shots/{still['id']}/frame", CAPTURE, "POST")
            self.assertIn(b"Choose an active imported MP4", no_video.exception.read())
            self.catalog.set_shot_lifecycle({"ids": [clip["id"]], "action": "archive"})
            with self.assertRaises(urllib.error.HTTPError) as hidden:
                request_json(origin, route, CAPTURE, "POST")
            self.assertIn(b"Choose an active imported MP4", hidden.exception.read())
            self.catalog.set_shot_lifecycle({"ids": [clip["id"]], "action": "restore"})
            path = self.desk.clip_path(clip["id"])
            path.write_bytes(self.raw[:-1] + bytes([self.raw[-1] ^ 1]))
            with self.assertRaises(urllib.error.HTTPError) as changed:
                request_json(origin, route, CAPTURE, "POST")
            self.assertIn(b"no longer matches", changed.exception.read())
            extract.assert_not_called()
        self.assertEqual(self.catalog.count(), 2)

    def test_archive_race_and_catalog_rollback_leave_no_orphan_or_temp_files(self):
        clip = self.desk.import_clip_bytes(DETAILS, self.raw)
        before = set(self.catalog.media_dir.iterdir())
        extract = clip_frame.extract
        tempdirs = []
        def archive_after_read(path, time_ms):
            tempdirs.append(path.parent)
            frame = extract(path, time_ms)
            self.catalog.set_shot_lifecycle({"ids": [clip["id"]], "action": "archive"})
            return frame
        with patch("director.clip_frame.extract", side_effect=archive_after_read):
            with self.assertRaisesRegex(ValueError, "source clip changed"):
                self.desk.capture_frame(clip["id"], CAPTURE)
        self.assertFalse(tempdirs[0].exists())
        self.assertEqual(set(self.catalog.media_dir.iterdir()), before)
        self.catalog.set_shot_lifecycle({"ids": [clip["id"]], "action": "restore"})
        with patch("director.browse_index.flush", side_effect=RuntimeError("commit failed")):
            with self.assertRaisesRegex(RuntimeError, "commit failed"):
                self.desk.capture_frame(clip["id"], CAPTURE)
        self.assertEqual(set(self.catalog.media_dir.iterdir()), before)
        self.assertEqual(self.catalog.count(), 1)
        self.assertTrue(self.desk.capture_frame(clip["id"], CAPTURE)["created"])
