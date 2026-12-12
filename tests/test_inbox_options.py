import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.request import Request

from director.catalog import Catalog
from test_export_inbox_flow import LOOPBACK, request_json, running_workspace


OPTIONS = "/api/shotdeck/inbox/options"


class InboxOptionsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = self.root / "workspace"
        self.catalog = Catalog(self.workspace)

    def status(self):
        return self.catalog.source_status()["shotdeck_inbox"]

    def change(self, value):
        return self.catalog.configure_inbox({
            "filename_imports": value, "folder_token": self.status()["folder_token"]
        })["shotdeck_inbox"]

    def test_disabled_on_upgrade_and_reset_on_folder_changes_even_with_same_name(self):
        with self.catalog._db() as db:
            db.execute("DROP TABLE shotdeck_inbox_options")
        self.catalog = Catalog(self.workspace)
        self.assertFalse(self.status().get("filename_imports"))
        for parent in ("first", "second"):
            path = self.root / parent / "exports"
            path.mkdir(parents=True)
            prior = self.status()["folder_token"]
            self.catalog.set_shotdeck_inbox(path)
            status = self.status()
            self.assertNotEqual(prior, status["folder_token"])
            self.assertNotIn(str(path.parent), json.dumps(status))
            self.assertFalse(status.get("filename_imports"))
            self.assertTrue(self.change(True)["filename_imports"])
            self.catalog.set_shotdeck_inbox(path)
            self.assertTrue(self.status()["filename_imports"])
            self.assertEqual(Catalog(self.workspace).source_status()["shotdeck_inbox"], self.status())
        self.catalog.set_shotdeck_inbox(None)
        self.assertFalse(self.status().get("filename_imports"))

    def test_existing_chooser_writers_also_reset_consent(self):
        other = self.root / "second"
        other.mkdir()
        self.change(True)
        with self.catalog._db() as db:
            db.execute("INSERT OR REPLACE INTO shotdeck_inbox_settings VALUES (1,?)", (str(other),))
        self.assertFalse(self.status().get("filename_imports"))
        self.change(True)
        with self.catalog._db() as db:
            db.execute("DELETE FROM shotdeck_inbox_settings")
        self.assertFalse(self.status().get("filename_imports"))

    def test_concurrent_scheduler_and_stale_window(self):
        other = Catalog(self.workspace)
        old = self.status()["folder_token"]
        with other._inbox_settings():
            with self.assertRaisesRegex(ValueError, "refresh"):
                self.change(True)
        self.assertEqual(self.status()["folder_token"], old)
        self.change(True)
        self.change(False)
        with self.assertRaisesRegex(ValueError, "inbox changed"):
            other.configure_inbox({"filename_imports": True, "folder_token": old})
        self.assertFalse(self.status().get("filename_imports"))

    def test_only_explicit_boolean_from_local_workspace_and_current_view(self):
        with running_workspace(self.workspace) as origin:
            status = request_json(origin, "/api/sources")["shotdeck_inbox"]
            payload = {"filename_imports": True, "folder_token": status["folder_token"]}
            session = request_json(origin, "/api/session")
            header = {"X-Director-Token": session["token"], "Content-Type": "application/json"}
            with self.assertRaises(HTTPError) as error:
                LOOPBACK.open(Request(origin + OPTIONS, json.dumps(payload).encode(), header), timeout=4)
            self.assertEqual(error.exception.code, 403)
            for bad in ({}, {"filename_imports": True}, dict(payload, filename_imports=1),
                        dict(payload, filename_imports="false"), dict(payload, folder="/tmp"),
                        dict(payload, folder_token=None)):
                with self.assertRaises(HTTPError) as error:
                    request_json(origin, OPTIONS, bad, "POST")
                self.assertEqual(error.exception.code, 400)
            self.assertEqual(status, self.status())
            saved = request_json(origin, OPTIONS, payload, "POST")["shotdeck_inbox"]
            self.assertTrue(saved["filename_imports"])
            self.assertEqual(saved, self.status())
            with self.assertRaises(HTTPError) as error:
                request_json(origin, OPTIONS, payload, "POST")
            self.assertEqual(error.exception.code, 400)
            off = {"filename_imports": False, "folder_token": saved["folder_token"]}
            self.assertFalse(request_json(origin, OPTIONS, off, "POST")["shotdeck_inbox"].get("filename_imports"))
