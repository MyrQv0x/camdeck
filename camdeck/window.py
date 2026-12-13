"""The CamDeck window."""
import subprocess

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from camdeck import adb, controls, loopback, protocol, server, settings as store
from camdeck.cameras import parse_cameras
from camdeck.pipeline import OUTPUTS, PREVIEW, ROTATIONS, ffmpeg_args
from camdeck.session import Session

ERRORS = (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired)
SLIDER = 1000  # steps of the focus slider


class Preview(QLabel):
    clicked = Signal(float, float)  # position as a fraction of the picture

    def mousePressEvent(self, event):
        self.clicked.emit(event.position().x() / self.width(), event.position().y() / self.height())


class Window(QWidget):
    def __init__(self, config_path):
        super().__init__()
        self.setWindowTitle("CamDeck")
        self.config_path = config_path
        self.settings, warning = store.load(config_path)
        self.cameras, self.jar, self.version = {}, None, None
        self.restart = False
        self.online = False  # the phone is streaming, so settings can be sent
        self.sent = {}  # manual settings the server already has
        self.point = None  # last tap to focus, in camera picture coordinates
        self.session = Session(self)
        self.session.live.connect(self.went_live)
        self.session.failed.connect(self.stopped)
        self.session.frame.connect(self.show_frame)
        self.session.warning.connect(self.warned)
        self.notice = ""  # the last problem the server reported

        self.preview = Preview(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(*PREVIEW)
        self.status = QLabel(wordWrap=True)
        self.status.setMaximumWidth(PREVIEW[0])
        self.power = QPushButton("Start")
        tabs = QTabWidget()
        refresh = self.build_camera_tab(tabs)
        self.build_focus_tab(tabs)
        self.build_image_tab(tabs)
        self.build_output_tab(tabs)
        layout = QVBoxLayout(self)
        layout.addWidget(self.preview)
        layout.addWidget(tabs)
        layout.addWidget(self.status)
        layout.addWidget(self.power)

        self.fill_devices()
        self.fill_controls()
        self.timer = QTimer(self, singleShot=True, interval=400)
        self.timer.timeout.connect(self.apply)
        self.connect_signals()
        refresh.clicked.connect(self.refresh)
        self.power.clicked.connect(self.toggle)
        self.status.setText(warning or "Looking for the phone...")
        QTimer.singleShot(50, self.refresh)
        self.counted = 0
        meter = QTimer(self, interval=1000)
        meter.timeout.connect(self.show_rate)
        meter.start()

    # Building the widgets

    def tab(self, tabs, title):
        page = QWidget()
        tabs.addTab(page, title)
        return QFormLayout(page)

    def build_camera_tab(self, tabs):
        form = self.tab(tabs, "Camera")
        self.phone, refresh = QComboBox(), QPushButton("Refresh")
        self.camera, self.mode = QComboBox(), QComboBox()
        self.zoom = QDoubleSpinBox(minimum=1.0, singleStep=0.5, decimals=1, suffix="x")
        self.torch = QCheckBox("Torch")
        phones = QHBoxLayout()
        phones.addWidget(self.phone, 1)
        phones.addWidget(refresh)
        form.addRow("Phone", phones)
        form.addRow("Camera", self.camera)
        form.addRow("Resolution", self.mode)
        form.addRow("Zoom", self.zoom)
        form.addRow("", self.torch)
        return refresh

    def build_focus_tab(self, tabs):
        form = self.tab(tabs, "Focus && exposure")
        self.hint = QLabel(wordWrap=True)
        self.focus = QComboBox()
        self.distance = QSlider(Qt.Orientation.Horizontal, maximum=SLIDER)
        self.manual_exposure = QCheckBox("Manual exposure")
        self.shutter, self.iso = QComboBox(), QSpinBox(singleStep=50)
        self.ev = QDoubleSpinBox(decimals=2, suffix=" EV")
        self.ae_lock = QCheckBox("Lock exposure")
        self.choices = {key: QComboBox() for key in controls.CHOICES}
        form.addRow(self.hint)
        form.addRow("Focus", self.focus)
        form.addRow("Distance (far to near)", self.distance)
        form.addRow("", self.manual_exposure)
        form.addRow("Shutter", self.shutter)
        form.addRow("ISO", self.iso)
        form.addRow("Compensation", self.ev)
        form.addRow("", self.ae_lock)
        form.addRow(controls.CHOICES["antibanding"][0], self.choices["antibanding"])

    def build_image_tab(self, tabs):
        form = self.tab(tabs, "Color && image")
        self.awb = QComboBox()
        self.red_gain = QDoubleSpinBox(minimum=0.5, maximum=4.0, singleStep=0.05)
        self.blue_gain = QDoubleSpinBox(minimum=0.5, maximum=4.0, singleStep=0.05)
        self.awb_lock = QCheckBox("Lock white balance")
        form.addRow("White balance", self.awb)
        form.addRow("Red gain", self.red_gain)
        form.addRow("Blue gain", self.blue_gain)
        form.addRow("", self.awb_lock)
        for key, (title, _) in controls.CHOICES.items():
            if key != "antibanding":
                form.addRow(title, self.choices[key])

    def build_output_tab(self, tabs):
        form = self.tab(tabs, "Output")
        self.flip_h, self.flip_v = QCheckBox("Mirror"), QCheckBox("Upside down")
        self.rotation, self.output, self.device = QComboBox(), QComboBox(), QComboBox()
        for angle in ROTATIONS:
            self.rotation.addItem(f"{angle}°", angle)
        self.output.addItems(OUTPUTS)
        self.show_preview = QCheckBox("Show preview")
        form.addRow("", self.flip_h)
        form.addRow("", self.flip_v)
        form.addRow("Rotate", self.rotation)
        form.addRow("Virtual camera", self.device)
        form.addRow("Output size (apps must reopen)", self.output)
        form.addRow("", self.show_preview)

    def inputs(self):
        """Every widget that holds a setting."""
        return (self.camera, self.mode, self.zoom, self.torch, self.focus, self.distance, self.manual_exposure,
                self.shutter, self.iso, self.ev, self.ae_lock, self.awb, self.red_gain, self.blue_gain,
                self.awb_lock, *self.choices.values(), self.flip_h, self.flip_v, self.rotation, self.output,
                self.device, self.show_preview)

    def connect_signals(self):
        # "camera": restart the camera on the phone. "output": restart only ffmpeg. "live": send it.
        restart_camera = (self.camera, self.mode)
        restart_ffmpeg = (self.flip_h, self.flip_v, self.rotation, self.output, self.device, self.show_preview)
        for widget in self.inputs():
            kind = "camera" if widget in restart_camera else "output" if widget in restart_ffmpeg else "live"
            if widget is self.zoom:
                kind = "zoom"
            if isinstance(widget, QComboBox):
                signal = widget.currentIndexChanged
            elif isinstance(widget, QCheckBox):
                signal = widget.toggled
            else:
                signal = widget.valueChanged
            signal.connect(lambda *_, value=kind: self.changed(value))
        self.phone.currentIndexChanged.connect(lambda *_: self.start())
        self.preview.clicked.connect(self.tap)

    # Showing the settings

    def current(self):
        """(camera, mode) from the settings, or (None, None) before the cameras are known."""
        return store.resolve(self.settings, self.cameras) if self.cameras else (None, None)

    def fill_devices(self):
        found = loopback.devices()
        self.device.blockSignals(True)
        self.device.clear()
        for path, label in found:
            self.device.addItem(f"{label}  ({path})", path)
        self.device.setCurrentIndex(self.device.findData(loopback.choose(found, self.settings["device"])))
        self.device.blockSignals(False)

    def fill_controls(self):
        """Show the settings without triggering change signals."""
        widgets = [widget for widget in self.inputs() if widget is not self.device]
        for widget in widgets:
            widget.blockSignals(True)
        settings = self.settings
        camera, mode = self.current()
        if camera:
            refill(self.camera, [(item.label, key) for key, item in self.cameras.items()], settings["camera"])
            refill(self.mode, [(item.label, item.key) for item in camera.modes], settings["mode"])
            self.zoom.setMaximum(camera.max_zoom)
            self.zoom.setValue(settings["zoom"])
        for widget in (self.camera, self.mode, self.zoom):
            widget.setEnabled(bool(camera))
        self.torch.setEnabled(bool(camera) and camera.facing != "front")
        self.torch.setChecked(settings["torch"])
        self.fill_manual(camera, mode)
        self.flip_h.setChecked(settings["flip_h"])
        self.flip_v.setChecked(settings["flip_v"])
        self.rotation.setCurrentIndex(self.rotation.findData(settings["rotation"]))
        self.output.setCurrentText(settings["output"])
        self.show_preview.setChecked(settings["preview"])
        self.preview.setVisible(settings["preview"])
        for widget in widgets:
            widget.blockSignals(False)

    def fill_manual(self, camera, mode):
        settings = self.settings
        caps = camera.caps if camera and not mode.high_speed else {}
        if camera and not camera.caps:
            self.hint.setText("These need the CamDeck server: run tools/build_server.py (see the README).")
        elif camera and mode.high_speed:
            self.hint.setText("Manual controls do not work in high speed modes.")
        else:
            self.hint.setText("")
        self.hint.setVisible(bool(self.hint.text()))

        focus = [("Automatic", "auto")]
        if caps.get("focus_max", 0) > 0:
            focus.append(("Manual", "manual"))
        if caps.get("focus_point"):
            focus.append(("Click on the preview", "tap"))
        refill(self.focus, focus, settings["focus"])
        self.focus.setEnabled(len(focus) > 1)
        self.distance.setValue(round(settings["focus_distance"] * SLIDER))
        self.distance.setEnabled(settings["focus"] == "manual" and caps.get("focus_max", 0) > 0)

        times = controls.shutter_times(caps, mode.fps) if caps else []
        manual = bool(settings["manual_exposure"] and times and "iso" in caps)
        self.manual_exposure.setChecked(manual)
        self.manual_exposure.setEnabled(bool(times) and "iso" in caps)
        nearest = min(times, key=lambda time: abs(time - settings["shutter"]), default=None)
        refill(self.shutter, [(f"1/{round(1e9 / time)} s", time) for time in times], nearest)
        self.shutter.setEnabled(manual)
        self.iso.setRange(*caps.get("iso", (0, 0)))
        self.iso.setValue(settings["iso"])
        self.iso.setEnabled(manual)
        step = caps.get("ev_step", 0)
        low, high = caps.get("ev", (0, 0))
        self.ev.setRange(low * step, high * step)
        self.ev.setSingleStep(step or 1)
        self.ev.setValue(settings["ev"] * step)
        self.ev.setEnabled(bool(step) and not manual)
        self.ae_lock.setChecked(settings["ae_lock"])
        self.ae_lock.setEnabled(bool(caps.get("ae_lock")) and not manual)

        balance = [("Camera default", controls.CAMERA_DEFAULT)]
        balance += [(name, number) for number, name in controls.WHITE_BALANCE.items()
                    if number in caps.get("awb", [])]
        if caps.get("manual_wb"):
            balance.append(("Manual gains", controls.MANUAL_GAINS))
        refill(self.awb, balance, settings["awb"])
        self.awb.setEnabled(len(balance) > 1)
        gains = settings["awb"] == controls.MANUAL_GAINS and bool(caps.get("manual_wb"))
        for widget, key in ((self.red_gain, "red_gain"), (self.blue_gain, "blue_gain")):
            widget.setValue(settings[key])
            widget.setEnabled(gains)
        self.awb_lock.setChecked(settings["awb_lock"])
        self.awb_lock.setEnabled(bool(caps.get("awb_lock")) and not gains)

        for key, (_, names) in controls.CHOICES.items():
            items = [("Camera default", -1)]
            items += [(name, number) for number, name in names.items() if number in caps.get(key, [])]
            refill(self.choices[key], items, settings[key])
            self.choices[key].setEnabled(len(items) > 1)

    def read_controls(self):
        """Copy the widgets into the settings. Disabled manual controls keep their saved values."""
        settings = self.settings
        if self.cameras:
            settings.update(camera=self.camera.currentData(), mode=self.mode.currentData(),
                            zoom=self.zoom.value(), torch=self.torch.isChecked())
        for key, widget in (("focus", self.focus), ("shutter", self.shutter), ("awb", self.awb),
                            *self.choices.items()):
            if widget.isEnabled():
                settings[key] = widget.currentData()
        for key, widget in (("manual_exposure", self.manual_exposure), ("ae_lock", self.ae_lock),
                            ("awb_lock", self.awb_lock)):
            if widget.isEnabled():
                settings[key] = widget.isChecked()
        for key, widget in (("iso", self.iso), ("red_gain", self.red_gain), ("blue_gain", self.blue_gain)):
            if widget.isEnabled():
                settings[key] = widget.value()
        if self.distance.isEnabled():
            settings["focus_distance"] = self.distance.value() / SLIDER
        if self.ev.isEnabled():
            settings["ev"] = round(self.ev.value() / self.ev.singleStep())
        settings.update(flip_h=self.flip_h.isChecked(), flip_v=self.flip_v.isChecked(),
                        rotation=self.rotation.currentData(), output=self.output.currentText(),
                        device=self.device.currentData(), preview=self.show_preview.isChecked())

    # Running

    def refresh(self):
        self.stop()
        self.status.setText("Looking for the phone...")
        self.fill_devices()
        try:
            phones, problems = adb.list_devices()
        except ERRORS as error:
            return self.stopped(str(error))
        for problem in problems:
            print(f"camdeck: {problem}")
        self.phone.blockSignals(True)
        self.phone.clear()
        for serial, name in phones:
            link = "Wi-Fi" if "._adb" in serial or ":" in serial else "USB"
            self.phone.addItem(f"{name}  ({link})", serial)
        self.phone.setCurrentIndex(max(self.phone.findData(self.settings["phone"]), 0 if phones else -1))
        self.phone.blockSignals(False)
        if not phones:
            return self.stopped("\n".join(["No phone found. Plug it in and allow USB debugging, or turn on "
                                           "Wireless debugging, then press Refresh.", *problems]))
        self.start()

    def start(self):
        """Read the phone's cameras and start streaming."""
        phone = self.phone.currentData()
        if not phone:
            return
        self.stop()
        if not self.device.currentData():
            return self.stopped("No virtual camera found. Load the v4l2loopback module (see the README).")
        try:
            self.jar, self.version = server.locate()
            listing = server.list_cameras(phone, self.jar, self.version)
            self.cameras = parse_cameras(listing)
            if not self.cameras:
                raise RuntimeError(f"The phone listed no usable camera:\n{listing.strip()[-600:]}")
        except ERRORS as error:
            return self.stopped(str(error))
        self.settings["phone"] = phone
        self.fill_controls()
        self.save()
        self.stream()

    def stream(self):
        camera, mode = self.current()
        options = server.stream_options(camera.id, mode, self.settings["zoom"], self.settings["torch"])
        self.status.setText("Starting camera...")
        self.online, self.sent, self.notice = False, {}, ""
        try:
            self.session.start(self.phone.currentData(), self.jar, self.version, options, self.pipeline())
        except ERRORS as error:
            self.stop()
            return self.stopped(str(error))
        self.power.setText("Stop")

    def stop(self):
        self.online = False
        self.session.stop()
        self.power.setText("Start")

    def pipeline(self):
        settings = self.settings
        return ffmpeg_args(self.device.currentData(), settings["output"], settings["flip_h"],
                           settings["flip_v"], settings["rotation"], settings["preview"])

    def changed(self, kind):
        self.read_controls()
        self.fill_controls()
        self.save()
        camera, _ = self.current()
        if kind == "zoom":  # the stock server can only set the zoom when the camera starts
            kind = "live" if camera and camera.caps else "camera"
        if kind == "live":
            self.push()
        else:
            self.restart |= kind == "camera"
            self.timer.start()

    def apply(self):
        restart, self.restart = self.restart, False
        if not self.session.running:
            return
        if restart:
            self.stream()
        else:
            self.session.set_pipeline(self.pipeline())

    def push(self):
        """Send the phone whatever changed since the last time."""
        if not self.online:
            return
        camera, mode = self.current()
        state = controls.wanted(self.settings, camera.caps, mode.fps, mode.high_speed, self.point)
        for setting, value in controls.changes(self.sent, state):
            if camera.caps:
                self.session.send(protocol.set_setting(setting, value))
            elif setting == protocol.TORCH:
                self.session.send(protocol.set_torch(value))
        self.sent = state

    def tap(self, x, y):
        """Focus where the preview was clicked."""
        camera, mode = self.current()
        if not (camera and camera.caps.get("focus_point") and not mode.high_speed):
            return
        settings = self.settings
        point = controls.camera_point(x, y, (mode.width, mode.height),
                                      tuple(map(int, settings["output"].split("x"))), settings["flip_h"],
                                      settings["flip_v"], settings["rotation"])
        if point is None:
            return
        self.point, settings["focus"] = point, "tap"
        self.sent.pop(protocol.FOCUS_POINT, None)  # the same spot again must start a new focus scan
        self.fill_controls()
        self.save()
        self.push()

    def toggle(self):
        if self.session.running:
            self.stop()
            self.status.setText("Stopped.")
        elif self.phone.currentData():
            self.start()
        else:
            self.refresh()

    def save(self):
        try:
            store.save(self.config_path, self.settings)
        except OSError as error:
            self.status.setText(f"Settings not saved: {error}")

    def went_live(self):
        self.counted = self.session.frames
        self.status.setText(self.live_text())
        self.online = True
        self.push()

    def live_text(self, rate=None):
        label = self.device.currentText().split("  (")[0]
        measured = "" if rate is None else f", {rate} fps from the phone"
        text = f'Live{measured}. In other apps choose the camera "{label}". Closing this window stops it.'
        return f"{text}\n{self.notice}" if self.notice else text

    def warned(self, message):
        print(f"camdeck: {message}")
        self.notice = message
        self.status.setText(self.live_text() if self.online else message)

    def show_rate(self):
        """Phones often deliver fewer frames than a mode promises, so show what really arrives."""
        rate, self.counted = self.session.frames - self.counted, self.session.frames
        if self.session.running and self.status.text().startswith("Live"):
            self.status.setText(self.live_text(rate))

    def stopped(self, message):
        self.online = False
        self.power.setText("Start")
        self.status.setText(message)

    def show_frame(self, data):
        image = QImage(data, *PREVIEW, PREVIEW[0] * 3, QImage.Format.Format_RGB888)
        self.preview.setPixmap(QPixmap.fromImage(image))

    def closeEvent(self, event):
        self.timer.stop()
        self.stop()
        event.accept()


def refill(combo, items, selected):
    """Replace a combo box's (text, value) items and select one of the values."""
    combo.clear()
    for text, value in items:
        combo.addItem(text, value)
    combo.setCurrentIndex(max(combo.findData(selected), 0 if items else -1))
