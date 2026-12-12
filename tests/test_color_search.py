import base64
import json
import threading
import unittest
import urllib.error
import urllib.request
from tempfile import TemporaryDirectory
from unittest.mock import patch

from director.color_search import ColorSearch
from director.server import LocalServer
from director.studio import ffmpeg_path
from director.visual_search import DecodeTimeout
from test_visual_search import split_png


RED = (255, 0, 0)
BLUE = (0, 0, 255)
RED_FRAME = split_png(RED, RED)
RED_PIXELS = bytes((*RED, 255)) * 1024


class ColorSearchHTTP(unittest.TestCase):
    def setUp(self):
        self.server = LocalServer(0, self.enterContext(TemporaryDirectory()), schedule=False)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def add(self, data, **metadata):
        return self.server.catalog.import_shot(dict(metadata, image_base64=base64.b64encode(data).decode()))

    def post(self, params, *, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Director-Token"] = self.server.token
        request = urllib.request.Request(self.server.origin + "/api/color-search",
                                         data=b"" if params is None else json.dumps(params).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    def assert_status(self, status, params, **kwargs):
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.post(params, **kwargs)
        with failure.exception as response:
            self.assertEqual(response.code, status)
            self.assertTrue(json.load(response)["error"])

    def test_request_validation_and_decoder_availability(self):
        self.assert_status(403, None, token=False)
        for payload in ({}, {"color": "#f00"}, {"color": "#rrggbb"},
                        {"color": "#ff0000", "page": True}, {"color": "#ff0000", "page": 0},
                        {"color": "#ff0000", "page": "1"}, {"color": "#ff0000", "filters": []},
                        {"color": "#ff0000", "filters": {"motion": "video"}},
                        {"color": "#ff0000", "filters": {"collection": "unknown"}},
                        {"color": "#ff0000", "filters": {"film": [1]}},
                        {"color": "#ff0000", "filters": {"path": "test.png"}}):
            with self.subTest(payload=payload):
                self.assert_status(400, payload)
        self.assertEqual(self.post({"color": "#ff0000"}), dict(shots=[], total=0, skipped=0, page=1, pages=0))
        self.add(RED_FRAME)
        with patch("director.color_search.ffmpeg_path", return_value=None):
            self.assert_status(503, {"color": "#ff0000"})

    @unittest.skipUnless(ffmpeg_path(), "Local FFmpeg is required for decoded palettes")
    def test_palette_pixels_distance_skip_and_cache_invalidation(self):
        exact = self.add(split_png(BLUE, RED), colors=["green"])
        blue = self.add(split_png(BLUE, BLUE), colors=["red"])
        self.add(split_png((*RED, 0), (*BLUE, 0)))
        self.add(b"\x89PNG\r\n\x1a\ninvalid")
        missing = self.add(RED_FRAME)
        self.server.catalog.media_path(missing["id"]).unlink()

        payload = {"color": "#ff0000"}
        result = self.post(payload)
        self.assertEqual((result["total"], result["skipped"], result["pages"]), (5, 3, 1))
        self.assertEqual([(shot["id"], shot["matched_color"], shot["color_distance"]) for shot in result["shots"]],
                         [(blue["id"], "#0000FF", 53.709), (exact["id"], "#FF0000", 0.0)])
        self.assertEqual(result["shots"][1]["colors"], ["green"])

        catalog = self.server.catalog
        self.server.color_search = ColorSearch(catalog, self.server.desk.motion_availability)
        with patch("director.color_search._decode_still", side_effect=AssertionError("Unexpected decode")):
            self.assertEqual(result, self.post(payload))
        catalog.media_path(blue["id"]).write_bytes(split_png(RED, RED))
        replaced = self.post(payload)["shots"][0]
        self.assertEqual((replaced["id"], replaced["matched_color"], replaced["color_distance"]),
                         (blue["id"], "#FF0000", 0.0))

    def test_stable_filtered_candidate_pages(self):
        catalog = self.server.catalog
        expected = [self.add(RED_FRAME + bytes([index]), title="Lantern reference", film="Night Passage",
                             shot_size="Close-up", provenance_kind="director_original")["id"] for index in range(35)]
        self.add(RED_FRAME + b"other query", film="Night Passage", shot_size="Close-up",
                 provenance_kind="director_original")
        self.add(RED_FRAME + b"other facet", title="Lantern reference", film="Night Passage",
                 shot_size="Wide", provenance_kind="director_original")
        self.add(RED_FRAME + b"other provenance", title="Lantern reference", film="Night Passage", shot_size="Close-up")
        catalog.set_shot_lifecycle({"ids": [expected.pop()], "action": "archive"})
        catalog.set_shot_lifecycle({"ids": [expected.pop()], "action": "trash"})
        filters = {"collection": "director_originals", "q": "lantern", "film": "Night Passage",
                   "shot_size": ["Close-up", "Medium"], "sort": "random", "seed": "0123456789abcdef"}
        with patch("director.color_search.ffmpeg_path", return_value="fixture"), \
             patch("director.color_search._decode_still", return_value=RED_PIXELS) as decode:
            first = self.post({"color": "#ff0000", "filters": filters, "page": 1})
            self.assertEqual(decode.call_count, 32)
            filters["seed"] = "1123456789abcdef"
            second = self.post({"color": "#ff0000", "filters": filters, "page": 2})
            self.assertEqual(decode.call_count, 33)
            empty = self.post({"color": "#ff0000", "filters": filters, "page": 3})
        self.assertEqual((first["total"], first["pages"], second["page"], empty["shots"]), (33, 2, 2, []))
        self.assertEqual([shot["id"] for shot in first["shots"] + second["shots"]], expected[::-1])

    def test_motion_scope_and_lifecycle_changes_during_decode(self):
        shot = self.add(RED_FRAME)
        sid = shot["id"]
        payload = {"color": "#ff0000", "filters": {"motion": "clip"}}
        self.assertEqual(self.post(payload)["total"], 0)
        asset = "1" * 32 + ".mp4"
        (self.server.desk.dir / asset).write_bytes(b"local clip fixture")
        with self.server.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.server.desk.db),))
            db.execute("INSERT INTO desk.clips VALUES (?, ?)", (sid, asset))

        def archive_during_decode(*args):
            self.server.catalog.set_shot_lifecycle({"ids": [sid], "action": "archive"})
            return RED_PIXELS

        with patch("director.color_search.ffmpeg_path", return_value="fixture"), \
             patch("director.color_search._decode_still", side_effect=DecodeTimeout):
            timed_out = self.post(payload)
        self.assertEqual((timed_out["total"], timed_out["skipped"], timed_out["shots"]), (1, 1, []))
        with patch("director.color_search.ffmpeg_path", return_value="fixture"), \
             patch("director.color_search._decode_still", side_effect=archive_during_decode) as decode:
            raced = self.post({"color": "#ff0000"})
        self.assertEqual(decode.call_count, 1)
        self.assertEqual((raced["total"], raced["skipped"], raced["shots"]), (1, 1, []))
        self.assertEqual(self.post({"color": "#ff0000"})["total"], 0)
        self.assertEqual(self.post(payload)["total"], 0)
