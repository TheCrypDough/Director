"""Analyze local stills for visual similarity and representative colors."""
import base64
import heapq
import math
import re
import stat
import subprocess
import threading
from collections import OrderedDict

from .catalog import MAX_IMAGE, image_extension
from .shotdeck import jpeg_dimensions
from .studio import ffmpeg_path


class VisualSearchError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class DecodeTimeout(ValueError):
    pass


# Each RGB channel and channel difference contributes sixteen quantiles. Each cell of the 8x8
# composition grid contributes its luminance relative to the image mean.
COLOR_LENGTH = 96
SIGNATURE_LENGTH = COLOR_LENGTH + 64
VERSION = 1
PALETTE_CACHE_SIZE = 64


def _decode_still(binary, data, pixel_format, channels):
    if not 0 < len(data) <= MAX_IMAGE:
        raise ValueError("Choose a still image up to 16 MiB.")
    codec = {".jpg": "mjpeg", ".png": "png", ".webp": "webp"}[image_extension(data)]
    options = ["-max_pixels", "40000000"]
    if codec == "mjpeg" and pixel_format == "rgba":
        # Local palettes also cover high-resolution camera exports. FFmpeg
        # checks coded dimensions before applying its half-size JPEG decoder.
        try:
            width, height = jpeg_dimensions(data)
        except ValueError:
            pass  # Preserve the normal decoder's handling of other JPEG variants.
        else:
            if width * height > 40_000_000:
                options = ["-max_pixels", "100000000", "-lowres", "1"]
    command = [
        binary, "-hide_banner", "-v", "error", "-nostdin", "-protocol_whitelist", "pipe",
        "-max_alloc", "134217728", *options, "-threads", "1",
        "-f", "image2pipe", "-c:v", codec, "-i", "pipe:0",
        "-filter_threads", "1", "-vf", "scale=32:32:flags=area", "-frames:v", "1",
        "-threads", "1", "-pix_fmt", pixel_format, "-f", "rawvideo", "pipe:1",
    ]
    try:
        result = subprocess.run(command, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise DecodeTimeout("This still took too long to decode.") from None
    except OSError:
        raise VisualSearchError("Director could not start the local FFmpeg decoder.", 503) from None
    if result.returncode or len(result.stdout) != 32 * 32 * channels:
        raise ValueError("Director could not decode this still. Choose a PNG, JPEG, or WebP up to 40 megapixels.")
    return result.stdout


def descriptor(binary, data):
    pixels = _decode_still(binary, data, "rgb24", 3)
    color = bytearray()
    channels = [pixels[channel::3] for channel in range(3)]
    # Opponent channels distinguish e.g. red/blue from black/magenta, which
    # can have identical red, green, and blue marginal distributions.
    for channel in range(3):
        pair = zip(channels[channel], channels[(channel + 1) % 3])
        channels.append(bytes((a - b + 255) // 2 for a, b in pair))
    for channel in channels:
        values = sorted(channel)
        color.extend(values[i] for i in range(32, 1024, 64))
    cells = [0] * 64
    for i in range(1024):
        offset = 3 * i
        r, g, b = pixels[offset:offset + 3]
        cell = (i // 128) * 8 + (i % 32) // 4
        cells[cell] += 54 * r + 183 * g + 19 * b
    mean = sum(cells) / len(cells)
    # A signed difference in [-255,255] fits one byte at half resolution.
    color.extend(round((level - mean) / (16 * 256 * 2) + 127.5) for level in cells)
    return bytes(color)


def _representative_colors(pixels):
    # Group samples in small RGB bins, weighted by alpha. Merge neighboring
    # colors so a dominant hue with slight variations doesn't fill the palette.
    bins = {}
    for offset in range(0, len(pixels), 4):
        red, green, blue, alpha = pixels[offset:offset + 4]
        if alpha:
            key = (red >> 4, green >> 4, blue >> 4)
            totals = bins.setdefault(key, [0, 0, 0, 0])
            totals[0] += alpha
            totals[1] += red * alpha
            totals[2] += green * alpha
            totals[3] += blue * alpha

    samples = [(weight, tuple(round(channel / weight) for channel in channels))
               for weight, *channels in bins.values()]
    samples.sort(reverse=True)
    total_weight = sum(weight for weight, _ in samples)
    colors = []
    while samples and len(colors) < 5:
        best_weight, best_cluster = 0, set()
        # Compare neighborhoods around the most populated bins, then omit
        # clusters covering less than 2% of the visible samples.
        for _, (red, green, blue) in samples[:24]:
            cluster = {index for index, (_, (r, g, b)) in enumerate(samples)
                       if (red - r) ** 2 + (green - g) ** 2 + (blue - b) ** 2 <= 36 ** 2}
            weight = sum(samples[index][0] for index in cluster)
            if weight > best_weight:
                best_weight, best_cluster = weight, cluster
        if best_weight * 50 < total_weight:
            break
        totals = [0, 0, 0]
        for index in best_cluster:
            weight, color = samples[index]
            for channel in range(3):
                totals[channel] += weight * color[channel]
        red, green, blue = (round(total / best_weight) for total in totals)
        colors.append(f"#{red:02X}{green:02X}{blue:02X}")
        samples = [sample for index, sample in enumerate(samples) if index not in best_cluster]
    return colors


def similarity(left, right):
    def score(a, b, scale):
        distance = math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))
        return max(0, 100 * (1 - distance / scale))

    color = score(left[:COLOR_LENGTH], right[:COLOR_LENGTH], 255)
    composition = score(left[COLOR_LENGTH:], right[COLOR_LENGTH:], 127.5)
    return {"overall": round(.6 * color + .4 * composition, 2),
            "color": round(color, 2), "composition": round(composition, 2)}


class VisualSearch:
    def __init__(self, catalog):
        self.catalog = catalog
        self.lock = threading.Lock()
        self.palette_lock = threading.Lock()
        self.palette_cache = OrderedDict()
        with catalog._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS visual_signatures (
                id TEXT PRIMARY KEY, version INTEGER NOT NULL, size INTEGER NOT NULL,
                modified INTEGER NOT NULL, signature BLOB NOT NULL)""")

    def _still_file(self, sid, media):
        if media.startswith("seed:"):
            path = self.catalog.media_path(sid)
        elif re.fullmatch(r"shot-[0-9a-f]{20}\.(?:png|jpg|webp)", media):
            path = self.catalog.media_dir / media
        else:
            return None
        info = path.lstat() if path is not None else None
        if info is not None and stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_IMAGE:
            return path, info

    def _stored(self, binary, row, updates):
        sid, media, version, size, modified, cached = row
        try:
            still = self._still_file(sid, media)
            if still is None:
                return None
            path, info = still
            if (version, size, modified) == (VERSION, info.st_size, info.st_mtime_ns):
                if cached == b"" or len(cached) == SIGNATURE_LENGTH:
                    return cached or None
            with path.open("rb") as source:
                data = source.read(MAX_IMAGE + 1)
        except OSError:
            return None
        try:
            signature = descriptor(binary, data)
        except VisualSearchError:
            raise
        except DecodeTimeout:
            # Temporary load can exhaust the time limit. Retry on the next search.
            return None
        except ValueError:
            signature = b""
        updates.append((sid, VERSION, info.st_size, info.st_mtime_ns, signature))
        return signature or None

    def _save(self, updates):
        if updates:
            with self.catalog._db() as db:
                db.executemany("INSERT OR REPLACE INTO visual_signatures VALUES (?,?,?,?,?)", updates)

    def palette(self, params):
        shot_id = params.get("shot_id")
        if set(params) != {"shot_id"} or not isinstance(shot_id, str) or not re.fullmatch(r"shot-[0-9a-f]{20}", shot_id):
            raise ValueError("Choose a library shot.")
        with self.catalog._db() as db:
            row = db.execute("SELECT media FROM shots WHERE id=?", (shot_id,)).fetchone()
        if not row:
            raise VisualSearchError("Shot not found.", 404)
        if not self.palette_lock.acquire(blocking=False):
            raise VisualSearchError("A still palette is being calculated. Try again in a moment.", 409)
        try:
            try:
                still = self._still_file(shot_id, row[0])
                if still is None:
                    raise VisualSearchError("A local still is unavailable for this shot.", 404)
                path, info = still
                cache_key = (path, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                if cache_key in self.palette_cache:
                    self.palette_cache.move_to_end(cache_key)
                    return {"colors": self.palette_cache[cache_key], "origin": "local_still"}
                binary = ffmpeg_path()
                if not binary:
                    raise VisualSearchError("Still palettes need local FFmpeg.", 503)
                with path.open("rb") as source:
                    data = source.read(MAX_IMAGE + 1)
            except OSError:
                raise VisualSearchError("A local still is unavailable for this shot.", 404) from None
            colors = _representative_colors(_decode_still(binary, data, "rgba", 4))
            self.palette_cache[cache_key] = colors
            if len(self.palette_cache) > PALETTE_CACHE_SIZE:
                self.palette_cache.popitem(last=False)
            return {"colors": colors, "origin": "local_still"}
        finally:
            self.palette_lock.release()

    def search(self, params):
        shot_id = params.get("shot_id")
        upload = params.get("image_base64")
        if (shot_id is None) == (upload is None):
            raise ValueError("Choose one library shot or upload one reference image.")
        limit = params.get("limit", 30)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Choose a result limit from 1 to 100.")
        if shot_id is not None and (not isinstance(shot_id, str) or not re.fullmatch(r"shot-[0-9a-f]{20}", shot_id)):
            raise ValueError("Choose a library shot.")
        if not self.lock.acquire(blocking=False):
            raise VisualSearchError("Another visual search is running. Try again when it finishes.", 409)
        try:
            binary = ffmpeg_path()
            if not binary:
                raise VisualSearchError("Visual search needs local FFmpeg. Install FFmpeg and reopen Director.", 503)
            if shot_id:
                with self.catalog._db() as db:
                    row = db.execute("""SELECT s.id, s.media, v.version, v.size, v.modified, v.signature
                        FROM shots s LEFT JOIN visual_signatures v ON s.id=v.id WHERE s.id=?""", (shot_id,)).fetchone()
                if not row:
                    raise VisualSearchError("Shot not found.", 404)
                updates = []
                reference = self._stored(binary, row, updates)
                self._save(updates)
                if not reference:
                    raise ValueError("Director could not read this shot's still.")
            else:
                if not isinstance(upload, str) or len(upload) > (MAX_IMAGE + 2) // 3 * 4 + 100:
                    raise ValueError("Choose a still image up to 16 MiB.")
                if upload.startswith("data:"):
                    upload = upload.partition(",")[2]
                try:
                    data = base64.b64decode(upload, validate=True)
                except ValueError:
                    raise ValueError("The reference image contains invalid base64.") from None
                reference = descriptor(binary, data)
            return self._rank(binary, reference, shot_id, params.get("collection"), limit)
        finally:
            self.lock.release()

    def _rank(self, binary, reference, shot_id, collection, limit):
        where, args = self.catalog._collection_filter(collection)
        # Take a high-water mark and close each short read transaction before
        # decoding. Concurrent imports can finish while a large library is indexed.
        with self.catalog._db() as db:
            upper = db.execute("SELECT COALESCE(MAX(rowid),0) FROM shots").fetchone()[0]
        query = """SELECT library_order, s.id, s.media, v.version, v.size, v.modified, v.signature
            FROM active_catalog_shots s LEFT JOIN visual_signatures v ON s.id=v.id""" + where
        query += (" AND " if where else " WHERE ") + "library_order>? AND library_order<=? ORDER BY library_order LIMIT 128"
        total = skipped = 0

        def candidates():
            nonlocal total, skipped
            cursor = 0
            while cursor < upper:
                with self.catalog._db() as db:
                    rows = db.execute(query, (*args, cursor, upper)).fetchall()
                if not rows:
                    break
                cursor = rows[-1][0]
                updates = []
                for _, sid, *cache in rows:
                    if sid == shot_id:
                        continue
                    signature = self._stored(binary, (sid, *cache), updates)
                    if signature is None:
                        skipped += 1
                        continue
                    total += 1
                    scores = similarity(reference, signature)
                    yield (-scores["overall"], sid, scores)
                self._save(updates)

        shots = []
        for _, sid, scores in heapq.nsmallest(limit, candidates()):
            shot = self.catalog.get(sid)
            if shot and not shot.get("lifecycle_state"):
                shots.append(dict(shot, similarity=scores))
        return {"shots": shots, "total": total, "skipped": skipped}
