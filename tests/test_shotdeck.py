"""The JPEG below is an original 2x2 solid-color structural fixture."""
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
import zipfile

from director.catalog import Catalog
from director.server import LocalServer
from director.shotdeck import MAX_ARCHIVE, REFERENCE_RIGHTS, import_deck, receive_deck


JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIs"
    "IxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAACAAIDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAA"
    "AAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAABAX/xAAUEQEAAAAAAAAAAAAAAAAA"
    "AAAA/9oADAMBAAIRAxEAPwCfgKQD/9k=")


def deck(*items):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in items:
            archive.writestr(name, data)
    out.seek(0)
    return out


class ShotDeckImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = Catalog(self.root)

    def test_exact_jpeg_and_scoped_facets_without_inferred_metadata(self):
        result = import_deck(self.catalog, deck(("Folder/Image 001.JPEG", JPEG)))
        self.assertEqual((result["imported"], result["total"]), (1, 1))
        sid, = result["ids"]
        shot = self.catalog.get(sid)
        self.assertEqual((shot["title"], shot["subject_title"], shot["film"], shot["shot_size"]), ("Image 001.JPEG", "Image 001.JPEG", "", ""))
        self.assertEqual(shot["original_sha256"], hashlib.sha256(JPEG).hexdigest())
        self.assertEqual(self.catalog.media_path(sid).read_bytes(), JPEG)
        self.assertEqual(shot["license"], REFERENCE_RIGHTS)
        scoped = self.catalog.search({"collection":"shotdeck"})
        self.assertEqual(scoped["total"], 1)
        self.assertEqual(scoped["facets"]["film"], [])
        self.assertGreater(self.catalog.search({})["total"], 1)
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
                def post(headers):
                    req = urllib.request.Request(server.origin+"/api/shotdeck/import?shot_size=Wide+shot",
                                                 data=data, headers=headers, method="POST")
                    return urllib.request.urlopen(req, timeout=5)
                for override, status in (({"Origin":"https://example.org"},403),({"X-Director-Token":"invalid"},403),
                                         ({"Content-Type":"application/json"},415)):
                    with self.assertRaises(urllib.error.HTTPError) as raised:
                        post(dict(base,**override))
                    self.assertEqual(raised.exception.code,status)
                with post(base) as res:
                    self.assertEqual(res.status,201)
                    sid, = json.load(res)["ids"]
                with urllib.request.urlopen(server.origin+"/media/"+sid) as response:
                    self.assertEqual(response.read(),JPEG)
            finally:
                server.shutdown()
                thread.join(5)
