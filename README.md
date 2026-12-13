# CamDeck

Use an Android phone as a webcam on Linux. Nothing is installed on the phone.

CamDeck runs the [scrcpy](https://github.com/Genymobile/scrcpy) server on the phone over adb and writes the
video into a [v4l2loopback](https://github.com/v4l2loopback/v4l2loopback) device, which other programs see as
a camera.

**Status:** early. Tested with one phone (Android 16) over USB, on CachyOS with Python 3.14.

## Features

- USB, or wireless debugging (not tested yet)
- every camera the phone exposes, with its resolutions and high speed modes
- zoom and torch
- mirror, upside down, rotation
- live preview and the measured frame rate
- a fixed output size, so a resolution change does not freeze the programs that read the camera

Planned: manual and tap focus, exposure time, ISO, exposure compensation, white balance, anti-banding,
stabilization, noise reduction and the microphone. These need a modified server.

## Requirements

- Android 12 or newer with USB or wireless debugging turned on
- `scrcpy`, `adb`, `ffmpeg`, `setpriv` (util-linux)
- Python 3 with PySide6
- the `v4l2loopback` kernel module

On Arch based systems:

```sh
sudo pacman -S --needed scrcpy android-tools ffmpeg pyside6 v4l2loopback-dkms
```

Create the virtual camera (until the next reboot):

```sh
sudo modprobe v4l2loopback card_label=CamDeck exclusive_caps=1
```

## Run

```sh
python3 -m camdeck
```

`./install.sh` adds CamDeck to the application menu. It points at this folder, so run it again if you move it.

Settings are saved in `~/.config/camdeck/settings.json`. CamDeck copies the server to
`/data/local/tmp/camdeck-server.jar` on the phone.

## Frame rates

A phone can list a high speed mode and still deliver fewer frames, because its video encoder is too slow.
The status line shows what arrives.

## Tests

```sh
python3 -m unittest
```

## License

[GPL-3.0-or-later](LICENSE)
