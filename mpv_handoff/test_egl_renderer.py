"""Standalone EGL proof; opt in with ZAPTUX_RUN_EGL_TESTS=1 and DISPLAY.

Run under an external timeout: native EGL/libmpv calls cannot be interrupted.
No Qt platform plugin or worker modifications are involved.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mpv_handoff.egl_renderer import EglCleanupError, EglRenderer, EglRendererError
from prototype.mpv_binding import GetProcAddress


class ValidationTests(unittest.TestCase):
    def test_bad_arguments_do_not_touch_native_libraries(self):
        core = Mock(render_context=None)
        for size in ((0, 1), (True, 1), (3840, 3840)):
            with self.subTest(size=size), self.assertRaises(ValueError):
                EglRenderer(core, size, lambda: None)
        with self.assertRaises(TypeError):
            EglRenderer(core, (1, 1), None)
        core.render_context = object()
        with self.assertRaises(ValueError):
            EglRenderer(core, (1, 1), lambda: None)

    def test_failed_first_make_current_cleans_up_without_retry(self):
        attempts = []
        for _ in range(2):
            core = Mock(render_context=None)
            calls = []
            def open_with_failed_current(renderer, _display, calls=calls):
                renderer._display, renderer._edpy = 1, 2
                renderer._surface, renderer._context = 3, 4
                renderer._initialized = True
                renderer._make_current = Mock(return_value=0)
                renderer._get_error = Mock(return_value=0x3002)
                renderer._destroy_context = Mock(side_effect=lambda *args: calls.append('context') or 1)
                renderer._destroy_surface = Mock(side_effect=lambda *args: calls.append('surface') or 1)
                renderer._terminate = Mock(side_effect=lambda *args: calls.append('terminate') or 1)
                renderer._xclose = Mock(side_effect=lambda *args: calls.append('display') or 0)
                attempts.append(renderer)
                renderer._current()
            with (patch.object(EglRenderer, '_open', open_with_failed_current),
                  self.assertRaisesRegex(EglRendererError, 'eglMakeCurrent failed')):
                EglRenderer(core, (8, 8), lambda: None)
            attempts[-1]._make_current.assert_called_once()
            self.assertEqual(calls, ['context', 'surface', 'terminate', 'display'])
            core.create_render_context.assert_not_called()
            self.assertTrue(attempts[-1]._closed)

    def test_successful_first_make_current_is_released_without_gl_objects(self):
        core = Mock(render_context=None)
        renderers = []
        def open_renderer(renderer, _display):
            renderer._edpy, renderer._surface, renderer._context = 2, 3, 4
            renderer._make_current = Mock(return_value=1)
            renderer._destroy_context = Mock(return_value=1)
            renderer._destroy_surface = Mock(return_value=1)
            renderers.append(renderer)
            renderer._current()
        with (patch.object(EglRenderer, '_open', open_renderer),
              patch.object(EglRenderer, '_load_gl', side_effect=EglRendererError('missing GL')),
              self.assertRaisesRegex(EglRendererError, 'missing GL')):
            EglRenderer(core, (8, 8), lambda: None)
        self.assertEqual(renderers[0]._make_current.call_count, 2)
        renderers[0]._make_current.assert_called_with(2, None, None, None)
        self.assertTrue(renderers[0]._closed)

    def test_make_current_failure_with_attached_mpv_is_not_treated_as_clean(self):
        core = Mock(render_context=None)
        def open_with_attached_context(renderer, _display):
            renderer._edpy, renderer._surface, renderer._context = 2, 3, 4
            renderer._make_current = Mock(return_value=0)
            renderer._get_error = Mock(return_value=0x3002)
            core.render_context = 1
            renderer._current()
        with (patch.object(EglRenderer, '_open', open_with_attached_context),
              self.assertRaises(EglCleanupError) as raised):
            EglRenderer(core, (8, 8), lambda: None)
        self.assertEqual(raised.exception.renderer._make_current.call_count, 2)
        core.free_render_context.assert_not_called()
        self.assertFalse(raised.exception.renderer._closed)

    def test_resolver_callback_returns_null_and_records_exception(self):
        renderer = EglRenderer.__new__(EglRenderer)
        renderer._resolver_error = None
        error = RuntimeError('resolver failure')
        renderer._get_proc = Mock(side_effect=error)
        callback = GetProcAddress(renderer._resolve)
        self.assertIsNone(callback(None, b'glGetString'))
        self.assertIs(renderer._resolver_error, error)
        renderer._get_proc = Mock(return_value=1234)
        self.assertEqual(callback(None, b'glGetString'), 1234)
        renderer._get_proc = Mock(return_value=object())
        with patch('mpv_handoff.egl_renderer.logging.getLogger') as logger:
            logger.return_value.exception.side_effect = RuntimeError('logging failure')
            self.assertIsNone(callback(None, b'glGetString'))
        self.assertIs(renderer._resolver_error, error)

    def test_resolver_exception_fails_initialization_even_if_core_succeeds(self):
        core = Mock(render_context=None)
        error = RuntimeError('resolver failure')
        def open_renderer(renderer, _display):
            renderer._get_proc = Mock(side_effect=error)
        def create_context(resolve, _update):
            self.assertIsNone(GetProcAddress(resolve)(None, b'glGetString'))
        core.create_render_context.side_effect = create_context
        with (patch.object(EglRenderer, '_open', open_renderer),
              patch.object(EglRenderer, '_load_gl'), patch.object(EglRenderer, 'resize'),
              patch.object(EglRenderer, 'close') as close,
              self.assertRaisesRegex(EglRendererError, 'resolver failed') as raised):
            EglRenderer(core, (8, 8), lambda: None)
        self.assertIs(raised.exception.__cause__, error)
        close.assert_called_once()

    def test_no_display_fails_cleanly_in_subprocess(self):
        code = '''
from unittest.mock import Mock
from mpv_handoff.egl_renderer import EglRenderer, EglRendererError
try:
    EglRenderer(Mock(render_context=None), (8, 8), lambda: None, display=':65432')
except EglRendererError as e:
    assert 'cannot open X11 display' in str(e), str(e)
else:
    raise AssertionError('unexpected success')
'''
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=10,
                                check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(os.environ.get('ZAPTUX_RUN_EGL_TESTS') == '1', 'explicit EGL test opt-in required')
@unittest.skipUnless(os.environ.get('DISPLAY'), 'X11 display required')
@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg required')
class RealEglTests(unittest.TestCase):
    def test_mpv_initialization_failure_can_fall_back(self):
        core = Mock(render_context=None)
        core.create_render_context.side_effect = RuntimeError('mpv GL unavailable')
        with self.assertRaisesRegex(RuntimeError, 'mpv GL unavailable'):
            EglRenderer(core, (16, 16), lambda: None)
        self.assertFalse(core.render_context)
        # A fresh renderer can still initialize after the failed attempt.
        core.create_render_context.side_effect = None
        renderer = EglRenderer(core, (16, 16), lambda: None)
        renderer.close()

    def test_real_media_orientation_color_resize_and_cleanup(self):
        from mpv_handoff.worker import Core

        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / 'colors.mkv'
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'color=red:s=64x32:r=10', '-f', 'lavfi', '-i',
                            'color=blue:s=64x32:r=10', '-filter_complex', '[0:v][1:v]vstack',
                            '-t', '4', '-c:v', 'ffv1', '-y', str(video)], check=True, timeout=20)
            core = Core('null', loop=True)
            renderer = None
            done = threading.Event()
            updates = threading.Event()
            try:
                renderer = EglRenderer(core, (64, 64), updates.set)
                core.load(str(video), 1)
                loaded = False
                pixels = b''
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    event = core.poll_event()
                    if event:
                        if event['id'] == 8:
                            loaded = True
                        if event['id'] in (4, 5) and event['error'] < 0:
                            self.fail(f'mpv command failed: {event}')
                    updates.wait(0.02)
                    updates.clear()
                    pixels = renderer.render()
                    if loaded and self._colors_match(pixels, 64, 64):
                        break
                else:
                    self.fail(f'known media pixels not observed (loaded={loaded}, '
                                                  f'top={list(pixels[(16 * 64 + 32) * 4:(16 * 64 + 32) * 4 + 4])}, '
                                                  f'bottom={list(pixels[(48 * 64 + 32) * 4:(48 * 64 + 32) * 4 + 4])})')
                self.assertEqual(len(pixels), 64 * 64 * 4)
                self.assertIsInstance(pixels, bytes)
                view = renderer.render_view()
                self.assertIsInstance(view, memoryview)
                self.assertTrue(view.readonly)
                snapshot = bytes(view)
                original_pixels = pixels
                self.assertTrue(self._colors_match(view, 64, 64))
                with self.assertRaises(TypeError):
                    view[0] = 0
                renderer._request_update(None)
                self.assertEqual(bytes(view), snapshot)
                same_buffer = renderer.render_view()
                self.assertIsInstance(original_pixels, bytes)
                self.assertEqual(pixels, original_pixels)
                self.assertIs(view.obj, same_buffer.obj)
                before_resize = bytes(same_buffer)
                renderer.resize((96, 96))
                self.assertEqual(bytes(same_buffer), before_resize)
                resized_view = renderer.render_view()
                self.assertIsNot(view.obj, resized_view.obj)
                self.assertEqual(bytes(same_buffer), before_resize)
                self.assertEqual(renderer.size, (96, 96))
                pixels = renderer.render()
                self.assertEqual(len(pixels), 96 * 96 * 4)
                self.assertTrue(self._colors_match(pixels, 96, 96))
                with self.assertRaises(ValueError):
                    renderer.resize((3840, 3840))
                self.assertEqual(renderer.size, (96, 96))
                self.assertIs(renderer.render_view().obj, resized_view.obj)
                self.assertTrue(self._colors_match(renderer.render(), 96, 96))
                failures = []
                def wrong_thread():
                    try:
                        renderer.render_view()
                    except RuntimeError as exc:
                        failures.append(str(exc))
                thread = threading.Thread(target=wrong_thread)
                thread.start()
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertTrue(failures)
            finally:
                if renderer is not None:
                    renderer.close()
                    renderer.close()

                self.assertFalse(core.render_context)
                core.close(done.set)
                self.assertTrue(done.wait(6), 'mpv termination timed out')

    @staticmethod
    def _colors_match(pixels, width, height):
        def pixel(x, y):
            index = (y * width + x) * 4
            return pixels[index:index + 4]
        top = pixel(width // 2, height // 4)
        bottom = pixel(width // 2, 3 * height // 4)
        return (top[2] > 180 and top[0] < 60 and top[1] < 60
                and bottom[0] > 180 and bottom[1] < 60 and bottom[2] < 60
                and top[3] == bottom[3] == 255)


if __name__ == '__main__':
    unittest.main()
