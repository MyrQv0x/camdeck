"""One running stream: server on the phone, sockets on the PC, ffmpeg into the virtual camera."""
import secrets

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QHostAddress, QTcpSocket

from camdeck import adb, protocol, server
from camdeck.pipeline import PREVIEW

FRAME_BYTES = PREVIEW[0] * PREVIEW[1] * 3
# If ffmpeg falls this far behind, drop video until the next key frame instead of adding delay.
BACKLOG = 8 * 1024 * 1024
CONNECT_ATTEMPTS = 100  # 100 ms apart
MEASURED = "[server] INFO: measured="  # CamDeck server only: exposure ns, ISO, red and blue gain x 1000


def process(program, args):
    child = QProcess()
    # setpriv: the child must not keep running if CamDeck is killed.
    child.setProgram("setpriv")
    child.setArguments(["--pdeathsig", "TERM", program, *args])
    return child


def end(child, grace=1000):
    """Close the input, wait `grace` ms for the process to exit on its own, then stop it."""
    if not child:
        return
    child.closeWriteChannel()  # ffmpeg waiting for input ignores SIGTERM
    if not child.waitForFinished(grace):
        child.terminate()
        if not child.waitForFinished(2000):
            child.kill()
            child.waitForFinished(2000)


class Session(QObject):
    live = Signal()
    failed = Signal(str, bool)  # the reason, and whether reconnecting to the phone could help
    frame = Signal(bytes)  # one raw RGB preview frame
    warning = Signal(str)  # the server reported a problem but keeps running

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = self.video = self.control = self.ffmpeg = None
        self.phone = self.port = None
        self.pipeline = []
        self.log = self.partial = ""  # server output: its tail, and an unfinished line
        self.frames = 0  # video frames handed to ffmpeg, for the frame rate readout
        self.measured = None  # what the camera does now, as four ints

    @property
    def running(self):
        return self.server is not None

    def start(self, phone, version, options, pipeline):
        """Start the server, which server.list_cameras has already pushed to the phone."""
        self.stop()
        self.phone, self.pipeline = phone, pipeline
        self.packets, self.gate = protocol.Packets(), protocol.Gate()
        self.log, self.partial, self.attempts, self.handshaken, self.announced = "", "", 0, False, False
        self.measured = None
        # A random id keeps this session apart from a scrcpy window running at the same time.
        scid = secrets.randbelow(0x7FFFFFFE) + 1
        self.port = int(adb.run("-s", phone, "forward", "tcp:0", f"localabstract:scrcpy_{scid:08x}"))
        command = server.command(phone, version, [f"scid={scid:08x}", *options])
        child = self.server = process(command[0], command[1:])
        child.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        child.readyReadStandardOutput.connect(lambda: self._read_log(child))
        child.finished.connect(lambda *_: child is self.server and self._fail("The camera stopped."))
        child.start()
        self._connect()

    def set_pipeline(self, pipeline):
        """Restart only ffmpeg, so the camera keeps running."""
        self.pipeline = pipeline
        if self.handshaken and self.running:
            old, self.ffmpeg = self.ffmpeg, None
            end(old)
            self._start_ffmpeg()

    def send(self, message):
        if self.control:
            self.control.write(message)

    def stop(self):
        ffmpeg, self.ffmpeg = self.ffmpeg, None
        sockets, self.video, self.control = (self.video, self.control), None, None
        child, self.server = self.server, None
        port, self.port = self.port, None
        end(ffmpeg)
        for socket in sockets:
            if socket:
                socket.abort()
                socket.deleteLater()
        end(child)  # the server exits by itself once its sockets close
        if port:
            try:
                adb.run("-s", self.phone, "forward", "--remove", f"tcp:{port}")
            except (RuntimeError, OSError) as error:
                # Expected when the phone was unplugged; the forward is gone with it.
                print(f"camdeck: {error}")

    def _fail(self, message, reconnect=True):
        if self.server:
            self._read_log(self.server)
        log = self.log + self.partial
        self.stop()
        self.failed.emit(f"{message}\n{log.strip()[-600:]}".strip(), reconnect)

    def _read_log(self, child):
        if child is self.server:
            text = bytes(child.readAllStandardOutput()).decode(errors="replace")
            *lines, self.partial = (self.partial + text).split("\n")
            for line in lines:
                if self._read_measured(line):
                    continue  # frequent, so kept out of the log that error messages quote
                self.log = (self.log + line + "\n")[-2000:]
                if line.startswith(("[server] ERROR:", "[server] WARN:")):
                    self.warning.emit(line)

    def _read_measured(self, line):
        if not line.startswith(MEASURED):
            return False
        try:
            values = tuple(int(value) for value in line[len(MEASURED):].split())
        except ValueError:
            return False  # stays in the log
        if len(values) != 4:
            return False
        self.measured = values
        return True

    def _connect(self):
        socket = self.video = QTcpSocket(self)
        socket.readyRead.connect(lambda: self._read_video(socket))
        socket.stateChanged.connect(lambda state: self._video_state(socket, state))
        socket.connectToHost(QHostAddress.SpecialAddress.LocalHost, self.port)

    def _video_state(self, socket, state):
        if socket is not self.video or state != QAbstractSocket.SocketState.UnconnectedState:
            return
        # adb accepts the connection before the server listens, then closes it: try again.
        if self.handshaken:
            self._fail("The video connection closed.")
        elif self.attempts < CONNECT_ATTEMPTS:
            self.attempts += 1
            QTimer.singleShot(100, lambda: self._reconnect(socket))
        else:
            self._fail("The phone did not answer.")

    def _reconnect(self, socket):
        if socket is self.video:
            socket.deleteLater()
            self._connect()

    def _read_video(self, socket):
        if socket is not self.video:
            return
        data = bytes(socket.readAll())
        if not self.handshaken:
            if not data:
                return
            self.handshaken, data = True, data[1:]  # the first byte only confirms the connection
            control = self.control = QTcpSocket(self)
            control.readyRead.connect(control.readAll)  # nothing from the phone is used
            control.connectToHost(QHostAddress.SpecialAddress.LocalHost, self.port)
            self._start_ffmpeg()
        try:
            for packet in self.packets.feed(data):
                self._forward(*packet)
        except ValueError as error:
            self._fail(str(error))

    def _forward(self, is_config, is_keyframe, payload):
        data = self.gate.push(is_config, is_keyframe, payload)
        if not data:
            return
        if self.ffmpeg is None or self.ffmpeg.bytesToWrite() > BACKLOG:
            self.gate.close()
            return
        self.ffmpeg.write(data)
        self.frames += 1
        if not self.announced:
            self.announced = True
            self.live.emit()

    def _start_ffmpeg(self):
        self.gate.close()
        child = self.ffmpeg = process("ffmpeg", self.pipeline)
        buffer = bytearray()

        def read():
            if child is not self.ffmpeg:
                return
            buffer.extend(bytes(child.readAllStandardOutput()))
            count = len(buffer) // FRAME_BYTES
            if count:
                self.frame.emit(bytes(buffer[(count - 1) * FRAME_BYTES:count * FRAME_BYTES]))
                del buffer[:count * FRAME_BYTES]

        def finished():
            if child is self.ffmpeg:
                error = bytes(child.readAllStandardError()).decode(errors="replace").strip()[-600:]
                self.ffmpeg = None
                self._fail(f"Writing to the virtual camera stopped.\n{error}", reconnect=False)

        child.readyReadStandardOutput.connect(read)
        child.finished.connect(lambda *_: finished())
        child.start()
