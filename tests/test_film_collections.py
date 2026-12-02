import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from director.catalog import Catalog, SEED_DIR


class FilmCollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name) / "workspace"
        self.folder = Path(self.temp.name) / "bundled"
        self.folder.mkdir()
        override = patch("director.film_collections.BUNDLED", self.folder)
        override.start()
        self.addCleanup(override.stop)
        self.image = (SEED_DIR / "tos-01.jpg").read_bytes()

    def pack(self, path, rows, corrupt=False):
        path.parent.mkdir(parents=True, exist_ok=True)
        manifest = []
        with zipfile.ZipFile(path, "w") as pack:
            for film, rank, subject in rows:
                filename = f"{len(manifest)}.jpg"
                data = self.image + (film + subject).encode()
                entry = dict(film=film, featured_rank=rank, shot_size="Wide shot", title="Wide shot · " + subject,
                             attribution="Fixture", license="Fixture rights", source_url="https://example.com/film",
                             origin="https://example.com/" + filename, seed_file=filename,
                             sha256=hashlib.sha256(data).hexdigest())
                manifest.append(entry)
                pack.writestr(filename, data)
            if corrupt:
                manifest[-1]["sha256"] = "0" * 64
            pack.writestr("shots.json", json.dumps(manifest))

    def test_pack_is_offline_idempotent_and_interleaves_films(self):
        rows = [("Film A", 2, "Archway"), ("Film A", 1, "Courtyard"), ("Film B", 1, "River")]
        self.pack(self.folder / "set.zip", rows)
        cat = Catalog(self.workspace)
        total = cat.count()
        top = cat.search({"page_size": 3})["shots"]
        self.assertEqual(["Courtyard", "River", "Archway"], [s["subject_title"] for s in top])
        self.assertEqual("Wide shot · Courtyard", top[0]["title"])
        sid = top[0]["id"]
        self.assertTrue(cat.media_path(sid).is_file())
        self.assertEqual("Close-up · Courtyard", cat.update_shot(sid, {"shot_size": "Close-up"})["title"])
        self.assertEqual(total, Catalog(self.workspace).count())
        self.assertEqual("Close-up · Courtyard", Catalog(self.workspace).get(sid)["title"])

    def test_corrupt_private_pack_does_not_publish_partial_catalog(self):
        self.pack(self.workspace / "collections" / "broken.zip", [("First", 1, "Entry"), ("Second", 1, "Other")], corrupt=True)
        cat = Catalog(self.workspace)
        self.assertEqual(0, cat.search({"film":"First"})["total"])
        self.assertIn("checksum", cat.collection_errors[0])
        self.assertEqual([], list(cat.media_dir.iterdir()))

    def test_verified_published_update_installs_once_and_keeps_pinned_identity(self):
        cat = Catalog(self.workspace)
        cat.configure_sources({"sources": [{"id": sid, "enabled": False} for sid in ("commons-stills", "commons-screenshots")]})
        edition = Path(self.temp.name) / "newsreel.zip"
        self.pack(edition, [("Later film", 1, "At the window")])
        with zipfile.ZipFile(edition) as archive:
            manifest_sha = hashlib.sha256(archive.read("shots.json")).hexdigest()
        media = edition.read_bytes()
        entry = {"file": "newsreel.zip", "sha256": hashlib.sha256(media).hexdigest(), "manifest_sha256": manifest_sha}
        with patch.object(cat, "_json", return_value={"version":1,"collections":[entry]}), patch.object(cat, "_fetch", return_value=(media, {})) as download:
            first = cat.sync()
            self.assertEqual(("complete",1), (first["status"],first["imported"]))
            shot = cat.search({"film":"Later film"})["shots"][0]
            self.assertEqual(0, cat.sync()["imported"])
            download.assert_called_once()
            entry.update(manifest_sha256="1" * 64, sha256="2" * 64)
            self.assertEqual("partial", cat.sync()["status"])
        self.assertEqual(shot, cat.get(shot["id"]))

    def test_legacy_seed_shows_real_framing_without_changing_saved_data(self):
        catalog = Catalog(self.workspace)
        shot = catalog.search({"film":"Sintel"})["shots"][0]
        self.assertTrue(shot["title"].startswith(shot["shot_size"] + " · "))
        self.assertEqual(shot, catalog.get(shot["id"]))
        changed = catalog.update_shot(shot["id"], {"title":"Behind the door", "shot_size":"Medium shot"})
        self.assertEqual("Medium shot · Behind the door", changed["title"])
        self.assertEqual("Behind the door", catalog.update_shot(shot["id"], {"shot_size":""})["title"])
