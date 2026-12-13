import hashlib
import math
import os
import tempfile
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.semantic_model import VECTOR_LENGTH, SemanticModelError
from director.semantic_search import SemanticSearch
from media_fixtures import JPEG


DESCRIPTION = "An overhead shot of two used cups on a charcoal table"


def image(marker, comment=b""):
    size = (3 + len(comment)).to_bytes(2, "big")
    return JPEG[:2] + b"\xff\xfe" + size + bytes([marker]) + comment + JPEG[2:]


def vector(score):
    return (score, math.sqrt(1 - score ** 2), *([0.0] * (VECTOR_LENGTH - 2)))


class FakeModel:
    def __init__(self):
        self.images = []
        self.texts = []
        self.failures = {}

    def encode_image(self, data):
        marker = data[6]
        self.images.append(marker)
        if marker in self.failures:
            raise SemanticModelError("Fixture model error", self.failures[marker])
        return vector(marker / 100)

    def encode_text(self, text):
        self.texts.append(text)
        return vector(1)


class SemanticSearchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.catalog = Catalog(self.data)
        self.model = FakeModel()
        self.semantic = SemanticSearch(self.catalog, self.model)

    def add(self, marker, **metadata):
        return self.catalog._store(metadata, image(marker), user_import=True)[0]["id"]

    def search(self, **params):
        return self.semantic.search(dict(q=DESCRIPTION, **params))

    def test_pixel_rank_preserves_exact_facets_collection_lifecycle_and_paging(self):
        labels = dict(film="Straße", colors=["Été"], provenance_kind="director_original")
        low = self.add(10, title=DESCRIPTION, **labels)
        best = self.add(80, title="Photo", **labels)
        # An equal image vector with a different digest breaks ties by newest library order.
        tied = self.catalog._store(labels, image(80, b"tie"), user_import=True)[0]["id"]
        self.add(90, title=DESCRIPTION, **dict(labels, colors=["Winter"]))
        self.add(91, title=DESCRIPTION, **dict(labels, provenance_kind="personal_import"))
        archived = self.add(92, title=DESCRIPTION, **labels)
        self.catalog.set_shot_lifecycle(dict(action="archive", ids=[archived]))
        params = dict(collection="director_originals", film=" STRASSE ", color=["été", "warm"], page_size=2)
        first = self.search(**params)
        second = self.search(page=2, **params)
        self.assertEqual([shot["id"] for shot in first["shots"]], [tied, best])
        self.assertEqual([shot["id"] for shot in second["shots"]], [low])
        self.assertEqual((first["pages"], first["total"], first["library_total"]), (2, 3, 4))
        self.assertEqual(first["semantic"], dict(state="ready", indexed=3, eligible=3, skipped=0))
        self.assertEqual(self.model.images, [80, 80, 10])
        self.assertEqual(first["facets"], self.catalog.search(params)["facets"])
        self.assertEqual(self.search(page=10**40, **params)["shots"], [])
        self.assertEqual(self.search(film="no such film")["semantic"]["eligible"], 0)
        self.catalog.set_shot_lifecycle(dict(action="trash", ids=[best]))
        self.assertEqual([shot["id"] for shot in self.search(**params)["shots"]], [tied, low])
        self.catalog.set_shot_lifecycle(dict(action="restore", ids=[best]))
        self.assertEqual([shot["id"] for shot in self.search(**params)["shots"]], [tied, best])
        self.assertEqual(self.model.images, [80, 80, 10])

    def test_indexing_is_bounded_and_resumes_after_reopening(self):
        expected = [self.add(marker) for marker in (10, 60, 20, 40, 50)]
        with patch("director.semantic_search.INDEX_BATCH_SIZE", 2):
            first = self.search()
            self.assertEqual(first["semantic"], dict(state="indexing", indexed=2, eligible=5, skipped=0))
            self.assertEqual(first["shots"], [])
            self.assertEqual(self.model.texts, [])
            self.assertEqual(self.model.images, [50, 40])
            self.catalog = Catalog(self.data)
            self.model = FakeModel()
            self.semantic = SemanticSearch(self.catalog, self.model)
            self.assertEqual(self.search()["semantic"]["indexed"], 4)
            final = self.search()
        self.assertEqual(final["semantic"], dict(state="ready", indexed=5, eligible=5, skipped=0))
        self.assertEqual([shot["id"] for shot in final["shots"]], [expected[i] for i in (1, 4, 3, 2, 0)])
        self.assertEqual(self.model.images, [20, 60, 10])
        self.assertEqual(self.model.texts, [DESCRIPTION])

    def test_cache_invalidates_after_media_change_but_survives_metadata_edits(self):
        first, second = self.add(30), self.add(60)
        self.assertEqual(self.search()["shots"][0]["id"], second)
        self.catalog.update_shot(first, {"title": "New caption"})
        self.assertEqual(self.search()["shots"][1]["title"], "New caption")
        self.assertEqual(self.model.images, [60, 30])
        media = self.catalog.media_path(first)
        replacement = media.with_suffix(".new")
        replacement.write_bytes(image(90))
        replacement.replace(media)
        self.assertEqual(self.search()["shots"][0]["id"], first)
        self.assertEqual(self.model.images, [60, 30, 90])
        with patch("director.semantic_search.MODEL_FINGERPRINT", "upgraded-encoder"):
            self.assertEqual(self.search()["total"], 2)
        self.assertEqual(self.model.images, [60, 30, 90, 60, 90])

    def test_descriptor_ctime_can_differ_from_path_ctime_on_windows(self):
        shot = self.add(45)
        original_fstat = os.fstat

        def different_ctime(descriptor):
            info = original_fstat(descriptor)
            return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino, st_size=info.st_size,
                                   st_mtime_ns=info.st_mtime_ns, st_mode=info.st_mode,
                                   st_ctime_ns=info.st_ctime_ns + 1000)

        with patch("director.semantic_search.os.fstat", side_effect=different_ctime):
            self.assertEqual(self.search()["shots"][0]["id"], shot)
        self.assertEqual(self.model.images, [45])

    def test_upgrade_retries_legacy_skips_without_rebuilding_valid_vectors(self):
        target = self.add(62)
        self.add(24)
        self.assertEqual(self.search()["total"], 2)
        with self.catalog._db() as db:
            db.execute("UPDATE semantic_image_index SET vector=X'' WHERE id=?", (target,))
        self.model.images.clear()
        self.assertEqual(self.search()["total"], 2)
        self.assertEqual(self.model.images, [62])
        self.assertEqual(self.semantic.prepare()["indexed"], 2)

    def test_unavailable_and_invalid_media_skip_then_recover_when_replaced(self):
        missing = self.add(75)
        self.add(70)
        missing_path = self.catalog.media_path(missing)
        missing_path.unlink()
        self.model.failures[70] = 413
        self.assertEqual(self.search()["semantic"], dict(state="ready", indexed=0, eligible=2, skipped=2))
        self.assertEqual(self.search()["shots"], [])
        self.assertEqual(self.model.images, [70])
        self.assertEqual(self.model.texts, [])
        missing_path.write_bytes(image(75))
        self.assertEqual(self.search()["shots"][0]["id"], missing)
        self.assertEqual(self.search()["semantic"], dict(state="ready", indexed=1, eligible=2, skipped=1))
        self.assertEqual(self.model.images, [70, 75])

    def test_engine_outage_preserves_completed_images_and_retries_failed_work(self):
        self.add(10)
        self.add(60)
        self.model.failures[10] = 503
        with self.assertRaises(SemanticModelError):
            self.search()
        self.model.failures.clear()
        self.assertEqual(self.search()["total"], 2)
        self.assertEqual(self.model.images, [60, 10, 10])

    def test_local_motion_posters_are_excluded_and_matched_stills_are_searchable(self):
        desk = Desk(self.data, self.catalog)
        source = "https://shotdeck.com/shots?shotId=StillId01"
        jpg = image(80)
        still = self.catalog._store(dict(title="Still", source_url=source,
                                         original_sha256=hashlib.sha256(jpg).hexdigest()),
                                    jpg, shotdeck=True, user_import=True)[0]["id"]
        poster = self.add(99, source_url=source)
        other = self.add(60)
        asset = "a" * 32 + ".mp4"
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(desk.db),))
            db.execute("INSERT INTO desk.clips VALUES (?, ?)", (poster, asset))
        self.semantic = SemanticSearch(self.catalog, self.model, desk_db=desk.db)
        self.assertEqual([shot["id"] for shot in self.search()["shots"]], [still, other])
        callback = partial(desk.motion_availability, "matched")
        self.assertEqual(self.semantic.search({"q": DESCRIPTION}, motion_availability=callback)["total"], 0)
        (desk.dir / asset).write_bytes(b"fixture clip bytes")
        result = self.semantic.search({"q": DESCRIPTION}, motion_availability=callback)
        self.assertEqual([shot["id"] for shot in result["shots"]], [still])
        self.assertIn("motion_revision", result)
        self.assertIn("shotdeck_revision", result)
        self.assertNotIn(99, self.model.images)

    def test_invalid_query_values_never_reach_the_model(self):
        self.add(10)
        for query in (None, 14, "\t ", "x" * 513):
            with self.assertRaisesRegex(ValueError, "image description"):
                self.semantic.search(dict(q=query))
        self.assertEqual((self.model.images, self.model.texts), ([], []))

    def test_concurrent_search_returns_busy_without_starting_new_model_work(self):
        self.add(10)
        with self.semantic.lock, self.assertRaises(SemanticModelError) as caught:
            self.search()
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual((self.model.images, self.model.texts), ([], []))

    def test_search_opens_constant_catalog_connections_and_does_not_persist_query(self):
        for marker in range(8):
            self.add(marker)
        with patch.object(self.catalog, "_db", wraps=self.catalog._db) as opens:
            self.assertEqual(self.search()["total"], 8)
            self.assertEqual(opens.call_count, 3)
            opens.reset_mock()
            self.assertEqual(self.search()["total"], 8)
            self.assertEqual(opens.call_count, 1)
        self.assertNotIn(DESCRIPTION.encode(), self.catalog.db_path.read_bytes())
