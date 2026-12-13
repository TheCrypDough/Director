"""Manual attachment is one-to-one and preserves reviewed deck originals."""
import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from director.catalog import Catalog
from director.shotdeck import import_deck, initialize_private_feed, private_feed
from media_fixtures import JPEG, PATTERN_JPEG, PNG, deck


class AttachShotLink(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.catalog = Catalog(Path(folder.name))
        initialize_private_feed(self.catalog)
        self.ids = import_deck(self.catalog, deck(("Film.jpg", JPEG), ("Film-2.jpg", PATTERN_JPEG)))["ids"]
        self.payload = dict(id=self.ids[0], original_sha256=sha256(JPEG).hexdigest(), confirmed=True,
                            source_url="https://shotdeck.com/shots?shotId=XY12zQ34")

    def test_match_survives_restart_and_deck_reimport(self):
        edited = self.catalog.update_shot(self.ids[0], dict(title="Cabin", shot_size="Wide shot"))
        revision = self.catalog.shotdeck_status()
        shot = self.catalog.attach_shot_link(self.payload)
        self.assertEqual(shot["shotdeck_id"], "XY12zQ34")
        self.assertEqual(shot["original_provenance"]["source_url"], self.payload["source_url"])
        for field in ("title", "id", "shot_size", "metadata_edited_at", "license", "original_filename"):
            self.assertEqual(edited[field], shot[field])
        self.assertNotEqual(self.catalog.shotdeck_status(), revision)
        self.assertEqual(self.catalog.attach_shot_link(self.payload), shot)
        again = Catalog(self.catalog.db_path.parent)
        self.assertEqual(import_deck(again, deck(("Other name.jpg", JPEG)))["imported"], 0)
        self.assertEqual(again.get(shot["id"])["source_url"], shot["source_url"])
        self.assertIn(shot["source_url"], [s.get("source_url") for s in private_feed(again, {})["shots"]])
        self.assertEqual(again.media_path(shot["id"]).read_bytes(), JPEG)
        with self.assertRaisesRegex(ValueError, "different"):
            again.attach_shot_link(dict(self.payload, source_url=self.payload["source_url"] + "A"))

    def test_require_review_and_an_active_original_with_unchanged_bytes(self):
        for bad in (dict(confirmed=1), dict(confirmed=False), dict(source_url="https://shotdeck.com/"),
                    dict(source_url="https://example.com/"), dict(original_sha256="0"*64), dict(other="x")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.catalog.attach_shot_link(dict(self.payload, **bad))
        sid = self.ids[0]
        self.catalog.set_shot_lifecycle(dict(action="archive", ids=[sid]))
        with self.assertRaises(ValueError):
            self.catalog.attach_shot_link(self.payload)
        self.catalog.set_shot_lifecycle(dict(action="restore", ids=[sid]))
        self.catalog.media_path(sid).write_bytes(PATTERN_JPEG)
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            self.catalog.attach_shot_link(self.payload)
        self.assertFalse(self.catalog.get(sid).get("shotdeck_id"))

    def test_personal_image_is_not_reclassified(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Catalog(Path(tmp))
            shot = other.import_shot(dict(title="Personal", image_base64=base64.b64encode(JPEG).decode()))
            with self.assertRaisesRegex(ValueError, "original ShotDeck"):
                other.attach_shot_link(dict(self.payload, id=shot["id"]))

    def test_png_attachment_binds_the_exact_original_bytes(self):
        sid, = import_deck(self.catalog, deck(("Frame.png", PNG)))["ids"]
        payload = dict(self.payload, id=sid, original_sha256=sha256(PNG).hexdigest())
        media = self.catalog.media_path(sid)
        media.write_bytes(PNG[:-1])
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            self.catalog.attach_shot_link(payload)
        self.assertFalse(self.catalog.get(sid).get("shotdeck_id"))
        media.write_bytes(PNG)
        shot = self.catalog.attach_shot_link(payload)
        self.assertEqual((shot["shotdeck_id"], shot["source_url"]), ("XY12zQ34", payload["source_url"]))
        self.assertEqual(media.read_bytes(), PNG)

    def test_overlapping_attachments_to_two_stills_have_only_one_winner(self):
        second = dict(self.payload, id=self.ids[1], original_sha256=sha256(PATTERN_JPEG).hexdigest())
        def attempt(p):
            try:
                Catalog(self.catalog.db_path.parent).attach_shot_link(p)
                return True
            except ValueError as error:
                self.assertIn("another still", str(error))
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, [self.payload, second])), 1)
        self.assertEqual(sum(bool(self.catalog.get(sid).get("shotdeck_id")) for sid in self.ids), 1)
