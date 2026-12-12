import base64
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from director.clip_cuts import _breaks, find_cuts


class ClipCutTests(unittest.TestCase):
    def test_flash_and_fade_do_not_count_as_cuts(self):
        def frames(values):
            return [bytes([value]) * 140 for value in values]
        self.assertEqual(_breaks(frames([3] * 9 + [250] + [3] * 10)), [])
        self.assertEqual(_breaks(frames(range(0, 240, 12))), [])
        self.assertEqual(_breaks(frames([30] * 10 + [90] * 5 + [140] * 10)), [10, 15])
        self.assertEqual(len(_breaks(frames(([10] * 6 + [100] * 6) * 25))), 11)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires FFmpeg")
    def test_local_preview_tracks_cut_and_single_take(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.mp4"
            for cut in (True, False):
                effect = ",drawbox=c=white:t=fill:enable='gte(t,1)'" if cut else ""
                subprocess.run(["ffmpeg", "-loglevel", "error", "-nostdin", "-y", "-f", "lavfi",
                                "-i", "color=black:s=160x80:r=24:d=2" + effect,
                                "-c:v", "libx264", str(path)], check=True)
                result = find_cuts(path)
                self.assertEqual(result["mode"], "cuts" if cut else "intervals")
                self.assertAlmostEqual(result["aspect"], 2, places=3)
                times = [f["time_ms"] for f in result["previews"]]
                self.assertEqual(times, sorted(set(times)))
                self.assertEqual(len(times), 2 if cut else 5)
                self.assertTrue(0 < times[0] < 1000 < times[-1] < 2000)
                pixels = [base64.b64decode(f["yuv420"]) for f in result["previews"]]
                self.assertEqual(len(pixels[0]), result["width"] * result["height"] * 3 // 2)
                self.assertLess(pixels[0][0], 20)
                self.assertEqual(pixels[-1][0] > 220, cut)
