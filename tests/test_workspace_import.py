import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from director.catalog import Catalog, SEED_DIR
from director.workspace_import import import_workspace_collection


class WorkspaceCollectionImportTests(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        override = patch("director.film_collections.BUNDLED", self.root/"bundled")
        override.start()
        self.addCleanup(override.stop)
        self.catalog = Catalog(self.root / "workspace")
        self.library = self.catalog.data_dir / "collections"
        self.baseline = self.catalog.count()

    def write_pack(self, destination, film, corrupt=False):
        with zipfile.ZipFile(destination, "w") as pack:
            rows = []
            for i in range(2):
                image = (SEED_DIR / "tos-01.jpg").read_bytes() + (film+str(i)).encode()
                filename = f"{i}.jpg"
                digest = hashlib.sha256(image).hexdigest()
                rows.append(dict(title=f"Shot {i}", film=film, shot_size="Wide shot", origin="urn:sha256:"+digest,
                                 source_url="https://example.org/film", attribution="Director fixture",
                                 license="Fixture", seed_file=filename, sha256=digest))
                pack.writestr(filename, image)
            if corrupt:
                rows[-1]["sha256"] = "wrong"
            pack.writestr("shots.json", json.dumps(rows))

    def test_picker_import_is_immediate_private_repeatable_and_preserves_edits(self):
        source = self.root / "my film.zip"
        self.write_pack(source, "Demo")
        self.assertEqual(import_workspace_collection(self.catalog, source), 2)
        shot = self.catalog.search({"film":"Demo"})["shots"][0]
        self.assertTrue(shot["collection"].startswith("workspace/frames-"))
        self.assertTrue(shot["title"].startswith("Wide shot · "))
        self.catalog.update_shot(shot["id"], {"title":"Personal caption"})
        renamed = self.root / "renamed.zip"
        source.rename(renamed)
        self.assertEqual(import_workspace_collection(self.catalog, renamed), 0)
        stored, = self.library.glob("*.zip")
        self.assertEqual(import_workspace_collection(self.catalog, stored), 0)
        self.assertEqual(stored.read_bytes(), renamed.read_bytes())
        reopened = Catalog(self.catalog.data_dir)
        self.assertEqual(reopened.count(), self.baseline+2)
        self.assertIn("Personal caption", reopened.get(shot["id"])["title"])

    def test_different_archives_with_same_filename_are_kept(self):
        src = self.root / "frames.zip"
        self.write_pack(src,"One")
        self.assertEqual(import_workspace_collection(self.catalog,src),2)
        self.write_pack(src,"Two")
        self.assertEqual(import_workspace_collection(self.catalog,src),2)
        self.assertEqual(len(list(self.library.glob("*.zip"))),2)

    def test_invalid_source_does_not_publish_media_or_replace_an_existing_file(self):
        src = self.root / "bad.zip"
        self.write_pack(src, "Broken", corrupt=True)
        with self.assertRaisesRegex(ValueError,"checksum"):
            import_workspace_collection(self.catalog,src)
        self.assertTrue(src.exists())
        self.assertEqual(self.catalog.count(),self.baseline)
        self.assertEqual(list(self.catalog.media_dir.iterdir()),[])
        self.assertEqual(list(self.library.iterdir()),[])
        occupied = self.library / ("frames-"+hashlib.sha256(src.read_bytes()).hexdigest()+".zip")
        occupied.write_bytes(b"preexisting owner content")
        with self.assertRaisesRegex(ValueError,"already occupies"):
            import_workspace_collection(self.catalog,src)
        self.assertEqual(occupied.read_bytes(),b"preexisting owner content")
