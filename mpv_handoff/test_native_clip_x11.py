"""Opt-in X11 SHAPE integration test using an unmapped, test-owned window."""
import ctypes as C
import ctypes.util
import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect
from PySide6.QtGui import QRegion

from mpv_handoff.x11_native import X11Native, _bind, _Rectangle


@unittest.skipUnless(os.environ.get('ZAPTUX_TEST_X11') == '1', 'requires an X11 display')
class NativeClipX11Tests(unittest.TestCase):
    def test_server_shape_and_checked_bad_window(self):
        x11 = C.CDLL(ctypes.util.find_library('X11'))
        xext = C.CDLL(ctypes.util.find_library('Xext'))
        p, w, i, u = C.c_void_p, C.c_ulong, C.c_int, C.c_uint
        open_display = _bind(x11, 'XOpenDisplay', p, C.c_char_p)
        close_display = _bind(x11, 'XCloseDisplay', i, p)
        root = _bind(x11, 'XDefaultRootWindow', w, p)
        create = _bind(x11, 'XCreateSimpleWindow', w, p, w, i, i, u, u, u, w, w)
        destroy = _bind(x11, 'XDestroyWindow', i, p, w)
        sync = _bind(x11, 'XSync', i, p, i)
        free = _bind(x11, 'XFree', i, p)
        get_rectangles = _bind(xext, 'XShapeGetRectangles', C.POINTER(_Rectangle),
                               p, w, i, C.POINTER(i), C.POINTER(i))
        extents = _bind(xext, 'XShapeQueryExtents', i, p, w,
                        C.POINTER(i), C.POINTER(i), C.POINTER(i), C.POINTER(u), C.POINTER(u),
                        C.POINTER(i), C.POINTER(i), C.POINTER(i), C.POINTER(u), C.POINTER(u))
        display = open_display(None)
        self.assertTrue(display, 'cannot open X11 display')
        self.addCleanup(close_display, display)
        window = create(display, root(display), 0, 0, 100, 80, 0, 0, 0)
        self.assertTrue(window)
        sync(display, 0)
        native = X11Native()
        self.addCleanup(native.close)
        def bounding():
            shaped, x, y, width, height = i(), i(), i(), u(), u()
            cs, cx, cy, cw, ch = i(), i(), i(), u(), u()
            self.assertTrue(extents(display, window, C.byref(shaped), C.byref(x), C.byref(y),
                                    C.byref(width), C.byref(height), C.byref(cs), C.byref(cx),
                                    C.byref(cy), C.byref(cw), C.byref(ch)))
            return shaped.value, x.value, y.value, width.value, height.value
        try:
            with patch('mpv_handoff.x11_native.ctypes.util.find_library', return_value=None):
                native.set_bounding_shape(window, QRegion(QRect(5, 6, 30, 20)))
            self.assertEqual(bounding(), (1, 5, 6, 30, 20))
            region = QRegion(QRect(5, 6, 30, 20)) - QRegion(QRect(5, 6, 5, 5))
            native.set_bounding_shape(window, region)
            count, ordering = i(), i()
            rectangles = get_rectangles(display, window, 0, C.byref(count), C.byref(ordering))
            try:
                actual = QRegion()
                for index in range(count.value):
                    rect = rectangles[index]
                    actual |= QRegion(QRect(rect.x, rect.y, rect.width, rect.height))
                self.assertEqual(actual, region)
            finally:
                if rectangles:
                    free(rectangles)
            native.set_bounding_shape(window, QRegion())
            self.assertEqual(bounding()[0], 1)
            self.assertEqual(bounding()[3:], (0, 0))
            native.set_bounding_shape(window, None)
            self.assertEqual(bounding(), (0, 0, 0, 100, 80))
        finally:
            destroy(display, window)
            sync(display, 0)
        native.hide(window)  # A worker may destroy its window before retirement.
        with self.assertRaises(OSError):
            native.set_bounding_shape(window, QRegion(QRect(0, 0, 1, 1)))


if __name__ == '__main__':
    unittest.main()
