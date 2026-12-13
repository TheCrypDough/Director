"""Individual, checksum-bound ShotDeck JPEGs in the local reference inbox."""

import errno
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from director.catalog import Catalog
from director.reference_privacy import is_private_shotdeck_reference
from director.shotdeck import REFERENCE_RIGHTS, inbox_status, initialize_private_feed, private_feed
from media_fixtures import JPEG, PATTERN_JPEG, PNG, deck


class JpegInboxTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.catalog = Catalog(Path(workspace.name))
        initialize_private_feed(self.catalog)
        self.folder = self.catalog.shotdeck_inbox_path()

    def process(self):
        return self.catalog.sync(inbox_only=True)["shotdeck_inbox"]

    def metadata(self, photo, *, image=JPEG, shot_id="AB12CD34", **labels):
        sidecar = photo.with_name(photo.name + ".metadata.json")
        sidecar.write_text(json.dumps({"original_sha256": hashlib.sha256(image).hexdigest().upper(),
                                       "source_url": f"https://shotdeck.com/shots?shotId={shot_id}",
                                       **labels}), encoding="utf-8")
        return sidecar

    def test_verified_standalone_exports_keep_exact_bytes_labels_and_private_provenance(self):
        photo = self.folder / "L'été_AB12CD34.JPG"
        photo.write_bytes(JPEG)
        second = self.folder / "Browser download.jpeg"
        second_sidecar = self.metadata(second, image=PATTERN_JPEG, shot_id="EfGh1234")
        self.assertEqual(self.process()["attempted"], 0)

        second.write_bytes(PATTERN_JPEG)
        sidecar = self.metadata(photo, shotdeck_id="AB12CD34", title="Passengers", film="The Annex", year=2026,
                                media_type="movie", shot_size="MCU", shot_type=["Two-shot"], tags=["Glass"],
                                colors=["Cyan"], source_timecode="00:02:45:18", source_timecode_fps=24,
                                camera="Studio camera", lens="35 mm", aspect_ratio="1.85:1", description="Wet road",
                                lighting="Window light", camera_angle="Low angle", movement="Tracking")
        original_sidecar = sidecar.read_bytes()
        result = self.catalog.sync(due_only=True)
        self.assertEqual(result["imported"], 2)
        inbox = result["shotdeck_inbox"]
        self.assertEqual((inbox["processed_jpegs"], inbox["imported_jpegs"], inbox["enriched"],
                          inbox["processed"], inbox["imported_decks"], inbox["retrying"]), (2, 2, 0, 0, 0, 0))
        shots = {shot["shotdeck_id"]: self.catalog.get(shot["id"]) for shot in private_feed(self.catalog, {})["shots"]}
        self.assertEqual(set(shots), {"AB12CD34", "EfGh1234"})
        still = shots["AB12CD34"]
        self.assertTrue(is_private_shotdeck_reference(still))
        self.assertEqual(still["license"], REFERENCE_RIGHTS)
        self.assertEqual((still["original_filename"], still["original_sha256"]), (photo.name, hashlib.sha256(JPEG).hexdigest()))
        self.assertEqual(still["original_provenance"]["source_url"], "https://shotdeck.com/shots?shotId=AB12CD34")
        self.assertEqual((still["subject_title"], still["shot_size"], still["shot_type"], still["year"],
                          still["media_type"]), ("Passengers", "Medium close-up", ["Two-shot"], "2026", "Movie"))
        self.assertEqual((still["tags"], still["colors"], still["source_timecode"], still["source_timecode_fps"],
                          still["camera"], still["lens"], still["aspect_ratio"], still["description"], still["lighting"],
                          still["camera_angle"], still["movement"]),
                         (["Glass"], ["Cyan"], "00:02:45:18", 24, "Studio camera", "35 mm", "1.85:1", "Wet road",
                          "Window light", "Low angle", "Tracking"))
        self.assertEqual(self.catalog.media_path(still["id"]).read_bytes(), photo.read_bytes())
        self.assertEqual(self.catalog.media_path(shots["EfGh1234"]["id"]).read_bytes(), second.read_bytes())
        self.assertEqual(sidecar.read_bytes(), original_sidecar)

        reopened = Catalog(self.catalog.data_dir)
        self.assertEqual(inbox_status(reopened)["imported_jpegs"], 2)
        self.assertEqual(reopened.sync(inbox_only=True)["shotdeck_inbox"]["processed_jpegs"], 0)
        second_sidecar.unlink()
        self.assertEqual(reopened.sync(inbox_only=True)["shotdeck_inbox"]["imported_jpegs"], 1)
        self.assertEqual(reopened.count(), 2)

    def test_bad_sidecar_retries_after_repair_and_does_not_block_zip(self):
        photo = self.folder / "Film_AB12CD34.jpg"
        photo.write_bytes(JPEG)
        (self.folder / "Other.zip").write_bytes(deck(("Another frame.jpg", PATTERN_JPEG)).getvalue())
        self.metadata(photo, image=PATTERN_JPEG)
        wrong = self.process()
        self.assertEqual((wrong["processed_jpegs"], wrong["processed"], wrong["retrying"], wrong["imported"]), (0, 1, 1, 1))
        self.assertIn("matching SHA-256", wrong["last_error"])
        self.assertEqual(self.process()["attempted"], 0)

        self.metadata(photo, shot_id="ZZ99ZZ99", title="Wrong named identity")
        self.assertIn("original JPEG filename", self.process()["last_error"])
        self.metadata(photo, shotdeck_id="ZZ99ZZ99")
        self.assertIn("matching shot ID", self.process()["last_error"])
        self.metadata(photo, title="Corrected input")
        result = self.process()
        self.assertEqual((result["processed_jpegs"], result["imported_jpegs"], result["imported"], result["retrying"]),
                         (1, 1, 1, 0))

    def test_standalone_png_is_ignored_even_with_verifiable_metadata(self):
        photo = self.folder / "Film_AB12CD34.png"
        photo.write_bytes(PNG)
        self.metadata(photo, image=PNG)
        result = self.process()
        self.assertEqual((result["attempted"], result["imported"], result["retrying"]), (0, 0, 0))
        self.assertEqual(self.catalog.count(), 0)

    def test_matching_bytes_enrich_existing_shot_and_keep_reviewed_fields(self):
        (self.folder / "First.zip").write_bytes(deck(("Frame.jpg", JPEG)).getvalue())
        self.assertEqual(self.process()["imported"], 1)
        frame, = private_feed(self.catalog, {})["shots"]
        sid = frame["id"]
        self.catalog.update_shot(sid, {"subject_title": "My title", "shot_size": "Wide shot", "film": "My film"})
        photo = self.folder / "Frame.jpeg"
        photo.write_bytes(JPEG)
        self.metadata(photo, title="Provider title", shot_size="Close-up", film="Provider film")
        result = self.process()
        self.assertEqual((result["processed_jpegs"], result["imported"], result["enriched"]), (1, 0, 1))
        shot = self.catalog.get(sid)
        self.assertEqual((shot["subject_title"], shot["shot_size"], shot["film"], shot["shotdeck_id"]),
                         ("My title", "Wide shot", "My film", "AB12CD34"))

        self.metadata(photo, shot_id="ZZ99ZZ99")
        self.assertIn("different ShotDeck source", self.process()["last_error"])
        self.assertEqual(self.catalog.get(sid), shot)
        self.assertEqual(self.catalog.count(), 1)

    def test_filename_without_room_for_a_sidecar_does_not_block_other_arrivals(self):
        photo = self.folder / "Orphan.jpg"
        photo.write_bytes(JPEG)
        (self.folder / "Other.zip").write_bytes(deck(("Another frame.jpg", PATTERN_JPEG)).getvalue())
        lstat = Path.lstat

        def long_sidecar(path):
            if path.name == "Orphan.jpg.metadata.json":
                raise OSError(errno.ENAMETOOLONG, "File name too long")
            return lstat(path)

        with patch.object(Path, "lstat", long_sidecar):
            result = self.process()
        self.assertEqual((result["imported"], result["processed"], result["retrying"]), (1, 1, 0))
        self.assertFalse(result["last_error"])

    def test_sidecar_modified_during_store_rolls_back_jpeg_and_retries(self):
        photo = self.folder / "Frame.jpg"
        photo.write_bytes(JPEG)
        sidecar = self.metadata(photo)
        store = self.catalog._store

        def change_after_storing(*args, **kwargs):
            shot = store(*args, **kwargs)
            with sidecar.open("ab") as stream:
                stream.write(b"\n")
            return shot

        with patch.object(self.catalog, "_store", side_effect=change_after_storing):
            failed = self.process()
        self.assertEqual((failed["imported"], failed["processed_jpegs"], failed["retrying"]), (0, 0, 1))
        self.assertIn("unchanged during import", failed["last_error"])
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        self.assertEqual(private_feed(self.catalog, {})["shots"], [])
        self.assertEqual(self.process()["imported"], 1)

    def test_symlinked_jpeg_or_sidecar_cannot_authorize_an_import(self):
        original = self.catalog.data_dir / "Outside inbox.jpg"
        original.write_bytes(JPEG)
        linked_photo = self.folder / "Linked.jpg"
        real_photo = self.folder / "Local.jpeg"
        real_photo.write_bytes(JPEG)
        outside_sidecar = self.metadata(original)
        try:
            linked_photo.symlink_to(original)
            real_photo.with_name(real_photo.name + ".metadata.json").symlink_to(outside_sidecar)
        except OSError as error:
            self.skipTest(f"Symbolic links unavailable: {error}")
        self.metadata(linked_photo)
        result = self.process()
        self.assertEqual((result["attempted"], result["retrying"], result["imported"]), (1, 1, 0))
        self.assertIn("regular local file", result["last_error"])
        self.assertEqual(self.catalog.count(), 0)
