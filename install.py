#!/usr/bin/env python3
"""Add CamDeck to the application menu, running from this folder."""
import os
from pathlib import Path


def main():
    folder = Path(__file__).resolve().parent
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    entry = data / "applications" / "camdeck.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("[Desktop Entry]\n"
                     "Type=Application\n"
                     "Name=CamDeck\n"
                     "Comment=Use an Android phone as a webcam\n"
                     f"Path={folder}\n"
                     "Exec=python3 -m camdeck\n"
                     "Icon=camera-web\n"
                     "Categories=AudioVideo;Video;\n", encoding="utf-8")
    print(f"Installed {entry}")


if __name__ == "__main__":
    main()
