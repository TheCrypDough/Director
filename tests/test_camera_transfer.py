import base64
import hashlib
import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from director.catalog import Catalog
from director.desk import Desk
from director.inbox_motion import import_library_clip
from director.pair_import import import_motion_pair
from director.shotdeck import inbox_status, read_media_inbox_metadata, refresh_inbox
from director.studio_mcp import dispatch
from media_fixtures import JPEG, PATTERN_JPEG, deck


CODE = "AB12CD34"
MOVIE = b"\x00\x00\x00\x18ftypfixture motion bytes"
CAMERA_LABELS = {"people_count": "0", "lighting_type": "Practical", "lens_size": "35 mm",
                 "film_format": "35 mm film", "optical_format": "Anamorphic"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source(code):
    return f"https://shotdeck.com/shots?shotId={code}"


class CameraTransferTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.catalog = Catalog(self.root)
        self.desk = Desk(self.root, self.catalog)
        self.enterContext(patch.object(Desk, "ffmpeg", side_effect=self.fake_ffmpeg))

    @staticmethod
    def fake_ffmpeg(args, **options):
        if args[-1] != "-":
            Path(args[-1]).write_bytes(PATTERN_JPEG)

    def store_still(self, *, reference=True, **labels):
        payload = {"image_base64": base64.b64encode(JPEG).decode(), **labels}
        if reference:
            payload.update(provenance_kind="shotdeck_reference", source_url=source(CODE), original_sha256=digest(JPEG))
        return self.catalog.import_shot(payload)["id"]

    def write_sidecar(self, filename, row):
        target = self.catalog.shotdeck_inbox_path() / (filename + ".metadata.json")
        target.write_text(json.dumps(row), encoding="utf-8")

    def assert_camera_labels(self, shot_id, **overrides):
        expected = dict(CAMERA_LABELS, **overrides)
        shot = self.catalog.get(shot_id)
        self.assertEqual({key: shot.get(key, "") for key in expected}, expected)

    def mcp_frame(self, shot_id):
        state = {"boards": [{"id": "board", "frames": [{"id": "frame", "shot_id": shot_id, "title": "Still"}]}]}
        (self.root / "studio.json").write_text(json.dumps(state), encoding="utf-8")
        request = {"method": "tools/call", "params": {"name": "director_get_frame", "arguments": {
            "board_id": "board", "frame_id": "frame"}}}
        return dispatch(request, self.root)

    def test_checksum_bound_jpeg_zip_and_mp4_sidecars_keep_camera_labels(self):
        folder = self.catalog.shotdeck_inbox_path()
        labels = dict(CAMERA_LABELS, people_count=0, lens_size=" 35 mm ")
        (folder / "Still.jpg").write_bytes(JPEG)
        self.write_sidecar("Still.jpg", dict(labels, original_sha256=digest(JPEG), source_url=source(CODE)))
        (folder / "Stills.zip").write_bytes(deck(("Still.jpg", PATTERN_JPEG)).getvalue())
        self.write_sidecar("Stills.zip", {digest(PATTERN_JPEG): dict(labels, people_count="6+",
                                                                    source_url=source("EF56GH78"))})
        (folder / "Clip.mp4").write_bytes(MOVIE)
        self.write_sidecar("Clip.mp4", dict(labels, original_sha256=digest(MOVIE), source_url=source(CODE)))
        report = refresh_inbox(self.catalog, manual=True)
        self.assertEqual((report["processed_jpegs"], report["processed"], report["processed_clips"],
                          report["retrying"]), (1, 1, 1, 0))
        still_id = "shot-" + digest(JPEG)[:20]
        self.assert_camera_labels(still_id)
        self.assert_camera_labels("shot-" + digest(PATTERN_JPEG)[:20], people_count="6+")
        clip, = self.desk.matched_clips(still_id)
        self.assert_camera_labels(clip["id"])
        self.assertTrue(self.catalog.get(clip["id"])["private_shotdeck_reference"])

    def test_sidecar_rejects_invalid_camera_labels_and_accepts_blank(self):
        for key, value in (("people_count", True), ("people_count", 6), ("film_format", ["35 mm"]),
                           ("lighting_type", "Window\nLight")):
            with self.subTest(key=key, value=value):
                sidecar = {"original_sha256": digest(JPEG), "source_url": source(CODE), key: value}
                with self.assertRaises(ValueError):
                    read_media_inbox_metadata(BytesIO(json.dumps(sidecar).encode()), digest(JPEG), kind="JPEG")
        sidecar = {"original_sha256": digest(JPEG), "source_url": source(CODE), "people_count": " "}
        metadata = read_media_inbox_metadata(BytesIO(json.dumps(sidecar).encode()), digest(JPEG), kind="JPEG")
        self.assertEqual(metadata["people_count"], "")

    def test_named_movie_uses_verified_still_labels_and_replay_preserves_a_cleared_edit(self):
        folder = self.catalog.shotdeck_inbox_path()
        self.catalog.configure_inbox({"folder_token": inbox_status(self.catalog)["folder_token"],
                                      "filename_imports": True})
        photo, movie = f"Film_{CODE}.jpg", f"Film_{CODE}.mp4"
        (folder / photo).write_bytes(JPEG)
        (folder / movie).write_bytes(MOVIE)
        self.write_sidecar(photo, dict(CAMERA_LABELS, original_sha256=digest(JPEG), source_url=source(CODE)))
        self.assertEqual(refresh_inbox(self.catalog, manual=True)["waiting_for_still"], 1)
        still_id = "shot-" + digest(JPEG)[:20]
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET payload=json_set(payload, '$.people_count', 0) WHERE id=?", (still_id,))
        before = self.catalog.get(still_id)

        with patch("director.inbox_motion.verify_motion_pair") as verify:
            report = refresh_inbox(self.catalog, manual=True)
            self.assertEqual((report["processed_clips"], report["retrying"]), (1, 0))
            verify.assert_called_once_with(JPEG, MOVIE)
            clip, = self.desk.matched_clips(still_id)
            self.assert_camera_labels(clip["id"])
            self.catalog.update_shot(clip["id"], {"people_count": "", "lens_size": "50 mm"})
            import_library_clip(self.catalog, filename=movie, film="Film", code=CODE, mp4=MOVIE,
                                complete=lambda db: None)
            self.assert_camera_labels(clip["id"], people_count="", lens_size="50 mm")
        self.assertEqual(self.catalog.get(still_id), before)

    def test_atomic_pair_enriches_existing_clip_from_its_still_without_replacing_known_values(self):
        still_id = self.store_still(**CAMERA_LABELS)
        clip = self.desk.import_clip_bytes({"lighting_type": "Existing annotation", "people_count": "3"}, MOVIE)
        result = import_motion_pair(self.catalog, jpeg=JPEG, mp4=MOVIE, filename=f"Film_{CODE}.jpg", film="Film",
                                    code=CODE, complete=lambda db: None)
        self.assertEqual(result["imported"], 0)
        self.assertEqual(self.desk.matched_clips(still_id)[0]["id"], clip["id"])
        self.assert_camera_labels(clip["id"], lighting_type="Existing annotation", people_count="3")
        self.assert_camera_labels(still_id)

    def test_mcp_context_includes_camera_labels_and_keeps_private_links_out(self):
        shot_id = self.store_still(**dict(CAMERA_LABELS, optical_format="https://private.invalid/details"))
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET payload=json_set(payload, '$.people_count', 0) WHERE id=?", (shot_id,))
        result = self.mcp_frame(shot_id)
        self.assertEqual([block["type"] for block in result["content"]], ["text"])
        metadata = result["structuredContent"]["visual_metadata"]
        self.assertEqual({key: metadata[key] for key in CAMERA_LABELS if key in metadata},
                         {key: value for key, value in CAMERA_LABELS.items() if key != "optical_format"})
        self.assertNotIn("private.invalid", json.dumps(result))
        self.assertNotIn(source(CODE), json.dumps(result))

    def test_mcp_context_includes_camera_labels_with_an_eligible_still(self):
        result = self.mcp_frame(self.store_still(reference=False, **CAMERA_LABELS))
        context, image = result["content"]
        self.assertEqual(json.loads(context["text"])["visual_metadata"], CAMERA_LABELS)
        self.assertEqual(base64.b64decode(image["data"]), JPEG)
