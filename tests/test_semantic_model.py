import hashlib
import importlib.util
import io
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from director import semantic_model
from director.semantic_model import SemanticModel, SemanticModelError


class ModelInstallTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        self.workspace = Path(scratch) / "workspace"
        self.workspace.mkdir()
        self.model = SemanticModel(self.workspace)
        self.files = {"tokenizer.json": b"tokenizer", "onnx/vision.onnx": b"vision"}
        assets = tuple((name, len(data), hashlib.sha256(data).hexdigest())
                       for name, data in self.files.items())
        self.enterContext(patch.object(semantic_model, "_ASSETS", assets))
        self.enterContext(patch.object(SemanticModel, "_runtime", return_value=object()))
        self.enterContext(patch.object(SemanticModel, "_preflight"))

    def open_fixture(self, path):
        return io.BytesIO(self.files[path])

    def test_status_is_read_only_and_offline(self):
        with patch.object(semantic_model, "_open_download", side_effect=AssertionError("network")):
            status = self.model.status()
            with self.assertRaises(SemanticModelError) as raised:
                self.model.encode_text("warm light")
        self.assertEqual(status["model_state"], "missing")
        self.assertEqual(status["model_bytes"], 15)
        self.assertEqual(raised.exception.status, 503)
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_unavailable_runtime_prevents_download(self):
        with patch.object(SemanticModel, "_runtime", side_effect=ImportError("missing runtime")):
            with patch.object(semantic_model, "_open_download", side_effect=AssertionError("network")):
                self.assertEqual(self.model.status()["model_state"], "unavailable")
                self.assertEqual(self.model.install()["model_state"], "unavailable")
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_pinned_parts_publish_together_and_detect_same_size_corruption(self):
        with patch.object(semantic_model, "_open_download", self.open_fixture):
            self.assertEqual(self.model.install()["model_state"], "ready")
        with patch.object(semantic_model, "_open_download", side_effect=AssertionError("network")):
            self.assertEqual(SemanticModel(self.workspace).status()["model_state"], "ready")
        package, = (self.workspace / "semantic-model").iterdir()
        self.assertEqual(package.read_bytes(), b"tokenizervision")
        package.write_bytes(b"tokenizerbroken")
        self.assertEqual(self.model.status()["model_state"], "error")
        with patch.object(semantic_model, "_open_download", self.open_fixture):
            self.assertEqual(self.model.install()["model_state"], "ready")
        self.assertEqual(list(package.parent.iterdir()), [package])

    def test_length_digest_and_preflight_failures_leave_no_active_model(self):
        for bad in (b"bad", b"bad___", b"too-long"):
            with self.subTest(bad=bad):
                def bad_asset(path):
                    return io.BytesIO(bad) if path.endswith(".onnx") else self.open_fixture(path)

                with patch.object(semantic_model, "_open_download", bad_asset):
                    self.assertEqual(self.model.install()["model_state"], "error")
                self.assertEqual(list((self.workspace / "semantic-model").iterdir()), [])

        with patch.object(semantic_model, "_open_download", self.open_fixture):
            with patch.object(SemanticModel, "_preflight", side_effect=RuntimeError("bad model")):
                self.assertEqual(self.model.install()["model_state"], "error")
        self.assertEqual(list((self.workspace / "semantic-model").iterdir()), [])

    def test_install_state_is_visible_during_one_concurrent_download(self):
        entered = threading.Event()
        release = threading.Event()
        outcome = []

        def blocked_asset(path):
            entered.set()
            if not release.wait(5):
                raise AssertionError("test timed out")
            return self.open_fixture(path)

        with patch.object(semantic_model, "_open_download", blocked_asset):
            worker = threading.Thread(target=lambda: outcome.append(self.model.install()))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.model.status()["model_state"], "installing")
                self.assertEqual(self.model.install()["model_state"], "installing")
            finally:
                release.set()
                worker.join(5)
        self.assertEqual(outcome[0]["model_state"], "ready")

    def link_directory(self, link, target):
        try:
            if os.name == "nt":
                subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                               check=True, capture_output=True)
            else:
                link.symlink_to(target, target_is_directory=True)
        except (OSError, subprocess.CalledProcessError, NotImplementedError):
            self.skipTest("Creating symlinks requires platform support and permission")

    def test_workspace_parent_alias_resolves_without_allowing_workspace_links(self):
        parent = self.workspace.parent / "parent"
        parent.mkdir()
        workspace = parent / "workspace"
        workspace.mkdir()
        alias = parent.with_name("alias")
        self.link_directory(alias, parent)
        with patch.object(semantic_model, "_open_download", self.open_fixture):
            model = SemanticModel(alias / workspace.name)
            self.assertEqual(model.status()["model_state"], "missing")
            self.assertEqual(model.install()["model_state"], "ready")
        self.assertEqual(SemanticModel(workspace).status()["model_state"], "ready")
        self.assertEqual(SemanticModel(alias).status()["model_state"], "error")

    def test_model_directory_link_is_rejected_without_touching_target(self):
        outside = self.workspace.parent / "outside"
        outside.mkdir()
        self.link_directory(self.workspace / "semantic-model", outside)
        with patch.object(semantic_model, "_open_download", side_effect=AssertionError("network")):
            self.assertEqual(self.model.status()["model_state"], "error")
            self.assertEqual(self.model.install()["model_state"], "error")
        self.assertEqual(list(outside.iterdir()), [])

    def test_redirect_policy_rejects_non_cdn_destinations(self):
        redirect = semantic_model._ModelRedirect()
        origin = Request("https://huggingface.co/model/file")
        for allowed in ("https://cas-bridge.xethub.hf.co/xet-bridge-us/immutable?sig=one",
                        "https://us.aws.cdn.hf.co/xet-bridge-us/immutable?sig=one"):
            self.assertEqual(redirect.redirect_request(origin, None, 302, "Found", {}, allowed).full_url, allowed)
        for target in ("http://huggingface.co/file", "https://huggingface.co.evil.example/file",
                       "https://127.0.0.1/file", "https://foo@huggingface.co/file",
                       "https://huggingface.co:8080/file"):
            with self.subTest(target=target), self.assertRaises(SemanticModelError):
                redirect.redirect_request(origin, None, 302, "Found", {}, target)


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("numpy", "PIL")),
                     "Optional image model libraries are not installed")
class ModelPreprocessingTests(unittest.TestCase):
    def test_apng_preprocessing_uses_only_the_first_frame(self):
        import numpy as np
        from PIL import Image, ImageOps

        still = Image.new("RGB", (231, 224), "red")
        still_bytes = io.BytesIO()
        animated_bytes = io.BytesIO()
        still.save(still_bytes, format="PNG")
        still.save(animated_bytes, format="PNG", save_all=True,
                   append_images=[Image.new("RGB", still.size, "blue")])
        config = {"size": {"shortest_edge": 224}, "crop_size": {"width": 224, "height": 224},
                  "resample": 3, "rescale_factor": 1 / 255, "image_mean": [0, 0, 0], "image_std": [1, 1, 1]}
        animated = semantic_model._image_input(animated_bytes.getvalue(), config, np, Image, ImageOps)
        single = semantic_model._image_input(still_bytes.getvalue(), config, np, Image, ImageOps)
        np.testing.assert_array_equal(animated, single)
        self.assertEqual(animated.shape, (1, 3, 224, 224))
        self.assertEqual(animated.dtype, np.float32)

    def test_jpeg_native_reduction_respects_decoded_budget(self):
        import numpy as np
        from PIL import Image, ImageOps

        config = {"size": {"shortest_edge": 224}, "crop_size": {"width": 224, "height": 224},
                  "resample": 3, "rescale_factor": 1 / 255, "image_mean": [0, 0, 0], "image_std": [1, 1, 1]}
        with patch.object(semantic_model, "_MAX_PIXELS", 500_000):
            still = Image.new("RGB", (1600, 1200), "blue")
            buf = io.BytesIO()
            still.save(buf, format="JPEG")
            px = semantic_model._image_input(buf.getvalue(), config, np, Image, ImageOps)
            self.assertEqual(px.shape, (1, 3, 224, 224))
            self.assertGreater(px[0, 2].min(), 0.9)
            png = io.BytesIO()
            still.save(png, format="PNG")
            with self.assertRaises(SemanticModelError) as err:
                semantic_model._image_input(png.getvalue(), config, np, Image, ImageOps)
            self.assertEqual(err.exception.status, 413)

    def test_bad_image_and_over_limit_are_distinct_input_errors(self):
        import numpy as np
        from PIL import Image, ImageOps

        for data, status in ((b"broken", 400), (b"0" * (16 * 1024 * 1024 + 1), 413)):
            with self.subTest(status=status), self.assertRaises(SemanticModelError) as raised:
                semantic_model._image_input(data, {}, np, Image, ImageOps)
            self.assertEqual(raised.exception.status, status)


if __name__ == "__main__":
    unittest.main()
