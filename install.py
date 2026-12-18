#!/usr/bin/env python3
"""Install CamDeck for the current user, or remove it with --uninstall.

System packages are installed with apt, dnf, pacman or zypper, which ask for confirmation themselves.
CamDeck itself goes into ~/.local.
"""
import argparse
import ctypes.util
import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
SYSTEM_PATH = os.pathsep.join([os.environ.get("PATH", ""), "/usr/sbin", "/sbin"])

# What must be present, and the package that brings it. Only the listed things are checked.
# The libraries are what PySide6 from PyPI needs; dnf and pacman use the distribution's PySide6.
PACKAGES = {
    "apt-get": {"adb": "adb", "ffmpeg": "ffmpeg", "setpriv": "util-linux", "module": "v4l2loopback-dkms",
                "venv": "python3-venv", "xcb-cursor": "libxcb-cursor0", "EGL": "libegl1", "GL": "libgl1",
                "xkbcommon": "libxkbcommon0", "fontconfig": "libfontconfig1", "dbus-1": "libdbus-1-3"},
    "dnf": {"adb": "android-tools", "ffmpeg": "ffmpeg-free", "h264": "openh264", "setpriv": "util-linux",
            "module": "akmod-v4l2loopback", "pyside": "python3-pyside6"},
    "pacman": {"adb": "android-tools", "ffmpeg": "ffmpeg", "setpriv": "util-linux", "module": "v4l2loopback-dkms",
               "pyside": "pyside6"},
    "zypper": {"adb": "android-tools", "ffmpeg": "ffmpeg", "setpriv": "util-linux",
               "module": "v4l2loopback-kmp-default", "xcb-cursor": "libxcb-cursor0", "EGL": "Mesa-libEGL1",
               "GL": "Mesa-libGL1", "xkbcommon": "libxkbcommon0", "fontconfig": "libfontconfig1", "dbus-1": "libdbus-1-3",
               "gthread-2.0": "libgthread-2_0-0"},
}
# (asking, unattended)
COMMANDS = {
    "apt-get": (["apt-get", "install"], ["apt-get", "install", "-y"]),
    "dnf": (["dnf", "install"], ["dnf", "install", "-y"]),
    "pacman": (["pacman", "-S", "--needed"], ["pacman", "-S", "--needed", "--noconfirm"]),
    "zypper": (["zypper", "install"], ["zypper", "--non-interactive", "install"]),
}
RPM_FUSION = ("sudo dnf install https://mirrors.rpmfusion.org/free/fedora/"
              "rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm")

MODPROBE_FOLDERS = tuple(map(Path, ("/etc/modprobe.d", "/run/modprobe.d", "/usr/lib/modprobe.d", "/lib/modprobe.d")))
BOOT_FOLDERS = tuple(map(Path, ("/etc/modules-load.d", "/run/modules-load.d", "/usr/lib/modules-load.d")))
OPTIONS_FILE, BOOT_FILE = Path("/etc/modprobe.d/camdeck.conf"), Path("/etc/modules-load.d/camdeck.conf")
CAMERA_FILES = {OPTIONS_FILE: "options v4l2loopback card_label=CamDeck exclusive_caps=1\n",
                BOOT_FILE: "v4l2loopback\n"}


def as_root(command, **options):
    prefix = [] if os.geteuid() == 0 else ["sudo"]
    return subprocess.run(prefix + command, **options).returncode


def installed(package):
    return subprocess.run(["rpm", "-q", package], capture_output=True).returncode == 0


def present(thing):
    if thing in ("adb", "ffmpeg", "setpriv"):
        return bool(shutil.which(thing))
    if thing == "module":
        modinfo = shutil.which("modinfo", path=SYSTEM_PATH)
        return bool(modinfo) and subprocess.run([modinfo, "v4l2loopback"], capture_output=True).returncode == 0
    if thing == "venv":
        return importlib.util.find_spec("ensurepip") is not None
    if thing == "h264":  # the full ffmpeg decodes it by itself, ffmpeg-free needs openh264
        return installed("ffmpeg") or installed("openh264")
    has_pyside = importlib.util.find_spec("PySide6") is not None
    if thing == "pyside":
        return has_pyside
    return has_pyside or ctypes.util.find_library(thing) is not None


def missing(manager, have=present, camera=True):
    """The packages to install with `manager`."""
    return [package for thing, package in PACKAGES[manager].items()
            if (camera or thing != "module") and not have(thing)]


def install_packages(unattended, camera):
    manager = next((name for name in PACKAGES if shutil.which(name)), None)
    if not manager:
        print("Unknown package manager. Install adb, ffmpeg, setpriv and v4l2loopback yourself.")
        return
    packages = missing(manager, camera=camera)
    if manager == "dnf" and "akmod-v4l2loopback" in packages and not installed("rpmfusion-free-release"):
        packages.remove("akmod-v4l2loopback")
        print(f"The virtual camera module comes from RPM Fusion. Enable it and run this again:\n  {RPM_FUSION}")
    if not packages:
        return
    command = COMMANDS[manager][unattended] + packages
    print(f"Installing system packages: {shlex.join(command)}")
    if as_root(command):
        raise SystemExit("The package installation failed, see above.")
    if manager == "pacman" and "v4l2loopback-dkms" in packages:
        print("v4l2loopback-dkms is built for your kernel only if its headers package is installed.")


def camera_settings(folders=MODPROBE_FOLDERS):
    """The first file that already sets v4l2loopback options, or None."""
    for folder in folders:
        for path in sorted(folder.glob("*.conf")):
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            if any(line.split()[:2] == ["options", "v4l2loopback"] for line in lines):
                return path
    return None


def loaded_at_boot(folders=BOOT_FOLDERS):
    return any("v4l2loopback" in path.read_text(encoding="utf-8", errors="replace").split()
               for folder in folders for path in folder.glob("*.conf"))


def set_up_camera():
    """Create the virtual camera at every boot, without touching settings the user already has."""
    existing = camera_settings()
    if existing:
        print(f"Keeping your v4l2loopback settings in {existing}.")
    wanted = ([] if existing else [OPTIONS_FILE]) + ([] if loaded_at_boot() else [BOOT_FILE])
    for path in wanted:
        print(f"Writing {path}")
        if as_root(["tee", str(path)], input=CAMERA_FILES[path], text=True, stdout=subprocess.DEVNULL):
            raise SystemExit(f"Could not write {path}.")
    if not Path("/sys/module/v4l2loopback").exists():
        if as_root([shutil.which("modprobe", path=SYSTEM_PATH) or "modprobe", "v4l2loopback"]):
            print("The module did not load. Reboot and try again; with Secure Boot on it must also be signed.")


def folders():
    """(application folder, launcher, menu entry) of the current user."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return data / "camdeck", Path.home() / ".local" / "bin" / "camdeck", data / "applications" / "camdeck.desktop"


def copy_application(source, app, launcher, entry):
    """Copy the program, then write the `camdeck` command and the menu entry that start it."""
    code = app / "app"
    shutil.rmtree(code, ignore_errors=True)
    shutil.copytree(source / "camdeck", code / "camdeck", ignore=shutil.ignore_patterns("__pycache__"))
    if (source / "build" / "server" / "scrcpy-server").is_file():
        shutil.copytree(source / "build" / "server", code / "build" / "server",
                        ignore=shutil.ignore_patterns("classes*", "gen"))
    else:
        print("No CamDeck server here, so there are no manual controls and scrcpy must be installed.\n"
              "Use a release archive, or build the server first (see the README).")
    start = code / "start.py"
    start.write_text("import sys\n\nfrom camdeck.__main__ import main\n\nsys.exit(main())\n", encoding="utf-8")
    launcher.parent.mkdir(parents=True, exist_ok=True)
    python = app / "venv" / "bin" / "python"
    launcher.write_text(f'#!/bin/sh\nexec {shlex.join([str(python), str(start)])} "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("[Desktop Entry]\n"
                     "Type=Application\n"
                     "Name=CamDeck\n"
                     "Comment=Use an Android phone as a webcam\n"
                     f'Exec="{launcher}"\n'
                     f"Icon={code / 'camdeck' / 'icon.svg'}\n"
                     "Categories=AudioVideo;Video;\n", encoding="utf-8")


def make_environment(app):
    """A virtual environment that sees the system PySide6, with PySide6 from PyPI if there is none."""
    venv = app / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", venv], check=True)
    python = venv / "bin" / "python"
    if subprocess.run([python, "-c", "import PySide6.QtNetwork, PySide6.QtWidgets"], capture_output=True).returncode:
        print("Downloading PySide6 (about 100 MB) ...")
        subprocess.run([python, "-m", "pip", "install", "--quiet", "PySide6-Essentials"], check=True)


def uninstall():
    app, launcher, entry = folders()
    for path in (launcher, entry):
        path.unlink(missing_ok=True)
    for path in (app / "app", app / "venv"):
        shutil.rmtree(path, ignore_errors=True)
    if app.is_dir() and not any(app.iterdir()):
        app.rmdir()
    ours = [path for path, content in CAMERA_FILES.items()
            if path.is_file() and path.read_text(encoding="utf-8") == content]
    if ours:
        print(f"Removing the virtual camera settings: {', '.join(map(str, ours))}")
        as_root(["rm", *map(str, ours)])
    print("CamDeck is removed. Your settings stay in ~/.config/camdeck.")


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Install CamDeck for the current user.")
    parser.add_argument("--uninstall", action="store_true", help="remove CamDeck")
    parser.add_argument("--yes", action="store_true", help="do not ask before installing packages")
    parser.add_argument("--no-camera", action="store_true", help="do not set up v4l2loopback")
    options = parser.parse_args(arguments)
    if os.environ.get("SUDO_USER"):
        raise SystemExit("Run this as your own user, without sudo. It asks for the password when it needs it.")
    if options.uninstall:
        uninstall()
        return 0
    if sys.version_info < (3, 10):
        raise SystemExit("CamDeck needs Python 3.10 or newer.")
    install_packages(options.yes, not options.no_camera)
    if not options.no_camera:
        set_up_camera()
    app, launcher, entry = folders()
    make_environment(app)
    copy_application(SOURCE, app, launcher, entry)
    command = "camdeck" if str(launcher.parent) in os.environ.get("PATH", "").split(os.pathsep) else str(launcher)
    print(f"Installed. Start CamDeck from the application menu or with: {command}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
