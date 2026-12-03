import json
import os
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener

from desktop_launcher import WorkspaceServer, existing_workspace, remember_workspace, remembered_workspace
from desktop_launcher import verify_workspace_reopen
from director.runtime import WorkspaceInUse
from director.server import LocalServer
from director.studio import StudioError


class NativeWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_chooser_remembers_only_a_recognizable_workspace(self):
        default = self.root / "default"
        selected = self.root / "Previous workspace"
        selected.mkdir()
        with self.assertRaisesRegex(ValueError, "Director data folder"):
            existing_workspace(selected)
        self.assertEqual([], list(selected.iterdir()))
        with LocalServer(0, selected, schedule=False):
            chosen = existing_workspace(selected)
        with patch.dict(os.environ, {"DIRECTOR_DATA_DIR": ""}):
            self.assertEqual(default, remembered_workspace(default))
            remember_workspace(default, chosen)
            self.assertEqual(chosen, remembered_workspace(default))
            self.assertEqual(str(chosen), json.loads((default / "desktop-workspace.json").read_text(encoding="utf-8")))
        with patch.dict(os.environ, {"DIRECTOR_DATA_DIR": str(default)}):
            self.assertEqual(default, remembered_workspace(default))

    def test_invalid_saved_selection_falls_back(self):
        with patch.dict(os.environ, {"DIRECTOR_DATA_DIR": ""}):
            remember_workspace(self.root, self.root / "Missing folder")
            self.assertEqual(self.root, remembered_workspace(self.root))
            (self.root / "desktop-workspace.json").write_text("{", encoding="utf-8")
            self.assertEqual(self.root, remembered_workspace(self.root))

    def test_switch_to_a_busy_workspace_keeps_current_server(self):
        current = self.root / "Current workspace"
        busy_path = self.root / "Busy workspace"
        with closing(WorkspaceServer(schedule=False)) as launcher, LocalServer(0, busy_path, schedule=False) as busy:
            current_url = launcher.open(current)
            with self.assertRaises(WorkspaceInUse) as raised:
                launcher.open(existing_workspace(busy_path))
            self.assertEqual(busy.origin, raised.exception.url)
            self.assertEqual(current.resolve(), launcher.path)
            self.assertEqual(current_url, launcher.open(current))
        with LocalServer(0, current, schedule=False):
            pass

    def test_native_retry_opens_exact_workspace_after_legacy_owner_releases_lock(self):
        from director import __version__

        current = self.root / "New installation default"
        target = self.root / "Populated legacy workspace"

        def read_lock_record():
            with (target / "desktop.lock").open("rb") as lock:
                lock.seek(1)  # Windows holds an exclusive lock on the first byte.
                return lock.read()

        with closing(WorkspaceServer(schedule=False)) as candidate, closing(WorkspaceServer(schedule=False)) as legacy:
            legacy.open(target)
            original = legacy.server.studio.handle("POST", "/api/studio/boards", payload={"title": "Saved canvas"})
            current_url = candidate.open(current)
            board_state = (target / "studio.json").read_bytes()
            lock_record = read_lock_record()
            with patch("director.server.__version__", "0.2.1"):
                for _ in range(2):
                    with self.assertRaises(WorkspaceInUse) as raised:
                        candidate.open(target)
                    self.assertEqual("0.2.1", raised.exception.running_version())
            self.assertEqual(board_state, (target / "studio.json").read_bytes())
            self.assertEqual(lock_record, read_lock_record())
            self.assertEqual(current_url, candidate.server.origin)
            legacy.close()
            new_url = candidate.open(target)
            self.assertEqual(target.resolve(), candidate.path)
            self.assertEqual(__version__, WorkspaceInUse(new_url).running_version())
            boards = candidate.server.studio.handle("GET", "/api/studio/boards")["boards"]
            self.assertIn(original["board"]["id"], {board["id"] for board in boards})

    def test_native_reopen_restores_project_and_two_reference_folders(self):
        client = build_opener(ProxyHandler({}))
        result = verify_workspace_reopen(self.root, client)
        self.assertEqual(2, result["documents"])
        self.assertGreater(result["private_skills"], 0)
        self.assertEqual("reopened", result["existing_project"])

    def test_switch_waits_for_production_then_retires_old_studio(self):
        current = self.root / "Current workspace"
        target = self.root / "New workspace"
        with closing(WorkspaceServer(schedule=False)) as launcher:
            launcher.open(current)
            previous = launcher.server.studio
            previous.state["jobs"].append({"id": "fixture-job", "status": "running"})
            with self.assertRaisesRegex(StudioError, "Finish active production jobs"):
                launcher.open(target)
            self.assertFalse(target.exists())
            self.assertTrue(previous.handle("GET", "/api/studio/boards")["boards"])
            previous.state["jobs"][0]["status"] = "completed"
            launcher.open(target)
            self.assertEqual(target.resolve(), launcher.path)
            with self.assertRaisesRegex(StudioError, "workspace has closed"):
                previous.handle("GET", "/api/studio/boards")


if __name__ == "__main__":
    unittest.main()
