#!/usr/bin/env python3
"""Build the CamDeck server (the scrcpy server with camera controls) into build/server/."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "build" / "server"
# The versions server/build_without_gradle.sh asks for.
PLATFORM = "37.2"
BUILD_TOOLS = "37.0.0"
JAVA_MINIMUM = 17


def sdk_dir():
    return Path(os.environ.get("ANDROID_HOME") or Path.home() / "Android" / "Sdk")


def java_homes(jvm=Path("/usr/lib/jvm")):
    """Where a JDK may be: JAVA_HOME, then `javac` on PATH, then the distribution's own folder."""
    javac = shutil.which("javac")
    found = [os.environ.get("JAVA_HOME"), javac and Path(javac).resolve().parent.parent]
    return [Path(home) for home in found + sorted(jvm.glob("*")) if home]


def java_home():
    """Return a JDK that is new enough, or None."""
    for home in java_homes():
        javac = home / "bin" / "javac"
        if not javac.is_file():
            continue
        output = subprocess.run([javac, "-version"], capture_output=True, text=True).stdout
        version = re.match(r"javac (\d+)", output)
        if version and int(version.group(1)) >= JAVA_MINIMUM:
            return home
    return None


def main(server=ROOT / "server", output=OUTPUT):
    java, sdk = java_home(), sdk_dir()
    missing = [str(path) for path in (sdk / "platforms" / f"android-{PLATFORM}", sdk / "build-tools" / BUILD_TOOLS)
               if not path.is_dir()]
    if not java or missing:
        print(f"Missing: {', '.join(missing + ([] if java else [f'JDK {JAVA_MINIMUM}']))}. "
              "Run tools/setup_toolchain.py first.", file=sys.stderr)
        return 1
    script = server / "build_without_gradle.sh"
    version = re.search(r"^SCRCPY_VERSION_NAME=(\S+)$", script.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    environment = dict(os.environ, ANDROID_HOME=str(sdk), ANDROID_PLATFORM=PLATFORM,
                       ANDROID_BUILD_TOOLS=BUILD_TOOLS, BUILD_DIR=str(output), JAVA_HOME=str(java),
                       PATH=f"{java / 'bin'}{os.pathsep}{os.environ['PATH']}")
    output.mkdir(parents=True, exist_ok=True)
    (output / "version").unlink(missing_ok=True)
    subprocess.run(["bash", str(script.resolve())], check=True, env=environment)
    # The server refuses to start unless the client passes exactly this version.
    (output / "version").write_text(version + "\n", encoding="utf-8")
    print(f"Built {output / 'scrcpy-server'} (version {version})")
    return 0


if __name__ == "__main__":
    sys.exit(main(*(Path(argument).resolve() for argument in sys.argv[1:3])))
