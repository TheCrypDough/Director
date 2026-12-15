from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from director.combined import CombinedStudio
from director.gamebrain import Exchange


class GameBrainExchangeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="director-gamebrain-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.exchange = Exchange(self.root)
        self.board = {
            "id": "private-board-id",
            "revision": 4,
            "title": "Private project title",
            "notes": "Private board notes",
            "frames": [
                {"id": "private-first", "shot_id": "private-wide", "duration": 2,
                 "image_url": "/media/private.jpg", "prompt": "Private provider prompt"},
                {"id": "private-note-card", "type": "note", "duration": 15, "notes": "Private canvas note"},
                {"id": "private-middle", "shot_id": "private-insert", "duration": 3},
                {"id": "private-return", "shot_id": "private-wide", "duration": 1.5,
                 "production_take": {"shot_id": "private-take"}},
            ],
        }
        self.payload = {
            "revision": 4, "format": "16:9", "placements": [
                {"id": "private-first", "title": "The lift", "picture": "A lift halts.", "sound": "Motor cuts out."},
                {"id": "private-middle", "title": "The bell", "picture": "A thumb pauses.", "sound": ""},
                {"id": "private-return", "title": "The lift", "picture": "Doors part at étage 3.", "sound": "A bell."},
            ],
        }

    @staticmethod
    def note(snapshot, *, note_id="nt_q9c", index=2):
        packet = snapshot["packet"]
        placement = packet["placements"][index]
        return {
            "schema": "gamebrain.review/1", "note": note_id, "project": packet["project"],
            "sequence": packet["sequence"], "revision": packet["revision"], "sha256": snapshot["sha256"],
            "storyboard": "sb_v8u", "version": "v03", "review": "rv_j2r", "placement": placement["placement"],
            "shot": placement["shot"], "offset": 7, "text": "Ring the bell just as the doors open.",
        }

    def test_exact_bytes_repeat_identity_and_privacy(self):
        self.assertEqual(self.exchange.history(self.board), {"snapshots": [], "notes": []})
        self.assertFalse(self.exchange.path.exists())
        original = deepcopy(self.board)
        snapshot = self.exchange.freeze(self.board, self.payload)
        packet = snapshot["packet"]
        self.assertEqual(set(packet), {"schema", "project", "sequence", "revision", "fps", "format", "placements"})
        self.assertEqual(packet["schema"], "director.sequence/1")
        self.assertEqual(packet["fps"], {"numerator": 24, "denominator": 1})
        self.assertEqual([item["frames"] for item in packet["placements"]], [48, 72, 36])
        self.assertEqual(sum(item["frames"] for item in packet["placements"]), 156)
        first, middle, ret = packet["placements"]
        self.assertEqual(set(first), {"placement", "shot", "frames", "title", "picture", "sound"})
        self.assertEqual(len({first["placement"], middle["placement"], ret["placement"]}), 3)
        self.assertEqual(first["shot"], ret["shot"])
        self.assertNotEqual(first["shot"], middle["shot"])

        raw = snapshot["content"].encode("utf-8")
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(raw.endswith(b"\n"))
        self.assertNotIn(b"\r", raw)
        self.assertIn("étage".encode(), raw)
        self.assertNotIn(b"private", raw.lower())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), snapshot["sha256"])
        self.assertEqual(json.loads(raw), packet)
        self.assertEqual(self.board, original)
        self.assertEqual(Exchange(self.root).freeze(self.board, self.payload), snapshot)
        self.assertEqual(self.exchange.history(self.board)["snapshots"], [{
            **snapshot, "board_revision": 4, "frame_ids": ["private-first", "private-middle", "private-return"],
        }])

    def test_note_replay_reorder_and_relocated_sidecar(self):
        original = self.exchange.freeze(self.board, self.payload)
        old_note = self.note(original)
        self.assertEqual(self.exchange.receive(self.board, old_note), {"duplicate": False, "frame": 127})
        self.board["revision"] = self.payload["revision"] = 5
        self.board["frames"].insert(0, self.board["frames"].pop())
        self.payload["placements"].insert(0, self.payload["placements"].pop())
        reordered = self.exchange.freeze(self.board, self.payload)
        self.assertEqual(reordered["packet"]["sequence"], original["packet"]["sequence"])
        self.assertEqual(reordered["packet"]["placements"][0], original["packet"]["placements"][2])
        self.assertNotEqual(reordered["packet"]["revision"], original["packet"]["revision"])
        self.assertNotEqual(reordered["sha256"], original["sha256"])
        retry = dict(reversed(list(old_note.items())))
        self.assertEqual(self.exchange.receive(self.board, retry), {"duplicate": True, "frame": 127})

        new_note = self.note(reordered, note_id="nt_second", index=0)
        del new_note["review"]
        self.assertEqual(self.exchange.receive(self.board, new_note), {"duplicate": False, "frame": 7})
        relocated = Exchange(self.root / "relocated")
        relocated.path.parent.mkdir()
        shutil.copy2(self.exchange.path, relocated.path)
        self.assertEqual(relocated.history(self.board), self.exchange.history(self.board))
        self.assertEqual(relocated.receive(self.board, old_note), {"duplicate": True, "frame": 127})
        self.assertEqual(relocated.history(self.board)["notes"], [old_note, new_note])

    def test_subset_and_board_identity_scopes(self):
        full = self.exchange.freeze(self.board, self.payload)["packet"]
        a, _, b = self.payload["placements"]
        subset = self.exchange.freeze(self.board, {**self.payload, "placements": [a, b]})["packet"]
        reordered = self.exchange.freeze(self.board, {**self.payload, "placements": [b, a]})["packet"]
        other = {**self.board, "id": "different-board"}
        separate = self.exchange.freeze(other, self.payload)["packet"]
        self.assertEqual(subset["sequence"], reordered["sequence"])
        self.assertNotEqual(subset["sequence"], full["sequence"])
        self.assertEqual(subset["placements"], [full["placements"][0], full["placements"][2]])
        self.assertNotEqual(separate["project"], full["project"])
        self.assertNotEqual(separate["placements"][0]["placement"], full["placements"][0]["placement"])
        self.assertNotEqual(separate["placements"][0]["shot"], full["placements"][0]["shot"])
        self.assertEqual(len(self.exchange.history(other)["snapshots"]), 1)

    def test_integer_frame_rounding(self):
        frames = [frame for frame in self.board["frames"] if frame.get("type") != "note"]
        for frame, duration in zip(frames, [1 / 24, 2.5 / 24, 3.5 / 24]):
            frame["duration"] = duration
        snapshot = self.exchange.freeze(self.board, self.payload)
        self.assertEqual([item["frames"] for item in snapshot["packet"]["placements"]], [1, 2, 4])
        for frame in frames:
            frame["duration"] = 1 / 24
        self.board["revision"] = self.payload["revision"] = 5
        snapshot = self.exchange.freeze(self.board, self.payload)
        self.assertEqual([item["frames"] for item in snapshot["packet"]["placements"]], [1, 1, 1])

    def test_rejects_unsafe_or_stale_outbound_fields_before_creating_store(self):
        placement = self.payload["placements"][0]
        bad_placements = (
            [], [placement] * 13, [placement, placement], [{**placement, "prompt": "Extra field"}],
            [{**placement, "id": "private-note-card"}], [{**placement, "id": "missing"}],
            [{**placement, "title": "🚇" * 41}], [{**placement, "picture": "  "}],
            [{**placement, "picture": "See C:\\Users\\name\\private.png"}],
        )
        for change in ({"revision": 3}, {"revision": False}, {"format": "4:3"}, {"unexpected": "field"},
                       *({"placements": placements} for placements in bad_placements)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.exchange.freeze(self.board, {**self.payload, **change})
        self.assertFalse(self.exchange.path.exists())

    def test_rejects_wrong_anchor_or_changed_note_without_writing(self):
        snapshot = self.exchange.freeze(self.board, self.payload)
        note = self.note(snapshot)
        for change in (
            {"schema": "gamebrain.review/2"}, {"sha256": "b" * 64}, {"project": "unknown"},
            {"sequence": "unknown"}, {"revision": "unknown"}, {"placement": "missing"},
            {"shot": snapshot["packet"]["placements"][1]["shot"]}, {"offset": 36}, {"offset": -1},
            {"offset": 1.5}, {"offset": True}, {"storyboard": "../not-an-id"}, {"review": 5},
            {"unexpected": 1}, {"text": "x" * 1501}, {"text": "\ufeff \t"}, {"text": "hold\x0c"},
            {"text": "\ud800"}, {"text": "🎬" * 751}, {"note": None},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.exchange.receive(self.board, {**note, **change})
        with self.assertRaises(ValueError):
            self.exchange.receive({**self.board, "id": "other"}, note)
        self.assertEqual(self.exchange.history(self.board)["notes"], [])
        self.exchange.receive(self.board, note)
        with self.assertRaisesRegex(ValueError, "different content"):
            self.exchange.receive(self.board, {**note, "text": "Changed"})
        self.assertEqual(self.exchange.history(self.board)["notes"], [note])

    def test_combined_note_validation_precedes_the_gamebrain_write(self):
        snapshot = self.exchange.freeze(self.board, self.payload)
        studio = SimpleNamespace(root=self.root, lock=RLock(), handle=Mock(return_value={"active": True, "board": self.board}))
        combined = CombinedStudio(studio, "http://127.0.0.1:8080")
        path = f"/api/gamebrain/{'a' * 32}/review"
        original = self.note(snapshot)
        params = {key: original[key] for key in ("sha256", "note", "placement", "shot", "offset", "text")}
        for change in ({"text": "cue\x08"}, {"text": "\ufeff"}, {"text": "🎬" * 751}, {"note": None}):
            with self.subTest(change=change), patch.object(combined, "_run") as write:
                with self.assertRaises(ValueError):
                    combined.handle("POST", path, {**params, **change})
                write.assert_not_called()
        self.assertEqual(self.exchange.history(self.board)["notes"], [])

    def test_pending_recovery_keeps_valid_notes_after_incompatible_receipts(self):
        snapshot = self.exchange.freeze(self.board, self.payload)
        studio = SimpleNamespace(root=self.root, lock=RLock(), state={"jobs": []},
                                 handle=Mock(return_value={"active": True, "board": self.board}))
        path = f"/api/gamebrain/{'a' * 32}/check"
        digest = snapshot["sha256"]
        original = self.note(snapshot, note_id="QA-manual_A")
        self.exchange.receive(self.board, original)
        receipt = {key: original[key] for key in ("project", "sequence", "revision", "sha256", "storyboard", "version", "review")}
        invalid = {**original, "note": "nt_bad_legacy", "text": "Hold\x00."}
        mismatched = {**original, "note": "nt_other_version", "version": "v04"}
        good = {**original, "note": "nt_good", "text": "Ring the bell. 🎬\nThen hold."}
        subsequent = {**good, "note": "nt_subsequent"}

        first = CombinedStudio(studio, "http://127.0.0.1:8080")
        with patch.object(first, "_run", side_effect=[
            {"status": "imported", "receipt": receipt},
            {"notes": [invalid, mismatched, original, good], "after": good["note"], "more": True},
        ]) as run:
            status = first.handle("POST", path, {"sha256": digest})
            self.assertIsNone(run.call_args.args[0]["after"])
        self.assertEqual(status["recovered"], 1)
        self.assertEqual(status["reviewRecovery"], {"rejected": 2, "more": True})
        self.assertEqual(self.exchange.history(self.board)["notes"], [original, good])

        reopened = CombinedStudio(studio, "http://127.0.0.1:8080")
        with patch.object(reopened, "_run", side_effect=[
            {"status": "imported", "receipt": receipt},
            {"notes": [subsequent], "after": subsequent["note"], "more": False},
        ]) as run:
            status = reopened.handle("POST", path, {"sha256": digest})
            self.assertEqual(run.call_args.args[0]["after"], good["note"])
        self.assertEqual(status["recovered"], 1)
        self.assertEqual(status["reviewRecovery"], {"rejected": 2, "more": False})
        self.assertEqual(self.exchange.history(self.board)["notes"], [original, good, subsequent])

    def test_simultaneous_freezes_and_note_retries_agree(self):
        with ThreadPoolExecutor(max_workers=6) as workers:
            snapshots = list(workers.map(lambda _: Exchange(self.root).freeze(self.board, self.payload), range(6)))
            note = self.note(snapshots[0])
            results = list(workers.map(lambda _: Exchange(self.root).receive(self.board, note), range(6)))
        self.assertTrue(all(snapshot == snapshots[0] for snapshot in snapshots))
        self.assertEqual([result["duplicate"] for result in results].count(False), 1)
        self.assertEqual({result["frame"] for result in results}, {127})
        self.assertEqual(len(self.exchange.history(self.board)["snapshots"]), 1)
        self.assertEqual(self.exchange.history(self.board)["notes"], [note])
