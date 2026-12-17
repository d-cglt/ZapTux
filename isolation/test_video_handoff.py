import ctypes.util
import errno
import functools
import http.server
import importlib.util
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from video_handoff import VideoHandoff


class FakeAttempt:
    def __init__(self, path, generation, history):
        self.path, self.generation, self.history = path, generation, history
        self.events = []
        self.finished = None

    def start(self):
        self.history.extend([(self.generation, 'context'), (self.generation, 'load')])


    def poll(self):
        events, self.events = self.events, []
        return events

    def retire(self, finished):
        self.history.append((self.generation, 'free'))
        self.finished = finished


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.attempts, self.history = [], []
        def factory(path, generation):
            attempt = FakeAttempt(path, generation, self.history)
            self.attempts.append(attempt)
            return attempt
        self.handoff = VideoHandoff(factory, 2, lambda: self.now)

    def test_bounded_coalescing_and_stale_events(self):
        h = self.handoff
        h.load('one', 10)
        one = self.attempts[-1]
        h.load('two', 10)
        two = self.attempts[-1]
        for i in range(99):
            h.load(str(i), 10)
        latest = h.load('99', 10)
        self.assertEqual(len(self.attempts), 2)
        self.assertEqual(len(h.retired), 2)
        one.events.append(('loaded', None))
        two.events.append(('error', 'stale'))
        two.finished()
        h.pump()
        self.assertEqual(len(self.attempts), 3)
        self.assertEqual(self.attempts[-1].path, '99')
        self.assertEqual(self.attempts[-1].generation, latest)
        self.attempts[-1].events.append(('loaded', None))
        h.pump()
        h.pump()
        self.assertEqual(h.status, ('loaded', None))
        self.assertEqual(self.history[:5], [(1, 'context'), (1, 'load'), (1, 'free'), (2, 'context'), (2, 'load')])
        h.close()
        self.assertLessEqual(len(h.retired), 2)
        one.finished()
        self.attempts[-1].finished()
        h.pump()
        self.assertFalse(h.retired)

    def test_timeout_wins_and_waiting_timeout(self):
        h = self.handoff
        h.load('first', 1)
        self.attempts[-1].events.append(('loaded', None))
        self.now = 1
        h.pump()
        self.assertEqual(h.status, ('timeout', None))
        h.load('second', 1)
        h.load('waiting', 1)
        self.assertEqual(len(h.retired), 2)
        self.now = 2
        h.pump()
        self.assertEqual(h.status, ('timeout', None))
        self.attempts[0].finished()
        h.pump()
        self.assertEqual(len(self.attempts), 2)

    def test_error_cancel_and_closed(self):
        h = self.handoff
        h.load('bad', 5)
        self.attempts[-1].events.append(('error', 'bad file'))
        h.pump()
        self.assertEqual(h.status, ('error', 'bad file'))
        h.load('cancel', 5)
        h.cancel()
        self.assertEqual(h.status, ('idle', None))
        h.close()
        with self.assertRaises(RuntimeError):
            h.load('closed', 5)
        for timeout in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                VideoHandoff(lambda *_: None).load('x', timeout)

    def test_cancel_pending_loading_waiting_and_loaded(self):
        h = self.handoff
        self.assertFalse(h.cancel_pending())
        h.load('loading', 10)
        loading = self.attempts[-1]
        self.assertTrue(h.cancel_pending())
        self.assertIsNotNone(loading.finished)
        loading.events.append(('loaded', None))
        h.pump()
        self.assertEqual(h.status, ('idle', None))
        h.load('next', 10)
        h.load('waiting', 10)
        self.assertIsNotNone(h.waiting)
        self.assertTrue(h.cancel_pending())
        self.assertIsNone(h.waiting)
        loading.finished()
        self.attempts[-1].finished()
        h.pump()
        self.assertEqual(len(self.attempts), 2)
        h.load('playing', 10)
        playing = self.attempts[-1]
        playing.events.append(('loaded', None))
        h.pump()
        generation = h.generation
        self.assertFalse(h.cancel_pending())
        self.assertEqual(h.generation, generation)
        self.assertIs(h.current and h.current[1], playing)
        self.assertIsNone(playing.finished)
        h.close()
        self.assertFalse(h.cancel_pending())

    def test_renderer_freed_before_next_renderer_created(self):
        h = self.handoff
        h.load('first', 10)
        first = self.attempts[-1]
        first.events.append(('loaded', None))
        h.pump()
        h.load('second', 10)
        self.assertEqual(self.history[:5], [(1, 'context'), (1, 'load'), (1, 'free'),
                                             (2, 'context'), (2, 'load')])
        self.assertIsNotNone(first.finished)

    def test_failed_renderer_teardown_blocks_all_future_loads(self):
        h = self.handoff
        h.load('first', 10)
        first = self.attempts[-1]
        def fail(_finished):
            raise RuntimeError('GL teardown failed')
        first.retire = fail
        with self.assertRaisesRegex(RuntimeError, 'GL teardown failed'):
            h.load('second', 10)
        self.assertEqual(h.status, ('error', 'renderer teardown failed: GL teardown failed'))
        self.assertTrue(h.broken)
        h.pump()
        with self.assertRaisesRegex(RuntimeError, 'teardown failed'):
            h.load('third', 10)
        self.assertEqual(len(self.attempts), 1)

    def test_start_failure_retires_partial_attempt(self):
        h = self.handoff
        def factory(path, generation):
            attempt = FakeAttempt(path, generation, self.history)
            self.attempts.append(attempt)
            def fail():
                raise RuntimeError('context failed')
            attempt.start = fail
            return attempt
        h.factory = factory
        h.load('x', 5)
        self.assertEqual(h.status, ('error', 'context failed'))
        self.assertIsNotNone(self.attempts[-1].finished)


class BindingOptionTests(unittest.TestCase):
    def test_ytdl_option_is_set_before_initialization(self):
        from mpv_attempt import _binding

        def make_bind(calls):
            def bind(_lib, name, *_args):
                def call(*args):
                    calls.append((name, args))
                    if name == 'mpv_client_api_version':
                        return (1 << 16) | 108
                    if name == 'mpv_create':
                        return 123
                    return 0
                return call
            return bind

        for enabled, expected in ((True, b'yes'), (False, b'no'), (None, None)):
            with self.subTest(enabled=enabled):
                calls = []
                bind = make_bind(calls)
                with patch.object(_binding.ctypes.util, 'find_library', return_value='fake'), \
                     patch.object(_binding.C, 'CDLL'), patch.object(_binding, '_bind', side_effect=bind):
                    core = _binding.Mpv(ytdl=enabled)
                option_calls = [args for name, args in calls if name == 'mpv_set_option_string']
                self.assertEqual([args[1:] for args in option_calls],
                                 [(b'vo', b'libmpv'), (b'terminal', b'no')] +
                                 ([] if expected is None else [(b'ytdl', expected)]))
                initialize_index = next(i for i, call in enumerate(calls) if call[0] == 'mpv_initialize')
                self.assertTrue(all(i < initialize_index for i, call in enumerate(calls)
                                    if call[0] == 'mpv_set_option_string'))
                core.close()

    def test_option_failure_does_not_initialize_and_destroys_core(self):
        from mpv_attempt import _binding

        calls = []
        def bind(_lib, name, *_args):
            def call(*args):
                calls.append(name)
                if name == 'mpv_client_api_version':
                    return (1 << 16) | 108
                if name == 'mpv_create':
                    return 123
                if name == 'mpv_set_option_string' and args[1] == b'ytdl':
                    return -1
                if name == 'mpv_error_string':
                    return b'option failed'
                return 0
            return call

        with patch.object(_binding.ctypes.util, 'find_library', return_value='fake'), \
             patch.object(_binding.C, 'CDLL'), patch.object(_binding, '_bind', side_effect=bind), \
             patch.object(_binding.threading, 'Thread') as thread:
            with self.assertRaisesRegex(_binding.MpvError, 'option failed'):
                _binding.Mpv(ytdl=True)
            self.assertNotIn('mpv_initialize', calls)
            thread.assert_called_once()
            thread.call_args.kwargs['target']()
            self.assertIn('mpv_terminate_destroy', calls)


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'PySide6 required')
class SourceTests(unittest.TestCase):
    def test_source_validation(self):
        from qt_video_handoff import _video_source

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'video.mp4'
            path.touch()
            self.assertEqual(_video_source(path), ('file', str(path.resolve())))
            with self.assertRaises(ValueError):
                _video_source(path.parent / 'missing')
        for url in ('http://127.0.0.1:8080/video.mp4?x=1', 'HTTPS://example.test/video'):
            self.assertEqual(_video_source(url), ('url', url))
        for value in ('file:///tmp/video', 'ftp://example.test/video', 'lavfi:color',
                      'http:///missing-host', 'https://example.test:bad/video',
                      'http://example.test/\nvideo', 'http://example.test\\@other.test/'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _video_source(value)

    def test_url_load_enables_ytdl_and_preserves_source(self):
        from qt_video_handoff import QtAttempt

        widget = MagicMock()
        core = MagicMock()
        url = 'http://127.0.0.1:1234/video.mp4?token=abc'
        with patch('qt_video_handoff._binding.Mpv', return_value=core) as constructor:
            attempt = QtAttempt(widget, url, 1)
            attempt.start()
        self.assertEqual(attempt.source_type, 'url')
        constructor.assert_called_once_with(ytdl=True)
        core.load.assert_called_once_with(url, 1)

    def test_local_file_disables_ytdl(self):
        from qt_video_handoff import QtAttempt

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'video.mp4'
            path.touch()
            with patch('qt_video_handoff._binding.Mpv') as constructor:
                QtAttempt(MagicMock(), path, 1).start()
            constructor.assert_called_once_with(ytdl=False)
            constructor.return_value.load.assert_called_once_with(str(path.resolve()), 1)

    def test_invalid_url_does_not_log_credentials_in_exception_chain(self):
        import traceback

        from qt_video_handoff import _video_source

        secret = 'synthetic-secret'
        with self.assertRaises(ValueError) as caught:
            _video_source('https://example.test:' + secret + '/video')
        self.assertNotIn(secret, ''.join(traceback.format_exception(caught.exception)))

    def test_invalid_source_never_creates_core(self):
        from qt_video_handoff import QtAttempt

        with patch('qt_video_handoff._binding.Mpv') as core:
            with self.assertRaises(ValueError):
                QtAttempt(MagicMock(), 'ftp://example.test/video', 1).start()
            core.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec('PySide6') and ctypes.util.find_library('mpv') and shutil.which('ffmpeg'), 'PySide6, libmpv and ffmpeg required')
@unittest.skipUnless(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'), 'graphical display required')
class RealVideoTests(unittest.TestCase):
    def test_direct_hls_over_loopback(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from qt_video_handoff import VideoWidget

        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            playlist = Path(directory) / 'stream.m3u8'
            subprocess.run([
                'ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                '-i', 'color=c=red:s=160x120:r=10', '-t', '5', '-c:v', 'mpeg2video',
                '-g', '10', '-f', 'hls', '-hls_time', '1', '-hls_list_size', '0',
                '-y', str(playlist),
            ], check=True, timeout=20)
            requests = []

            class Handler(http.server.SimpleHTTPRequestHandler):
                def do_GET(self):
                    requests.append(self.path)
                    super().do_GET()

                def log_message(self, format, *args):
                    pass

            class Server(http.server.HTTPServer):
                def get_request(self):
                    connection, address = super().get_request()
                    connection.settimeout(2)
                    return connection, address

            try:
                server = Server(('127.0.0.1', 0), functools.partial(Handler, directory=directory))
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM):
                    self.skipTest(f'loopback server unavailable: {exc}')
                raise
            server.timeout = 0.1
            stopped = threading.Event()

            def serve():
                while not stopped.is_set():
                    server.handle_request()

            thread = threading.Thread(target=serve, name='test-hls-http', daemon=True)
            thread.start()
            widget = None
            try:
                widget = VideoWidget(max_retired=1)
                widget.resize(320, 240)
                widget.show()
                for _ in range(100):
                    QTest.qWait(20)
                    if widget.isValid():
                        break
                self.assertTrue(widget.isValid(), 'Qt did not create an OpenGL context')
                url = f'http://127.0.0.1:{server.server_port}/stream.m3u8'
                generation = widget.load_file(url, 8)
                pixel = None
                for _ in range(400):
                    QTest.qWait(25)
                    image = widget.grabFramebuffer()
                    if not image.isNull():
                        pixel = image.pixelColor(image.width() // 2, image.height() // 2)
                        if widget.handoff.status[0] == 'loaded' and pixel.red() > 200 and pixel.blue() < 40:
                            break
                    if widget.handoff.status[0] in ('error', 'timeout'):
                        break
                self.assertEqual(widget.handoff.generation, generation)
                self.assertEqual(widget.handoff.status, ('loaded', None))
                if pixel is None:
                    self.fail('HLS produced no framebuffer pixels')
                self.assertGreater(pixel.red(), 200)
                self.assertLess(pixel.blue(), 40)
                self.assertIn('/stream.m3u8', requests)
                self.assertTrue(any(path.endswith('.ts') for path in requests), requests)
            finally:
                if widget is not None:
                    widget.shutdown()
                    for _ in range(200):
                        QTest.qWait(10)
                        if not widget.handoff.retired:
                            break
                    widget.close()
                    app.processEvents()
                stopped.set()
                thread.join(3)
                server.server_close()
                self.assertFalse(thread.is_alive(), 'HTTP server did not stop')
                if widget is not None:
                    self.assertFalse(widget.handoff.retired, 'core destruction did not complete')

    def test_two_color_handoff(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from qt_video_handoff import VideoWidget

        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            self.fail('existing Qt application is not a QApplication')
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as directory:
            videos = []
            for color in ('red', 'blue'):
                path = str(Path(directory) / (color + '.mp4'))
                subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                                'color=c=' + color + ':s=160x120:r=10', '-t', '5', '-c:v', 'mpeg4', '-y', path], check=True, timeout=20)
                videos.append(path)
            widget = VideoWidget(max_retired=1)
            widget.resize(320, 240)
            widget.show()
            try:
                for _ in range(100):
                    QTest.qWait(20)
                    if widget.isValid():
                        break
                self.assertTrue(widget.isValid(), 'Qt did not create an OpenGL context')
                for index in (0, 1, 0):
                    for i in range(20):
                        widget.load_file(videos[i % 2], 8)
                    generation = widget.load_file(videos[index], 8)
                    self.assertLessEqual(len(widget.handoff.retired), 1)
                    pixel = None
                    for _ in range(200):
                        QTest.qWait(25)
                        image = widget.grabFramebuffer()
                        if not image.isNull():
                            pixel = image.pixelColor(image.width() // 2, image.height() // 2)
                            expected = pixel.red() > 200 and pixel.blue() < 40 if index == 0 else pixel.blue() > 200 and pixel.red() < 40
                            if widget.handoff.status[0] == 'loaded' and expected:
                                break
                    self.assertEqual(widget.handoff.generation, generation)
                    self.assertEqual(widget.handoff.status, ('loaded', None))
                    if pixel is None:
                        self.fail('video produced no framebuffer pixels')
                    self.assertGreater(pixel.red() if index == 0 else pixel.blue(), 200)
                    self.assertLess(pixel.blue() if index == 0 else pixel.red(), 40)
                widget.shutdown()
                for _ in range(200):
                    QTest.qWait(10)
                    if not widget.handoff.retired:
                        break
                self.assertFalse(widget.handoff.retired, 'core destruction did not complete')
            finally:
                widget.shutdown()
                widget.close()
                app.processEvents()


if __name__ == '__main__':
    unittest.main()
