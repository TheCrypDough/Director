"""ShotDeck reference behavior using locally generated image fixtures."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import lzma
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

from director.catalog import Catalog
from director.desk import Desk
from director.reference_privacy import is_private_shotdeck_reference
from director.server import LocalServer
from director.shotdeck import (MAX_ARCHIVE, REFERENCE_RIGHTS, SOURCE_HOME, import_deck,
                               initialize_private_feed, private_feed, receive_deck)
from media_fixtures import JPEG, PATTERN_JPEG, PNG, deck


class ShotDeckImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = Catalog(self.root)

    def test_inbox_continues_after_a_decoder_rejects_one_archive(self):
        self.assert_inbox_continues_after_decoder_error(lzma.LZMAError)

    def test_inbox_continues_after_a_zstd_decoder_error(self):
        try:
            from compression.zstd import ZstdError
        except ImportError:
            self.skipTest("This Python does not support Zstandard ZIP members.")
        self.assert_inbox_continues_after_decoder_error(ZstdError)

    def test_inbox_rejects_a_directory_replaced_during_enumeration(self):
        root = self.root.resolve()
        watched, replacement = root / "Chosen exports", root / "Different exports"
        watched.mkdir()
        replacement.mkdir()
        (replacement / "Different export.zip").write_bytes(deck(("Different frame.jpg", JPEG)).getvalue())
        self.catalog.set_shotdeck_inbox(watched)
        scan = os.scandir

        def replace_on_scan(path):
            if Path(path) == watched:
                watched.rename(root / "Original folder moved here")
                replacement.rename(watched)
            return scan(path)

        with patch.object(os, "scandir", replace_on_scan):
            result = self.catalog.sync()
        self.assertEqual((result["status"], result["imported"]), ("partial", 0))
        self.assertIn("inbox changed", result["shotdeck_inbox"]["last_error"])
        self.assertEqual(self.catalog.search({"collection": "shotdeck"})["total"], 0)

    def test_inbox_rolls_back_clip_if_sidecar_changes_after_poster_is_staged(self):
        inbox = self.catalog.shotdeck_inbox_path()
        clip = inbox / "Motion.mp4"
        raw = b"\x00\x00\x00\x18ftypfixture MP4 bytes"
        clip.write_bytes(raw)
        sidecar = inbox / "Motion.mp4.metadata.json"
        metadata = json.dumps({"original_sha256": hashlib.sha256(raw).hexdigest(),
                               "source_url": "https://shotdeck.com/shots?shotId=TestMP4A"})
        sidecar.write_text(metadata, encoding="utf-8")
        store = self.catalog._store
        desk = Desk(self.root, self.catalog)

        def change_after_storing_poster(*args, **kwargs):
            shot = store(*args, **kwargs)
            sidecar.write_text(metadata + "\n", encoding="utf-8")
            return shot

        def decode(args, **_kwargs):
            if args[-1] != "-":
                Path(args[-1]).write_bytes(JPEG)

        with patch.object(Desk, "ffmpeg", side_effect=decode):
            with patch.object(self.catalog, "_store", side_effect=change_after_storing_poster):
                failed = self.catalog.sync()["shotdeck_inbox"]
            self.assertEqual((failed["imported_clips"], failed["processed_clips"], failed["retrying"]), (0, 0, 1))
            self.assertIn("unchanged during import", failed["last_error"])
            self.assertEqual(self.catalog.count(), 0)
            self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
            self.assertEqual(list(desk.dir.iterdir()), [])
            self.assertEqual(desk.handle("GET", "/api/desk/state", {})["clips"], {})

            retried = self.catalog.sync()["shotdeck_inbox"]
        self.assertEqual((retried["imported_clips"], retried["processed_clips"], retried["retrying"]), (1, 1, 0))
        shot, = self.catalog.search({})["shots"]
        self.assertEqual(desk.clip_path(shot["id"]).read_bytes(), raw)

    def assert_inbox_continues_after_decoder_error(self, decoder_error):
        inbox = self.catalog.shotdeck_inbox_path()
        (inbox / "First.zip").write_bytes(deck(("Unreadable.jpg", JPEG)).getvalue())
        (inbox / "Second.zip").write_bytes(deck(("Readable.jpg", PATTERN_JPEG)).getvalue())
        read = zipfile.ZipFile.read

        def decode(archive, member, *args, **kwargs):
            if member.filename == "Unreadable.jpg":
                raise decoder_error("Unreadable test member")
            return read(archive, member, *args, **kwargs)

        with patch.object(zipfile.ZipFile, "read", decode):
            batch = self.catalog.sync()
        self.assertEqual((batch["status"], batch["imported"]), ("partial", 1))
        inbox_status = batch["shotdeck_inbox"]
        self.assertEqual((inbox_status["attempted"], inbox_status["processed"], inbox_status["retrying"]), (2, 1, 1))
        self.assertTrue(inbox_status["last_error"].startswith("First.zip:"))
        shot, = self.catalog.search({"collection": "shotdeck"})["shots"]
        self.assertEqual(self.catalog.media_path(shot["id"]).read_bytes(), PATTERN_JPEG)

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

    def test_mixed_deck_preserves_png_original_and_deduplicates_by_bytes(self):
        initialize_private_feed(self.catalog)
        png_name = "02 - An Annex [Full shot].PNG"
        data = deck(("01 - An Annex.jpg", JPEG), ("Nested/" + png_name, PNG), ("duplicate.png", PNG))
        archive = self.root / "Owner-chosen deck.zip"
        archive.write_bytes(data.getvalue())

        result = import_deck(self.catalog, archive)
        self.assertEqual((result["imported"], result["total"]), (2, 3))
        jpeg_id, png_id = result["ids"]
        shot = self.catalog.get(png_id)
        self.assertEqual((shot["original_filename"], shot["subject_title"], shot["film"]), (png_name, png_name, ""))
        self.assertEqual(shot["shot_size"], "Full shot")
        self.assertTrue(is_private_shotdeck_reference(shot))
        self.assertEqual((shot["source_url"], shot["license"]), (SOURCE_HOME, REFERENCE_RIGHTS))
        self.assertEqual(shot["original_sha256"], hashlib.sha256(PNG).hexdigest())
        self.assertEqual(self.catalog.media_path(png_id).suffix, ".png")
        self.assertEqual(self.catalog.media_path(png_id).read_bytes(), PNG)
        self.assertEqual(self.catalog.media_path(jpeg_id).read_bytes(), JPEG)
        self.assertEqual(archive.read_bytes(), data.getvalue())
        self.assertEqual({row["id"] for row in private_feed(self.catalog, {})["shots"]}, {jpeg_id, png_id})
        self.assertEqual(import_deck(self.catalog, deck(("renamed.png", PNG))),
                         {"imported": 0, "total": 1, "ids": [png_id]})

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
        bad_png_crc = PNG[:-1] + bytes([PNG[-1] ^ 1])
        for filename, junk in (("bad.jpg", b"invalid"), ("truncated.png", PNG[:-1]),
                               ("bad-crc.png", bad_png_crc),
                               ("jpeg-with-png-name.png", JPEG), ("png-with-jpeg-name.jpg", PNG),
                               ("../escape.jpg", JPEG), ("manifest.json", b"{}")):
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
                data = deck(("test.jpg", JPEG), ("test.png", PNG)).getvalue()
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
                    with raised.exception as error:
                        self.assertEqual(error.code, status)
                with post(base, data) as res:
                    self.assertEqual(res.status,201)
                    sid, png_id = json.load(res)["ids"]
                with loopback.open(server.origin + "/api/shotdeck/feed", timeout=5) as response:
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    page = json.load(response)
                shots = {shot["id"]: shot for shot in page["shots"]}
                self.assertEqual(set(shots), {sid, png_id})
                shot = shots[sid]
                self.assertIsNone(page["next"])
                self.assertEqual(set(shot), {"id", "title", "shot_size", "film", "year", "added_at", "image_url"})
                self.assertEqual((shot["id"], shot["title"], shot["shot_size"], shot["image_url"]),
                                 (sid, "Wide shot · test.jpg", "Wide shot", "/media/" + sid))
                with loopback.open(server.origin + shot["image_url"], timeout=5) as response:
                    self.assertEqual(response.read(),JPEG)
                with loopback.open(server.origin + shots[png_id]["image_url"], timeout=5) as response:
                    self.assertEqual(response.headers.get_content_type(), "image/png")
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual(response.read(), PNG)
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
                    linked = next(shot for shot in json.load(response)["shots"] if shot["id"] == sid)
                self.assertEqual((linked["id"], linked["source_url"], linked["shotdeck_id"]),
                                 (sid, provider_url, "AbCd1234"))
                for query in ("limit=0", "limit=101", "cursor=-1", "cursor=1.5", "cursor=9223372036854775808"):
                    with self.assertRaises(urllib.error.HTTPError) as invalid:
                        loopback.open(server.origin + "/api/shotdeck/feed?" + query, timeout=5)
                    with invalid.exception as error:
                        self.assertEqual(error.code, 400)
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
        self.assertEqual(private_feed(self.catalog, {}), {"shots": [], "next": None, "revision": 0})
        missing, = import_deck(self.catalog, deck(("lost.jpg", JPEG)))["ids"]
        retired, = import_deck(self.catalog, deck(("retired.jpg", PATTERN_JPEG)))["ids"]
        self.catalog.media_path(missing).unlink()
        with self.catalog._db() as db:
            db.execute("INSERT INTO retired_catalog_shots VALUES (?)", (retired,))
        self.assertEqual(private_feed(self.catalog, {}),
                         {"shots": [], "next": None, "revision": self.catalog.shotdeck_status()["revision"]})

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

    def test_mixed_inbox_deck_links_exact_png_and_applies_explicit_labels(self):
        initialize_private_feed(self.catalog)
        folder = self.root / "shotdeck-inbox"
        archive = folder / "deck.ZIP"
        original = deck(("Frame [Full shot].png", PNG), ("duplicate.png", PNG), ("other.jpg", JPEG)).getvalue()
        archive.write_bytes(original)
        source = "https://shotdeck.com/shots?shotId=AbCd1234"
        sidecar = folder / "deck.ZIP.metadata.json"
        sidecar.write_text(json.dumps({hashlib.sha256(PNG).hexdigest().upper(): {
            "source_url": source, "shotdeck_id": "AbCd1234", "shot_size": "MCU", "film": "The Annex",
            "shot_type": ["Establishing shot", "Establishing shot"],
        }}), encoding="utf-8-sig")
        original_metadata = sidecar.read_bytes()

        result = self.catalog.sync()["shotdeck_inbox"]
        self.assertEqual((result["imported"], result["enriched"], result["retrying"]), (2, 0, 0))
        entries = {shot["shot_size"]: shot for shot in private_feed(self.catalog, {})["shots"]}
        linked = entries["Medium close-up"]
        self.assertEqual((linked["source_url"], linked["shotdeck_id"], linked["film"]), (source, "AbCd1234", "The Annex"))
        shot = self.catalog.get(linked["id"])
        self.assertEqual((shot["shot_type"], shot["license"]), (["Establishing shot"], REFERENCE_RIGHTS))
        self.assertEqual(shot["original_provenance"]["source_url"], source)
        self.assertEqual(self.catalog.media_path(shot["id"]).read_bytes(), PNG)
        other = self.catalog.get(entries[""]["id"])
        self.assertEqual((other["source_url"], other["shot_type"]), (SOURCE_HOME, []))
        self.assertNotIn("shotdeck_id", other)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(sidecar.read_bytes(), original_metadata)

    def test_late_inbox_metadata_enriches_existing_without_clobbering_reviewed_fields(self):
        initialize_private_feed(self.catalog)
        folder = self.root / "shotdeck-inbox"
        archive = folder / "arrivals.zip"
        unlabeled = JPEG[:2] + b"\xff\xfe\x00\x03A" + JPEG[2:]
        archive.write_bytes(deck(("reviewed.jpg", JPEG), ("reviewed blank.jpg", PATTERN_JPEG),
                                 ("waiting.jpg", unlabeled)).getvalue())
        self.assertEqual(self.catalog.sync()["imported"], 3)
        originals = {row["original_filename"]: row for row in self.catalog.search({"collection": "shotdeck"})["shots"]}
        reviewed = self.catalog.update_shot(originals["reviewed.jpg"]["id"], {
            "subject_title": "Owner's title", "shot_size": "Wide shot", "shot_type": ["Owner's classification"],
            "film": "Owner's film", "description": "Local notes",
        })
        blank = self.catalog.update_shot(originals["reviewed blank.jpg"]["id"], {"shot_size": "", "shot_type": []})
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [blank["id"]]})
        sidecar = folder / "arrivals.zip.metadata.json"
        sidecar.write_text(json.dumps({
            hashlib.sha256(data).hexdigest(): {
                "source_url": f"https://shotdeck.com/shots?shotId=AbCd123{index}",
                "shot_size": "Close-up", "shot_type": ["Two-shot"],
            } for index, data in enumerate((JPEG, PATTERN_JPEG, unlabeled))
        }), encoding="utf-8")

        reopened = Catalog(self.root)
        result = reopened.sync()["shotdeck_inbox"]
        self.assertEqual((result["imported"], result["enriched"], result["retrying"]), (0, 3, 0))
        for index, before, data in ((0, reviewed, JPEG), (1, blank, PATTERN_JPEG)):
            after = reopened.get(before["id"])
            self.assertEqual(after["shotdeck_id"], f"AbCd123{index}")
            for key in ("title", "film", "description", "shot_size", "shot_type", "metadata_edited_at",
                        "added_at", "original_filename", "original_sha256", "license"):
                self.assertEqual(after[key], before[key])
            self.assertEqual(reopened.media_path(after["id"]).read_bytes(), data)
        self.assertEqual(reopened.get(blank["id"])["lifecycle_state"], "archived")
        waiting = reopened.get(originals["waiting.jpg"]["id"])
        self.assertEqual((waiting["shot_size"], waiting["shot_type"]), ("Close-up", ["Two-shot"]))
        self.assertEqual(waiting["added_at"], originals["waiting.jpg"]["added_at"])
        gallery = reopened.search({"collection": "shotdeck", "shot_size": "Close-up"})
        self.assertEqual([shot["id"] for shot in gallery["shots"]], [waiting["id"]])
        self.assertEqual(reopened.sync(), {"status": "complete", "imported": 0, "sources": []})
        sidecar.write_text(sidecar.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertEqual(reopened.sync()["shotdeck_inbox"]["enriched"], 0)
        self.assertEqual(reopened.get(waiting["id"]), waiting)

    def test_inbox_technical_labels_are_searchable_and_scope_release_details(self):
        from director.title_details import TitleDetails
        folder = self.root / "shotdeck-inbox"
        (folder / "set.zip").write_bytes(deck(("a.jpg", JPEG), ("b.jpg", PATTERN_JPEG)).getvalue())
        labels = {"film": "The Annex", "year": 2026, "media_type": "movie",
                  "lens": "35 mm", "camera": "Studio camera", "aspect_ratio": "1.85:1",
                  "time_period": "1970s", "director": "A. North", "tags": ["Collection: Rain, glass"]}
        sidecar = folder / "set.zip.metadata.json"
        sidecar.write_text(json.dumps({
            hashlib.sha256(JPEG).hexdigest(): dict(labels, source_url="https://shotdeck.com/shots?shotId=AbCd1234",
                                                   shot_size="Medium two-shot", title="Two passengers",
                                                   description="Wet road", lighting="Window light", colors=["Cyan"],
                                                   source_timecode="00:02:45:18", source_timecode_fps=24),
            hashlib.sha256(PATTERN_JPEG).hexdigest(): dict(labels, source_url="https://shotdeck.com/shots?shotId=AbCd1235",
                                                           lens="85 mm", shot_size="Wide shot"),
        }), encoding="utf-8")
        result = self.catalog.sync()
        self.assertEqual(result["imported"], 2, result)
        filters = dict(collection="shotdeck", film="The Annex", tag="Collection: Rain, glass",
                       time_period="1970s", lens="35 MM", camera="studio camera", aspect_ratio="1.85:1")
        opened = Catalog(self.root)
        shot, = opened.search(filters)["shots"]
        self.assertEqual((shot["year"], shot["media_type"], shot["director"]), ("2026", "Movie", "A. North"))
        self.assertEqual((shot["subject_title"], shot["shot_size"], shot["description"], shot["colors"]),
                         ("Two passengers", "Medium two-shot", "Wet road", ["Cyan"]))
        self.assertEqual((shot["source_timecode"], shot["source_timecode_fps"]), ("00:02:45:18", 24))
        self.assertEqual(opened.media_path(shot["id"]).read_bytes(), JPEG)
        details = TitleDetails(opened)
        edition, = details.list(filters)["editions"]
        self.assertEqual((edition["cover"], edition["cover_size"]), (shot["image_url"], shot["shot_size"]))
        self.assertEqual(details.list(dict(filters, time_period="2026"))["editions"], [])
        opened.update_shot(shot["id"], {"time_period": "1980s"})
        self.assertEqual(opened.search(filters)["total"], 0)
        self.assertEqual(opened.search(dict(filters, time_period="1980s"))["total"], 1)

    def test_bad_inbox_metadata_rolls_back_and_repair_or_removal_retries_immediately(self):
        folder = self.root / "shotdeck-inbox"
        archive = folder / "new.zip"
        archive.write_bytes(deck(("first.jpg", JPEG), ("second.jpg", PATTERN_JPEG)).getvalue())
        sidecar = folder / "new.zip.metadata.json"
        digest = hashlib.sha256(JPEG).hexdigest()
        entry = {"source_url": "https://shotdeck.com/shots?shotId=AbCd1234", "shot_size": "Close-up"}
        problems = (
            ("valid UTF-8 JSON", "{"),
            ("duplicate key", f'{{"{digest}":{json.dumps(entry)},"{digest}":{json.dumps(entry)}}}'),
            ("duplicate image SHA-256", json.dumps({digest: entry, digest.upper(): entry})),
            ("do not match", json.dumps({digest: entry, "0"*64: entry})),
            ("accept only", json.dumps({digest: dict(entry, license="Public domain")})),
            ("recognized framing label", json.dumps({digest: dict(entry, shot_size="Maybe quite wide")})),
            ("text labels", json.dumps({digest: dict(entry, shot_type="Establishing shot")})),
            ("text labels", json.dumps({digest: dict(entry, tags=[""])})),
            ("printable", json.dumps({digest: dict(entry, lens={"mm": 28})})),
            ("four digits", json.dumps({digest: dict(entry, year=True)})),
            ("Media type", json.dumps({digest: dict(entry, media_type="Unsupported")})),
            ("exact ShotDeck shot URL", json.dumps({digest: dict(entry, source_url="https://shotdeck.com/")})),
            ("exact ShotDeck shot URL", json.dumps({digest: dict(entry, shotdeck_id="Wrong123")})),
        )
        for expected, invalid in problems:
            with self.subTest(expected=expected):
                sidecar.write_text(invalid, encoding="utf-8")
                result = self.catalog.sync()
                self.assertEqual(result["status"], "partial")
                self.assertIn(expected, result["shotdeck_inbox"]["last_error"])
                self.assertEqual(self.catalog.shotdeck_count(), 0)
                self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
                self.assertEqual(self.catalog.sync()["shotdeck_inbox"]["attempted"], 0)
        sidecar.write_text(json.dumps({digest: entry}), encoding="utf-8")
        self.assertEqual(self.catalog.sync()["shotdeck_inbox"]["imported"], 2)
        sidecar.unlink()
        retry = self.catalog.sync()["shotdeck_inbox"]
        self.assertEqual((retry["imported"], retry["enriched"], retry["retrying"]), (0, 0, 0))
        linked = self.catalog.get("shot-" + digest[:20])
        self.assertEqual((linked["source_url"], linked["license"]), (entry["source_url"], REFERENCE_RIGHTS))

    def test_inbox_metadata_conflict_with_another_deck_preserves_the_original_link(self):
        folder = self.root / "shotdeck-inbox"
        digest = hashlib.sha256(JPEG).hexdigest()
        original_url = "https://shotdeck.com/shots?shotId=AbCd1234"
        (folder / "first.zip").write_bytes(deck(("first.jpg", JPEG)).getvalue())
        (folder / "first.zip.metadata.json").write_text(json.dumps({digest: {"source_url": original_url}}), encoding="utf-8")
        self.assertEqual(self.catalog.sync()["imported"], 1)
        first = self.catalog.get("shot-" + digest[:20])

        (folder / "second.zip").write_bytes(deck(("new.jpg", PATTERN_JPEG), ("same.jpg", JPEG)).getvalue())
        bad = folder / "second.zip.metadata.json"
        bad.write_text(json.dumps({digest: {
            "source_url": "https://shotdeck.com/shots?shotId=Wrong123", "shot_size": "Wide shot",
        }}), encoding="utf-8")
        failed = self.catalog.sync()
        self.assertEqual(failed["status"], "partial")
        self.assertIn("different ShotDeck source", failed["shotdeck_inbox"]["last_error"])
        self.assertEqual(self.catalog.shotdeck_count(), 1)
        self.assertEqual(self.catalog.get(first["id"]), first)
        self.assertEqual(len(list(self.catalog.media_dir.iterdir())), 1)
        bad.unlink()
        self.assertEqual(self.catalog.sync()["imported"], 1)
        self.assertEqual(self.catalog.get(first["id"]), first)

    def test_inbox_rolls_back_if_sidecar_changes_before_commit(self):
        import os
        from unittest.mock import patch

        folder = self.root / "shotdeck-inbox"
        (folder / "deck.zip").write_bytes(deck(("frame.jpg", JPEG)).getvalue())
        self.assertEqual(self.catalog.sync()["imported"], 1)
        digest = hashlib.sha256(JPEG).hexdigest()
        sid = "shot-" + digest[:20]
        source = "https://shotdeck.com/shots?shotId=AbCd1234"
        sidecar = folder / "deck.zip.metadata.json"
        sidecar.write_text(json.dumps({digest: {"source_url": source}}), encoding="utf-8")
        real_enrich = self.catalog._enrich_inbox_shot

        def change_during_enrichment(*args, **kwargs):
            result = real_enrich(*args, **kwargs)
            info = sidecar.stat()
            os.utime(sidecar, ns=(info.st_atime_ns, info.st_mtime_ns + 3_000_000_000))
            return result

        with patch.object(self.catalog, "_enrich_inbox_shot", side_effect=change_during_enrichment):
            failed = self.catalog.sync()["shotdeck_inbox"]
        self.assertEqual((failed["retrying"], failed["enriched"]), (1, 0))
        self.assertIn("metadata sidecar", failed["last_error"])
        self.assertEqual(self.catalog.get(sid)["source_url"], SOURCE_HOME)
        self.assertEqual(self.catalog.sync()["shotdeck_inbox"]["enriched"], 1)
        self.assertEqual(self.catalog.get(sid)["source_url"], source)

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

    def test_manual_inbox_process_is_local_bounded_and_repeat_safe(self):
        from director.shotdeck import MANUAL_INBOX_BATCH

        initialize_private_feed(self.catalog)
        self.catalog.configure_sources({"sources": [{
            "name": "Synthetic due feed", "url": "https://feed.example.invalid/index.json", "enabled": True,
        }]})
        folder = self.root / "shotdeck-inbox"
        archive = deck(("frame.jpg", JPEG)).getvalue()
        for index in range(MANUAL_INBOX_BATCH + 1):
            (folder / f"deck-{index:02}.zip").write_bytes(archive)
        digest = hashlib.sha256(JPEG).hexdigest()
        source = "https://shotdeck.com/shots?shotId=EXACT123"
        (folder / "deck-00.zip.metadata.json").write_text(json.dumps({digest: {"source_url": source}}))

        with patch.object(self.catalog, "_refresh_source", side_effect=AssertionError("Unexpected feed access")) as feed:
            result = self.catalog.sync(inbox_only=True)
            self.assertEqual(result["sources"], [])
            self.assertEqual(result["shotdeck_inbox"]["processed"], MANUAL_INBOX_BATCH)
            self.assertEqual(result["shotdeck_inbox"]["queued"], 1)
            second = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
            repeat = self.catalog.sync(inbox_only=True)["shotdeck_inbox"]
            feed.assert_not_called()

        self.assertEqual((second["processed"], second["queued"], second["imported"]), (1, 0, 0))
        self.assertEqual((repeat["attempted"], repeat["queued"]), (0, 0))
        shots = private_feed(self.catalog, {})["shots"]
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0]["source_url"], source)
        self.assertEqual(self.catalog.get(shots[0]["id"])["original_sha256"], digest)

    def test_manual_inbox_yields_after_slow_failure_and_preserves_backoff(self):
        folder = self.root / "shotdeck-inbox"
        for name in ("first.zip", "second.zip"):
            (folder / name).write_bytes(deck(("frame.jpg", JPEG)).getvalue())

        with patch("director.shotdeck.time.monotonic", side_effect=(0, 120)), \
                patch("director.shotdeck.time.time", side_effect=(1000, 1120)), \
                patch("director.shotdeck.import_inbox_file", side_effect=ValueError("Slow failure")):
            result = self.catalog.sync(inbox_only=True)
        self.assertEqual(result["status"], "partial")
        inbox = result["shotdeck_inbox"]
        self.assertEqual((inbox["attempted"], inbox["queued"], inbox["retrying"]), (1, 1, 1))
        with self.catalog._db() as db:
            record = db.execute("SELECT name, checked, retry_at FROM shotdeck_inbox").fetchone()
        self.assertEqual(record, ("first.zip", 1120, 1180))
