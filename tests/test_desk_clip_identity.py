from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from media_fixtures import JPEG, PATTERN_JPEG


CLIP = b"\x00\x00\x00\x18ftypfixture clip bytes"


class ClipIdentityTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.catalog = Catalog(directory)
        self.desk = Desk(directory, self.catalog)

    def test_legacy_poster_recovers_source_and_missing_original_without_reencoding(self):
        with patch.object(self.desk, "ffmpeg", side_effect=lambda args: Path(args[-1]).write_bytes(JPEG)):
            original = self.desk.import_clip_bytes({"title": "My caption"}, CLIP)
        # Simulate a clip registered by a release that did not index raw hashes.
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.desk.db),))
            db.execute("DELETE FROM desk.clip_identities")
        asset = self.desk.clip_path(original["id"])
        asset.unlink()
        with patch.object(self.desk, "ffmpeg", side_effect=AssertionError("must reuse the original poster")):
            recovered = self.desk.import_clip_bytes(
                {"title": "New title", "source_url": "https://shotdeck.com/shots?shotId=EXACT123"}, CLIP,
            )
        self.assertEqual(recovered["id"], original["id"])
        self.assertEqual(recovered["title"], "My caption")
        self.assertTrue(recovered["private_shotdeck_reference"])
        self.assertEqual(asset.read_bytes(), CLIP)
        with self.assertRaisesRegex(ValueError, "different ShotDeck source"):
            self.desk.import_clip_bytes({"source_url": "https://shotdeck.com/shots?shotId=OTHER123"}, CLIP)
        self.assertEqual(self.catalog.get(original["id"])["source_url"], recovered["source_url"])

    def test_changed_source_and_failed_transaction_leave_no_clip_or_poster(self):
        incomplete_shots = []

        def generate_poster(args):
            Path(args[-1]).write_bytes(JPEG)

        def changed():
            raise ValueError("changed during import")

        def fail_completion(db, shot):
            asset, = db.execute("SELECT asset FROM desk.clips WHERE shot=?", (shot["id"],)).fetchone()
            self.assertEqual((self.desk.dir / asset).read_bytes(), CLIP)
            incomplete_shots.append(shot["id"])
            raise ValueError("receipt rejected")

        with patch.object(self.desk, "ffmpeg", side_effect=generate_poster):
            with self.assertRaisesRegex(ValueError, "changed during import"):
                self.desk.import_clip_bytes({}, CLIP, check=changed)
            with self.assertRaisesRegex(ValueError, "receipt rejected"):
                self.desk.import_clip_bytes({}, CLIP, complete=fail_completion)
            with patch("director.catalog.browse_index.flush", side_effect=sqlite3.OperationalError("commit failed")):
                with self.assertRaisesRegex(sqlite3.OperationalError, "commit failed"):
                    self.desk.import_clip_bytes({}, CLIP)
        self.assertEqual(list(self.desk.dir.iterdir()), [])
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        self.assertEqual(self.desk.handle("GET", "/api/desk/state", {})["clips"], {})
        incomplete, = incomplete_shots
        self.assertIsNone(self.catalog.get(incomplete))

    def test_simultaneous_imports_agree_when_renderer_posters_differ(self):
        second = Desk(self.catalog.data_dir, Catalog(self.catalog.data_dir))
        decoding = Barrier(2, timeout=10)

        def import_movie(desk, poster):
            def generate(args):
                decoding.wait()
                Path(args[-1]).write_bytes(poster)

            with patch.object(desk, "ffmpeg", side_effect=generate):
                return desk.import_clip_bytes({}, CLIP)["id"]

        with ThreadPoolExecutor(2) as executor:
            first_shot = executor.submit(import_movie, self.desk, JPEG)
            second_shot = executor.submit(import_movie, second, PATTERN_JPEG)
            self.assertEqual(first_shot.result(), second_shot.result())
        self.assertEqual([file.read_bytes() for file in self.desk.dir.iterdir()], [CLIP])
