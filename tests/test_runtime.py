import os
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from director.runtime import WorkspaceInUse, WorkspaceLock, default_data_dir


class RuntimeTests(unittest.TestCase):
    def test_frozen_data_is_outside_application_on_each_os(self):
        with patch.dict(os.environ, {}, clear=True), patch("sys.frozen", True, create=True), patch("director.runtime.Path.home", return_value=Path(tempfile.gettempdir()) / "test-home"):
            for platform in ("win32", "darwin", "linux"):
                with patch("sys.platform", platform):
                    actual = default_data_dir(Path("/app"))
                    self.assertFalse(str(actual).startswith("/app/"))
                    self.assertIn("director", str(actual).lower())

    def test_source_data_and_override(self):
        with patch.dict(os.environ, {}, clear=True), patch("sys.frozen", False, create=True):
            self.assertEqual(Path("app/userdata"), default_data_dir(Path("app")))
            with patch.dict(os.environ, {"DIRECTOR_DATA_DIR": "chosen-workspace"}):
                self.assertEqual(Path("chosen-workspace"), default_data_dir(Path("app")))

    def test_native_lock_rejects_overlap_then_releases(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = WorkspaceLock(directory), WorkspaceLock(directory)
            self.assertTrue(first.acquire())
            try:
                first.record("http://127.0.0.1:12345")
                self.assertFalse(second.acquire())
                self.assertEqual("http://127.0.0.1:12345", second.existing_url())
            finally:
                first.release()
            self.assertTrue(second.acquire())
            second.release()
            # The lock record is retained; the kernel lock, not file presence,
            # determines ownership and stale records cannot block a restart.
            self.assertTrue(Path(directory, "desktop.lock").exists())

    def test_lock_file_cannot_open_an_arbitrary_url(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = WorkspaceLock(directory)
            self.assertTrue(lock.acquire())
            try:
                lock.record("https://example.org/tracker")
                self.assertIsNone(lock.existing_url())
            finally:
                lock.release()

    def test_all_server_launch_paths_lock_shared_data_but_allow_other_workspaces(self):
        from director.catalog import Catalog
        from director.server import LocalServer
        with tempfile.TemporaryDirectory() as directory:
            first_dir = Path(directory) / "first"
            with LocalServer(0, first_dir, schedule=False) as first:
                with self.assertRaises(WorkspaceInUse):
                    LocalServer(0, first_dir, schedule=False)
                before = {p.relative_to(first_dir): p.read_bytes() for p in first_dir.rglob("*.json")}
                other = subprocess.run([sys.executable, "-m", "director", "--port", "0", "--offline", "--no-browser", "--data-dir", str(first_dir)], capture_output=True, text=True, timeout=10)
                self.assertEqual(2, other.returncode)
                self.assertIn("already open", other.stderr)
                self.assertEqual(before, {p.relative_to(first_dir): p.read_bytes() for p in first_dir.rglob("*.json")})
                # --sync uses Catalog directly: its SQLite updates can coexist,
                # while a second Studio/server cannot overwrite the same boards.
                self.assertEqual(24, Catalog(first_dir).search({})["total"])
                with LocalServer(0, Path(directory) / "isolated", schedule=False):
                    pass
            with LocalServer(0, first_dir, schedule=False):
                pass


if __name__ == "__main__":
    unittest.main()
