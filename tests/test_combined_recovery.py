"""Relocate a stopped synthetic Director workspace and rehearse rollback."""

import base64
from contextlib import closing
from copy import deepcopy
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from desktop_launcher import WorkspaceServer, existing_workspace
from director.studio import ffmpeg_path
from media_fixtures import JPEG, PATTERN_JPEG


class CombinedRecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="director-combined-recovery-")
        self.addCleanup(scratch.cleanup)
        self.before = Path(scratch.name) / "Original workspace"
        self.after = Path(scratch.name) / "Relocated workspace"
        self.workspace = WorkspaceServer(schedule=False)
        self.addCleanup(self.workspace.close)
        self.client = build_opener(ProxyHandler({}))
        oauth = patch.dict("os.environ", {"DIRECTOR_HIGGSFIELD_CLIENT_ID": ""})
        oauth.start()
        self.addCleanup(oauth.stop)

    def director_request(self, route, payload=None, method=None):
        server = self.workspace.server
        return Request(server.origin + route, method=method,
                       data=None if payload is None else json.dumps(payload).encode("utf-8"),
                       headers={"Origin": server.origin, "X-Director-Token": server.token,
                                "Content-Type": "application/json"})

    def request(self, route, payload=None, method=None):
        with self.client.open(self.director_request(route, payload, method), timeout=55) as response:
            return json.load(response) if response.headers.get_content_type() == "application/json" else response.read()

    def chat_turns(self, path):
        with patch.object(self.workspace.server.studio, "_host_run", return_value={"answer": "Hold the second wide."}):
            self.request(path, {"host": "codex", "question": "Where should the beat land?", "confirm": True})
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                turns = self.request(path)["turns"]
                if turns and turns[0]["answer"] is not None:
                    return turns
                time.sleep(0.02)
        self.fail("The fixture chat answer did not persist.")

    def freeze(self, path, board):
        return self.request(path + "/freeze", {
            "revision": board["revision"], "format": "16:9",
            "placements": [
                {"id": frame["id"], "title": "The bell" if frame["id"] == "bell" else "The lift",
                 "picture": "Hold until the cue.", "sound": ""}
                for frame in board["frames"] if frame.get("type") != "note"
            ],
        })

    @staticmethod
    def review_note(snapshot, index, label):
        packet = snapshot["packet"]
        placement = packet["placements"][index]
        return {"schema": "gamebrain.review/1", "note": f"nt_{label}", "project": packet["project"],
                "sequence": packet["sequence"], "revision": packet["revision"], "sha256": snapshot["sha256"],
                "storyboard": "sb_synthetic", "version": label, "review": "rv_synthetic",
                "placement": placement["placement"], "shot": placement["shot"], "offset": 7,
                "text": "Ring the bell at the door cue."}

    def receive_note(self, path, snapshot, index, label, native):
        note = self.review_note(snapshot, index, label)
        if native is None:
            result = self.request(path + "/receive", note)
        else:
            result = self.request(path + "/review", {
                "sha256": snapshot["sha256"], "receipt": native["receipt"],
                **{key: note[key] for key in ("note", "placement", "shot", "offset", "text")},
            })
            note = result["note"]
            self.assertEqual({field: note[field] for field in native["receipt"]}, native["receipt"])
            self.assertEqual(result["noteUnchanged"], result["duplicate"])
        return note, {field: result[field] for field in ("duplicate", "frame")}

    def publish(self, path, snapshot):
        request = {"sha256": snapshot["sha256"]}
        current = self.request(path + "/check", request)
        result = self.request(path + "/publish", {**request, "expectedVersion": current["storyboardVersion"]})
        self.assertEqual(result["status"], "imported")
        self.assertEqual(result["frameCount"], 156)
        return result

    def open_native_storyboard(self, before, *later):
        launch = self.director_request("/studio/gamebrain/launch", {})
        with self.client.open(launch, timeout=55) as response:
            self.assertIsNone(response.headers["Set-Cookie"])
            studio_url = urlsplit(json.load(response)["url"])
        self.assertRegex(studio_url.hostname, r"^d-[a-f0-9]{32}\.localhost$")
        def fetch(path, cookie=""):
            with closing(http.client.HTTPConnection("127.0.0.1", studio_url.port, timeout=10)) as conn:
                conn.request("GET", path, headers={"Host": studio_url.netloc, "Cookie": cookie})
                with conn.getresponse() as result:
                    return result.status, result.headers, result.read().decode("utf-8")
        self.assertEqual(fetch(before["storyboardPath"])[1]["Location"], "/studio/sign-in")
        entry = studio_url.path + before["storyboardPath"]
        status, headers, _ = fetch(entry)
        self.assertEqual(status, 200)
        self.assertNotIn("Domain", headers["Set-Cookie"])
        owner_cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(fetch(entry)[0], 410)
        for version in (before, *later):
            status, _, body = fetch(version["storyboardPath"], owner_cookie)
            self.assertEqual(status, 200)
            self.assertIn("The bell", body)
            self.assertNotIn("Private opening notes", body)

    def attach_take(self, board, board_path, renderer):
        source = self.before.parent / "synthetic take.mp4"
        subprocess.run([renderer, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24:duration=1.5",
                        "-c:v", "libx264", "-threads", "1", str(source)], check=True, capture_output=True, timeout=20)
        clip = source.read_bytes()
        linked = self.request(board_path + "/import-clip", {
            "frame_id": "return", "expected_revision": board["revision"],
            "video_base64": base64.b64encode(clip).decode("ascii"), "title": "Synthetic returning wide",
        })
        self.assertTrue(linked["linked"])
        return linked["board"], (linked["shot"]["id"], clip)

    def render_take(self, root, board_path, take, probe):
        take_id, raw = take
        clip = self.workspace.server.desk.clip_path(take_id)
        self.assertTrue(clip.is_relative_to(root.resolve()))
        self.assertEqual(clip.read_bytes(), raw)
        job_id = self.request(board_path + "/render", {"width": 160, "height": 90, "fps": 24})["job"]["id"]
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            job = self.request("/api/studio/jobs/" + job_id)["job"]
            if job["status"] not in ("queued", "running"):
                break
            time.sleep(0.05)
        self.assertEqual(job["status"], "completed", job.get("error"))
        result = job["result"]
        self.assertEqual(result["video_frames"], 156)
        self.assertEqual(result["duration"], 6.5)
        credit = next(row for row in result["credits"] if row["frame_id"] == "return")
        self.assertEqual((credit["shot_id"], credit["source_type"]), (take_id, "imported video clip"))
        manifest = self.request(result["manifest_url"])
        movie = self.workspace.server.studio.file(result["url"])
        self.assertEqual(manifest["sha256"], hashlib.sha256(movie.read_bytes()).hexdigest())
        stream = subprocess.run([probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                 "stream=nb_frames,avg_frame_rate", "-of", "json", str(movie)],
                                check=True, capture_output=True, timeout=15)
        self.assertEqual(json.loads(stream.stdout)["streams"], [{"avg_frame_rate": "24/1", "nb_frames": "156"}])
        return result["url"], manifest["sha256"], job_id

    def assert_native_database(self, root, *anchors):
        database = root / "gamebrain" / "studio.sqlite"
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(db.execute("SELECT count(*) FROM storyboard_version").fetchone(), (len(anchors),))
            rows = db.execute("SELECT message, body FROM director_bridge_review JOIN project_brief ON id = brief_id").fetchall()
            self.assertEqual(len(rows), len(anchors))
            by_note = {json.loads(message)["note"]: (json.loads(message), body) for message, body in rows}
            for note, frame in anchors:
                self.assertEqual(by_note[note["note"]][0], note)
                self.assertIn(f"source frame {frame} (zero-based)", by_note[note["note"]][1])

    @staticmethod
    def durable_hashes(root):
        filenames = ("studio.json", "catalog.sqlite3", "desk.sqlite3", "chat.sqlite3", "gamebrain-exchange.sqlite3")
        paths = [root / name for name in filenames]
        for folder in ("media", "clips", "exports", "gamebrain"):
            paths.extend(path for path in (root / folder).rglob("*") if path.is_file())
        return {path.relative_to(root): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}

    def assert_assets(self, root, wide, detail, *, archived):
        favorites = self.request("/api/desk/state")
        self.assertIn(wide, favorites["favorites"])
        self.assertIn("q=synthetic", favorites["searches"])
        archive = self.request("/api/shot-lifecycle?state=archived")
        self.assertEqual([shot["id"] for shot in archive["shots"]], [detail] if archived else [])
        for shot, expected in ((wide, JPEG), (detail, PATTERN_JPEG)):
            with self.subTest(shot=shot):
                self.assertEqual(self.request(f"/media/{shot}"), expected)
                self.assertTrue(self.workspace.server.catalog.media_path(shot).is_relative_to(root.resolve()))

    def test_stopped_copy_reopens_and_rollback_preserves_both_histories(self):
        self.rehearse()

    def test_interrupted_media_copy_preserves_committed_and_unrelated_files(self):
        self.workspace.open(self.before)
        bridge = self.workspace.server.combined
        folder = bridge.folder / "library"
        folder.mkdir(parents=True)
        movie = self.before / "exports" / "example.mp4"
        movie.write_bytes(b"private film")
        with closing(sqlite3.connect(bridge.folder / "studio.sqlite")) as db:
            db.execute("CREATE TABLE library_version(id TEXT PRIMARY KEY)")
            db.execute("INSERT INTO library_version VALUES ('committed')")
            db.commit()
        for name, content in (("committed", b"private film"), ("unrelated", b"other film"), ("partial", b"priv")):
            path = folder / name
            path.write_bytes(content)
            bridge._discard_interrupted_copy(name, movie)
            self.assertEqual(path.exists(), name != "partial")
        self.assertEqual(movie.read_bytes(), b"private film")

    def test_pin_render_requires_a_matching_frozen_export_and_explicit_confirmation(self):
        self.workspace.open(self.before)
        studio = self.workspace.server.studio
        combined = self.workspace.server.combined
        board = self.request("/api/studio/boards", {"title": "Synthetic render approvals", "frames": [
            {"id": "opening", "shot_id": "wide", "duration": 2},
            {"id": "bell", "shot_id": "detail", "duration": 3},
            {"id": "cue-card", "type": "note", "notes": "Local only"},
            {"id": "return", "shot_id": "wide", "duration": 1.5},
        ]})["board"]
        board_path = f"/api/studio/boards/{board['id']}"
        exchange_path = f"/api/gamebrain/{board['id']}"
        snapshot = self.freeze(exchange_path, board)
        key = {"sha256": snapshot["sha256"]}
        fixture = b"synthetic fixture bytes for the render validation boundary"
        digest = hashlib.sha256(fixture).hexdigest()
        created = "2026-12-14T12:00:00+00:00"

        def stage(number, *, size=(160, 90), total_frames=156, manifest_board=None, result_extra=None,
                  job_extra=None, manifest_extra=None):
            ident = f"{number:032x}"
            width, height = size
            timing = {"fps": 24, "width": width, "height": height, "video_frames": total_frames,
                      "duration": total_frames / 24}
            movie = studio.exports / f"{ident}.mp4"
            movie.write_bytes(fixture)
            (studio.exports / f"{ident}.json").write_text(json.dumps({
                **timing, "board": manifest_board or board, "sha256": digest, **(manifest_extra or {}),
            }), encoding="utf-8")
            job = {"id": ident, "kind": "local-film", "board_id": board["id"], "status": "completed", "created_at": created,
                   "result": {**timing, "url": f"/exports/{ident}.mp4", "manifest_url": f"/exports/{ident}.json",
                              **(result_extra or {})}, **(job_extra or {})}
            with studio.lock:
                studio.state["jobs"].append(job)
            return {"id": ident, "width": width, "height": height, "frames": total_frames, "created": created}, movie

        small, small_movie = stage(1)
        large, _ = stage(2, size=(1920, 1080))
        bad_revision, _ = stage(3, manifest_board={**board, "revision": board["revision"] + 10})
        retimed_board = deepcopy(board)
        retimed_board["frames"][0]["duration"], retimed_board["frames"][1]["duration"] = 3, 2
        retimed, _ = stage(4, manifest_board=retimed_board)
        reordered, _ = stage(5, manifest_board={**board, "frames": list(reversed(board["frames"]))})
        wrong_rate, _ = stage(6, manifest_extra={"fps": 30})
        wrong_board, _ = stage(7, manifest_board={**board, "id": "wrong-project"})
        wrong_path, _ = stage(8, result_extra={"url": "/exports/../private.mp4"})
        unfinished, _ = stage(9, job_extra={"status": "running"})
        wrong_aspect, _ = stage(10, size=(160, 160))
        wrong_date, _ = stage(11, job_extra={"created_at": "yesterday"})

        def bridge(request):
            if request["action"] == "pending":
                return {"notes": [], "after": None, "more": False}
            return {"ok": True, "status": "imported", "receipt": {}}

        with patch.object(combined, "_run", side_effect=bridge) as run:
            for action in ("publish", "check"):
                self.assertEqual(self.request(exchange_path + "/" + action, key)["matchingRenders"], [large, small])
            route = exchange_path + "/pin-render"
            valid = {**key, "render": small["id"], "expectedVersion": 3, "confirmed": True}
            run.reset_mock()
            self.assertEqual(self.request(route, valid)["status"], "imported")
            run.assert_called_once_with({"action": "pinRender", "snapshot": snapshot["content"], "expectedVersion": 3,
                                         "mediaPath": str(small_movie.resolve()), "mediaSha256": digest})

            run.reset_mock()
            for change in ({"confirmed": False}, {"confirmed": 1}, {"expectedVersion": True}, {"expectedVersion": 0},
                           {"expectedVersion": "3"}, {"expectedVersion": 2**53}, {"render": "../private.mp4"},
                           {"mediaPath": str(small_movie)}, {"mediaSha256": digest}):
                with self.subTest(change=change), self.assertRaises(HTTPError) as error:
                    self.request(route, {**valid, **change})
                with error.exception as response:
                    self.assertEqual(response.code, 400)
            for candidate in (bad_revision, retimed, reordered, wrong_rate, wrong_board, wrong_path, unfinished,
                              wrong_aspect, wrong_date):
                with self.subTest(candidate=candidate), self.assertRaises(HTTPError) as error:
                    self.request(route, {**valid, "render": candidate["id"]})
                with error.exception as response:
                    self.assertEqual(response.code, 409)
            request = Request(self.workspace.server.origin + route, data=json.dumps(valid).encode(),
                              headers={"Origin": self.workspace.server.origin, "Content-Type": "application/json"})
            with self.assertRaises(HTTPError) as error:
                self.client.open(request)
            with error.exception as response:
                self.assertEqual(response.code, 403)
            run.assert_not_called()

            updated = self.request(board_path, {"expected_revision": board["revision"],
                                               "board": {**board, "title": "Later Director revision"}}, method="PUT")["board"]
            latest = self.freeze(exchange_path, updated)
            self.assertEqual(self.request(exchange_path + "/check", {"sha256": latest["sha256"]})["matchingRenders"], [])
            self.assertEqual(self.request(exchange_path + "/check", key)["matchingRenders"], [large, small])
            run.reset_mock()
            with self.assertRaises(HTTPError) as error:
                self.request(route, {**valid, "sha256": latest["sha256"]})
            error.exception.close()
            small_movie.write_bytes(b"bytes changed after the user saw the candidate")
            with self.assertRaises(HTTPError) as error:
                self.request(route, valid)
            with error.exception as response:
                self.assertIn("digest", json.load(response)["error"])

            frames = [{**frame, "duration": 1 / 24} for frame in updated["frames"]]
            short = self.request(board_path, {"expected_revision": updated["revision"],
                                             "board": {**updated, "frames": frames}}, method="PUT")["board"]
            short_snapshot = self.freeze(exchange_path, short)
            short_render, _ = stage(12, total_frames=3, manifest_board=short)
            self.assertEqual(self.request(exchange_path + "/check", {"sha256": short_snapshot["sha256"]})["matchingRenders"], [])
            run.reset_mock()
            with self.assertRaises(HTTPError) as error:
                self.request(route, {**valid, "sha256": short_snapshot["sha256"], "render": short_render["id"]})
            error.exception.close()

            self.request(board_path + "/lifecycle", {"status": "archived", "expected_revision": short["revision"]})
            with self.assertRaises(HTTPError) as error:
                self.request(route, {**valid, "render": large["id"]})
            error.exception.close()
            run.assert_not_called()

    def test_matching_renders_returns_only_five_recent_candidates(self):
        self.workspace.open(self.before)
        studio = self.workspace.server.studio
        combined = self.workspace.server.combined
        board = self.request("/api/studio/boards", {"title": "Many renders"})["board"]
        with studio.lock:
            studio.state["jobs"].extend({
                "id": str(index), "status": "completed", "kind": "local-film", "board_id": board["id"],
            } for index in range(45))
            with patch.object(combined, "_render_candidate", side_effect=lambda job, *_: ({"id": job["id"]}, None, None)) as validate:
                self.assertEqual(combined._matching_renders(board["id"], {}), [{"id": str(index)} for index in range(44, 39, -1)])
                self.assertEqual(validate.call_count, 5)
            with patch.object(combined, "_render_candidate", return_value=None) as validate:
                self.assertEqual(combined._matching_renders(board["id"], {}), [])
                self.assertEqual(validate.call_count, 40)

    def test_production_gate_rejects_invalid_or_unauthenticated_writes(self):
        self.workspace.open(self.before)
        for header, value, body, expected in (
                ("X-Director-Token", "bad", b"{}", 403),
                ("Origin", "https://example.org", b"{}", 403),
                ("Origin", self.workspace.server.origin, b'{"a":1,"a":2}', 400),
                ("Origin", self.workspace.server.origin, b'{"unknown":0}', 400),
                ("Origin", self.workspace.server.origin, b" " * 100000, 413)):
            req = self.director_request("/studio/gamebrain/launch", {})
            req.add_header(header, value)
            req.data = body
            with self.subTest(header=header, expected=expected), self.assertRaises(HTTPError) as error:
                self.client.open(req, timeout=5)
            self.assertEqual(error.exception.code, expected)
            error.exception.close()
        self.assertFalse((self.before / "gamebrain").exists())

    @unittest.skipUnless(os.environ.get("DIRECTOR_GAMEBRAIN_ROOT"), "Set DIRECTOR_GAMEBRAIN_ROOT to a local checkout.")
    def test_returning_repeatedly_does_not_consume_all_native_sessions(self):
        self.workspace.open(self.before)
        links = {self.request("/studio/gamebrain/launch", {})["url"] for _ in range(35)}
        self.assertEqual(len(links), 35)
        self.assertEqual(len({urlsplit(link).netloc for link in links}), 1)

    @unittest.skipUnless(os.environ.get("DIRECTOR_GAMEBRAIN_ROOT"), "Set DIRECTOR_GAMEBRAIN_ROOT to a local checkout.")
    def test_native_gamebrain_stories_review_and_linked_take_survive_rollback(self):
        self.rehearse(live=True)

    def rehearse(self, *, live=False):
        self.workspace.open(self.before)
        wide, detail = [self.request("/api/shots", {
            "title": title, "image_base64": base64.b64encode(image).decode("ascii"),
        })["id"] for title, image in (("Synthetic wide", JPEG), ("Synthetic detail", PATTERN_JPEG))]
        self.request("/api/desk/favorite", {"id": wide, "saved": True})
        self.request("/api/desk/search", {"query": "q=synthetic", "saved": True})
        board = self.request("/api/studio/boards", {"title": "Synthetic three-placement film", "frames": [
            {"id": "opening", "shot_id": wide, "duration": 2, "x": 80, "y": 60, "notes": "Private opening notes"},
            {"id": "cue-card", "type": "note", "notes": "Private craft note", "x": 82, "y": 410},
            {"id": "bell", "shot_id": detail, "duration": 3, "x": 550, "y": 60},
            {"id": "return", "shot_id": wide, "duration": 1.5, "x": 970, "y": 60},
        ]})["board"]
        board_path = f"/api/studio/boards/{board['id']}"
        chat_path = f"/api/chat/{board['id']}"
        exchange_path = f"/api/gamebrain/{board['id']}"
        take = None
        if live:
            self.assertTrue(self.request("/api/gamebrain/status")["available"])
            renderer, probe = ffmpeg_path(), shutil.which("ffprobe")
            with self.subTest("linked take and render prerequisites"):
                if not renderer or not probe:
                    self.skipTest("FFmpeg and ffprobe are needed for the linked video rehearsal.")
                board, take = self.attach_take(board, board_path, renderer)
        turns = self.chat_turns(chat_path)
        self.assertEqual(turns[0]["answer"], "Hold the second wide.")
        self.request("/api/shot-lifecycle", {"ids": [detail], "action": "archive"})
        original_snapshot = self.freeze(exchange_path, board)
        original_native = self.publish(exchange_path, original_snapshot) if live else None
        if live:
            self.assertEqual(original_native["boundariesMs"], [0, 2000, 5000, 6500])
            self.assertEqual(original_native["previewStatus"], "blocked")
            self.open_native_storyboard(original_native)
            # Simulate a close after GameBrain commits the review but before
            # Director records receipt. Reopen and recover with no second write.
            note = self.review_note(original_snapshot, 2, "v01")
            payload = {"sha256": original_snapshot["sha256"], "receipt": original_native["receipt"],
                       **{key: note[key] for key in ("note", "placement", "shot", "offset", "text")}}
            bridge = self.workspace.server.combined
            with patch.object(bridge.exchange, "receive", side_effect=ValueError("Interrupted before receipt")):
                with self.assertRaisesRegex(ValueError, "Interrupted before receipt"):
                    bridge.handle("POST", exchange_path + "/review", payload)
            self.workspace.close()
            self.workspace.open(existing_workspace(self.before))
            self.assertEqual(self.request(exchange_path + "/history")["notes"], [])
            for expected in (1, 0):
                status = self.request(exchange_path + "/check", {"sha256": original_snapshot["sha256"]})
                self.assertEqual(status["recovered"], expected)
        original_note, result = self.receive_note(exchange_path, original_snapshot, 2, "v01", original_native)
        self.assertEqual(result, {"duplicate": live, "frame": 127})
        original_history = self.request(exchange_path + "/history")
        self.assertEqual(original_history["notes"], [original_note])
        self.assertEqual(original_history["snapshots"][0]["frame_ids"], ["opening", "bell", "return"])
        self.assert_assets(self.before, wide, detail, archived=True)

        self.workspace.close()
        if live:
            self.assert_native_database(self.before, (original_note, 127))
        original_hashes = self.durable_hashes(self.before)
        shutil.copytree(self.before, self.after, ignore=shutil.ignore_patterns("desktop.lock"))
        self.assertEqual(self.durable_hashes(self.after), original_hashes)
        with closing(sqlite3.connect(self.after / "gamebrain-exchange.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

        self.workspace.open(existing_workspace(self.after))
        self.assertEqual(self.request(board_path)["board"], board)
        self.assertEqual(self.request(chat_path)["turns"], turns)
        self.assertEqual(self.request(exchange_path + "/history"), original_history)
        self.assert_assets(self.after, wide, detail, archived=True)
        if live:
            self.open_native_storyboard(original_native)
        self.assertEqual(self.receive_note(exchange_path, original_snapshot, 2, "v01", original_native),
                         (original_note, {"duplicate": True, "frame": 127}))

        frames = board["frames"]
        edited = self.request(board_path, {"expected_revision": board["revision"], "board": {
            **board, "frames": [{**frames[-1], "notes": "Change made only after relocating."}, *frames[:-1]],
        }}, method="PUT")["board"]
        self.assertEqual(edited["id"], board["id"])
        self.assertGreater(edited["revision"], board["revision"])
        candidate_snapshot = self.freeze(exchange_path, edited)
        self.assertEqual(candidate_snapshot["packet"]["placements"][0], original_snapshot["packet"]["placements"][2])
        candidate_native = self.publish(exchange_path, candidate_snapshot) if live else None
        if live:
            self.assertEqual(candidate_native["storyboardVersion"], 2)
            self.assertEqual(candidate_native["storyboardId"], original_native["storyboardId"])
            self.assertEqual(candidate_native["placements"][0]["nativeShotId"], original_native["placements"][2]["nativeShotId"])
        candidate_note, result = self.receive_note(exchange_path, candidate_snapshot, 0, "v02", candidate_native)
        self.assertEqual(result, {"duplicate": False, "frame": 7})
        self.request("/api/shot-lifecycle", {"ids": [detail], "action": "restore"})
        rendered = self.render_take(self.after, board_path, take, probe) if take else None
        if rendered and live:
            status = self.request(exchange_path + "/check", {"sha256": candidate_snapshot["sha256"]})
            self.assertEqual([item["id"] for item in status["matchingRenders"]], [rendered[2]])
        candidate_history = self.request(exchange_path + "/history")
        self.assertEqual(candidate_history["notes"], [original_note, candidate_note])

        # Return to the original without replacing either copy. The backed-out
        # edits and review are still recoverable in the relocated workspace.
        self.assertEqual(self.durable_hashes(self.before), original_hashes)
        self.workspace.open(existing_workspace(self.before))
        self.assertEqual(self.request(board_path)["board"], board)
        self.assertEqual(self.request(chat_path)["turns"], turns)
        self.assertEqual(self.request(exchange_path + "/history"), original_history)
        self.assert_assets(self.before, wide, detail, archived=True)
        if live:
            self.open_native_storyboard(original_native)
        self.assertEqual(self.receive_note(exchange_path, original_snapshot, 2, "v01", original_native),
                         (original_note, {"duplicate": True, "frame": 127}))

        self.workspace.open(existing_workspace(self.after))
        self.assertEqual(self.request(board_path)["board"], edited)
        self.assertEqual(self.request(chat_path)["turns"], turns)
        self.assertEqual(self.request(exchange_path + "/history"), candidate_history)
        self.assert_assets(self.after, wide, detail, archived=False)
        if rendered:
            url, digest, _ = rendered
            self.assertEqual(hashlib.sha256(self.request(url)).hexdigest(), digest)
        if live:
            self.open_native_storyboard(original_native, candidate_native)
        self.assertEqual(self.receive_note(exchange_path, original_snapshot, 2, "v01", original_native),
                         (original_note, {"duplicate": True, "frame": 127}))
        self.assertEqual(self.receive_note(exchange_path, candidate_snapshot, 0, "v02", candidate_native),
                         (candidate_note, {"duplicate": True, "frame": 7}))
        if live:
            self.workspace.close()
            self.assert_native_database(self.before, (original_note, 127))
            self.assert_native_database(self.after, (original_note, 127), (candidate_note, 7))
