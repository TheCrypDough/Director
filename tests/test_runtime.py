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
    def test_opt_in_local_search_refresh_uses_installed_model_only(self):
        import desktop_launcher
        import io
        from director import server

        with tempfile.TemporaryDirectory() as folder, patch("director.semantic_model._open_download") as fetch:
            for main in (desktop_launcher.main, server.main):
                args = ["Director", "--data-dir", folder, "--sync", "--due-only", "--index-search"]
                with patch.object(sys, "argv", args), patch.object(sys, "stdout", io.StringIO()) as out:
                    main()
                    result = json.loads(out.getvalue())
                    self.assertEqual(result["imported"], 0)
                    self.assertIn(result["search_index"]["model_state"], ("missing", "unavailable"))
                    fetch.assert_not_called()

    def test_scheduled_notices_are_opt_in_and_separate_from_imports(self):
        import desktop_launcher
        import io
        from director import server

        notices = [{"titles": [{"kind": "movie", "movie_id": "12"}]},
                   {"titles": [{"kind": "movie", "movie_id": "12"}, {"kind": "tv", "movie_id": "12"}]}]
        with tempfile.TemporaryDirectory() as folder, patch("director.drop_library.TuesdayDrops") as client:
            client.return_value.recent.return_value = {"notices": notices, "status": "stale"}
            for main in (desktop_launcher.main, server.main):
                args = ["Director", "--data-dir", folder, "--sync", "--due-only"]
                with patch.object(sys, "argv", args), patch.object(sys, "stdout", io.StringIO()) as out:
                    main()
                    self.assertNotIn("tuesday_drops", json.loads(out.getvalue()))
                    client.assert_not_called()
                with patch.object(sys, "argv", args + ["--tuesday-drops"]), patch.object(sys, "stdout", io.StringIO()) as out:
                    main()
                    result = json.loads(out.getvalue())
                    self.assertEqual(result["imported"], 0)
                    self.assertEqual(result["tuesday_drops"], {"titles": 2, "notices": 2, "status": "stale"})
                    client.return_value.close.assert_called_once_with()
                client.reset_mock()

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
        from contextlib import closing
        from desktop_launcher import WorkspaceServer
        from director.server import main
        with tempfile.TemporaryDirectory() as directory:
            with closing(WorkspaceServer(schedule=False)) as first:
                origin = first.open(directory)
                with patch.object(sys, "argv", ["director", "--data-dir", directory]), patch("director.server.webbrowser.open", return_value=True) as open_browser:
                    main()
                open_browser.assert_called_once_with(origin)

    def test_source_launcher_reports_an_older_running_version(self):
        from contextlib import closing
        from desktop_launcher import WorkspaceServer
        from director.server import Handler, main
        from io import StringIO

        class LegacyHandler(Handler):
            def dispatch(self):
                if self.path == "/api/session":
                    return self.reply({"token": self.server.token, "version": "0.2.1"})
                return super().dispatch()

        with tempfile.TemporaryDirectory() as directory, closing(WorkspaceServer(schedule=False)) as first:
            first.open(directory)
            first.server.RequestHandlerClass = LegacyHandler
            stderr = StringIO()
            with (
                patch.object(sys, "argv", ["director", "--data-dir", directory]),
                patch.object(sys, "stderr", stderr),
                patch("director.server.webbrowser.open", return_value=True) as open_browser,
            ):
                with self.assertRaises(SystemExit) as conflict:
                    main()
            self.assertEqual(2, conflict.exception.code)
            self.assertIn("Director 0.2.1 is already open", stderr.getvalue())
            self.assertIn(first.server.origin, stderr.getvalue())
            self.assertNotIn(first.server.token, stderr.getvalue())
            open_browser.assert_not_called()

    def test_source_launcher_only_reports_an_unverified_running_version(self):
        from director.server import LocalServer, main
        from io import StringIO

        # The OS lock exists, but this fixture never starts serving HTTP.
        with tempfile.TemporaryDirectory() as directory, LocalServer(0, directory, schedule=False):
            stderr = StringIO()
            with (
                patch.object(sys, "argv", ["director", "--data-dir", directory]),
                patch.object(sys, "stderr", stderr),
                patch("director.server.webbrowser.open", return_value=True) as open_browser,
            ):
                with self.assertRaises(SystemExit) as conflict:
                    main()
            self.assertEqual(2, conflict.exception.code)
            self.assertIn("could not be verified", stderr.getvalue())
            open_browser.assert_not_called()

    def test_probe_deadline_applies_when_partial_session_keeps_arriving(self):
        from socketserver import StreamRequestHandler, ThreadingTCPServer
        from threading import Event, Thread
        from time import monotonic

        stop = Event()

        class SlowResponse(StreamRequestHandler):
            def handle(self):
                self.request.recv(4096)
                self.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Length: 1024\r\n\r\n")
                for _ in range(40):
                    if stop.wait(0.05):
                        break
                    try:
                        self.wfile.write(b" ")
                    except OSError:
                        break

        with ThreadingTCPServer(("127.0.0.1", 0), SlowResponse) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                conflict = WorkspaceInUse(f"http://127.0.0.1:{server.server_address[1]}")
                start = monotonic()
                self.assertIsNone(conflict.running_version())
                self.assertLess(monotonic() - start, 1.5)
            finally:
                stop.set()
                server.shutdown()
                worker.join()

    def test_handoff_keeps_newer_running_version_available(self):
        from director.runtime import is_newer_version

        conflict = WorkspaceInUse("http://127.0.0.1:12345")
        self.assertTrue(is_newer_version("0.10.0", "0.3.21"))
        self.assertFalse(is_newer_version("0.2.1", "0.3.21"))
        self.assertIn("newer version", conflict.handoff_message("0.10.0", "0.3.21"))
        self.assertNotIn("Close it", conflict.handoff_message("0.10.0", "0.3.21"))

    def test_lock_file_cannot_open_an_arbitrary_url(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = WorkspaceLock(directory)
            self.assertTrue(lock.acquire())
            try:
                origins = (
                    "https://example.org/tracker",
                    "http://127.0.0.1:12345/route",
                    "http://127.0.0.1:12345/?query=value",
                    "http://127.0.0.1:12345#fragment",
                    "http://user@127.0.0.1:12345",
                    "http://127.0.0.1:65536",
                )
                for origin in origins:
                    with self.subTest(origin=origin):
                        lock.record(origin)
                        self.assertIsNone(lock.existing_url())
                        self.assertIsNone(WorkspaceInUse(origin).running_version())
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
