"""Opt-in filename identification for local ShotDeck exports."""

import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.reference_privacy import is_private_shotdeck_reference
from director.shotdeck import initialize_private_feed, private_feed, receive_reference_jpeg
from media_fixtures import JPEG, PATTERN_JPEG, deck


class OriginalInboxTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(Path(self.enterContext(tempfile.TemporaryDirectory())))
        initialize_private_feed(self.catalog)
        self.folder = self.catalog.shotdeck_inbox_path()
        self.photo = self.folder / "L'été_AB12CD34.JPEG"
        self.clip = self.photo.with_suffix(".MP4")

    def test_invalid_jpeg_names_consume_only_the_bounded_upload(self):
        for query in ([("filename", "unlinked.jpg")],
                      [("filename", self.photo.name), ("filename", self.photo.name)],
                      [("filename", self.photo.name), ("unexpected", "value")]):
            with self.subTest(query=query):
                stream = io.BytesIO(JPEG + b"next")
                with self.assertRaisesRegex(ValueError, "filename"):
                    receive_reference_jpeg(self.catalog, stream, len(JPEG), query)
                self.assertEqual(stream.read(), b"next")
        self.assertEqual(self.catalog.count(), 0)

    def test_invalid_jpeg_lengths_do_not_read_an_unbounded_body(self):
        for size in (-1, 0, 16 * 1024 * 1024 + 1):
            with self.subTest(size=size):
                stream = io.BytesIO(JPEG)
                with self.assertRaisesRegex(ValueError, "16 MiB"):
                    receive_reference_jpeg(self.catalog, stream, size, {"filename": self.photo.name})
                self.assertEqual(stream.tell(), 0)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            receive_reference_jpeg(self.catalog, io.BytesIO(JPEG), len(JPEG) + 1, {"filename": self.photo.name})
        self.assertEqual(self.catalog.count(), 0)

    def preference(self, enabled):
        status = self.catalog.source_status()["shotdeck_inbox"]
        self.catalog.configure_inbox({"folder_token": status["folder_token"], "filename_imports": enabled})

    def refresh(self, *, manual=True):
        return self.catalog.sync(inbox_only=manual, due_only=not manual)["shotdeck_inbox"]

    def test_exact_still_import_requires_consent_and_replays_without_overwriting_edits(self):
        self.photo.write_bytes(JPEG)
        (self.folder / "Movie_CD34EF56 (1).jpg").write_bytes(PATTERN_JPEG)
        self.assertEqual(self.refresh()["attempted"], 0)
        self.assertNotIn("filename_imports", self.catalog.source_status()["shotdeck_inbox"])
        self.preference(True)
        receipt = self.refresh(manual=False)
        self.assertTrue(receipt["filename_imports"])
        self.assertEqual((receipt["imported"], receipt["processed_jpegs"], receipt["imported_jpegs"]), (1, 1, 1))
        shot, = private_feed(self.catalog, {})["shots"]
        saved = self.catalog.get(shot["id"])
        self.assertTrue(is_private_shotdeck_reference(saved))
        self.assertEqual((saved["film"], saved["original_filename"], saved["original_sha256"]),
                         ("L'été", self.photo.name, hashlib.sha256(JPEG).hexdigest()))
        self.assertEqual(saved["source_url"], "https://shotdeck.com/shots?shotId=AB12CD34")
        self.assertEqual(self.catalog.media_path(shot["id"]).read_bytes(), self.photo.read_bytes())
        self.catalog.update_shot(shot["id"], {"film": "My film", "title": "My title"})
        self.assertEqual(self.refresh()["attempted"], 0)
        self.preference(False)
        self.assertEqual(self.refresh()["attempted"], 0)
        self.preference(True)
        self.assertEqual(self.refresh()["imported"], 0)
        edited = self.catalog.get(shot["id"])
        self.assertEqual((edited["film"], edited["title"]), ("My film", "My title"))

    def test_competing_exact_names_are_ambiguous_and_explicit_metadata_has_precedence(self):
        self.preference(True)
        self.photo.write_bytes(JPEG)
        variant = self.folder / "Alternate title_AB12CD34.jpg"
        variant.write_bytes(PATTERN_JPEG)
        self.assertEqual(self.refresh()["attempted"], 0)

        sidecar = self.photo.with_name(self.photo.name + ".metadata.json")
        sidecar.write_text("broken", encoding="utf-8")
        failure = self.refresh()
        self.assertEqual((failure["attempted"], failure["retrying"], failure["imported"]), (1, 1, 0))
        self.assertIn("sidecar", failure["last_error"])

        sidecar.write_text(json.dumps({"original_sha256": hashlib.sha256(JPEG).hexdigest(),
                                       "source_url": "https://shotdeck.com/shots?shotId=AB12CD34",
                                       "film": "Explicit film"}), encoding="utf-8")
        self.assertEqual(self.refresh()["imported"], 1)
        shot, = private_feed(self.catalog, {})["shots"]
        self.assertEqual(shot["film"], "Explicit film")

        self.photo.unlink()
        second = self.refresh()
        self.assertEqual((second["attempted"], second["retrying"], second["imported"]), (1, 1, 0))
        self.assertIn("different JPEG already uses this ShotDeck shot ID", second["last_error"])
        self.assertTrue(variant.exists())

    def test_metadata_arriving_during_filename_import_rolls_back_still_and_receipt(self):
        self.preference(True)
        self.photo.write_bytes(JPEG)
        sidecar = self.photo.with_name(self.photo.name + ".metadata.json")
        store = self.catalog._store

        def arrive_during_store(*args, **kwargs):
            stored = store(*args, **kwargs)
            sidecar.write_text(json.dumps({"original_sha256": hashlib.sha256(JPEG).hexdigest(),
                                           "source_url": "https://shotdeck.com/shots?shotId=AB12CD34",
                                           "film": "Late metadata"}), encoding="utf-8")
            return stored

        with patch.object(self.catalog, "_store", side_effect=arrive_during_store):
            failure = self.refresh()
        self.assertIn("Metadata arrived", failure["last_error"])
        self.assertEqual((failure["imported"], failure["retrying"], self.catalog.count()), (0, 1, 0))
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        self.assertEqual(self.refresh()["imported"], 1)
        shot, = private_feed(self.catalog, {})["shots"]
        self.assertEqual(shot["film"], "Late metadata")

    def test_still_waiting_clips_do_not_starve_the_background_scan(self):
        self.preference(True)
        for index in range(4):
            (self.folder / f"First_ORPHAN{index:02}.mp4").write_bytes(b"waiting")
        self.photo.write_bytes(JPEG)
        (self.folder / "Other.zip").write_bytes(deck(("Another still.jpg", PATTERN_JPEG)).getvalue())
        receipt = self.refresh(manual=False)
        self.assertEqual((receipt["attempted"], receipt["queued"], receipt["imported"], receipt["waiting_for_still"],
                          receipt["retrying"]), (2, 0, 2, 4, 0))

    def test_waiting_movie_clears_a_removed_sidecar_failure(self):
        self.preference(True)
        self.clip.write_bytes(b"waiting")
        sidecar = self.clip.with_name(self.clip.name + ".metadata.json")
        sidecar.write_text("broken", encoding="utf-8")
        self.assertEqual(self.refresh()["retrying"], 1)
        sidecar.unlink()
        waiting = self.refresh()
        self.assertEqual((waiting["attempted"], waiting["waiting_for_still"], waiting["retrying"]), (0, 1, 0))
        self.assertFalse(waiting["last_error"])

    def make_motion_fixture(self):
        def render(*args):
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=20)

        movie = self.catalog.data_dir / "fixture.mp4"
        still = self.catalog.data_dir / "fixture.jpg"
        render("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=1", "-c:v", "libx264", str(movie))
        render("-ss", "0.5", "-i", str(movie), "-frames:v", "1", "-q:v", "2", str(still))
        return still.read_bytes(), movie.read_bytes()

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires the local movie renderer")
    def test_later_sibling_clip_pairs_with_already_imported_inbox_still(self):
        self.preference(True)
        still, movie = self.make_motion_fixture()
        self.photo.write_bytes(still)
        self.assertEqual(self.refresh()["processed_jpegs"], 1)
        self.clip.write_bytes(movie)
        receipt = self.refresh()
        self.assertEqual((receipt["processed_pairs"], receipt["imported"], receipt["imported_clips"],
                          receipt["retrying"]), (1, 0, 1, 0))
        shot, = private_feed(self.catalog, {})["shots"]
        desk = Desk(self.catalog.data_dir, self.catalog)
        match, = desk.matched_clips(shot["id"])
        self.assertEqual(desk.file(match["url"]).read_bytes(), movie)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires the local movie renderer")
    def test_explicit_jpeg_and_later_clip_can_use_different_title_prefixes(self):
        self.preference(True)
        still, movie = self.make_motion_fixture()
        alternate = self.folder / "Alternate display title_AB12CD34.mp4"
        alternate.write_bytes(movie)
        self.assertEqual(self.refresh()["waiting_for_still"], 1)
        self.photo.write_bytes(still)
        self.photo.with_name(self.photo.name + ".metadata.json").write_text(json.dumps({
            "original_sha256": hashlib.sha256(still).hexdigest(),
            "source_url": "https://shotdeck.com/shots?shotId=AB12CD34",
            "shot_size": "Wide shot",
        }), encoding="utf8")
        self.assertEqual(self.refresh()["waiting_for_still"], 1)
        self.assertEqual(self.refresh()["processed_clips"], 1)
        shot, = private_feed(self.catalog, {})["shots"]
        desk = Desk(self.catalog.data_dir, self.catalog)
        match, = desk.matched_clips(shot["id"])
        self.assertEqual(desk.file(match["url"]).read_bytes(), movie)
        self.assertEqual(self.catalog.get(match["id"])["shot_size"], "Wide shot")
        self.assertEqual(self.refresh()["attempted"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires the local movie renderer")
    def test_bare_sibling_movie_waits_for_successful_current_jpeg_sidecar(self):
        self.preference(True)
        still, movie = self.make_motion_fixture()
        sidecar = self.photo.with_name(self.photo.name + ".metadata.json")
        metadata = json.dumps({"original_sha256": hashlib.sha256(still).hexdigest(),
                               "source_url": "https://shotdeck.com/shots?shotId=AB12CD34",
                               "film": "Explicit film"})
        self.photo.write_bytes(still)
        self.clip.write_bytes(movie)
        sidecar.write_text(metadata, encoding="utf-8")
        first = self.refresh()
        self.assertEqual((first["processed_jpegs"], first["processed_clips"], first["waiting_for_still"]), (1, 0, 1))
        shot, = private_feed(self.catalog, {})["shots"]
        self.assertEqual(shot["film"], "Explicit film")

        sidecar.write_text("broken", encoding="utf-8")
        wrong = self.refresh()
        self.assertEqual((wrong["retrying"], wrong["processed_clips"], wrong["waiting_for_still"]), (1, 0, 1))
        sidecar.write_text(metadata, encoding="utf-8")
        self.assertEqual(self.refresh()["processed_jpegs"], 1)
        processed = self.refresh()
        self.assertEqual((processed["processed_clips"], processed["imported_clips"], processed["retrying"]), (1, 1, 0))
        self.assertNotIn("processed_pairs", processed)
        desk = Desk(self.catalog.data_dir, self.catalog)
        match, = desk.matched_clips(shot["id"])
        self.assertEqual(desk.file(match["url"]).read_bytes(), movie)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires the local movie renderer")
    def test_standalone_movie_waits_for_active_library_still_then_links_exact_bytes(self):
        self.preference(True)
        still, movie = self.make_motion_fixture()
        self.clip.write_bytes(movie)
        first = self.refresh()
        self.assertEqual((first["attempted"], first["queued"], first["retrying"], first["waiting_for_still"]),
                         (0, 0, 0, 1))

        sid, = receive_reference_jpeg(self.catalog, io.BytesIO(still), len(still), {"filename": self.photo.name})["ids"]
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [sid]})
        self.assertEqual(self.refresh()["waiting_for_still"], 1)
        self.catalog.set_shot_lifecycle({"action": "restore", "ids": [sid]})
        receipt = self.refresh()
        self.assertEqual((receipt["attempted"], receipt["processed_clips"], receipt["imported_clips"],
                          receipt["imported"], receipt["retrying"]), (1, 1, 1, 0, 0))
        self.assertNotIn("waiting_for_still", receipt)
        desk = Desk(self.catalog.data_dir, self.catalog)
        match, = desk.matched_clips(sid)
        self.assertEqual(desk.file(match["url"]).read_bytes(), movie)
        self.assertTrue(is_private_shotdeck_reference(self.catalog.get(match["id"])))
        self.assertEqual(self.refresh()["attempted"], 0)
