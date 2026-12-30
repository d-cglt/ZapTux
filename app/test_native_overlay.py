"""Focused tests for the opt-in native HUD overlay."""


import os
import unittest
from dataclasses import replace
from itertools import product
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from app import app_test_support
from app.native_overlay import NativeOverlay
from channels import Channel, Settings


class OverlaySelectionTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.store.save(Settings(fullscreen=False, channels=(Channel(1, 'Fixture', 'file', '/fixture'),), render_mode=None))

    def test_normal_and_unsupported_platform_keep_widget_hud(self):
        for value, platform in ((None, 'xcb'), ('0', 'xcb'), ('1', 'offscreen'), ('1', 'wayland')):
            with self.subTest(value=value, platform=platform), patch.dict(os.environ, {}, clear=False):
                if value is None:
                    os.environ.pop('ZAPTUX_NATIVE_VIDEO', None)
                else:
                    os.environ['ZAPTUX_NATIVE_VIDEO'] = value
                with patch.object(QApplication, 'platformName', return_value=platform), \
                        patch('app.native_overlay.NativeOverlay') as factory:
                    window = self.window()
                    factory.assert_not_called()
                    self.assertIsNone(window.native_overlay)
                    self.assertIs(window.hud.parentWidget(), window.video_area.surface)
                    self.assertIs(window.diagnostics_label.parentWidget(), window.video_area.surface)

    def test_geometry_diagnostic_records_actual_positions(self):
        screen = Mock()
        screen.geometry.return_value = QRect(0, 0, 1920, 1080)
        screen.availableGeometry.return_value = QRect(0, 0, 1920, 1040)
        host = Mock()
        host.mapToGlobal.return_value = QPoint(0, 0)
        host.width.return_value, host.height.return_value = 1920, 1080
        host.window.return_value.isFullScreen.return_value = True
        host.screen.return_value = screen
        overlay = Mock(_running=True, _host=host)
        overlay.isVisible.return_value = True
        overlay.mapToGlobal.return_value = QPoint(0, -40)
        overlay.width.return_value, overlay.height.return_value = 1920, 1080
        overlay.devicePixelRatioF.return_value = 1.0
        overlay.hud.geometry.return_value = QRect(16, 1008, 1888, 56)
        with self.assertLogs('zaptux.audio', level='INFO') as captured:
            NativeOverlay._log_geometry(overlay)
        self.assertIn('host=(0, 0, 1920, 1080)', captured.output[0])
        self.assertIn('overlay=(0, -40, 1920, 1080)', captured.output[0])

    def test_initialization_failure_falls_back_to_widget_hud(self):
        with patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': '1'}), \
                patch.object(QApplication, 'platformName', return_value='xcb'), \
                patch.object(app_test_support.Video, '_native_parent', 123, create=True), \
                patch('app.native_overlay.NativeOverlay', side_effect=RuntimeError('test failure')):
            window = self.window()
            self.assertIsNone(window.native_overlay)
            self.assertIsNone(window.video._native_parent)
            self.assertIs(window.hud.parentWidget(), window.video_area.surface)


class OverlayPointerTests(app_test_support.AppTestCase):
    def test_inactive_overlay_press_activates_host_including_retained_software(self):
        channel = Channel(1, 'Fixture', 'file', '/fixture')
        for late in (False, True):
            with self.subTest(late=late), patch.object(QApplication, 'platformName', return_value='xcb'):
                self.store.save(Settings(fullscreen=False, always_on_top=True, channels=(channel,),
                                         render_mode='software' if late else 'auto'))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                if late:
                    window.settings = replace(window.settings, render_mode='auto')
                    window.apply_live_options()
                overlay = window.native_overlay
                self.assertIsNotNone(overlay)
                assert overlay is not None
                overlay.follow_host()
                overlay.show()
                self.app.processEvents()
                with patch.object(window, 'isActiveWindow', return_value=False), \
                        patch.object(window, 'activateWindow') as activate:
                    QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                    activate.assert_called_once_with()
                window.settings = replace(window.settings, render_mode='software')
                window.apply_live_options()
                self.assertIs(window.native_overlay, overlay)
                self.assertEqual(window.video.render_mode, 'software')
                overlay.follow_host()
                overlay.show()  # Offscreen may activate the tool instead of its owner.
                self.app.processEvents()
                window.hud.update_hud(channel, 'loaded')
                window.hud.show()
                self.assertTrue(window.hud.isVisible())
                with patch.object(window, 'isActiveWindow', return_value=False), \
                        patch.object(window, 'activateWindow') as activate, \
                        patch.object(window, 'navigate') as navigate:
                    QTest.mouseMove(overlay, QPoint(50, 50))
                    QTest.mouseMove(window.hud, window.hud._buttons()['up'].center())
                    activate.assert_not_called()
                    QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                    activate.assert_called_once_with()
                    activate.reset_mock()
                    QTest.mouseClick(window.hud, Qt.MouseButton.LeftButton,
                                     pos=window.hud._buttons()['up'].center())
                    activate.assert_called_once_with()
                    navigate.assert_called_once_with(1)
                    activate.reset_mock()
                    QTest.mouseClick(window.hud, Qt.MouseButton.LeftButton,
                                     pos=QPoint(window.hud.width() - 10, window.hud.height() // 2))
                    activate.assert_called_once_with()
                    activate.reset_mock()
                    QTest.mouseClick(overlay, Qt.MouseButton.RightButton, pos=QPoint(50, 50))
                    activate.assert_called_once_with()
                    activate.reset_mock()
                    with patch.object(window, 'isActiveWindow', return_value=True):
                        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                    activate.assert_not_called()
                    with patch.object(window, 'toggle_fullscreen') as toggle:
                        QTest.mouseDClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                        activate.assert_called_once_with()
                        toggle.assert_called_once_with()
                    activate.reset_mock()
                    with patch.object(window, 'isMinimized', return_value=True):
                        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                    activate.assert_not_called()
                    with patch.object(overlay, 'isVisible', return_value=False):
                        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                    activate.assert_not_called()
                window.close()
                self.app.processEvents()

    def test_modal_blocks_overlay_and_hud_input_without_activation(self):
        channel = Channel(1, 'Fixture', 'file', '/fixture')
        self.store.save(Settings(fullscreen=False, always_on_top=True, channels=(channel,), render_mode='auto'))
        with patch.object(QApplication, 'platformName', return_value='xcb'):
            window = self.window()
            window.show_initial()
            overlay = window.native_overlay
            assert overlay is not None
            overlay.show()
            window.hud.update_hud(channel, 'loaded')
            window.hud.show()
            self.app.processEvents()
            with patch.object(QApplication, 'activeModalWidget', return_value=object()), \
                    patch.object(window, 'isActiveWindow', return_value=False), \
                    patch.object(window, 'activateWindow') as activate, \
                    patch.object(window, 'navigate') as navigate, \
                    patch.object(window, 'toggle_fullscreen') as toggle:
                QTest.mouseClick(window.hud, Qt.MouseButton.LeftButton,
                                 pos=window.hud._buttons()['up'].center())
                QTest.mouseDClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
                activate.assert_not_called()
                navigate.assert_not_called()
                toggle.assert_not_called()

    def test_initial_and_late_overlay_route_gestures_and_leave_hud_controls_alone(self):
        for late in (False, True):
            with self.subTest(late=late), patch.object(QApplication, 'platformName', return_value='xcb'):
                channel = Channel(1, 'Fixture', 'file', '/fixture')
                self.store.save(Settings(fullscreen=False, borderless_windowed=True, always_on_top=True,
                                         render_mode='software' if late else 'auto', channels=(channel,)))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                if late:
                    self.assertIsNone(window.native_overlay)
                    window.settings = replace(window.settings, render_mode='auto')
                    window.apply_live_options()
                overlay = window.native_overlay
                self.assertIsNotNone(overlay)
                assert overlay is not None
                overlay.follow_host()
                # Offscreen may activate the tool instead of its owner.
                overlay.show()
                self.app.processEvents()
                self.assertTrue(overlay.hasMouseTracking())
                window.hud.update_hud(channel, 'loaded')
                window.hud.hide()
                window.hud._mouse_anchor = None

                def send(kind, global_pos, button=Qt.MouseButton.NoButton, buttons=Qt.MouseButton.NoButton,
                         overlay=overlay):
                    local = overlay.mapFromGlobal(global_pos)
                    event = QMouseEvent(kind, QPointF(local), QPointF(global_pos), button, buttons,
                                        Qt.KeyboardModifier.NoModifier)
                    QApplication.sendEvent(overlay, event)

                center = window.mapToGlobal(QPoint(window.width() // 2, window.height() // 2))
                send(QEvent.Type.MouseMove, center)
                send(QEvent.Type.MouseMove, center + QPoint(20, 0))
                self.assertTrue(window.hud.isVisible())
                with patch.object(window, 'toggle_fullscreen') as toggle:
                    send(QEvent.Type.MouseButtonDblClick, center, Qt.MouseButton.LeftButton,
                         Qt.MouseButton.LeftButton)
                    toggle.assert_called_once()
                    hud_point = window.hud.mapToGlobal(window.hud.rect().center())
                    send(QEvent.Type.MouseButtonDblClick, hud_point, Qt.MouseButton.LeftButton,
                         Qt.MouseButton.LeftButton)
                    toggle.assert_called_once()
                with patch.object(window, 'navigate') as navigate:
                    QTest.mouseClick(window.hud, Qt.MouseButton.LeftButton,
                                     pos=window.hud._buttons()['up'].center())
                    navigate.assert_called_once_with(1)
                window.hud.hide()
                start = window.pos()
                send(QEvent.Type.MouseButtonPress, center, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
                send(QEvent.Type.MouseMove, center + QPoint(30, 20), buttons=Qt.MouseButton.LeftButton)
                self.assertEqual(window.pos(), start + QPoint(30, 20))
                send(QEvent.Type.MouseButtonRelease, center + QPoint(30, 20), Qt.MouseButton.LeftButton)
                self.assertIsNone(window.borderless_custom_move)
                corner = window.mapToGlobal(QPoint(12, 12))
                send(QEvent.Type.MouseButtonPress, corner, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
                send(QEvent.Type.MouseMove, corner + QPoint(20, 20), buttons=Qt.MouseButton.LeftButton)
                self.assertIsNotNone(window.borderless_custom_resize)
                send(QEvent.Type.MouseButtonRelease, corner + QPoint(20, 20), Qt.MouseButton.LeftButton)
                self.assertIsNone(window.borderless_custom_resize)
                window.close()
                self.app.processEvents()


class OverlayVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = QApplication.instance() or QApplication([])
        assert isinstance(app, QApplication)
        cls.app = app
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.window = QWidget()
        self.window.resize(640, 480)
        self.host = QWidget(self.window)
        self.host.setGeometry(10, 20, 600, 400)

        self.overlay = NativeOverlay(self.host)
        # The offscreen plugin activates tool windows despite WA_ShowWithoutActivating.
        # Mock only mapping; keep real Qt activation, modality and geometry events.
        self.show_mock = Mock()
        self.hide_mock = Mock()
        self.overlay.show = self.show_mock
        self.overlay.hide = self.hide_mock
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        self.overlay.follow_host()
        self.assertTrue(self.window.isActiveWindow())
        self.show_mock.assert_called()
        self.show_mock.reset_mock()
        self.hide_mock.reset_mock()

    def tearDown(self):
        self.overlay.shutdown()
        self.window.close()
        self.app.processEvents()

    def test_modal_hides_immediately_and_restores_after_close(self):
        dialog = QDialog(self.window)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.show()
        self.hide_mock.assert_called()
        self.app.processEvents()
        self.show_mock.reset_mock()
        self.overlay.follow_host()
        self.show_mock.assert_not_called()
        dialog.close()
        self.window.activateWindow()
        QTest.qWait(20)
        self.show_mock.assert_called()

    def test_nested_modals_do_not_restore_overlay_until_all_are_closed(self):
        first = QDialog(self.window)
        first.setWindowModality(Qt.WindowModality.ApplicationModal)
        first.show()
        second = QDialog(first)
        second.setWindowModality(Qt.WindowModality.ApplicationModal)
        second.show()
        self.app.processEvents()
        self.show_mock.reset_mock()
        second.close()
        QTest.qWait(20)
        self.overlay.follow_host()
        self.show_mock.assert_not_called()
        first.close()
        self.window.activateWindow()
        QTest.qWait(20)
        self.show_mock.assert_called()

    def test_inactive_application_does_not_show_even_if_host_reports_active(self):
        with patch.object(QApplication, 'applicationState', return_value=Qt.ApplicationState.ApplicationInactive):
            self.overlay.follow_host()
        self.hide_mock.assert_called()
        self.show_mock.assert_not_called()

    def test_visibility_state_matrix(self):
        flags = self.window.windowFlags()
        for topmost, app_active, host_active, visible, minimized, modal in product((False, True), repeat=6):
            with self.subTest(topmost=topmost, app_active=app_active, host_active=host_active,
                              visible=visible, minimized=minimized, modal=modal), \
                    patch.object(self.window, 'windowFlags', return_value=(
                        flags | Qt.WindowType.WindowStaysOnTopHint if topmost else
                        flags & ~Qt.WindowType.WindowStaysOnTopHint)), \
                    patch.object(self.host, 'isVisible', return_value=visible), \
                    patch.object(self.window, 'isMinimized', return_value=minimized), \
                    patch.object(self.window, 'isActiveWindow', return_value=host_active), \
                    patch.object(QApplication, 'applicationState', return_value=(
                        Qt.ApplicationState.ApplicationActive if app_active else
                        Qt.ApplicationState.ApplicationInactive)), \
                    patch.object(QApplication, 'activeModalWidget', return_value=object() if modal else None):
                self.show_mock.reset_mock()
                self.hide_mock.reset_mock()
                self.overlay.follow_host()
                expected = visible and not minimized and not modal and (topmost or (app_active and host_active))
                self.assertEqual(self.show_mock.called, expected)
                self.assertEqual(self.hide_mock.called, not expected)

    def test_deactivation_events_hide_immediately_only_when_not_topmost(self):
        flags = self.window.windowFlags()
        for topmost, kind, watched in product(
                (False, True), (QEvent.Type.ApplicationDeactivate, QEvent.Type.WindowDeactivate),
                (self.window,)):
            with self.subTest(topmost=topmost, kind=kind), \
                    patch.object(self.window, 'windowFlags', return_value=(
                        flags | Qt.WindowType.WindowStaysOnTopHint if topmost else
                        flags & ~Qt.WindowType.WindowStaysOnTopHint)):
                self.hide_mock.reset_mock()
                self.overlay.eventFilter(watched, QEvent(kind))
                self.assertEqual(self.hide_mock.called, not topmost)

    def test_topmost_host_still_hides_immediately_for_modal_hide_and_minimize(self):
        flags = self.window.windowFlags() | Qt.WindowType.WindowStaysOnTopHint
        dialog = QDialog(self.window)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        with patch.object(self.window, 'windowFlags', return_value=flags):
            for watched, kind in ((dialog, QEvent.Type.Show), (self.host, QEvent.Type.Hide),
                                  (self.window, QEvent.Type.Hide),
                                  (self.window, QEvent.Type.WindowStateChange)):
                with self.subTest(watched=watched, kind=kind), \
                        patch.object(self.window, 'isMinimized', return_value=True):
                    self.hide_mock.reset_mock()
                    self.overlay.eventFilter(watched, QEvent(kind))
                    self.hide_mock.assert_called_once()

    def test_topmost_with_real_activation_modal_and_minimize_events(self):
        self.window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        other = QWidget()
        dialog = QDialog(self.window)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        try:
            other.show()
            other.activateWindow()
            self.app.processEvents()
            self.assertFalse(self.window.isActiveWindow())
            self.hide_mock.reset_mock()
            self.show_mock.reset_mock()
            self.overlay.follow_host()
            self.show_mock.assert_called_once()
            self.hide_mock.assert_not_called()
            dialog.show()
            self.hide_mock.assert_called()
            dialog.close()
            self.app.processEvents()
            self.hide_mock.reset_mock()
            self.window.showMinimized()
            self.hide_mock.assert_called()
        finally:
            dialog.close()
            other.close()

    def test_shutdown_disables_queued_follow(self):
        self.overlay.shutdown()
        self.show_mock.reset_mock()
        self.app.processEvents()
        self.overlay.follow_host()
        self.show_mock.assert_not_called()

    def test_another_window_hides_overlay_and_host_reactivation_restores_it(self):
        other = QWidget()
        try:
            other.show()
            other.activateWindow()
            self.app.processEvents()
            self.hide_mock.assert_called()
            self.show_mock.reset_mock()
            self.overlay.follow_host()
            self.show_mock.assert_not_called()
            self.window.activateWindow()
            QTest.qWait(20)
            self.show_mock.assert_called()
        finally:
            other.close()

    def test_fullscreen_geometry_tracks_host_and_hidden_host_stays_hidden(self):
        self.assertTrue(self.overlay.windowFlags() & Qt.WindowType.X11BypassWindowManagerHint)
        self.window.showFullScreen()
        self.window.activateWindow()
        self.app.processEvents()
        self.overlay.follow_host()
        self.assertEqual(self.overlay.pos(), self.host.mapToGlobal(QPoint(0, 0)))
        self.assertEqual(self.overlay.size(), self.host.size())
        self.hide_mock.reset_mock()
        self.show_mock.reset_mock()
        self.window.hide()
        self.hide_mock.assert_called()
        self.app.processEvents()
        self.overlay.follow_host()
        self.show_mock.assert_not_called()


@unittest.skipUnless(os.environ.get('DISPLAY') and os.environ.get('QT_QPA_PLATFORM') == 'xcb',
                     'requires explicit Qt XCB and an X11 display')
class XcbOverlayTests(app_test_support.AppTestCase):
    def test_real_hud_follow_signals_and_shutdown(self):
        self.store.save(Settings(fullscreen=False, channels=(Channel(1, 'Fixture', 'file', '/fixture'),),
                                 playback_diagnostics=True))
        with patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': '1'}):
            window = self.window()
        overlay = window.native_overlay
        self.assertIsNotNone(overlay)
        assert overlay is not None
        self.assertTrue(overlay.windowFlags() & Qt.WindowType.X11BypassWindowManagerHint)
        self.assertIs(window.hud.parentWidget(), overlay)
        self.assertIs(window.diagnostics_label.parentWidget(), overlay)
        window.show()
        self.wait_for(lambda: overlay.isVisible() and window.hud.isVisible() and
                      overlay.pos() == window.video_area.surface.mapToGlobal(QPoint(0, 0)))
        self.assertEqual(overlay.pos(), window.video_area.surface.mapToGlobal(QPoint(0, 0)))
        self.assertEqual(overlay.size(), window.video_area.surface.size())
        self.assertTrue(window.diagnostics_label.isVisible())
        self.assertIn('Rendering:', window.diagnostics_label.text())

        window.hud.hide()
        window.hud.show()
        with patch.object(window, 'navigate') as navigate:
            QTest.mouseClick(window.hud, Qt.MouseButton.LeftButton,
                             pos=window.hud._buttons()['up'].center())
            navigate.assert_called_once_with(1)
        window.resize(700, 400)
        self.wait_for(lambda: overlay.size() == window.video_area.surface.size())
        window.video_area.set_aspect('4:3')
        self.wait_for(lambda: overlay.size() == window.video_area.surface.size() and
                      overlay.pos() == window.video_area.surface.mapToGlobal(QPoint(0, 0)))
        window.showFullScreen()
        self.wait_for(lambda: overlay.size() == window.video_area.surface.size() and
                      overlay.mapToGlobal(QPoint(0, 0)) == window.video_area.surface.mapToGlobal(QPoint(0, 0)))
        self.assertEqual(window.hud.geometry().bottom(), overlay.height() - 17)
        window.showNormal()
        self.wait_for(lambda: overlay.size() == window.video_area.surface.size() and
                      overlay.mapToGlobal(QPoint(0, 0)) == window.video_area.surface.mapToGlobal(QPoint(0, 0)))
        window.hide()
        self.wait_for(lambda: not overlay.isVisible())
        window.show()
        self.wait_for(lambda: overlay.isVisible())
        window.close()
        self.assertFalse(overlay._running)
        self.assertFalse(overlay.isVisible())
