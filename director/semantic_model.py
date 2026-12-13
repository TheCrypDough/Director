"""Explicitly install and run the pinned CPU CLIP model inside one workspace."""

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .catalog import MAX_IMAGE


_REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"
_MODEL_ORIGIN = f"https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/{_REVISION}"
MODEL_FINGERPRINT = f"clip-vit-base-patch32-{_REVISION}-vision-uint8-text-int8-v1"
VECTOR_LENGTH = 512
MAX_TEXT_LENGTH = 512
_MAX_PIXELS = 40_000_000
_MAX_EDGE = 18_000
_CHUNK_SIZE = 1024 * 1024
_DOWNLOAD_TIMEOUT = 20
_INSTALL_DEADLINE = 15 * 60
_TEXT_MODEL = "onnx/text_model_int8.onnx"
_VISION_MODEL = "onnx/vision_model_uint8.onnx"
_ASSETS = (
    ("preprocessor_config.json", 520, "6f638fb9401a6d6296feff533ee7efe657b787c49f954f82f5906b36ef2a1b1f"),
    ("tokenizer.json", 2224119, "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd"),
    (_TEXT_MODEL, 64070791, "18845f2ccc35223bb7fec403383a131154b11ac0918df25cf51986df5efd3a21"),
    (_VISION_MODEL, 88648915, "b95448754a6ae56964ec80c570c80bb9863787ee85f51b664abed8c0e5f22a7a"),
)
_DOWNLOAD_HOSTS = frozenset({"huggingface.co", "cas-bridge.xethub.hf.co", "us.aws.cdn.hf.co", "cdn-lfs.hf.co",
                             "cdn-lfs-us-1.hf.co", "cdn-lfs-eu-1.hf.co", "cdn-lfs.huggingface.co"})
_UNAVAILABLE = "Local image search requires the optional CPU model runtime."
_INVALID_PACKAGE = "Director could not verify the local image search model. Install it again to repair it."


class SemanticModelError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class _ModelRedirect(HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme != "https" or target.netloc.lower() not in _DOWNLOAD_HOSTS
                or target.fragment or not target.path.startswith("/")):
            raise SemanticModelError("The model download redirected to an unapproved location.", 503)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_download(asset):
    # A fresh opener carries neither user cookies nor ambient proxy credentials.
    opener = build_opener(ProxyHandler({}), _ModelRedirect())
    request = Request(f"{_MODEL_ORIGIN}/{asset}", headers={"Accept-Encoding": "identity", "User-Agent": "Director"})
    return opener.open(request, timeout=_DOWNLOAD_TIMEOUT)


def _model_bytes():
    return sum(length for _name, length, _digest in _ASSETS)


def _reparse_point(info):
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _checked_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _reparse_point(info) or path.resolve(strict=True) != path:
        raise SemanticModelError("The workspace model directory must be a regular local directory.", 503)


def _file_stat(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or _reparse_point(info):
        raise SemanticModelError("The workspace model package must be a regular local file.", 503)
    return info


def _file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _file_key(info):
    return (*_file_identity(info), info.st_ctime_ns)


@contextmanager
def _open_package(path, info):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        opened = os.fstat(source.fileno())
        # On Windows, lstat and fstat may report different ctime values for the same file.
        if (_file_identity(opened) != _file_identity(info)
                or _file_key(_file_stat(path)) != _file_key(info)):
            raise SemanticModelError(_INVALID_PACKAGE, 503)
        _checked_directory(path.parent)
        yield source
        if _file_key(os.fstat(source.fileno())) != _file_key(opened):
            raise SemanticModelError(_INVALID_PACKAGE, 503)


def _read_package(source, load=False):
    """Read the fixed-length assets in manifest order, without extraction or filenames on disk."""
    parts = {}
    for name, length, expected in _ASSETS:
        digest = sha256()
        chunks = []
        remaining = length
        while remaining:
            chunk = source.read(min(remaining, _CHUNK_SIZE))
            if not chunk:
                raise SemanticModelError(_INVALID_PACKAGE, 503)
            remaining -= len(chunk)
            digest.update(chunk)
            if load:
                chunks.append(chunk)
        if digest.hexdigest() != expected:
            raise SemanticModelError(_INVALID_PACKAGE, 503)
        if load:
            parts[name] = b"".join(chunks)
    if source.read(1):
        raise SemanticModelError(_INVALID_PACKAGE, 503)
    return parts


def _image_input(data, config, np, Image, ImageOps):
    if not isinstance(data, bytes) or not data:
        raise SemanticModelError("Choose a PNG, JPEG, or WebP still.")
    if len(data) > MAX_IMAGE:
        raise SemanticModelError("Choose a still image up to 16 MiB.", 413)
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as source:
            width, height = source.size
            # Ask libjpeg for reduced resolution before loading a high-resolution still.
            # Keep the same decoded pixel budget and reject formats without native reduction.
            if (source.format == "JPEG" and max(width, height) <= _MAX_EDGE
                    and _MAX_PIXELS < width * height <= 85_000_000):
                source.draft("RGB", (min(width, 512), min(height, 512)))
                width, height = source.size
            if max(width, height) > _MAX_EDGE or width * height > _MAX_PIXELS:
                raise SemanticModelError("Choose a still image up to 40 megapixels.", 413)
            image = ImageOps.exif_transpose(source).convert("RGB")
            edge = config["size"]["shortest_edge"]
            width, height = image.size
            if width < height:
                dimensions = (edge, edge * height // width)
            else:
                dimensions = (edge * width // height, edge)
            if dimensions[0] * dimensions[1] > _MAX_PIXELS:
                raise SemanticModelError("The still image is too narrow to resize safely.", 413)
            scaled = image.resize(dimensions, Image.Resampling(config["resample"]))
            crop = config["crop_size"]
            left = (scaled.width - crop["width"]) // 2
            top = (scaled.height - crop["height"]) // 2
            image = scaled.crop((left, top, left + crop["width"], top + crop["height"]))
            rgb = np.asarray(image, dtype=np.float32) * config["rescale_factor"]
    except SemanticModelError:
        raise
    except Image.DecompressionBombError:
        raise SemanticModelError("Choose a still image up to 40 megapixels.", 413) from None
    except (OSError, SyntaxError, ValueError):
        raise SemanticModelError("Director could not decode this PNG, JPEG, or WebP still.") from None
    rgb -= np.asarray(config["image_mean"], dtype=np.float32)
    rgb /= np.asarray(config["image_std"], dtype=np.float32)
    return np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])


class _ModelEngine:
    def __init__(self, runtime, parts):
        self.np, ort, self.Image, self.ImageOps, Tokenizer = runtime
        self.config = json.loads(parts.pop("preprocessor_config.json"))
        self.tokenizer = Tokenizer.from_str(parts.pop("tokenizer.json").decode("utf-8"))
        self.tokenizer.enable_truncation(max_length=77)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        options.inter_op_num_threads = 1
        self.text = ort.InferenceSession(parts.pop(_TEXT_MODEL), sess_options=options,
                                         providers=["CPUExecutionProvider"])
        self.vision = ort.InferenceSession(parts.pop(_VISION_MODEL), sess_options=options,
                                           providers=["CPUExecutionProvider"])

    def _vector(self, session, inputs):
        np = self.np
        try:
            output = session.run(None, inputs)[0]
            values = np.asarray(output, dtype="<f4")
            if values.shape != (1, VECTOR_LENGTH) or not np.isfinite(values).all():
                raise ValueError
            vector = values[0]
            magnitude = np.linalg.norm(vector)
            if not np.isfinite(magnitude) or magnitude <= 0:
                raise ValueError
            return np.ascontiguousarray(vector / magnitude, dtype="<f4")
        except Exception:
            raise SemanticModelError("The local image search model could not produce an embedding.", 503) from None

    def encode_text(self, query):
        try:
            encoded = self.np.array([self.tokenizer.encode(query).ids], dtype=self.np.int64)
        except Exception:
            raise SemanticModelError("The local image search model could not encode the description.", 503) from None
        return self._vector(self.text, {"input_ids": encoded})

    def encode_image(self, data):
        pixels = _image_input(data, self.config, self.np, self.Image, self.ImageOps)
        return self._vector(self.vision, {"pixel_values": pixels})

    def preflight(self):
        self.encode_text("still")
        self._vector(self.vision, {"pixel_values": self.np.zeros((1, 3, 224, 224), dtype=self.np.float32)})


class SemanticModel:
    def __init__(self, data_dir):
        workspace = Path(data_dir).absolute()
        # Canonicalize ancestor aliases while still checking the workspace entry itself.
        self._workspace = workspace.parent.resolve() / workspace.name
        self._directory = self._workspace / "semantic-model"
        self._package = self._directory / f"{MODEL_FINGERPRINT}.bin"
        self._state_lock = threading.Lock()
        self._access_lock = threading.Lock()
        self._progress = None
        self._install_error = None
        self._runtime_modules = None
        self._verified_key = None
        self._engine = None
        self._engine_key = None

    def _runtime(self):
        if self._runtime_modules is None:
            import numpy
            import onnxruntime
            from PIL import Image, ImageOps
            from tokenizers import Tokenizer

            if "CPUExecutionProvider" not in onnxruntime.get_available_providers():
                raise RuntimeError(_UNAVAILABLE)
            self._runtime_modules = (numpy, onnxruntime, Image, ImageOps, Tokenizer)
        return self._runtime_modules

    @staticmethod
    def _status(state, message):
        return {"model_state": state, "model_bytes": _model_bytes(), "message": message}

    def _installing(self):
        downloaded = self._progress
        return self._status("installing", f"Installing the local image search model ({downloaded:,} of {_model_bytes():,} bytes).")

    def _check_package(self):
        _checked_directory(self._workspace)
        _checked_directory(self._directory)
        return _file_stat(self._package)

    def _verify_installed(self):
        info = self._check_package()
        if info.st_size != _model_bytes():
            raise SemanticModelError(_INVALID_PACKAGE, 503)
        key = _file_key(info)
        if self._verified_key != key:
            with _open_package(self._package, info) as source:
                _read_package(source)
            self._verified_key = key
        return info

    def _installed_status(self):
        try:
            self._runtime()
        except Exception:
            return self._status("unavailable", _UNAVAILABLE)
        try:
            self._verify_installed()
        except FileNotFoundError:
            if self._install_error:
                return self._status("error", self._install_error)
            return self._status("missing", "Install the local image search model to search by description.")
        except (OSError, SemanticModelError) as error:
            message = str(error) if isinstance(error, SemanticModelError) else _INVALID_PACKAGE
            return self._status("error", message)
        return self._status("ready", "The local image search model is ready.")

    def status(self):
        with self._state_lock:
            if self._progress is not None:
                return self._installing()
        with self._access_lock:
            return self._installed_status()

    def _download(self, target):
        deadline = monotonic() + _INSTALL_DEADLINE
        for name, length, expected in _ASSETS:
            digest = sha256()
            remaining = length
            with _open_download(name) as response:
                while remaining:
                    if monotonic() >= deadline:
                        raise SemanticModelError("The model download took too long. Try again.", 503)
                    # A short read keeps the deadline effective when a response trickles bytes.
                    chunk = response.read1(min(remaining, _CHUNK_SIZE))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    digest.update(chunk)
                    target.write(chunk)
                    with self._state_lock:
                        self._progress += len(chunk)
                if remaining or response.read(1) or digest.hexdigest() != expected:
                    raise SemanticModelError("A model download did not match the pinned file. Try again.", 503)

    def _preflight(self, source):
        engine = _ModelEngine(self._runtime(), _read_package(source, load=True))
        engine.preflight()
        return engine

    def _publish_download(self):
        _checked_directory(self._workspace)
        self._directory.mkdir(exist_ok=True)
        _checked_directory(self._directory)
        try:
            _file_stat(self._package)
        except FileNotFoundError:
            pass
        staged = None
        try:
            with tempfile.NamedTemporaryFile(mode="w+b", prefix=".download-", dir=self._directory, delete=False) as target:
                staged = Path(target.name)
                self._download(target)
                target.flush()
                os.fsync(target.fileno())
                target.seek(0)
                engine = self._preflight(target)
            _checked_directory(self._directory)
            try:
                _file_stat(self._package)
            except FileNotFoundError:
                pass
            # Publish the complete verified package in a single same-volume rename.
            os.replace(staged, self._package)
            return engine
        finally:
            if staged is not None:
                _checked_directory(self._directory)
                staged.unlink(missing_ok=True)

    def install(self):
        with self._state_lock:
            if self._progress is not None:
                return self._installing()
            self._progress = 0
        try:
            with self._access_lock:
                current = self._installed_status()
                if current["model_state"] in {"ready", "unavailable"}:
                    return current
                self._engine = self._publish_download()
                self._engine_key = self._verified_key = _file_key(self._check_package())
                self._install_error = None
                return self._status("ready", "The local image search model is ready.")
        except Exception as error:
            self._install_error = (str(error) if isinstance(error, SemanticModelError)
                                   else "Director could not install the local image search model. Try again.")
            return self._status("error", self._install_error)
        finally:
            with self._state_lock:
                self._progress = None

    def _get_engine(self):
        status = self.status()
        if status["model_state"] != "ready":
            raise SemanticModelError(status["message"], 503)
        with self._access_lock:
            try:
                info = self._check_package()
                key = _file_key(info)
                if self._engine is None or self._engine_key != key:
                    if info.st_size != _model_bytes():
                        raise SemanticModelError(_INVALID_PACKAGE, 503)
                    with _open_package(self._package, info) as source:
                        self._engine = self._preflight(source)
                    self._engine_key = self._verified_key = key
                return self._engine
            except SemanticModelError:
                raise
            except Exception:
                raise SemanticModelError("Director could not start the local image search model.", 503) from None

    def encode_image(self, data):
        return self._get_engine().encode_image(data)

    def encode_text(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_TEXT_LENGTH:
            raise SemanticModelError(f"Enter a description up to {MAX_TEXT_LENGTH} characters.")
        try:
            query.encode("utf-8")
        except UnicodeError:
            raise SemanticModelError("The description contains invalid text.") from None
        return self._get_engine().encode_text(query.strip())
