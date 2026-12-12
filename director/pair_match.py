"""Fail closed when a JPEG cannot be identified in a local MP4 export."""

import math
import re
import shutil
import subprocess
from fractions import Fraction


# Match the catalog and Desk upload limits. Decode only the first real video stream.
_MAX_JPEG_BYTES = 16 * 1024 * 1024
_MAX_MP4_BYTES = 32 * 1024 * 1024
_MAX_CLIP_FRAMES = 1200
_DECODE_TIMEOUT = 8
_WIDTH, _HEIGHT = 96, 54
_LUMA_BYTES = _WIDTH * _HEIGHT
_FRAME_BYTES = _LUMA_BYTES * 3 // 2  # Full-range planar YUV 4:2:0.
_FRAME_MARKER = b"FRAME\n"
_TIMELINE_ERROR = "The MP4 has an ambiguous presentation timeline."


def _check_mp4(data):
    if len(data) > _MAX_MP4_BYTES or data[4:8] != b"ftyp":
        raise ValueError("The motion export must be an MP4 up to 32 MiB.")

    # Seekable, complete exports declare each top-level box's size. In particular,
    # a truncated fast-start MP4 can still contain many decodable matching frames.
    seen = set()
    offset = 0
    for _ in range(1024):
        if offset + 8 > len(data):
            break
        box = data[offset + 4:offset + 8]
        size = int.from_bytes(data[offset:offset + 4], "big")
        header = 8
        if size == 1:
            header = 16
            size = int.from_bytes(data[offset + 8:offset + 16], "big")
        if size < header or offset + size > len(data) or box == b"moof":
            break
        seen.add(box)
        offset += size
    if offset != len(data) or not {b"moov", b"mdat"} <= seen:
        raise ValueError("The motion export must be a complete, non-fragmented MP4.")


def _decode(binary, data, *, clip, timed=False):
    label = "MP4" if clip else "JPEG"
    # The cache wrapper makes pipe input seekable even if the MP4 index is last.
    # Restrict protocols and disable external MOV references. Neither input can
    # open an arbitrary file or fetch a remote resource.
    source = (["-f", "mov", "-enable_drefs", "0", "-read_ahead_limit", "-1", "-i", "cache:pipe:0"]
              if clip else ["-f", "mjpeg", "-i", "pipe:0"])
    # YUV4MPEG accepts one video stream. Include any second track (even cover
    # art) to fail closed when verification and playback could differ.
    streams = ["-map", "0:V:0", "-map", "0:v:1?"] if clip else ["-map", "0:V:0"]
    limit = _MAX_CLIP_FRAMES + 1 if clip else 1
    timestamp_flags = ["-copyts"] if timed else []
    if timed:
        # Tee sends the same bounded, decoded packets to both muxers. Retain
        # the source time base and MP4 edit-list offsets. FFmpeg's quiet mode
        # leaves pipe:2 exclusively for framecrc rather than diagnostic logs.
        destination = ["-c:v", "rawvideo", "-enc_time_base", "-1", "-avoid_negative_ts", "disabled",
                       "-f", "tee", "[f=yuv4mpegpipe]pipe:1|[f=framecrc]pipe:2"]
    else:
        destination = ["-f", "yuv4mpegpipe", "pipe:1"]
    command = [
        binary, "-hide_banner", "-nostdin", "-loglevel", "quiet" if timed else "error", "-xerror",
        *timestamp_flags,
        "-protocol_whitelist", "cache,pipe" if clip else "pipe",
        "-max_alloc", "134217728", "-max_pixels", "12000000", "-threads", "1", "-err_detect", "explode",
        *source, *streams, "-filter_threads", "1", "-vf",
        rf"setsar=sar=if(gt(sar\,0)\,sar\,1):max=10000,scale={_WIDTH}:{_HEIGHT}:flags=area:out_range=full",
        "-frames:v", str(limit), "-fps_mode", "passthrough", "-threads", "1", "-pix_fmt", "yuv420p",
        *destination,
    ]
    try:
        result = subprocess.run(command, input=data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE if timed else subprocess.DEVNULL,
                                timeout=_DECODE_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise ValueError(f"Checking the {label} took too long.") from None
    except OSError:
        raise ValueError("Director could not start the local FFmpeg decoder.") from None

    failure = f"FFmpeg could not decode the complete {label} export."
    if result.returncode:
        raise ValueError(failure)
    output = result.stdout
    header_end = output.find(b"\n", 0, 256)
    header = output[:header_end] if header_end >= 0 else b""
    # Scaling changes the pixel aspect ratio to preserve the source display
    # aspect ratio, so these ratios remain comparable on the common tiny grid.
    ratio = re.search(rb" A([1-9][0-9]{0,9}):([1-9][0-9]{0,9}) ", header)
    if not header.startswith(f"YUV4MPEG2 W{_WIDTH} H{_HEIGHT} ".encode()) or not ratio:
        raise ValueError(failure)
    aspect = Fraction(int(ratio[1]), int(ratio[2]))
    frame_record = len(_FRAME_MARKER) + _FRAME_BYTES
    count, remainder = divmod(len(output) - header_end - 1, frame_record)
    if not count or remainder or (not clip and count != 1):
        raise ValueError(failure)
    if clip and count > _MAX_CLIP_FRAMES:
        raise ValueError(f"The motion export exceeds {_MAX_CLIP_FRAMES:,} decoded frames.")

    pixels = memoryview(output)
    frames = []
    for offset in range(header_end + 1, len(output), frame_record):
        if not output.startswith(_FRAME_MARKER, offset):
            raise ValueError(failure)
        frames.append(pixels[offset + len(_FRAME_MARKER):offset + frame_record])
    return aspect, frames, result.stderr if timed else None


def _presentation_interval(output, index, frame_count):
    bases = re.findall(rb"(?m)^#tb 0: ([1-9][0-9]{0,9})/([1-9][0-9]{0,9})\r?$", output)
    records = [line for line in output.splitlines() if line and not line.startswith(b"#")]
    if len(bases) != 1 or len(records) != frame_count:
        raise ValueError(_TIMELINE_ERROR)
    time_base = Fraction(*map(int, bases[0]))
    frames = []
    for record in records:
        packet = re.fullmatch(
            rb"0,\s*(-?[0-9]{1,19}),\s*(-?[0-9]{1,19}),\s*([0-9]{1,19}),\s*[0-9]+,\s*0x[0-9a-fA-F]{8}(?:,.*)?",
            record,
        )
        if packet is None:
            raise ValueError(_TIMELINE_ERROR)
        dts, pts, duration = map(int, packet.groups())
        if dts != pts or pts < 0 or (frames and pts <= frames[-1][0]):
            raise ValueError(_TIMELINE_ERROR)
        frames.append((pts, duration))

    start, duration = frames[index]
    end = start + duration
    if index + 1 < len(frames):
        end = min(end, frames[index + 1][0])
    start_time = start * time_base
    # Keep the seek close to the frame start. Some FFmpeg versions supply an
    # estimated packet duration at the end of a variable-rate clip.
    delta = min((end - start) * time_base / 2, Fraction(1, 1000))
    starts_at = float(start_time)
    seconds = float(start_time + delta)
    if not starts_at < seconds < float(end * time_base):
        raise ValueError(_TIMELINE_ERROR)
    return starts_at, seconds


def _mean_absolute_difference(first, second):
    return sum(abs(a - b) for a, b in zip(first, second)) / len(first)


def _mean_and_contrast(luma):
    mean = sum(luma) / len(luma)
    contrast = math.sqrt(sum((value - mean) ** 2 for value in luma) / len(luma))
    return mean, contrast


def _interior_detail(luma):
    # Require detail in both directions so bars alone cannot make a flat still distinctive.
    horizontal = vertical = 0
    for y in range(6, _HEIGHT - 6):
        for x in range(5, _WIDTH - 5):
            i = y * _WIDTH + x
            horizontal += abs(luma[i] - luma[i + 2])
            vertical += abs(luma[i] - luma[i + 2 * _WIDTH])
    return min(horizontal, vertical) / ((_WIDTH - 10) * (_HEIGHT - 12))


def _match_error(still, frame, still_mean, still_contrast):
    still_luma, frame_luma = still[:_LUMA_BYTES], frame[:_LUMA_BYTES]
    # Pearson alone accepts brightness shifts and cannot distinguish recolors.
    luma_error = _mean_absolute_difference(still_luma, frame_luma)
    if luma_error > 10:
        return None
    chroma_error = _mean_absolute_difference(still[_LUMA_BYTES:], frame[_LUMA_BYTES:])
    if chroma_error > 10:
        return None
    frame_mean, frame_contrast = _mean_and_contrast(frame_luma)
    if frame_contrast < 8:
        return None
    covariance = sum((a - still_mean) * (b - frame_mean) for a, b in zip(still_luma, frame_luma)) / _LUMA_BYTES
    if covariance < 0.96 * still_contrast * frame_contrast:
        return None
    # In the common YUV grid, two thirds of the samples are luma. Favor the
    # smallest overall pixel difference among frames passing all three tests.
    return 2 * luma_error + chroma_error


def _verify(jpeg, mp4, *, locate):
    if len(jpeg) > _MAX_JPEG_BYTES or not jpeg.startswith(b"\xff\xd8\xff") or not jpeg.endswith(b"\xff\xd9"):
        raise ValueError("The still export must be a complete JPEG up to 16 MiB.")
    _check_mp4(mp4)
    binary = shutil.which("ffmpeg")
    if not binary:
        raise ValueError("Install FFmpeg to verify that the JPEG matches the motion export.")

    still_aspect, (still,), _ = _decode(binary, jpeg, clip=False)
    still_luma = still[:_LUMA_BYTES]
    still_mean, still_contrast = _mean_and_contrast(still_luma)
    if still_contrast < 8 or _interior_detail(still_luma) < 1.5:
        raise ValueError("The JPEG has too little visual detail to verify a motion match.")

    clip_aspect, frames, timing = _decode(binary, mp4, clip=True, timed=locate)
    if abs(still_aspect - clip_aspect) > max(still_aspect, clip_aspect) * Fraction(3, 100):
        raise ValueError("The JPEG and MP4 display aspect ratios differ.")
    if len(frames) < 3:
        raise ValueError("The MP4 has too few decoded frames to verify a motion match.")
    candidates = ((error, i) for i, frame in enumerate(frames)
                  if (error := _match_error(still, frame, still_mean, still_contrast)) is not None)
    match = min(candidates, default=None) if locate else next(candidates, None)
    if match is None:
        raise ValueError("The MP4 does not contain a frame that matches the JPEG.")
    if not any(_mean_absolute_difference(frames[0], frame) >= 1 for frame in frames[1:]):
        raise ValueError("The MP4 shows too little motion to verify the export pair.")
    if locate:
        _, index = match
        starts_at, seconds = _presentation_interval(timing, index, len(frames))
        return {"frame_index": index, "seconds": seconds, "starts_at": starts_at, "frame_count": len(frames)}


def verify_motion_pair(jpeg: bytes, mp4: bytes) -> None:
    """Require a distinctive JPEG to match a decoded frame in a complete MP4."""
    _verify(jpeg, mp4, locate=False)


def locate_motion_frame(jpeg: bytes, mp4: bytes) -> dict:
    """Return the closest verified frame in presentation order and local seek times."""
    return _verify(jpeg, mp4, locate=True)
