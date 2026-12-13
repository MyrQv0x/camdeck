"""Cameras and capture modes, parsed from the server's camera list."""
import json
import re
from dataclasses import dataclass

# shortcut: larger frames were rejected by the tested hardware encoder; probe the encoder to offer more.
MAX_WIDTH, MAX_HEIGHT = 3840, 2448
# Phones list dozens of sizes; offer the usual ones plus each camera's largest.
COMMON = {(3840, 2160), (2560, 1440), (1920, 1080), (1280, 720),
          (3264, 2448), (1920, 1440), (1440, 1080), (640, 480)}

CAMERA = re.compile(r"--camera-id=(\S+)\s+\((\w+), (\d+x\d+)")
FPS = re.compile(r"fps=\{([\d, ]+)\}")
ZOOM = re.compile(r"zoom-range=\[[\d.]+, ([\d.]+)\]")
SIZE = re.compile(r"\s+- (\d+)x(\d+)")
CAPS = re.compile(r"\s+caps=(\{.*\})\s*$")  # printed by the CamDeck server only


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    fps: int
    high_speed: bool = False

    @property
    def key(self):
        return f"{self.width}x{self.height}@{self.fps}"

    @property
    def label(self):
        ratio = next((f"{a}:{b}" for a, b in ((16, 9), (4, 3), (1, 1))
                      if self.width * b == self.height * a), "other")
        note = ", high speed" if self.high_speed else ""
        return f"{self.width}x{self.height}  ({ratio})  {self.fps} fps{note}"


@dataclass
class Camera:
    id: str
    facing: str
    sensor: str
    max_zoom: float
    modes: list
    caps: dict  # what the manual controls may use; empty with a stock server

    @property
    def label(self):
        return f"{self.facing.capitalize()} camera {self.id} ({self.sensor})"


def build_modes(rates, sizes, fast_sizes):
    """Turn the listed sizes and frame rates into the modes worth offering."""
    usable = [(w, h) for w, h in sizes if w <= MAX_WIDTH and h <= MAX_HEIGHT]
    largest = max(usable, key=lambda size: size[0] * size[1], default=None)
    kept = [size for size in usable if size in COMMON or size == largest]
    kept.sort(key=lambda size: (size[0] * 9 != size[1] * 16, -size[0] * size[1]))
    base = 30 if 30 in rates or not rates else max(rates)
    modes = [Mode(w, h, base) for w, h in kept]
    if 60 in rates:
        modes += [Mode(w, h, 60) for w, h in kept if w <= 1920 and h <= 1080]
    for (w, h), fast_rates in fast_sizes:
        if w > 1920 or h > 1080:
            continue
        modes += [Mode(w, h, rate, high_speed=True) for rate in fast_rates]
    unique = {}
    for mode in modes:
        unique.setdefault(mode.key, mode)  # a normal mode wins over a high speed one
    return list(unique.values())


def parse_cameras(text):
    """Return {camera id: Camera} from the output of list_camera_sizes."""
    found, current, fast = [], None, False
    for line in text.splitlines():
        head = CAMERA.search(line)
        if head:
            rates, zoom = FPS.search(line), ZOOM.search(line)
            current = {"id": head.group(1), "facing": head.group(2), "sensor": head.group(3),
                       "zoom": float(zoom.group(1)) if zoom else 1.0,
                       "rates": [int(r) for r in rates.group(1).split(",")] if rates else [],
                       "sizes": [], "fast": [], "caps": {}}
            found.append(current)
            fast = False
            continue
        caps = CAPS.match(line)
        if caps and current:
            current["caps"] = json.loads(caps.group(1))
            continue
        if "High speed capture" in line:
            fast = True
        size = SIZE.match(line)
        if not (current and size):
            continue
        dimensions = int(size.group(1)), int(size.group(2))
        if fast:
            rates = FPS.search(line)
            if rates:
                current["fast"].append((dimensions, [int(r) for r in rates.group(1).split(",")]))
        else:
            current["sizes"].append(dimensions)
    cameras = {}
    for item in found:
        modes = build_modes(item["rates"], item["sizes"], item["fast"])
        if modes:
            cameras[item["id"]] = Camera(item["id"], item["facing"], item["sensor"], item["zoom"], modes, item["caps"])
    return cameras
