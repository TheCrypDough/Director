from contextlib import contextmanager, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch
import urllib.request

from desktop_launcher import main as desktop_main
from director import deck_watch
from director.catalog import Catalog
from director.server import LocalServer, main as source_main
from media_fixtures import JPEG, PATTERN_JPEG, deck


ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@contextmanager
def running_workspace(directory):
    with LocalServer(0, directory, schedule=False) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            worker.join(timeout=5)


def fetch(origin, route, payload=None, method="GET"):
    headers = {}
    if method != "GET":
        with fetch(origin, "/api/session") as session:
            token = json.load(session)["token"]
        headers = {"Origin": origin, "X-Director-Token": token, "Content-Type": "application/json"}
    request = urllib.request.Request(origin + route, data=None if payload is None else json.dumps(payload).encode(),
                                     method=method, headers=headers)
    return LOOPBACK.open(request, timeout=6)


def request_json(origin, route, payload=None, method="GET"):
    with fetch(origin, route, payload, method) as response:
        return json.load(response)


class ExportInboxFlowTests(unittest.TestCase):
    def test_download_watch_and_regular_inbox_converge_on_one_private_feed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            workspace = root / "workspace"
            downloads = root / "Downloads"
            downloads.mkdir()
            catalog = Catalog(workspace)
            incoming = downloads / "1234567~1700000000_abcdef12_Test_Deck.zip"
            incoming.write_bytes(deck(("01 - Overlap.jpg", JPEG), ("02 - New.jpg", PATTERN_JPEG)).getvalue())
            with running_workspace(workspace) as origin:
                def process():
                    return request_json(origin, "/api/shotdeck/inbox/process", {}, "POST")

                self.assertEqual(process()["imported"], 0)
                deck_watch.configure(catalog, downloads)
                (catalog.shotdeck_inbox_path() / "First.zip").write_bytes(deck(("First.jpg", JPEG)).getvalue())
                with patch.object(Catalog, "_json", side_effect=AssertionError("local files only")):
                    result = process()
                self.assertEqual(result["status"], "complete")
                self.assertEqual(result["imported"], 2)
                self.assertEqual(result["shotdeck_inbox"]["imported"], 1)
                self.assertEqual(result["deck_watch"]["imported"], 1)
                status = request_json(origin, "/api/sources")["deck_watch"]
                self.assertEqual(status["folder_name"], downloads.name)
                self.assertEqual(status["processed"], 1)
                self.assertNotIn(str(root), str(status))
                shots = request_json(origin, "/api/shotdeck/feed")["shots"]
                self.assertEqual(len(shots), 2)
                self.assertEqual({catalog.media_path(row["id"]).read_bytes() for row in shots}, {JPEG, PATTERN_JPEG})
                self.assertEqual(process()["deck_watch"]["attempted"], 0)
                incoming.write_bytes(b"short download")
                self.assertEqual(process()["status"], "partial")
                deck_watch.configure(catalog, None)
                self.assertNotIn("deck_watch", process())
                self.assertEqual(len(request_json(origin, "/api/shotdeck/feed")["shots"]), 2)

    def test_scheduled_cli_imports_inbox_independently_of_feed_interval(self):
        feed_url = "https://example.invalid/feed.json"
        for launch in (desktop_main, source_main):
            with self.subTest(launcher=launch.__module__), TemporaryDirectory() as directory:
                catalog = Catalog(Path(directory))
                catalog.configure_sources({"sources": [{"id": "fixture", "url": feed_url}]})
                source, = catalog.source_status()["sources"]
                catalog._save_progress(source, next_run=time.time() + 3600)
                inbox = catalog.shotdeck_inbox_path()
                (inbox / "Scheduled deck.zip").write_bytes(deck(("Scheduled reference.jpg", JPEG)).getvalue())
                command = ["Director", "--sync", "--data-dir", directory]
                with (patch.object(Catalog, "_json", return_value={"shots": []}) as feed,
                      patch.object(sys, "argv", command + ["--due-only"])):
                    output = StringIO()
                    with redirect_stderr(output), redirect_stdout(output):
                        launch()
                    self.assertEqual(json.loads(output.getvalue())["imported"], 1)
                    feed.assert_not_called()
                    shot, = catalog.search({"collection": "shotdeck"})["shots"]
                    self.assertEqual(catalog.media_path(shot["id"]).read_bytes(), JPEG)

                    with patch.object(sys, "argv", command), redirect_stdout(StringIO()):
                        launch()
                    feed.assert_called_once_with(feed_url)
                    feed.reset_mock()

                    catalog._save_progress(source, next_run=0)
                    with redirect_stdout(StringIO()):
                        launch()
                    feed.assert_called_once_with(feed_url)

    def test_due_only_requires_sync(self):
        for launch in (desktop_main, source_main):
            with self.subTest(launcher=launch.__module__), patch.object(sys, "argv", ["Director", "--due-only"]):
                error = StringIO()
                with redirect_stderr(error), self.assertRaises(SystemExit) as raised:
                    launch()
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("--due-only requires --sync", error.getvalue())

    def refresh_closed_workspace(self, workspace, status="complete"):
        result = subprocess.run(
            [sys.executable, str(ROOT / "desktop_launcher.py"), "--sync", "--data-dir", str(workspace)],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0 if status == "complete" else 1, result.stderr or result.stdout)
        refreshed = json.loads(result.stdout)
        self.assertEqual(refreshed["status"], status)
        self.assertEqual(refreshed["sources"], [])
        return refreshed

    def change_inbox(self, workspace, *command, expect_success=True):
        result = subprocess.run(
            [sys.executable, str(ROOT / "desktop_launcher.py"), *map(str, command), "--data-dir", str(workspace)],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0 if expect_success else 1, result.stderr)
        return json.loads(result.stdout) if expect_success else result.stderr

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_truncated_motion_does_not_block_an_independent_export(self):
        with TemporaryDirectory(prefix="director-motion-validation-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            watched = root / "Watched clips"
            watched.mkdir()
            self.change_inbox(workspace, "--set-shotdeck-inbox", watched)
            healthy = watched / "02 good.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                            "testsrc2=size=160x96:rate=12:duration=4", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", str(healthy)], check=True, timeout=20)
            raw = healthy.read_bytes()
            truncated = watched / "01 incomplete.mp4"
            truncated.write_bytes(raw[:len(raw) * 2 // 3])
            for path, source in ((truncated, "CRCFAIL1"), (healthy, "CRCOK001")):
                path.with_name(path.name + ".metadata.json").write_text(json.dumps({
                    "source_url": "https://shotdeck.com/shots?shotId=" + source,
                    "original_sha256": sha256(path.read_bytes()).hexdigest(),
                }), encoding="utf-8")
            result = self.refresh_closed_workspace(workspace, "partial")["shotdeck_inbox"]
            self.assertEqual((result["processed_clips"], result["retrying"]), (1, 1))
            self.assertIn(truncated.name, result["last_error"])
            with running_workspace(workspace) as origin:
                clip_id, = request_json(origin, "/api/desk/state")["clips"].keys()
                kept = request_json(origin, "/api/shots/" + clip_id)
                self.assertEqual(kept["original_provenance"]["source_url"], "https://shotdeck.com/shots?shotId=CRCOK001")


    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional for browsing")
    def test_watched_motion_retries_and_matches_an_original_still(self):
        with TemporaryDirectory(prefix="director-motion-inbox-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            watched = root / "Selected originals"
            watched.mkdir()
            first, second = watched / "Council.mp4", watched / "Another council.mp4"
            self.change_inbox(workspace, "--set-shotdeck-inbox", watched)
            for path, pattern in ((first, "testsrc2"), (second, "smptebars")):
                subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                                f"{pattern}=size=96x64:rate=12:duration=1", "-pix_fmt", "yuv420p", str(path)],
                               check=True, timeout=20)

            def sidecar(path, publisher_id, digest):
                path.with_name(path.name + ".metadata.json").write_text(json.dumps({
                    "original_sha256": digest, "source_url": "https://shotdeck.com/shots?shotId=" + publisher_id,
                    "film": "Test Council", "title": "Council group shot", "shot_type": ["Group shot"],
                }), encoding="utf-8")

            self.assertNotIn("shotdeck_inbox", self.refresh_closed_workspace(workspace))
            source_a, source_b = "COUNCILA", "COUNCILB"
            sidecar(first, source_a, "0" * 64)
            sidecar(second, source_b, sha256(second.read_bytes()).hexdigest())
            partial = self.refresh_closed_workspace(workspace, "partial")["shotdeck_inbox"]
            self.assertEqual((partial["imported"], partial["processed_clips"], partial["retrying"]), (0, 1, 1))
            self.assertIn("original MP4's matching SHA-256", partial["last_error"])

            still = watched / "Council deck.zip"
            still.write_bytes(deck(("Council group shot.jpg", JPEG)).getvalue())
            still.with_name(still.name + ".metadata.json").write_text(json.dumps({
                sha256(JPEG).hexdigest(): {"source_url": "https://shotdeck.com/shots?shotId=" + source_a,
                                          "shot_size": "Medium wide shot"},
            }), encoding="utf-8")
            sidecar(first, source_a, sha256(first.read_bytes()).hexdigest())
            synced = self.refresh_closed_workspace(workspace)["shotdeck_inbox"]
            self.assertEqual((synced["imported"], synced["processed_clips"], synced["imported_clips"]), (1, 1, 2))
            self.assertNotIn("shotdeck_inbox", self.refresh_closed_workspace(workspace))

            with running_workspace(workspace) as origin:
                still_item, = request_json(origin, "/api/shots?collection=shotdeck")["shots"]
                clip, = request_json(origin, "/api/desk/matched-clips?id=" + still_item["id"])["clips"]
                attached = request_json(origin, "/api/shots/" + clip["id"])
                self.assertTrue(attached["private_shotdeck_reference"])
                self.assertEqual(attached["original_provenance"]["source_url"].split("=")[-1], source_a)
                self.assertEqual(attached["shot_type"], ["Group shot"])
                with fetch(origin, clip["url"]) as movie:
                    self.assertEqual(movie.read(), first.read_bytes())
                range_request = urllib.request.Request(origin + clip["url"], headers={"Range": "bytes=0-11"})
                with LOOPBACK.open(range_request, timeout=6) as partial_video:
                    self.assertEqual(partial_video.status, 206)
                    self.assertEqual(partial_video.read(), first.read_bytes()[:12])

            duplicate = watched / "Conflicting label.mp4"
            duplicate.write_bytes(first.read_bytes())
            sidecar(duplicate, source_b, sha256(first.read_bytes()).hexdigest())
            rejected = self.refresh_closed_workspace(workspace, "partial")["shotdeck_inbox"]
            self.assertIn("different ShotDeck source", rejected["last_error"])
            with running_workspace(workspace) as origin:
                self.assertEqual(request_json(origin, "/api/desk/matched-clips?id=" + still_item["id"])["clips"], [clip])
                self.assertEqual(len(request_json(origin, "/api/desk/state")["clips"]), 2)

    def test_chosen_inbox_persists_and_waits_for_a_completed_export(self):
        with TemporaryDirectory(prefix="director-export-inbox-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            watched = root / "Private archive" / "Decks cinéma"
            watched.mkdir(parents=True)
            gallery = "/api/shots?collection=shotdeck"
            with running_workspace(workspace) as origin:
                default = request_json(origin, "/api/sources")["shotdeck_inbox"]
                self.assertFalse(default["custom_folder"])
                status = self.change_inbox(workspace, "--set-shotdeck-inbox", watched)
                self.assertTrue(status["custom_folder"])
                exposed = request_json(origin, "/api/sources")["shotdeck_inbox"]
                self.assertRegex(exposed["folder_token"], r"^[a-f0-9]{32}$")
                self.assertNotEqual(exposed.pop("folder_token"), default["folder_token"])
                self.assertEqual(exposed, {"folder": watched.name, "custom_folder": True,
                                           "imported_decks": 0, "retrying": 0, "last_error": ""})

            name = "Personal deck.zip"
            default_archive = workspace / default["folder"] / name
            default_archive.write_bytes(deck(("Default reference.jpg", PATTERN_JPEG)).getvalue())
            watched_archive = watched / name
            downloaded = watched_archive.with_suffix(".zip.crdownload")
            contents = deck(("Watched reference.jpg", JPEG)).getvalue()
            downloaded.write_bytes(contents)
            self.assertEqual(self.refresh_closed_workspace(workspace)["imported"], 0)
            downloaded.rename(watched_archive)
            self.assertEqual(self.refresh_closed_workspace(workspace)["imported"], 1)
            self.assertNotIn("shotdeck_inbox", self.refresh_closed_workspace(workspace))
            self.assertEqual(watched_archive.read_bytes(), contents)

            with running_workspace(workspace) as origin:
                shot, = request_json(origin, gallery)["shots"]
                self.assertEqual(shot["original_sha256"], sha256(JPEG).hexdigest())
                request_json(origin, "/api/shots/" + shot["id"], {"subject_title": "Owner note"}, "PUT")

            unavailable = watched.with_name("Shelf offline")
            watched.rename(unavailable)
            missing = self.refresh_closed_workspace(workspace, status="partial")["shotdeck_inbox"]
            self.assertEqual((missing["custom_folder"], missing["folder"], missing["imported"]), (True, watched.name, 0))
            self.assertTrue(missing["last_error"])
            self.assertFalse(watched.exists())
            self.assertTrue(self.change_inbox(workspace, "--set-shotdeck-inbox", watched, expect_success=False))
            unavailable.rename(watched)
            self.assertNotIn("shotdeck_inbox", self.refresh_closed_workspace(workspace))

            reset = self.change_inbox(workspace, "--reset-shotdeck-inbox")
            self.assertFalse(reset["custom_folder"])
            self.assertEqual(self.refresh_closed_workspace(workspace)["imported"], 1)
            with running_workspace(workspace) as origin:
                retained = request_json(origin, "/api/shots/" + shot["id"])
                self.assertEqual(retained["subject_title"], "Owner note")
                self.assertEqual(request_json(origin, gallery)["total"], 2)
                with fetch(origin, retained["image_url"]) as image:
                    self.assertEqual(image.read(), JPEG)

    def test_open_gallery_observes_committed_metadata_at_the_same_count(self):
        with TemporaryDirectory(prefix="director-export-inbox-") as directory:
            workspace = Path(directory) / "workspace"
            gallery = "/api/shots?collection=shotdeck"
            status = "/api/shotdeck/status"
            with running_workspace(workspace) as origin:
                empty = request_json(origin, status)
                self.assertEqual(empty["total"], 0)
                archive = workspace / "shotdeck-inbox" / "Synthetic export.zip"
                archive.write_bytes(deck(("Synthetic image.jpg", JPEG)).getvalue())
                self.assertEqual(self.refresh_closed_workspace(workspace)["imported"], 1)
                imported = request_json(origin, status)
                self.assertGreater(imported["revision"], empty["revision"])
                before = request_json(origin, gallery)
                self.assertEqual(before["shotdeck_revision"], imported["revision"])
                self.assertEqual(before["shots"][0]["shot_size"], "")

                sid = before["shots"][0]["id"]
                digest = sha256(JPEG).hexdigest()
                source = "https://shotdeck.com/shots?shotId=AbCd1234"
                metadata = {digest: {"source_url": source, "shot_size": "Close-up"}}
                sidecar = archive.with_name(archive.name + ".metadata.json")
                # The extra digest fails after the matching row has been written.
                sidecar.write_text(json.dumps({**metadata, "0" * 64: metadata[digest]}), encoding="utf-8")
                self.refresh_closed_workspace(workspace, status="partial")
                self.assertEqual(request_json(origin, status), imported)
                self.assertEqual(request_json(origin, gallery), before)

                sidecar.write_text(json.dumps(metadata), encoding="utf-8")
                enriched = self.refresh_closed_workspace(workspace)["shotdeck_inbox"]
                self.assertEqual((enriched["imported"], enriched["enriched"]), (0, 1))
                current = request_json(origin, status)
                self.assertEqual(current["total"], imported["total"])
                self.assertGreater(current["revision"], imported["revision"])
                for route in (gallery, gallery + "&q=synthetic", gallery + "&sort=title",
                              gallery + "&shot_size=Close-up", "/api/shots?ids=" + sid):
                    with self.subTest(route=route):
                        view = request_json(origin, route)
                        self.assertEqual(view["shotdeck_revision"], current["revision"])
                        shot, = view["shots"]
                        self.assertEqual((shot["id"], shot["shot_size"], shot["source_url"]), (sid, "Close-up", source))
                self.assertEqual(request_json(origin, "/api/library-size"),
                                 {"count": 1, "shotdeck_revision": current["revision"]})
                feed = request_json(origin, "/api/shotdeck/feed")
                self.assertEqual(feed["revision"], current["revision"])
                self.assertEqual(feed["shots"][0]["source_url"], source)

                sidecar.write_text(json.dumps(metadata) + "\n", encoding="utf-8")
                replay = self.refresh_closed_workspace(workspace)["shotdeck_inbox"]
                self.assertEqual((replay["imported"], replay["enriched"]), (0, 0))
                self.assertEqual(request_json(origin, status), current)

                request_json(origin, "/api/shot-lifecycle", {"action": "archive", "ids": [sid]}, "POST")
                hidden = request_json(origin, status)
                self.assertEqual(hidden["total"], 0)
                self.assertGreater(hidden["revision"], current["revision"])
                request_json(origin, "/api/shots/" + sid, {"subject_title": "Updated while archived"}, "PUT")
                self.assertEqual(request_json(origin, status), hidden)
                request_json(origin, "/api/shot-lifecycle", {"action": "restore", "ids": [sid]}, "POST")
                restored = request_json(origin, status)
                self.assertEqual(restored["total"], 1)
                self.assertGreater(restored["revision"], hidden["revision"])
                self.assertEqual(request_json(origin, gallery)["shots"][0]["subject_title"], "Updated while archived")

    def test_closed_sync_imports_still_and_retains_handwritten_framing_on_reexport(self):
        with TemporaryDirectory(prefix="director-export-inbox-") as directory:
            workspace = Path(directory) / "workspace"
            inbox = workspace / "shotdeck-inbox"
            gallery = "/api/shots?collection=shotdeck"
            with running_workspace(workspace) as origin:
                status = request_json(origin, "/api/sources")
                self.assertTrue(inbox.is_dir())
                self.assertEqual(status["shotdeck_inbox"]["folder"], inbox.name)
                self.assertEqual(status["sources"], [])
                self.assertEqual(request_json(origin, gallery)["total"], 0)
                self.assertEqual(request_json(origin, "/api/shots")["total"], 0)

            archive = inbox / "Synthetic export.zip"
            completed = deck(("Synthetic image.jpg", JPEG)).getvalue()
            archive.write_bytes(completed[:-12])
            incomplete = self.refresh_closed_workspace(workspace, status="partial")
            self.assertEqual(incomplete["imported"], 0)
            self.assertEqual(incomplete["shotdeck_inbox"]["retrying"], 1)
            self.assertEqual(archive.read_bytes(), completed[:-12])
            with running_workspace(workspace) as origin:
                self.assertEqual(request_json(origin, gallery)["total"], 0)

            archive.write_bytes(completed)
            first = self.refresh_closed_workspace(workspace)
            self.assertEqual(first["imported"], 1)
            self.assertEqual(first["shotdeck_inbox"]["retrying"], 0)
            self.assertEqual(archive.read_bytes(), completed)

            with running_workspace(workspace) as origin:
                result = request_json(origin, gallery)
                self.assertEqual((result["total"], result["library_total"]), (1, 1))
                shot, = result["shots"]
                self.assertEqual(shot["original_sha256"], sha256(JPEG).hexdigest())
                self.assertEqual(shot["shot_size"], "")
                with fetch(origin, shot["image_url"]) as image:
                    self.assertEqual(image.headers.get_content_type(), "image/jpeg")
                    self.assertEqual(image.read(), JPEG)
                edited = request_json(origin, "/api/shots/" + shot["id"], {
                    "subject_title": "Owner's framing note", "film": "Synthetic reference", "shot_size": "Wide shot",
                }, "PUT")
                self.assertEqual(edited["title"], "Wide shot · Owner's framing note")

            another = inbox / "Re-export with renamed JPEG.zip"
            repeated = deck(("Renamed image.jpg", JPEG)).getvalue()
            another.write_bytes(repeated)
            second = self.refresh_closed_workspace(workspace)
            self.assertEqual(second["imported"], 0)
            self.assertEqual(second["shotdeck_inbox"]["retrying"], 0)
            self.assertEqual(archive.read_bytes(), completed)
            self.assertEqual(another.read_bytes(), repeated)

            source = "https://shotdeck.com/shots?shotId=AbCd1234"
            sidecar = inbox / (archive.name + ".metadata.json")
            sidecar.write_text(json.dumps({shot["original_sha256"]: {"source_url": source, "shot_size": "Close-up"}}),
                               encoding="utf-8")
            enriched = self.refresh_closed_workspace(workspace)["shotdeck_inbox"]
            self.assertEqual((enriched["imported"], enriched["enriched"]), (0, 1))

            with running_workspace(workspace) as origin:
                result = request_json(origin, gallery + "&shot_size=Wide+shot")
                self.assertEqual((result["total"], result["library_total"]), (1, 1))
                retained, = result["shots"]
                self.assertEqual(retained["id"], shot["id"])
                self.assertEqual(retained["title"], edited["title"])
                self.assertEqual(retained["film"], edited["film"])
                self.assertEqual(retained["shot_size"], edited["shot_size"])
                self.assertEqual(retained["original_filename"], shot["original_filename"])
                self.assertEqual((retained["source_url"], retained["shotdeck_id"]), (source, "AbCd1234"))
                with fetch(origin, retained["image_url"]) as image:
                    self.assertEqual(image.read(), JPEG)


if __name__ == "__main__":
    unittest.main()
