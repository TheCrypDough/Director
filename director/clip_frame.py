"""Decode a presentation frame from a verified local MP4 snapshot."""

import os
import shutil
import struct
import subprocess
import zlib
from fractions import Fraction

from .catalog import MAX_IMAGE


MAX_TIME_MS = 24 * 60 * 60 * 1000
MAX_FRAMES = 100_000
MAX_TIMELINE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 12_000_000
PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"
PNG_STAMP_BYTES = 44


def presentation_frame(timeline, time_ms):
    """Find the last presented frame at or before the requested playhead."""
    time_base = None
    frame_count = 0
    previous = None
    selected = None
    request_time = Fraction(time_ms, 1000)
    failure = "Director could not read the MP4 presentation timeline."
    try:
        with timeline.open("rb") as records:
            for record in records:
                if record.startswith(b"#tb 0: "):
                    time_base = Fraction(record.removeprefix(b"#tb 0: ").decode().strip())
                if record.startswith(b"#") or not record.strip():
                    continue
                stream, _, pts, duration, _ = record.split(b",", 4)
                if stream != b"0" or time_base is None or time_base <= 0:
                    raise ValueError(failure)
                pts, duration = int(pts), int(duration)
                if previous is not None and pts <= previous:
                    raise ValueError(failure)
                previous = pts
                if pts * time_base <= request_time:
                    selected = frame_count, pts * time_base
                frame_count += 1
                if frame_count > MAX_FRAMES:
                    raise ValueError(failure)
    except (OSError, ValueError, ZeroDivisionError):
        raise ValueError(failure) from None
    if previous is None:
        raise ValueError(failure)
    if selected is None or request_time >= (previous + duration) * time_base:
        raise ValueError("Choose a playhead position within the clip's video.")
    return selected


def extract(path, time_ms):
    """Return a native-size PNG and its frame's index and start time."""
    binary = shutil.which("ffmpeg")
    if not binary:
        raise ValueError("Install FFmpeg and restart Director to save clip frames.")

    command = [
        os.path.abspath(binary), "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror",
        "-abort_on", "empty_output+empty_output_stream", "-max_alloc", "134217728",
        "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0",
        "-max_pixels", str(MAX_PIXELS), "-threads", "2", "-i", str(path), "-map", "0:V:0",
        "-map_metadata", "-1", "-map_chapters", "-1", "-filter_threads", "1",
        "-fps_mode", "passthrough", "-enc_time_base:v", "demux", "-threads:v", "1",
    ]

    def render(options, target, limit):
        try:
            result = subprocess.run(
                [*command, *options, "-fs", str(limit), str(target)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=30, cwd=path.parent, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if not result.returncode and target.is_file():
                return target.stat().st_size
        except subprocess.TimeoutExpired:
            raise ValueError("Saving a clip frame took too long.") from None
        except OSError:
            raise ValueError("Director could not start the local FFmpeg renderer.") from None
        raise ValueError("FFmpeg could not read this MP4 and save a frame.")

    timeline = path.with_name("timeline.crc")
    size = render(["-c:v", "wrapped_avframe", "-frames:v", str(MAX_FRAMES + 1),
                   "-avoid_negative_ts", "disabled", "-f", "framecrc"], timeline, MAX_TIMELINE_BYTES)
    if size >= MAX_TIMELINE_BYTES:
        raise ValueError("The clip's video timeline is too large to read.")
    index, start = presentation_frame(timeline, time_ms)
    target = path.with_name("frame.png")
    size = render(["-vf", rf"select=eq(n\,{index})", "-frames:v", "1", "-noautoscale",
                   "-c:v", "png", "-pix_fmt", "rgb24", "-update", "1", "-f", "image2"], target, MAX_IMAGE)
    if size + PNG_STAMP_BYTES > MAX_IMAGE:
        raise ValueError("The native-resolution frame exceeds the library's 16 MiB image limit.")
    return target.read_bytes(), index, start


def stamp_image(image, identity):
    """Keep same-pixel frames from different clips separate without embedding credits."""
    if not image.startswith(PNG_HEADER) or not image.endswith(PNG_END) or len(image) < 45:
        raise ValueError("FFmpeg did not return a complete PNG frame.")
    width, height = struct.unpack_from("!II", image, len(PNG_HEADER))
    if not 0 < width * height <= MAX_PIXELS or len(identity) != 32:
        raise ValueError("FFmpeg returned an invalid PNG frame.")
    # A private ancillary PNG chunk carries only a hash of the local frame identity.
    chunk = b"diRC" + identity
    return b"".join((memoryview(image)[:-len(PNG_END)], struct.pack("!I", len(identity)),
                     chunk, struct.pack("!I", zlib.crc32(chunk)), PNG_END))
