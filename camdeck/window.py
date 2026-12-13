"""The CamDeck window."""
import subprocess

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from camdeck import adb, loopback, protocol, server, settings as store
from camdeck.cameras import parse_cameras
from camdeck.pipeline import OUTPUTS, PREVIEW, ROTATIONS, ffmpeg_args
from camdeck.session import Session

ERRORS = (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired)


class Window(QWidget):
    def __init__(self, config_path):
        super().__init__()
        self.setWindowTitle("CamDeck")
        self.config_path = config_path
        self.settings, warning = store.load(config_path)
        self.cameras, self.jar, self.version = {}, None, None
        self.restart = False
        self.session = Session(self)
        self.session.live.connect(self.went_live)
        self.session.failed.connect(self.stopped)
        self.session.frame.connect(self.show_frame)

        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(*PREVIEW)
        self.phone, refresh = QComboBox(), QPushButton("Refresh")
        self.camera, self.mode = QComboBox(), QComboBox()
        self.zoom = QDoubleSpinBox(minimum=1.0, singleStep=0.5, decimals=1, suffix="x")
        self.torch = QCheckBox("Torch")
        self.flip_h, self.flip_v = QCheckBox("Mirror"), QCheckBox("Upside down")
        self.rotation, self.output, self.device = QComboBox(), QComboBox(), QComboBox()
        for angle in ROTATIONS:
            self.rotation.addItem(f"{angle}°", angle)
        self.output.addItems(OUTPUTS)
        self.show_preview = QCheckBox("Show preview")
        self.power = QPushButton("Start")
        self.status = QLabel(wordWrap=True)
        self.status.setMaximumWidth(PREVIEW[0])

        phones = QHBoxLayout()
        phones.addWidget(self.phone, 1)
        phones.addWidget(refresh)
        form = QFormLayout()
        form.addRow("Phone", phones)
        form.addRow("Camera", self.camera)
        form.addRow("Resolution", self.mode)
        form.addRow("Zoom", self.zoom)
        form.addRow("", self.torch)
        form.addRow("", self.flip_h)
        form.addRow("", self.flip_v)
        form.addRow("Rotate", self.rotation)
        form.addRow("Virtual camera", self.device)
        form.addRow("Output size (apps must reopen)", self.output)
        form.addRow("", self.show_preview)
        layout = QVBoxLayout(self)
        layout.addWidget(self.preview)
        layout.addLayout(form)
        layout.addWidget(self.status)
        layout.addWidget(self.power)

        self.fill_devices()
        self.fill_controls()
        self.timer = QTimer(self, singleShot=True, interval=400)
        self.timer.timeout.connect(self.apply)
        # True: the camera on the phone must restart. False: only ffmpeg.
        for signal, restart in ((self.camera.currentIndexChanged, True), (self.mode.currentIndexChanged, True),
                                (self.zoom.valueChanged, True), (self.flip_h.toggled, False),
                                (self.flip_v.toggled, False), (self.rotation.currentIndexChanged, False),
                                (self.output.currentIndexChanged, False),
                                (self.device.currentIndexChanged, False), (self.show_preview.toggled, False)):
            signal.connect(lambda *_, value=restart: self.changed(value))
        self.torch.toggled.connect(self.toggle_torch)
        self.phone.currentIndexChanged.connect(lambda *_: self.start())
        refresh.clicked.connect(self.refresh)
        self.power.clicked.connect(self.toggle)
        self.status.setText(warning or "Looking for the phone...")
        QTimer.singleShot(50, self.refresh)
        self.counted = 0
        meter = QTimer(self, interval=1000)
        meter.timeout.connect(self.show_rate)
        meter.start()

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
        controls = (self.camera, self.mode, self.zoom, self.torch, self.flip_h, self.flip_v,
                    self.rotation, self.output, self.show_preview)
        for control in controls:
            control.blockSignals(True)
        settings = self.settings
        if self.cameras:
            camera, _ = store.resolve(settings, self.cameras)
            self.camera.clear()
            for key, item in self.cameras.items():
                self.camera.addItem(item.label, key)
            self.camera.setCurrentIndex(self.camera.findData(settings["camera"]))
            self.mode.clear()
            for mode in camera.modes:
                self.mode.addItem(mode.label, mode.key)
            self.mode.setCurrentIndex(self.mode.findData(settings["mode"]))
            self.zoom.setMaximum(camera.max_zoom)
            self.zoom.setValue(settings["zoom"])
        for control in (self.camera, self.mode, self.zoom):
            control.setEnabled(bool(self.cameras))
        self.torch.setEnabled(bool(self.cameras) and self.cameras[settings["camera"]].facing != "front")
        self.torch.setChecked(settings["torch"])
        self.flip_h.setChecked(settings["flip_h"])
        self.flip_v.setChecked(settings["flip_v"])
        self.rotation.setCurrentIndex(self.rotation.findData(settings["rotation"]))
        self.output.setCurrentText(settings["output"])
        self.show_preview.setChecked(settings["preview"])
        self.preview.setVisible(settings["preview"])
        for control in controls:
            control.blockSignals(False)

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
        camera, mode = store.resolve(self.settings, self.cameras)
        options = server.stream_options(camera.id, mode, self.settings["zoom"], self.settings["torch"])
        self.status.setText("Starting camera...")
        try:
            self.session.start(self.phone.currentData(), self.jar, self.version, options, self.pipeline())
        except ERRORS as error:
            self.stop()
            return self.stopped(str(error))
        self.power.setText("Stop")

    def stop(self):
        self.session.stop()
        self.power.setText("Start")

    def pipeline(self):
        settings = self.settings
        return ffmpeg_args(self.device.currentData(), settings["output"], settings["flip_h"],
                           settings["flip_v"], settings["rotation"], settings["preview"])

    def changed(self, restart):
        if self.cameras:
            self.settings.update(camera=self.camera.currentData(), mode=self.mode.currentData(),
                                 zoom=self.zoom.value())
        self.settings.update(flip_h=self.flip_h.isChecked(), flip_v=self.flip_v.isChecked(),
                             rotation=self.rotation.currentData(), output=self.output.currentText(),
                             device=self.device.currentData(), preview=self.show_preview.isChecked())
        self.fill_controls()
        self.save()
        self.restart |= restart
        self.timer.start()

    def apply(self):
        restart, self.restart = self.restart, False
        if not self.session.running:
            return
        if restart:
            self.stream()
        else:
            self.session.set_pipeline(self.pipeline())

    def toggle_torch(self, on):
        self.settings["torch"] = on
        self.save()
        self.session.send(protocol.set_torch(on))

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

    def live_text(self, rate=None):
        label = self.device.currentText().split("  (")[0]
        measured = "" if rate is None else f", {rate} fps from the phone"
        return f'Live{measured}. In other apps choose the camera "{label}". Closing this window stops it.'

    def show_rate(self):
        """Phones often deliver fewer frames than a mode promises, so show what really arrives."""
        rate, self.counted = self.session.frames - self.counted, self.session.frames
        if self.session.running and self.status.text().startswith("Live"):
            self.status.setText(self.live_text(rate))

    def stopped(self, message):
        self.power.setText("Start")
        self.status.setText(message)

    def show_frame(self, data):
        image = QImage(data, *PREVIEW, PREVIEW[0] * 3, QImage.Format.Format_RGB888)
        self.preview.setPixmap(QPixmap.fromImage(image))

    def closeEvent(self, event):
        self.timer.stop()
        self.stop()
        event.accept()
