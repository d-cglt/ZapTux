"""Standalone XCB demonstration: python demo.py /absolute/path/to/local-video."""

import os
import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from native import start_worker, stop_worker


class VideoHost(QWidget):
    message = Signal(object)

    def __init__(self, filename):
        super().__init__()
        self.filename = filename
        self.process = self.connection = None
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors, False)
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)

    def start(self):
        ratio = self.devicePixelRatioF()
        self.process, self.connection = start_worker(int(self.winId()), round(self.width() * ratio),
                                                     round(self.height() * ratio), self.filename)
        self.timer.start()

    def poll(self):
        if not self.connection:
            return
        try:
            while self.connection.poll():
                self.message.emit(self.connection.recv())
        except (EOFError, OSError):
            self.timer.stop()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.connection:
            ratio = self.devicePixelRatioF()
            try:
                self.connection.send(("resize", round(self.width() * ratio), round(self.height() * ratio)))
            except (BrokenPipeError, OSError):
                pass

    def shutdown(self):
        self.timer.stop()
        if self.process:
            result = stop_worker(self.process, self.connection)
            self.process = self.connection = None
            return result
        return True


def main():
    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        raise SystemExit("usage: QT_QPA_PLATFORM=xcb python demo.py LOCAL_VIDEO")
    app = QApplication(sys.argv[:1])
    if app.platformName() != "xcb":
        raise SystemExit("This experiment requires Qt's xcb platform and an X11/XWayland display")
    window = QMainWindow()
    host = VideoHost(sys.argv[1])
    host.message.connect(lambda msg: print(msg, flush=True) if msg["type"] != "log" else None)
    window.setCentralWidget(host)
    window.resize(800, 450)
    window.show()
    host.start()
    app.aboutToQuit.connect(host.shutdown)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
