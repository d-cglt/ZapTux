"""Focused fullscreen input and window-state geometry diagnostics."""


from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app import app_test_support
from channels import Channel, Settings


class FullscreenGeometryDiagnosticTests(app_test_support.AppTestCase):
    def make_window(self, borderless, on_top):
        self.store.save(Settings(fullscreen=False, borderless_windowed=borderless,
                                 always_on_top=on_top,
                                 channels=(Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        window.hud.hide()
        window.setGeometry(120, 100, 800, 450)
        self.app.processEvents()
        return window

    def test_input_round_trips_preserve_normal_geometry_and_on_top_flag(self):
        for borderless in (False, True):
            for on_top in (False, True):
                for method in ('f11', 'alt_enter', 'doubleclick'):
                    with self.subTest(borderless=borderless, on_top=on_top, method=method):
                        window = self.make_window(borderless, on_top)
                        geometry = window.geometry()

                        def toggle(method=method, window=window):
                            if method == 'f11':
                                QTest.keyClick(window, Qt.Key.Key_F11)
                            elif method == 'alt_enter':
                                QTest.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
                            else:
                                QTest.mouseDClick(window.status, Qt.MouseButton.LeftButton)
                            self.app.processEvents()

                        toggle()
                        self.assertTrue(window.isFullScreen())
                        self.assertEqual(bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint), on_top)
                        toggle()
                        self.assertFalse(window.isFullScreen())
                        self.assertEqual(window.geometry(), geometry)
                        self.assertEqual(bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint), on_top)
                        window.close()
                        self.app.processEvents()

    def test_borderless_maximized_fullscreen_round_trip_preserves_normal_geometry(self):
        window = self.make_window(True, True)
        normal = window.geometry()
        window.showMaximized()
        self.app.processEvents()
        QTest.keyClick(window, Qt.Key.Key_F11)
        self.app.processEvents()
        QTest.keyClick(window, Qt.Key.Key_F11)
        self.app.processEvents()
        self.assertTrue(window.isMaximized())
        window.showNormal()
        self.app.processEvents()
        self.assertEqual(window.geometry(), normal)

    def test_external_fullscreen_from_maximized_and_repeated_toggles(self):
        window = self.make_window(True, True)
        normal = window.geometry()
        window.showMaximized()
        self.app.processEvents()
        window.showFullScreen()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        for _ in range(2):
            QTest.keyClick(window, Qt.Key.Key_F11)
            self.app.processEvents()
            self.assertTrue(window.isMaximized())
            self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            QTest.keyClick(window, Qt.Key.Key_F11)
            self.app.processEvents()
            self.assertTrue(window.isFullScreen())
        window.showMaximized()
        self.app.processEvents()
        self.assertTrue(window.isMaximized())
        window.showNormal()
        self.app.processEvents()
        self.assertEqual(window.geometry(), normal)

    def test_external_normal_exit_and_live_on_top_changes(self):
        window = self.make_window(True, False)
        normal = window.geometry()
        window.showFullScreen()
        self.app.processEvents()
        window.settings = replace(window.settings, always_on_top=True)
        window.apply_live_options()
        self.app.processEvents()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        window.showNormal()
        self.app.processEvents()
        self.assertFalse(window.isFullScreen())
        self.assertFalse(window.isMaximized())
        self.assertEqual(window.geometry(), normal)
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        window.settings = replace(window.settings, always_on_top=False)
        window.apply_live_options()
        self.app.processEvents()
        self.assertEqual(window.geometry(), normal)
        self.assertFalse(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

    def test_fullscreen_round_trip_restores_maximized_state(self):
        for borderless in (False, True):
            with self.subTest(borderless=borderless):
                window = self.make_window(borderless, True)
                normal = window.geometry()
                window.showMaximized()
                self.app.processEvents()
                self.assertTrue(window.isMaximized())
                QTest.keyClick(window, Qt.Key.Key_F11)
                self.app.processEvents()
                self.assertTrue(window.isFullScreen())
                QTest.keyClick(window, Qt.Key.Key_F11)
                self.app.processEvents()
                self.assertTrue(window.isMaximized(), 'fullscreen exit should restore maximized state')
                window.showNormal()
                self.app.processEvents()
                self.assertEqual(window.geometry(), normal)
                window.close()
                self.app.processEvents()
