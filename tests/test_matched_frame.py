import base64
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from director.catalog import Catalog
from director.desk import Desk
from media_fixtures import JPEG, PATTERN_JPEG
from test_export_inbox_flow import LOOPBACK, request_json, running_workspace


CODE = "EXACT123"
URL = f"https://shotdeck.com/shots?shotId={CODE}"
CLIP = b"\x00\x00\x00\x18ftypfixture source"
EDIT = b"\x00\x00\x00\x18ftypfixture edit"
RESULT = {"frame_index": 12, "seconds": 0.52, "starts_at": 0.5, "frame_count": 48}


class MatchedFrameTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.catalog = Catalog(self.directory)
        self.desk = Desk(self.directory, self.catalog)
        self.still = self.catalog.import_shot({
            "image_base64": base64.b64encode(JPEG).decode("ascii"),
            "provenance_kind": "shotdeck_reference", "shotdeck_id": CODE, "source_url": URL,
            "original_sha256": hashlib.sha256(JPEG).hexdigest(),
        })["id"]
        self.clip = self.import_clip(CLIP)
        self.locate = self.enterContext(
            patch("director.pair_match.locate_motion_frame", return_value=RESULT)
        )

    def import_clip(self, video, *, url=URL, edited=False):
        source = "ShotDeck official motion export"
        if edited:
            source += " + private comparison edit"
        with patch.object(self.desk, "ffmpeg", side_effect=lambda args: Path(args[-1]).write_bytes(PATTERN_JPEG)):
            return self.desk.import_clip_bytes({"source_name": source, "source_url": url}, video)["id"]

    def lookup(self, clip=None):
        return self.desk.handle("POST", "/api/desk/matched-frame", {"id": self.still, "clip_id": clip or self.clip})

    def test_http_route_uses_selected_original_and_comparison_bytes(self):
        edited_clip = self.import_clip(EDIT, edited=True)
        with running_workspace(self.directory) as origin:
            for clip, video in ((self.clip, CLIP), (edited_clip, EDIT)):
                params = {"id": self.still, "clip_id": clip}
                self.assertEqual(request_json(origin, "/api/desk/matched-frame", params, "POST"), RESULT)
                self.locate.assert_called_with(JPEG, video)

    def test_only_authenticated_posts_can_start_a_decoder(self):
        with running_workspace(self.directory) as origin:
            url = origin + "/api/desk/matched-frame?" + urlencode({"id": self.still, "clip_id": self.clip})
            for method, status in (("GET", 404), ("HEAD", 404), ("POST", 403)):
                with self.subTest(method=method), self.assertRaises(HTTPError) as error:
                    LOOPBACK.open(Request(url, method=method), timeout=6)
                with error.exception as response:
                    self.assertEqual(response.code, status)
            self.locate.assert_not_called()

    def test_rejects_other_source_missing_id_and_inactive_records(self):
        other = self.import_clip(EDIT, url=URL.replace(CODE, "OTHER123"))
        with self.assertRaisesRegex(ValueError, "same ShotDeck ID"):
            self.lookup(other)
        with self.assertRaisesRegex(ValueError, "Choose a ShotDeck still"):
            self.desk.handle("POST", "/api/desk/matched-frame", {"id": self.still})
        for shot in (self.still, self.clip):
            with self.subTest(shot=shot):
                self.catalog.set_shot_lifecycle({"action": "archive", "ids": [shot]})
                with self.assertRaisesRegex(ValueError, "active original ShotDeck still"):
                    self.lookup()
                self.catalog.set_shot_lifecycle({"action": "restore", "ids": [shot]})
        self.locate.assert_not_called()

    def test_rejects_replaced_bytes_and_limits_file_reads(self):
        movie = self.desk.clip_path(self.clip)
        still = self.catalog.media_path(self.still)
        with patch("director.desk.MAX_CLIP_BYTES", len(CLIP) - 1):
            with self.assertRaisesRegex(ValueError, "saved MP4 is unavailable"):
                self.lookup()
        movie.write_bytes(CLIP[:-1] + b"X")
        with self.assertRaisesRegex(ValueError, "saved MP4 no longer matches"):
            self.lookup()
        movie.write_bytes(CLIP)
        still.write_bytes(JPEG[:-1] + b"X")
        with self.assertRaisesRegex(ValueError, "saved ShotDeck JPEG no longer matches"):
            self.lookup()
        self.locate.assert_not_called()

    def test_rejects_nonlocal_clip_asset(self):
        asset = "../" + self.desk.clip_path(self.clip).name
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.desk.db),))
            db.execute("UPDATE desk.clips SET asset=? WHERE shot=?", (asset, self.clip))
        with self.assertRaisesRegex(ValueError, "matched local MP4 is unavailable"):
            self.lookup()
        self.locate.assert_not_called()

    def test_rejects_link_to_a_clip_even_with_identical_bytes(self):
        movie = self.desk.clip_path(self.clip)
        elsewhere = Path(self.enterContext(TemporaryDirectory())) / "external.mp4"
        elsewhere.write_bytes(CLIP)
        movie.unlink()
        try:
            movie.symlink_to(elsewhere)
        except OSError as error:
            self.skipTest(f"Cannot create a file link on this host: {error.strerror}")
        with self.assertRaisesRegex(ValueError, "saved MP4 is unavailable"):
            self.lookup()
        self.locate.assert_not_called()

    def test_legacy_poster_proves_clip_identity(self):
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.desk.db),))
            db.execute("DELETE FROM desk.clip_identities WHERE shot=?", (self.clip,))
        self.assertEqual(self.lookup(), RESULT)
        self.locate.assert_called_once_with(JPEG, CLIP)
        self.catalog.media_path(self.clip).write_bytes(PATTERN_JPEG)
        with self.assertRaisesRegex(ValueError, "clip poster no longer matches"):
            self.lookup()
        self.locate.assert_called_once()

    def test_does_not_start_a_second_decoder_and_releases_after_failure(self):
        started = Event()
        finish = Event()

        def no_match(_jpeg, _mp4):
            started.set()
            self.assertTrue(finish.wait(5))
            raise ValueError("The MP4 does not contain a frame that matches the JPEG.")

        self.locate.side_effect = no_match
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.lookup)
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(ValueError, "checking another frame"):
                    self.lookup()
            finally:
                finish.set()
            with self.assertRaisesRegex(ValueError, "does not contain a frame that matches"):
                first.result(timeout=5)
        self.locate.assert_called_once()
        self.locate.side_effect = None
        self.assertEqual(self.lookup(), RESULT)


if __name__ == "__main__":
    unittest.main()
