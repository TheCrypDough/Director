"""HTTP integration tests through the same entry points used by the browser."""
import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from director.server import LocalServer
from media_fixtures import JPEG


class WorkspaceHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = LocalServer(0, Path(self.temp.name), schedule=False)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.token = self.fetch("/api/session")["token"]

    def fetch(self, path, data=None, method=None):
        headers = {}
        if data is not None:
            headers = {"Content-Type": "application/json", "X-Director-Token": self.token}
        request = urllib.request.Request(self.server.origin + path,
                                         data=None if data is None else json.dumps(data).encode(),
                                         method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=20) as result:
            return json.load(result)

    def test_blank_favorites_and_bookmarks(self):
        self.assertEqual(self.fetch("/api/shots?ids=")["total"], 0)
        shot = self.fetch("/api/shots", {
            "image_base64": base64.b64encode(JPEG).decode(), "title": "Synthetic favorite",
        })
        self.fetch("/api/desk/favorite", {"id": shot["id"], "saved": True})
        self.assertIn(shot["id"], self.fetch("/api/desk/state")["favorites"])
        self.assertEqual(self.fetch("/api/shots?ids=" + shot["id"])["total"], 1)
        self.fetch("/api/desk/search", {"saved": True, "query": "q=teal"})
        self.assertIn("q=teal", self.fetch("/api/desk/state")["searches"])

    def test_private_writes_require_session_and_index_is_available(self):
        self.token = ""
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.fetch("/api/desk/search", {"saved": True, "query": "q=teal"})
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        with urllib.request.urlopen(self.server.origin + "/") as page:
            self.assertIn(b"Director", page.read())
            self.assertEqual(page.getheader("Cross-Origin-Resource-Policy"), "same-origin")

    def test_frozen_mac_static_link_serves_app_without_exposing_sibling_resources(self):
        contents = Path(self.temp.name) / "Director.app" / "Contents"
        frameworks = contents / "Frameworks"
        resources = contents / "Resources"
        static = resources / "static"
        static.mkdir(parents=True)
        frameworks.mkdir()
        (static / "index.html").write_text("<html>Director fixture</html>", encoding="utf-8")
        (static / "app.js").write_text("/* Director fixture */", encoding="utf-8")
        (resources / "private.txt").write_text("Sibling resource", encoding="utf-8")

        def link_directory(link, destination):
            if os.name == "nt":
                subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
                               check=True, capture_output=True)
            else:
                link.symlink_to(destination, target_is_directory=True)

        link_directory(frameworks / "static", static)
        link_directory(static / "outside", resources)
        with patch("director.server.ROOT", frameworks):
            with urllib.request.urlopen(self.server.origin + "/") as page:
                self.assertIn(b"Director fixture", page.read())
                self.assertIsNone(page.getheader("Content-Disposition"))
            with urllib.request.urlopen(self.server.origin + "/app.js") as script:
                self.assertEqual("text/javascript; charset=utf-8", script.getheader("Content-Type"))
            for path in ("/outside/private.txt", "/%2e%2e/private.txt"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.fetch(path)
                self.assertEqual(404, error.exception.code)
                error.exception.close()

    def test_chat_persists_answer_in_its_project_and_loads_public_skill(self):
        board = self.fetch("/api/studio/boards")["boards"][0]["id"]
        other = self.fetch("/api/studio/boards", {"title": "Second"})["board"]["id"]
        endpoint = "/api/chat/" + board
        skill = self.fetch("/api/chat-skills")["skills"][0]
        def offline_response(board, options, job):
            self.assertIn("Use this Director workflow", options["messages"][-1]["content"])
            return {"answer": "Use an establishing shot."}
        with patch.object(self.server.studio, "_host_run", side_effect=offline_response):
            self.fetch(endpoint, {"host":"codex", "question":"How should we open?", "skill":skill, "confirm":True})
            import time
            deadline = time.monotonic()+5
            while time.monotonic()<deadline:
                turns = self.fetch(endpoint)["turns"]
                if turns[0]["answer"] is not None:
                    break
                time.sleep(.02)
        self.assertEqual(turns[0]["answer"], "Use an establishing shot.")
        self.assertEqual(self.fetch("/api/chat/" + other)["turns"], [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_import_and_trim_real_clip(self):
        path = Path(self.temp.name) / "sample.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=128x96:rate=12",
                        "-t","1","-pix_fmt","yuv420p",str(path)],check=True)
        shot = self.fetch("/api/desk/import-clip", {"video_base64":base64.b64encode(path.read_bytes()).decode(),"title":"Camera test"})
        url = self.fetch("/api/desk/state")["clips"][shot["id"]]
        request = urllib.request.Request(self.server.origin+url, headers={"Range":"bytes=0-11"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 206)
            self.assertIn(b"ftyp",response.read())
        trimmed = self.fetch("/api/desk/trim", {"id":shot["id"],"start":0,"duration":.5,"format":"gif"})
        with urllib.request.urlopen(self.server.origin+trimmed["url"]) as response:
            self.assertEqual(response.read(3),b"GIF")

