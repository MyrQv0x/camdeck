import shutil
import sys

from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from camdeck import server, settings, theme
from camdeck.window import Window


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("CamDeck")
    app.setDesktopFileName("camdeck")
    theme.apply(app)
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    lock = QLockFile(f"{runtime}/camdeck.lock")
    if not lock.tryLock(0):
        QMessageBox.critical(None, "CamDeck", "CamDeck is already running.")
        return 1
    tools = ["adb", "ffmpeg", "setpriv"]
    if not server.has_own_server():
        tools.append("scrcpy")  # for its server
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        QMessageBox.critical(None, "CamDeck", f"Please install: {', '.join(missing)}")
        return 1
    window = Window(settings.default_path())
    app.aboutToQuit.connect(window.stop)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
