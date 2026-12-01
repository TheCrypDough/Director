import base64
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from director.catalog import Catalog, SEED_DIR, public_url


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = Catalog(Path(self.tmp.name))
        self.image = (SEED_DIR / "tos-01.jpg").read_bytes()

    def tearDown(self):
        self.catalog.stop_scheduler()
        self.tmp.cleanup()

    def only_feed(self):
        with patch("director.catalog.public_url", side_effect=lambda u: u):
            self.catalog.configure_sources({"sources": [
                {"id": "commons-stills", "enabled": False},
                {"id": "commons-screenshots", "enabled": False},
                {"id": "test", "kind": "json", "url": "https://example.org/feed.json"}]})

    def remote_row(self, name="A new still"):
        return dict(title=name, image_url="https://example.org/image.jpg", source_url="https://example.org/film",
                    license="CC BY 4.0", attribution="Example film author")

    def test_offline_seed_library_is_populated_and_idempotent(self):
        result = self.catalog.search({})
        self.assertEqual(24, result["total"])
        self.assertEqual({"Sintel", "Tears of Steel"}, {v["value"] for v in result["facets"]["film"]})
        for shot in result["shots"]:
            self.assertTrue(self.catalog.media_path(shot["id"]).is_file())
            self.assertEqual("CC BY 3.0", shot["license"])
        self.assertEqual(24, Catalog(Path(self.tmp.name)).search({})["total"])

    def test_search_filters_facets_and_pagination(self):
        result = self.catalog.search({"q": "warm night interiors", "page_size": "2"})
        self.assertGreater(result["total"], 2)
        self.assertEqual(2, len(result["shots"]))
        self.assertTrue(all(s["interior_exterior"] == "Interior" and s["time_of_day"] == "Night" for s in result["shots"]))
        self.assertEqual(12, self.catalog.search({"film": "Sintel"})["total"])
        self.assertEqual(0, self.catalog.search({"q": "blender.org"})["total"])
        self.assertEqual(0, self.catalog.search({"q": self.catalog.search({})["shots"][0]["id"]})["total"])
        self.assertGreater(self.catalog.search({"q": "shots of a city with shadows"})["total"], 0)

    def test_favorites_filter_applies_before_pagination(self):
        ids = [s["id"] for s in self.catalog.search({})["shots"][:3]]
        result = self.catalog.search({"ids": ",".join(ids), "page": "2", "page_size": "2"})
        self.assertEqual(3, result["total"])
        self.assertEqual(1, len(result["shots"]))
        self.assertEqual(0, self.catalog.search({"ids": ""})["total"])

    def test_local_import_rejects_svg_and_deduplicates_image(self):
        existing = self.catalog.import_shot({"title": "Duplicate", "image_base64": base64.b64encode(self.image).decode()})
        self.assertEqual(24, self.catalog.search({})["total"])
        self.assertIsNotNone(self.catalog.get(existing["id"]))
        with self.assertRaisesRegex(ValueError, "PNG, JPEG, or WebP"):
            self.catalog.import_shot({"image_base64": base64.b64encode(b"<svg onload='bad'/>").decode()})
        with self.assertRaises(ValueError):
            self.catalog.import_shot({"image_base64": "!notbase64"})
        self.assertIsNone(self.catalog.media_path("../../anything"))

    def test_restart_pagination_and_download_failure_preserves_checkpoint(self):
        self.only_feed()
        page = {"shots": [self.remote_row()], "next": "https://example.org/page2.json"}
        # Unique JPEG bytes preserve the valid image signature.
        with patch.object(self.catalog, "_json", return_value=page), patch.object(self.catalog, "_fetch", return_value=(self.image + b"new", {})):
            self.assertEqual(1, self.catalog.sync()["imported"])
        restarted = Catalog(Path(self.tmp.name))
        feed = next(s for s in restarted.source_status()["sources"] if s["id"] == "test")
        self.assertEqual(page["next"], feed["cursor"]["next"])
        later = self.remote_row("Later still")
        later["image_url"] += "?v=2"
        with patch.object(restarted, "_json", return_value={"shots": [later]}), patch.object(restarted, "_fetch", side_effect=OSError("offline")):
            result = restarted.sync()
        self.assertEqual("partial", result["status"])
        feed = next(s for s in restarted.source_status()["sources"] if s["id"] == "test")
        self.assertEqual(page["next"], feed["cursor"]["next"])
        self.assertIn("offline", feed["last_error"])

    def test_rate_limit_retry_after_is_respected(self):
        self.only_feed()
        error = urllib.error.HTTPError("https://example.org", 429, "Rate limited", {"Retry-After": "1200"}, None)
        with patch.object(self.catalog, "_json", side_effect=error):
            self.catalog.sync()
        feed = next(s for s in self.catalog.source_status()["sources"] if s["id"] == "test")
        self.assertGreater(feed["next_run"], time.time() + 1190)
        with patch.object(self.catalog, "_json") as fetch:
            self.catalog.sync()
            fetch.assert_not_called()

    def test_commons_requires_reusable_license_and_image_mime(self):
        source = self.catalog.source_status()["sources"][0]
        page = {"pageid": 1, "title": "File:A still.jpg", "imageinfo": [{"mime": "image/jpeg", "url": "https://example.org/a.jpg", "extmetadata": {"LicenseShortName": {"value": "All rights reserved"}}}]}
        with patch.object(self.catalog, "_json", return_value={"query": {"pages": {"1": page}}, "continue": {"gcmcontinue": "checkpoint"}}):
            rows, cursor = self.catalog._commons_page(source)
        self.assertEqual([], rows)
        self.assertEqual({"gcmcontinue": "checkpoint"}, cursor)
        page["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY-SA 4.0"
        with patch.object(self.catalog, "_json", return_value={"query": {"pages": {"1": page}}}):
            self.assertEqual(1, len(self.catalog._commons_page(source)[0]))

    def test_overlapping_sync_is_not_started(self):
        self.catalog._sync_lock.acquire()
        try:
            self.assertEqual("already_running", self.catalog.sync()["status"])
        finally:
            self.catalog._sync_lock.release()

    def test_private_sources_are_rejected(self):
        for url in ("http://example.org/feed", "https://user:secret@example.org/feed", "https://127.0.0.1/feed", "https://[::1]/feed"):
            with self.assertRaises(ValueError):
                public_url(url)

    def test_edit_descriptive_metadata_preserves_provider_provenance_and_asset(self):
        original = self.catalog.search({})["shots"][0]
        media = self.catalog.media_path(original["id"])
        updated = self.catalog.update_shot(original["id"], {"title": "My lighting study", "lighting": "Soft window light", "camera": "Unknown production camera", "lens": "Perspective study", "camera_angle": "Low angle", "tags": "Edited, Study"})
        self.assertEqual(original["id"], updated["id"])
        self.assertEqual(media, self.catalog.media_path(updated["id"]))
        self.assertEqual(original["attribution"], updated["attribution"])
        self.assertEqual("Soft window light", self.catalog.get(updated["id"])["lighting"])
        self.assertEqual(1, self.catalog.search({"tag": "Edited"})["total"])
        for forbidden in ({"id": "other"}, {"license": "Mine"}, {"attribution": "Someone else"}, {"source_url": "https://other.example"}, {"original_provenance": {}}):
            with self.assertRaises(ValueError):
                self.catalog.update_shot(original["id"], forbidden)
        self.assertEqual(original["license"], self.catalog.get(original["id"])["license"])

    def test_personal_metadata_edits_are_durable_without_mutating_image(self):
        personal = self.catalog.import_shot({"title": "My own frame", "image_base64": base64.b64encode(self.image + b"personal").decode()})
        self.assertEqual("personal_import", personal["provenance_kind"])
        edited = self.catalog.update_shot(personal["id"], {"camera": "Owner's camera", "lighting": "Window light", "license": "Copyright owner", "attribution": "My credit", "colors": ["Blue"]})
        restarted = Catalog(Path(self.tmp.name))
        self.assertEqual("Owner's camera", restarted.get(edited["id"])["camera"])
        self.assertEqual("Copyright owner", restarted.get(edited["id"])["license"])
        self.assertEqual(personal["original_provenance"], edited["original_provenance"])
        with self.assertRaises(KeyError):
            self.catalog.update_shot("missing", {"title": "x"})


if __name__ == "__main__":
    unittest.main()
