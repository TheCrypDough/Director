import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from director import clip_samples
from director.semantic_model import SemanticModelError


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


class ClipSampleDependencyTests(unittest.TestCase):
    def test_missing_program_is_a_retryable_error(self):
        for missing in ("ffmpeg", "ffprobe"):
            with self.subTest(missing=missing):
                executables = {"ffmpeg": "ffmpeg", "ffprobe": "ffprobe"}
                del executables[missing]
                with patch.object(clip_samples.shutil, "which", side_effect=executables.get):
                    with self.assertRaises(SemanticModelError) as error:
                        clip_samples.sample(Path("input.mp4"))
                self.assertEqual(error.exception.status, 503)


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg and FFprobe are optional")
class ClipSampleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "input.mp4"

    def encode(self, *args):
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", *args, "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(self.path)], check=True, timeout=20)

    @staticmethod
    def rgb(png):
        pixels = subprocess.check_output(
            [FFMPEG, "-nostdin", "-v", "error", "-f", "png_pipe", "-i", "pipe:0", "-vf", "crop=1:1",
             "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], input=png, timeout=5,
        )
        return tuple(pixels)

    def test_samples_from_four_distinct_parts_of_a_long_clip(self):
        colors = ("red", "lime", "blue", "white")
        inputs = [arg for color in colors for arg in ("-f", "lavfi", "-i", f"color={color}:s=160x90:r=12:d=8")]
        self.encode(*inputs, "-filter_complex", "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0")
        samples = clip_samples.sample(self.path)
        self.assertEqual(len(samples), 4)
        for (seconds, image), fraction, expected in zip(samples, (0.10, 0.37, 0.63, 0.90),
                                                        ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255))):
            target = 32 * fraction
            self.assertGreaterEqual(seconds, target)
            self.assertLess(seconds, target + 1 / 12 + 0.002)
            self.assertTrue(all(abs(actual - wanted) <= 5 for actual, wanted in zip(self.rgb(image), expected)))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_short_clip_does_not_return_repeated_frames(self):
        self.encode("-f", "lavfi", "-i", "testsrc2=s=160x90:r=24", "-frames:v", "2")
        samples = clip_samples.sample(self.path)
        self.assertEqual(len(samples), 2)
        self.assertAlmostEqual(samples[0][0], 0, delta=0.002)
        self.assertAlmostEqual(samples[1][0], 1 / 24, delta=0.002)
        self.assertNotEqual(samples[0][1], samples[1][1])

    def test_single_frame_clip_produces_one_sample(self):
        self.encode("-f", "lavfi", "-i", "color=red:s=160x90:r=12", "-frames:v", "1")
        samples = clip_samples.sample(self.path)
        self.assertEqual(len(samples), 1)
        self.assertAlmostEqual(samples[0][0], 0, delta=0.002)

    def test_player_positions_include_the_offset_of_a_delayed_video_stream(self):
        self.encode("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=4", "-itsoffset", "1",
                    "-f", "lavfi", "-i", "color=red:s=160x90:r=10:d=2", "-map", "1:v:0", "-map", "0:a:0",
                    "-fps_mode:v", "passthrough")
        # Older encoders otherwise duplicate the first second, erasing the fixture's delay.
        offset = subprocess.check_output([
            FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=start_time",
            "-of", "csv=p=0", str(self.path)], timeout=5)
        self.assertAlmostEqual(float(offset), 1.0, delta=.01)
        samples = clip_samples.sample(self.path)
        self.assertEqual(len(samples), 4)
        for (seconds, _), target in zip(samples, (1.2, 1.74, 2.26, 2.8)):
            self.assertGreaterEqual(seconds, target)
            self.assertLess(seconds, target + 0.102)

    def test_invalid_mp4_is_not_an_infrastructure_error(self):
        self.path.write_bytes(b"not an MP4")
        with self.assertRaises(ValueError) as error:
            clip_samples.sample(self.path)
        self.assertNotIsInstance(error.exception, SemanticModelError)
