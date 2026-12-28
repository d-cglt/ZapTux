"""Bounded real-display integration test; capture is verification only."""

import ctypes as C
import hashlib
import multiprocessing
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import native
from demo import VideoHost
from native import X11, bind, start_worker, stop_worker
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.hud import Hud


class WorkerLifecycle(unittest.TestCase):
    def test_outbox_does_not_block_when_reader_stalls(self):
        entered, release = threading.Event(), threading.Event()
        connection = mock.Mock()

        def stalled_send(message):
            entered.set()
            release.wait(2)

        connection.send.side_effect = stalled_send
        outbox = native.Outbox(connection, capacity=2)
        try:
            outbox.send({'type': 'first'})
            self.assertTrue(entered.wait(1))
            for _ in range(1000):
                outbox.send({'type': 'log'})
            self.assertLessEqual(outbox.messages.qsize(), 2)
            start = time.monotonic()
            outbox.close()
            self.assertLess(time.monotonic() - start, 1)
        finally:
            release.set()
            outbox.thread.join(1)

    def test_stop_does_not_block_on_full_command_socket(self):
        receiver, sender = multiprocessing.Pipe()
        process = mock.Mock(exitcode=0)
        process.is_alive.return_value = False
        try:
            os.set_blocking(receiver.fileno(), False)
            while True:
                try:
                    os.write(receiver.fileno(), b'x' * 4096)
                except BlockingIOError:
                    break
            start = time.monotonic()
            self.assertTrue(stop_worker(process, receiver, timeout=0.1))  # type: ignore[arg-type]
            self.assertLess(time.monotonic() - start, 1)
        finally:
            receiver.close()
            sender.close()

    def test_stop_escalates_when_worker_does_not_exit(self):
        receiver, sender = multiprocessing.Pipe()
        process = mock.Mock(exitcode=-9)
        process.is_alive.side_effect = [True, True, False]
        try:
            self.assertFalse(stop_worker(process, receiver, timeout=0.01))  # type: ignore[arg-type]
            process.terminate.assert_called_once()
            process.kill.assert_called_once()
            self.assertEqual(sender.recv(), ('close',))
        finally:
            receiver.close()
            sender.close()

    def test_start_failure_closes_both_pipe_ends(self):
        receiver, sender = mock.Mock(), mock.Mock()
        context = mock.Mock()
        context.Pipe.return_value = (receiver, sender)
        context.Process.return_value.start.side_effect = RuntimeError('start failed')
        with tempfile.NamedTemporaryFile() as video, \
             mock.patch.object(native.multiprocessing, 'get_context', return_value=context), \
             self.assertRaisesRegex(RuntimeError, 'start failed'):
            start_worker(1, 1, 1, video.name)
        receiver.close.assert_called_once()
        sender.close.assert_called_once()

    def test_worker_failure_exits_nonzero(self):
        with tempfile.NamedTemporaryFile() as video, mock.patch.dict(os.environ, {'DISPLAY': ''}):
            process, connection = start_worker(1, 1, 1, video.name)
            try:
                process.join(5)
                self.assertFalse(process.is_alive())
                self.assertNotEqual(process.exitcode, 0)
                self.assertTrue(connection.poll(1))
                self.assertEqual(connection.recv()['type'], 'error')
            finally:
                if process.is_alive():
                    process.kill()
                    process.join(2)
                connection.close()

    def test_end_file_uses_event_payload(self):
        end = native.EndFile(4, -13)
        event = native.Event(7, 0, 0, C.cast(C.pointer(end), C.c_void_p))
        connection = mock.Mock()
        connection.poll.side_effect = [False, True]
        connection.recv.return_value = ('close',)
        x = mock.Mock(display=1)
        x.create.return_value = 2
        captured = []
        outbox = mock.Mock()
        outbox.send.side_effect = lambda message, **kwargs: captured.append(message)
        functions = {
            'mpv_create': lambda: 1,
            'mpv_wait_event': lambda *args: C.pointer(event),
            'mpv_get_property_string': lambda *args: None,
        }
        with mock.patch.object(native, 'X11', return_value=x), \
             mock.patch.object(native, 'Outbox', return_value=outbox), \
             mock.patch.object(native.ctypes.util, 'find_library', return_value='mpv'), \
             mock.patch.object(native.C, 'CDLL'), \
             mock.patch.object(native, 'bind', side_effect=lambda lib, name, *args:
                               functions.get(name, lambda *args: 0)):
            native.worker(connection, 1, 2, 3, 'video')
        self.assertIn({'type': 'end-file', 'reason': 4, 'error': -13}, captured)
        x.destroy.assert_called_once()
        x.close.assert_called_once()

    def test_missing_x11_library_is_reported(self):
        with mock.patch.object(native.ctypes.util, 'find_library', return_value=None), \
             self.assertRaisesRegex(RuntimeError, 'X11 library not found'):
            X11()


class Validation(unittest.TestCase):
    def test_rejects_nonlocal_or_missing_file(self):
        with self.assertRaises(ValueError):
            start_worker(1, 1, 1, "https://example.invalid/video")

    @unittest.skipUnless(os.environ.get("DISPLAY") and os.environ.get("QT_QPA_PLATFORM") == "xcb",
                         "requires explicit xcb and an accessible X11 display")
    def test_resize_and_shutdown_independently(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = str(Path(tmp) / 'fixture.mkv')
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=320x180:rate=15', '-t', '4', '-c:v', 'mpeg4', '-y', video],
                           check=True, timeout=20)
            app = QApplication.instance() or QApplication([])
            host = VideoHost(video)
            host.resize(400, 240)
            host.show()
            app.processEvents()
            host.start()
            messages = []
            host.message.connect(messages.append)
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not any(m['type'] == 'file-loaded' for m in messages):
                    app.processEvents()
                    time.sleep(.02)
                self.assertTrue(any(m['type'] == 'file-loaded' for m in messages), repr(messages[-10:]))
                host.resize(550, 310)
                ratio = host.devicePixelRatioF()
                expected = (round(host.width() * ratio), round(host.height() * ratio))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not any(
                    m['type'] == 'resized' and (m['width'], m['height']) == expected for m in messages
                ):
                    app.processEvents()
                    time.sleep(.02)
                self.assertTrue(any(m['type'] == 'resized' and (m['width'], m['height']) == expected
                                    for m in messages), repr(messages[-10:]))
                print('EVIDENCE: resize acknowledged', expected, flush=True)
                self.assertTrue(host.shutdown(), 'worker required forced termination')
                print('EVIDENCE: worker exited cleanly', flush=True)
            finally:
                host.shutdown()
                host.close()

    @unittest.skipUnless(os.environ.get("DISPLAY") and os.environ.get("QT_QPA_PLATFORM") == "xcb",
                         "requires explicit xcb and an accessible X11 display")
    def test_occluded_candidate_advances(self):
        """Progress while covered is not a first-presented-frame guarantee."""
        with tempfile.TemporaryDirectory() as tmp:
            video = str(Path(tmp) / 'fixture.mkv')
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=320x180:rate=15', '-t', '6', '-c:v', 'mpeg4', '-y', video],
                           check=True, timeout=20)
            app = QApplication.instance() or QApplication([])
            host = VideoHost(video)
            host.resize(400, 240)
            host.show()
            self.addCleanup(host.close)
            app.processEvents()
            size = host.size() * host.devicePixelRatioF()
            players = []
            for _ in range(2):
                process, connection = start_worker(int(host.winId()), round(size.width()),
                                                   round(size.height()), video)
                self.addCleanup(stop_worker, process, connection)
                players.append((process, connection))
            messages = [[], []]
            def poll():
                app.processEvents()
                for n, (_, connection) in enumerate(players):
                    while connection.poll():
                        messages[n].append(connection.recv())
            def wait(predicate, seconds=12):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    poll()
                    if predicate():
                        return
                    time.sleep(.02)
                self.fail('timeout: ' + repr([items[-5:] for items in messages]))
            wait(lambda: all(any(m['type'] == 'window' for m in items) and
                             any(m['type'] == 'sample' and m.get('current-vo') == 'gpu'
                                 and m.get('estimated-frame-number') for m in items)
                             for items in messages))
            children = [next(m['child'] for m in items if m['type'] == 'window') for items in messages]
            x = X11()
            self.addCleanup(x.close, x.display)
            raise_window = bind(x.lib, 'XRaiseWindow', C.c_int, C.c_void_p, C.c_ulong)
            raise_window(x.display, children[0])
            x.sync(x.display, 0)
            p, w, u, i = C.c_void_p, C.c_ulong, C.c_uint, C.c_int
            query = bind(x.lib, 'XQueryTree', i, p, w, C.POINTER(w), C.POINTER(w),
                         C.POINTER(C.POINTER(w)), C.POINTER(u))
            xfree = bind(x.lib, 'XFree', i, p)
            root, parent, count = w(), w(), u()
            ids = C.POINTER(w)()
            self.assertTrue(query(x.display, int(host.winId()), C.byref(root), C.byref(parent),
                                  C.byref(ids), C.byref(count)))
            try:
                stacking = [ids[n] for n in range(count.value)]
            finally:
                if ids:
                    xfree(ids)
            self.assertGreater(stacking.index(children[0]), stacking.index(children[1]))
            before = len(messages[1])
            wait(lambda: len([m for m in messages[1][before:] if m['type'] == 'sample' and
                              m.get('estimated-frame-number')]) >= 2)
            values = [int(m['estimated-frame-number']) for m in messages[1][before:]
                      if m['type'] == 'sample' and m.get('estimated-frame-number')]
            self.assertGreater(values[-1], values[0], repr(values))
            print('EVIDENCE covered candidate estimated-frame-number:', values, flush=True)

    @unittest.skipUnless(os.environ.get("DISPLAY") and os.environ.get("QT_QPA_PLATFORM") == "xcb",
                         "requires explicit xcb and an accessible X11 display")
    def test_existing_hud_overlaps_native_input_window(self):
        """Document the stacking obstacle, not a working overlay integration."""
        with tempfile.TemporaryDirectory() as tmp:
            video = str(Path(tmp) / 'fixture.mkv')
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=320x180:rate=15', '-t', '4', '-c:v', 'mpeg4', '-y', video],
                           check=True, timeout=20)
            app = QApplication.instance() or QApplication([])
            host = VideoHost(video)
            self.addCleanup(host.close)
            self.addCleanup(host.shutdown)
            host.resize(400, 240)
            hud = Hud(host)
            hud.set_number_input('4')
            host.show()
            app.processEvents()
            host.start()
            messages = []
            host.message.connect(messages.append)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not any(m['type'] == 'window' for m in messages):
                app.processEvents()
                time.sleep(.02)
            self.assertTrue(hud.isVisible())
            info = next((m for m in messages if m['type'] == 'window'), None)
            self.assertIsNotNone(info, repr(messages[-10:]))
            assert info is not None
            x = X11()
            self.addCleanup(x.close, x.display)
            p, w, i = C.c_void_p, C.c_ulong, C.c_int
            translate = bind(x.lib, 'XTranslateCoordinates', i, p, w, w, i, i,
                             C.POINTER(i), C.POINTER(i), C.POINTER(w))
            point = hud.mapTo(host, hud.rect().center())
            ratio = host.devicePixelRatioF()
            px, py, child = i(), i(), w()
            self.assertTrue(translate(x.display, info['parent'], info['parent'],
                                      round(point.x() * ratio), round(point.y() * ratio),
                                      C.byref(px), C.byref(py), C.byref(child)))
            self.assertEqual(child.value, info['child'],
                             'native video child is no longer the X11 child at the HUD position')
            print('EVIDENCE: Qt HUD position is covered by native X11 child', hex(child.value), flush=True)

    @unittest.skipUnless(os.environ.get("DISPLAY") and os.environ.get("QT_QPA_PLATFORM") == "xcb",
                         "requires explicit xcb and an accessible X11 display")
    def test_live_video_resize_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = str(Path(tmp) / "fixture.mkv")
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=320x180:rate=15", "-t", "8", "-c:v", "mpeg4", "-y", video],
                           check=True, timeout=20)
            app = QApplication.instance() or QApplication([])
            self.assertEqual(QApplication.platformName(), "xcb")
            host = VideoHost(video)
            host.resize(400, 240)
            host.show()
            app.processEvents()
            host.start()
            messages = []
            host.message.connect(messages.append)
            x = X11()
            p, w, u, i = C.c_void_p, C.c_ulong, C.c_uint, C.c_int
            query = bind(x.lib, "XQueryTree", i, p, w, C.POINTER(w), C.POINTER(w),
                         C.POINTER(C.POINTER(w)), C.POINTER(u))
            geometry = bind(x.lib, "XGetGeometry", i, p, w, C.POINTER(w), C.POINTER(i), C.POINTER(i),
                            C.POINTER(u), C.POINTER(u), C.POINTER(u), C.POINTER(u))
            xfree = bind(x.lib, "XFree", i, p)
            get_image = bind(x.lib, "XGetImage", p, p, w, i, i, u, u, C.c_ulong, i)
            get_pixel = bind(x.lib, "XGetPixel", C.c_ulong, p, i, i)
            destroy_image = bind(x.lib, "XDestroyImage", i, p)

            def children(parent):
                root, actual_parent, count = w(), w(), u()
                values = C.POINTER(w)()
                self.assertTrue(query(x.display, parent, C.byref(root), C.byref(actual_parent),
                                      C.byref(values), C.byref(count)))
                ids = [values[n] for n in range(count.value)]
                if values:
                    xfree(values)
                return actual_parent.value, ids

            def dimensions(window):
                root, px, py, width, height, border, depth = w(), i(), i(), u(), u(), u(), u()
                self.assertTrue(geometry(x.display, window, C.byref(root), C.byref(px), C.byref(py),
                                         C.byref(width), C.byref(height), C.byref(border), C.byref(depth)))
                return width.value, height.value

            def wait_for(predicate, seconds=12):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    app.processEvents()
                    errors = [m for m in messages if m['type'] == 'error']
                    if errors:
                        self.fail(str(errors))
                    if predicate():
                        return
                    time.sleep(0.02)
                self.fail('timeout; last messages: ' + repr(messages[-12:]))

            def capture(child):
                width, height = dimensions(child)
                image = get_image(x.display, child, width // 2 - 16, height // 2 - 16,
                                  32, 32, C.c_ulong(-1).value, 2)  # ZPixmap
                self.assertTrue(image, 'XGetImage failed')
                try:
                    pixels = [get_pixel(image, px, py) for py in range(32) for px in range(32)]
                    self.assertGreater(len(set(pixels)), 1, 'sample contains no image detail')
                    return hashlib.sha256(repr(pixels).encode()).hexdigest()
                finally:
                    destroy_image(image)

            try:
                wait_for(lambda: any(m['type'] == 'window' for m in messages))
                info = next(m for m in messages if m['type'] == 'window')
                parent, child = info['parent'], info['child']
                self.assertEqual(parent, int(host.winId()))
                self.assertNotEqual(parent, child)
                self.assertEqual(children(child)[0], parent)
                self.assertIn(child, children(parent)[1])
                wait_for(lambda: any(m['type'] == 'file-loaded' for m in messages) and
                         any(m['type'] == 'sample' and m.get('current-vo') == 'gpu' and
                             m.get('video-out-params') and float(m.get('time-pos', '0')) > 0.3
                             for m in messages))
                wait_for(lambda: bool(children(child)[1]))
                render = children(child)[1][0]
                self.assertEqual(children(render)[0], child)
                first = capture(render)
                time.sleep(0.4)
                app.processEvents()
                second = capture(render)
                host.resize(550, 310)
                ratio = host.devicePixelRatioF()
                expected = (round(host.width() * ratio), round(host.height() * ratio))
                wait_for(lambda: dimensions(child) == expected)
                wait_for(lambda: dimensions(render) == expected)
                third = capture(render)
                time.sleep(0.4)
                app.processEvents()
                fourth = capture(render)
                samples = [m for m in messages if m['type'] == 'sample']
                log = [m for m in messages if m['type'] == 'log']
                print('EVIDENCE:', {'parent': hex(parent), 'child': hex(child), 'worker': info['pid'],
                                    'render': hex(render), 'geometry': dimensions(child), 'sample': samples[-1],
                                                                        'pixel_hashes': [first, second, third, fourth],
                                    'renderer_logs': [m for m in log if any(s in m['text'].lower() for s in
                                                       ('gl_renderer', 'egl_vendor', 'context', 'vo:'))]}, flush=True)
                self.assertTrue(host.shutdown(), 'worker required forced termination')
                self.assertNotIn(child, children(parent)[1])
                print('EVIDENCE: worker exited cleanly and child removed', flush=True)
                self.assertNotEqual(first, second, 'render-window pixels did not change before resize')
                self.assertNotEqual(third, fourth, 'render-window pixels did not change after resize')
            finally:
                host.shutdown()
                host.close()
                x.close(x.display)


if __name__ == '__main__':
    unittest.main()
