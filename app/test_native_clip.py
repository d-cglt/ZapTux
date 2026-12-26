"""Native host clipping geometry, lifecycle and initialization failure handling."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QRect
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QWidget

from app import app_test_support
from app.video_area import VideoArea
from app.window_shape import native_video_region
from channels import Channel, Settings
from main import AppVideoWidget, Window


class NativeClipTests(app_test_support.AppTestCase):
    def settings(self):
        return Settings(fullscreen=False, borderless_windowed=True, render_mode='software',
                        channels=(Channel(1, 'One', 'file', '/one'),))

    def test_device_pixel_geometry_intersects_bars_and_video_offsets(self):
        area = VideoArea(aspect='auto')
        area.resize(800, 450)
        video = QWidget(area.surface)
        video.setGeometry(0, 0, 800, 450)
        for dpr in (1, 1.25, 2):
            with self.subTest(dpr=dpr):
                region = native_video_region(area, video, dpr)
                self.assertFalse(region.contains(QPoint(0, 0)))
                self.assertTrue(region.contains(QPoint(round(400 * dpr), round(225 * dpr))))
                self.assertFalse(region.contains(QPoint(round(800 * dpr), round(225 * dpr))))
                self.assertTrue(region.contains(QPoint(round(30 * dpr), 0)))
        area.set_aspect('4:3')
        video.setGeometry(0, 0, area.surface.width(), area.surface.height())
        region = native_video_region(area, video, 2)
        self.assertTrue(region.contains(QPoint(0, 0)))  # Pillarbox avoids the outer corner.
        self.assertEqual(region, QRegion(QRect(0, 0, video.width() * 2, video.height() * 2)))
        area.set_aspect('auto')
        video.setGeometry(10, 0, 300, 450)
        region = native_video_region(area, video, 1.25)
        self.assertFalse(region.contains(QPoint(0, 0)))
        self.assertTrue(region.contains(QPoint(30, 0)))
        self.assertFalse(region.contains(QPoint(375, 100)))
        area.close()

    def test_refresh_after_geometry_state_dpr_style_and_replacement(self):
        self.store.save(self.settings())
        class ClipVideo(app_test_support.Video):
            def __init__(self, parent):
                super().__init__(parent)
                self.set_native_clip = Mock()

        window = Window(self.store, ClipVideo, cache_path=Path(self.temp.name) / 'clip' / 'metadata.json')
        self.windows.append(window)
        window.show_initial()
        self.app.processEvents()
        setter = window.video.set_native_clip
        window.update_native_clip()
        self.assertIsInstance(setter.call_args.args[0], QRegion)
        with patch.object(window.video, 'devicePixelRatioF', return_value=2):
            window.update_native_clip()
            self.assertEqual(setter.call_args.args[0].boundingRect().width(), window.video.width() * 2)
        setter.reset_mock()
        window.video_area.set_aspect('4:3')
        self.app.processEvents()
        self.assertTrue(setter.called)
        setter.reset_mock()
        for kind in (QEvent.Type.ScreenChangeInternal,
                     getattr(QEvent.Type, 'DevicePixelRatioChange', QEvent.Type.ScreenChangeInternal),
                     QEvent.Type.Move, QEvent.Type.Resize):
            setter.reset_mock()
            window.eventFilter(window.video, QEvent(kind))
            self.app.processEvents()
            self.assertTrue(setter.called, kind)
        window.showMaximized()
        self.app.processEvents()
        self.assertIsNone(setter.call_args.args[0])
        window.showNormal()
        self.app.processEvents()
        self.assertIsInstance(setter.call_args.args[0], QRegion)
        window.showFullScreen()
        self.app.processEvents()
        self.assertIsNone(setter.call_args.args[0])
        window.showNormal()
        window.settings = replace(window.settings, borderless_windowed=False)
        window.apply_live_options()
        self.app.processEvents()
        self.assertIsNone(setter.call_args.args[0])
        window.video_resetting = True
        window.on_shutdown_finished()
        self.assertIsNot(window.video.set_native_clip, setter)
        self.app.processEvents()
        window.video.set_native_clip.assert_not_called()  # No SHAPE reset on a fresh rectangular host.
        window.settings = replace(window.settings, borderless_windowed=True)
        window.apply_live_options()
        self.app.processEvents()
        self.assertIsInstance(window.video.set_native_clip.call_args.args[0], QRegion)
        self.assertEqual(window.video.native_clip_updater, window.update_native_clip)

    def test_checked_callback_failure_is_logged_and_strict_update_propagates(self):
        self.store.save(self.settings())
        window = self.window()
        setter = Mock(side_effect=OSError('checked X11 error'))
        window.video.set_native_clip = setter
        with self.assertLogs('zaptux.audio', level='ERROR'):
            window.schedule_native_clip()
            self.app.processEvents()
        with self.assertLogs('zaptux.audio', level='ERROR'), self.assertRaises(OSError):
            window.update_native_clip(strict=True)

    def test_host_init_shape_failure_falls_back_in_auto_and_fails_hardware(self):
        from mpv_handoff import video
        from mpv_handoff.test_live_race_widget import FakePlayer
        from mpv_handoff.test_native_fallback import FallbackPlayer
        from PySide6.QtGui import QGuiApplication

        for mode in ('auto', 'hardware'):
            with self.subTest(mode=mode), patch.object(video, 'Player', FallbackPlayer), \
                    patch.object(QGuiApplication, 'platformName', return_value='xcb'):
                FakePlayer.instances = []
                self.store.save(self.settings())
                window = Window(self.store, lambda parent: AppVideoWidget(parent, audio='null'),
                                cache_path=Path(self.temp.name) / mode / 'metadata.json')
                self.windows.append(window)
                widget = window.video
                widget.defer_shutdown = False
                widget.timer.stop()
                x11 = Mock()
                x11.window_exists.return_value = True
                x11.set_bounding_shape.side_effect = OSError('shape failed')
                widget._native_x11 = x11
                widget._native_parent = 0
                widget.set_render_mode(mode)
                with patch.object(widget, 'winId', return_value=42) as win_id, \
                        patch.object(QGuiApplication, 'sync'):
                    window.update_native_clip(strict=True)
                    win_id.assert_not_called()
                    widget.load_file('fixture')
                    with self.assertLogs('zaptux.audio', level='ERROR'):
                        widget._tick()
                    x11.set_bounding_shape.assert_called_once()
                    if mode == 'auto':
                        self.assertEqual(widget._waiting_mode, 'software')
                        widget._tick()
                        self.assertEqual(widget.pending.render_backend, 'software')
                    else:
                        self.assertEqual(widget.status[0], 'error')
                        self.assertIsNone(widget.pending)
                widget.shutdown()
                for player in FakePlayer.instances:
                    player.reaped = True
                widget._tick()
                window.close()
                self.app.processEvents()
