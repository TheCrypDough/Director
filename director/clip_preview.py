"""Encode one temporary, browser-compatible MP4 from verified clip bytes."""

import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


MAX_PREVIEW_BYTES = 32 * 1024 * 1024
ENCODE_TIMEOUT = 90


@contextmanager
def encode(raw):
    binary = shutil.which("ffmpeg")
    if not binary:
        raise ValueError("Install FFmpeg and restart Director to make a compatible preview.")

    with TemporaryDirectory(prefix="director-clip-preview-") as directory:
        target = Path(directory) / "preview.mp4"
        # Feed a seekable stream so even an MP4 with its index at the end works.
        # MOV data references and all input protocols except cache and pipe are disabled.
        command = [
            os.path.abspath(binary), "-hide_banner", "-nostdin", "-loglevel", "quiet", "-xerror",
            "-abort_on", "empty_output+empty_output_stream", "-max_alloc", "134217728",
            "-protocol_whitelist", "cache,pipe", "-f", "mov", "-enable_drefs", "0",
            "-read_ahead_limit", "-1", "-max_pixels", "12000000", "-threads", "2",
            "-i", "cache:pipe:0", "-map", "0:V:0", "-map", "0:a:0?",
            "-map_metadata", "-1", "-map_chapters", "-1", "-filter_threads", "1",
            "-vf", "scale=w='min(1280,max(2,iw))':h='min(720,max(2,ih))'"
                   ":force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "22",
            "-maxrate", "4M", "-bufsize", "8M", "-threads:v", "2",
            "-fps_mode", "passthrough", "-enc_time_base:v", "demux",
            "-c:a", "aac", "-profile:a", "aac_low", "-ac", "2", "-ar", "48000", "-b:a", "128k",
            "-movflags", "+faststart", "-fs", str(MAX_PREVIEW_BYTES), str(target),
        ]
        # Keep FFmpeg's transient input cache inside the same cleanup scope.
        environment = dict(os.environ, TMP=directory, TEMP=directory, TMPDIR=directory)
        try:
            result = subprocess.run(
                command, input=raw, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=ENCODE_TIMEOUT, cwd=directory, env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise ValueError("Making a compatible preview took too long.") from None
        except OSError:
            raise ValueError("Director could not start the local FFmpeg renderer.") from None

        failure = "FFmpeg could not make a compatible preview of this MP4."
        if result.returncode or not target.is_file():
            raise ValueError(failure)
        size = target.stat().st_size
        # FFmpeg can exit successfully after reaching -fs. Reject that partial clip.
        if size >= MAX_PREVIEW_BYTES:
            raise ValueError("The compatible preview exceeds 32 MiB.")
        with target.open("rb") as stream:
            if stream.read(8)[4:] != b"ftyp":
                raise ValueError(failure)
            stream.seek(0)
            yield stream, size
