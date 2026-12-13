"""Find the v4l2loopback devices."""
from pathlib import Path

ROOT = Path("/sys/devices/virtual/video4linux")


def devices(root=ROOT):
    """Return [(device path, label)]."""
    return [(f"/dev/{entry.name}", (entry / "name").read_text(encoding="utf-8").strip())
            for entry in sorted(root.glob("video*"))]


def choose(found, saved):
    """Pick the saved device, else the one labelled CamDeck, else the first one."""
    paths = [path for path, _ in found]
    if saved in paths:
        return saved
    return next((path for path, label in found if label == "CamDeck"), paths[0] if paths else "")
