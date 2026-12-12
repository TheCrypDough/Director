import base64
import hashlib
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.framing import XMP_APP1
from director.pair_import import import_motion_pair
from media_fixtures import JPEG, PATTERN_JPEG


CODE = "EXACT123"
FILM = "The Sample Film"
URL = f"https://shotdeck.com/shots?shotId={CODE}"
CLIP = b"\x00\x00\x00\x18ftypfixture clip bytes"
OTHER_CLIP = b"\x00\x00\x00\x18ftypdifferent clip bytes"


class PairImportTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(self.enterContext(TemporaryDirectory()))
        self.desk = Desk(self.catalog.data_dir, self.catalog)
        self.decode = self.enterContext(patch.object(Desk, "ffmpeg", side_effect=self.fake_ffmpeg))

    @staticmethod
    def fake_ffmpeg(args, **_options):
        if args[-1] != "-":
            Path(args[-1]).write_bytes(PATTERN_JPEG)

    @staticmethod
    def receipt(db):
        db.execute("INSERT OR REPLACE INTO shotdeck_inbox VALUES ('pair.mp4','fixture',0,0,0,'')")

    def import_pair(self, **overrides):
        options = dict(jpeg=JPEG, mp4=CLIP, filename="pair.jpg", film=FILM, code=CODE, complete=self.receipt)
        return import_motion_pair(self.catalog, **dict(options, **overrides))

    def import_still(self, **overrides):
        payload = dict(image_base64=base64.b64encode(JPEG).decode(), provenance_kind="shotdeck_reference",
                       title="Earlier caption", shot_type=["Behind the Door"], shot_size="Close-Up")
        return self.catalog.import_shot(dict(payload, **overrides))

    def test_originals_are_preserved_and_reimport_keeps_annotations(self):
        self.assertEqual(self.import_pair(), {"imported": 1, "enriched": 0})
        still_id = "shot-" + hashlib.sha256(JPEG).hexdigest()[:20]
        still = self.catalog.get(still_id)
        clip_ref, = self.desk.matched_clips(still_id)
        clip = self.catalog.get(clip_ref["id"])
        self.assertEqual(self.catalog.shotdeck_count(), 1)
        self.assertEqual(still["original_filename"], "pair.jpg")
        self.assertEqual(still["shotdeck_id"], CODE)
        self.assertTrue(clip["private_shotdeck_reference"])
        for shot in (still, clip):
            self.assertEqual(shot["title"], FILM)
            self.assertEqual(shot["film"], FILM)
            self.assertEqual(shot["source_url"], URL)
            self.assertEqual(shot["original_provenance"]["source_url"], URL)
            self.assertEqual(shot["shot_type"], [])
            self.assertEqual(shot["shot_size"], "")
        self.assertEqual(self.catalog.media_path(still_id).read_bytes(), JPEG)
        self.assertEqual(self.desk.clip_path(clip["id"]).read_bytes(), CLIP)
        with self.catalog._db() as db:
            signature, = db.execute("SELECT signature FROM shotdeck_inbox WHERE name='pair.mp4'").fetchone()
        self.assertEqual(signature, "fixture")

        for shot in (still, clip):
            self.catalog.update_shot(shot["id"], {"title": "My caption", "tags": ["My label"],
                                                  "description": "My notes", "shot_type": ["Overhead"]})
        self.assertEqual(self.import_pair(), {"imported": 0, "enriched": 0})
        for shot in (still, clip):
            retained = self.catalog.get(shot["id"])
            self.assertEqual((retained["title"], retained["description"]), ("My caption", "My notes"))
            self.assertEqual((retained["tags"], retained["shot_type"]), (["My label"], ["Overhead"]))
        self.assertEqual(self.catalog.count(), 2)
        self.assertEqual(list(self.desk.dir.iterdir()), [self.desk.clip_path(clip["id"])])

    def test_replaying_original_keeps_existing_trim_with_same_source(self):
        self.import_pair()
        still_id = "shot-" + hashlib.sha256(JPEG).hexdigest()[:20]
        original, = self.desk.matched_clips(still_id)
        self.desk.import_clip_bytes({"title": "Shorter edit", "source_url": URL,
                                     "source_name": "ShotDeck official motion export + private comparison edit"},
                                    OTHER_CLIP)
        before = self.desk.matched_clips(still_id)
        self.assertEqual(len(before), 2)
        self.assertEqual(before[0], original)
        self.assertEqual(self.import_pair(), {"imported": 0, "enriched": 0})
        self.assertEqual(self.desk.matched_clips(still_id), before)
        self.assertEqual(self.catalog.count(), 3)

    def test_existing_still_and_desk_movie_receive_missing_source_and_film(self):
        still = self.import_still()
        clip = self.desk.import_clip_bytes({"title": "Earlier motion caption", "source_url": "https://example.com/"},
                                           CLIP)
        self.assertEqual(self.import_pair(), {"imported": 0, "enriched": 1})
        saved = self.catalog.get(still["id"])
        self.assertEqual((saved["source_url"], saved["film"], saved["subject_title"]), (URL, FILM, "Earlier caption"))
        self.assertEqual(saved["shot_type"], ["Behind the Door"])
        self.assertEqual(saved["shot_size"], "Close-Up")
        saved_motion = self.catalog.get(clip["id"])
        self.assertEqual((saved_motion["source_url"], saved_motion["film"], saved_motion["title"]),
                         (URL, FILM, "Earlier motion caption"))
        self.assertEqual(saved_motion["prior_provenance"]["source_url"], "https://example.com/")
        self.assertEqual(self.desk.matched_clips(still["id"])[0]["id"], clip["id"])

    def test_explicit_jpeg_framing_is_preserved_with_uppercase_extension(self):
        xmp = XMP_APP1 + (b'<meta xmlns:video="http://ns.adobe.com/xmp/1.0/DynamicMedia/" '
                          b'video:shotSize="Medium Close Up"/>')
        jpeg = JPEG[:2] + b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp + JPEG[2:]
        self.assertEqual(self.import_pair(jpeg=jpeg, filename="PAIR.JPEG"), {"imported": 1, "enriched": 0})
        still_id = "shot-" + hashlib.sha256(jpeg).hexdigest()[:20]
        still = self.catalog.get(still_id)
        self.assertEqual(still["shot_size"], "Medium close-up")
        self.assertEqual(still["original_filename"], "PAIR.JPEG")
        self.assertEqual(self.catalog.media_path(still_id).read_bytes(), jpeg)
        clip_ref, = self.desk.matched_clips(still_id)
        self.assertEqual(self.catalog.get(clip_ref["id"])["shot_size"], "")

    def test_reuses_retained_shotdeck_source_without_erasing_original_provider(self):
        original = self.desk.import_clip_bytes({"source_url": "https://example.com/rights"}, CLIP)
        with self.catalog._db() as db:
            row = json.loads(db.execute("SELECT payload FROM shots WHERE id=?", (original["id"],)).fetchone()[0])
            row["prior_provenance"] = {"source_name": "ShotDeck", "source_url": URL.replace(CODE, "%45" + CODE[1:])}
            db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(row), original["id"]))
        self.assertEqual(self.import_pair(), {"imported": 1, "enriched": 0})
        clip = self.catalog.get(original["id"])
        self.assertEqual(clip["original_provenance"], original["original_provenance"])
        self.assertEqual(clip["prior_provenance"]["source_url"], URL)
        self.assertEqual(clip["source_url"], URL)

    def test_conflicting_legacy_provenance_aborts_without_overwriting_it(self):
        original = self.desk.import_clip_bytes({"source_url": "https://example.com/rights"}, CLIP)
        with self.catalog._db() as db:
            row = json.loads(db.execute("SELECT payload FROM shots WHERE id=?", (original["id"],)).fetchone()[0])
            row["prior_provenance"] = {"source_name": "Previous provider", "source_url": "https://example.org/video"}
            db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(row), original["id"]))
        with self.assertRaisesRegex(ValueError, "overwrite existing provider provenance"):
            self.import_pair()
        self.assertEqual(self.catalog.get(original["id"]), row)
        self.assertEqual(self.catalog.shotdeck_count(), 0)

    def test_failed_receipt_or_index_flush_rolls_back_both_files_and_records(self):
        def changed_source(db):
            self.receipt(db)
            self.assertEqual(db.execute("SELECT count(*) FROM shots").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(*) FROM desk.clips").fetchone(), (1,))
            raise ValueError("Source changed")

        with self.assertRaisesRegex(ValueError, "Source changed"):
            self.import_pair(complete=changed_source)
        with patch("director.catalog.browse_index.flush", side_effect=sqlite3.OperationalError("Index failed")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "Index failed"):
                self.import_pair()
        self.assertEqual(self.catalog.count(), 0)
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        self.assertEqual(list(self.desk.dir.iterdir()), [])
        self.assertEqual(self.desk.handle("GET", "/api/desk/state", {})["clips"], {})
        with self.catalog._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM shotdeck_inbox").fetchone(), (0,))

    def test_existing_still_and_clip_identities_cannot_be_reassigned(self):
        self.import_pair()
        with self.assertRaisesRegex(ValueError, "different JPEG"):
            self.import_pair(jpeg=PATTERN_JPEG)
        with self.assertRaisesRegex(ValueError, "different ShotDeck source"):
            self.import_pair(code="OTHER123")
        with self.assertRaisesRegex(ValueError, "different motion clip"):
            self.import_pair(mp4=OTHER_CLIP)
        self.assertEqual(self.catalog.count(), 2)
        self.assertEqual(len(list(self.desk.dir.iterdir())), 1)
        self.assertEqual(len(list(self.catalog.media_dir.iterdir())), 2)

    def test_different_source_for_existing_movie_rolls_back_new_still(self):
        original = self.desk.import_clip_bytes({"source_url": "https://shotdeck.com/shots?shotId=OTHER123"}, CLIP)
        with self.assertRaisesRegex(ValueError, "different ShotDeck source"):
            self.import_pair()
        self.assertEqual(self.catalog.count(), 1)
        self.assertEqual(self.catalog.shotdeck_count(), 0)
        self.assertEqual(self.catalog.get(original["id"])["source_url"], original["source_url"])

    def test_damaged_saved_still_and_invalid_motion_leave_existing_state_intact(self):
        still = self.import_still()
        original = self.catalog.media_path(still["id"])
        original.write_bytes(JPEG[:-1] + b"\x00")
        with self.assertRaisesRegex(ValueError, "saved JPEG no longer matches"):
            self.import_pair()
        self.decode.side_effect = ValueError("Incomplete MP4")
        with self.assertRaisesRegex(ValueError, "Incomplete MP4"):
            self.import_pair()
        self.assertEqual(self.catalog.count(), 1)
        self.assertEqual(self.catalog.get(still["id"])["source_url"], "https://shotdeck.com/")
        self.assertEqual(original.read_bytes(), JPEG[:-1] + b"\x00")
        self.assertEqual(list(self.desk.dir.iterdir()), [])
