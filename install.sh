#!/bin/sh
# Add CamDeck to the application menu, running from this folder.
set -eu
folder=$(cd "$(dirname "$0")" && pwd)
applications="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$applications"
cat > "$applications/camdeck.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=CamDeck
Comment=Use an Android phone as a webcam
Path=$folder
Exec=python3 -m camdeck
Icon=camera-web
Categories=AudioVideo;Video;
DESKTOP
echo "Installed $applications/camdeck.desktop"
