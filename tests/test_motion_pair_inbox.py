"""Owner-exported still and clip names in the local ShotDeck inbox."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.shotdeck import inbox_files, initialize_private_feed, private_feed
from media_fixtures import JPEG, deck


class MotionPairInboxTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.catalog = Catalog(Path(workspace.name))
        initialize_private_feed(self.catalog)
        self.folder = self.catalog.shotdeck_inbox_path()
        self.photo = self.folder / "L'été_2026_ID88TEST.JPEG"
        self.clip = self.photo.with_suffix(".MP4")

    def test_standalone_and_ambiguous_names_are_ignored(self):
        self.clip.write_bytes(b"unpaired")
        for stem in ("Film", "Film_123", "Film_lower123", "Film_AB12CD34 (1)", ".Hidden_AB12CD34"):
            for extension in (".jpg", ".mp4"):
                (self.folder / (stem + extension)).write_bytes(b"unrelated")
        self.assertFalse(inbox_files(self.folder)[1])
        self.photo.write_bytes(JPEG)
        self.assertEqual(list(inbox_files(self.folder)[1]), [self.clip.name])
        self.photo.with_suffix(".jpg").write_bytes(JPEG)
        self.assertFalse(inbox_files(self.folder)[1])

    def test_explicit_clip_metadata_takes_precedence_even_if_invalid(self):
        self.clip.write_bytes(b"mp4")
        self.photo.write_bytes(JPEG)
        self.clip.with_name(self.clip.name + ".metadata.json").write_text("broken")
        result = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
        self.assertEqual(result["retrying"], 1)
        self.assertIn("sidecar", result["last_error"])
        self.assertFalse(self.catalog.count())

    def test_incomplete_pair_retries_on_replacement_and_never_blocks_a_deck(self):
        self.photo.write_bytes(b"still copying")
        self.clip.write_bytes(b"video")
        (self.folder / "Other.zip").write_bytes(deck(("frame.jpg", JPEG)).getvalue())
        result = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
        self.assertEqual((result["processed"], result["retrying"], result["imported"]), (1, 1, 1))
        self.assertIn("JPEG", result["last_error"])
        self.assertEqual(self.catalog.sync(inbox_only=True)["shotdeck_inbox"]["attempted"], 0)
        self.photo.write_bytes(JPEG)
        with patch("director.pair_match.verify_motion_pair", side_effect=ValueError("No matching frame")):
            result = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
        self.assertEqual((result["attempted"], result["retrying"]), (1, 1))
        self.assertIn("No matching frame", result["last_error"])
        self.assertEqual(self.catalog.count(), 1)

    def test_sidecar_arriving_after_decode_prevents_pair_import(self):
        self.photo.write_bytes(JPEG)
        self.clip.write_bytes(b"video")
        def add_metadata(*args):
            self.clip.with_name(self.clip.name + ".metadata.json").write_text("{}")
        with patch("director.pair_match.verify_motion_pair", side_effect=add_metadata):
            result = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
        self.assertIn("Metadata arrived", result["last_error"])
        self.assertEqual(self.catalog.count(), 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires the local movie renderer")
    def test_real_pair_late_arrival_replay_and_wrong_replacement(self):
        def render(*args):
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=20)
        render("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=1", "-c:v", "libx264", str(self.clip))
        self.assertNotIn("shotdeck_inbox", self.catalog.sync(due_only=True))
        render("-ss", "0.5", "-i", str(self.clip), "-frames:v", "1", "-q:v", "2", str(self.photo))
        original = self.photo.read_bytes(), self.clip.read_bytes()
        result = self.catalog.sync(due_only=True)["shotdeck_inbox"]
        self.assertFalse(result["last_error"], result["last_error"])
        self.assertEqual((result["imported"], result["processed_pairs"], result["imported_clips"],
                          result["imported_decks"], result["imported_pairs"]), (1, 1, 1, 0, 1))
        shot, = private_feed(self.catalog, {})["shots"]
        self.assertEqual((shot["film"], shot["shotdeck_id"]), ("L'été_2026", "ID88TEST"))
        self.assertEqual(self.catalog.media_path(shot["id"]).read_bytes(), original[0])
        desk = Desk(self.catalog.data_dir, self.catalog)
        match, = desk.matched_clips(shot["id"])
        self.assertEqual(desk.file(match["url"]).read_bytes(), original[1])
        self.assertEqual(self.catalog.count(), 2)
        self.catalog.update_shot(shot["id"], {"shot_size": "Close-up", "title": "My edit"})
        self.assertEqual(self.catalog.sync(inbox_only=True)["shotdeck_inbox"]["attempted"], 0)
        render("-f", "lavfi", "-i", "color=blue:size=320x180:rate=24:duration=1", "-c:v", "libx264", str(self.clip))
        self.assertEqual(self.catalog.sync(due_only=True)["status"], "partial")
        self.assertEqual(desk.file(match["url"]).read_bytes(), original[1])
        self.clip.write_bytes(original[1])
        retry = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
        self.assertEqual((retry["imported"], retry["retrying"], retry["processed_pairs"]), (0, 0, 1))
        self.assertEqual(self.catalog.get(shot["id"])["title"], "Close-up · My edit")
        self.assertEqual(self.catalog.count(), 2)
        self.assertEqual(len(desk.matched_clips(shot["id"])), 1)
