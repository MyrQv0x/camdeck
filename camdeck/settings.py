"""Load and save the user's choices."""
import json
import os
from pathlib import Path

from camdeck.pipeline import OUTPUTS, ROTATIONS

DEFAULTS = {"phone": "", "camera": "0", "mode": "1920x1080@30", "zoom": 1.0, "torch": False,
            "flip_h": False, "flip_v": False, "rotation": 0, "output": "1920x1080", "device": "",
            "preview": True}


def default_path():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "camdeck" / "settings.json"


def load(path):
    """Return (settings, warning). Unknown keys and wrong types fall back to the defaults."""
    settings = dict(DEFAULTS)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError("not a JSON object")
    except FileNotFoundError:
        return settings, ""
    except (OSError, ValueError) as error:
        return settings, f"Saved settings are unreadable, using defaults: {error}"
    for key, default in DEFAULTS.items():
        value = saved.get(key)
        wanted = (int, float) if type(default) is float else (type(default),)
        if type(value) in wanted:
            settings[key] = value
    if settings["rotation"] not in ROTATIONS:
        settings["rotation"] = 0
    if settings["output"] not in OUTPUTS:
        settings["output"] = DEFAULTS["output"]
    return settings, ""


def save(path, settings):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def resolve(settings, cameras):
    """Adjust the settings to what the phone really offers and return (camera, mode)."""
    if settings["camera"] not in cameras:
        settings["camera"] = next(iter(cameras))
    camera = cameras[settings["camera"]]
    modes = {mode.key: mode for mode in camera.modes}
    if settings["mode"] not in modes:
        settings["mode"] = DEFAULTS["mode"] if DEFAULTS["mode"] in modes else camera.modes[0].key
    settings["zoom"] = min(max(float(settings["zoom"]), 1.0), camera.max_zoom)
    if camera.facing == "front":
        settings["torch"] = False
    return camera, modes[settings["mode"]]
