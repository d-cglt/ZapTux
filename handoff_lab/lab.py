"""Isolated two-process, video-only handoff experiment."""

import argparse
import sys
import time

from PySide6.QtCore import QIODevice, QProcess, Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow, QToolBar

WIDTH, HEIGHT = 160, 90
FRAME_BYTES = WIDTH * HEIGHT * 3


class Player:
    def __init__(self, path):
        self.process = QProcess()
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.buffer = bytearray()
        self.image = None
        self.frames = 0
        self.process.start("ffmpeg", [
            "-nostdin", "-loglevel", "error", "-re", "-stream_loop", "-1",
            "-i", path, "-an", "-vf", f"scale={WIDTH}:{HEIGHT}",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
        ], QIODevice.OpenModeFlag.ReadOnly)

    def poll(self):
        # Bound Python memory and work per tick, keeping only the latest complete frame.
        budget = FRAME_BYTES * 8
        while budget and self.process.bytesAvailable():
            size = min(int(self.process.bytesAvailable()), FRAME_BYTES - len(self.buffer), budget)
            self.buffer.extend(self.process.read(size).data())
            budget -= size
            if len(self.buffer) == FRAME_BYTES:
                self.image = QImage(bytes(self.buffer), WIDTH, HEIGHT, WIDTH * 3,
                                    QImage.Format.Format_RGB888).copy()
                self.buffer.clear()
                self.frames += 1

    def close(self):
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(500)
        self.process.close()


class Handoff:
    def __init__(self, on_frame=lambda image: None):
        self.on_frame = on_frame
        self.current = None
        self.pending = None
        self.generation = 0
        self.deadline = 0
        self.last_result = None
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)
        self.timer.start(15)

    def start(self, path, timeout=5.0, delay=0.0):
        self.cancel()
        generation = self.generation
        self.deadline = time.monotonic() + timeout
        self.last_result = "loading"
        # Delay represents an incoming source that has not produced a frame yet.
        QTimer.singleShot(max(0, int(delay * 1000)),
                          lambda: self._launch(generation, path))
        return generation

    def _launch(self, generation, path):
        if generation != self.generation or self.last_result != "loading":
            return
        if time.monotonic() >= self.deadline:
            self.last_result = "timeout"
            return
        self.pending = Player(path)

    def tick(self):
        if self.current:
            self.current.poll()
            if self.current.image is not None:
                self.on_frame(self.current.image)
        if self.last_result != "loading":
            return
        if time.monotonic() >= self.deadline:
            self._discard_pending()
            self.last_result = "timeout"
            return
        if self.pending:
            self.pending.poll()
            if self.pending.image is not None:
                old, self.current = self.current, self.pending
                self.pending = None
                self.last_result = "ready"
                self.on_frame(self.current.image)
                if old:
                    old.close()
            elif self.pending.process.state() == QProcess.ProcessState.NotRunning:
                self._discard_pending()
                self.last_result = "failed"

    def _discard_pending(self):
        if self.pending:
            self.pending.close()
            self.pending = None

    def cancel(self):
        self.generation += 1
        self._discard_pending()
        if self.last_result == "loading":
            self.last_result = "cancelled"

    def close(self):
        self.timer.stop()
        self.cancel()
        if self.current:
            self.current.close()
            self.current = None


class Window(QMainWindow):
    def __init__(self, path):
        super().__init__()
        self.setWindowTitle("Handoff lab — video only")
        self.label = QLabel("Loading…")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCentralWidget(self.label)
        self.resize(800, 450)
        self.handoff = Handoff(self.show_frame)
        bar = QToolBar()
        self.addToolBar(bar)
        bar.addAction("Open incoming…", self.open_incoming)
        bar.addAction("Cancel incoming", self.handoff.cancel)
        self.handoff.start(path)

    def show_frame(self, image):
        self.label.setPixmap(QPixmap.fromImage(image).scaled(
            self.label.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def open_incoming(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open incoming video")
        if path:
            self.handoff.start(path)

    def closeEvent(self, event):
        self.handoff.close()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    window = Window(args.video)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
