"""ShotDeck reference behavior using locally generated JPEG fixtures."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from director.catalog import Catalog
from director.server import LocalServer
from director.shotdeck import MAX_ARCHIVE, REFERENCE_RIGHTS, import_deck, initialize_private_feed, private_feed, receive_deck
from media_fixtures import JPEG, PATTERN_JPEG, deck


class ShotDeckImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = Catalog(self.root)

    def test_exact_jpeg_and_scoped_facets_without_inferred_metadata(self):
        self.catalog.import_shot({"image_base64": base64.b64encode(PATTERN_JPEG).decode(), "film": "Synthetic local project"})
        result = import_deck(self.catalog, deck(("Folder/Image 001.JPEG", JPEG)))
        self.assertEqual((result["imported"], result["total"]), (1, 1))
        with self.catalog._db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM browse_changes LIMIT 1").fetchone())
        sid, = result["ids"]
        shot = self.catalog.get(sid)
        self.assertEqual((shot["title"], shot["subject_title"], shot["film"], shot["shot_size"]), ("Image 001.JPEG", "Image 001.JPEG", "", ""))
        self.assertEqual(shot["original_sha256"], hashlib.sha256(JPEG).hexdigest())
        self.assertEqual(self.catalog.media_path(sid).read_bytes(), JPEG)
        self.assertEqual(shot["license"], REFERENCE_RIGHTS)
        scoped = self.catalog.search({"collection":"shotdeck"})
        self.assertEqual(scoped["total"], 1)
        self.assertEqual(scoped["facets"]["film"], [])
        self.assertEqual(self.catalog.search({})["total"], 2)
        edited = self.catalog.update_shot(sid, {"film":"Owner label", "subject_title":"The window", "shot_size":"Wide shot"})
        self.assertEqual(edited["title"], "Wide shot · The window")
        revised = self.catalog.update_shot(sid, {"title":edited["title"], "shot_size":"Close-up"})
        self.assertEqual(revised["title"], "Close-up · The window")
        self.assertEqual(self.catalog.search({"collection":"shotdeck", "film":"Owner label"})["total"], 1)
        for field, wrong in (("license","Public domain"), ("source_name","Other"), ("provenance_kind","personal_import"),
                             ("original_filename","x.jpg"), ("original_sha256","wrong")):
            with self.assertRaises(ValueError):
                self.catalog.update_shot(sid,{field:wrong})

    def test_permitted_defaults_duplicate_paths_and_portable_reimport(self):
        data = deck(("a/still.jpg", JPEG), ("b/other.jpg", JPEG))
        result = import_deck(self.catalog, data, {"film":"My film", "year":"2021", "shot_size":"Two-shot"})
        self.assertEqual((result["imported"], result["total"],len(result["ids"])), (1, 2, 1))
        shot = self.catalog.get(result["ids"][0])
        self.assertEqual(shot["title"],"Two-shot · still.jpg")
        second = Catalog(self.root / "other")
        portable = dict(shot, image_base64=base64.b64encode(JPEG).decode(), license="CC0", source_name="Other")
        restored = second.import_shot(portable)
        self.assertEqual((restored["source_name"], restored["license"], restored["title"]), ("ShotDeck", REFERENCE_RIGHTS, shot["title"]))
        self.assertEqual(restored["original_sha256"], shot["original_sha256"])

    def test_same_bytes_upgrade_original_identity_and_keep_existing_edits(self):
        spoof = self.catalog.import_shot(dict(image_base64=base64.b64encode(JPEG).decode(), title="My note",
                                              source_name="ShotDeck", license="My previous credit"))
        self.assertEqual(self.catalog.search({"collection":"shotdeck"})["total"], 0)
        result = import_deck(self.catalog, deck(("incoming.jpg", JPEG)))
        self.assertEqual(result["ids"], [spoof["id"]])
        upgraded = self.catalog.get(spoof["id"])
        self.assertEqual(upgraded["title"], "My note")
        self.assertEqual(upgraded["prior_provenance"]["license"], "My previous credit")
        self.assertEqual(upgraded["provenance_kind"], "shotdeck_reference")
        later = self.catalog.import_shot(dict(image_base64=base64.b64encode(JPEG).decode(), license="Public domain"))
        self.assertEqual(later["license"], REFERENCE_RIGHTS)

    def test_private_import_restores_exact_reference_and_preserves_existing_edits(self):
        initialize_private_feed(self.catalog)
        sid, = import_deck(self.catalog, deck(("frame.jpg", JPEG)))["ids"]
        self.catalog.update_shot(sid, {"subject_title": "My framing note", "shot_size": "Close-up"})
        source = "https://shotdeck.com/shots?shotId=AbCd1234"
        payload = {"provenance_kind": "shotdeck_reference", "source_url": source,
                   "original_sha256": hashlib.sha256(JPEG).hexdigest(),
                   "image_base64": base64.b64encode(JPEG).decode(), "title": "Incoming title"}
        linked = self.catalog.import_shot(payload)
        self.assertEqual((linked["id"], linked["title"], linked["shotdeck_id"]),
                         (sid, "Close-up · My framing note", "AbCd1234"))
        self.assertEqual(linked["original_provenance"]["source_url"], source)
        self.assertEqual(self.catalog.media_path(sid).read_bytes(), JPEG)
        feed = private_feed(self.catalog, {})["shots"]
        self.assertEqual([(row["id"], row["shotdeck_id"], row["source_url"]) for row in feed],
                         [(sid, "AbCd1234", source)])

        self.assertEqual(self.catalog.import_shot(payload), linked)
        self.assertEqual(import_deck(self.catalog, deck(("renamed.jpg", JPEG)))["imported"], 0)
        self.assertEqual(Catalog(self.root).get(sid), linked)
        other = Catalog(self.root / "restored")
        restored = other.import_shot(dict(linked, image_base64=payload["image_base64"]))
        self.assertEqual((restored["id"], restored["source_url"], restored["shotdeck_id"], restored["title"]),
                         (sid, source, "AbCd1234", linked["title"]))

        conflicting = "https://shotdeck.com/shots?shotId=Other123"
        with self.assertRaisesRegex(ValueError, "different ShotDeck source"):
            self.catalog.import_shot(dict(payload, source_url=conflicting))
        for patch in ({"source_url": conflicting}, {"shotdeck_id": "Other123"}):
            with self.assertRaisesRegex(ValueError, "read-only"):
                self.catalog.update_shot(sid, patch)
        self.assertEqual(self.catalog.get(sid), linked)

    def test_exact_reference_rejects_unmatched_bytes_and_noncanonical_links(self):
        source = "https://shotdeck.com/shots?shotId=AbCd1234"
        payload = {"provenance_kind": "shotdeck_reference", "source_url": source, "shotdeck_id": "AbCd1234",
                   "original_sha256": hashlib.sha256(JPEG).hexdigest(),
                   "image_base64": base64.b64encode(JPEG).decode()}
        for patch in ({"source_url": "https://shotdeck.com.evil.example/shots?shotId=AbCd1234"},
                      {"source_url": source + "&token=extra"}, {"shotdeck_id": "Other123"},
                      {"original_sha256": ""}, {"original_sha256": hashlib.sha256(PATTERN_JPEG).hexdigest()}):
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "ShotDeck shot URL"):
                self.catalog.import_shot(dict(payload, **patch))
        self.assertEqual(self.catalog.shotdeck_count(), 0)
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])

    def test_all_or_nothing_and_contained_media(self):
        for filename, junk in (("bad.jpg", b"invalid"), ("../escape.jpg", JPEG), ("manifest.json", b"{}")):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                import_deck(self.catalog, deck(("first.jpg", JPEG), (filename, junk)))
            self.assertEqual(self.catalog.search({"collection":"shotdeck"})["total"],0)
            self.assertEqual(list(self.catalog.media_dir.iterdir()),[])
        src = deck(("good.jpg", JPEG)).getvalue()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            receive_deck(self.catalog, io.BytesIO(src[:-15]), len(src))
        with self.assertRaises(ValueError):
            receive_deck(self.catalog, io.BytesIO(), MAX_ARCHIVE + 1)

    def test_concurrent_and_restart_safe(self):
        src = deck(("good.jpg", JPEG)).getvalue()
        def add(_):
            cat = Catalog(self.root)
            return import_deck(cat, io.BytesIO(src))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(add, range(2)))
        self.assertEqual(sorted(r["imported"] for r in results), [0,1])
        self.assertEqual(results[0]["ids"],results[1]["ids"])
        self.assertEqual(add(0)["imported"], 0)

    def test_live_loopback_raw_zip_route(self):
        with LocalServer(0,self.root/"server",schedule=False) as server:
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                data = deck(("test.jpg",JPEG)).getvalue()
                base = {"Origin":server.origin, "X-Director-Token":server.token, "Content-Type":"application/zip"}
                loopback = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                def post(headers, body=b""):
                    req = urllib.request.Request(server.origin+"/api/shotdeck/import?shot_size=Wide+shot",
                                                 data=body, headers=headers, method="POST")
                    return loopback.open(req, timeout=5)
                for override, status in (({"Origin":"https://example.org"},403),({"X-Director-Token":"invalid"},403),
                                         ({"Content-Type":"application/json"},415)):
                    with self.assertRaises(urllib.error.HTTPError) as raised:
                        post(dict(base,**override))
                    self.assertEqual(raised.exception.code,status)
                with post(base, data) as res:
                    self.assertEqual(res.status,201)
                    sid, = json.load(res)["ids"]
                with loopback.open(server.origin + "/api/shotdeck/feed", timeout=5) as response:
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    page = json.load(response)
                shot, = page["shots"]
                self.assertIsNone(page["next"])
                self.assertEqual(set(shot), {"id", "title", "shot_size", "film", "year", "added_at", "image_url"})
                self.assertEqual((shot["id"], shot["title"], shot["shot_size"], shot["image_url"]),
                                 (sid, "Wide shot · test.jpg", "Wide shot", "/media/" + sid))
                with loopback.open(server.origin + shot["image_url"], timeout=5) as response:
                    self.assertEqual(response.read(),JPEG)
                provider_url = "https://shotdeck.com/shots?shotId=AbCd1234"
                exact = {"provenance_kind": "shotdeck_reference", "source_url": provider_url,
                         "original_sha256": hashlib.sha256(JPEG).hexdigest(),
                         "image_base64": base64.b64encode(JPEG).decode()}
                request = urllib.request.Request(server.origin + "/api/shots", method="POST",
                                                 headers=dict(base, **{"Content-Type": "application/json"}),
                                                 data=json.dumps(exact).encode())
                with loopback.open(request, timeout=5) as response:
                    linked = json.load(response)
                self.assertEqual((linked["id"], linked["source_url"], linked["shotdeck_id"]),
                                 (sid, provider_url, "AbCd1234"))
                with loopback.open(server.origin + "/api/shotdeck/feed", timeout=5) as response:
                    linked, = json.load(response)["shots"]
                self.assertEqual((linked["id"], linked["source_url"], linked["shotdeck_id"]),
                                 (sid, provider_url, "AbCd1234"))
                for query in ("limit=0", "limit=101", "cursor=-1", "cursor=1.5", "cursor=9223372036854775808"):
                    with self.assertRaises(urllib.error.HTTPError) as invalid:
                        loopback.open(server.origin + "/api/shotdeck/feed?" + query, timeout=5)
                    self.assertEqual(invalid.exception.code, 400)
            finally:
                server.shutdown()
                thread.join(5)

    def test_private_feed_keyset_backfill_promotion_and_inbox_arrivals(self):
        from urllib.parse import parse_qsl, urlsplit
        # Start with an older workspace, then reopen it with the feed enabled.
        personal = self.catalog.import_shot(dict(image_base64=base64.b64encode(JPEG).decode()))
        old, = import_deck(self.catalog, deck(("old.jpg", PATTERN_JPEG)))["ids"]
        initialize_private_feed(self.catalog)
        self.assertEqual([s["id"] for s in private_feed(self.catalog, {})["shots"]], [old])
        self.assertEqual(import_deck(self.catalog, deck(("promoted.jpg", JPEG)))["ids"], [personal["id"]])
        first = private_feed(self.catalog, {"limit": "1"})
        self.assertEqual([s["id"] for s in first["shots"]], [personal["id"]])
        cursor = dict(parse_qsl(urlsplit(first["next"]).query))

        third_image = JPEG[:2] + b"\xff\xfe\x00\x03A" + JPEG[2:]
        archive = self.root / "shotdeck-inbox" / "new.zip"
        archive.write_bytes(deck(("new - full shot.jpg", third_image)).getvalue())
        self.assertEqual(self.catalog.sync()["shotdeck_inbox"]["imported"], 1)
        reopened = Catalog(self.root)
        initialize_private_feed(reopened)
        final = private_feed(reopened, cursor)
        self.assertEqual([s["id"] for s in final["shots"]], [old])
        self.assertIsNone(final["next"])
        head = private_feed(reopened, {})["shots"]
        self.assertEqual([s["id"] for s in head[1:]], [personal["id"], old])
        self.assertEqual(head[0]["shot_size"], "Full shot")
        reopened.update_shot(old, {"subject_title": "Edited local title"})
        self.assertEqual(private_feed(reopened, {})["shots"][-1]["title"], "Edited local title")
        self.assertEqual(import_deck(reopened, deck(("old.jpg", PATTERN_JPEG)))["imported"], 0)
        self.assertEqual(len(private_feed(reopened, {})["shots"]), 3)

    def test_private_feed_omits_unrelated_retired_and_missing_media(self):
        initialize_private_feed(self.catalog)
        self.catalog.import_shot(dict(image_base64=base64.b64encode(JPEG).decode(), source_name="ShotDeck"))
        self.assertEqual(private_feed(self.catalog, {}), {"shots": [], "next": None})
        missing, = import_deck(self.catalog, deck(("lost.jpg", JPEG)))["ids"]
        retired, = import_deck(self.catalog, deck(("retired.jpg", PATTERN_JPEG)))["ids"]
        self.catalog.media_path(missing).unlink()
        with self.catalog._db() as db:
            db.execute("INSERT INTO retired_catalog_shots VALUES (?)", (retired,))
        self.assertEqual(private_feed(self.catalog, {}), {"shots": [], "next": None})

    def test_inbox_retries_changed_file_and_keeps_original_across_restarts(self):
        self.assertEqual(self.catalog.source_status()["sources"], [])
        folder = self.root / "shotdeck-inbox"
        source = folder / "my-deck.zip"
        original = deck(("frame.jpg", JPEG)).getvalue()
        source.write_bytes(original[:-15])
        partial = self.catalog.sync()
        self.assertEqual((partial["status"], partial["shotdeck_inbox"]["retrying"]), ("partial", 1))
        self.assertEqual(self.catalog.sync()["shotdeck_inbox"]["attempted"], 0)
        source.write_bytes(original)
        self.assertEqual(self.catalog.sync()["shotdeck_inbox"]["imported"], 1)
        self.assertEqual(source.read_bytes(), original)
        reopened = Catalog(self.root)
        self.assertEqual(reopened.sync(), {"status":"complete","sources":[],"imported":0})
        self.assertEqual(reopened.source_status()["shotdeck_inbox"]["imported_decks"], 1)
        self.assertEqual(reopened.source_status()["shotdeck_inbox"]["retrying"], 0)
        self.assertEqual(reopened.source_status()["sources"], [])

    def test_inbox_rolls_back_if_writer_modifies_file_before_commit(self):
        import os
        from unittest.mock import patch
        from director.shotdeck import refresh_inbox
        file = self.root / "shotdeck-inbox" / "new.zip"
        file.write_bytes(deck(("frame.jpg", JPEG)).getvalue())
        real_store = self.catalog._store
        def change_during_import(*args, **kwargs):
            result = real_store(*args, **kwargs)
            info = file.stat()
            os.utime(file, ns=(info.st_atime_ns, info.st_mtime_ns + 3_000_000_000))
            return result
        with patch.object(self.catalog, "_store", side_effect=change_during_import):
            failure = refresh_inbox(self.catalog)
        self.assertEqual(failure["retrying"], 1)
        self.assertIn("changed",failure["last_error"])
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        self.assertEqual(self.catalog.search({"collection":"shotdeck"})["total"], 0)
        self.assertEqual(refresh_inbox(self.catalog)["imported"], 1)

    def test_inbox_work_is_bounded_and_removed_files_do_not_accumulate_history(self):
        from director.shotdeck import INBOX_BATCH, refresh_inbox
        folder = self.root / "shotdeck-inbox"
        for index in range(INBOX_BATCH + 1):
            (folder / f"deck-{index}.zip").write_bytes(deck(("frame.jpg", JPEG)).getvalue())
        (folder / "download.zip.part").write_bytes(b"partial")
        first = refresh_inbox(self.catalog)
        self.assertEqual((first["processed"],first["queued"],first["imported"]),(INBOX_BATCH,1,1))
        second = refresh_inbox(self.catalog)
        self.assertEqual((second["processed"],second["queued"],second["imported_decks"]),(1,0,INBOX_BATCH+1))
        (folder/"deck-0.zip").unlink()
        self.assertEqual(refresh_inbox(self.catalog)["imported_decks"], INBOX_BATCH)
        self.assertEqual(self.catalog.search({"collection":"shotdeck"})["total"], 1)
