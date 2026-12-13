import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from director.catalog import Catalog
from director.clip_content import ClipContentSearch
from director.desk import Desk
from director.semantic_model import SemanticModelError, VECTOR_LENGTH
from director.semantic_search import SemanticSearch
from director.search_refresh import prepare_search
from media_fixtures import JPEG


class Model:
    def __init__(self):
        self.frames = []
        self.queries = []

    def status(self):
        return {"model_state": "ready"}

    def encode_text(self, q):
        self.queries.append(q)
        return [1.0 if q == "cobalt" else -1.0] + [0.0] * (VECTOR_LENGTH - 1)

    def encode_image(self, frame):
        self.frames.append(frame)
        return [frame[0] / 256] + [0.0] * (VECTOR_LENGTH - 1)


class ClipContentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.catalog = Catalog(self.root)
        self.desk = Desk(self.root, self.catalog)
        self.model = Model()
        self.stills = SemanticSearch(self.catalog, self.model, desk_db=self.desk.db)
        self.search = ClipContentSearch(self.desk, self.stills)
        decoder = patch("director.clip_samples.sample", side_effect=lambda path: [
            (pos + .25, bytes([value])) for pos, value in enumerate(path.read_bytes())])
        self.sample = decoder.start()
        self.addCleanup(decoder.stop)

    def add(self, values, **labels):
        raw = bytes(values)
        marker = bytes([len(self.model.frames)]) + raw
        poster = JPEG[:2] + b"\xff\xfe" + (len(marker)+2).to_bytes(2, "big") + marker + JPEG[2:]
        sid = self.catalog._store(labels, poster, user_import=True)[0]["id"]
        digest = hashlib.sha256(raw).hexdigest()
        asset = digest[:32] + ".mp4"
        (self.desk.dir / asset).write_bytes(raw)
        with sqlite3.connect(self.desk.db) as db:
            db.execute("INSERT INTO clips VALUES (?, ?)", (sid, asset))
            db.execute("INSERT INTO clip_identities VALUES (?, ?)", (sid, digest))
        db.close()
        return sid

    def test_rank_moment_scope_ties_pages_and_reopen(self):
        labels = dict(film="Seaside", colors=["Indigo"], provenance_kind="personal_import")
        first = self.add([10, 83, 15, 83], **labels)
        second = self.add([83, 3], **labels)
        low = self.add([6, 45], title="cobalt", **labels)
        self.add([99], **dict(labels, colors=["Gray"]))
        still = self.catalog._store(labels, JPEG, user_import=True)[0]["id"]
        params = dict(q="cobalt", color=["indigo", "blue"], film="SEASIDE", page_size=2)
        result = self.search.search(params)
        self.assertEqual(result["semantic"], dict(state="ready", indexed=3, skipped=0, eligible=3))
        self.assertEqual([(s["id"], s["match_seconds"]) for s in result["shots"]],
                         [(second, .25), (first, 1.25)])
        self.assertTrue(result["shots"][0]["motion_clip_url"].endswith(".mp4"))
        self.assertEqual((result["pages"], result["total"]), (2, 3))
        self.assertEqual(self.search.search(dict(params, page=2))["shots"][0]["id"], low)
        self.assertEqual(self.search.search(dict(params, collection="shotdeck"))["total"], 0)
        self.assertEqual(self.search.search(dict(params, ids=still))["total"], 0)
        reopened = ClipContentSearch(self.desk, self.stills)
        other = reopened.search(dict(params, ids=first, q="ochre"))["shots"][0]
        self.assertEqual(other["match_seconds"], .25)
        self.assertEqual(self.sample.call_count, 3)
        self.assertNotIn("match_seconds", json.dumps(self.catalog.search({"ids": first})))
        self.catalog.set_shot_lifecycle(dict(action="trash", ids=[second]))
        self.assertEqual(self.search.search(params)["total"], 2)
        self.assertEqual(self.sample.call_count, 3)

    def test_clip_change_and_missing_media_do_not_reuse_results(self):
        sid = self.add([13, 44])
        p = self.desk.clip_path(sid)
        before = self.search.search({"q": "cobalt"})
        p.write_bytes(b"changed")
        changed = self.search.search({"q": "cobalt"})
        self.assertNotEqual(before["motion_revision"], changed["motion_revision"])
        self.assertEqual(changed["semantic"]["skipped"], 1)
        self.assertEqual(changed["shots"], [])
        self.assertEqual(self.sample.call_count, 1)
        p.unlink()
        self.assertEqual(self.search.search({"q": "cobalt"})["semantic"]["eligible"], 0)
        p.write_bytes(bytes([13, 44]))
        self.assertEqual(self.search.search({"q": "cobalt"})["total"], 1)
        self.assertEqual(self.sample.call_count, 2)

    def test_partial_resume_and_refresh_new_clips_without_text(self):
        self.add([15])
        self.add([89])
        with patch("director.clip_content.BATCH_SIZE", 1):
            result = self.search.search({"q": "cobalt"})
            self.assertEqual((result["semantic"]["state"], result["total"]), ("indexing", 0))
            cached = self.search.search({"q": "cobalt", "indexed_only": True})
            self.assertEqual((cached["semantic"]["state"], cached["total"]), ("partial", 1))
            self.assertEqual(self.sample.call_count, 1)
            self.assertEqual(self.search.search({"q": "cobalt"})["total"], 2)
        self.model.queries.clear()
        latest = self.add([5, 7, 100])
        (self.root / "semantic-model").mkdir(exist_ok=True)
        with patch("director.search_refresh.SemanticModel", return_value=self.model):
            result = prepare_search(self.catalog)
        self.assertEqual(result["clips"], dict(state="ready", eligible=3, indexed=3, skipped=0))
        self.assertEqual(self.model.queries, [])
        self.assertEqual(self.search.search({"q": "cobalt"})["shots"][0]["id"], latest)
        self.assertEqual(self.sample.call_count, 3)

    def test_unavailable_decoder_and_cancellation(self):
        sid = self.add([100])
        self.sample.side_effect = SemanticModelError("Unavailable", 503)
        with self.assertRaises(SemanticModelError):
            self.search.search({"q": "cobalt"})
        self.assertEqual(self.search.search({"q": "cobalt", "indexed_only": True})["semantic"]["skipped"], 0)

        def archive(path):
            self.catalog.set_shot_lifecycle(dict(action="archive", ids=[sid]))
            return [(0.0, b"k")]

        self.sample.side_effect = archive
        self.assertEqual(self.search.search({"q": "cobalt"})["total"], 0)
        with self.catalog._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM clip_content_index").fetchone()[0], 0)

    def test_valid_input_shared_busy_and_no_unrequested_model_install(self):
        for bad in ({}, {"q": " "}, {"q": "x"*513}, {"q": "test", "motion": "matched"},
                    {"q": "test", "indexed_only": "false"}):
            with self.assertRaises(ValueError):
                self.search.search(bad)
        with self.stills.lock, self.assertRaises(SemanticModelError) as exc:
            self.search.search({"q": "cobalt"})
        self.assertEqual(exc.exception.status, 409)
        with patch("director.semantic_model._open_download") as download:
            self.assertIn(prepare_search(self.catalog)["model_state"], ("unavailable", "missing"))
            download.assert_not_called()
