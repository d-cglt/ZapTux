"""Display-dependent integration smoke test; run with python3 -m unittest discover -s prototype."""

import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from player import PlayerWindow
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget


def application():
    app = QApplication.instance() or QApplication([])
    if not isinstance(app, QApplication):
        raise TypeError("The existing Qt application is not a QApplication")
    return app


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required to generate the test video")
@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "a graphical display is required")
class PlaybackSmokeTest(unittest.TestCase):
    """Exercise real decoding, OpenGL output, keyboard controls, and teardown."""

    def test_playback_and_cleanup(self):
        app = application()
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            video = str(Path(directory) / "red.mp4")
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x240:r=10", "-t", "5", "-c:v", "mpeg4", "-y", video],
                check=True,
                timeout=20,
            )
            for _ in range(2):
                window = PlayerWindow(video)
                terminated = []
                window.video.terminated.connect(lambda terminated=terminated: terminated.append(True))
                try:
                    window.show()
                    color = None
                    image = QImage()
                    for _ in range(40):
                        QTest.qWait(100)
                        image = window.video.grabFramebuffer()
                        if not image.isNull():
                            color = image.pixelColor(image.width() // 2, image.height() // 2)
                            if color.red() > 200 and color.green() < 40 and color.blue() < 40:
                                break
                    if color is None:
                        self.fail("decoded video produced no framebuffer pixels")
                    self.assertGreater(color.red(), 200, "decoded red video should reach the framebuffer")
                    self.assertLess(color.green(), 40)
                    self.assertLess(color.blue(), 40)
                    self.assertTrue(window.hud.isVisible())
                    # A 4:3 source in the initial 16:9 window must have side bars.
                    bar = image.pixelColor(10, image.height() // 2)
                    self.assertLess(max(bar.red(), bar.green(), bar.blue()), 30)
                    window.resize(640, 480)
                    edge = QColor()
                    for _ in range(30):
                        QTest.qWait(100)
                        image = window.video.grabFramebuffer()
                        edge = image.pixelColor(10, image.height() // 2)
                        if edge.red() > 200:
                            break
                    self.assertGreater(edge.red(), 200, "video should fill the resized 4:3 surface")
                    # QWidget.grab includes child widgets; grabFramebuffer does not.
                    composed = window.grab().toImage()
                    ratio = window.devicePixelRatioF()
                    x, y = round(15 * ratio), round(15 * ratio)
                    background = image.pixelColor(x, y)
                    overlay = composed.pixelColor(x, y)
                    self.assertGreater(background.red(), 200)
                    self.assertLess(overlay.red(), background.red() - 40, "HUD background must composite over video")
                    QTest.keyClick(window, Qt.Key.Key_F11)
                    self.assertTrue(window.isFullScreen())
                    QTest.keyClick(window, Qt.Key.Key_Escape)
                    self.assertFalse(window.isFullScreen())
                    QTest.keyClick(window, Qt.Key.Key_Escape)
                    self.assertFalse(window.isVisible())
                    for _ in range(50):
                        if terminated:
                            break
                        QTest.qWait(100)
                    self.assertTrue(terminated, "mpv termination did not complete")
                    self.assertFalse(window.video.mpv.render_context)
                    self.assertIsNone(window.video.mpv.handle)
                finally:
                    window.close()
                    for _ in range(50):
                        if terminated:
                            break
                        QTest.qWait(100)
                    app.processEvents()

            # Moving a QOpenGLWidget between top-level windows normally destroys
            # its GL context and initializes a new one, without closing libmpv.
            window = PlayerWindow(video)
            terminated = []
            window.video.terminated.connect(lambda: terminated.append(True))
            host = QWidget()
            layout = QVBoxLayout(host)
            try:
                window.show()
                for _ in range(40):
                    QTest.qWait(100)
                    if window.video.mpv.render_context:
                        break
                self.assertTrue(window.video.mpv.render_context, "initial render context was not created")
                original_context = window.video.context()
                self.assertIsNotNone(original_context)
                destroyed = []
                original_context.aboutToBeDestroyed.connect(lambda: destroyed.append(True))
                layout.addWidget(window.video)
                host.resize(640, 480)
                host.show()
                image = None
                color = None
                for _ in range(50):
                    QTest.qWait(100)
                    if destroyed and window.video.context() is not original_context and window.video.mpv.render_context:
                        image = window.video.grabFramebuffer()
                        if not image.isNull():
                            color = image.pixelColor(image.width() // 2, image.height() // 2)
                            if color.red() > 200 and color.green() < 40 and color.blue() < 40:
                                break
                self.assertTrue(destroyed, "reparenting should destroy the original GL context")
                self.assertIsNot(window.video.context(), original_context)
                self.assertTrue(window.video.mpv.render_context, "render context was not recreated")
                if image is None:
                    self.fail("recreated context produced no framebuffer")
                self.assertFalse(image.isNull(), "recreated context produced no framebuffer")
                if color is None:
                    self.fail("recreated context produced no framebuffer pixels")
                self.assertGreater(color.red(), 200, "video should render after context recreation")
                self.assertLess(color.green(), 40)
                self.assertLess(color.blue(), 40)
            finally:
                window.close()
                for _ in range(50):
                    if terminated:
                        break
                    QTest.qWait(100)
                host.close()
                app.processEvents()
            self.assertTrue(terminated, "mpv termination did not complete")
            self.assertFalse(window.video.mpv.render_context)
            self.assertIsNone(window.video.mpv.handle)

    def test_rapid_two_color_switching_and_pending_shutdown(self):
        app = application()
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            videos = []
            for color in ("red", "blue"):
                video = str(Path(directory) / f"{color}.mp4")
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                     f"color=c={color}:s=320x240:r=10", "-t", "10", "-c:v", "mpeg4", "-y", video],
                    check=True, timeout=20,
                )
                videos.append(video)
            window = PlayerWindow(videos[0])
            terminated = []
            events = []
            window.video.terminated.connect(lambda: terminated.append(True))
            window.video.lifecycle.connect(events.append)
            try:
                window.show()
                for _ in range(50):
                    QTest.qWait(100)
                    if window.video.mpv.render_context:
                        break
                self.assertTrue(window.video.mpv.render_context, "render context was not created")
                for final_index in (1, 0):
                    # No event-loop turns between submissions: intermediate requests
                    # may be coalesced, and the final one must be rendered.
                    for i in range(39):
                        window.video.load_file(videos[(i + final_index + 1) % 2])
                    generation = window.video.load_file(videos[final_index])
                    color = None
                    for _ in range(100):
                        QTest.qWait(50)
                        image = window.video.grabFramebuffer()
                        if not image.isNull():
                            color = image.pixelColor(image.width() // 2, image.height() // 2)
                            loaded = any(e["generation"] == generation and e["state"] == "loaded" for e in events)
                            expected = color.blue() > 200 and color.red() < 40 if final_index else color.red() > 200 and color.blue() < 40
                            if loaded and expected and color.green() < 40:
                                break
                    self.assertTrue(any(e["generation"] == generation and e["state"] == "loaded" for e in events),
                                    "final generation did not report loaded")
                    if color is None:
                        self.fail("final generation produced no framebuffer pixels")
                    self.assertLess(color.green(), 40)
                    if final_index:
                        self.assertGreater(color.blue(), 200)
                        self.assertLess(color.red(), 40)
                    else:
                        self.assertGreater(color.red(), 200)
                        self.assertLess(color.blue(), 40)
                window.video.load_file(videos[1])
                window.close()
                for _ in range(50):
                    if terminated:
                        break
                    QTest.qWait(100)
                self.assertTrue(terminated, "termination with a pending load did not complete")
                self.assertIsNone(window.video.mpv.handle)
            finally:
                window.close()
                for _ in range(50):
                    if terminated:
                        break
                    QTest.qWait(100)
                app.processEvents()

    def test_keyboard_with_actual_focus(self):
        app = application()
        app.setQuitOnLastWindowClosed(False)
        window = PlayerWindow(None)
        terminated = []
        window.video.terminated.connect(lambda: terminated.append(True))
        try:
            window.show()
            window.activateWindow()
            window.video.setFocus()
            for _ in range(30):
                QTest.qWait(100)
                if window.isActiveWindow() and app.focusWidget() is not None:
                    break
            focus = app.focusWidget()
            if not window.isActiveWindow() or focus is None or focus.window() is not window:
                self.skipTest("the display server did not grant the player keyboard focus")
            QTest.keyClick(focus, Qt.Key.Key_F11)
            self.assertTrue(window.isFullScreen())
            focus = app.focusWidget()

            if focus is None:
                self.fail("player lost keyboard focus in fullscreen")
            QTest.keyClick(focus, Qt.Key.Key_Escape)
            self.assertFalse(window.isFullScreen())
            focus = app.focusWidget()
            if focus is None:
                self.fail("player lost keyboard focus after leaving fullscreen")
            QTest.keyClick(focus, Qt.Key.Key_Escape)
            self.assertFalse(window.isVisible())
        finally:
            window.close()
            for _ in range(50):
                if terminated:
                    break
                QTest.qWait(100)
            app.processEvents()
        self.assertTrue(terminated, "mpv termination did not complete")

    def test_event_loop_remains_responsive_during_shutdown(self):
        app = application()
        app.setQuitOnLastWindowClosed(False)
        window = PlayerWindow(None)
        terminated = []
        window.video.terminated.connect(lambda: terminated.append(True))
        started = threading.Event()
        release = threading.Event()
        real_destroy = window.video.mpv._destroy

        def delayed_destroy(handle):
            started.set()
            release.wait(3)
            real_destroy(handle)

        window.video.mpv._destroy = delayed_destroy
        responsive = []
        try:
            window.show()
            for _ in range(40):
                QTest.qWait(100)
                if window.video.mpv.render_context:
                    break
            self.assertTrue(window.video.mpv.render_context, "real GL renderer was not created")
            QTimer.singleShot(100, lambda: (responsive.append(started.is_set() and not release.is_set()), release.set()))
            window.close()
            for _ in range(50):
                if terminated:
                    break
                QTest.qWait(100)
            self.assertEqual(responsive, [True], "Qt timer must run while mpv termination is pending")
            self.assertTrue(terminated, "mpv termination did not complete")
            self.assertFalse(window.video.mpv.render_context)
            self.assertIsNone(window.video.mpv.handle)
        finally:
            release.set()
            window.close()
            for _ in range(50):
                if terminated:
                    break
                QTest.qWait(100)
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
