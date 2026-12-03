from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
import urllib.request

from director.server import LocalServer
from media_fixtures import JPEG, deck


ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@contextmanager
def running_workspace(directory):
    with LocalServer(0, directory, schedule=False) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            worker.join(timeout=5)


def fetch(origin, route, payload=None, method="GET"):
    headers = {}
    if method != "GET":
        with fetch(origin, "/api/session") as session:
            token = json.load(session)["token"]
        headers = {"Origin": origin, "X-Director-Token": token, "Content-Type": "application/json"}
    request = urllib.request.Request(origin + route, data=None if payload is None else json.dumps(payload).encode(),
                                     method=method, headers=headers)
    return LOOPBACK.open(request, timeout=6)


def request_json(origin, route, payload=None, method="GET"):
    with fetch(origin, route, payload, method) as response:
        return json.load(response)


class ExportInboxFlowTests(unittest.TestCase):
    def refresh_closed_workspace(self, workspace, status="complete"):
        result = subprocess.run(
            [sys.executable, str(ROOT / "desktop_launcher.py"), "--sync", "--data-dir", str(workspace)],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0 if status == "complete" else 1, result.stderr or result.stdout)
        refreshed = json.loads(result.stdout)
        self.assertEqual(refreshed["status"], status)
        self.assertEqual(refreshed["sources"], [])
        return refreshed

    def test_closed_sync_imports_still_and_retains_handwritten_framing_on_reexport(self):
        with TemporaryDirectory(prefix="director-export-inbox-") as directory:
            workspace = Path(directory) / "workspace"
            inbox = workspace / "shotdeck-inbox"
            gallery = "/api/shots?collection=shotdeck"
            with running_workspace(workspace) as origin:
                status = request_json(origin, "/api/sources")
                self.assertTrue(inbox.is_dir())
                self.assertEqual(status["shotdeck_inbox"]["folder"], inbox.name)
                self.assertEqual(status["sources"], [])
                self.assertEqual(request_json(origin, gallery)["total"], 0)
                self.assertEqual(request_json(origin, "/api/shots")["total"], 0)

            archive = inbox / "Synthetic export.zip"
            completed = deck(("Synthetic image.jpg", JPEG)).getvalue()
            archive.write_bytes(completed[:-12])
            incomplete = self.refresh_closed_workspace(workspace, status="partial")
            self.assertEqual(incomplete["imported"], 0)
            self.assertEqual(incomplete["shotdeck_inbox"]["retrying"], 1)
            self.assertEqual(archive.read_bytes(), completed[:-12])
            with running_workspace(workspace) as origin:
                self.assertEqual(request_json(origin, gallery)["total"], 0)

            archive.write_bytes(completed)
            first = self.refresh_closed_workspace(workspace)
            self.assertEqual(first["imported"], 1)
            self.assertEqual(first["shotdeck_inbox"]["retrying"], 0)
            self.assertEqual(archive.read_bytes(), completed)

            with running_workspace(workspace) as origin:
                result = request_json(origin, gallery)
                self.assertEqual((result["total"], result["library_total"]), (1, 1))
                shot, = result["shots"]
                self.assertEqual(shot["original_sha256"], sha256(JPEG).hexdigest())
                self.assertEqual(shot["shot_size"], "")
                with fetch(origin, shot["image_url"]) as image:
                    self.assertEqual(image.headers.get_content_type(), "image/jpeg")
                    self.assertEqual(image.read(), JPEG)
                edited = request_json(origin, "/api/shots/" + shot["id"], {
                    "subject_title": "Owner's framing note", "film": "Synthetic reference", "shot_size": "Wide shot",
                }, "PUT")
                self.assertEqual(edited["title"], "Wide shot · Owner's framing note")

            another = inbox / "Re-export with renamed JPEG.zip"
            repeated = deck(("Renamed image.jpg", JPEG)).getvalue()
            another.write_bytes(repeated)
            second = self.refresh_closed_workspace(workspace)
            self.assertEqual(second["imported"], 0)
            self.assertEqual(second["shotdeck_inbox"]["retrying"], 0)
            self.assertEqual(archive.read_bytes(), completed)
            self.assertEqual(another.read_bytes(), repeated)

            source = "https://shotdeck.com/shots?shotId=AbCd1234"
            sidecar = inbox / (archive.name + ".metadata.json")
            sidecar.write_text(json.dumps({shot["original_sha256"]: {"source_url": source, "shot_size": "Close-up"}}),
                               encoding="utf-8")
            enriched = self.refresh_closed_workspace(workspace)["shotdeck_inbox"]
            self.assertEqual((enriched["imported"], enriched["enriched"]), (0, 1))

            with running_workspace(workspace) as origin:
                result = request_json(origin, gallery + "&shot_size=Wide+shot")
                self.assertEqual((result["total"], result["library_total"]), (1, 1))
                retained, = result["shots"]
                self.assertEqual(retained["id"], shot["id"])
                self.assertEqual(retained["title"], edited["title"])
                self.assertEqual(retained["film"], edited["film"])
                self.assertEqual(retained["shot_size"], edited["shot_size"])
                self.assertEqual(retained["original_filename"], shot["original_filename"])
                self.assertEqual((retained["source_url"], retained["shotdeck_id"]), (source, "AbCd1234"))
                with fetch(origin, retained["image_url"]) as image:
                    self.assertEqual(image.read(), JPEG)


if __name__ == "__main__":
    unittest.main()
