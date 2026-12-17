"""Windowed borderless styling and aspect geometry regressions."""

from dataclasses import replace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent

from app import app_test_support
from channels import Channel, Settings


class BorderlessWindowTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.store.save(Settings(fullscreen=False, channels=(Channel(1, 'One', 'file', '/one'),)))

    def assert_fits(self, window, aspect):
        self.app.processEvents()
        self.assertEqual(window.video_area.aspect, aspect)
        self.assertEqual(window.video_area.surface.geometry(), window.video_area.rect())

    def show_borderless_at(self, geometry):
        self.store.save(replace(self.store.load(), fullscreen=False, borderless_windowed=True))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        window.setGeometry(*geometry)
        self.app.processEvents()
        self.assertEqual(window.geometry(), QRect(*geometry))
        return window

    def close_and_wait(self, window):
        window.close()
        self.wait_for(lambda: window.shutdown_complete)
        self.app.processEvents()

    def test_borderless_geometry_saved_on_close_and_restored_on_restart(self):
        geometry = (40, 50, 640, 360)
        window = self.show_borderless_at(geometry)
        self.close_and_wait(window)
        self.assertEqual(self.store.load().borderless_geometry, geometry)
        restarted = self.window()
        restarted.show_initial()
        self.app.processEvents()
        self.assertFalse(restarted.isFullScreen())
        self.assertEqual(restarted.geometry(), QRect(*geometry))

    def test_saved_borderless_geometry_restored_on_startup(self):
        geometry = (40, 50, 640, 360)
        self.store.save(replace(self.store.load(), borderless_windowed=True, borderless_geometry=geometry))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        self.assertEqual(window.geometry(), QRect(*geometry))

    def test_fullscreen_close_restart_and_exit_restores_borderless_geometry(self):
        geometry = (40, 50, 640, 360)
        window = self.show_borderless_at(geometry)
        window.toggle_fullscreen()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        self.close_and_wait(window)
        saved = self.store.load()
        self.assertTrue(saved.fullscreen)
        self.assertEqual(saved.borderless_geometry, geometry)
        restarted = self.window()
        restarted.show_initial()
        self.app.processEvents()
        self.assertTrue(restarted.isFullScreen())
        restarted.toggle_fullscreen()
        self.app.processEvents()
        self.assertFalse(restarted.isFullScreen())
        self.assertEqual(restarted.geometry(), QRect(*geometry))

    def test_fullscreen_startup_exit_restores_saved_borderless_geometry(self):
        geometry = (40, 50, 640, 360)
        self.store.save(replace(self.store.load(), fullscreen=True, borderless_windowed=True,
                                borderless_geometry=geometry))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        window.toggle_fullscreen()
        self.app.processEvents()
        self.assertEqual(window.geometry(), QRect(*geometry))

    def test_minimized_or_maximized_close_preserves_normal_geometry(self):
        geometry = (40, 50, 640, 360)
        for state in ('minimized', 'maximized'):
            with self.subTest(state=state):
                window = self.show_borderless_at(geometry)
                if state == 'minimized':
                    window.showMinimized()
                    self.assertTrue(window.isMinimized())
                else:
                    window.showMaximized()
                    self.assertTrue(window.isMaximized())
                self.app.processEvents()
                self.close_and_wait(window)
                self.assertEqual(self.store.load().borderless_geometry, geometry)
                restarted = self.window()
                restarted.show_initial()
                self.app.processEvents()
                self.assertEqual(restarted.geometry(), QRect(*geometry))
                self.close_and_wait(restarted)

    def test_offscreen_saved_geometry_recovers_to_visible_screen(self):
        geometry = (100000, 100000, 640, 360)
        self.store.save(replace(self.store.load(), borderless_windowed=True, borderless_geometry=geometry))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        available = self.app.primaryScreen().availableGeometry()
        self.assertTrue(available.intersects(window.geometry()))
        self.assertEqual((window.width(), window.height()), geometry[2:])
        self.close_and_wait(window)
        recovered = self.store.load().borderless_geometry
        self.assertIsNotNone(recovered)
        self.assertTrue(available.intersects(QRect(*recovered)))

    def test_offscreen_oversized_geometry_is_recoverable(self):
        self.store.save(replace(self.store.load(), borderless_windowed=True,
                                borderless_geometry=(100000, 100000, 8000, 4500)))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        available = self.app.primaryScreen().availableGeometry()
        self.assertTrue(available.contains(window.geometry()))
        self.assertEqual(window.width() * 9, window.height() * 16)

    def test_decorated_close_does_not_overwrite_borderless_geometry(self):
        geometry = (40, 50, 640, 360)
        self.store.save(replace(self.store.load(), borderless_windowed=False, borderless_geometry=geometry))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        window.setGeometry(80, 90, 500, 300)
        self.app.processEvents()
        self.close_and_wait(window)
        self.assertEqual(self.store.load().borderless_geometry, geometry)
        self.store.save(replace(self.store.load(), borderless_windowed=True))
        restarted = self.window()
        restarted.show_initial()
        self.app.processEvents()
        self.assertEqual(restarted.geometry(), QRect(*geometry))

    def test_startup_and_resizes_for_each_aspect(self):
        for aspect in ('auto', '16:9', '4:3'):
            with self.subTest(aspect=aspect):
                self.store.save(replace(self.store.load(), aspect_ratio=aspect, fullscreen=False, borderless_windowed=True))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
                self.assert_fits(window, '16:9' if aspect == 'auto' else aspect)
                for width, height in ((1000, 600), (500, 900), (920, 300)):
                    window.resize(width, height)
                    self.assert_fits(window, '16:9' if aspect == 'auto' else aspect)
                self.assertEqual(window.settings.aspect_ratio, '16:9' if aspect == 'auto' else aspect)
                self.assertIs(window.hud.parentWidget(), window.video_area.surface)
                self.assertIs(window.video.parentWidget(), window.video_area.surface)
                window.hud.show()
                window.hud.reposition()
                self.assertTrue(window.hud.isVisible())
                self.assertTrue(window.video_area.surface.rect().contains(window.hud.geometry()))

    def test_single_dimension_resize_drives_ratio_in_both_directions(self):
        for aspect, numerator, denominator in (('auto', 16, 9), ('16:9', 16, 9), ('4:3', 4, 3)):
            with self.subTest(aspect=aspect):
                self.store.save(replace(self.store.load(), aspect_ratio=aspect, fullscreen=False,
                                        borderless_windowed=True))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                window.resize(numerator * 50, denominator * 50)
                self.assert_fits(window, '16:9' if aspect == 'auto' else aspect)
                for dimension, units in (('width', 100), ('width', 90), ('height', 110), ('height', 80)):
                    with self.subTest(dimension=dimension, units=units):
                        if dimension == 'width':
                            window.resize(numerator * units, window.height())
                        else:
                            window.resize(window.width(), denominator * units)
                        self.assert_fits(window, '16:9' if aspect == 'auto' else aspect)
                        self.assertEqual((window.width(), window.height()),
                                         (numerator * units, denominator * units))

    def test_corner_resize_keeps_opposite_corner_fixed(self):
        # Simulate the geometry a window manager applies while dragging each corner.
        for aspect, height in (('auto', 450), ('16:9', 450), ('4:3', 600)):
            for left, top in ((True, True), (False, True), (True, False), (False, False)):
                with self.subTest(aspect=aspect, left=left, top=top):
                    self.store.save(replace(self.store.load(), aspect_ratio=aspect, borderless_windowed=True))
                    window = self.window()
                    window.show_initial()
                    window.setGeometry(120, 100, 800, height)
                    self.app.processEvents()
                    before = window.geometry()
                    corner = QPoint(12 if left else before.width() - 13,
                                    12 if top else before.height() - 13)
                    handle = Mock()
                    handle.startSystemResize.return_value = True
                    with patch.object(window, 'windowHandle', return_value=handle):
                        for kind, point, button in (
                            (QEvent.Type.MouseButtonPress, corner, Qt.MouseButton.LeftButton),
                            (QEvent.Type.MouseMove, corner + QPoint(20, 20), Qt.MouseButton.NoButton),
                        ):
                            global_pos = window.mapToGlobal(point)
                            event = QMouseEvent(kind, QPointF(point), QPointF(global_pos), button,
                                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                            window.eventFilter(window, event)
                    edges = (Qt.Edge.LeftEdge if left else Qt.Edge.RightEdge) | (
                        Qt.Edge.TopEdge if top else Qt.Edge.BottomEdge)
                    handle.startSystemResize.assert_called_once_with(edges)
                    anchor = (before.right() if left else before.left(),
                              before.bottom() if top else before.top())
                    for width, requested_height in ((820, height + 20), (320, 240 if aspect == '4:3' else 180)):
                        window.setGeometry(before.right() + 1 - width if left else before.x(),
                                           before.bottom() + 1 - requested_height if top else before.y(),
                                           width, requested_height)
                        self.app.processEvents()
                        after = window.geometry()
                        self.assertEqual((after.right() if left else after.left(),
                                          after.bottom() if top else after.top()), anchor)
                    minimum = window.geometry()
                    for dx, dy in ((-20, 0), (0, -20), (-20, -20)):
                        window.move(minimum.x() + dx, minimum.y() + dy)
                        self.app.processEvents()
                        after = window.geometry()
                        self.assertEqual((after.right() if left else after.left(),
                                          after.bottom() if top else after.top()), anchor)
                    window.close()

    def test_borderless_minimum_size_and_aspect_changes(self):
        for aspect, minimum in (('auto', (320, 180)), ('16:9', (320, 180)), ('4:3', (320, 240))):
            with self.subTest(aspect=aspect):
                self.store.save(replace(self.store.load(), aspect_ratio=aspect, borderless_windowed=True))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                window.resize(1, 1)
                self.app.processEvents()
                self.assertEqual((window.width(), window.height()), minimum)
                self.assert_fits(window, '16:9' if aspect == 'auto' else aspect)
                window.toggle_fullscreen()
                self.app.processEvents()
                self.assertEqual((window.minimumWidth(), window.minimumHeight()), (0, 0))
                window.toggle_fullscreen()
                self.app.processEvents()
                self.assertEqual((window.width(), window.height()), minimum)
                window.settings = replace(window.settings, aspect_ratio='4:3' if aspect != '4:3' else '16:9')
                window.apply_live_options()
                window.resize(1, 1)
                self.app.processEvents()
                changed_minimum = (320, 240) if aspect != '4:3' else (320, 180)
                self.assertEqual((window.width(), window.height()), changed_minimum)
                window.settings = replace(window.settings, borderless_windowed=False)
                window.apply_live_options()
                self.assertEqual((window.minimumWidth(), window.minimumHeight()), (0, 0))

    def test_live_toggle_and_fullscreen_transitions(self):
        window = self.window()
        window.show_initial()
        window.resize(1000, 600)
        self.app.processEvents()
        window.settings = replace(window.settings, always_on_top=True, borderless_windowed=True)
        window.apply_live_options()
        self.assertTrue(window.isVisible())
        self.assertFalse(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assert_fits(window, '16:9')
        self.assertTrue(window.rounded_window_effect.isEnabled())
        self.assertTrue(window.mask().isEmpty())
        geometry = window.geometry()
        window.toggle_fullscreen()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        self.assertEqual(window.video_area.aspect, '16:9')
        window.toggle_fullscreen()
        self.app.processEvents()
        self.assertFalse(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertEqual(window.geometry(), geometry)
        self.assert_fits(window, '16:9')
        window.settings = replace(window.settings, borderless_windowed=False)
        window.apply_live_options()
        self.assertFalse(window.rounded_window_effect.isEnabled())
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertEqual(window.geometry(), geometry)
        self.assertEqual(window.video_area.aspect, '16:9')

    def test_live_changes_in_fullscreen_and_external_state_changes(self):
        self.store.save(replace(self.store.load(), borderless_windowed=True, aspect_ratio='4:3'))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        geometry = window.geometry()
        window.showFullScreen()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        window.settings = replace(window.settings, borderless_windowed=False, always_on_top=True)
        window.apply_live_options()
        self.assertTrue(window.isFullScreen())
        self.assertFalse(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        window.settings = replace(window.settings, borderless_windowed=True)
        window.apply_live_options()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        window.showNormal()
        self.app.processEvents()
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.mask().isEmpty())
        self.assertTrue(window.rounded_window_effect.isEnabled())
        self.assertEqual(window.geometry(), geometry)
        self.assert_fits(window, '4:3')

    def test_fullscreen_startup_and_hidden_live_changes(self):
        self.store.save(replace(self.store.load(), fullscreen=True, borderless_windowed=True, always_on_top=True))
        window = self.window()
        window.apply_live_options()
        self.assertFalse(window.isVisible())
        window.show_initial()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        self.assertEqual(window.video_area.aspect, '16:9')
        window.toggle_fullscreen()
        self.assertTrue(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assert_fits(window, '16:9')
