import hashlib
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from lab import Handoff
from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication


class HandoffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.video = str(Path(cls.tmp.name) / "moving.mkv")
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=160x90:rate=15:duration=4", "-c:v", "ffv1",
            "-y", cls.video,
        ], check=True, timeout=15)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.images = []
        self.lab = Handoff(lambda image: self.images.append(
            hashlib.sha256(bytes(image.constBits())).digest()))

    def tearDown(self):
        self.lab.close()
        self.app.processEvents()

    def wait(self, predicate, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail(f"condition timed out; result={self.lab.last_result}")

    def old_ready(self):
        self.lab.start(self.video)
        self.wait(lambda: self.lab.last_result == "ready")
        current = self.lab.current
        assert current is not None
        return current

    def test_old_keeps_moving_until_delayed_incoming_ready(self):
        old = self.old_ready()
        self.images.clear()
        self.lab.start(self.video, delay=1.2)
        self.wait(lambda: self.lab.last_result == "loading" and
                  self.lab.current is old and len(set(self.images)) >= 4, timeout=1.1)
        self.assertIs(self.lab.current, old)
        self.wait(lambda: self.lab.last_result == "ready")
        self.assertIsNot(self.lab.current, old)
        self.assertEqual(old.process.state(), QProcess.ProcessState.NotRunning)

    def test_timeout_and_stale_launch_do_not_replace_old(self):
        old = self.old_ready()
        generation = self.lab.start(self.video, timeout=0.25, delay=0.8)
        self.wait(lambda: self.lab.last_result == "timeout")
        self.lab._launch(generation, self.video)
        self.assertIsNone(self.lab.pending)
        self.assertIs(self.lab.current, old)
        self.wait(lambda: old.frames >= 8)
        self.assertEqual(self.lab.last_result, "timeout")

    def test_cancel_and_superseded_callback_cleanup(self):
        old = self.old_ready()
        stale = self.lab.start(self.video, delay=0.5)
        self.lab.start(self.video, delay=0.8)
        self.lab._launch(stale, self.video)
        self.assertIsNone(self.lab.pending)
        self.lab.cancel()
        self.assertEqual(self.lab.last_result, "cancelled")
        self.wait(lambda: old.frames >= 15, timeout=3)
        self.assertIsNone(self.lab.pending)
        self.assertIs(self.lab.current, old)
        self.lab.start(self.video)
        self.wait(lambda: self.lab.pending is not None)
        pending = self.lab.pending
        assert pending is not None
        self.lab.cancel()
        self.assertEqual(pending.process.state(), pending.process.ProcessState.NotRunning)
        self.assertIsNone(self.lab.pending)

    def test_timeout_kills_blocked_incoming_process(self):
        old = self.old_ready()
        fifo = str(Path(self.tmp.name) / "blocked-input")
        os.mkfifo(fifo)
        try:
            self.lab.start(fifo, timeout=0.5)
            self.wait(lambda: self.lab.pending is not None)
            pending = self.lab.pending
            assert pending is not None
            self.wait(lambda: self.lab.last_result == "timeout")
            self.assertIsNone(self.lab.pending)
            self.assertEqual(pending.process.state(), pending.process.ProcessState.NotRunning)
            self.assertIs(self.lab.current, old)
        finally:
            os.unlink(fifo)

    def test_bad_input_fails_without_retiring_old(self):
        old = self.old_ready()
        self.lab.start(str(Path(self.tmp.name) / "missing"))
        self.wait(lambda: self.lab.last_result == "failed")
        self.assertIs(self.lab.current, old)
        self.assertIsNone(self.lab.pending)


if __name__ == "__main__":
    unittest.main()
