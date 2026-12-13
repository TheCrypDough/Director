import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from director import deck_watch
from director.catalog import Catalog
from media_fixtures import JPEG, deck


ROOT = Path(__file__).resolve().parents[1]


class NativeZipWatchTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="director-native-zip-watch-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workspace = self.root / "Workspace"
        self.inbox = self.root / "Dedicated inbox"
        self.watched = self.root / "Downloads"
        self.inbox.mkdir()
        self.watched.mkdir()
        self.catalog = Catalog(self.workspace)
        self.catalog.set_shotdeck_inbox(self.inbox)

    def launch(self, *arguments):
        return subprocess.run(
            [sys.executable, str(ROOT / "desktop_launcher.py"), "--data-dir", str(self.workspace), *map(str, arguments)],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )

    def test_watch_persists_and_stop_preserves_the_dedicated_inbox(self):
        enabled = self.launch("--watch-shotdeck-zips", self.watched)
        self.assertEqual(0, enabled.returncode, enabled.stderr)
        self.assertEqual({"enabled": True, "folder_name": "Downloads"}, json.loads(enabled.stdout))
        self.assertEqual(self.watched.resolve(), deck_watch.folder(Catalog(self.workspace)))
        self.assertEqual(self.inbox.resolve(), self.catalog.shotdeck_inbox_path())

        disabled = self.launch("--stop-watching-shotdeck-zips")
        self.assertEqual(0, disabled.returncode, disabled.stderr)
        self.assertEqual({"enabled": False, "folder_name": None}, json.loads(disabled.stdout))
        self.assertIsNone(deck_watch.folder(Catalog(self.workspace)))
        self.assertEqual(self.inbox.resolve(), self.catalog.shotdeck_inbox_path())

    def test_invalid_replacement_leaves_the_current_watch_intact(self):
        deck_watch.configure(self.catalog, self.watched)
        rejected = self.launch("--watch-shotdeck-zips", self.root / "Missing folder")
        self.assertEqual(1, rejected.returncode, rejected.stderr)
        self.assertIn("ZIP watch setup failed", rejected.stderr)
        self.assertEqual(self.watched.resolve(), deck_watch.folder(self.catalog))

    def test_watch_and_stop_cannot_be_combined(self):
        rejected = self.launch("--watch-shotdeck-zips", self.watched, "--stop-watching-shotdeck-zips")
        self.assertEqual(2, rejected.returncode, rejected.stderr)
        self.assertIn("not allowed with argument", rejected.stderr)
        self.assertIsNone(deck_watch.folder(self.catalog))

    def test_named_follow_and_forget_persist_without_exposing_the_watch_path(self):
        name = "Night Drive - Street Lights.ZIP"
        archive = self.watched / name
        archive.write_bytes(deck(("01 - Fixture Film.jpg", JPEG)).getvalue())
        deck_watch.configure(self.catalog, self.watched)

        followed = self.launch("--follow-shotdeck-zip", archive)
        self.assertEqual(0, followed.returncode, followed.stderr)
        self.assertNotIn(str(self.root), followed.stdout)
        self.assertEqual({"enabled": True, "folder_name": "Downloads", "followed": [name]}, json.loads(followed.stdout))
        self.assertEqual([name], deck_watch.status(Catalog(self.workspace))["followed"])
        self.assertEqual(1, deck_watch.refresh(self.catalog)["imported"])

        forgotten = self.launch("--forget-shotdeck-zip", name)
        self.assertEqual(0, forgotten.returncode, forgotten.stderr)
        self.assertNotIn(str(self.root), forgotten.stdout)
        self.assertEqual({"enabled": True, "folder_name": "Downloads", "followed": []}, json.loads(forgotten.stdout))
        self.assertEqual([], deck_watch.status(Catalog(self.workspace))["followed"])
        self.assertEqual(self.watched, deck_watch.folder(self.catalog))
        self.assertEqual(self.inbox, self.catalog.shotdeck_inbox_path())
        self.assertEqual(1, self.catalog.shotdeck_count())
        self.assertTrue(archive.is_file())

    def test_named_follow_requires_an_absolute_path_in_the_authorized_folder(self):
        outside = self.root / "Outside.zip"
        outside.write_bytes(deck(("01 - Fixture Film.jpg", JPEG)).getvalue())
        rejected = self.launch("--follow-shotdeck-zip", outside)
        self.assertEqual(1, rejected.returncode, rejected.stderr)
        deck_watch.configure(self.catalog, self.watched)
        for invalid in (outside, Path(outside.name)):
            with self.subTest(invalid=invalid):
                rejected = self.launch("--follow-shotdeck-zip", invalid)
                self.assertEqual(1, rejected.returncode, rejected.stderr)
                self.assertNotIn(str(self.root), rejected.stderr)
        self.assertEqual([], deck_watch.status(self.catalog)["followed"])

    def test_named_watch_commands_are_mutually_exclusive(self):
        for options in (
            ("--follow-shotdeck-zip", self.watched / "Take.zip", "--forget-shotdeck-zip", "Take.zip"),
            ("--follow-shotdeck-zip", self.watched / "Take.zip", "--watch-shotdeck-zips", self.watched),
            ("--forget-shotdeck-zip", "Take.zip", "--stop-watching-shotdeck-zips"),
        ):
            with self.subTest(options=options):
                rejected = self.launch(*options)
                self.assertEqual(2, rejected.returncode, rejected.stderr)
                self.assertIn("not allowed with argument", rejected.stderr)


if __name__ == "__main__":
    unittest.main()
