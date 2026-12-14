"""The few adb calls CamDeck needs."""
import subprocess


def run(*args, timeout=30):
    """Run adb and return its standard output. Raise RuntimeError if it fails."""
    result = subprocess.run(["adb", *args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"adb {args[0]} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def parse_devices(text):
    """Return [(serial, name)] of the ready devices in `adb devices -l` output."""
    devices = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        fields = dict(part.split(":", 1) for part in parts[2:] if ":" in part)
        devices.append((parts[0], fields.get("model", parts[0]).replace("_", " ")))
    return devices


def find_phone(serials, saved):
    """Index of the saved phone in `serials`, or -1.

    Over Wi-Fi the serial can be `address:port`, and the port changes whenever wireless debugging restarts.
    """
    if saved in serials:
        return serials.index(saved)
    address = saved.rpartition(":")[0]
    if address:
        for index, serial in enumerate(serials):
            if serial.rpartition(":")[0] == address:
                return index
    return -1


def list_devices():
    """Connect to phones that advertise wireless debugging, then return (devices, problems).

    A wireless problem is reported but never hides a phone that is on USB.
    """
    problems = []

    def attempt(*args):
        try:
            return run(*args)
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            problems.append(str(error))
            return ""

    # The wireless port changes whenever wireless debugging restarts, so look it up every time.
    for line in attempt("mdns", "services").splitlines():
        if "_adb-tls-connect" in line:
            output = attempt("connect", line.split()[-1])
            if "failed" in output or "cannot" in output:  # adb connect can fail with exit code 0
                problems.append(output.strip())
    return parse_devices(run("devices", "-l")), problems
