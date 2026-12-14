# CamDeck

Use an Android phone as a webcam on Linux, with manual camera controls. No app is needed on the phone.

![The CamDeck window](docs/screenshot.png)

CamDeck runs a [scrcpy](https://github.com/Genymobile/scrcpy) server on the phone over adb and writes the video
into a [v4l2loopback](https://github.com/v4l2loopback/v4l2loopback) device, which other programs see as a camera.

**Status:** early. Camera streaming was tested with one phone (Android 16) on CachyOS, over USB and wireless
debugging. It has not been tried with a phone on the other distributions.

## Features

- USB or wireless debugging
- every camera the phone exposes, with its resolutions and high speed modes
- manual focus and focus by clicking the preview
- shutter speed, ISO, exposure compensation, exposure lock, anti-banding
- white balance presets, manual gains and lock
- optical and video stabilization, noise reduction, sharpening
- zoom and torch
- mirror, upside down, rotation
- live preview and the measured frame rate
- reconnects on its own when a live stream drops (10 attempts; Stop cancels them)
- a fixed output size, so a resolution change does not freeze the programs that read the camera

The manual controls are limited to what the phone allows. On the tested phone, manual exposure gives a darker
picture than automatic exposure at the same shutter speed and ISO.

## Requirements

- Android 12 or newer
- Arch, Fedora, Debian 12 or newer, Ubuntu 24.04 or newer, or openSUSE Tumbleweed, and their derivatives
- Python 3.10 or newer and ffmpeg 5.1 or newer (the distributions above have both)

## Install

Download `camdeck-<version>-linux.tar.gz` from the [latest release](https://github.com/MyrQv0x/camdeck/releases/latest),
then run as your own user:

```sh
tar xzf camdeck-*-linux.tar.gz
cd camdeck-*/
python3 install.py
```

The installer:

- installs `adb`, `ffmpeg` and `v4l2loopback` with your package manager, which asks before it does anything
- creates a virtual camera named CamDeck that comes back after every reboot, unless you already have your own
  `v4l2loopback` settings
- puts CamDeck into `~/.local`, adds the `camdeck` command and a menu entry
- downloads PySide6 (about 100 MB) if your distribution's is not used

Distribution notes:

- **Fedora:** the virtual camera module comes from [RPM Fusion](https://rpmfusion.org/Configuration). The installer
  prints the command that enables it. With Secure Boot on, the module has to be
  [signed](https://rpmfusion.org/Howto/Secure%20Boot). Reboot after the installation.
- **Arch:** `v4l2loopback-dkms` needs the headers package of your kernel. Some kernels already include the module.
- **Debian 12:** its `adb` cannot pair over Wi-Fi. USB works; for wireless use Google's
  [platform-tools](https://developer.android.com/tools/releases/platform-tools).

## Connect the phone

Turn on developer options: in the phone's settings, under "About phone", tap "Build number" seven times.

**USB:** turn on "USB debugging" in developer options, plug the phone in and allow this computer.

**Wi-Fi:** the phone and the computer must be in the same network. Pair once:

1. Turn on "Wireless debugging" in developer options and open it.
2. Choose "Pair device with pairing code".
3. Run `adb pair ADDRESS:PORT` with the address shown there, then enter the code.

After that CamDeck finds the phone while wireless debugging is on. If it does not, run `adb connect ADDRESS:PORT`
with the address from the wireless debugging screen, which differs from the pairing one.

## Use

Start CamDeck from the application menu or with `camdeck`. It turns the phone camera on as soon as it finds the
phone; Stop or closing the window turns it off. In other programs choose the camera CamDeck.

Settings are saved in `~/.config/camdeck/settings.json`. CamDeck copies its server to
`/data/local/tmp/camdeck-server.jar` on the phone.

A phone can list a high speed mode and still deliver fewer frames, because its video encoder is too slow. The
status line shows what arrives. Manual controls do not work in high speed modes.

## Troubleshooting

- **No virtual camera found:** reboot, then check that `ls /sys/devices/virtual/video4linux/` lists a device.
- **CamDeck stopped starting after a system upgrade:** run `python3 install.py` again.
- **You already use v4l2loopback** (for example with OBS): the installer keeps your settings. Choose the device
  in CamDeck under "Output".

## Uninstall

In the extracted release folder:

```sh
python3 install.py --uninstall
```

## Build from source

The server needs JDK 17 or newer, Android platform 37.2 and build-tools 37.0.0. `setup_toolchain.py` installs the
SDK packages into `~/Android/Sdk` and asks you to accept Google's licences. On Arch it also installs the JDK;
elsewhere install a JDK first.

```sh
git clone https://github.com/MyrQv0x/camdeck
cd camdeck
python3 tools/setup_toolchain.py
python3 tools/build_server.py
python3 install.py
```

`python3 -m camdeck` runs CamDeck from the checkout without installing it. Without a built server it uses the one
of an installed scrcpy, which has no manual controls.

Run the tests with `python3 -m unittest`.

## License

CamDeck is [GPL-3.0-or-later](LICENSE).

`server/` is the server of [scrcpy](https://github.com/Genymobile/scrcpy) 5.1 by Genymobile and Romain Vimont,
under the [Apache License 2.0](server/LICENSE). The files changed for CamDeck say so in their first line;
`CameraControls.java` is new and GPL-3.0-or-later. Release archives contain the server built from this folder.
