import shutil
import subprocess
import unittest
from pathlib import Path

from camdeck.pipeline import ffmpeg_args


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class DecodeTests(unittest.TestCase):
    """Runs on distributions whose ffmpeg has no H.264 encoder, so the input is a stored sample."""

    def test_this_ffmpeg_decodes_h264(self):
        args = ffmpeg_args("DEVICE", "1280x720")
        sink = args.index("v4l2")
        args[sink:sink + 2] = ["framecrc", "-"]
        sample = (Path(__file__).parent / "sample.h264").read_bytes()
        result = subprocess.run(["ffmpeg", *args], input=sample, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        frames = [line for line in result.stdout.decode().splitlines() if not line.startswith("#")]
        self.assertEqual(len(frames), 10)


if __name__ == "__main__":
    unittest.main()
