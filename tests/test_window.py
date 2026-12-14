"""The window's wiring, without a phone: what each control sends to the server."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication

from camdeck import controls, protocol
from camdeck.cameras import parse_cameras
from camdeck.session import end, process
from camdeck.window import Window
from tests.test_core import LISTING

app = QApplication.instance() or QApplication([])


class WindowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = Window(Path(folder.name) / "settings.json")
        self.window.cameras = parse_cameras(LISTING)
        self.window.fill_controls()
        self.messages = []
        self.window.session.send = self.messages.append
        self.window.online = True
        self.window.push()

    def sent(self):
        """{setting id: value} sent since the last call."""
        result = {message[1]: int.from_bytes(message[2:], "big", signed=True) for message in self.messages}
        self.messages.clear()
        return result

    def test_manual_exposure_and_back(self):
        self.sent()
        self.window.manual_exposure.setChecked(True)
        self.assertEqual(sorted(self.sent()), [protocol.EXPOSURE_TIME, protocol.ISO])
        self.assertFalse(self.window.ev.isEnabled())
        self.window.manual_exposure.setChecked(False)
        self.assertEqual(self.sent(), {protocol.EXPOSURE_TIME: protocol.UNSET, protocol.ISO: protocol.UNSET})

    def test_focus_slider_and_click(self):
        self.sent()
        self.window.focus.setCurrentIndex(self.window.focus.findData("manual"))
        self.window.distance.setValue(500)
        self.assertEqual(self.sent(), {protocol.FOCUS_DISTANCE: 5000})
        self.window.preview.clicked.emit(0.5, 0.5)
        sent = self.sent()
        self.assertEqual(sent[protocol.FOCUS_DISTANCE], protocol.UNSET)
        self.assertEqual(sent[protocol.FOCUS_POINT], 32768 << 16 | 32768)
        self.window.preview.clicked.emit(0.5, 0.5)
        self.assertIn(protocol.FOCUS_POINT, self.sent(), "the same spot must focus again")

    def test_other_controls(self):
        self.sent()
        window = self.window
        window.awb.setCurrentIndex(window.awb.findData(5))
        self.assertEqual(self.sent(), {protocol.AWB_MODE: 5})
        window.awb.setCurrentIndex(window.awb.findData(controls.MANUAL_GAINS))
        self.assertEqual(sorted(self.sent()), [protocol.AWB_MODE, protocol.RED_GAIN, protocol.BLUE_GAIN])
        choice = window.choices["antibanding"]
        choice.setCurrentIndex(choice.findData(1))
        self.assertEqual(self.sent(), {protocol.ANTIBANDING: 1})
        window.ev.setValue(window.ev.singleStep() * 3)
        self.assertEqual(self.sent(), {protocol.EV: 3})
        window.zoom.setValue(2.0)
        self.assertEqual(self.sent(), {protocol.ZOOM: 2000})

    def test_server_errors_reach_the_status_line(self):
        chunks = [b"[server] INFO: fine\n[server] ERR", b"OR: Could not apply camera setting 4\n"]
        child = mock.Mock(readAllStandardOutput=lambda: chunks.pop(0))
        session = self.window.session
        session.server = child
        session._read_log(child)
        self.assertNotIn("ERR", self.window.status.text())
        session._read_log(child)
        session.server = None
        self.assertIn("Could not apply camera setting 4", self.window.status.text())
        self.assertNotIn("fine", self.window.status.text())

    def test_camera_without_capabilities(self):
        window = self.window
        window.camera.setCurrentIndex(window.camera.findData("1"))
        self.assertFalse(window.manual_exposure.isEnabled())
        self.assertFalse(window.focus.isEnabled())
        self.assertFalse(window.awb.isEnabled())
        self.assertTrue(window.hint.text())


class SessionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("setpriv"), "needs ffmpeg and setpriv")
    def test_ffmpeg_is_ended_without_being_killed(self):
        # ffmpeg waiting for input ignores SIGTERM, so only closing the input ends it at once.
        child = process("ffmpeg", ["-v", "quiet", "-f", "h264", "-i", "pipe:0", "-f", "null", "-"])
        child.start()
        self.assertTrue(child.waitForStarted())
        child.waitForFinished(300)  # let it reach the blocking read
        end(child)
        self.assertEqual(child.state(), QProcess.ProcessState.NotRunning)
        self.assertEqual(child.exitStatus(), QProcess.ExitStatus.NormalExit)


if __name__ == "__main__":
    unittest.main()
