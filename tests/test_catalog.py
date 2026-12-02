import base64
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from director.catalog import Catalog, PublicRedirect, SEED_DIR, public_url


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # Feed regressions use the fixed seed set. Film packs have separate integration tests.
        packs = patch("director.film_collections.BUNDLED", Path(self.tmp.name) / "empty")
        packs.start()
        self.addCleanup(packs.stop)
        self.catalog = Catalog(Path(self.tmp.name))
        self.image = (SEED_DIR / "tos-01.jpg").read_bytes()

    def tearDown(self):
        self.catalog.stop_scheduler()
        self.tmp.cleanup()

    def only_feed(self):
        with patch("director.catalog.public_url", side_effect=lambda u: u):
            self.catalog.configure_sources({"sources": [
                {"id": "director-film-editions", "enabled": False},
                {"id": "commons-stills", "enabled": False},
                {"id": "commons-screenshots", "enabled": False},
                {"id": "test", "kind": "json", "url": "https://example.org/feed.json"}]})

    def remote_row(self, name="A new still"):
        return dict(title=name, image_url="https://example.org/image.jpg", source_url="https://example.org/film",
                    license="CC BY 4.0", attribution="Example film author")

    def feed(self, catalog=None):
        return next(source for source in (catalog or self.catalog).source_status()["sources"] if source["id"] == "test")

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
        metadata = {"LicenseShortName": {"value": "All rights reserved"}}
        image = {"mime": "image/jpeg", "url": "https://example.org/a.jpg",
                 "descriptionurl": "https://commons.wikimedia.org/wiki/File:A_still.jpg", "extmetadata": metadata}
        page = {"pageid": 1, "title": "File:A still.jpg", "imageinfo": [image]}
        with patch.object(self.catalog, "_json", return_value={"query": {"pages": {"1": page}}, "continue": {"gcmcontinue": "checkpoint"}}):
            rows, cursor = self.catalog._commons_page(source)
        self.assertEqual([], rows)
        self.assertEqual({"gcmcontinue": "checkpoint"}, cursor)
        metadata["LicenseShortName"]["value"] = "CC BY-SA 4.0"
        with patch.object(self.catalog, "_json", return_value={"query": {"pages": {"1": page}}}):
            self.assertEqual([], self.catalog._commons_page(source)[0])
            metadata.update(Artist={"value": "<b>Example film author</b>"}, Credit={"value": "Film archive"},
                            LicenseUrl={"value": "https://creativecommons.org/licenses/by-sa/4.0/"})
            rows, _ = self.catalog._commons_page(source)
            self.assertEqual("Example film author · Film archive", rows[0]["attribution"])
            self.assertEqual(image["descriptionurl"], rows[0]["source_url"])
            self.assertEqual(metadata["LicenseUrl"]["value"], rows[0]["license_url"])
            image["mime"] = "image/svg+xml"
            self.assertEqual([], self.catalog._commons_page(source)[0])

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

    def test_custom_feed_pagination_and_redirects_stay_on_source_host(self):
        self.only_feed()
        with patch.object(self.catalog, "_json", return_value={"shots": [], "next": "https://other.example/page2"}):
            with self.assertRaisesRegex(ValueError, "pagination must stay"):
                self.catalog._feed_page(self.feed())
        request = urllib.request.Request("https://example.org/feed.json")
        with patch("director.catalog.public_url", return_value="https://example.org/page2") as validate_url:
            redirect = PublicRedirect("example.org")
            with self.assertRaisesRegex(ValueError, "redirects must stay"):
                redirect.redirect_request(request, None, 302, "Found", {}, "https://other.example/page2")
            validate_url.assert_not_called()
            target = redirect.redirect_request(request, None, 302, "Found", {}, "https://example.org/page2")
            validate_url.assert_called_once_with("https://example.org/page2")
            self.assertEqual("https://example.org/page2", target.full_url)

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

    def test_fresh_head_is_checked_before_independent_backfill_finishes(self):
        self.only_feed()
        def row(name):
            return dict(self.remote_row(name), image_url='https://example.org/' + name + '.jpg')
        version = [1]
        calls = []
        def page(url):
            calls.append(url)
            if url.endswith('feed.json'):
                return {'shots': [row('first' if version[0] == 1 else 'new-head')],
                        'next': 'https://example.org/page2.json' if version[0] == 1 else 'https://example.org/fresh-tail.json'}
            if url.endswith('fresh-tail.json'):
                return {'shots': [row('first')], 'next': 'https://example.org/page2.json'}
            if url.endswith('page2.json'):
                return {'shots': [row('backfill')], 'next': 'https://example.org/page3.json'}
            raise AssertionError(url)
        with patch('director.catalog.public_url', side_effect=lambda u: u), patch.object(self.catalog, '_json', side_effect=page), patch.object(self.catalog, '_fetch', side_effect=lambda u: (self.image + u.encode(), {})):
            self.assertEqual(self.catalog.sync()['imported'], 1)
            version[0] = 2
            calls.clear()
            result = self.catalog.sync()
        self.assertEqual(calls, ['https://example.org/feed.json', 'https://example.org/fresh-tail.json', 'https://example.org/page2.json'])
        self.assertEqual(result['imported'], 2)
        self.assertEqual(self.catalog.count(), 27)
        self.assertEqual(self.catalog.search({'q': 'new-head'})['total'], 1)
        source = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertEqual(source['cursor'], {'next': 'https://example.org/page3.json'})
        self.assertEqual(source['fresh_cursors'], [])

    def test_partial_fresh_page_retries_without_losing_tail_or_double_counting(self):
        self.only_feed()
        row = lambda name: dict(self.remote_row(name), image_url='https://example.org/' + name + '.jpg')
        self.catalog._save_progress(self.feed(), initialized=True, cursor={"next": "https://example.org/backlog.json"})
        def page(url):
            if url.endswith('feed.json'):
                return {'shots': [row('new-one'), row('new-two')], 'next': 'https://example.org/tail.json'}
            if url.endswith('tail.json'):
                return {'shots': [row('new-three')]}
            if url.endswith('backlog.json'):
                return {'shots': [row('old-one')], 'next': 'https://example.org/backlog2.json'}
            raise AssertionError(url)
        fail = [True]
        def image(url):
            if url.endswith('new-two.jpg') and fail[0]:
                raise OSError('transient image failure')
            return self.image + url.encode(), {}
        with patch('director.catalog.public_url', side_effect=lambda u: u), patch.object(self.catalog, '_json', side_effect=page), patch.object(self.catalog, '_fetch', side_effect=image):
            first = self.catalog.sync()
            self.assertEqual(first['status'], 'partial')
            self.assertEqual(first['imported'], 1)
            checkpoint = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
            self.assertEqual(checkpoint['cursor'], {'next': 'https://example.org/backlog.json'})
            self.assertEqual(checkpoint['fresh_cursors'], [{'next': 'https://example.org/tail.json'}])
            fail[0] = False
            with patch('director.catalog.time.time', return_value=checkpoint['next_run'] + 1):
                second = self.catalog.sync()
        self.assertEqual(second['status'], 'complete')
        self.assertEqual(second['imported'], 3)
        self.assertEqual(self.catalog.count(), 28)
        final = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertEqual(final['imported'], 4)
        self.assertEqual(final['cursor'], {'next': 'https://example.org/backlog2.json'})
        self.assertEqual(final['fresh_cursors'], [])

    def test_concurrent_config_disable_is_not_overwritten_by_inflight_sync(self):
        self.only_feed()
        entered, release = threading.Event(), threading.Event()
        def page(url):
            entered.set()
            self.assertTrue(release.wait(4))
            return {'shots': [self.remote_row()]}
        results = []
        with patch.object(self.catalog, '_json', side_effect=page), patch.object(self.catalog, '_fetch') as download:
            worker = threading.Thread(target=lambda: results.append(self.catalog.sync()))
            worker.start()
            try:
                self.assertTrue(entered.wait(4))
                other = Catalog(Path(self.tmp.name))
                with patch('director.catalog.public_url', side_effect=lambda u: u):
                    other.configure_sources({'sources': [{'id': 'test', 'enabled': False, 'name': 'Owner choice', 'interval_hours': 12}]})
            finally:
                release.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            download.assert_not_called()
        source = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertFalse(source['enabled'])
        self.assertEqual(source['name'], 'Owner choice')
        self.assertEqual(source['interval_hours'], 12)
        self.assertEqual(source['cursor'], {})
        self.assertEqual(results[0]['sources'][0]['status'], 'Configuration changed')

    def test_source_counts_exclude_concurrent_personal_imports(self):
        self.only_feed()
        def fetch(url):
            self.catalog.import_shot({'image_base64': base64.b64encode(self.image + b'personal-during-sync').decode()})
            return self.image + b'remote-during-sync', {}
        with patch.object(self.catalog, '_json', return_value={'shots': [self.remote_row()]}), patch.object(self.catalog, '_fetch', side_effect=fetch):
            self.assertEqual(self.catalog.sync()['imported'], 1)
        self.assertEqual(self.catalog.count(), 26)
        source = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertEqual(source['imported'], 1)

    def test_different_source_urls_with_identical_bytes_retain_origin_aliases(self):
        self.only_feed()
        rows = [dict(self.remote_row(), image_url='https://example.org/' + str(index) + '.jpg') for index in range(2)]
        with patch.object(self.catalog, '_json', return_value={'shots': rows}), patch.object(self.catalog, '_fetch', return_value=(self.image + b'shared', {})) as download:
            self.assertEqual(self.catalog.sync()['imported'], 1)
            self.assertEqual(download.call_count, 2)
            download.reset_mock()
            self.assertEqual(self.catalog.sync()['imported'], 0)
            download.assert_not_called()

    def test_another_catalog_instance_and_process_cannot_overlap_sync(self):
        self.only_feed()
        other = Catalog(Path(self.tmp.name))
        self.assertTrue(self.catalog._sync_lease.acquire())
        try:
            self.assertEqual(other.sync()['status'], 'already_running')
            self.assertTrue(other.source_status()['syncing'])
            child = subprocess.run([sys.executable, "-m", "director", "--sync", "--data-dir", self.tmp.name],
                                   cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15, check=True)
            self.assertEqual(json.loads(child.stdout)['status'], 'already_running')
        finally:
            self.catalog._sync_lease.release()
        self.assertFalse(other.source_status()['syncing'])

    def test_interruption_after_insert_keeps_source_count_across_restart(self):
        self.only_feed()
        store = self.catalog._store

        def interrupted_store(*args, **kwargs):
            store(*args, **kwargs)
            raise KeyboardInterrupt

        with patch.object(self.catalog, "_json", return_value={"shots": [self.remote_row()]}), \
             patch.object(self.catalog, "_fetch", return_value=(self.image + b"saved-before-interruption", {})), \
             patch.object(self.catalog, "_store", side_effect=interrupted_store):
            with self.assertRaises(KeyboardInterrupt):
                self.catalog.sync()

        restarted = Catalog(Path(self.tmp.name))
        self.assertEqual(25, restarted.count())
        self.assertEqual(1, self.feed(restarted)["imported"])
        with patch.object(restarted, "_json", return_value={"shots": [self.remote_row()]}), \
             patch.object(restarted, "_fetch") as download:
            self.assertEqual(0, restarted.sync()["imported"])
            download.assert_not_called()
        self.assertEqual(1, self.feed(restarted)["imported"])

    def test_source_edit_after_download_keeps_committed_image_and_rejects_stale_image(self):
        self.only_feed()
        other = Catalog(Path(self.tmp.name))
        first = self.remote_row("First image")
        second = dict(self.remote_row("Second image"), image_url="https://example.org/two.jpg")

        def fetch(url):
            if url == second["image_url"]:
                other.configure_sources({"sources": [{"id": "test", "enabled": False, "interval_hours": 12}]})
            return self.image + url.encode(), {}

        with patch.object(self.catalog, "_json", return_value={"shots": [first, second]}), \
             patch.object(self.catalog, "_fetch", side_effect=fetch):
            result = self.catalog.sync()
        self.assertEqual("partial", result["status"])
        self.assertEqual(1, result["imported"])
        self.assertEqual("Configuration changed", result["sources"][0]["status"])
        self.assertEqual(25, self.catalog.count())
        self.assertEqual(1, self.feed()["imported"])
        self.assertFalse(self.feed()["enabled"])
        self.assertEqual(12, self.feed()["interval_hours"])

    def test_source_switch_clears_progress_and_owner_edits_preserve_it(self):
        self.only_feed()
        with patch.object(self.catalog, "_json", return_value={"shots": [self.remote_row()], "next": "page2.json"}), \
             patch.object(self.catalog, "_fetch", return_value=(self.image + b"old-source", {})):
            self.assertEqual(1, self.catalog.sync()["imported"])
        before_edit = self.feed()
        with patch("director.catalog.socket.getaddrinfo", side_effect=OSError("offline")):
            self.catalog.configure_sources({"sources": [{"id": "test", "name": "Renamed", "interval_hours": 4}]})
        edited = self.feed()
        self.assertEqual(before_edit["cursor"], edited["cursor"])
        self.assertEqual(before_edit["imported"], edited["imported"])
        self.assertAlmostEqual(7200, before_edit["next_run"] - edited["next_run"], places=1)
        self.catalog.configure_sources({"sources": [{"id": "test", "name": "Renamed", "interval_hours": 4}]})
        self.assertEqual(edited, self.feed())
        self.catalog.configure_sources({"sources": [{"id": "test", "url": "https://example.org/new-feed.json"}]})
        changed = self.feed()
        self.assertFalse(changed["initialized"])
        self.assertEqual({}, changed["cursor"])
        self.assertEqual(0, changed["imported"])
        self.assertNotIn("last_success", changed)
        self.assertEqual(25, self.catalog.count())


if __name__ == "__main__":
    unittest.main()
