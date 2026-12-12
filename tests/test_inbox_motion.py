"""Verify that an existing ShotDeck JPEG can admit an original local MP4."""

import base64
import hashlib
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.inbox_motion import NoMatchingStill, import_library_clip
from director.pair_match import verify_motion_pair
from director.reference_privacy import is_private_shotdeck_reference
from director.shotdeck import REFERENCE_RIGHTS
from media_fixtures import PATTERN_JPEG


FFMPEG = shutil.which("ffmpeg")
CODE = "AB12CD34"
FILENAME = f"Film_{CODE}.MP4"
URL = f"https://shotdeck.com/shots?shotId={CODE}"


@unittest.skipUnless(FFMPEG, "Requires the local movie renderer")
class LibraryClipImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(cls.enterClassContext(TemporaryDirectory()))

        def render(*args):
            subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", *args], check=True, timeout=20)

        movie = folder / "original.mp4"
        still = folder / "frame.jpg"
        replacement = folder / "replacement.mp4"
        wrong = folder / "wrong.mp4"
        render("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=1",
               "-c:v", "libx264", str(movie))
        render("-ss", "0.5", "-i", str(movie), "-frames:v", "1", "-q:v", "2", str(still))
        render("-i", str(movie), "-c", "copy", "-metadata", "title=Another export", str(replacement))
        render("-f", "lavfi", "-i", "testsrc=size=320x180:rate=24:duration=1",
               "-pix_fmt", "yuv420p", "-c:v", "libx264", str(wrong))
        cls.jpeg = still.read_bytes()
        cls.mp4 = movie.read_bytes()
        cls.replacement_mp4 = replacement.read_bytes()
        cls.wrong_mp4 = wrong.read_bytes()

    def setUp(self):
        self.catalog = Catalog(self.enterContext(TemporaryDirectory()))
        self.desk = Desk(self.catalog.data_dir, self.catalog)

    def import_still(self, *, jpeg=None, code=CODE):
        jpeg = self.jpeg if jpeg is None else jpeg
        return self.catalog.import_shot({
            "image_base64": base64.b64encode(jpeg).decode("ascii"),
            "provenance_kind": "shotdeck_reference", "title": "Original still caption",
            "film": "Original still title", "shot_size": "Close-up",
            "original_filename": "Earlier reference.jpeg", "original_sha256": hashlib.sha256(jpeg).hexdigest(),
            "shotdeck_id": code, "source_url": f"https://shotdeck.com/shots?shotId={code}",
        })

    @staticmethod
    def receipt(db):
        db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES (?,?,0,0,0,'')", (FILENAME, "test-receipt"))

    def import_clip(self, **updates):
        return import_library_clip(self.catalog, **dict({"filename": FILENAME, "film": "Film", "code": CODE,
                                                        "mp4": self.mp4, "complete": self.receipt}, **updates))

    def assert_no_clip_or_receipt(self):
        state = self.desk.handle("GET", "/api/desk/state", {})
        self.assertFalse(state["clips"])
        self.assertEqual(list(self.desk.dir.iterdir()), [])
        with self.catalog._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM shotdeck_inbox").fetchone(), (0,))

    def test_matches_and_replays_without_rewriting_the_saved_still(self):
        shot_id = self.import_still()["id"]
        self.catalog.update_shot(shot_id, {"subject_title": "My caption", "tags": ["Edited"], "film": "My title",
                                           "shot_type": ["Clean single"], "source_timecode": "00:02:11:03",
                                           "source_timecode_fps": 24, "year": "2026", "media_type": "Movie"})
        self.desk.handle("POST", "/api/desk/favorite", {"id": shot_id, "saved": True})
        before = self.catalog.get(shot_id)

        self.assertEqual(self.import_clip(), {"imported": 0, "enriched": 0})
        match, = self.desk.matched_clips(shot_id)
        clip = self.catalog.get(match["id"])
        self.assertEqual(clip["title"], "Film")
        for key in ("shot_size", "shot_type", "source_timecode", "source_timecode_fps", "year", "media_type"):
            self.assertEqual(clip[key], before[key])
        self.assertNotIn("Edited", clip["tags"])
        self.assertEqual(clip["source_url"], URL)
        self.assertEqual(clip["license"], REFERENCE_RIGHTS)
        self.assertTrue(is_private_shotdeck_reference(clip))
        self.assertEqual(self.desk.file(match["url"]).read_bytes(), self.mp4)

        self.assertEqual(self.import_clip(), {"imported": 0, "enriched": 0})
        self.assertEqual(self.catalog.count(), 2)
        self.assertEqual(self.catalog.get(shot_id), before)
        self.assertEqual(self.catalog.media_path(shot_id).read_bytes(), self.jpeg)
        self.assertEqual(self.desk.handle("GET", "/api/desk/state", {})["favorites"], [shot_id])
        self.assertEqual(self.desk.matched_clips(shot_id), [match])
        with self.catalog._db() as db:
            self.assertEqual(db.execute("SELECT signature FROM shotdeck_inbox").fetchall(), [("test-receipt",)])

    def test_exact_active_identity_is_required_and_duplicate_active_ids_conflict(self):
        shot_id = self.import_still(code=CODE.lower())["id"]
        with self.assertRaises(NoMatchingStill):
            self.import_clip()
        still_id = self.import_still(jpeg=PATTERN_JPEG)["id"]
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [still_id]})
        with self.assertRaises(NoMatchingStill):
            self.import_clip()
        self.assertEqual(self.catalog.get(still_id)["lifecycle_state"], "archived")
        self.catalog.set_shot_lifecycle({"action": "restore", "ids": [still_id]})
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET payload=replace(payload, ?, ?) WHERE id=?", (CODE.lower(), CODE, shot_id))
        with self.assertRaisesRegex(ValueError, "Multiple active"):
            self.import_clip()
        self.assert_no_clip_or_receipt()

    def test_rejects_nonmatching_video_and_conflicting_original(self):
        shot_id = self.import_still()["id"]
        with self.assertRaisesRegex(ValueError, "does not contain a frame that matches"):
            self.import_clip(mp4=self.wrong_mp4)
        self.assert_no_clip_or_receipt()

        self.import_clip()
        with self.assertRaisesRegex(ValueError, "different motion clip"):
            self.import_clip(mp4=self.replacement_mp4)
        match, = self.desk.matched_clips(shot_id)
        self.assertEqual(self.desk.file(match["url"]).read_bytes(), self.mp4)
        self.assertEqual(self.catalog.count(), 2)

    def test_receipt_and_media_roll_back_if_the_saved_jpeg_changes(self):
        shot_id = self.import_still()["id"]
        path = self.catalog.media_path(shot_id)

        def complete(db):
            self.receipt(db)
            self.assertEqual(db.execute("SELECT count(*) FROM desk.clips").fetchone(), (1,))
            path.write_bytes(self.jpeg[:-1] + b"\0")

        with self.assertRaisesRegex(ValueError, "JPEG.*unchanged|JPEG.*changed"):
            self.import_clip(complete=complete)
        self.assert_no_clip_or_receipt()
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [path])
        self.assertEqual(path.read_bytes(), self.jpeg[:-1] + b"\0")
        with self.assertRaisesRegex(ValueError, "no longer matches its catalog record"):
            self.import_clip()

    def test_archiving_the_still_during_visual_verification_aborts_the_import(self):
        shot_id = self.import_still()["id"]

        def verify_and_archive(jpeg, mp4):
            verify_motion_pair(jpeg, mp4)
            self.catalog.set_shot_lifecycle({"action": "archive", "ids": [shot_id]})

        with patch("director.inbox_motion.verify_motion_pair", side_effect=verify_and_archive):
            with self.assertRaisesRegex(ValueError, "no longer active"):
                self.import_clip()
        self.assert_no_clip_or_receipt()
        self.assertEqual(self.catalog.get(shot_id)["lifecycle_state"], "archived")

    def test_selected_jpeg_must_stay_inside_the_workspace_media_directory(self):
        shot_id = self.import_still()["id"]
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET media=? WHERE id=?", ("..\\outside.jpg", shot_id))
        with self.assertRaisesRegex(ValueError, "regular file in the workspace"):
            self.import_clip()
        self.assert_no_clip_or_receipt()
