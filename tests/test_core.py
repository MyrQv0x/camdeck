import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from camdeck import adb, loopback, protocol, server, settings
from camdeck.cameras import Mode, parse_cameras
from camdeck.pipeline import ffmpeg_args

# Written by hand in the format of the server's list_camera_sizes output.
LISTING = """[server] INFO: List of cameras:
    --camera-id=0    (back, 4000x3000, fps={15, 30}, zoom-range=[1, 10])
        - 4000x3000
        - 1920x1080
        - 1280x720
        - 176x144
      High speed capture (--camera-high-speed):
        - 1280x720 (fps={120, 240})
    --camera-id=1    (front, 1600x1200, fps={30, 60})
        - 1920x1080
    --camera-id=2    (back, 100x100, fps={30})
        (none)
"""


def packet(flags, payload):
    return struct.pack(">QI", flags, len(payload)) + payload


class CameraTests(unittest.TestCase):
    def test_cameras_and_modes(self):
        cameras = parse_cameras(LISTING)
        self.assertEqual(list(cameras), ["0", "1"])
        self.assertEqual(cameras["0"].max_zoom, 10.0)
        self.assertEqual(cameras["0"].facing, "back")
        self.assertEqual([mode.key for mode in cameras["0"].modes],
                         ["1920x1080@30", "1280x720@30", "1280x720@120", "1280x720@240"])
        self.assertTrue(cameras["0"].modes[2].high_speed)
        self.assertEqual([mode.key for mode in cameras["1"].modes], ["1920x1080@30", "1920x1080@60"])

    def test_no_cameras(self):
        self.assertEqual(parse_cameras(""), {})
        self.assertEqual(parse_cameras("[server] ERROR: access denied"), {})


class ProtocolTests(unittest.TestCase):
    def test_packets_split_at_any_point(self):
        stream = packet(protocol.CONFIG, b"cfg") + packet(protocol.KEYFRAME | 5, b"key") + packet(9, b"delta")
        for cut in range(len(stream)):
            packets = protocol.Packets()
            got = list(packets.feed(stream[:cut])) + list(packets.feed(stream[cut:]))
            self.assertEqual(got, [(True, False, b"cfg"), (False, True, b"key"), (False, False, b"delta")])

    def test_oversized_packet(self):
        with self.assertRaises(ValueError):
            list(protocol.Packets().feed(struct.pack(">QI", 0, protocol.MAX_PACKET + 1)))

    def test_gate_starts_at_a_key_frame(self):
        gate = protocol.Gate()
        self.assertEqual(gate.push(True, False, b"C"), b"")
        self.assertEqual(gate.push(False, False, b"d"), b"")
        self.assertEqual(gate.push(False, True, b"K"), b"CK")
        self.assertEqual(gate.push(False, False, b"d"), b"d")
        gate.close()
        self.assertEqual(gate.push(False, False, b"d"), b"")
        self.assertEqual(gate.push(False, True, b"K"), b"CK")

    def test_torch_message(self):
        self.assertEqual(protocol.set_torch(True), b"\x12\x01")


class ServerTests(unittest.TestCase):
    def test_options(self):
        options = server.stream_options("0", Mode(1280, 720, 120, high_speed=True), 2.0, True)
        for expected in ("camera_id=0", "camera_size=1280x720", "camera_fps=120", "camera_high_speed=true",
                         "camera_zoom=2.0", "camera_torch=true", "video_bit_rate=12000000"):
            self.assertIn(expected, options)
        plain = server.stream_options("1", Mode(3840, 2160, 30), 1.0, False)
        self.assertIn("video_bit_rate=25000000", plain)
        self.assertFalse([o for o in plain if o.startswith(("camera_zoom", "camera_torch", "camera_high"))])


class AdbTests(unittest.TestCase):
    def test_only_ready_devices(self):
        text = ("List of devices attached\n"
                "ABC123          device usb:1-2 product:x model:Pixel_8 device:y\n"
                "DEF456          unauthorized usb:1-3\n"
                "192.168.0.2:40000 device\n")
        self.assertEqual(adb.parse_devices(text),
                         [("ABC123", "Pixel 8"), ("192.168.0.2:40000", "192.168.0.2:40000")])


    def test_wireless_failure_keeps_the_usb_phone(self):
        def fake(*args):
            if args[0] == "mdns":
                return "adb-X _adb-tls-connect._tcp 192.168.0.9:1\n"
            if args[0] == "connect":
                raise RuntimeError("adb connect failed: refused")
            return "ABC device model:Pixel_8\n"

        with mock.patch.object(adb, "run", fake):
            self.assertEqual(adb.list_devices(), ([("ABC", "Pixel 8")], ["adb connect failed: refused"]))


class LoopbackTests(unittest.TestCase):
    def test_find_and_choose(self):
        with tempfile.TemporaryDirectory() as root:
            for name, label in (("video10", "Other"), ("video11", "CamDeck")):
                (Path(root) / name).mkdir()
                (Path(root) / name / "name").write_text(label + "\n", encoding="utf-8")
            found = loopback.devices(Path(root))
        self.assertEqual(found, [("/dev/video10", "Other"), ("/dev/video11", "CamDeck")])
        self.assertEqual(loopback.choose(found, "/dev/video10"), "/dev/video10")
        self.assertEqual(loopback.choose(found, "/dev/video99"), "/dev/video11")
        self.assertEqual(loopback.choose([], ""), "")


class SettingsTests(unittest.TestCase):
    def test_bad_values_fall_back(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "settings.json"
            self.assertEqual(settings.load(path), (settings.DEFAULTS, ""))
            path.write_text("[1]", encoding="utf-8")
            self.assertTrue(settings.load(path)[1])
            path.write_text(json.dumps({"zoom": 2, "rotation": 45, "torch": "yes", "output": "1x1"}),
                            encoding="utf-8")
            loaded, warning = settings.load(path)
            self.assertEqual((loaded["zoom"], loaded["rotation"], loaded["torch"], loaded["output"], warning),
                             (2, 0, False, "1920x1080", ""))
            settings.save(path, loaded)
            self.assertEqual(settings.load(path)[0], loaded)

    def test_resolve_against_the_phone(self):
        cameras = parse_cameras(LISTING)
        chosen = dict(settings.DEFAULTS, camera="1", mode="7x7@1", zoom=50.0, torch=True)
        camera, mode = settings.resolve(chosen, cameras)
        self.assertEqual((camera.id, mode.key, chosen["zoom"], chosen["torch"]), ("1", "1920x1080@30", 1.0, False))


def has_x264():
    if not shutil.which("ffmpeg"):
        return False
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return "libx264" in encoders


@unittest.skipUnless(has_x264(), "ffmpeg with libx264 is not installed")
class PipelineTests(unittest.TestCase):
    def test_filter_graph_runs(self):
        source = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
                                 "-frames:v", "20", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "h264", "-"],
                                capture_output=True, check=True).stdout
        args = ffmpeg_args("DEVICE", "1280x720", flip_h=True, flip_v=True, rotation=90, preview=True)
        sink = args.index("v4l2")
        args[sink:sink + 2] = ["framecrc", "-"]
        preview = args.index("rawvideo")
        args[preview + 1] = "/dev/null"
        output = subprocess.run(["ffmpeg", "-y", *args], input=source, capture_output=True, check=True).stdout
        frames = [line for line in output.decode().splitlines() if not line.startswith("#")]
        self.assertEqual(len(frames), 20)
        self.assertEqual(int(frames[0].split(",")[4]), 1280 * 720 * 3 // 2)


if __name__ == "__main__":
    unittest.main()
