"""Rounded borderless window rendering and state transitions."""

from dataclasses import replace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

from app import app_test_support
from app.hud import BANNER_RADIUS, banner_margin
from app.window_shape import RoundedWindowEffect, rounded_window_region
from channels import Channel, Settings


class WindowShapeTests(app_test_support.AppTestCase):
    def test_nested_radius_adds_banner_margin(self):
        for width, height in ((160, 90), (800, 450)):
            with self.subTest(width=width):
                radius = BANNER_RADIUS + banner_margin(width, height)
                region = rounded_window_region(width, height)
                self.assertFalse(region.contains(QPoint(0, 0)))
                self.assertFalse(region.contains(QPoint(BANNER_RADIUS, 0)))
                self.assertTrue(region.contains(QPoint(radius, 0)))
                self.assertTrue(region.contains(QPoint(width // 2, height // 2)))

    def test_effect_renders_subtree_at_device_pixel_ratios_and_after_resize(self):
        container = QWidget()
        container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        parent = QWidget(container)
        parent.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        child = QWidget(parent)
        child.setStyleSheet('background: rgba(200, 30, 20, 128);')
        opaque = QWidget(child)
        opaque.setStyleSheet('background: rgb(20, 30, 200);')
        opaque.setGeometry(40, 30, 20, 20)
        effect = RoundedWindowEffect()
        parent.setGraphicsEffect(effect)
        container.show()
        parent.show()
        self.addCleanup(container.close)

        for width, height in ((160, 90), (500, 300)):
            container.resize(width + 20, height + 20)
            parent.setGeometry(10, 10, width, height)
            child.setGeometry(parent.rect())
            child.show()
            self.app.processEvents()
            for dpr in (1, 2):
                with self.subTest(size=(width, height), dpr=dpr):
                    def render(width=width, height=height, dpr=dpr):
                        # A nonzero target offset exercises device-coordinate placement.
                        image = QImage((width + 20) * dpr, (height + 20) * dpr,
                                       QImage.Format.Format_ARGB32_Premultiplied)
                        image.setDevicePixelRatio(dpr)
                        image.fill(Qt.GlobalColor.transparent)
                        painter = QPainter(image)
                        container.render(painter, QPoint())
                        painter.end()
                        return image

                    effect.setEnabled(True)
                    image = render()
                    alpha = lambda x, y, image=image, dpr=dpr: QColor.fromRgba(
                        image.pixel((x + 10) * dpr, (y + 10) * dpr)).alpha()
                    for x, y in ((0, 0), (width - 1, 0),
                                 (0, height - 1), (width - 1, height - 1)):
                        self.assertEqual(alpha(x, y), 0)
                    self.assertEqual(alpha(width // 2, height // 2), 128)
                    self.assertEqual(alpha(50, 40), 255)
                    corner = [QColor.fromRgba(image.pixel(10 * dpr + x, 10 * dpr + y)).alpha()
                              for y in range(24 * dpr) for x in range(24 * dpr)]
                    self.assertTrue(any(0 < value < 128 for value in corner))
                    effect.setEnabled(False)
                    image = render()
                    self.assertEqual(QColor.fromRgba(image.pixel(10 * dpr, 10 * dpr)).alpha(), 128)
                    self.assertEqual(QColor.fromRgba(image.pixel(0, 0)).alpha(), 0)

    def test_window_renders_video_and_status_at_dpr2(self):
        self.store.save(Settings(fullscreen=False, borderless_windowed=True,
                                 channels=(Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show_initial()
        window.resize(800, 450)
        window.hud.hide()
        self.app.processEvents()
        self.assertTrue(window.rounded_window_effect.isEnabled())
        self.assertTrue(window.mask().isEmpty())
        for surface in (window.video, window.status):
            with self.subTest(surface=surface):
                window.stack.setCurrentWidget(surface)
                self.app.processEvents()
                width, height = window.width(), window.height()
                image = QImage(width * 2, height * 2, QImage.Format.Format_ARGB32_Premultiplied)
                image.setDevicePixelRatio(2)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                window.render(painter, QPoint())
                painter.end()
                for x, y in ((0, 0), (width * 2 - 1, 0),
                             (0, height * 2 - 1), (width * 2 - 1, height * 2 - 1)):
                    self.assertEqual(image.pixelColor(x, y).alpha(), 0)
                self.assertEqual(image.pixelColor(width, height).alpha(), 255)
                corner = [image.pixelColor(x, y).alpha()
                          for y in range(48) for x in range(48)]
                self.assertTrue(any(0 < alpha < 255 for alpha in corner))

    def test_effect_follows_style_fullscreen_maximized_and_resize(self):
        self.store.save(Settings(fullscreen=False, borderless_windowed=True,
                                 channels=(Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        self.assertTrue(window.mask().isEmpty())
        self.assertTrue(window.rounded_window_effect.isEnabled())
        window.resize(800, 450)
        self.app.processEvents()
        self.assertTrue(window.mask().isEmpty())
        self.assertTrue(window.rounded_window_effect.isEnabled())
        region = rounded_window_region(window.width(), window.height())
        self.assertFalse(region.contains(QPoint(0, 0)))
        self.assertTrue(region.contains(QPoint(window.width() // 2, window.height() // 2)))
        window.toggle_fullscreen()
        self.app.processEvents()
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        window.toggle_fullscreen()
        self.app.processEvents()
        self.assertTrue(window.mask().isEmpty())
        self.assertTrue(window.rounded_window_effect.isEnabled())
        window.showMaximized()
        self.app.processEvents()
        self.assertTrue(window.isMaximized())
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
        window.showNormal()
        self.app.processEvents()
        self.assertTrue(window.rounded_window_effect.isEnabled())
        self.assertTrue(window.mask().isEmpty())
        window.settings = replace(window.settings, borderless_windowed=False)
        window.apply_live_options()
        self.assertTrue(window.mask().isEmpty())
        self.assertFalse(window.rounded_window_effect.isEnabled())
