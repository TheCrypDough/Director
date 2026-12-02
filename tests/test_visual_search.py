import base64
import json
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from unittest.mock import patch

from director.server import LocalServer
from director.studio import ffmpeg_path
from director.visual_search import descriptor
from media_fixtures import PATTERN_JPEG


def split_png(left, right, vertical=True):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = bytearray()
    for y in range(32):
        rows.append(0)
        for x in range(32):
            rows.extend(left if (x if vertical else y) < 16 else right)
    header = struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


class VisualSearchHTTP(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.server = LocalServer(0, Path(work.name), schedule=False)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def post(self, payload, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Director-Token"] = self.server.token
        request = urllib.request.Request(self.server.origin + "/api/visual-search",
                                         data=json.dumps(payload).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    def add(self, data, **metadata):
        return self.server.catalog.import_shot(dict(metadata, image_base64=base64.b64encode(data).decode()))

    def assert_status(self, status, payload, token=True):
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.post(payload, token)
        with failure.exception as response:
            self.assertEqual(status, response.code)
            self.assertTrue(json.load(response)["error"])

    def test_request_validation_token_and_decoder_availability(self):
        self.assert_status(403, {}, token=False)
        self.assert_status(400, {})
        self.assert_status(400, {"shot_id": "file://test"})
        self.assert_status(400, {"shot_id": "shot-" + "1"*20, "image_base64": "A"})
        self.assert_status(400, {"image_base64": "A", "limit": 101})
        with patch("director.visual_search.ffmpeg_path", return_value="fixture"):
            self.assert_status(404, {"shot_id": "shot-" + "0"*20})
            self.assert_status(400, {"image_base64": "!"})
            self.assert_status(400, {"image_base64": base64.b64encode(b"unsupported").decode()})
        with patch("director.visual_search.ffmpeg_path", return_value=None):
            self.assert_status(503, {"image_base64": "AAAA"})

    @unittest.skipUnless(ffmpeg_path(), "Local FFmpeg is required for WebP decoding")
    def test_webp_and_equal_score_order(self):
        # A solid red 16x16 WebP. Extra trailing bytes change the catalog
        # identity while producing exactly the same pixels.
        red = base64.b64decode("UklGRjwAAABXRUJQVlA4IDAAAADQAQCdASoQABAAAgA0JaACdLoB+AADsAD+8Oj3/yC5YXXI1/8gP+QH/ID/+PIAAAA=")
        first = self.add(red + b"\0")
        second = self.add(red)
        payload = {"image_base64": base64.b64encode(red).decode()}
        response = self.post(payload)
        self.assertEqual(sorted((first["id"], second["id"])), [row["id"] for row in response["shots"]])
        self.assertEqual([100, 100], [row["similarity"]["overall"] for row in response["shots"]])

    @unittest.skipUnless(ffmpeg_path(), "Local FFmpeg is required for decoded visual comparison")
    def test_ranking_upload_privacy_cache_and_scope(self):
        dark, light = (30, 20, 10), (225, 210, 150)
        reference = split_png(dark, light)
        original = self.add(reference, title="reference")
        close = self.add(split_png((32, 22, 11), light), provenance_kind="director_original")
        flipped = self.add(split_png(light, dark))
        self.add(PATTERN_JPEG)
        corrupt = self.add(b"\x89PNG\r\n\x1a\ninvalid")
        scoped = self.post({"shot_id": original["id"], "collection": "director_originals"})
        self.assertEqual([close["id"]], [row["id"] for row in scoped["shots"]])
        result = self.post({"shot_id": original["id"], "limit": 3})
        self.assertEqual((3, 1), (result["total"], result["skipped"]))
        self.assertEqual(close["id"], result["shots"][0]["id"])
        scores = {row["id"]: row["similarity"] for row in result["shots"]}
        self.assertNotIn(original["id"], scores)
        self.assertEqual(100, scores[flipped["id"]]["color"])
        self.assertLess(scores[flipped["id"]]["composition"], scores[close["id"]]["composition"])
        with patch("director.visual_search.descriptor", side_effect=AssertionError("Unexpected decode")):
            self.assertEqual(result, self.post({"shot_id": original["id"], "limit": 3}))
        with patch("director.visual_search.descriptor", wraps=descriptor) as decode:
            batch = self.post({"image_base64": "data:image/png;base64," + base64.b64encode(reference).decode(), "limit": 1})
        self.assertEqual(1, decode.call_count)
        self.assertEqual(original["id"], batch["shots"][0]["id"])
        self.assertEqual({"overall": 100, "color": 100, "composition": 100}, batch["shots"][0]["similarity"])
        file_count = len(list(self.server.catalog.media_dir.iterdir()))
        unique_upload = split_png(light, (200, 20, 0), vertical=False)
        self.post({"image_base64": base64.b64encode(unique_upload).decode()})
        self.assertEqual(file_count, len(list(self.server.catalog.media_dir.iterdir())))
        with self.server.catalog._db() as db:
            self.assertEqual(file_count, db.execute("SELECT count(*) FROM visual_signatures").fetchone()[0])
            db.execute("INSERT INTO retired_catalog_shots VALUES (?)", (flipped["id"],))
        self.server.catalog.media_path(corrupt["id"]).unlink()
        retired = self.post({"shot_id": original["id"]})
        self.assertEqual((2, 1), (retired["total"], retired["skipped"]))
        self.assertNotIn(flipped["id"], [row["id"] for row in retired["shots"]])
        damaged = self.server.catalog.media_dir / (corrupt["id"] + ".png")
        damaged.write_bytes(reference)
        repaired = self.post({"shot_id": original["id"]})
        self.assertEqual((3, 0), (repaired["total"], repaired["skipped"]))
        self.assertEqual(corrupt["id"], repaired["shots"][0]["id"])
