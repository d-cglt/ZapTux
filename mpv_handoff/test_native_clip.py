"""Tests for the native host's app-owned X11 bounding shape."""
import os
import unittest
from typing import Any, cast
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QRect
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QApplication

from mpv_handoff.video import VideoWidget
from mpv_handoff.x11_native import X11Native, _open_shape_library


class NativeClipWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = VideoWidget(audio='null')
        self.widget.timer.stop()
        self.x = Mock()
        self.x.window_exists.return_value = True
        self.widget._native_x11 = self.x
        self.widget._native_parent = 0
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.widget.shutdown()
        self.widget.deleteLater()

    def host(self, xid):
        with patch.object(self.widget, 'winId', return_value=xid), \
             patch('mpv_handoff.video.QGuiApplication.sync'):
            return self.widget._native_host()

    def test_deferred_clip_copied_and_applied_without_scaling(self):
        region = QRegion(QRect(3, 5, 40, 20))
        with patch.object(self.widget, 'winId', side_effect=AssertionError('created host')):
            self.widget.set_native_clip(region)
        region.translate(100, 100)
        self.x.set_bounding_shape.assert_not_called()
        with patch.object(self.widget, 'devicePixelRatioF', return_value=2):
            self.assertEqual(self.host(42), 42)
        self.x.set_bounding_shape.assert_called_once_with(42, QRegion(QRect(3, 5, 40, 20)))
        self.host(42)
        self.assertEqual(self.x.set_bounding_shape.call_count, 1)
        self.host(43)
        self.x.set_bounding_shape.assert_called_with(43, QRegion(QRect(3, 5, 40, 20)))

    def test_immediate_empty_reset_and_invalid_type(self):
        self.host(42)
        self.widget.set_native_clip(QRegion())
        self.x.set_bounding_shape.assert_called_with(42, QRegion())
        self.widget.set_native_clip(None)
        self.x.set_bounding_shape.assert_called_with(42, None)
        with self.assertRaises(TypeError):
            self.widget.set_native_clip(cast(Any, QRect(0, 0, 10, 10)))
        self.assertEqual(self.x.set_bounding_shape.call_count, 2)

    def test_deferred_reset_and_failed_apply_retry(self):
        self.widget.set_native_clip(QRegion(QRect(0, 0, 10, 10)))
        self.widget.set_native_clip(None)
        self.x.set_bounding_shape.side_effect = [OSError('bad window'), None]
        with self.assertRaises(OSError):
            self.host(42)
        self.host(42)
        self.assertEqual(self.x.set_bounding_shape.call_count, 2)
        self.x.set_bounding_shape.assert_called_with(42, None)

    def test_immediate_failure_preserves_previous_requested_clip(self):
        self.host(42)
        first = QRegion(QRect(1, 2, 3, 4))
        self.widget.set_native_clip(first)
        self.x.set_bounding_shape.side_effect = OSError('bad window')
        with self.assertRaises(OSError):
            self.widget.set_native_clip(None)
        self.x.set_bounding_shape.side_effect = None
        self.host(43)
        self.x.set_bounding_shape.assert_called_with(43, first)


class NativeClipRequestTests(unittest.TestCase):
    def setUp(self):
        self.x = X11Native.__new__(X11Native)
        self.x.connection = 1
        self.load_shape = Mock()
        self.checked = Mock()
        self.x._load_shape = self.load_shape
        self.x._checked = self.checked
        self.x._max_request_length = Mock(return_value=65535)
        self.x._shape_mask = Mock(return_value='mask')
        self.requests = []
        def rectangles(connection, operation, kind, ordering, window, x, y, count, array):
            self.requests.append((connection, operation, kind, ordering, window, x, y,
                                  [(r.x, r.y, r.width, r.height) for r in array[:count]]))
            return 'rectangles'
        self.x._shape_rectangles = rectangles

    def test_rectangles_empty_and_reset_are_checked(self):
        region = QRegion(QRect(1, 2, 8, 3)) | QRegion(QRect(2, 5, 5, 4))
        self.x.set_bounding_shape(42, region)
        self.assertEqual(self.requests[-1], (1, 0, 0, 0, 42, 0, 0,
                                             [(1, 2, 8, 3), (2, 5, 5, 4)]))
        self.x.set_bounding_shape(42, QRegion())
        self.assertEqual(self.requests[-1][-1], [])
        self.x.set_bounding_shape(42, None)
        self.x._shape_mask.assert_called_once_with(1, 0, 0, 42, 0, 0, 0)
        self.assertEqual([call.args[0] for call in self.checked.call_args_list],
                         ['rectangles', 'rectangles', 'mask'])

    def test_unrepresentable_coordinates_rejected(self):
        for rect in (QRect(32768, 0, 1, 1), QRect(-32769, 0, 1, 1), QRect(0, 0, 65536, 1)):
            with self.subTest(rect=rect), self.assertRaises(ValueError):
                self.x.set_bounding_shape(42, QRegion(rect))
        self.load_shape.assert_not_called()

    def test_server_request_size_limit(self):
        self.x._max_request_length.return_value = 4
        with self.assertRaisesRegex(ValueError, 'server request size'):
            self.x.set_bounding_shape(42, QRegion(QRect(0, 0, 2, 2)))
        self.assertEqual(self.requests, [])

    def test_checked_errors_propagate(self):
        self.checked.side_effect = OSError('X11 window operation failed')
        with self.assertRaises(OSError):
            self.x.set_bounding_shape(42, QRegion(QRect(0, 0, 2, 2)))


class ShapeLibraryTests(unittest.TestCase):
    def test_soname_fallback_when_host_discovery_fails(self):
        library = Mock()
        with patch('mpv_handoff.x11_native.ctypes.util.find_library', return_value=None) as find, \
             patch('mpv_handoff.x11_native.C.CDLL', return_value=library) as load:
            self.assertIs(_open_shape_library(), library)
        find.assert_called_once_with('xcb-shape')
        load.assert_called_once_with('libxcb-shape.so.0')

    def test_discovered_library_is_used(self):
        with patch('mpv_handoff.x11_native.ctypes.util.find_library', return_value='discovered.so'), \
             patch('mpv_handoff.x11_native.C.CDLL') as load:
            _open_shape_library()
        load.assert_called_once_with('discovered.so')

    def test_unavailable_library_reports_soname_and_loader_error(self):
        with patch('mpv_handoff.x11_native.ctypes.util.find_library', return_value=None), \
             patch('mpv_handoff.x11_native.C.CDLL', side_effect=OSError('not found')), \
             self.assertRaisesRegex(RuntimeError, r'libxcb-shape is unavailable.*libxcb-shape\.so\.0.*not found') as error:
            _open_shape_library()
        self.assertIsInstance(error.exception.__cause__, OSError)


if __name__ == '__main__':
    unittest.main()
