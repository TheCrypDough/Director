import base64
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import shutil
import subprocess
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch
import zlib

from director.catalog import Catalog
from director.sharing import Sharing, SharingError, public_base, public_image, safe_link
from director.studio import Studio
from media_fixtures import JPEG, PATTERN_JPEG


class QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class SharingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.private = self.root / "private"
        self.hosted = self.root / "hosted"
        self.hosted.mkdir()
        self.catalog = Catalog(self.private)
        self.studio = Studio(self.private, self.catalog)
        fixtures = (
            (PATTERN_JPEG, "Selected chart", "Synthetic test chart"),
            (JPEG, "Other chart", "Unselected synthetic test chart"),
        )
        self.shots = [
            self.catalog.import_shot({
                "image_base64": base64.b64encode(image).decode(),
                "title": title,
                "attribution": credit,
                "license": "CC BY 3.0",
            })
            for image, title, credit in fixtures
        ]
        board = self.studio.handle("GET", "/api/studio/boards")["boards"][0]
        board.update(title="Public title <script>alert(1)</script>", notes="PRIVATE BOARD SECRET")
        board["frames"] = [{"id": "chosen", "shot_id": self.shots[0]["id"], "title": '<img src=x onerror="alert(1)">', "notes": "EXPLICIT NOTE <script>bad</script>", "prompt": "PRIVATE PROMPT SECRET"}, {"id": "unselected", "shot_id": self.shots[1]["id"], "title": "UNSELECTED SECRET", "notes": "NEVER SHARE THIS"}]
        self.board = self.studio.handle("PUT", "/api/studio/boards/" + board["id"], board)["board"]
        self.sharing = Sharing(self.private, self.catalog, self.studio, self.hosted, "https://shares.example.org/director/")

    def tearDown(self):
        self.tmp.cleanup()

    def payload(self, **updates):
        return dict(frame_ids=["chosen"], title="Selected study", confirmed=True, rights_confirmed=True, expected_revision=self.board["revision"], **updates)

    def test_disabled_default_and_explicit_confirmation_gate(self):
        with patch.dict("os.environ", {}, clear=True):
            disabled = Sharing(self.private, self.catalog, self.studio)
        self.assertFalse(disabled.status()["configured"])
        with self.assertRaises(SharingError):
            disabled.publish(self.board["id"], self.payload())
        for payload in ({}, {**self.payload(), "confirmed": False}, {**self.payload(), "rights_confirmed": False}):
            with self.assertRaises(SharingError):
                self.sharing.publish(self.board["id"], payload)
        self.assertEqual([], list(self.hosted.iterdir()))

    def test_static_fixture_contains_only_selected_images_and_escaped_public_fields(self):
        record = self.sharing.publish(self.board["id"], self.payload(include_notes=True))
        directory = self.hosted / record["token"]
        self.assertEqual({"index.html", "style.css", "frame-001.jpg"}, {p.name for p in directory.iterdir()})
        text = (directory / "index.html").read_text(encoding="utf-8")
        self.assertIn("&lt;img", text)
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;", text)
        self.assertNotIn("<script>", text)
        for secret in ("PRIVATE PROMPT SECRET", "PRIVATE BOARD SECRET", "UNSELECTED SECRET", "NEVER SHARE THIS", str(self.private), self.shots[1]["attribution"]):
            self.assertNotIn(secret, text)
        self.assertIn(self.shots[0]["attribution"], text)
        self.assertIn("CC BY 3.0", text)
        # Serve only the actual generated static directory, independently of the
        # Director server. No deployment or real public host is involved.
        host = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietStaticHandler, directory=str(self.hosted)))
        thread = threading.Thread(target=host.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{host.server_port}/{record['token']}/"
            with urllib.request.urlopen(url) as response:
                self.assertEqual(200, response.status)
                self.assertIn(b"Selected study", response.read())
            with self.assertRaises(urllib.error.HTTPError) as context:
                urllib.request.urlopen(url + "studio.json")
            self.assertEqual(404, context.exception.code)
            self.sharing.revoke(record["token"], {"confirmed": True})
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(url)
        finally:
            host.shutdown()
            host.server_close()
            thread.join(timeout=3)

    def test_notes_are_excluded_by_default_and_revision_is_checked(self):
        record = self.sharing.publish(self.board["id"], self.payload())
        text = (self.hosted / record["token"] / "index.html").read_text()
        self.assertNotIn("EXPLICIT NOTE", text)
        self.assertNotIn("PRIVATE BOARD SECRET", text)
        with self.assertRaises(SharingError):
            self.sharing.publish(self.board["id"], {**self.payload(), "expected_revision": -1})
        for ids in (["../secret"], ["chosen", "chosen"], [], ["other-board-frame"]):
            with self.assertRaises(SharingError):
                self.sharing.publish(self.board["id"], {**self.payload(), "frame_ids": ids})

    def test_rights_links_are_safe_and_personal_rights_must_be_recorded(self):
        self.assertEqual("https://credits.example.org/work", safe_link("https://credits.example.org/work"))
        for private_url in ("https://credits.example.org/work?signature=private", "https://credits.example.org/#access", "https://user@credits.example.org/work"):
            self.assertIsNone(safe_link(private_url))
        shot = self.catalog.import_shot({"title": "Personal still", "image_base64": base64.b64encode(PATTERN_JPEG + b"trailing-private").decode(), "attribution": "Owner credit"})
        self.board["frames"][0]["shot_id"] = shot["id"]
        self.board = self.studio.handle("PUT", "/api/studio/boards/" + self.board["id"], self.board)["board"]
        with self.assertRaises(SharingError):
            self.sharing.publish(self.board["id"], self.payload())
        self.catalog.update_shot(shot["id"], {"license": "Copyright owner permission", "source_url": "javascript:alert(1)", "license_url": 'https://good.example/\" onclick=\"bad'})
        record = self.sharing.publish(self.board["id"], self.payload())
        text = (self.hosted / record["token"] / "index.html").read_text()
        self.assertNotIn("javascript:", text)
        self.assertNotIn('onclick="bad', text)
        self.assertNotIn(b"trailing-private", (self.hosted / record["token"] / "frame-001.jpg").read_bytes())

    def test_shotdeck_reference_blocks_public_snapshot_even_with_edited_rights(self):
        shot = self.catalog.get(self.shots[1]["id"])
        shot.update(provenance_kind="shotdeck_reference", license="CC0 1.0")
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(shot), shot["id"]))

        for selected in (["unselected"], ["chosen", "unselected"]):
            with self.subTest(selected=selected):
                with self.assertRaisesRegex(SharingError, "ShotDeck"):
                    self.sharing.publish(self.board["id"], {**self.payload(), "frame_ids": selected})
                self.assertEqual([], list(self.hosted.iterdir()))
                self.assertEqual([], self.sharing.board_shares(self.board["id"])["shares"])

        record = self.sharing.publish(self.board["id"], self.payload())
        self.assertEqual(1, record["frame_count"])

    def test_shotdeck_clip_poster_blocks_snapshot_when_stored_as_personal_import(self):
        shot = self.shots[1]
        current = self.catalog.get(shot["id"])
        official = {"source_name": "ShotDeck official motion export + private comparison edit",
                    "source_url": "https://shotdeck.com/shots?shotId=TESTCLIP"}
        for metadata in (official, {"original_provenance": official}):
            with self.subTest(metadata=metadata):
                record = {**current, **metadata, "license": "CC0 1.0"}
                with self.catalog._db() as db:
                    db.execute("UPDATE shots SET payload=? WHERE id=?", (json.dumps(record), shot["id"]))
                with self.assertRaisesRegex(SharingError, "ShotDeck"):
                    self.sharing.publish(self.board["id"], {**self.payload(), "frame_ids": ["unselected"]})
                self.assertEqual([], list(self.hosted.iterdir()))

    def test_embedded_jpeg_metadata_is_removed_without_modifying_original(self):
        source = self.catalog.media_path(self.shots[0]["id"])
        original = source.read_bytes()
        marker = b"Exif\0\0PRIVATE GPS METADATA"
        preview = b"JFXX\0PRIVATE THUMBNAIL"
        app0 = b"\xff\xe0" + (len(preview) + 2).to_bytes(2, "big") + preview
        with_exif = original[:2] + app0 + b"\xff\xe1" + (len(marker) + 2).to_bytes(2, "big") + marker + original[2:] + b"TRAILING PRIVATE DATA"
        cleaned, ext = public_image(with_exif)
        self.assertEqual(".jpg", ext)
        self.assertNotIn(marker, cleaned)
        self.assertNotIn(preview, cleaned)
        self.assertNotIn(b"TRAILING PRIVATE DATA", cleaned)
        self.assertEqual(original, source.read_bytes())

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required to verify independent still decoding")
    def test_real_png_webp_and_jpeg_keep_decoded_pixels_without_metadata(self):
        secret = b"comment\0Private location"
        ffmpeg = [shutil.which("ffmpeg"), "-nostdin", "-v", "error"]
        def pixels(data):
            return subprocess.run(ffmpeg + ["-i", "pipe:0", "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                                  input=data, capture_output=True, check=True, timeout=20).stdout
        for ext, codec in ((".png", "png"), (".webp", None), (".jpg", "mjpeg")):
            with self.subTest(ext=ext):
                if ext == ".webp":
                    # A 4x4 solid red lossless WebP. FFmpeg's native decoder
                    # works on builds that omit the optional libwebp encoder.
                    original = base64.b64decode("UklGRhwAAABXRUJQVlA4TA8AAAAvA8AAAAcQ9Y/+ByKi/wEA")
                else:
                    original = subprocess.run(ffmpeg + ["-i", "pipe:0", "-vf", "scale=32:24", "-frames:v", "1", "-c:v", codec, "-f", "image2pipe", "pipe:1"],
                                              input=PATTERN_JPEG, capture_output=True, check=True, timeout=20).stdout
                if ext == ".png":
                    chunk = b"tEXt" + secret
                    metadata = len(secret).to_bytes(4, "big") + chunk + zlib.crc32(chunk).to_bytes(4, "big")
                    private = original[:-12] + metadata + original[-12:]
                elif ext == ".webp":
                    chunk = b"XMP " + len(secret).to_bytes(4, "little") + secret + bytes(len(secret) % 2)
                    body = original[8:] + chunk
                    private = b"RIFF" + len(body).to_bytes(4, "little") + body
                else:
                    private = original[:2] + b"\xff\xfe" + (len(secret) + 2).to_bytes(2, "big") + secret + original[2:]
                clean, actual_ext = public_image(private + b"PRIVATE TRAILER")
                self.assertEqual(ext, actual_ext)
                self.assertNotIn(secret, clean)
                self.assertNotIn(b"PRIVATE TRAILER", clean)
                self.assertEqual(pixels(original), pixels(clean))

    def test_reconfigured_static_directory_cannot_falsely_revoke(self):
        record = self.sharing.publish(self.board["id"], self.payload())
        other = self.root / "different-static-host"
        other.mkdir()
        changed = Sharing(self.private, self.catalog, self.studio, other, self.sharing.base_url)
        with self.assertRaisesRegex(SharingError, "original static directory"):
            changed.revoke(record["token"], {"confirmed": True})
        self.assertTrue((self.hosted / record["token"] / "index.html").is_file())
        self.assertFalse(changed.board_shares(self.board["id"])["shares"][0].get("revoked_at"))

    def test_revoke_is_scoped_and_preserves_unowned_material(self):
        record = self.sharing.publish(self.board["id"], self.payload())
        directory = self.hosted / record["token"]
        unexpected = directory / "operator-note.txt"
        unexpected.write_text("Do not delete")
        for token in ("../private", "..", record["token"] + "/index.html"):
            with self.assertRaises(SharingError):
                self.sharing.revoke(token, {"confirmed": True})
        with self.assertRaises(SharingError):
            self.sharing.revoke(record["token"], {})
        self.sharing.revoke(record["token"], {"confirmed": True})
        self.assertTrue(unexpected.exists())
        self.assertFalse((directory / "index.html").exists())
        self.assertTrue(Sharing(self.private, self.catalog, self.studio, self.hosted, "https://shares.example.org/").board_shares(self.board["id"])["shares"][0]["revoked_at"])

    def test_rotate_replaces_public_origin_path_and_keeps_snapshot_bytes(self):
        published = self.sharing.publish(self.board["id"], self.payload(include_notes=True))
        previous = self.hosted / published["token"]
        original = {path.name: path.read_bytes() for path in previous.iterdir()}
        endpoint = "/api/sharing/rotate/" + published["token"]
        with self.assertRaisesRegex(SharingError, "Confirm"):
            self.sharing.handle("POST", endpoint, {})
        self.assertTrue(previous.is_dir())

        self.board["title"] = "Changed private title"
        self.studio.handle("PUT", "/api/studio/boards/" + self.board["id"], self.board)
        host = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietStaticHandler, directory=str(self.hosted)))
        thread = threading.Thread(target=host.serve_forever, daemon=True)
        thread.start()
        try:
            result = self.sharing.handle("POST", endpoint, {"confirmed": True})
            self.assertNotEqual(published["token"], result["token"])
            origin = f"http://127.0.0.1:{host.server_port}"
            for name, data in original.items():
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(f"{origin}/{published['token']}/{name}")
                self.assertEqual(404, error.exception.code)
                with urllib.request.urlopen(f"{origin}/{result['token']}/{name}") as response:
                    self.assertEqual(data, response.read())
            old, new = self.sharing.board_shares(self.board["id"])["shares"]
            self.assertEqual("revoked", old["status"])
            self.assertTrue(old["revoked_at"])
            self.assertEqual("published", new["status"])
            self.assertEqual(published["revision"], new["revision"])
            self.assertTrue(new["notes_included"])
            self.assertEqual(new["token"], self.sharing.handle("POST", endpoint, {"confirmed": True})["token"])
        finally:
            host.shutdown()
            host.server_close()
            thread.join(timeout=3)

    def test_rotate_preserves_operator_files_and_rejects_changed_host(self):
        published = self.sharing.publish(self.board["id"], self.payload())
        endpoint = "/api/sharing/rotate/" + published["token"]
        directory = self.hosted / published["token"]
        unowned = directory / "operator.txt"
        unowned.write_text("Keep")
        with self.assertRaisesRegex(SharingError, "operator"):
            self.sharing.handle("POST", endpoint, {"confirmed": True})
        self.assertEqual("Keep", unowned.read_text())
        self.assertTrue((directory / "index.html").is_file())
        self.assertEqual([directory], list(self.hosted.iterdir()))
        unowned.unlink()
        changed = Sharing(self.private, self.catalog, self.studio, self.hosted, "https://different.example.org/")
        with self.assertRaisesRegex(SharingError, "original"):
            changed.handle("POST", endpoint, {"confirmed": True})
        self.assertTrue(directory.is_dir())

    def test_rotate_resumes_after_private_completion_write_fails(self):
        published = self.sharing.publish(self.board["id"], self.payload())
        endpoint = "/api/sharing/rotate/" + published["token"]
        save, calls = self.sharing._save, []

        def fail_completion():
            calls.append(1)
            if len(calls) == 1:
                save()
            else:
                raise OSError("Full disk after rotation")

        with patch.object(self.sharing, "_save", side_effect=fail_completion):
            with self.assertRaisesRegex(SharingError, "Retry"):
                self.sharing.handle("POST", endpoint, {"confirmed": True})
        self.assertFalse((self.hosted / published["token"]).exists())
        replacement, = self.hosted.iterdir()
        restarted = Sharing(self.private, self.catalog, self.studio, self.hosted, self.sharing.base_url)
        pending, = restarted.board_shares(self.board["id"])["shares"]
        self.assertTrue(pending["rotation_pending"])
        result = restarted.handle("POST", endpoint, {"confirmed": True})
        self.assertEqual(replacement.name, result["token"])
        self.assertEqual([replacement], list(self.hosted.iterdir()))
        self.assertEqual(replacement.name, restarted.handle("POST", endpoint, {"confirmed": True})["token"])

    def test_rotate_does_not_touch_origin_when_intent_cannot_be_saved(self):
        published = self.sharing.publish(self.board["id"], self.payload())
        endpoint = "/api/sharing/rotate/" + published["token"]
        with patch.object(self.sharing, "_save", side_effect=OSError("Full disk before rotation")):
            with self.assertRaisesRegex(SharingError, "existing link"):
                self.sharing.handle("POST", endpoint, {"confirmed": True})
        self.assertEqual([self.hosted / published["token"]], list(self.hosted.iterdir()))
        self.assertFalse(self.sharing.board_shares(self.board["id"])["shares"][0]["rotation_pending"])

    def test_revoke_pending_rotation_removes_owned_files_before_or_after_move(self):
        for moved in (False, True):
            with self.subTest(moved=moved):
                published = self.sharing.publish(self.board["id"], self.payload())
                token = published["token"]
                endpoint = "/api/sharing/rotate/" + token
                if moved:
                    save = self.sharing._save
                    def fail_after_move():
                        if not (self.hosted / token).exists():
                            raise OSError("Full disk after rotation")
                        save()
                    failure = patch.object(self.sharing, "_save", side_effect=fail_after_move)
                else:
                    failure = patch("director.sharing.os.rename", side_effect=OSError("Static host busy"))
                with failure, self.assertRaises(SharingError):
                    self.sharing.handle("POST", endpoint, {"confirmed": True})

                restarted = Sharing(self.private, self.catalog, self.studio, self.hosted, self.sharing.base_url)
                pending = next(s for s in restarted.board_shares(self.board["id"])["shares"] if s["token"] == token)
                self.assertTrue(pending["rotation_pending"])
                active = next(path for path in self.hosted.iterdir() if (path / "index.html").is_file())
                (active / "operator-note.txt").write_text("Keep")
                with self.assertRaisesRegex(SharingError, "operator"):
                    restarted.handle("POST", endpoint, {"confirmed": True})

                with patch.object(restarted, "_save", side_effect=OSError("Full disk after revocation")):
                    with self.assertRaisesRegex(SharingError, "Retry revocation"):
                        restarted.revoke(token, {"confirmed": True})
                restarted = Sharing(self.private, self.catalog, self.studio, self.hosted, self.sharing.base_url)
                result = restarted.revoke(token, {"confirmed": True})
                self.assertEqual(["operator-note.txt"], result["retained_unowned_files"])
                self.assertEqual({"operator-note.txt"}, {path.name for path in active.iterdir()})
                self.assertEqual("Keep", (active / "operator-note.txt").read_text())
                revoked = next(s for s in restarted.board_shares(self.board["id"])["shares"] if s["token"] == token)
                self.assertEqual("revoked", revoked["status"])
                self.assertFalse(revoked["rotation_pending"])
                self.sharing = restarted

    def test_revoke_pending_rotation_refuses_ambiguous_directories(self):
        published = self.sharing.publish(self.board["id"], self.payload())
        token = published["token"]
        replacement = "R" * 32
        with patch("director.sharing.secrets.token_urlsafe", return_value=replacement):
            with patch("director.sharing.os.rename", side_effect=OSError("Static host busy")):
                with self.assertRaises(SharingError):
                    self.sharing.rotate(token, {"confirmed": True})
        foreign = self.hosted / replacement
        foreign.mkdir()
        (foreign / "index.html").write_text("Operator-owned")
        with self.assertRaisesRegex(SharingError, "directories changed"):
            self.sharing.revoke(token, {"confirmed": True})
        self.assertEqual("Operator-owned", (foreign / "index.html").read_text())
        self.assertTrue((self.hosted / token / "index.html").is_file())

    def test_public_directory_and_base_url_are_strict(self):
        for url in ("http://shares.example.org", "https://localhost/", "https://127.0.0.1/", "https://10.0.0.1/", "https://user:pass@shares.example.org", "https://shares.example.org/../private", "https://shares.example.org/?token=secret"):
            with self.assertRaises(SharingError):
                public_base(url)
        for directory in (self.private, self.private / "public", self.root, self.root / "missing"):
            sharing = Sharing(self.private, self.catalog, self.studio, directory, "https://shares.example.org")
            self.assertFalse(sharing.status()["configured"])
        self.assertEqual("https://shares.example.org/path/", public_base("https://shares.example.org/path"))

    def test_http_mutations_require_session_token_and_explicit_consent(self):
        from director.server import LocalServer
        with patch.dict("os.environ", {"DIRECTOR_SHARE_DIR": str(self.hosted), "DIRECTOR_SHARE_BASE_URL": "https://shares.example.org/"}):
            server = LocalServer(0, self.private, schedule=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            path = server.origin + "/api/sharing/boards/" + self.board["id"]
            with urllib.request.urlopen(path) as response:
                self.assertTrue(json.load(response)["configured"])
            self.assertEqual([], list(self.hosted.iterdir()))
            request = urllib.request.Request(path, data=json.dumps(self.payload()).encode(), headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as context:
                urllib.request.urlopen(request)
            self.assertEqual(403, context.exception.code)
            request.add_header("X-Director-Token", server.token)
            request.data = json.dumps({**self.payload(), "confirmed": False}).encode()
            with self.assertRaises(urllib.error.HTTPError) as context:
                urllib.request.urlopen(request)
            self.assertEqual(400, context.exception.code)
            self.assertEqual([], list(self.hosted.iterdir()))
            request.data = json.dumps(self.payload()).encode()
            with urllib.request.urlopen(request) as response:
                published = json.load(response)
                self.assertTrue(published["url"].startswith("https://shares.example.org/"))
            rotation = urllib.request.Request(
                server.origin + "/api/sharing/rotate/" + published["token"],
                data=b'{"confirmed":true}', headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as context:
                urllib.request.urlopen(rotation)
            self.assertEqual(403, context.exception.code)
            rotation.add_header("X-Director-Token", server.token)
            rotation.add_header("Origin", "https://different.example.org/")
            with self.assertRaises(urllib.error.HTTPError) as context:
                urllib.request.urlopen(rotation)
            self.assertEqual(403, context.exception.code)
            self.assertTrue((self.hosted / published["token"]).is_dir())
            rotation.add_header("Origin", server.origin)
            with urllib.request.urlopen(rotation) as response:
                replacement = json.load(response)
            self.assertNotEqual(published["token"], replacement["token"])
            self.assertEqual([replacement["token"]], [directory.name for directory in self.hosted.iterdir()])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    def test_write_failures_cannot_orphan_public_snapshots(self):
        with patch.object(self.sharing, "_save", side_effect=OSError("disk full")):
            with self.assertRaises(SharingError):
                self.sharing.publish(self.board["id"], self.payload())
        self.assertEqual([], list(self.hosted.iterdir()))

        save = self.sharing._save
        calls = []
        def fail_completion():
            calls.append(1)
            if len(calls) == 1:
                save()
            else:
                raise OSError("disk full after publication")
        with patch.object(self.sharing, "_save", side_effect=fail_completion):
            with self.assertRaises(SharingError):
                self.sharing.publish(self.board["id"], self.payload())
        restarted = Sharing(self.private, self.catalog, self.studio, self.hosted, "https://shares.example.org/")
        record = restarted.board_shares(self.board["id"])["shares"][0]
        self.assertEqual("preparing", record["status"])
        self.assertTrue((self.hosted / record["token"] / "index.html").exists())
        restarted.revoke(record["token"], {"confirmed": True})
        self.assertEqual([], list(self.hosted.iterdir()))

    def test_interrupted_staging_and_revocation_retry_preserve_ownership(self):
        class PowerLoss(BaseException):
            pass
        original_write = Path.write_bytes
        def interrupt(path, data):
            original_write(path, data)
            if path.name == "frame-001.jpg":
                raise PowerLoss()
        with patch.object(Path, "write_bytes", interrupt):
            with self.assertRaises(PowerLoss):
                self.sharing.publish(self.board["id"], self.payload())
        restarted = Sharing(self.private, self.catalog, self.studio, self.hosted, self.sharing.base_url)
        record = restarted.board_shares(self.board["id"])["shares"][0]
        pending = self.hosted / (".director-pending-" + record["token"])
        self.assertTrue((pending / "frame-001.jpg").is_file())
        with patch.object(restarted, "_save", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(SharingError, "Retry revocation"):
                restarted.revoke(record["token"], {"confirmed": True})
        self.assertEqual([], list(self.hosted.iterdir()))
        restarted.revoke(record["token"], {"confirmed": True})
        operator = self.hosted / record["token"]
        operator.mkdir()
        (operator / "index.html").write_text("operator-owned")
        restarted.revoke(record["token"], {"confirmed": True})
        self.assertEqual("operator-owned", (operator / "index.html").read_text())

    @unittest.skipUnless(shutil.which("node"), "Node is unavailable for the browser component event test")
    def test_component_never_publishes_until_selection_consent_and_submit(self):
        module = (Path(__file__).resolve().parent.parent / "static" / "sharing.js").as_uri()
        script = r'''
import assert from 'node:assert/strict';
const {mountSharing}=await import(MODULE);
const calls=[];let selected=[];let permission=false;
const button={disabled:false};
const controls={'[name=public-title]':{value:'Chosen public title'},'[name=include-notes]':{checked:false},'[name=include-board-notes]':{checked:false},'[name=rights]':{checked:false},'[name=public]':{checked:false},'button[type=submit]':button};
const form={reportValidity:()=>permission,querySelector:s=>controls[s],querySelectorAll:()=>selected};
const list={innerHTML:'',querySelectorAll:()=>[]};
const container={innerHTML:'',querySelector:s=>s==='[data-share-links]'?list:form};
globalThis.document={querySelector:()=>({textContent:'',classList:{add(){},remove(){}}})};
globalThis.setTimeout=()=>0;
const ctx={api:async(path,payload)=>{calls.push({path,payload});return {configured:true,message:'Test host',shares:[]}}};
await mountSharing(container,ctx,{id:'board',revision:7,title:'My board',frames:[{id:'one',shot_id:'shot',title:'Only this'}]});
assert.equal(calls.filter(c=>c.payload).length,0,'mount must never publish');
assert.ok(!container.innerHTML.includes(' checked'),'no checkboxes may be preselected');
await form.onsubmit({preventDefault(){}});
assert.equal(calls.filter(c=>c.payload).length,0,'no selected images');
selected=[{value:'one'}];await form.onsubmit({preventDefault(){}});
assert.equal(calls.filter(c=>c.payload).length,0,'rights/public confirmation missing');
permission=true;controls['[name=rights]'].checked=true;controls['[name=public]'].checked=true;
await form.onsubmit({preventDefault(){}});
const posts=calls.filter(c=>c.payload);assert.equal(posts.length,1);
assert.deepEqual(posts[0].payload.frame_ids,['one']);assert.equal(posts[0].payload.expected_revision,7);
assert.equal(posts[0].payload.confirmed,true);assert.equal(posts[0].payload.rights_confirmed,true);
assert.equal(controls['[name=rights]'].checked,false,'consent reset after publication');
'''.replace("MODULE", json.dumps(module))
        result = subprocess.run([shutil.which("node"), "--input-type=module", "--eval", script], capture_output=True, text=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node is unavailable for the browser component event test")
    def test_component_confirms_rotation_and_offers_retry_after_interruption(self):
        module = (Path(__file__).resolve().parent.parent / "static" / "sharing.js").as_uri()
        script = r'''
import assert from 'node:assert/strict';
const {mountSharing}=await import(MODULE);
const old={token:'old',url:'https://shares.example.org/old/',published_at:'2026-12-02',status:'published',frame_count:1};
const replacement={...old,token:'replacement',url:'https://shares.example.org/replacement/'};
const button={dataset:{shareAction:'rotate',shareToken:old.token},disabled:false};
const list={innerHTML:'',querySelectorAll:()=>list.innerHTML.includes('data-share-action="rotate"')?[button]:[]};
const container={innerHTML:'',querySelector:s=>s==='[data-share-links]'?list:null};
const notice={textContent:'',classList:{add(){},remove(){}}};
globalThis.document={querySelector:()=>notice};
globalThis.setTimeout=()=>0;
let shares=[old], confirmed=false;
globalThis.window={confirm:()=>confirmed};
const posts=[];
const ctx={api:async(path,payload)=>{
  if(!payload)return {configured:true,message:'Test host',shares};
  posts.push({path,payload});
  if(posts.length===1){
    shares=[{...old,rotation_pending:true}];
    throw Error('Retry after interruption.');
  }
  shares=[{...old,revoked_at:'2026-12-02'},replacement];
  return {message:'Replaced'};
}};
await mountSharing(container,ctx,{id:'board',title:'My board',frames:[]});
assert.match(list.innerHTML,/Replace link/);
assert.equal(posts.length,0);
await button.onclick();
assert.equal(posts.length,0);
confirmed=true;
await button.onclick();
assert.deepEqual(posts[0],{path:'/api/sharing/rotate/old',payload:{confirmed:true}});
assert.match(list.innerHTML,/Finish replacing link/);
assert.match(list.innerHTML,/Revoke this link/);
assert.doesNotMatch(list.innerHTML,/https:\/\/shares\.example\.org\/old\//);
assert.equal(notice.textContent,'Retry after interruption.');
await button.onclick();
assert.deepEqual(posts[1],posts[0]);
assert.match(list.innerHTML,/Revoked/);
assert.match(list.innerHTML,/https:\/\/shares\.example\.org\/replacement\//);
'''.replace("MODULE", json.dumps(module))
        result = subprocess.run([shutil.which("node"), "--input-type=module", "--eval", script], capture_output=True, text=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr)


if __name__ == "__main__":
    unittest.main()
