"""Find the scrcpy server and build the command lines that run it on the phone."""
import os
import re
import subprocess
from pathlib import Path

from camdeck import adb

STOCK_JARS = ("/usr/share/scrcpy/scrcpy-server", "/usr/local/share/scrcpy/scrcpy-server")
DEVICE_JAR = "/data/local/tmp/camdeck-server.jar"
BUILT = Path(__file__).resolve().parent.parent / "build" / "server"  # written by tools/build_server.py


def has_own_server(built=BUILT):
    return (built / "scrcpy-server").is_file() and (built / "version").is_file()


def locate(built=BUILT):
    """Return (jar path, version). The server refuses to start with any other version number.

    The CamDeck server is used when it was built, else the stock one, which has no manual controls.
    """
    if has_own_server(built):
        return str(built / "scrcpy-server"), (built / "version").read_text(encoding="utf-8").strip()
    jar = next((path for path in STOCK_JARS if os.path.isfile(path)), None)
    if not jar:
        raise RuntimeError("No server found. Build the CamDeck server (see the README) or install scrcpy.")
    output = subprocess.run(["scrcpy", "--version"], capture_output=True, text=True, timeout=10).stdout
    version = re.match(r"scrcpy (\S+)", output)
    if not version:
        raise RuntimeError("Could not read the version from `scrcpy --version`.")
    return jar, version.group(1)


def command(phone, version, options):
    return ["adb", "-s", phone, "shell", f"CLASSPATH={DEVICE_JAR}", "app_process", "/",
            "com.genymobile.scrcpy.Server", version, *options]


def stream_options(camera_id, mode, zoom, torch):
    """Server options for one camera stream. All values must come from the parsed camera list."""
    bit_rate = 12_000_000 if mode.width * mode.height <= 1920 * 1088 else 25_000_000
    options = ["tunnel_forward=true", "audio=false", "control=true", "cleanup=false", "power_on=false",
               "clipboard_autosync=false", "send_device_meta=false", "send_stream_meta=false",
               "video_source=camera", f"camera_id={camera_id}",
               f"camera_size={mode.width}x{mode.height}", f"camera_fps={mode.fps}",
               f"video_bit_rate={bit_rate}",
               # A key frame every second lets ffmpeg restart without restarting the camera.
               "video_codec_options=i-frame-interval:int=1"]
    if mode.high_speed:
        options.append("camera_high_speed=true")
    if zoom > 1:
        options.append(f"camera_zoom={zoom:.1f}")
    if torch:
        options.append("camera_torch=true")
    return options


def list_cameras(phone, jar, version):
    """Return the server's camera list as text."""
    adb.run("-s", phone, "push", jar, DEVICE_JAR)
    result = subprocess.run(command(phone, version, ["cleanup=false", "list_camera_sizes=true"]),
                            capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(f"Could not list the cameras: {(result.stdout + result.stderr).strip()[-600:]}")
    return result.stdout + result.stderr
