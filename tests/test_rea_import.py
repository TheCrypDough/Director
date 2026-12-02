import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from scripts.import_rea_shots import make_collection, observed_images


class ReviewedFrameImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j2fUAAAAASUVORK5CYII=")
        (self.root / "frame.png").write_bytes(png)
        self.row = dict(file="frame.png", sha256=hashlib.sha256(png).hexdigest(), film="Test film",
                        title="A person at a window", shot_size="Medium shot", source_name="Creator",
                        source_url="https://example.org/film", license="Owner-authorized private reference",
                        attribution="Test filmmaker")
        self.manifest = self.root / "import.json"
        self.output = self.root / "new" / "frames.zip"

    def write_manifest(self, mode="local-export"):
        self.manifest.write_text(json.dumps(dict(format=mode, shots=[self.row])), encoding="utf-8")

    def test_local_bundle_is_typed_and_repeatable(self):
        self.write_manifest()
        self.assertEqual(make_collection(self.manifest, self.output), 1)
        with zipfile.ZipFile(self.output) as archive:
            shot, = json.loads(archive.read("shots.json"))
            self.assertEqual(shot["title"], "Medium shot · A person at a window")
            self.assertEqual(shot["origin"], "urn:sha256:" + self.row["sha256"])
        self.assertEqual(make_collection(self.manifest, self.output), 1)
        self.row["title"] = "Different"
        self.write_manifest()
        with self.assertRaises(FileExistsError):
            make_collection(self.manifest, self.output)

    def test_invalid_bundle_cannot_create_a_partial_collection(self):
        for change in (dict(file="../frame.png"), dict(sha256="wrong"), dict(license=""),
                       dict(file="https://example.org/image.png"), dict(source_url="http://127.0.0.1/")):
            with self.subTest(change=change):
                data = dict(format="local-export", shots=[self.row, dict(self.row, **change)])
                self.manifest.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    make_collection(self.manifest, self.output)
                self.assertFalse(self.output.exists())

    def test_real_rea_projection_contains_each_reviewed_image(self):
        source = Path(__file__).resolve().parents[1] / "docs/evidence/rea-film-images.json"
        manifest = json.loads(source.read_text(encoding="utf-8"))
        observations = observed_images(source)
        self.assertEqual(len(manifest["shots"]), 6)
        self.assertEqual(set(observations), {row["observed_url"] for row in manifest["shots"]})
        (self.root / "evidence.json").write_bytes(source.read_bytes())
        self.row.update(evidence_file="evidence.json", observed_url="https://example.org/unobserved.png")
        self.write_manifest("rea")
        with self.assertRaisesRegex(ValueError, "did not record"):
            make_collection(self.manifest, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
