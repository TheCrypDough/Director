"""Exercise the originals importer through the running local application."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from director.server import LocalServer
from director.shotdeck import import_deck
from media_fixtures import JPEG, PATTERN_JPEG, deck


IMPORTER = Path(__file__).resolve().parents[1] / "tools" / "import_originals.py"


class ImportOriginalsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.manifest = self.root / "originals.json"
        self.image = self.root / "window.jpg"
        self.image.write_bytes(JPEG)
        self.frame = dict(path=self.image.name, title="The window", film="Lantern Room", shot_size="Close-up",
                          lighting="Window light", colors=["blue"], tags=["Interior"],
                          sha256=hashlib.sha256(JPEG).hexdigest(), prompt="private production prompt")

    def run_importer(self, rows, *args):
        self.manifest.write_text(json.dumps(rows), encoding="utf-8")
        with tempfile.TemporaryDirectory() as unrelated_cwd:
            return subprocess.run([sys.executable, str(IMPORTER), str(self.manifest), *args], cwd=unrelated_cwd,
                                  text=True, encoding="utf-8", capture_output=True, timeout=10)

    def start_server(self):
        server = LocalServer(0, self.root / "workspace", schedule=False)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        return server

    def test_import_verifies_original_bytes_and_replays_without_duplication(self):
        server = self.start_server()
        result = self.run_importer([self.frame], "--origin", server.origin)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["verified"], 1)
        loaded, = receipt["shots"]
        self.assertEqual(loaded["sha256"], self.frame["sha256"])
        shot = server.catalog.get(loaded["id"])
        for field in ("title", "film", "shot_size", "lighting", "colors", "tags"):
            self.assertEqual(shot[field], self.frame[field])
        self.assertEqual(shot["provenance_kind"], "director_original")
        self.assertNotIn("private production prompt", json.dumps(shot))
        self.assertEqual(server.catalog.media_path(loaded["id"]).read_bytes(), JPEG)
        self.assertEqual(server.catalog.count("shotdeck"), 0)
        replay = self.run_importer([self.frame], "--origin", server.origin)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout), receipt)
        self.assertEqual(server.catalog.count("director_originals"), 1)

    def test_prechecks_every_input_before_connecting_or_writing(self):
        checked = self.run_importer([self.frame], "--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["checked"], 1)
        (self.root / "changed.jpg").write_bytes(PATTERN_JPEG)
        bad = dict(self.frame, path="changed.jpg", title="A separate frame")
        server = self.start_server()
        rejected = self.run_importer([self.frame, bad], "--origin", server.origin)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("SHA-256", rejected.stderr)
        self.assertEqual(server.catalog.count("director_originals"), 0)
        remote = self.run_importer([self.frame], "--origin", "https://example.test:8080")
        self.assertNotEqual(remote.returncode, 0)
        self.assertIn("127.0.0.1", remote.stderr)

    def test_existing_shotdeck_bytes_keep_their_provenance(self):
        server = self.start_server()
        sid, = import_deck(server.catalog, deck(("test fixture.jpg", JPEG)))["ids"]
        rejected = self.run_importer([self.frame], "--origin", server.origin)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("other provenance", rejected.stderr)
        self.assertEqual(server.catalog.count("director_originals"), 0)
        self.assertEqual(server.catalog.get(sid)["provenance_kind"], "shotdeck_reference")
