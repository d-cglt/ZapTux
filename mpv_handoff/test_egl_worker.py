"""Real worker EGL opt-in and software fallback tests, without a Qt application.

Graphical cases require ZAPTUX_RUN_EGL_TESTS=1 and an X11 DISPLAY. Run with
an external timeout because native driver calls cannot be interrupted.
"""

import ctypes.util
import fcntl
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path

from mpv_handoff.frame_config import FRAME_HEADER, FRAME_STORAGE

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / 'mpv_handoff' / 'worker.py'
GRAPHICAL = os.environ.get('ZAPTUX_RUN_EGL_TESTS') == '1' and bool(os.environ.get('DISPLAY'))

# Instrument the actual worker's mmap writes, not just the renderer's return value.
OBSERVE_PUBLICATION = '''
import sys, threading
from mpv_handoff import egl_renderer, worker
real_map = worker.mmap.mmap
real_render = egl_renderer.EglRenderer.render_view
last_frame = None
class RecordingMap:
    def __init__(self, *args):
        self.mapping = real_map(*args)
    def __setitem__(self, key, value):
        if isinstance(value, memoryview):
            assert value.readonly and value.format == 'B'
            assert threading.current_thread().name == 'mpv-render'
            assert bytes(value) == last_frame
            print('observed memoryview publication', file=sys.stderr, flush=True)
        self.mapping[key] = value
    def close(self):
        self.mapping.close()
def observed_render(self):
    global last_frame
    assert threading.current_thread().name == 'mpv-render'
    view = real_render(self)
    last_frame = bytes(view)
    print('observed render', file=sys.stderr, flush=True)
    return view
worker.mmap.mmap = RecordingMap
egl_renderer.EglRenderer.render_view = observed_render
worker.run(int(sys.argv[1]), int(sys.argv[2]))
'''


@contextmanager
def temporary_file(*args, **kwargs):
    with tempfile.TemporaryFile(*args, **kwargs) as file:
        yield file


@unittest.skipUnless(shutil.which('ffmpeg') and (os.environ.get('ZAPTUX_LIBMPV') or ctypes.util.find_library('mpv')),
                     'ffmpeg and libmpv required')
class EglWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.video = cls.root / 'private-colors.mkv'
        cls.stream = cls.root / 'stream.ts'
        for path, codec in ((cls.video, 'ffv1'), (cls.stream, 'mpeg2video')):
            subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'color=red:s=64x32:r=10', '-f', 'lavfi', '-i', 'color=blue:s=64x32:r=10',
                            '-filter_complex', '[0:v][1:v]vstack', '-t', '6', '-c:v', codec,
                            '-y', str(path)], check=True, timeout=20)
        site = cls.root / 'site' / 'streamlink'
        site.mkdir(parents=True)
        (site / '__init__.py').write_text(f'''
class Streamlink:
    def streams(self, source):
        assert source == 'private-stream-source'
        return {{'best': Stream()}}
class Stream:
    def open(self):
        self.file = open({str(cls.stream)!r}, 'rb')
        return self
    def read(self, size):
        data = self.file.read(size)
        if not data:
            self.file.seek(0)
            data = self.file.read(size)
        return data
    def close(self):
        self.file.close()
''')

    def start_worker(self, source, *, display=None, transport='direct', command=None, opt_in=True,
                     lock_frame=False, render_backend=None):
        resources = ExitStack()
        self.addCleanup(resources.close)
        frame = resources.enter_context(temporary_file())
        frame.truncate(FRAME_STORAGE)
        if lock_frame:
            fcntl.flock(frame.fileno(), fcntl.LOCK_EX)
        log = resources.enter_context(temporary_file(mode='w+b'))
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        resources.enter_context(parent)
        resources.enter_context(child)
        env = os.environ.copy()
        env['ZAPTUX_STREAMLINK_SITE'] = str(self.root / 'site')
        if render_backend == 'software':
            env['ZAPTUX_HWDEC'] = 'auto-copy'
        if opt_in:
            env['ZAPTUX_GL_WORKER'] = '1'
        else:
            env.pop('ZAPTUX_GL_WORKER', None)
        if display is not None:
            env['DISPLAY'] = display
        args = [sys.executable, str(WORKER)] if command is None else [sys.executable, '-c', command]
        process = subprocess.Popen(args + [str(child.fileno()), str(frame.fileno())], cwd=ROOT, env=env,
                                   pass_fds=(child.fileno(), frame.fileno()), start_new_session=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
        child.close()
        def cleanup():
            if process.poll() is None:
                try:
                    parent.send(json.dumps({'kind': 'stop'}).encode())
                except OSError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
        self.addCleanup(cleanup)
        parent.settimeout(0.1)
        startup = {'source': str(source), 'audio': 'null', 'frame_size': [64, 64],
                   'loop': transport == 'direct', 'transport': transport}
        if render_backend is not None:
            startup['render_backend'] = render_backend
        parent.send(json.dumps(startup).encode())
        return process, parent, frame, log

    def wait_frame(self, process, sock, frame, size):
        deadline = time.monotonic() + 10
        loaded = False
        backend = None
        events = []
        while time.monotonic() < deadline:
            try:
                packet = sock.recv(4096)
            except TimeoutError:
                continue
            if not packet:
                self.fail(f'worker exited {process.poll()} before frame: {events}')
            event = json.loads(packet)
            events.append(event)
            if event['kind'] == 'error':
                self.fail(f'worker error: {event}')
            if event['kind'] == 'loaded':
                loaded = True
                backend = event.get('backend')
            if event['kind'] == 'frame' and loaded:
                fcntl.flock(frame.fileno(), fcntl.LOCK_SH)
                try:
                    actual = struct.unpack('=II', os.pread(frame.fileno(), FRAME_HEADER, 0))
                    if actual != size:
                        continue
                    pixels = os.pread(frame.fileno(), size[0] * size[1] * 4, FRAME_HEADER)
                finally:
                    fcntl.flock(frame.fileno(), fcntl.LOCK_UN)
                top_offset = (size[1] // 4 * size[0] + size[0] // 2) * 4
                bottom_offset = (size[1] * 3 // 4 * size[0] + size[0] // 2) * 4
                top = pixels[top_offset:top_offset + 4]
                bottom = pixels[bottom_offset:bottom_offset + 4]
                if top[2] > 180 and top[0] < 60 and bottom[0] > 180 and bottom[2] < 60:
                    if backend == 'x11-egl':
                        self.assertEqual((top[3], bottom[3]), (255, 255))
                    return backend
        self.fail(f'no known {size} pixels after loaded: {events[-20:]}')

    @staticmethod
    def log_text(log):
        log.flush()
        return os.pread(log.fileno(), 16384, 0).decode('utf-8', 'replace')

    def run_playback(self, *, display=None, transport='direct', command=None, opt_in=True,
                     expected_backend='software', render_backend=None):
        source = self.video if transport == 'direct' else 'private-stream-source'
        process, sock, frame, log = self.start_worker(source, display=display, transport=transport,
                                                       command=command, opt_in=opt_in, render_backend=render_backend)
        self.assertEqual(self.wait_frame(process, sock, frame, (64, 64)), expected_backend)
        sock.send(json.dumps({'kind': 'resize', 'frame_size': [96, 96]}).encode())
        # A previous loaded event has already been consumed; require a new frame
        # and validate its header/pixels without relying on event order.
        self.wait_resized(process, sock, frame, expected_backend)
        sock.send(json.dumps({'kind': 'stop'}).encode())
        self.assertEqual(process.wait(timeout=6), 0)
        text = self.log_text(log)
        self.assertNotIn(str(source), text)
        return text

    def wait_resized(self, process, sock, frame, backend):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                packet = sock.recv(4096)
            except TimeoutError:
                continue
            if not packet:
                self.fail(f'worker exited before resized frame: {process.poll()}')
            event = json.loads(packet)
            if event['kind'] == 'error':
                self.fail(f'worker error: {event}')
            if event['kind'] != 'frame':
                continue
            fcntl.flock(frame.fileno(), fcntl.LOCK_SH)
            try:
                size = struct.unpack('=II', os.pread(frame.fileno(), 8, 0))
                if size != (96, 96):
                    continue
                top = os.pread(frame.fileno(), 4, FRAME_HEADER + (24 * 96 + 48) * 4)
                bottom = os.pread(frame.fileno(), 4, FRAME_HEADER + (72 * 96 + 48) * 4)
            finally:
                fcntl.flock(frame.fileno(), fcntl.LOCK_UN)
            if top[2] > 180 and top[0] < 60 and bottom[0] > 180 and bottom[2] < 60:
                if backend == 'x11-egl':
                    self.assertEqual((top[3], bottom[3]), (255, 255))
                return
        self.fail('no correctly oriented resized frame')

    def test_no_display_falls_back_to_real_software_playback(self):
        text = self.run_playback(display=':65432')
        self.assertIn('EGL initialization failed; using software', text)
        self.assertIn('render backend=software', text)

    def test_repeated_first_make_current_failures_fall_back_to_software(self):
        command = '''
import sys
from mpv_handoff import egl_renderer, worker
def fail_open(self, display):
    self._display, self._edpy = 1, 2
    self._surface, self._context = 3, 4
    self._initialized = True
    def fail_current(*args):
        print('synthetic make-current', file=sys.stderr, flush=True)
        return 0
    def release(name):
        def call(*args):
            print('synthetic released ' + name, file=sys.stderr, flush=True)
            return 1
        return call
    self._make_current = fail_current
    self._get_error = lambda: 0x3002
    self._destroy_context = release('context')
    self._destroy_surface = release('surface')
    self._terminate = release('egl')
    self._xclose = release('display')
    self._current()
egl_renderer.EglRenderer._open = fail_open
worker.run(int(sys.argv[1]), int(sys.argv[2]))
'''
        for _ in range(2):
            text = self.run_playback(command=command)
            self.assertEqual(text.count('synthetic make-current'), 1)
            for name in ('context', 'surface', 'egl', 'display'):
                self.assertIn('synthetic released ' + name, text)
            self.assertIn('EGL initialization failed; using software', text)
            self.assertIn('render backend=software', text)

    def test_explicit_software_bypasses_egl_for_direct_and_streamlink(self):
        for transport in ('direct', 'streamlink'):
            with self.subTest(transport=transport):
                text = self.run_playback(display=':65432', transport=transport, render_backend='software')
                self.assertIn('render backend=software', text)
                self.assertNotIn('EGL initialization failed', text)

    def test_default_remains_software(self):
        text = self.run_playback(display=':65432', opt_in=False)
        self.assertIn('render backend=software', text)
        self.assertNotIn('EGL initialization failed', text)

    @unittest.skipUnless(GRAPHICAL, 'explicit X11 EGL test opt-in required')
    def test_mpv_gl_initialization_error_falls_back_after_cleanup(self):
        command = '''
import sys
from mpv_handoff import worker
def fail_create(self, resolver, callback):
    raise worker.MpvError('synthetic mpv GL initialization failure')
worker.Core.create_render_context = fail_create
worker.run(int(sys.argv[1]), int(sys.argv[2]))
'''
        text = self.run_playback(command=command)
        self.assertIn('EGL initialization failed; using software', text)
        self.assertIn('render backend=software', text)

    @unittest.skipUnless(GRAPHICAL, 'explicit X11 EGL test opt-in required')
    def test_gl_worker_frames_and_resize(self):
        text = self.run_playback(command=OBSERVE_PUBLICATION, expected_backend='x11-egl')
        self.assertIn('observed memoryview publication', text)
        self.assertIn('render backend=x11-egl', text)
        self.assertNotIn('using software', text)

    @unittest.skipUnless(GRAPHICAL, 'explicit X11 EGL test opt-in required')
    def test_gl_worker_retries_publication_after_lock_and_resize(self):
        process, sock, frame, log = self.start_worker(self.video, command=OBSERVE_PUBLICATION, lock_frame=True)
        try:
            deadline = time.monotonic() + 8
            while 'observed render' not in self.log_text(log) and time.monotonic() < deadline:
                self.assertIsNone(process.poll())
                time.sleep(0.01)
            self.assertIn('observed render', self.log_text(log))
            sock.send(json.dumps({'kind': 'resize', 'frame_size': [96, 96]}).encode())
            deadline = time.monotonic() + 8
            while self.log_text(log).count('observed render') < 2 and time.monotonic() < deadline:
                self.assertIsNone(process.poll())
                time.sleep(0.01)
            self.assertGreaterEqual(self.log_text(log).count('observed render'), 2)
            self.assertNotIn('observed memoryview publication', self.log_text(log))
        finally:
            fcntl.flock(frame.fileno(), fcntl.LOCK_UN)
        self.wait_resized(process, sock, frame, 'x11-egl')
        self.assertIn('observed memoryview publication', self.log_text(log))
        sock.send(json.dumps({'kind': 'stop'}).encode())
        self.assertEqual(process.wait(timeout=6), 0)

    @unittest.skipUnless(GRAPHICAL, 'explicit X11 EGL test opt-in required')
    def test_gl_worker_streamlink_pipe_and_resize(self):
        text = self.run_playback(transport='streamlink', command=OBSERVE_PUBLICATION, expected_backend='x11-egl')
        self.assertIn('observed memoryview publication', text)
        self.assertIn('render backend=x11-egl', text)
        self.assertNotIn('using software', text)

    def test_incomplete_initialization_cleanup_never_falls_back_or_destroys_core(self):
        command = '''
import sys
from mpv_handoff import egl_renderer, worker
def fail_open(self, display):
    raise egl_renderer.EglRendererError('synthetic initialization failure')
def fail_close(self):
    raise RuntimeError('synthetic cleanup failure')
egl_renderer.EglRenderer._open = fail_open
egl_renderer.EglRenderer.close = fail_close
worker.run(int(sys.argv[1]), int(sys.argv[2]))
'''
        process, sock, _, log = self.start_worker(self.video, command=command)
        deadline = time.monotonic() + 8
        events = []
        while time.monotonic() < deadline:
            try:
                packet = sock.recv(4096)
            except TimeoutError:
                continue
            if not packet:
                break
            event = json.loads(packet)
            events.append(event)
            if event['kind'] == 'error':
                break
        self.assertTrue(any('EGL initialization cleanup failed' in e.get('detail', '') for e in events), events)
        self.assertIsNone(process.poll(), 'worker must retain unsafe native state until terminated')
        self.assertNotIn('render backend=software', self.log_text(log))
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)

    @unittest.skipUnless(GRAPHICAL, 'explicit X11 EGL test opt-in required')
    def test_render_failure_reports_error_without_fallback(self):
        command = '''
import sys
from mpv_handoff import egl_renderer, worker
def fail_render(self):
    raise RuntimeError('synthetic render failure')
egl_renderer.EglRenderer.render_view = fail_render
worker.run(int(sys.argv[1]), int(sys.argv[2]))
'''
        process, sock, _, log = self.start_worker(self.video, command=command)
        deadline = time.monotonic() + 8
        events = []
        while time.monotonic() < deadline:
            try:
                packet = sock.recv(4096)
            except TimeoutError:
                continue
            if not packet:
                break
            event = json.loads(packet)
            events.append(event)
            if event['kind'] == 'error':
                break
        self.assertTrue(any('synthetic render failure' in e.get('detail', '') for e in events), events)
        self.assertEqual(process.wait(timeout=6), 0)
        text = self.log_text(log)
        self.assertIn('render backend=x11-egl', text)
        self.assertNotIn('using software', text)

    @unittest.skipUnless(GRAPHICAL, 'explicit X11 EGL test opt-in required')
    def test_invalid_source_reports_error_not_software_fallback(self):
        process, sock, _, log = self.start_worker(self.root / 'missing-secret.mkv')
        deadline = time.monotonic() + 10
        error = None
        while time.monotonic() < deadline:
            try:
                packet = sock.recv(4096)
            except TimeoutError:
                continue
            if not packet:
                break
            event = json.loads(packet)
            if event['kind'] == 'error':
                error = event
                break
        self.assertIsNotNone(error, 'missing source did not report an error')
        process.wait(timeout=6)
        text = self.log_text(log)
        self.assertIn('render backend=x11-egl', text)
        self.assertNotIn('using software', text)
        self.assertNotIn('missing-secret', text)


if __name__ == '__main__':
    unittest.main()
