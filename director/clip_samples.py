"""Read representative frames from a verified local MP4 snapshot."""

import json
import math
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .clip_frame import MAX_PIXELS, MAX_TIME_MS, PNG_END, PNG_HEADER
from .semantic_model import SemanticModelError


_FRACTIONS = (0.10, 0.37, 0.63, 0.90)
_MAX_PNG_BYTES = 1024 * 1024
_INPUT = ("-max_alloc", "134217728", "-protocol_whitelist", "file", "-f", "mov",
          "-enable_drefs", "0", "-use_absolute_path", "0", "-max_pixels", str(MAX_PIXELS),
          "-threads", "2")
_FAILURE = "Director could not sample frames from this MP4."


def _run(binary, args, directory, timeout, *, output=subprocess.DEVNULL):
    try:
        result = subprocess.run(
            [os.path.abspath(binary), *args],
            cwd=directory, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        raise SemanticModelError("Director could not start the local FFmpeg tools.", 503) from None
    except subprocess.TimeoutExpired:
        raise ValueError("Sampling this clip took too long.") from None
    if result.returncode:
        raise ValueError(_FAILURE)
    return result.stdout


def _seconds(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) else None


def _video_window(probe, path):
    # Only these bounded numeric fields reach stdout. Do not request packet, frame, or tag dumps.
    raw = _run(probe, ["-v", "error", *_INPUT, "-select_streams", "V:0",
                       "-show_entries", "format=start_time,duration:stream=start_time,duration",
                       "-of", "json", "-i", str(path)], path.parent, 8, output=subprocess.PIPE)
    try:
        fields = json.loads(raw)
        video, = fields["streams"]
        container = fields["format"]
        origin = _seconds(container.get("start_time")) or 0.0
        video_start = _seconds(video.get("start_time"))
        start = max(0.0, video_start - origin) if video_start is not None else 0.0
        duration = _seconds(video.get("duration"))
        if not duration or duration < 0:
            duration = (_seconds(container.get("duration")) or 0.0) - start
        if not 0 < duration <= MAX_TIME_MS / 1000 - start:
            raise ValueError
    except (KeyError, AttributeError, TypeError, ValueError):
        raise ValueError("Director could not determine the clip's video duration.") from None
    return start, duration


def sample(path):
    """Return up to four ``(player seconds, PNG bytes)`` from one video decode."""
    binary, probe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not binary or not probe:
        raise SemanticModelError("Install FFmpeg and FFprobe to search local clips by content.", 503)

    path = Path(path).absolute()
    start, duration = _video_window(probe, path)
    # Select the first decoded frame at or after each target with no frame duplication.
    # Keep frame zero available for very short or low-frame-rate clips.
    moments = [start + duration * fraction for fraction in _FRACTIONS]
    crossings = [rf"gte(t\,{time:.9f})*lt(prev_t\,{time:.9f})" for time in moments]
    selection = "+".join([r"eq(n\,0)", *crossings])
    # Bound PNG dimensions and use square pixels without stretching wide or tall shots.
    filters = (f"select={selection},"
               "scale=w='if(gte(dar,1),512,max(2,round(512*dar)))':"
               "h='if(gte(dar,1),max(2,round(512/dar)),512)',setsar=1")
    try:
        with TemporaryDirectory(prefix="samples-", dir=path.parent) as directory:
            target = Path(directory)
            _run(binary, ["-hide_banner", "-nostdin", "-v", "error", "-xerror",
                          "-abort_on", "empty_output+empty_output_stream", *_INPUT, "-i", str(path),
                          "-map", "0:V:0", "-map_metadata", "-1", "-map_chapters", "-1",
                          "-filter_threads", "1", "-vf", filters, "-frames:v", str(len(_FRACTIONS) + 1),
                          "-fps_mode", "passthrough", "-enc_time_base:v", "1:1000",
                          "-c:v", "png", "-pix_fmt", "rgb24", "-compression_level", "2", "-threads:v", "1",
                          "-frame_pts", "1", "-f", "image2", str(target / "%d.png")], target, 30)
            frames = sorted((int(file.stem), file) for file in target.glob("*.png"))
            if not 1 <= len(frames) <= len(_FRACTIONS) + 1:
                raise ValueError(_FAILURE)
            samples = []
            for timestamp_ms, file in frames[-len(_FRACTIONS):]:
                if not 0 <= timestamp_ms < MAX_TIME_MS:
                    raise ValueError(_FAILURE)
                with file.open("rb") as source:
                    image = source.read(_MAX_PNG_BYTES + 1)
                if (len(image) > _MAX_PNG_BYTES or not image.startswith(PNG_HEADER)
                        or not image.endswith(PNG_END)):
                    raise ValueError(_FAILURE)
                # Move inside the indexed presentation frame past millisecond rounding.
                samples.append(((timestamp_ms + 1) / 1000, image))
            return samples
    except OSError:
        raise SemanticModelError("Director could not access local clip sampling storage.", 503) from None
