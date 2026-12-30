"""Native move and resize gestures for borderless windows."""

from dataclasses import replace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider

from app import app_test_support
from app.window_shape import rounded_window_region
from channels import Channel, Settings


class BorderlessDragTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.store.save(Settings(fullscreen=False, borderless_windowed=True, render_mode='software',
                                 channels=(Channel(1, 'One', 'file', '/one'),)))
        self.win = self.window()
        self.win.show_initial()
        self.app.processEvents()
        self.win.hud.hide()
        self.handle = Mock()
        self.handle.startSystemMove.return_value = True
        self.handle.startSystemResize.return_value = True
        patcher = patch.object(self.win, 'windowHandle', return_value=self.handle)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mouse(self, watched, kind, pos, button=Qt.MouseButton.NoButton,
              buttons=Qt.MouseButton.NoButton):
        global_pos = self.win.mapToGlobal(pos)
        local = watched.mapFromGlobal(global_pos)
        event = QMouseEvent(kind, QPointF(local), QPointF(global_pos), button, buttons,
                            Qt.KeyboardModifier.NoModifier)
        return self.win.eventFilter(watched, event)

    def drag(self, watched, pos):
        self.mouse(watched, QEvent.Type.MouseButtonPress, pos, Qt.MouseButton.LeftButton,
                   Qt.MouseButton.LeftButton)
        return self.mouse(watched, QEvent.Type.MouseMove, pos + QPoint(20, 20),
                          buttons=Qt.MouseButton.LeftButton)

    def test_volume_slider_drag_does_not_move_window(self):
        self.win.menu.popup(self.win.mapToGlobal(QPoint(100, 100)))
        self.app.processEvents()
        slider = self.win.volume_slider
        slider.setValue(30)
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        handle = slider.style().subControlRect(QStyle.ComplexControl.CC_Slider, option,
                                               QStyle.SubControl.SC_SliderHandle, slider)
        start = handle.center()
        end = start + QPoint(50, 0)
        original_pos = self.win.pos()
        with patch('main.QApplication.platformName', return_value='xcb'), \
                patch.object(self.win, 'toggle_fullscreen') as toggle:
            QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=start)
            global_pos = slider.mapToGlobal(end)
            move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(global_pos),
                               Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                               Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(slider, move)
            QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=end)
            self.assertGreater(slider.value(), 30)
            self.assertEqual(self.win.video.volume, slider.value())
            self.assertEqual(self.win.pos(), original_pos)
            self.assertIsNone(self.win.borderless_drag)
            self.assertIsNone(self.win.borderless_custom_move)
            self.handle.startSystemMove.assert_not_called()
            self.handle.startSystemResize.assert_not_called()
            QTest.mouseDClick(slider, Qt.MouseButton.LeftButton, pos=end)
            toggle.assert_not_called()

    def test_edges_and_corners_from_each_surface(self):
        w, h = self.win.width(), self.win.height()
        cases = [((12, 12), Qt.Edge.LeftEdge | Qt.Edge.TopEdge),
                 ((w - 13, 12), Qt.Edge.RightEdge | Qt.Edge.TopEdge),
                 ((12, h - 13), Qt.Edge.LeftEdge | Qt.Edge.BottomEdge),
                 ((w - 13, h - 13), Qt.Edge.RightEdge | Qt.Edge.BottomEdge)]
        for surface in (self.win, self.win.video_area, self.win.video_area.surface,
                        self.win.video, self.win.status):
            for (x, y), edges in cases:
                with self.subTest(surface=surface, point=(x, y)):
                    self.handle.reset_mock()
                    self.assertTrue(rounded_window_region(w, h).contains(QPoint(x, y)))
                    self.assertTrue(self.drag(surface, QPoint(x, y)))
                    self.handle.startSystemResize.assert_called_once_with(edges)
                    self.handle.startSystemMove.assert_not_called()

    def test_bottom_corner_remains_usable_with_visible_banner(self):
        self.win.hud.reposition()
        self.win.hud.show()
        self.app.processEvents()
        point = QPoint(12, self.win.height() - 13)
        self.assertTrue(rounded_window_region(self.win.width(), self.win.height()).contains(point))
        self.mouse(self.win.video, QEvent.Type.MouseButtonPress, point, Qt.MouseButton.LeftButton,
                   Qt.MouseButton.LeftButton)
        self.mouse(self.win.video, QEvent.Type.MouseMove, point + QPoint(20, -20),
                   buttons=Qt.MouseButton.LeftButton)
        self.handle.startSystemResize.assert_called_once_with(Qt.Edge.LeftEdge | Qt.Edge.BottomEdge)

    def test_xcb_borderless_move_avoids_system_snap_and_stops_on_release(self):
        self.win.setGeometry(120, 100, 640, 360)
        self.app.processEvents()
        origin = self.win.mapToGlobal(QPoint(300, 150))

        def send(kind, point, button, buttons):
            local = self.win.video.mapFromGlobal(point)
            event = QMouseEvent(kind, QPointF(local), QPointF(point), button, buttons,
                                Qt.KeyboardModifier.NoModifier)
            return self.win.eventFilter(self.win.video, event)

        with patch('main.QApplication.platformName', return_value='xcb'):
            send(QEvent.Type.MouseButtonPress, origin, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
            self.assertTrue(send(QEvent.Type.MouseMove, origin + QPoint(300, 50),
                                 Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton))
            self.assertEqual(self.win.pos(), QPoint(420, 150))
            self.handle.startSystemMove.assert_not_called()
            send(QEvent.Type.MouseButtonRelease, origin + QPoint(300, 50),
                 Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
            send(QEvent.Type.MouseMove, origin + QPoint(400, 50), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)
            self.assertEqual(self.win.pos(), QPoint(420, 150))
            self.assertIsNone(self.win.borderless_custom_move)

    def test_xcb_borderless_move_cancels_on_style_change(self):
        with patch('main.QApplication.platformName', return_value='xcb'), \
                patch('app.native_overlay.NativeOverlay') as overlay:
            self.assertTrue(self.drag(self.win.video, QPoint(100, 100)))
            self.assertIsNotNone(self.win.borderless_custom_move)
            self.win.settings = replace(self.win.settings, borderless_windowed=False)
            self.win.apply_live_options()
            self.assertIsNone(self.win.borderless_custom_move)
            overlay.assert_not_called()

    def test_move_threshold_release_and_double_click(self):
        point = QPoint(self.win.width() // 2, self.win.height() // 2)
        self.mouse(self.win.video, QEvent.Type.MouseButtonPress, point, Qt.MouseButton.LeftButton,
                   Qt.MouseButton.LeftButton)
        self.mouse(self.win.video, QEvent.Type.MouseMove, point + QPoint(1, 0),
                   buttons=Qt.MouseButton.LeftButton)
        self.handle.startSystemMove.assert_not_called()
        with patch.object(self.win, 'toggle_fullscreen') as toggle:
            self.mouse(self.win.video, QEvent.Type.MouseButtonDblClick, point, Qt.MouseButton.LeftButton,
                       Qt.MouseButton.LeftButton)
            toggle.assert_called_once()
        self.mouse(self.win.video, QEvent.Type.MouseMove, point + QPoint(30, 0),
                   buttons=Qt.MouseButton.LeftButton)
        self.handle.startSystemMove.assert_not_called()
        self.assertTrue(self.drag(self.win.video, point))
        self.handle.startSystemMove.assert_called_once_with()
        self.handle.reset_mock()
        self.mouse(self.win.video, QEvent.Type.MouseButtonPress, point, Qt.MouseButton.LeftButton,
                   Qt.MouseButton.LeftButton)
        self.mouse(self.win.video, QEvent.Type.MouseButtonRelease, point, Qt.MouseButton.LeftButton)
        self.mouse(self.win.video, QEvent.Type.MouseMove, point + QPoint(30, 0),
                   buttons=Qt.MouseButton.LeftButton)
        self.handle.startSystemMove.assert_not_called()

    def test_hud_and_other_modes_are_not_intercepted(self):
        self.win.hud.reposition()
        self.win.hud.show()
        self.app.processEvents()
        point = self.win.mapFromGlobal(self.win.hud.mapToGlobal(self.win.hud.rect().center()))
        self.assertFalse(self.drag(self.win.video, point))
        self.handle.startSystemMove.assert_not_called()
        self.handle.startSystemResize.assert_not_called()
        with patch.object(self.win, 'navigate') as navigate:
            QTest.mouseClick(self.win.hud, Qt.MouseButton.LeftButton,
                             pos=self.win.hud._buttons()['up'].center())
            navigate.assert_called_once_with(1)
        with patch.object(self.win, 'toggle_fullscreen') as toggle:
            self.mouse(self.win.video, QEvent.Type.MouseButtonDblClick, point, Qt.MouseButton.LeftButton,
                       Qt.MouseButton.LeftButton)
            toggle.assert_not_called()
        self.win.hud.hide()
        point = QPoint(50, 50)
        self.win.settings = replace(self.win.settings, borderless_windowed=False)
        self.win.apply_live_options()
        self.assertTrue(self.drag(self.win.video, point))
        self.handle.startSystemMove.assert_called_once_with()
        self.handle.reset_mock()
        self.win.settings = replace(self.win.settings, borderless_windowed=True)
        self.win.apply_live_options()
        self.win.showFullScreen()
        self.app.processEvents()
        self.assertFalse(self.drag(self.win.video, point))
        self.handle.startSystemMove.assert_not_called()
        self.handle.startSystemResize.assert_not_called()

    def test_decorated_edges_move_instead_of_resize(self):
        self.win.settings = replace(self.win.settings, borderless_windowed=False)
        for surface in (self.win.video_area, self.win.video_area.surface, self.win.video, self.win.status):
            with self.subTest(surface=surface):
                self.handle.reset_mock()
                self.assertTrue(self.drag(surface, QPoint(0, 0)))
                self.handle.startSystemMove.assert_called_once_with()
                self.handle.startSystemResize.assert_not_called()

    def test_resize_cursor_shapes_and_reset(self):
        w, h = self.win.width(), self.win.height()
        cases = [((0, h // 2), Qt.CursorShape.ArrowCursor),
                 ((w - 1, h // 2), Qt.CursorShape.ArrowCursor),
                 ((w // 2, 0), Qt.CursorShape.ArrowCursor),
                 ((w // 2, h - 1), Qt.CursorShape.ArrowCursor),
                 ((12, 12), Qt.CursorShape.SizeFDiagCursor),
                 ((w - 13, h - 13), Qt.CursorShape.SizeFDiagCursor),
                 ((w - 13, 12), Qt.CursorShape.SizeBDiagCursor),
                 ((12, h - 13), Qt.CursorShape.SizeBDiagCursor),
                 ((28, 12), Qt.CursorShape.ArrowCursor)]
        for pos, shape in cases:
            with self.subTest(pos=pos):
                self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(*pos))
                self.assertEqual(self.win.video.cursor().shape(), shape)
        self.mouse(self.win, QEvent.Type.MouseMove, QPoint(0, 0))
        self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(50, 50))
        self.assertEqual(self.win.video.cursor().shape(), Qt.CursorShape.ArrowCursor)
        self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(0, 0))
        self.win.eventFilter(self.win.video, QEvent(QEvent.Type.Leave))
        self.assertEqual(self.win.video.cursor().shape(), Qt.CursorShape.ArrowCursor)
        self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(0, 0))
        self.win.showFullScreen()
        self.app.processEvents()
        self.assertEqual(self.win.video.cursor().shape(), Qt.CursorShape.ArrowCursor)

    def test_cursor_resets_over_hud_and_in_decorated_mode(self):
        self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(0, 0))
        self.win.hud.reposition()
        self.win.hud.show()
        point = self.win.mapFromGlobal(self.win.hud.mapToGlobal(self.win.hud.rect().center()))
        self.mouse(self.win.video, QEvent.Type.MouseMove, point)
        self.assertEqual(self.win.video.cursor().shape(), Qt.CursorShape.ArrowCursor)
        self.win.hud.hide()
        self.win.settings = replace(self.win.settings, borderless_windowed=False)
        self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(0, 0))
        self.assertEqual(self.win.video.cursor().shape(), Qt.CursorShape.ArrowCursor)

    def test_xcb_corner_resize_keeps_anchor_and_returns_to_original_geometry(self):
        for left, top in ((True, True), (False, True), (True, False), (False, False)):
            with self.subTest(left=left, top=top), patch('main.QApplication.platformName', return_value='xcb'):
                self.win.setGeometry(120, 100, 800, 450)
                self.app.processEvents()
                before = self.win.geometry()
                corner = QPoint(12 if left else 787, 12 if top else 437)
                origin = self.win.mapToGlobal(corner)

                def send(kind, global_pos, button, buttons):
                    local = self.win.video.mapFromGlobal(global_pos)
                    event = QMouseEvent(kind, QPointF(local), QPointF(global_pos), button, buttons,
                                        Qt.KeyboardModifier.NoModifier)
                    self.win.eventFilter(self.win.video, event)

                send(QEvent.Type.MouseButtonPress, origin, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
                for delta in (QPoint(30 if left else -30, 30 if top else -30),
                              QPoint(1000 if left else -1000, 1000 if top else -1000), QPoint(0, 0)):
                    send(QEvent.Type.MouseMove, origin + delta, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
                    geometry = self.win.geometry()
                    self.assertEqual(geometry.right() if left else geometry.left(),
                                     before.right() if left else before.left())
                    self.assertEqual(geometry.bottom() if top else geometry.top(),
                                     before.bottom() if top else before.top())
                self.assertEqual(self.win.geometry(), before)
                send(QEvent.Type.MouseButtonRelease, origin, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
                self.assertIsNone(self.win.borderless_custom_resize)
                self.handle.startSystemResize.assert_not_called()

    def test_xcb_resize_cancels_when_style_changes(self):
        with patch('main.QApplication.platformName', return_value='xcb'), \
                patch('app.native_overlay.NativeOverlay') as overlay:
            self.assertTrue(self.drag(self.win.video, QPoint(12, 12)))
            self.assertIsNotNone(self.win.borderless_custom_resize)
            self.win.settings = replace(self.win.settings, borderless_windowed=False)
            self.win.apply_live_options()
            self.assertIsNone(self.win.borderless_custom_resize)
            geometry = self.win.geometry()
            self.mouse(self.win.video, QEvent.Type.MouseMove, QPoint(200, 200),
                       buttons=Qt.MouseButton.LeftButton)
            self.assertEqual(self.win.geometry(), geometry)
            overlay.assert_not_called()

    def test_resize_crossing_opposite_edges_keeps_original_anchor(self):
        self.win.setGeometry(120, 100, 800, 450)
        self.app.processEvents()
        anchor = self.win.geometry().topLeft()
        self.assertTrue(self.drag(self.win.video, QPoint(self.win.width() - 13, self.win.height() - 13)))
        self.win.setGeometry(120, 100, 320, 180)
        self.app.processEvents()
        for x, y in ((100, 100), (120, 80), (100, 80)):
            with self.subTest(x=x, y=y):
                self.win.move(x, y)
                self.app.processEvents()
                self.assertEqual(self.win.geometry().topLeft(), anchor)
                self.assertEqual((self.win.width(), self.win.height()), (320, 180))
        self.win.resize(640, 360)
        self.app.processEvents()
        self.assertEqual(self.win.geometry().topLeft(), anchor)
        self.mouse(self.win.video, QEvent.Type.MouseButtonRelease, QPoint(12, 12), Qt.MouseButton.LeftButton)
        self.win.move(150, 140)
        self.assertEqual(self.win.geometry().topLeft(), QPoint(150, 140))


    def test_corner_resize_at_minimum_does_not_grow_from_one_axis(self):
        self.win.setGeometry(120, 100, 800, 450)
        self.app.processEvents()
        self.assertTrue(self.drag(self.win.video, QPoint(self.win.width() - 13, self.win.height() - 13)))
        self.win.resize(320, 180)
        self.win.resize(640, 180)
        self.app.processEvents()
        self.assertEqual(self.win.geometry().getRect(), (120, 100, 320, 180))
        self.win.resize(320, 360)
        self.app.processEvents()
        self.assertEqual(self.win.geometry().getRect(), (120, 100, 320, 180))

    def test_resize_state_clears_after_release_and_rejected_start(self):
        corner = QPoint(12, 12)
        self.assertTrue(self.drag(self.win.video, corner))
        self.assertEqual(self.win.borderless_resize_edges, Qt.Edge.LeftEdge | Qt.Edge.TopEdge)
        self.mouse(self.win.video, QEvent.Type.MouseButtonRelease, corner, Qt.MouseButton.LeftButton)
        self.assertEqual(self.win.borderless_resize_edges, Qt.Edge(0))
        self.handle.startSystemResize.return_value = False
        self.assertFalse(self.drag(self.win.video, corner))
        self.assertEqual(self.win.borderless_resize_edges, Qt.Edge(0))

    def test_rejected_native_move_does_not_consume_mouse_move(self):
        self.handle.startSystemMove.return_value = False
        self.assertFalse(self.drag(self.win.video, QPoint(100, 100)))
        self.handle.startSystemMove.assert_called_once_with()
