import base64
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

from director.catalog import Catalog
from director.desk import Desk
from media_fixtures import JPEG
from test_export_inbox_flow import LOOPBACK, request_json, running_workspace


class GuideMediaTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.catalog = Catalog(self.folder)
        self.desk = Desk(self.folder, self.catalog)
        self.still = self.catalog.import_shot({"image_base64": base64.b64encode(JPEG).decode()})["id"]
        with patch.object(self.desk, "ffmpeg", side_effect=lambda args: Path(args[-1]).write_bytes(JPEG)):
            self.clip = self.desk.import_clip_bytes({}, b"\x00\x00\x00\x18ftypclip")["id"]
        self.path = self.desk.clip_path(self.clip)
        self.href = "/clips/" + self.path.name
        self.request = {"shots": [self.still], "clips": [self.href]}
        self.expected = {"shots": [self.still], "clips": {self.href: self.clip}}
        self.empty = {"shots": [], "clips": {}}

    def test_page_only_no_duplicates_or_unrelated_assets(self):
        with running_workspace(self.folder) as origin:
            body = {"shots": [self.still, self.still, "absent", "../other"],
                    "clips": [self.href, self.href, "/clips/../other", "https://example.org" + self.href]}
            self.assertEqual(request_json(origin, "/api/desk/guide-media", body, "POST"), self.expected)
            # The server rejects oversized requests before reading their body.
            token = request_json(origin, "/api/session")["token"]
            oversized = Request(origin + "/api/desk/guide-media", method="POST", headers={
                "Origin": origin, "X-Director-Token": token, "Content-Length": "300000",
                "Content-Type": "application/json"})
            with self.assertRaises(HTTPError) as error:
                LOOPBACK.open(oversized, timeout=5)
            with error.exception as response:
                self.assertEqual(response.code, 413)
        self.assertEqual(self.desk.guide_media({}), self.empty)
        for body in ({"shots": "x"}, {"clips": [None]}, {"shots": ["x"] * 5000, "clips": [self.href]}):
            with self.assertRaises(ValueError):
                self.desk.guide_media(body)

    def test_lifecycle_and_unavailable_files(self):
        for action in ("archive", "restore", "trash", "restore"):
            self.catalog.set_shot_lifecycle({"action": action, "ids": [self.still, self.clip]})
            self.assertEqual(self.desk.guide_media(self.request), self.expected if action == "restore" else self.empty)
        self.path.write_bytes(b"")
        self.catalog.media_path(self.still).unlink()
        self.assertEqual(self.desk.guide_media(self.request), self.empty)

    def test_ambiguous_file_mapping_does_not_choose_a_pin(self):
        with closing(sqlite3.connect(self.desk.db)) as db, db:
            db.execute("INSERT INTO clips VALUES (?, ?)", (self.still, self.path.name))
        self.assertEqual(self.desk.guide_media({"clips": [self.href]}), self.empty)
