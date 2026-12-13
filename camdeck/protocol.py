"""The scrcpy server's wire format, as far as CamDeck uses it."""
import struct

HEADER = struct.Struct(">QI")  # pts and flags, payload size
CONFIG = 1 << 62
KEYFRAME = 1 << 61
MAX_PACKET = 32 * 1024 * 1024
SET_TORCH = 18  # understood by every scrcpy server
SET_SETTING = 100  # CamDeck server only
UNSET = -(1 << 63)  # back to the camera's own choice

# Setting ids, shared with CameraControls.java
(FOCUS_DISTANCE, FOCUS_POINT, EXPOSURE_TIME, ISO, EV, AE_LOCK, AWB_MODE, AWB_LOCK, RED_GAIN, BLUE_GAIN,
 ANTIBANDING, OIS, STABILIZATION, NOISE_REDUCTION, EDGE, ZOOM, TORCH) = range(1, 18)


def set_torch(on):
    return struct.pack(">BB", SET_TORCH, bool(on))


def set_setting(setting, value):
    return struct.pack(">BBq", SET_SETTING, setting, value)


class Packets:
    """Split the server's byte stream into packets."""

    def __init__(self):
        self._buffer = bytearray()

    def feed(self, data):
        """Yield (is_config, is_keyframe, payload) for every complete packet."""
        self._buffer += data
        while len(self._buffer) >= HEADER.size:
            flags, size = HEADER.unpack_from(self._buffer)
            if size > MAX_PACKET:
                raise ValueError(f"Packet of {size} bytes: the video stream is out of sync.")
            end = HEADER.size + size
            if len(self._buffer) < end:
                return
            payload = bytes(self._buffer[HEADER.size:end])
            del self._buffer[:end]
            yield bool(flags & CONFIG), bool(flags & KEYFRAME), payload


class Gate:
    """A decoder can only start at a key frame, preceded by the codec configuration."""

    def __init__(self):
        self.config = b""
        self.open = False

    def close(self):
        self.open = False

    def push(self, is_config, is_keyframe, payload):
        """Return the bytes the decoder should get for this packet."""
        if is_config:
            self.config = payload
            self.open = False
            return b""
        if self.open:
            return payload
        if not is_keyframe:
            return b""
        self.open = True
        return self.config + payload
