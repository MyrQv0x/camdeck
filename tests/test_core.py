import json
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from camdeck import adb, controls, loopback, protocol, server, settings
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
      caps={"focus_max": 10.0, "focus_point": true, "exposure": [100000, 30000000000], "iso": [50, 6400], "ev": [-24, 24], "ev_step": 0.16666, "ae_lock": true, "awb": [0, 1, 5], "awb_lock": true, "manual_wb": true, "antibanding": [0, 1, 2, 3], "ois": [0, 1], "stabilization": [0, 1], "noise_reduction": [0, 1], "edge": [0]}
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


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.cameras = parse_cameras(LISTING)
        self.caps = self.cameras["0"].caps

    def test_stock_server_has_no_capabilities(self):
        self.assertEqual(self.cameras["1"].caps, {})
        state = controls.wanted(dict(settings.DEFAULTS, focus="manual", awb=5), {}, 30, False)
        self.assertEqual(sorted(state), [protocol.ZOOM, protocol.TORCH])

    def test_defaults_leave_the_camera_alone(self):
        state = controls.wanted(settings.DEFAULTS, self.caps, 30, False)
        self.assertEqual(state, {protocol.ZOOM: 1000, protocol.TORCH: 0})

    def test_manual_values_stay_in_range(self):
        chosen = dict(settings.DEFAULTS, focus="manual", focus_distance=5.0, manual_exposure=True,
                      shutter=10**10, iso=99999, awb=controls.MANUAL_GAINS, antibanding=1, edge=2, ev=5)
        state = controls.wanted(chosen, self.caps, 30, False)
        self.assertEqual(state[protocol.FOCUS_DISTANCE], 10000)
        self.assertEqual(state[protocol.EXPOSURE_TIME], 33333333)  # not longer than one frame
        self.assertEqual(state[protocol.ISO], 6400)
        self.assertEqual((state[protocol.RED_GAIN], state[protocol.BLUE_GAIN]), (2000, 1700))
        self.assertEqual(state[protocol.ANTIBANDING], 1)
        for absent in (protocol.EV, protocol.EDGE, protocol.AWB_MODE, protocol.FOCUS_POINT):
            self.assertNotIn(absent, state)
        self.assertNotIn(protocol.ISO, controls.wanted(chosen, self.caps, 120, True))

    def test_changes_remove_first(self):
        self.assertEqual(controls.changes({1: 5, 17: 0}, {2: 7, 17: 0}), [(1, protocol.UNSET), (2, 7)])

    def test_manual_exposure_starts_from_the_measured_one(self):
        # 1/90 s is not offered: the nearest shutter is 1/100 s, so the ISO goes up to match.
        self.assertEqual(controls.exposure_like((11_111_111, 450, 0, 0), self.caps, 30),
                         {"shutter": 10_000_000, "iso": 500})
        self.assertEqual(controls.exposure_like((33_333_333, 100_000, 0, 0), self.caps, 30)["iso"], 6400)
        self.assertEqual(controls.exposure_like((0, 0, 0, 0), self.caps, 30), {})

    def test_manual_gains_start_at_the_current_white_balance(self):
        self.assertEqual(controls.gains_like((1, 1, 2104, 1698)), {"red_gain": 2.1, "blue_gain": 1.7})
        self.assertEqual(controls.gains_like((1, 1, 9000, 100)), {"red_gain": 4.0, "blue_gain": 0.5})
        self.assertEqual(controls.gains_like((1, 1, 0, 0)), {})

    def test_setting_ids_match_the_server(self):
        java = (Path(__file__).parent.parent / "server/src/main/java/com/genymobile/scrcpy/video"
                / "CameraControls.java").read_text(encoding="utf-8")
        found = re.findall(r"^    static final int (\w+) = (\d+);", java, re.MULTILINE)
        ids = {name: int(number) for name, number in found}
        self.assertEqual(ids, {name: getattr(protocol, name) for name in ids})
        self.assertEqual(len(ids), 17)
        self.assertEqual(protocol.set_setting(protocol.ISO, 100), b"\x64\x04" + (100).to_bytes(8, "big"))
        self.assertIn('Ln.i("measured="', java)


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


    def test_saved_phone_is_found_after_the_wireless_port_changed(self):
        serials = ["ABC123", "192.168.0.2:41000"]
        self.assertEqual(adb.find_phone(serials, "ABC123"), 0)
        self.assertEqual(adb.find_phone(serials, "192.168.0.2:40000"), 1)
        self.assertEqual(adb.find_phone(serials, "192.168.0.3:40000"), -1)
        self.assertEqual(adb.find_phone(serials, "XYZ"), -1)
        self.assertEqual(adb.find_phone(serials, ""), -1)
        self.assertEqual(adb.find_phone([], "ABC123"), -1)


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

    def test_click_maps_back_through_the_filters(self):
        # A white box centred at (0.1875, 0.1875) of the camera picture.
        source = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                 "color=black:size=320x240,drawbox=x=40:y=30:w=40:h=30:color=white:t=fill",
                                 "-frames:v", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "h264", "-"],
                                capture_output=True, check=True).stdout
        for flip_h, flip_v, rotation in ((False, False, 0), (True, False, 0), (False, False, 90),
                                         (True, True, 90), (False, False, 180), (False, True, 270)):
            args = ffmpeg_args("DEVICE", "1280x720", flip_h, flip_v, rotation)
            sink = args.index("v4l2")
            args[sink:sink + 2] = ["rawvideo", "-"]
            frame = subprocess.run(["ffmpeg", *args], input=source, capture_output=True, check=True).stdout
            white = [i for i in range(1280 * 720) if frame[i] > 200]
            x = sum(i % 1280 for i in white) / len(white) / 1280
            y = sum(i // 1280 for i in white) / len(white) / 720
            point = controls.camera_point(x, y, (320, 240), (1280, 720), flip_h, flip_v, rotation)
            for got in point:
                self.assertAlmostEqual(got, 0.1875, delta=0.01, msg=(flip_h, flip_v, rotation))
        self.assertIsNone(controls.camera_point(0.01, 0.5, (320, 240), (1280, 720), False, False, 0))


if __name__ == "__main__":
    unittest.main()
