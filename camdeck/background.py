"""Run blocking calls off the GUI thread and hand the results back on it."""
import threading

from PySide6.QtCore import QObject, Qt, Signal, Slot


class Background(QObject):
    """One call at a time, so two pushes of the server never overlap."""
    ready = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.turn = threading.Lock()
        self.ready.connect(self.deliver, Qt.ConnectionType.QueuedConnection)

    def run(self, work, then):
        """Call `work()` on a thread, then `then(result, error)` on the GUI thread."""
        def call():
            result = error = None
            with self.turn:
                try:
                    result = work()
                except Exception as caught:  # handed to `then`, never lost
                    error = caught
            self.ready.emit(lambda: then(result, error))

        # A daemon thread: a hanging adb must not keep a closed window's process alive.
        threading.Thread(target=call, daemon=True).start()

    @Slot(object)
    def deliver(self, call):
        call()
