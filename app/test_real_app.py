import ctypes.util
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from main import Window
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from channels import Channel, ConfigStore, Settings
from virtual_tv.discovery import Media
from virtual_tv.session import Session


@unittest.skipUnless(shutil.which('ffmpeg') and ctypes.util.find_library('mpv'),
                     'ffmpeg and libmpv required')
class RealHandoffTests(unittest.TestCase):
    def test_default_window_enables_dynamic_rendering(self):
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'settings.json')
            store.save(Settings(False, 1, (Channel(1, 'Missing', 'file', str(Path(directory) / 'missing')),)))
            window = Window(store, cache_path=Path(directory) / 'cache' / 'metadata.json')
            try:
                self.assertTrue(window.video.dynamic_resize)
            finally:
                window.close()
                deadline = time.monotonic() + 10
                while not window.shutdown_complete and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertTrue(window.shutdown_complete)

    def test_translucent_window_composes_dynamic_real_video(self):
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            video = str(Path(directory) / 'changing.mkv')
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=red:s=160x90:r=10:d=2', '-f', 'lavfi', '-i',
                            'color=blue:s=160x90:r=10:d=8', '-filter_complex',
                            '[0:v][1:v]concat=n=2:v=1:a=0', '-c:v', 'ffv1', '-y', video],
                           check=True, timeout=20)
            store = ConfigStore(Path(directory) / 'settings.json')
            store.save(Settings(fullscreen=False, borderless_windowed=True, last_channel=1,
                                channels=(Channel(1, 'Changing', 'file', video),), render_mode='software'))
            from mpv_handoff.video import VideoWidget
            window = Window(store, lambda parent: VideoWidget(parent, audio='null', frame_size=(160, 90)),
                            cache_path=Path(directory) / 'cache' / 'metadata.json')

            def wait_for(predicate, seconds=10):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    QTest.qWait(20)
                    if predicate():
                        return True
                return False

            def render_center():
                image = QImage(window.size(), QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                try:
                    window.render(painter, QPoint())
                finally:
                    painter.end()
                return image.pixelColor(image.width() // 2, image.height() // 2)

            try:
                window.show_initial()
                window.resize(320, 180)
                self.assertTrue(wait_for(lambda: window.video.status[0] == 'loaded'),
                                f'video did not load: {window.video.status}')
                window.hud.hide()
                self.assertTrue(window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
                self.assertTrue(window.rounded_window_effect.isEnabled())
                self.assertTrue(wait_for(lambda: window.video.current.image.pixelColor(80, 45).red() > 200),
                                'red video frame not observed')
                red = render_center()
                self.assertTrue(wait_for(lambda: window.video.current.image.pixelColor(80, 45).blue() > 200),
                                'video did not advance to blue')
                blue = render_center()
                for color, pixel in (('red', red), ('blue', blue)):
                    with self.subTest(frame=color):
                        self.assertEqual(pixel.alpha(), 255, f'{color} video must be opaque in the window')
                        self.assertGreater(getattr(pixel, color)(), 200)
                        self.assertLess(pixel.green(), 40)
                        self.assertLess(pixel.blue() if color == 'red' else pixel.red(), 40)
            finally:
                window.close()
                self.assertTrue(wait_for(lambda: window.shutdown_complete), 'window shutdown timed out')

    def test_virtual_directory_real_player_boundary(self):
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            paths = [str(Path(directory) / (color + '.mkv')) for color in ('red', 'blue')]
            for color, path in zip(('red', 'blue'), paths):
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                                f'color={color}:size=160x90:rate=10:duration=20',
                                '-c:v', 'ffv1', '-y', path], check=True, timeout=20)
            async def discover(source):
                return tuple(Media(path, path, 20) for path in paths)
            store = ConfigStore(Path(directory) / 'settings.json')
            store.save(Settings(False, 1, (Channel(1, 'Directory', 'directory', directory),),
                                render_mode='software'))
            from mpv_handoff.video import VideoWidget
            rng = Mock()
            rng.randrange.return_value = 0
            rng.random.return_value = 0.5
            def create_session(media, **kwargs):
                return Session(media, rng=rng, **kwargs)
            with (patch('app.discovery_worker.Discovery') as service, patch('main.time') as clock,
                  patch('main.Session', side_effect=create_session)):
                service.return_value.directory.side_effect = discover
                clock.monotonic.return_value = 2
                window = Window(store, lambda parent: VideoWidget(parent, audio='null', frame_size=(320, 180)),
                                cache_path=Path(directory) / 'cache' / 'metadata.json')
                def wait_for(predicate):
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        QTest.qWait(20)
                        if predicate():
                            return True
                    return False
                try:
                    self.assertTrue(wait_for(lambda: window.video.status[0] == 'loaded'))
                    old = window.video.current
                    self.assertGreater(old.image.pixelColor(160, 90).red(), 200)
                    clock.monotonic.return_value = 12
                    window.tick()
                    self.assertTrue(wait_for(lambda: window.video.status[0] == 'loaded' and window.video.current is not old))
                    self.assertGreater(window.video.current.image.pixelColor(160, 90).blue(), 200)
                finally:
                    window.close()
                    self.assertTrue(wait_for(lambda: window.shutdown_complete))

    def test_two_local_videos_and_failed_target(self):
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            first = str(Path(directory) / 'first.mkv')
            second = str(Path(directory) / 'second.mkv')
            for source, path in [('testsrc2=s=320x180:r=15', first),
                                 ('color=c=blue:s=320x180:r=15', second)]:
                subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                                '-i', source, '-t', '20', '-c:v', 'ffv1', '-y', path],
                               check=True, timeout=20)
            store = ConfigStore(Path(directory) / 'settings.json')
            store.save(Settings(False, 1, (Channel(1, 'First', 'file', first),
                                            Channel(2, 'Second', 'file', second),
                                            Channel(3, 'Missing', 'file', str(Path(directory) / 'missing'))),
                                render_mode='software'))
            from mpv_handoff.video import VideoWidget
            window = Window(store, lambda parent: VideoWidget(parent, audio='null'))
            window.show()

            def wait_for(predicate, seconds=10):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    QTest.qWait(20)
                    if predicate():
                        return True
                return False

            try:
                self.assertTrue(wait_for(lambda: window.video.status[0] == 'loaded'))
                window.tick()
                old = window.video.current
                self.assertIsNotNone(old)
                fifo = str(Path(directory) / 'blocked')
                os.mkfifo(fifo)
                window.video.load_file(fifo, timeout=5)
                previous_frame = old.image.copy()
                self.assertTrue(wait_for(lambda: old.image != previous_frame, seconds=3),
                                'old video should keep producing frames during loading')
                self.assertEqual(window.video.status[0], 'loading')
                self.assertIs(window.video.current, old)
                self.assertTrue(window.status.isHidden())
                window.video.cancel_pending()
                window.select(2)
                self.assertIs(window.video.current, old)
                self.assertTrue(window.status.isHidden())
                self.assertTrue(wait_for(lambda: window.video.status[0] == 'loaded'))
                window.tick()
                self.assertIsNot(window.video.current, old)
                image = window.video.grab().toImage()
                pixel = image.pixelColor(image.width() // 2, image.height() // 2)
                self.assertGreater(pixel.blue(), 200)
                current = window.video.current
                window.select(3)
                self.assertTrue(wait_for(lambda: window.video.status[0] == 'error'))
                window.tick()
                self.assertIsNone(window.video.current)
                self.assertFalse(window.status.isHidden())
                self.assertEqual(window.status.text(), '')
                self.assertEqual(window.hud._display, (3, 'Missing', 'offline'))
                process = current.process
                previous_widget = window.video
                window.settings = Settings(False, render_mode='software')
                window.select(None)
                self.assertTrue(window.video_resetting)
                self.assertIsNone(previous_widget.current)
                self.assertTrue(wait_for(lambda: not window.video_resetting))
                self.assertIsNotNone(process.poll(), 'previous player must be reaped')
                self.assertIsNot(window.video, previous_widget)
                window.settings = Settings(False, 1, (Channel(1, 'First', 'file', first),),
                                           render_mode='software')
                window.select(1)
                self.assertTrue(wait_for(lambda: window.video.status[0] == 'loaded'))
            finally:
                window.close()
                self.assertTrue(wait_for(lambda: window.shutdown_complete))


@unittest.skipUnless(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'),
                     'graphical display required')
@unittest.skipUnless(shutil.which('ffmpeg') and ctypes.util.find_library('mpv'),
                     'ffmpeg and libmpv required')
class RealHudTests(unittest.TestCase):
    def test_hud_composites_over_video(self):
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        if QApplication.platformName() in ('offscreen', 'minimal'):
            self.skipTest('real graphical Qt backend required')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            video = str(Path(directory) / 'red.mp4')
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'color=c=red:s=320x180:r=10', '-t', '10', '-c:v', 'mpeg4', '-y', video],
                           check=True, timeout=20)
            store = ConfigStore(Path(directory) / 'settings.json')
            store.save(Settings(False, 1, (Channel(1, 'Red', 'file', video),)))
            window = Window(store)
            window.show()
            try:
                for _ in range(240):
                    QTest.qWait(25)
                    if window.video.handoff.status[0] == 'loaded' and not window.status.isVisible():
                        image = window.video.grab().toImage()
                        if not image.isNull() and image.pixelColor(image.width() // 2, image.height() // 2).red() > 200:
                            break
                self.assertEqual(window.video.handoff.status[0], 'loaded')
                self.assertFalse(window.hud.isHidden())
                point = window.hud.mapTo(window, window.hud.rect().topLeft())
                ratio = window.devicePixelRatioF()
                x = round((point.x() + window.hud.width() // 2) * ratio)
                y = round((point.y() + window.hud.height() // 2) * ratio)
                composed = window.grab().toImage().pixelColor(x, y)
                window.hud.hide()
                QTest.qWait(50)
                background = window.grab().toImage().pixelColor(x, y)
                self.assertGreater(background.red(), 200, 'video must be visible behind the HUD')
                self.assertLess(composed.red(), background.red() - 40, 'HUD must composite over video')
                for actual, bar, behind in zip((composed.red(), composed.green(), composed.blue()),
                                               (34, 49, 70),
                                               (background.red(), background.green(), background.blue())):
                    expected = round((217 * bar + 38 * behind) / 255)
                    self.assertLessEqual(abs(actual - expected), 4, 'HUD must blend with the video')
            finally:
                window.close()
                for _ in range(200):
                    QTest.qWait(10)
                    if window.shutdown_complete:
                        break
                self.assertTrue(window.shutdown_complete, 'core destruction did not complete')
                app.processEvents()


if __name__ == '__main__':
    unittest.main()
