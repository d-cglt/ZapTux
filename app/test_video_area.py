"""Offscreen geometry and overlay tests for the reusable viewing area."""

import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QStackedLayout, QVBoxLayout, QWidget

from app.hud import Hud
from app.video_area import VideoArea


class VideoAreaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = VideoArea()
        self.area.resize(1000, 600)
        self.area.show()
        self.app.processEvents()

    def tearDown(self):
        self.area.close()
        self.app.processEvents()

    def test_modes_resize_and_center(self):
        self.assertEqual(self.area.surface.geometry(), QRect(0, 0, 1000, 600))
        self.area.set_aspect('16:9')
        self.assertEqual(self.area.surface.geometry(), QRect(0, 19, 1000, 562))
        self.area.set_aspect('4:3')
        self.assertEqual(self.area.surface.geometry(), QRect(100, 0, 800, 600))
        self.area.resize(600, 1000)
        self.app.processEvents()
        self.assertEqual(self.area.surface.geometry(), QRect(0, 275, 600, 450))
        self.area.set_aspect('auto')
        self.assertEqual(self.area.surface.geometry(), QRect(0, 0, 600, 1000))

    def test_bars_are_black_and_stack_fills_surface(self):
        video = QWidget()
        video.setStyleSheet('background: red')
        self.area.stack.addWidget(video)
        self.area.set_aspect('4:3')
        self.app.processEvents()
        image = self.area.grab().toImage()
        self.assertEqual(image.pixelColor(10, 300), Qt.GlobalColor.black)
        self.assertEqual(image.pixelColor(990, 300), Qt.GlobalColor.black)
        self.assertEqual(image.pixelColor(500, 300), Qt.GlobalColor.red)
        self.assertEqual(video.geometry(), self.area.surface.rect())
        self.assertEqual(self.area.stack.stackingMode(), QStackedLayout.StackingMode.StackAll)

    def test_hud_stays_inside_surface_after_resize_and_aspect_change(self):
        hud = Hud(self.area.surface)
        self.area.set_aspect('4:3')
        hud.reposition()
        self.assertTrue(self.area.surface.rect().contains(hud.geometry()))
        self.area.resize(500, 800)
        self.app.processEvents()
        self.assertTrue(self.area.surface.rect().contains(hud.geometry()))
        self.area.set_aspect('16:9')
        self.app.processEvents()
        self.assertTrue(self.area.surface.rect().contains(hud.geometry()))
        self.assertEqual(hud.geometry().bottom(), self.area.surface.height() - 17)

    def test_invalid_mode_does_not_change_state(self):
        self.area.set_aspect('4:3')
        geometry = self.area.surface.geometry()
        with self.assertRaises(ValueError):
            self.area.set_aspect('1:1')
        self.assertEqual(self.area.aspect, '4:3')
        self.assertEqual(self.area.surface.geometry(), geometry)

    def test_parent_window_is_not_aspect_constrained(self):
        window = QWidget()
        layout = QVBoxLayout(window)
        area = VideoArea(aspect='16:9')
        layout.addWidget(area)
        window.resize(320, 700)
        window.show()
        self.app.processEvents()
        self.assertEqual(window.size().width(), 320)
        self.assertEqual(window.size().height(), 700)
        self.assertLess(area.surface.height(), area.height())
        window.resize(900, 300)
        self.app.processEvents()
        self.assertEqual(window.size().width(), 900)
        self.assertEqual(window.size().height(), 300)
        self.assertLess(area.surface.width(), area.width())
        window.close()


if __name__ == '__main__':
    unittest.main()
