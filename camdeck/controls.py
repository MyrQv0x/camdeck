"""The manual camera controls: their names, what to send, and where a click on the preview lands."""
from camdeck import protocol

# (settings key, label, {Android mode number: name}); the server says which of them a camera supports.
CHOICES = {
    "antibanding": ("Anti-banding", {0: "Off", 1: "50 Hz", 2: "60 Hz", 3: "Auto"}),
    "ois": ("Optical stabilization", {0: "Off", 1: "On"}),
    "stabilization": ("Video stabilization", {0: "Off", 1: "On"}),
    "noise_reduction": ("Noise reduction", {0: "Off", 1: "Fast", 2: "High quality", 3: "Minimal",
                                            4: "Zero shutter lag"}),
    "edge": ("Sharpening", {0: "Off", 1: "Fast", 2: "High quality", 3: "Zero shutter lag"}),
}
SETTING_IDS = {"antibanding": protocol.ANTIBANDING, "ois": protocol.OIS,
               "stabilization": protocol.STABILIZATION, "noise_reduction": protocol.NOISE_REDUCTION,
               "edge": protocol.EDGE}
WHITE_BALANCE = {1: "Auto", 2: "Incandescent", 3: "Fluorescent", 4: "Warm fluorescent", 5: "Daylight",
                 6: "Cloudy", 7: "Twilight", 8: "Shade"}
CAMERA_DEFAULT, MANUAL_GAINS = -2, -1
GAINS = (0.5, 4.0)  # what the manual red and blue gains may be
SHUTTER = (8000, 4000, 2000, 1000, 500, 250, 125, 100, 60, 50, 30, 25, 15, 8, 4, 2, 1)  # 1/x s


def clamp(value, limits):
    return min(max(value, limits[0]), limits[1])


def shutter_times(caps, fps):
    """Exposure times in ns that the camera allows and that do not lower the frame rate."""
    if "exposure" not in caps:
        return []
    low, high = caps["exposure"]
    longest = min(high, 1_000_000_000 // fps)
    times = [round(1_000_000_000 / speed) for speed in SHUTTER]
    return [time for time in times if low <= time <= longest]


def exposure_like(measured, caps, fps):
    """Manual shutter and ISO with the measured exposure, as far as the limits allow, or {} if unknown."""
    exposure, iso = measured[:2]
    times = shutter_times(caps, fps)
    if not times or "iso" not in caps or exposure <= 0 or iso <= 0:
        return {}
    shutter = min(times, key=lambda time: abs(time - exposure))
    return {"shutter": shutter, "iso": clamp(round(iso * exposure / shutter), caps["iso"])}


def gains_like(measured):
    """Manual gains that keep the measured white balance, or {} if unknown."""
    red, blue = measured[2:]
    if red <= 0 or blue <= 0:
        return {}
    return {"red_gain": clamp(round(red / 1000, 2), GAINS), "blue_gain": clamp(round(blue / 1000, 2), GAINS)}


def wanted(settings, caps, fps, high_speed, point=None):
    """Return {setting id: value} for everything that should differ from the camera's own choice."""
    state = {protocol.ZOOM: round(settings["zoom"] * 1000), protocol.TORCH: int(settings["torch"])}
    if high_speed or not caps:
        return state  # high speed sessions reject manual settings
    if settings["focus"] == "manual" and caps.get("focus_max", 0) > 0:
        state[protocol.FOCUS_DISTANCE] = round(clamp(settings["focus_distance"], (0, 1)) * caps["focus_max"] * 1000)
    elif settings["focus"] == "tap" and caps.get("focus_point") and point:
        x, y = (round(clamp(value, (0, 1)) * 65535) for value in point)
        state[protocol.FOCUS_POINT] = x << 16 | y
    times = shutter_times(caps, fps)
    if settings["manual_exposure"] and times and "iso" in caps:
        state[protocol.EXPOSURE_TIME] = min(times, key=lambda time: abs(time - settings["shutter"]))
        state[protocol.ISO] = clamp(settings["iso"], caps["iso"])
    elif settings["ev"] and "ev" in caps:
        state[protocol.EV] = clamp(settings["ev"], caps["ev"])
    if settings["ae_lock"] and caps.get("ae_lock"):
        state[protocol.AE_LOCK] = 1
    if settings["awb"] == MANUAL_GAINS and caps.get("manual_wb"):
        state[protocol.RED_GAIN] = round(settings["red_gain"] * 1000)
        state[protocol.BLUE_GAIN] = round(settings["blue_gain"] * 1000)
    elif settings["awb"] in WHITE_BALANCE and settings["awb"] in caps.get("awb", []):
        state[protocol.AWB_MODE] = settings["awb"]
    if settings["awb_lock"] and caps.get("awb_lock"):
        state[protocol.AWB_LOCK] = 1
    for key, setting in SETTING_IDS.items():
        if settings[key] in caps.get(key, []):
            state[setting] = settings[key]
    return state


def changes(previous, current):
    """The (id, value) pairs that turn the previous state into the current one, removals first."""
    removed = [(setting, protocol.UNSET) for setting in previous if setting not in current]
    return removed + [(setting, value) for setting, value in current.items() if previous.get(setting) != value]


def camera_point(x, y, source, output, flip_h, flip_v, rotation):
    """Map a point of the output picture (0..1) back to the camera picture, or None on the black bars."""
    width, height = source
    if rotation in (90, 270):
        width, height = height, width
    ratio = (width / height) / (output[0] / output[1])
    wide, tall = min(1.0, ratio), min(1.0, 1 / ratio)
    u, v = (x - (1 - wide) / 2) / wide, (y - (1 - tall) / 2) / tall
    if not (0 <= u <= 1 and 0 <= v <= 1):
        return None
    # Undo the ffmpeg filters in reverse order: rotation first, then the flips.
    if rotation == 90:
        u, v = v, 1 - u
    elif rotation == 180:
        u, v = 1 - u, 1 - v
    elif rotation == 270:
        u, v = 1 - v, u
    return (1 - u if flip_h else u), (1 - v if flip_v else v)
