import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from director.runtime import WorkspaceInUse, WorkspaceLock, default_data_dir


class RuntimeTests(unittest.TestCase):
    def test_native_sync_uses_existing_workspace_and_shared_refresh_lease(self):
        from director.catalog import Catalog, SyncLease
        from director.server import LocalServer

        launcher = Path(__file__).resolve().parents[1] / "desktop_launcher.py"
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "chosen workspace"
            catalog = Catalog(data_dir)
            self.assertEqual(catalog.source_status()["sources"], [])
            catalog.configure_sources({"sources":[{"id":"owner-feed", "kind":"json", "url":"https://example.org/my-feed", "enabled":False}]})
            command = [sys.executable, str(launcher), "--sync"]
            with LocalServer(0, data_dir, schedule=False):
                completed = subprocess.run([*command, "--data-dir", str(data_dir)], cwd=directory, capture_output=True, text=True, timeout=15)
                self.assertEqual(0, completed.returncode, completed.stderr)
                self.assertEqual({"status": "complete", "imported": 0, "sources": []}, json.loads(completed.stdout))
                lease = SyncLease(data_dir)
                self.assertTrue(lease.acquire())
                try:
                    overlapping = subprocess.run(command, cwd=directory, env={**os.environ, "DIRECTOR_DATA_DIR": str(data_dir)}, capture_output=True, text=True, timeout=15)
                    self.assertEqual(0, overlapping.returncode, overlapping.stderr)
                    self.assertEqual("already_running", json.loads(overlapping.stdout)["status"])
                finally:
                    lease.release()

    def test_native_sync_reports_exit_status_without_gui_or_console_streams(self):
        import desktop_launcher

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not a workspace"
            path.write_text("fixture", encoding="utf-8")
            command = ["Director", "--sync", "--data-dir", str(path)]
            with patch.object(sys, "argv", command), patch.object(sys, "stdout", None), patch.object(sys, "stderr", None), patch.object(desktop_launcher, "desktop") as gui:
                self.assertEqual(1, desktop_launcher.main())
                gui.assert_not_called()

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
            try:
                self.assertIsNone(first.existing_url())
                second.record("http://127.0.0.1:12346")
                self.assertEqual("http://127.0.0.1:12346", first.existing_url())
            finally:
                second.release()
            # The lock record is retained; the kernel lock, not file presence,
            # determines ownership and stale records cannot block a restart.
            self.assertTrue(Path(directory, "desktop.lock").exists())

    def test_source_launcher_reopens_the_running_workspace(self):
        from director.server import LocalServer, main
        with tempfile.TemporaryDirectory() as directory:
            with LocalServer(0, directory, schedule=False) as first:
                with patch.object(sys, "argv", ["director", "--data-dir", directory]), patch("director.server.webbrowser.open", return_value=True) as open_browser:
                    main()
                open_browser.assert_called_once_with(first.origin)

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
                self.assertEqual(0, Catalog(first_dir).search({})["total"])
                with LocalServer(0, Path(directory) / "isolated", schedule=False):
                    pass
            with LocalServer(0, first_dir, schedule=False):
                pass


if __name__ == "__main__":
    unittest.main()
