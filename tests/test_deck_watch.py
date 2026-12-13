import io
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from director import deck_watch, shotdeck
from director.catalog import Catalog
from media_fixtures import JPEG, PATTERN_JPEG, PNG, deck


DECK = "1234567~1700000000_abcdef12_Test_Deck.zip"
BROWSER_COPY = DECK.removesuffix(".zip") + " (1).zip"
NAMED_DECK = "Night Drive — Street Lights.zip"
FRAME = "01 - Fixture Film.jpg"
TWO_FRAMES = ((FRAME, JPEG), ("02 - Fixture Film.PNG", PNG))


class DeckWatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.downloads = self.root / "Chosen deck downloads"
        self.downloads.mkdir()
        self.catalog = Catalog(self.root / "workspace")

    def write(self, name, *items):
        archive = self.downloads / name
        archive.write_bytes(deck(*items).getvalue())
        return archive

    def test_opt_in_filters_before_opening_and_deduplicates_browser_copies(self):
        first = self.write(DECK, *TWO_FRAMES)
        second = self.write(BROWSER_COPY, *TWO_FRAMES)
        self.write("personal-photo-backup.zip", *TWO_FRAMES)
        self.write(DECK + ".crdownload", *TWO_FRAMES)
        self.write(DECK.replace("abcdef12", "abcdex12"), *TWO_FRAMES)
        (self.downloads / "Personal picture.jpg").write_bytes(PATTERN_JPEG)
        originals = {path.name: (path.read_bytes(), shotdeck.file_signature(path.stat()))
                     for path in self.downloads.iterdir()}
        with patch.object(deck_watch.os, "scandir", side_effect=AssertionError("Scanned while disabled")):
            self.assertFalse(deck_watch.refresh(self.catalog)["enabled"])

        selected = deck_watch.configure(self.catalog, self.downloads)
        self.assertEqual(selected["folder_name"], self.downloads.name)
        self.assertNotIn(str(self.root), str(selected))
        with patch.object(shotdeck, "inbox_stream", wraps=shotdeck.inbox_stream) as open_archive:
            result = deck_watch.refresh(self.catalog, manual=True)
        self.assertEqual({call.args[0] for call in open_archive.call_args_list}, {first, second})
        self.assertEqual((result["attempted"], result["processed"], result["imported"], result["queued"]), (2, 2, 2, 0))
        self.assertEqual(self.catalog.shotdeck_count(), 2)
        png, = [shot for shot in self.catalog.search({"collection": "shotdeck"})["shots"]
                if shot["original_filename"] == TWO_FRAMES[1][0]]
        self.assertEqual(self.catalog.media_path(png["id"]).read_bytes(), PNG)
        self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)
        self.assertEqual({path.name: (path.read_bytes(), shotdeck.file_signature(path.stat()))
                          for path in self.downloads.iterdir()}, originals)
        first.unlink()
        self.assertEqual(deck_watch.refresh(self.catalog)["processed"], 1)

    def test_named_follow_only_opens_selected_title_and_chrome_copies(self):
        first = self.write(NAMED_DECK, *TWO_FRAMES)
        self.write(first.stem + " Copy.zip", *TWO_FRAMES)
        self.write(first.stem + " (backup).zip", *TWO_FRAMES)
        self.write(first.stem + " (0).zip", *TWO_FRAMES)
        self.write(first.stem + " (01).zip", *TWO_FRAMES)
        self.write(first.stem + " (1) (1).zip", *TWO_FRAMES)
        self.write(first.stem + " (1).zip.crdownload", *TWO_FRAMES)
        self.write("Family Pictures.zip", *TWO_FRAMES)
        deck_watch.configure(self.catalog, self.downloads)

        with patch.object(shotdeck, "inbox_stream", side_effect=AssertionError("Opened a plain title before follow")):
            self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)
        with patch.object(shotdeck, "inbox_stream", wraps=shotdeck.inbox_stream) as open_archive:
            deck_watch.follow(self.catalog, first)
            self.assertEqual({call.args[0] for call in open_archive.call_args_list}, {first})
        deck_watch.follow(self.catalog, first)
        reopened = Catalog(self.catalog.data_dir)
        status = deck_watch.status(reopened)
        self.assertEqual(status["followed"], [NAMED_DECK])
        self.assertNotIn(str(self.root), str(status))

        second = self.write(first.stem + " (1).zip", *TWO_FRAMES)
        later = self.write(first.stem + " (23).zip", *TWO_FRAMES)
        with patch.object(shotdeck, "inbox_stream", wraps=shotdeck.inbox_stream) as open_archive:
            result = deck_watch.refresh(reopened, manual=True)
        self.assertEqual({call.args[0] for call in open_archive.call_args_list}, {first, second, later})
        self.assertEqual((result["attempted"], result["processed"], result["imported"]), (3, 3, 2))
        self.assertEqual(reopened.shotdeck_count(), 2)
        self.assertEqual(deck_watch.refresh(reopened)["attempted"], 0)

    def test_following_a_literal_chrome_suffix_does_not_follow_the_base_title(self):
        selected = self.write("Take (1).zip", (FRAME, JPEG))
        nested_copy = self.write("Take (1) (1).zip", (FRAME, PATTERN_JPEG))
        self.write("Take.zip", *TWO_FRAMES)
        self.write("Take (2).zip", *TWO_FRAMES)
        deck_watch.configure(self.catalog, self.downloads)
        deck_watch.follow(self.catalog, selected)

        with patch.object(shotdeck, "inbox_stream", wraps=shotdeck.inbox_stream) as open_archive:
            result = deck_watch.refresh(self.catalog, manual=True)
        self.assertEqual({call.args[0] for call in open_archive.call_args_list}, {selected, nested_copy})
        self.assertEqual((result["attempted"], result["imported"]), (2, 2))

    def test_follow_rejects_a_structured_deck_the_watch_already_handles(self):
        selected = self.write(DECK, (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        with patch.object(shotdeck, "inbox_stream", side_effect=AssertionError("Revalidated an automatic deck")):
            with self.assertRaisesRegex(ValueError, r"(?i)automatic|already.*watch"):
                deck_watch.follow(self.catalog, selected)
        self.assertEqual(deck_watch.status(self.catalog)["followed"], [])
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 1)

    def test_follow_rejects_paths_outside_the_active_folder_and_linked_files(self):
        selected = self.write(NAMED_DECK, *TWO_FRAMES)
        outside = self.root / NAMED_DECK
        outside.write_bytes(selected.read_bytes())
        nested = self.downloads / "Subfolder"
        nested.mkdir()
        nested_file = nested / NAMED_DECK
        nested_file.write_bytes(selected.read_bytes())
        linked = self.downloads / "Hard link.zip"
        os.link(outside, linked)
        unfinished = self.write(NAMED_DECK + ".crdownload", *TWO_FRAMES)
        with patch.object(shotdeck, "inbox_stream", side_effect=AssertionError("Opened an unapproved path")):
            with self.assertRaises(ValueError):
                deck_watch.follow(self.catalog, selected)
            deck_watch.configure(self.catalog, self.downloads)
            for invalid in (outside, nested_file, Path(NAMED_DECK), linked, unfinished):
                with self.subTest(invalid=invalid.name), self.assertRaises(ValueError):
                    deck_watch.follow(self.catalog, invalid)
        self.assertEqual(deck_watch.status(self.catalog)["followed"], [])
        self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)

    def test_follow_rejects_invalid_zip_or_unnumbered_frames_and_zip_member_links(self):
        deck_watch.configure(self.catalog, self.downloads)
        invalid = self.downloads / "Broken.zip"
        invalid.write_bytes(b"incomplete download")
        wrong_layout = self.write("Wrong Layout.zip", ("Arbitrary photo.jpg", JPEG))
        gap = self.write("Missing Frame.zip", ("02 - Fixture Film.PNG", PNG))
        wrong_image_bytes = self.write("Incorrect Format.zip", (FRAME, PNG))
        symlink = self.downloads / "Link Entry.zip"
        with zipfile.ZipFile(symlink, "w") as pack:
            entry = zipfile.ZipInfo(FRAME)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            pack.writestr(entry, JPEG)
        for path in (invalid, wrong_layout, gap, wrong_image_bytes, symlink):
            with self.subTest(name=path.name), self.assertRaises(ValueError):
                deck_watch.follow(self.catalog, path)
        self.assertEqual(deck_watch.status(self.catalog)["followed"], [])
        self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)

    def test_follow_checks_replacements_and_retries_after_a_valid_zip_reappears(self):
        original = self.write(NAMED_DECK, (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        deck_watch.follow(self.catalog, original)
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 1)
        original.write_bytes(b"unfinished replacement")
        rejected = deck_watch.refresh(self.catalog)
        self.assertEqual((rejected["attempted"], rejected["failed"], rejected["imported"]), (1, 1, 0))
        self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)

        self.write(NAMED_DECK, (FRAME, PATTERN_JPEG))
        recovered = deck_watch.refresh(self.catalog)
        self.assertEqual((recovered["attempted"], recovered["failed"], recovered["imported"]), (1, 0, 1))
        self.assertEqual(self.catalog.shotdeck_count(), 2)

    def test_follow_does_not_open_a_linked_chrome_copy(self):
        original = self.write(NAMED_DECK, (FRAME, JPEG))
        outside = self.root / "Elsewhere.zip"
        outside.write_bytes(deck((FRAME, PATTERN_JPEG)).getvalue())
        deck_watch.configure(self.catalog, self.downloads)
        deck_watch.follow(self.catalog, original)
        os.link(outside, self.downloads / (original.stem + " (1).zip"))

        with patch.object(shotdeck, "inbox_stream", wraps=shotdeck.inbox_stream) as open_archive:
            result = deck_watch.refresh(self.catalog, manual=True)
        self.assertEqual([call.args[0] for call in open_archive.call_args_list], [original])
        self.assertEqual((result["attempted"], result["imported"]), (1, 1))

    def test_forget_watch_stop_and_folder_change_revoke_named_follows(self):
        original = self.write(NAMED_DECK, (FRAME, JPEG))
        keep = self.write("Another Deck.zip", (FRAME, PATTERN_JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        deck_watch.follow(self.catalog, original)
        deck_watch.follow(self.catalog, keep)
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 2)

        deck_watch.forget(self.catalog, NAMED_DECK)
        self.assertEqual(deck_watch.status(self.catalog)["followed"], [keep.name])
        self.assertEqual(self.catalog.shotdeck_count(), 2)
        duplicate = self.write(original.stem + " (1).zip", *TWO_FRAMES)
        with patch.object(shotdeck, "inbox_stream", side_effect=AssertionError("Opened a forgotten title")):
            self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)
        self.assertTrue(duplicate.is_file())

        deck_watch.follow(self.catalog, original)
        deck_watch.configure(self.catalog, self.downloads)
        self.assertEqual(set(deck_watch.status(self.catalog)["followed"]), {NAMED_DECK, keep.name})
        other = self.root / "Other download folder"
        other.mkdir()
        (other / NAMED_DECK).write_bytes(original.read_bytes())
        deck_watch.configure(self.catalog, other)
        self.assertEqual(deck_watch.status(self.catalog)["followed"], [])
        self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)

        deck_watch.follow(self.catalog, other / NAMED_DECK)
        deck_watch.configure(self.catalog, None)
        self.assertEqual(deck_watch.status(self.catalog)["followed"], [])
        deck_watch.configure(self.catalog, other)
        self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)

    def test_forgetting_a_named_title_invalidates_an_inflight_scan(self):
        selected = self.write(NAMED_DECK, (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        deck_watch.follow(self.catalog, selected)
        other = Catalog(self.catalog.data_dir)
        validate = deck_watch._validate_deck

        def revoke_after_validating(source):
            validate(source)
            deck_watch.forget(other, NAMED_DECK)

        with patch.object(deck_watch, "_validate_deck", side_effect=revoke_after_validating), \
                patch.object(shotdeck, "import_deck", side_effect=AssertionError("Imported a forgotten title")):
            result = deck_watch.refresh(self.catalog)
        self.assertEqual((result["processed"], result["imported"], result["followed"]), (0, 0, []))
        self.assertEqual(self.catalog.shotdeck_count(), 0)

    def test_inaccessible_candidate_does_not_block_healthy_decks(self):
        locked = self.write(DECK, (FRAME, JPEG))
        self.write(BROWSER_COPY, (FRAME, PATTERN_JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        original = Path.lstat

        def deny_one(path):
            if path == locked:
                raise PermissionError("busy")
            return original(path)

        with patch.object(Path, "lstat", deny_one):
            result = deck_watch.refresh(self.catalog, manual=True)
            self.assertEqual((result["attempted"], result["imported"]), (1, 1))
        recovered = deck_watch.refresh(self.catalog, manual=True)
        self.assertEqual((recovered["attempted"], recovered["imported"]), (1, 1))
        self.assertEqual(self.catalog.shotdeck_count(), 2)

    def test_broken_signature_retries_after_backoff_and_replacement_retries_immediately(self):
        archive = self.downloads / DECK
        archive.write_bytes(b"partial download")
        deck_watch.configure(self.catalog, self.downloads)
        with patch.object(deck_watch.time, "time", return_value=1_000):
            failed = deck_watch.refresh(self.catalog)
            backoff = deck_watch.refresh(self.catalog, manual=True)
        self.assertEqual((failed["attempted"], failed["failed"], failed["processed"]), (1, 1, 0))
        self.assertEqual(backoff["attempted"], 0)
        self.assertNotIn(str(self.root), failed["last_error"])
        with patch.object(deck_watch.time, "time", return_value=1_061):
            self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 1)
        self.write(DECK, (FRAME, JPEG))
        with patch.object(deck_watch.time, "time", return_value=1_062):
            repaired = deck_watch.refresh(self.catalog)
        self.assertEqual((repaired["attempted"], repaired["failed"], repaired["imported"]), (1, 0, 1))

    def test_rejects_non_export_layout_and_malformed_archives_before_import(self):
        cases = (
            (("Arbitrary photo.jpg", JPEG),),
            (("Arbitrary photo.png", PNG),),
            (("folder/" + FRAME, JPEG),),
            (("01 - First.jpg", JPEG), ("01 - Different.png", PNG)),
            (("02 - First.jpg", JPEG),),
            ((FRAME, JPEG), ("extra.txt", b"non-JPEG")),
            ((FRAME, JPEG), ("folder/", b"")),
        )
        deck_watch.configure(self.catalog, self.downloads)
        for index, images in enumerate(cases):
            with self.subTest(images=[name for name, _ in images]):
                archive = self.write(DECK.replace("abcdef12", f"{index:08x}"), *images)
                with patch.object(shotdeck, "import_deck", side_effect=AssertionError("Rejected ZIP reached importer")):
                    result = deck_watch.refresh(self.catalog)
                self.assertEqual((result["attempted"], result["failed"], result["imported"]), (1, 1, 0))
                archive.unlink()

        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as pack:
            entry = zipfile.ZipInfo(FRAME)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            pack.writestr(entry, JPEG)
        (self.downloads / DECK).write_bytes(raw.getvalue())
        self.assertEqual(deck_watch.refresh(self.catalog)["failed"], 1)

    def test_archive_and_scan_limits_keep_rejected_files_out_of_importer(self):
        self.write(DECK, *TWO_FRAMES)
        deck_watch.configure(self.catalog, self.downloads)
        with patch.object(shotdeck, "MAX_ENTRIES", 1), \
                patch.object(shotdeck, "import_deck", side_effect=AssertionError("ZIP exceeded entry bound")):
            self.assertEqual(deck_watch.refresh(self.catalog)["failed"], 1)
        (self.downloads / "unrelated.txt").write_bytes(b"ordinary download")
        with patch.object(shotdeck, "INBOX_MAX_ENTRIES", 1):
            bounded = deck_watch.refresh(self.catalog)
        self.assertEqual((bounded["attempted"], bounded["queued"], bounded["failed"]), (0, 0, 0))
        self.assertIn("too many entries", bounded["last_error"])

    def test_batched_processing_and_folder_selection_collision(self):
        with self.assertRaisesRegex(ValueError, "different folder"):
            deck_watch.configure(self.catalog, self.catalog.shotdeck_inbox_path())
        for index in range(deck_watch.AUTO_BATCH + 1):
            self.write(DECK.replace("abcdef12", f"{index:08x}"), (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        result = deck_watch.refresh(self.catalog)
        self.assertEqual((result["processed"], result["queued"]), (deck_watch.AUTO_BATCH, 1))
        self.assertEqual(deck_watch.refresh(self.catalog, manual=True)["processed"], deck_watch.AUTO_BATCH + 1)
        self.catalog.set_shotdeck_inbox(self.downloads)
        with patch.object(deck_watch.os, "scandir", side_effect=AssertionError("Scanned the existing inbox")):
            collision = deck_watch.refresh(self.catalog)
        self.assertEqual((collision["processed"], collision["attempted"]), (0, 0))
        self.assertIn("already handled", collision["last_error"])

    def test_same_name_in_a_new_watched_folder_has_its_own_receipt(self):
        self.write(DECK, (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 1)
        first_folder = self.downloads
        self.downloads = self.root / "Second deck folder"
        self.downloads.mkdir()
        self.write(DECK, (FRAME, PATTERN_JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 1)
        self.assertEqual(self.catalog.shotdeck_count(), 2)
        self.assertEqual(list(first_folder.iterdir()), [first_folder / DECK])

    def test_revocation_from_another_catalog_invalidates_an_inflight_scan(self):
        self.write(DECK, (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        other = Catalog(self.catalog.data_dir)
        self.assertEqual(deck_watch.folder(other), self.downloads)
        validate = deck_watch._validate_deck

        def revoke_after_validating(source):
            validate(source)
            deck_watch.configure(other, None)

        with patch.object(deck_watch, "_validate_deck", side_effect=revoke_after_validating), \
                patch.object(shotdeck, "import_deck", side_effect=AssertionError("Imported after revocation")):
            result = deck_watch.refresh(self.catalog)
        self.assertEqual((result["enabled"], result["processed"], result["imported"]), (False, 0, 0))
        self.assertIsNone(deck_watch.folder(self.catalog))
        self.assertEqual(self.catalog.shotdeck_count(), 0)

    def test_file_mutation_rolls_back_media_and_receipt(self):
        archive = self.write(DECK, (FRAME, JPEG))
        deck_watch.configure(self.catalog, self.downloads)
        store = self.catalog._store

        def mutate_after_storing(*args, **kwargs):
            result = store(*args, **kwargs)
            info = archive.stat()
            os.utime(archive, ns=(info.st_atime_ns, info.st_mtime_ns + 3_000_000_000))
            return result

        with patch.object(self.catalog, "_store", side_effect=mutate_after_storing):
            failed = deck_watch.refresh(self.catalog)
        self.assertEqual((failed["failed"], failed["processed"], failed["imported"]), (1, 0, 0))
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 1)

    def test_does_not_follow_file_links_or_a_replaced_selected_directory(self):
        archive = self.root / "Elsewhere.zip"
        archive.write_bytes(deck((FRAME, JPEG)).getvalue())
        os.link(archive, self.downloads / DECK)
        deck_watch.configure(self.catalog, self.downloads)
        with patch.object(shotdeck, "inbox_stream", side_effect=AssertionError("Opened a linked deck")):
            self.assertEqual(deck_watch.refresh(self.catalog)["attempted"], 0)
        self.downloads.rename(self.root / "Moved original folder")
        self.downloads.mkdir()
        self.write(DECK, (FRAME, JPEG))
        rejected = deck_watch.refresh(self.catalog)
        self.assertEqual(rejected["attempted"], 0)
        self.assertIn("Choose it again", rejected["last_error"])
        deck_watch.configure(self.catalog, self.downloads)
        self.assertEqual(deck_watch.refresh(self.catalog)["imported"], 1)

    def test_rejects_a_directory_symbolic_link(self):
        link = self.root / "Alias"
        try:
            link.symlink_to(self.downloads, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"Symbolic links are unavailable: {error.strerror}")
        with self.assertRaisesRegex(ValueError, "without links"):
            deck_watch.configure(self.catalog, link)
        (self.downloads / "nested").mkdir()
        with self.assertRaisesRegex(ValueError, "without links"):
            deck_watch.configure(self.catalog, link / "nested")
