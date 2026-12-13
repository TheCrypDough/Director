import base64
import json
import shutil
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

from director import clip_preview
from director.catalog import Catalog
from director.desk import Desk
from director.server import Handler
from media_fixtures import JPEG
from test_export_inbox_flow import LOOPBACK, fetch, request_json, running_workspace


ROUTE = "/api/desk/clip-preview"
FIXTURE = b"\x00\x00\x00\x18ftypfixture clip bytes"


class ClipPreviewTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.catalog = Catalog(self.directory)
        self.desk = Desk(self.directory, self.catalog)

    def import_fixture(self):
        with patch.object(self.desk, "ffmpeg", side_effect=lambda args: Path(args[-1]).write_bytes(JPEG)):
            return self.desk.import_clip_bytes({}, FIXTURE)["id"]

    def test_rejection_sends_response_before_bounded_discard(self):
        handler = Mock()
        handler.headers = {"Content-Length": "999999999"}
        handler.rfile = BytesIO(b"x" * 100000)
        handler.reply.side_effect = lambda *_: self.assertEqual(handler.rfile.tell(), 0)
        Handler.reject_before_body(handler, "too large", 413)
        handler.reply.assert_called_once_with({"error": "too large"}, 413)
        self.assertTrue(handler.close_connection)
        self.assertEqual(handler.rfile.tell(), 65536)
        self.assertLessEqual(handler.connection.settimeout.call_args.args[0], 0.1)

    def test_rejection_caps_timeout_when_clock_rounds_deadline_up(self):
        handler = Mock()
        handler.headers = {"Content-Length": "1"}
        handler.rfile = BytesIO(b"x")
        with patch("director.server.time.monotonic", return_value=300.0):
            Handler.reject_before_body(handler, "too large", 413)
        handler.connection.settimeout.assert_called_once_with(0.1)

    def test_rejection_stops_on_deadline_even_if_more_data_is_available(self):
        handler = Mock()
        handler.headers = {"Content-Length": "24"}
        handler.rfile.read1.return_value = b"x"
        with patch("director.server.time.monotonic", side_effect=[0, 0.01, 0.11]):
            Handler.reject_before_body(handler, "not allowed", 403)
        handler.rfile.read1.assert_called_once_with(24)
        handler.reply.assert_called_once_with({"error": "not allowed"}, 403)

    def test_http_returns_private_mp4_after_post_checks(self):
        shot_id = self.import_fixture()
        body = b"\x00\x00\x00\x18ftypencoded preview"

        @contextmanager
        def encode(raw):
            self.assertEqual(raw, FIXTURE)
            yield BytesIO(body), len(body)

        with patch("director.clip_preview.encode", side_effect=encode) as encoder, running_workspace(self.directory) as origin:
            for method, status in (("GET", 404), ("HEAD", 404), ("POST", 403)):
                with self.subTest(method=method), self.assertRaises(HTTPError) as error:
                    LOOPBACK.open(Request(origin + ROUTE, method=method), timeout=6)
                with error.exception as response:
                    self.assertEqual(response.code, status)
            token = request_json(origin, "/api/session")["token"]
            request = Request(origin + ROUTE, data=json.dumps({"id": shot_id}).encode(), method="POST",
                              headers={"Origin": "https://another.invalid", "X-Director-Token": token,
                                       "Content-Type": "application/json"})
            with self.assertRaises(HTTPError) as error:
                LOOPBACK.open(request, timeout=6)
            with error.exception as response:
                self.assertEqual(response.code, 403)
                self.assertIn("error", json.load(response))
            with self.assertRaises(HTTPError) as error:
                fetch(origin, ROUTE, {"id": shot_id, "padding": "x" * 4096}, "POST")
            with error.exception as response:
                self.assertEqual(response.code, 413)
                self.assertIn("error", json.load(response))
            encoder.assert_not_called()
            with fetch(origin, ROUTE, {"id": shot_id}, "POST") as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Content-Type"], "video/mp4")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(int(response.headers["Content-Length"]), len(body))
                self.assertEqual(response.read(), body)
            encoder.assert_called_once_with(FIXTURE)

    def test_http_rejects_invalid_inactive_and_changed_clips_before_encoding(self):
        shot_id = self.import_fixture()
        still_id = self.catalog.import_shot({"image_base64": base64.b64encode(JPEG).decode()})["id"]

        def assert_invalid(origin, payload, error_text):
            with self.assertRaises(HTTPError) as error:
                fetch(origin, ROUTE, payload, "POST")
            with error.exception as response:
                self.assertEqual(response.code, 400)
                self.assertIn(error_text, json.load(response)["error"])

        with patch("director.clip_preview.encode") as encoder, running_workspace(self.directory) as origin:
            for bad_id in (None, [], "../../elsewhere.mp4", still_id):
                with self.subTest(shot=bad_id):
                    assert_invalid(origin, {"id": bad_id}, "active imported MP4")
            self.catalog.set_shot_lifecycle({"action": "archive", "ids": [shot_id]})
            assert_invalid(origin, {"id": shot_id}, "active imported MP4")
            self.catalog.set_shot_lifecycle({"action": "restore", "ids": [shot_id]})
            path = self.desk.clip_path(shot_id)
            with patch("director.desk.MAX_CLIP_BYTES", len(FIXTURE) - 1):
                assert_invalid(origin, {"id": shot_id}, "unavailable")
            path.write_bytes(FIXTURE[:-1] + b"X")
            assert_invalid(origin, {"id": shot_id}, "no longer matches its catalog record")
            with self.catalog._db() as db:
                db.execute("ATTACH DATABASE ? AS desk", (str(self.desk.db),))
                db.execute("UPDATE desk.clips SET asset=? WHERE shot=?", ("../" + path.name, shot_id))
            assert_invalid(origin, {"id": shot_id}, "unavailable")
            encoder.assert_not_called()

    def test_legacy_identity_checks_catalog_poster(self):
        shot_id = self.import_fixture()
        with self.catalog._db() as db:
            db.execute("ATTACH DATABASE ? AS desk", (str(self.desk.db),))
            db.execute("DELETE FROM desk.clip_identities")
        with patch("director.clip_preview.encode") as encoder:
            with self.desk.clip_preview(shot_id):
                pass
            encoder.assert_called_once_with(FIXTURE)
            self.catalog.media_path(shot_id).write_bytes(JPEG)
            with self.assertRaisesRegex(ValueError, "clip poster no longer matches"):
                with self.desk.clip_preview(shot_id):
                    pass
            encoder.assert_called_once_with(FIXTURE)

    def test_clip_symlink_is_rejected_even_when_the_bytes_match(self):
        shot_id = self.import_fixture()
        outside = Path(self.enterContext(TemporaryDirectory())) / "same.mp4"
        outside.write_bytes(FIXTURE)
        path = self.desk.clip_path(shot_id)
        path.unlink()
        try:
            path.symlink_to(outside)
        except OSError as error:
            self.skipTest(f"Cannot make a file symlink on this host: {error.strerror}")
        with patch("director.clip_preview.encode") as encoder:
            with self.assertRaisesRegex(ValueError, "saved MP4 is unavailable"):
                with self.desk.clip_preview(shot_id):
                    pass
            encoder.assert_not_called()

    def test_busy_preview_rejects_second_job_and_releases_after_failure(self):
        shot_id = self.import_fixture()
        started, finish = Event(), Event()

        def prepare():
            with self.desk.clip_preview(shot_id):
                pass

        def fail(_raw):
            started.set()
            self.assertTrue(finish.wait(5))
            raise ValueError("Encoding failed.")

        with patch("director.clip_preview.encode", side_effect=fail) as encoder, ThreadPoolExecutor(1) as pool:
            first = pool.submit(prepare)
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(ValueError, "preparing another preview"):
                    prepare()
            finally:
                finish.set()
            with self.assertRaisesRegex(ValueError, "Encoding failed"):
                first.result(timeout=5)
            encoder.assert_called_once_with(FIXTURE)
        with patch("director.clip_preview.encode") as encoder:
            prepare()
            encoder.assert_called_once_with(FIXTURE)

    def test_timeout_and_finished_but_capped_encoder_outputs_are_cleaned_up(self):
        def run(command, *, cwd, timeout, **_kwargs):
            self.assertEqual(timeout, clip_preview.ENCODE_TIMEOUT)
            self.assertEqual(command[command.index("-protocol_whitelist") + 1], "cache,pipe")
            self.assertEqual(command[command.index("-enable_drefs") + 1], "0")
            self.assertEqual(Path(cwd), Path(command[-1]).parent)
            Path(command[-1]).write_bytes(FIXTURE)
            work_dirs.append(Path(cwd))
            if timeout_mode:
                raise subprocess.TimeoutExpired(command, timeout)
            return subprocess.CompletedProcess(command, 0)

        with (patch("director.clip_preview.shutil.which", return_value="ffmpeg"),
              patch("director.clip_preview.subprocess.run", side_effect=run),
              patch("director.clip_preview.MAX_PREVIEW_BYTES", len(FIXTURE))):
            for timeout_mode, message in ((True, "took too long"), (False, "exceeds")):
                with self.subTest(timeout=timeout_mode):
                    work_dirs = []
                    with self.assertRaisesRegex(ValueError, message):
                        with clip_preview.encode(FIXTURE):
                            self.fail("An incomplete preview was served")
                    directory, = work_dirs
                    self.assertFalse(directory.exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe are optional")
    def test_real_hevc_previews_preserve_timing_aspect_and_audio(self):
        def inspect(file):
            result = subprocess.run(
                ["ffprobe", "-v", "error", "-show_streams", "-show_packets", "-of", "json", str(file)],
                capture_output=True, check=True, timeout=15,
            )
            return json.loads(result.stdout)

        def timeline(result, video):
            time_base = Fraction(video["time_base"])
            return sorted(int(packet["pts"]) * time_base for packet in result["packets"]
                          if packet["stream_index"] == video["index"])

        fixtures = (
            ("landscape", "1440x810", "setsar=1", (1280, 720), True),
            ("portrait", "256x1024", "setsar=4/3,setpts=PTS+gte(N\\,4)", (180, 720), False),
        )
        with running_workspace(self.directory) as origin:
            for name, size, video_filter, target_size, audio in fixtures:
                with self.subTest(fixture=name):
                    source = self.directory / f"{name}.mp4"
                    subprocess.run(
                        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24000/1001:duration=0.5",
                         *(["-f", "lavfi", "-i", "sine=frequency=880:duration=0.5", "-c:a", "aac"] if audio else []),
                         "-vf", video_filter, "-c:v", "libx265", "-preset", "ultrafast",
                         "-x265-params", "pools=1:frame-threads=1:log-level=error",
                         "-fps_mode", "passthrough", str(source)],
                        capture_output=True, check=True, timeout=30,
                    )
                    original = inspect(source)
                    raw = source.read_bytes()
                    shot_id = self.desk.import_clip_bytes({}, raw)["id"]
                    assets = sorted(self.desk.dir.iterdir())
                    with fetch(origin, ROUTE, {"id": shot_id}, "POST") as response:
                        body = response.read()
                    self.assertEqual(sorted(self.desk.dir.iterdir()), assets)
                    self.assertEqual(self.desk.clip_path(shot_id).read_bytes(), raw)
                    self.assertLess(body.index(b"moov"), body.index(b"mdat"))
                    target = self.directory / f"{name}-preview.mp4"
                    target.write_bytes(body)
                    preview = inspect(target)
                    source_video, output_video = (result["streams"][0] for result in (original, preview))
                    self.assertEqual((source_video["codec_name"], output_video["codec_name"], output_video["pix_fmt"]),
                                     ("hevc", "h264", "yuv420p"))
                    self.assertEqual((output_video["width"], output_video["height"]), target_size)
                    self.assertEqual(output_video["display_aspect_ratio"], source_video["display_aspect_ratio"])
                    self.assertEqual(timeline(preview, output_video), timeline(original, source_video))
                    self.assertAlmostEqual(float(output_video["duration"]), float(source_video["duration"]), places=4)
                    self.assertEqual([stream["codec_name"] for stream in preview["streams"][1:]], ["aac"] if audio else [])
