"""The window's wiring, without a phone: what each control sends to the server."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QPoint, QProcess, Qt, QThread, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from camdeck import controls, protocol
from camdeck.background import Background
from camdeck.cameras import parse_cameras
from camdeck.pipeline import PREVIEW
from camdeck.session import Session, end, process
from camdeck.window import RETRIES, STEADY, Window
from tests.test_core import LISTING

app = QApplication.instance() or QApplication([])


class Jobs:
    """Stands in for the background thread: a call runs only when the test says so."""

    def __init__(self):
        self.pending = []

    def run(self, work, then):
        self.pending.append((work, then))

    def finish(self):
        work, then = self.pending.pop(0)
        try:
            result, error = work(), None
        except Exception as caught:
            result, error = None, caught
        then(result, error)


def make_window(case):
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    return Window(Path(folder.name) / "settings.json", background=Jobs())


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.window = make_window(self)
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

    def test_turning_the_preview_off_drops_late_frames(self):
        frame = bytes(PREVIEW[0] * PREVIEW[1] * 3)
        self.window.show_frame(frame)
        self.window.show_preview.setChecked(False)
        self.window.show_frame(frame)  # the old ffmpeg still runs for a moment
        self.assertIsNone(self.window.preview.pixmap)
        self.assertIn("preview is off", self.window.preview.message)

    def test_a_click_is_placed_on_the_picture_not_on_the_bars(self):
        preview = self.window.preview
        clicks = []
        preview.clicked.connect(lambda x, y: clicks.append((round(x, 2), round(y, 2))))
        preview.resize(1032, 302)  # wider than 16:9: the picture fills the height, with bars on both sides
        QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=QPoint(516, 151))
        self.assertEqual(clicks, [], "no click goes through while there is no picture")
        preview.set_picture(QPixmap(*PREVIEW))
        area = preview.area()
        self.assertEqual((area.width(), area.height()), (480, 270))
        QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=QPoint(516 - 240 + 120, 151 + 67))
        QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=QPoint(100, 151))  # in the left bar
        self.assertEqual(clicks, [(0.25, 0.75)])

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

    def test_switching_to_manual_starts_from_what_the_camera_does(self):
        window = self.window
        window.session.measured = (11_111_111, 450, 2104, 1698)
        self.sent()
        window.manual_exposure.setChecked(True)
        self.assertEqual(self.sent(), {protocol.EXPOSURE_TIME: 10_000_000, protocol.ISO: 500})
        window.iso.setValue(800)
        self.assertEqual(self.sent(), {protocol.ISO: 800}, "the user's own value must stay")
        window.awb.setCurrentIndex(window.awb.findData(controls.MANUAL_GAINS))
        sent = self.sent()
        self.assertEqual((sent[protocol.RED_GAIN], sent[protocol.BLUE_GAIN]), (2100, 1700))

    def test_manual_without_a_stream_keeps_the_saved_values(self):
        self.window.session.measured = (11_111_111, 450, 2104, 1698)
        self.window.online = False
        self.window.manual_exposure.setChecked(True)
        self.assertEqual(self.window.settings["iso"], 400)

    def test_measured_values_are_read_and_kept_out_of_the_log(self):
        chunks = [b"[server] INFO: measured=11111111 450 2104 1698\n[server] INFO: measured=junk\n"]
        child = mock.Mock(readAllStandardOutput=lambda: chunks.pop(0))
        session = self.window.session
        session.server = child
        session._read_log(child)
        session.server = None
        self.assertEqual(session.measured, (11_111_111, 450, 2104, 1698))
        self.assertNotIn("11111111", session.log)
        self.assertIn("measured=junk", session.log)

    def test_camera_without_capabilities(self):
        window = self.window
        window.camera.setCurrentIndex(window.camera.findData("1"))
        self.assertFalse(window.manual_exposure.isEnabled())
        self.assertFalse(window.focus.isEnabled())
        self.assertFalse(window.awb.isEnabled())
        self.assertTrue(window.hint.text())


PHONE, OTHER = ("SERIAL1", "Phone"), ("SERIAL2", "Other")


class ConnectionTests(unittest.TestCase):
    """Finding the phone, starting the stream and bringing it back."""

    def setUp(self):
        self.phones = [PHONE]
        self.listing = LISTING
        for target, replacement in (
                ("camdeck.loopback.devices", lambda: [("/dev/video10", "CamDeck")]),
                ("camdeck.adb.list_devices", lambda: (list(self.phones), [])),
                ("camdeck.server.locate", lambda: ("jar", "5.1")),
                ("camdeck.server.list_cameras", lambda *_: self.read_listing())):
            patcher = mock.patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = make_window(self)
        self.jobs = self.window.background
        self.window.session.start = self.started = mock.Mock()

    def read_listing(self):
        if isinstance(self.listing, Exception):
            raise self.listing
        return self.listing

    def run_jobs(self):
        while self.jobs.pending:
            self.jobs.finish()

    def go_live(self):
        self.window.refresh()
        self.run_jobs()
        self.window.went_live()

    def retry_now(self):
        self.assertTrue(self.window.retry_timer.isActive(), self.window.status.text())
        self.window.retry_timer.stop()
        self.window.retry_timer.timeout.emit()
        self.run_jobs()

    def assert_given_up(self, text):
        self.assertFalse(self.window.retry_timer.isActive())
        self.assertEqual(self.window.power.text(), "Start")
        self.assertIn(text, self.window.status.text())

    def test_nothing_blocks_until_the_background_answers(self):
        self.window.refresh()
        self.assertEqual(self.window.power.text(), "Stop")
        self.started.assert_not_called()
        self.run_jobs()
        self.assertEqual(self.started.call_args.args[:2], ("SERIAL1", "5.1"))

    def test_stop_drops_a_late_result(self):
        self.window.refresh()
        self.window.toggle()
        self.run_jobs()
        self.started.assert_not_called()
        self.assertEqual(self.window.status.text(), "Stopped.")

    def test_waits_for_the_phone_up_to_a_limit(self):
        self.phones = []
        self.window.refresh()
        self.run_jobs()
        for _ in range(RETRIES):
            self.retry_now()
        self.assert_given_up("No phone found")

    def test_stop_cancels_the_waiting(self):
        self.phones = []
        self.window.refresh()
        self.run_jobs()
        self.window.toggle()
        self.assertFalse(self.window.retry_timer.isActive())

    def test_a_dead_stream_comes_back_on_the_same_phone_only(self):
        self.go_live()
        self.window.session.failed.emit("The camera stopped.", True)
        self.phones = [OTHER]
        self.retry_now()
        self.assertEqual(self.started.call_count, 1)
        self.phones = [OTHER, PHONE]
        self.retry_now()
        self.assertEqual(self.started.call_count, 2)
        self.assertEqual(self.started.call_args.args[0], "SERIAL1")

    def test_errors_are_retried_only_while_reconnecting(self):
        self.listing = RuntimeError("device offline")
        self.window.refresh()
        self.run_jobs()
        self.assert_given_up("device offline")
        self.listing = LISTING
        self.go_live()
        self.window.session.failed.emit("The camera stopped.", True)
        self.listing = RuntimeError("device offline")
        self.retry_now()
        self.assertTrue(self.window.retry_timer.isActive())

    def test_what_is_not_retried(self):
        self.window.refresh()
        self.run_jobs()
        self.window.session.failed.emit("The camera stopped.", True)  # it never went live
        self.assert_given_up("The camera stopped.")
        self.go_live()
        self.window.show_frame(bytes(PREVIEW[0] * PREVIEW[1] * 3))
        self.window.preview.badge = "30 fps"
        self.window.session.failed.emit("Writing to the virtual camera stopped.", False)
        self.assert_given_up("virtual camera")
        self.assertIsNone(self.window.preview.pixmap, "no frozen picture after the stream ended")
        self.assertEqual(self.window.preview.badge, "")
        self.assertIn("virtual camera", self.window.preview.message)
        self.listing = "[server] INFO: List of cameras:"
        self.window.refresh()
        self.run_jobs()
        self.assert_given_up("no usable camera")

    def test_a_bug_does_not_leave_the_window_waiting(self):
        self.listing = KeyError("sizes")
        self.window.refresh()
        with self.assertRaises(KeyError):
            self.run_jobs()
        self.assert_given_up("Unexpected error")

    def test_only_a_steady_stream_resets_the_retries(self):
        self.go_live()
        self.window.tries = 3
        self.window.show_rate()
        self.assertEqual(self.window.tries, 3)
        self.window.live_since = time.monotonic() - STEADY - 1
        self.window.show_rate()
        self.assertEqual(self.window.tries, 0)


class BackgroundTests(unittest.TestCase):
    def call(self, work):
        loop, seen = QEventLoop(), []

        def then(result, error):
            seen.extend([result, error, QThread.currentThread() == app.thread()])
            loop.quit()

        Background(app).run(work, then)
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        return seen

    def test_work_runs_elsewhere_and_the_answer_comes_back_here(self):
        result, error, here = self.call(lambda: threading.current_thread() is threading.main_thread())
        self.assertEqual((result, error, here), (False, None, True))

    def test_an_error_is_handed_over(self):
        result, error, here = self.call(lambda: int("x"))
        self.assertIsInstance(error, ValueError)
        self.assertTrue(here)


class SessionTests(unittest.TestCase):
    def test_starting_does_not_push_the_server_again(self):
        session = Session()
        with mock.patch("camdeck.adb.run", return_value="1234") as run, \
                mock.patch("camdeck.session.process"), mock.patch.object(Session, "_connect"):
            session.start("SERIAL1", "5.1", [], [])
        self.assertEqual([call.args[2] for call in run.call_args_list], ["forward"])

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
