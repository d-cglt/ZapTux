"""Headless tests for current-context diagnostics and widget integration."""

import ctypes
import unittest
from unittest.mock import Mock, patch

from gl_info import classify_renderer, current_gl_info
from player import VideoWidget
from PySide6.QtWidgets import QApplication


class GLInfoTest(unittest.TestCase):
    def test_classification_is_conservative(self):
        for renderer in (None, "", "  "):
            self.assertEqual(classify_renderer(renderer), "unknown")
        for renderer in ("llvmpipe (LLVM 17)", "Mesa Softpipe", "swrast", "Google SwiftShader",
                         "Software Rasterizer", "lavapipe", "Microsoft Basic Render Driver"):
            self.assertEqual(classify_renderer(renderer), "known_software")
            self.assertEqual(classify_renderer(renderer.upper()), "known_software")
        self.assertEqual(classify_renderer("Mesa Intel(R) Graphics"), "hardware_candidate")
        self.assertEqual(classify_renderer("unrecognized renderer"), "hardware_candidate")

    @patch("gl_info.QGuiApplication.platformName", return_value="wayland")
    @patch("gl_info.QOpenGLContext.currentContext")
    def test_no_context_or_missing_resolver(self, current, platform):
        current.return_value = None
        expected = {"platform": "wayland", "vendor": None, "renderer": None,
                    "version": None, "classification": "unknown"}
        self.assertEqual(current_gl_info(), expected)
        context = Mock()
        context.getProcAddress.return_value = 0
        current.return_value = context
        self.assertEqual(current_gl_info(), expected)
        context.getProcAddress.assert_called_once_with(b"glGetString")

    @patch("gl_info.QGuiApplication.platformName", return_value="xcb")
    @patch("gl_info.QOpenGLContext.currentContext")
    def test_queries_current_context_and_handles_null_and_invalid_utf8(self, current, platform):
        values = {0x1F00: ctypes.create_string_buffer(b"Vendor\xff"),
                  0x1F01: ctypes.create_string_buffer(b"llvmpipe (LLVM)"),
                  0x1F02: ctypes.create_string_buffer(b"4.6 Mesa")}
        calls = []

        @ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_uint)
        def get_string(enum):
            calls.append(enum)
            return ctypes.addressof(values[enum]) if enum in values else None

        context = Mock()
        context.getProcAddress.return_value = ctypes.cast(get_string, ctypes.c_void_p).value
        current.return_value = context
        self.assertEqual(current_gl_info(), {
            "platform": "xcb", "vendor": "Vendor\ufffd", "renderer": "llvmpipe (LLVM)",
            "version": "4.6 Mesa", "classification": "known_software"})
        self.assertEqual(calls, [0x1F00, 0x1F01, 0x1F02])
        del values[0x1F01]
        info = current_gl_info()
        self.assertIsNone(info["renderer"])
        self.assertEqual(info["classification"], "unknown")


class WidgetGLInfoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_initialization_recreation_and_diagnostics_failure(self):
        mpv = Mock()
        mpv.render_context = False
        with patch("player.Mpv", return_value=mpv):
            widget = VideoWidget(None)
        widget._event_timer.stop()
        context = Mock()
        snapshots = []
        widget.gl_info_changed.connect(snapshots.append)
        first = {"platform": "xcb", "vendor": "A", "renderer": "B", "version": "4.6",
                 "classification": "hardware_candidate"}
        second = dict(first, renderer="llvmpipe", classification="known_software")
        try:
            with patch.object(widget, "context", return_value=context), \
                    patch("player.current_gl_info", side_effect=[first, second, RuntimeError("query failed")]), \
                    patch("player.logger.exception") as log:
                widget.initializeGL()
                self.assertEqual(widget.gl_info, first)
                self.assertIsNot(snapshots[0], widget.gl_info)
                widget.cleanup_gl()
                self.assertIsNone(widget.gl_info)
                widget.initializeGL()
                self.assertEqual(widget.gl_info, second)
                widget.cleanup_gl()
                widget.initializeGL()
                info = widget.gl_info
                assert info is not None, "diagnostic failure must produce a snapshot"
                self.assertEqual(info["classification"], "unknown")
                self.assertIsNone(info["renderer"])
                self.assertEqual(mpv.create_render_context.call_count, 3)
                self.assertEqual(len(snapshots), 3)
                log.assert_called_once()
        finally:
            widget.shutdown()
        self.assertIsNone(widget.gl_info)


if __name__ == "__main__":
    unittest.main()
