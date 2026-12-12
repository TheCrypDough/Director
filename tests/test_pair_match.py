import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from director.pair_match import _presentation_interval, locate_motion_frame, verify_motion_pair


FFMPEG = shutil.which("ffmpeg")
if os.environ.get("DIRECTOR_REQUIRE_FFMPEG") == "1" and not FFMPEG:
    raise RuntimeError("FFmpeg is required for the motion pair tests.")


def box(kind, payload=b""):
    return (len(payload) + 8).to_bytes(4, "big") + kind + payload


class PairMatchErrorsTests(unittest.TestCase):
    # These headers reach the specific setup failure without a media dependency.
    jpeg = b"\xff\xd8\xfffixture\xff\xd9"
    mp4 = box(b"ftyp") + box(b"moov") + box(b"mdat", b"fixture")

    def test_requires_local_decoder(self):
        with patch("director.pair_match.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "Install FFmpeg"):
                verify_motion_pair(self.jpeg, self.mp4)

    def test_timeout_and_launch_failure_are_reported_as_input_errors(self):
        with patch("director.pair_match.shutil.which", return_value="ffmpeg"):
            for error, message in [(subprocess.TimeoutExpired("ffmpeg", 8), "JPEG took too long"),
                                   (OSError("private filesystem detail"), "local FFmpeg decoder")]:
                with self.subTest(error=type(error)), patch("director.pair_match.subprocess.run", side_effect=error):
                    with self.assertRaisesRegex(ValueError, message):
                        verify_motion_pair(self.jpeg, self.mp4)

    def test_refuses_invalid_or_unbounded_container_before_launch(self):
        with patch("director.pair_match.shutil.which") as find:
            for clip in (b"missing", self.mp4[:-1], self.mp4 + box(b"moof"),
                         self.mp4 + b"\0\0\0\0mdat", self.mp4 + b"\0\0\0\1mdat\0"):
                with self.subTest(clip=clip), self.assertRaisesRegex(ValueError, "MP4"):
                    verify_motion_pair(self.jpeg, clip)
            with self.assertRaisesRegex(ValueError, "complete JPEG"):
                verify_motion_pair(self.jpeg[:-2], self.mp4)
            find.assert_not_called()

    def test_refuses_ambiguous_presentation_timestamps(self):
        def packet(pts, duration=2):
            return f"0, {pts}, {pts}, {duration}, 7776, 0x00000000\n".encode()

        base = b"#tb 0: 1/1000\n"
        for timing in (base + packet(-1) + packet(2), base + packet(2) + packet(2),
                       base + packet(2) + packet(1), base + packet(0),
                       base + packet(0) + packet(2, duration=0), packet(0) + packet(2)):
            with self.subTest(timing=timing), self.assertRaisesRegex(ValueError, "ambiguous presentation timeline"):
                _presentation_interval(timing, 1, 2)


def pattern(*, shift=0, bright=0, recolor=False):
    pixels = bytearray()
    for y in range(54):
        for x in range(96):
            luma = 55 + (((x + shift) // 9 * 19 + y // 8 * 33) % 127) + bright
            rgb = (luma - 40, luma + 12, luma + 44) if recolor else (luma, luma, luma)
            pixels.extend(rgb)
    return pixels


@unittest.skipUnless(FFMPEG, "Local FFmpeg is required for decoded motion pair tests")
class PairMatchDecodeTests(unittest.TestCase):
    @staticmethod
    def render(args, frames):
        return subprocess.run(
            [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-video_size", "96x54", "-framerate", "12", "-i", "pipe:0", "-threads", "1", *args],
            input=b"".join(frames), check=True, capture_output=True, timeout=15,
        ).stdout

    @classmethod
    def jpeg(cls, image):
        return cls.render(["-frames:v", "1", "-c:v", "mjpeg", "-q:v", "2", "-f", "image2pipe", "pipe:1"], [image])

    @classmethod
    def mp4(cls, frames, *, video_filter=None, faststart=False, b_frames=2, edit_list=True, offset=0):
        with TemporaryDirectory(prefix="director-pair-fixture-") as temporary:
            movie = Path(temporary) / "fixture.mp4"
            filters = ["-vf", video_filter] if video_filter else []
            flags = ["-movflags", "+faststart"] if faststart else []
            cls.render([*filters, "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p",
                        "-bf", str(b_frames), "-x264-params", "b-adapt=0:scenecut=0",
                        "-fps_mode", "passthrough", "-enc_time_base", "1:12", "-movie_timescale", "12000",
                        "-use_editlist", str(int(edit_list)), "-output_ts_offset", str(offset), *flags, str(movie)], frames)
            return movie.read_bytes()

    @classmethod
    def setUpClass(cls):
        cls.still = cls.jpeg(pattern())
        cls.motion = [pattern(shift=37), pattern(shift=26), pattern(shift=31), pattern()]
        cls.clip = cls.mp4(cls.motion)

    def test_matches_a_late_frame_in_a_clip_with_its_index_at_the_end(self):
        self.assertLess(self.clip.index(b"mdat"), self.clip.index(b"moov"))
        self.assertIsNone(verify_motion_pair(self.still, self.clip))
        self.assert_locator(self.clip, 3, 4, 3 / 12, 4 / 12)

    def assert_locator(self, clip, index, count, start, end):
        found = locate_motion_frame(self.still, clip)
        self.assertEqual(found["frame_index"], index)
        self.assertEqual(found["frame_count"], count)
        self.assertAlmostEqual(found["starts_at"], start, places=6)
        self.assertLess(start, found["seconds"])
        self.assertLess(found["seconds"], end)

    def test_keeps_presentation_times_for_variable_frame_spacing(self):
        frames = [*self.motion, pattern(shift=22)]
        # Presented at ticks 0, 1, 3, 6 and 9. FFmpeg 7.1 can write a VFR
        # edit list ending at the last packet's start, so omit that list here.
        clip = self.mp4(frames, video_filter="setpts='if(lt(N,2),N,3*N-3)'", b_frames=0, edit_list=False)
        self.assert_locator(clip, 3, 5, 6 / 12, 9 / 12)

    def test_keeps_a_positive_presentation_offset(self):
        clip = self.mp4(self.motion, offset=0.5)
        self.assert_locator(clip, 3, 4, 0.5 + 3 / 12, 0.5 + 4 / 12)

    def test_selects_best_match_even_when_an_earlier_candidate_passes(self):
        near_match = pattern(bright=6)
        earlier = self.mp4([near_match, *self.motion[:2]])
        self.assert_locator(earlier, 0, 3, 0, 1 / 12)
        sequence = self.mp4([near_match, *self.motion])
        self.assert_locator(sequence, 4, 5, 4 / 12, 5 / 12)

    def test_different_contents_fail_even_with_identical_dimensions(self):
        for label, image in [("different scene", pattern(shift=16)),
                             ("brightness shift", pattern(bright=24)),
                             ("nearly isoluminant recolor", pattern(recolor=True))]:
            still = self.jpeg(image)
            for match in (verify_motion_pair, locate_motion_frame):
                with self.subTest(label=label, match=match.__name__), self.assertRaisesRegex(ValueError, "does not contain a frame"):
                    match(still, self.clip)

    def test_refuses_another_video_track_or_attached_cover(self):
        with TemporaryDirectory(prefix="director-multi-video-") as directory:
            clip = Path(directory) / "motion.mp4"
            cover = Path(directory) / "cover.jpg"
            clip.write_bytes(self.clip)
            cover.write_bytes(self.still)
            for extra in (clip, cover):
                target = Path(directory) / (extra.stem + "-multi.mp4")
                flags = ["-disposition:v:1", "attached_pic"] if extra == cover else []
                subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-i", str(clip), "-i", str(extra),
                                "-map", "0:v", "-map", "1:v", "-c", "copy", *flags, str(target)],
                               check=True, capture_output=True, timeout=15)
                for match in (verify_motion_pair, locate_motion_frame):
                    with self.subTest(extra=extra.name, match=match.__name__), self.assertRaisesRegex(ValueError, "MP4"):
                        match(self.still, target.read_bytes())

    def test_refuses_different_display_aspect_ratios(self):
        clip = self.mp4(self.motion, video_filter="setsar=4/3")
        with self.assertRaisesRegex(ValueError, "display aspect ratios differ"):
            verify_motion_pair(self.still, clip)

    def test_refuses_flat_still_and_meaningless_clip_motion(self):
        flat = bytes([96]) * 96 * 54 * 3
        bar = bytes(96 * 12 * 3)
        letterboxed = bar + bytes([96]) * 96 * 30 * 3 + bar
        for image in (flat, letterboxed):
            with self.assertRaisesRegex(ValueError, "too little visual detail"):
                verify_motion_pair(self.jpeg(image), self.clip)
        with self.assertRaisesRegex(ValueError, "too little motion"):
            verify_motion_pair(self.still, self.mp4([pattern()] * 4))

    def test_refuses_too_few_frames_and_bounded_decode_overflow(self):
        with self.assertRaisesRegex(ValueError, "too few decoded frames"):
            verify_motion_pair(self.still, self.mp4([pattern()]))
        with patch("director.pair_match._MAX_CLIP_FRAMES", 3):
            with self.assertRaisesRegex(ValueError, "exceeds 3 decoded frames"):
                verify_motion_pair(self.still, self.clip)

    def test_refuses_truncated_and_undecodable_clips(self):
        faststart = self.mp4([*self.motion, *self.motion], faststart=True)
        self.assertLess(faststart.index(b"moov"), faststart.index(b"mdat"))
        with self.assertRaisesRegex(ValueError, "complete, non-fragmented MP4"):
            verify_motion_pair(self.still, faststart[:-20])
        with self.assertRaisesRegex(ValueError, "could not decode the complete MP4"):
            verify_motion_pair(self.still, box(b"ftyp") + box(b"moov") + box(b"mdat", b"unreadable"))


if __name__ == "__main__":
    unittest.main()
