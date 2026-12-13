import shutil
import sys

from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from camdeck import settings
from camdeck.window import Window


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("CamDeck")
    app.setDesktopFileName("camdeck")
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    lock = QLockFile(f"{runtime}/camdeck.lock")
    if not lock.tryLock(0):
        QMessageBox.critical(None, "CamDeck", "CamDeck is already running.")
        return 1
    missing = [tool for tool in ("adb", "ffmpeg", "scrcpy", "setpriv") if not shutil.which(tool)]
    if missing:
        QMessageBox.critical(None, "CamDeck", f"Please install: {', '.join(missing)}")
        return 1
    window = Window(settings.default_path())
    app.aboutToQuit.connect(window.stop)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
