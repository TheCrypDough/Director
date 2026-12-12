"""Suggest cutaways from a local MP4 without creating library entries."""

import base64
import shutil
import statistics

from . import pair_match


def _breaks(frames):
    # Look for a persistent step in image content relative to nearby motion.
    # Comparing both sides of the boundary also rejects one-frame flashes.
    samples = [frame[::7] for frame in frames]
    difference = pair_match._mean_absolute_difference
    jumps = [0] + [difference(a, b) for a, b in zip(samples, samples[1:])]
    candidates = []
    for i in range(2, len(samples) - 1):
        if jumps[i] < 10:
            continue
        neighbors = jumps[max(1, i - 5):i] + jumps[i + 1:i + 6]
        if jumps[i] < 3 * statistics.median(neighbors) + 5:
            continue
        if difference(samples[i-2], samples[i+1]) < jumps[i] * 0.55:
            continue
        candidates.append(i)
    cuts = []
    for i in sorted(candidates, key=jumps.__getitem__, reverse=True):
        if all(abs(previous - i) >= 3 for previous in cuts):
            cuts.append(i)
            if len(cuts) == 11:
                break
    return sorted(cuts)


def find_cuts(path):
    binary = shutil.which("ffmpeg")
    if not binary:
        raise ValueError("Install FFmpeg to scan local clips.")
    with open(path, "rb") as source:
        data = source.read(pair_match._MAX_MP4_BYTES + 1)
    pair_match._check_mp4(data)
    aspect, frames, timing = pair_match._decode(binary, data, clip=True, timed=True)
    cuts = _breaks(frames)
    if cuts:
        # Show each side of a possible edit, avoiding transitional frames at the cut.
        indices = [(start + end) // 2 for start, end in zip([0] + cuts, cuts + [len(frames)])]
    else:
        count = min(len(frames), 5)
        indices = [(2 * i + 1) * len(frames) // (2 * count) for i in range(count)]
    previews = []
    for index in indices:
        _, seek = pair_match._presentation_interval(timing, index, len(frames))
        previews.append({"time_ms": round(seek * 1000),
                         "yuv420": base64.b64encode(frames[index]).decode("ascii")})
    display_aspect = float(aspect * pair_match._WIDTH / pair_match._HEIGHT)
    return {"mode": "cuts" if cuts else "intervals", "previews": previews, "aspect": display_aspect,
            "width": pair_match._WIDTH, "height": pair_match._HEIGHT}
