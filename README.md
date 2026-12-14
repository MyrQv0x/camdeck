# CamDeck

Use an Android phone as a webcam on Linux, with manual camera controls. Nothing is installed on the phone.

CamDeck runs a [scrcpy](https://github.com/Genymobile/scrcpy) server on the phone over adb and writes the video
into a [v4l2loopback](https://github.com/v4l2loopback/v4l2loopback) device, which other programs see as a camera.

**Status:** early. Tested with one phone (Android 16) over USB and wireless debugging, on CachyOS with Python 3.14.

## Features

With the server that ships with scrcpy:

- USB or wireless debugging
- every camera the phone exposes, with its resolutions and high speed modes
- zoom and torch
- mirror, upside down, rotation
- live preview and the measured frame rate
- reconnects on its own when a live stream drops (10 attempts; Stop cancels them)
- a fixed output size, so a resolution change does not freeze the programs that read the camera

With the CamDeck server (build it, see below), limited to what the phone allows:

- manual focus and focus by clicking the preview
- shutter speed, ISO, exposure compensation, exposure lock, anti-banding
- white balance presets, manual gains and lock
- optical and video stabilization, noise reduction, sharpening

Checked on the tested phone:

- the camera's frame metadata shows the requested focus distance, tap regions, shutter speed, ISO, exposure and
  white balance locks, anti-banding, stabilization, noise reduction, sharpening, zoom and torch
- shutter speed, ISO, exposure compensation, white balance presets and gains, and noise reduction also change
  the picture

The picture is sharp after manual focus and after focusing by a click.

Known limit on the tested phone: manual exposure gives a darker picture than automatic exposure at the same
shutter speed and ISO.

Planned: the microphone.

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

`python3 install.py` adds CamDeck to the application menu. It points at this folder, so run it again if you
move it.

Settings are saved in `~/.config/camdeck/settings.json`. CamDeck copies the server to
`/data/local/tmp/camdeck-server.jar` on the phone.

## Build the CamDeck server

It needs JDK 17, Android platform 37.2 and build-tools 37.0.0. The first script installs what is missing into
`~/Android/Sdk` (on Arch it installs the JDK with `sudo pacman`) and asks you to accept Google's licences.

```sh
python3 tools/setup_toolchain.py
python3 tools/build_server.py
```

CamDeck uses `build/server/scrcpy-server` when it exists. Delete `build/` to go back to the stock server.

## Frame rates

A phone can list a high speed mode and still deliver fewer frames, because its video encoder is too slow.
The status line shows what arrives. Manual controls do not work in high speed modes.

## Tests

```sh
python3 -m unittest
```

## License

CamDeck is [GPL-3.0-or-later](LICENSE).

`server/` is the server of [scrcpy](https://github.com/Genymobile/scrcpy) 5.1 by Genymobile and Romain Vimont,
under the [Apache License 2.0](server/LICENSE). The files changed for CamDeck say so in their first line;
`CameraControls.java` is new and GPL-3.0-or-later.
