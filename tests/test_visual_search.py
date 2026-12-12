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
from director.shotdeck import jpeg_dimensions
from director.studio import ffmpeg_path
from director.visual_search import _decode_still, descriptor
from media_fixtures import PATTERN_JPEG


def split_png(left, right, vertical=True):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = bytearray()
    for y in range(32):
        rows.append(0)
        for x in range(32):
            rows.extend(left if (x if vertical else y) < 16 else right)
    color_type = 6 if len(left) == 4 else 2
    header = struct.pack(">IIBBBBB", 32, 32, 8, color_type, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


class HighResolutionPalette(unittest.TestCase):
    def test_only_large_local_jpeg_palettes_use_reduced_decoding(self):
        offset = PATTERN_JPEG.index(b"\xff\xc0") + 5
        def frame(width, height):
            return PATTERN_JPEG[:offset] + struct.pack(">HH", height, width) + PATTERN_JPEG[offset + 4:]

        large = frame(8192, 5464)
        self.assertEqual(jpeg_dimensions(large), (8192, 5464))
        for data, mode, channels, reduced in (
            (large, "rgba", 4, True), (large, "rgb24", 3, False),
            (frame(8000, 5000), "rgba", 4, False),
            (frame(10001, 10000), "rgba", 4, False),
        ):
            with self.subTest(mode=mode, reduced=reduced), patch("director.visual_search.subprocess.run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = bytes(1024 * channels)
                _decode_still("ffmpeg", data, mode, channels)
                args = run.call_args.args[0]
                self.assertEqual(args[args.index("-max_pixels") + 1], "100000000" if reduced else "40000000")
                self.assertEqual("-lowres" in args, reduced)
                if reduced:
                    self.assertEqual(args[args.index("-lowres") + 1], "1")
                    self.assertLess(args.index("-lowres"), args.index("-i"))


class VisualSearchHTTP(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.server = LocalServer(0, Path(work.name), schedule=False)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def post(self, payload, token=True, path="/api/visual-search"):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Director-Token"] = self.server.token
        request = urllib.request.Request(self.server.origin + path,
                                         data=json.dumps(payload).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    def add(self, data, **metadata):
        return self.server.catalog.import_shot(dict(metadata, image_base64=base64.b64encode(data).decode()))

    def assert_status(self, status, payload, token=True, path="/api/visual-search"):
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.post(payload, token, path)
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

    def test_palette_uses_only_local_shots_and_handles_unavailable_files(self):
        path = "/api/shot-palette"
        shot = self.add(PATTERN_JPEG)
        payload = {"shot_id": shot["id"]}
        self.assert_status(403, payload, token=False, path=path)
        self.assert_status(400, {"shot_id": "../../test.png"}, path=path)
        self.assert_status(400, {"image_base64": "AAAA"}, path=path)
        self.assert_status(400, dict(payload, image_base64="AAAA"), path=path)
        self.assert_status(404, {"shot_id": "shot-" + "0" * 20}, path=path)
        with patch("director.visual_search.ffmpeg_path", return_value=None):
            self.assert_status(503, payload, path=path)
        self.server.catalog.media_path(shot["id"]).unlink()
        self.assert_status(404, payload, path=path)
        self.assertEqual(shot, self.server.catalog.get(shot["id"]))

    @unittest.skipUnless(ffmpeg_path(), "Local FFmpeg is required for decoded palette colors")
    def test_palette_reads_pixels_ignores_transparency_and_invalidates_cache(self):
        path = "/api/shot-palette"
        dark, light = (21, 40, 82), (231, 199, 111)
        shot = self.add(split_png(dark, light), colors=["green"])
        transparent = self.add(split_png((255, 0, 0, 0), (20, 90, 200, 255)))
        invisible = self.add(split_png((255, 0, 0, 0), (20, 90, 200, 0)))
        corrupt = self.add(b"\x89PNG\r\n\x1a\ninvalid")
        payload = {"shot_id": shot["id"]}
        with patch("director.visual_search._decode_still", wraps=_decode_still) as decode:
            result = self.post(payload, path=path)
            self.assertEqual("local_still", result["origin"])
            self.assertCountEqual(["#152852", "#E7C76F"], result["colors"])
            self.assertEqual(result, self.post(payload, path=path))
            self.assertEqual(1, decode.call_count)
        self.assertEqual(["#145AC8"], self.post({"shot_id": transparent["id"]}, path=path)["colors"])
        self.assertEqual([], self.post({"shot_id": invisible["id"]}, path=path)["colors"])
        self.assert_status(400, {"shot_id": corrupt["id"]}, path=path)
        self.assertEqual(["green"], self.server.catalog.get(shot["id"])["colors"])
        with self.server.catalog._db() as db:
            self.assertEqual(0, db.execute("SELECT count(*) FROM visual_signatures").fetchone()[0])
        self.server.catalog.media_path(shot["id"]).write_bytes(split_png(light, light))
        self.assertEqual(["#E7C76F"], self.post(payload, path=path)["colors"])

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
