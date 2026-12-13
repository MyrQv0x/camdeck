#!/usr/bin/env python3
"""Install what tools/build_server.py needs: JDK 17 and two Android SDK packages.

Run it in a terminal: it may ask for your password and asks you to accept Google's licences.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from build_server import BUILD_TOOLS, PLATFORM, java_home, sdk_dir

TOOLS_ZIP = "commandlinetools-linux-17093898_latest.zip"
TOOLS_SHA1 = "004febf4fc1c08a429c3a8bb9811ce5b48c69652"


def install_command_line_tools(target):
    with tempfile.TemporaryDirectory() as work:
        archive = Path(work) / TOOLS_ZIP
        print(f"Downloading {TOOLS_ZIP} ...")
        urllib.request.urlretrieve(f"https://dl.google.com/android/repository/{TOOLS_ZIP}", archive)
        if hashlib.sha1(archive.read_bytes()).hexdigest() != TOOLS_SHA1:
            raise SystemExit("The download does not match its checksum.")
        with zipfile.ZipFile(archive) as content:
            for entry in content.infolist():
                path = content.extract(entry, work)
                if entry.external_attr >> 16:  # zipfile drops the executable bit
                    os.chmod(path, entry.external_attr >> 16)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(Path(work) / "cmdline-tools", target)


def main():
    if not java_home():
        if not shutil.which("pacman"):
            raise SystemExit("Install JDK 17, set JAVA_HOME and run this again.")
        subprocess.run(["sudo", "pacman", "-S", "--needed", "jdk17-openjdk"], check=True)
    sdk = sdk_dir()
    manager = sdk / "cmdline-tools" / "latest" / "bin" / "sdkmanager"
    if not manager.is_file():
        install_command_line_tools(sdk / "cmdline-tools" / "latest")
    subprocess.run([manager, f"platforms;android-{PLATFORM}", f"build-tools;{BUILD_TOOLS}"], check=True,
                   env=dict(os.environ, JAVA_HOME=str(java_home())))
    print("Done. Now run: python3 tools/build_server.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
