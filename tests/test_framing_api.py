from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from director.semantic_search import VECTOR
from director.server import LocalServer
from test_semantic_search import FakeModel, image, vector


class FramingSuggestionsHTTPTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.server = LocalServer(0, self.data, schedule=False)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.catalog = self.server.catalog
        self.search = self.server.semantic_search
        self.model = FakeModel()
        self.model.status = lambda: {"model_state": "ready"}
        self.search.model = self.model
        self.scorer = self.enterContext(patch("director.framing_suggestions.suggest", return_value=["Wide shot"]))

    def add(self, marker, **metadata):
        return self.catalog._store(metadata, image(marker), user_import=True)[0]["id"]

    def post(self, payload, *, path="/api/framing-suggestions", headers=None):
        request_headers = {"X-Director-Token": self.server.token, "Origin": self.server.origin,
                           "Content-Type": "application/json"}
        request_headers.update(headers or {})
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request("POST", path, body=body, headers=request_headers)
            response = connection.getresponse()
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.status, json.load(response)
        finally:
            connection.close()

    def assert_error(self, status, payload, **kwargs):
        received, response = self.post(payload, **kwargs)
        self.assertEqual(received, status)
        self.assertTrue(response["error"])
        return response["error"]

    def mark_clip_poster(self, shot_id):
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.server.desk.db),))
            db.execute("INSERT INTO desk.clips VALUES (?, ?)", (shot_id, "a" * 32 + ".mp4"))

    def replace_image(self, shot_id, marker):
        current = self.catalog.media_path(shot_id)
        replacement = current.with_suffix(".replacement")
        replacement.write_bytes(image(marker))
        replacement.replace(current)

    def test_requires_local_authorization_and_a_single_id_in_json(self):
        sid = self.add(20)
        payload = {"id": sid}
        self.assert_error(403, payload, headers={"X-Director-Token": ""})
        self.assert_error(403, payload, headers={"Origin": "https://example.test"})
        self.assert_error(403, payload, headers={"Host": "example.test"})
        self.assert_error(415, payload, headers={"Content-Type": "image/jpeg"})
        self.assert_error(413, b" " * 513)
        self.assert_error(400, payload, path="/api/framing-suggestions?id=" + sid)
        for invalid in ({}, [], {"id": []}, {"id": "https://example.test/still.jpg"},
                        {"id": sid, "shot_size": "Extreme close-up"},
                        ('{"id":"%s","id":"%s"}' % (sid, sid)).encode()):
            with self.subTest(invalid=invalid):
                self.assert_error(400, invalid)
        self.scorer.assert_not_called()
        self.assertFalse(self.model.images)

    def test_fresh_still_is_processed_privately_without_writing_classification(self):
        sid = self.add(20, title="Still")
        before = self.catalog.get(sid)
        self.assertEqual(self.post({"id": sid}), (200, {"suggestions": ["Wide shot"]}))
        self.scorer.assert_called_once_with(vector(0.2), [], self.model)
        self.assertEqual(self.model.images, [20])
        self.assertEqual(self.catalog.get(sid), before)
        with self.catalog._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM semantic_image_index").fetchone()[0], 0)

    def test_only_current_indexed_classified_active_stills_become_examples(self):
        target = self.add(20, shot_size="Medium shot")
        valid = self.add(25, shot_size="Close-up")
        stale = self.add(30, shot_size="Close-up")
        old_model = self.add(35, shot_size="Close-up")
        old_digest = self.add(40, shot_size="Close-up")
        archived = self.add(45, shot_size="Close-up")
        trashed = self.add(50, shot_size="Close-up")
        clip = self.add(55, shot_size="Close-up")
        self.add(60, shot_size="Arbitrary label")
        self.add(65)
        self.search.prepare()
        self.add(70, shot_size="Close-up")
        self.replace_image(stale, 75)
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [archived]})
        self.catalog.set_shot_lifecycle({"action": "trash", "ids": [trashed]})
        self.mark_clip_poster(clip)
        with self.catalog._db() as db:
            db.execute("UPDATE semantic_image_index SET fingerprint='old' WHERE id=?", (old_model,))
            db.execute("UPDATE semantic_image_index SET digest='old' WHERE id=?", (old_digest,))
            cached_target = db.execute("SELECT vector FROM semantic_image_index WHERE id=?", (target,)).fetchone()[0]
            cached_example = db.execute("SELECT vector FROM semantic_image_index WHERE id=?", (valid,)).fetchone()[0]
        self.model.images.clear()
        self.assertEqual(self.post({"id": target})[0], 200)
        self.scorer.assert_called_once_with(VECTOR.unpack(cached_target), [("Close-up", VECTOR.unpack(cached_example))],
                                            self.model)
        self.assertFalse(self.model.images)

    def test_replacing_target_media_invalidates_the_index_and_uses_current_bytes(self):
        sid = self.add(20)
        self.search.prepare()
        self.replace_image(sid, 80)
        self.assertEqual(self.post({"id": sid})[0], 200)
        self.assertEqual(self.model.images, [20, 80])
        self.scorer.assert_called_once_with(vector(0.8), [], self.model)

    def test_target_that_changes_during_scoring_does_not_return_a_suggestion(self):
        sid = self.add(20)

        def archive_during_scoring(*args):
            self.catalog.set_shot_lifecycle({"action": "archive", "ids": [sid]})
            return ["Wide shot"]

        self.scorer.side_effect = archive_during_scoring
        self.assert_error(409, {"id": sid})
        self.assert_error(404, {"id": sid})

    def test_missing_inactive_clip_or_unsafe_media_do_not_reach_model(self):
        archived, trashed, clip, missing, unsafe = (self.add(marker) for marker in range(20, 25))
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [archived]})
        self.catalog.set_shot_lifecycle({"action": "trash", "ids": [trashed]})
        self.mark_clip_poster(clip)
        self.catalog.media_path(missing).unlink()
        (self.data / "outside-media.jpg").write_bytes(image(80))
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET media='../outside-media.jpg' WHERE id=?", (unsafe,))
        for sid in (archived, trashed, clip, missing, unsafe, "shot-" + "0" * 20):
            self.assert_error(404, {"id": sid})
        self.scorer.assert_not_called()
        self.assertFalse(self.model.images)

    def test_busy_unavailable_model_and_decode_failures_use_normal_api_errors(self):
        sid = self.add(20)
        with self.search.lock:
            self.assert_error(409, {"id": sid})
        self.search.prepare()
        self.model.images.clear()
        self.search.model = self.server.semantic_model
        with (patch.object(self.search.model, "status", return_value={"model_state": "missing"}),
              patch.object(self.search.model, "install") as install):
            self.assertIn("Download search model", self.assert_error(503, {"id": sid}))
            install.assert_not_called()
        with patch.object(self.search.model, "status", return_value={"model_state": "unavailable", "message": "Unavailable"}):
            self.assertEqual(self.assert_error(503, {"id": sid}), "Unavailable")
        self.search.model = self.model
        self.replace_image(sid, 25)
        self.model.failures[25] = 400
        self.assert_error(400, {"id": sid})
        self.scorer.assert_not_called()
        self.assertEqual(self.model.images, [25])


if __name__ == "__main__":
    unittest.main()
