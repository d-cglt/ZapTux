"""Opt-in real XCB/libmpv proof, not an application backend integration.

Run: ZAPTUX_RUN_GL_TESTS=1 QT_QPA_PLATFORM=xcb python3 -m unittest -v mpv_handoff.test_gl_graphical
The test opens two small windows and uses null audio and generated local media.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mpv_handoff.gl_surface import MpvGlSurface
from mpv_handoff.worker import Core


@unittest.skipUnless(os.environ.get('ZAPTUX_RUN_GL_TESTS') == '1', 'explicit graphical test opt-in required')
@unittest.skipUnless(os.environ.get('DISPLAY'), 'an X11 display is required')
@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is required')
class RealGlProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('QT_QPA_PLATFORM') != 'xcb':
            raise RuntimeError('this proof must be run with QT_QPA_PLATFORM=xcb')
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            raise TypeError('the existing Qt application is not a QApplication')
        cls.app = app
        if cls.app.platformName() != 'xcb':
            raise RuntimeError('Qt did not select the xcb platform')
        cls.app.setQuitOnLastWindowClosed(False)

    def test_unshown_real_core_times_out_and_terminates(self):
        core = Core('null')
        surface = MpvGlSurface(core, init_timeout_ms=50)
        failures = []
        surface.failed.connect(failures.append)
        done = threading.Event()
        try:
            surface.start()
            deadline = time.monotonic() + 2
            while not failures and time.monotonic() < deadline:
                QTest.qWait(20)
            self.assertEqual(failures, ['OpenGL initialization timed out'])
            self.assertFalse(core.render_context)
        finally:
            surface.shutdown()
            core.close(done.set)
            self.assertTrue(done.wait(6), 'libmpv termination timed out')
            self.assertIsNone(core.handle)

    def test_two_real_cores_first_frames_mute_handoff_and_teardown(self):
        cores = []
        surfaces = []
        events = [[], []]
        failures = []
        ready = []
        terminated = []
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for color in ('red', 'blue'):
                path = Path(directory) / f'{color}.mp4'
                subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                                f'color=c={color}:s=320x240:r=10', '-t', '12', '-c:v', 'mpeg4',
                                '-y', str(path)], check=True, timeout=20)
                paths.append(str(path))

            def poll():
                for index, core in enumerate(cores):
                    for _ in range(256):
                        event = core.poll_event()
                        if event is None:
                            break
                        events[index].append(event)
                        if event['id'] in (4, 5) and event['error'] < 0:
                            failures.append(f'async mpv error: {event}')
                        if event['id'] == 7:
                            failures.append(f'playback ended: {event}')

            def wait_for(predicate, seconds=6):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    QTest.qWait(20)
                    poll()
                    if failures:
                        self.fail(str(failures))
                    if predicate():
                        return
                self.fail(f'timed out waiting for condition; events={events}')

            def frame_is(index, color):
                image = surfaces[index].grabFramebuffer()
                if image.isNull():
                    return False
                pixel = image.pixelColor(image.width() // 2, image.height() // 2)
                return (pixel.red() > 200 and pixel.blue() < 40 if color == 'red'
                        else pixel.blue() > 200 and pixel.red() < 40) and pixel.green() < 40

            try:
                for index in range(2):
                    # Production playback options, including initially muted audio,
                    # offset and loop; null audio avoids affecting the user's device.
                    core = Core('null', start_offset=1, loop=True)
                    cores.append(core)
                    surface = MpvGlSurface(core, init_timeout_ms=3000)
                    surfaces.append(surface)
                    surface.failed.connect(failures.append)
                    surface.ready.connect(lambda index=index: ready.append(index))
                    surface.resize(320, 240)
                    surface.move(20 + 340 * index, 20)
                    surface.start()
                    surface.show()
                    wait_for(lambda index=index: index in ready)
                    self.assertEqual(core.property_string(b'mute'), 'yes')
                    core.load(paths[index], 1)
                    # A renderer-ready signal or a paint alone is not proof of a
                    # decoded frame. Require FILE_LOADED and source-specific pixels.
                    wait_for(lambda index=index: any(e['id'] == 8 for e in events[index])
                             and frame_is(index, ('red', 'blue')[index]))
                    if index == 0:
                        core.mute(False, 10)
                        wait_for(lambda: any(e['id'] == 4 and e['request_id'] == 10 for e in events[0]))
                        self.assertEqual(core.property_string(b'mute'), 'no')

                self.assertTrue(frame_is(0, 'red'), 'old candidate must retain its own frame')
                self.assertTrue(frame_is(1, 'blue'), 'incoming candidate must have its own frame')
                cores[0].mute(True, 11)
                wait_for(lambda: any(e['id'] == 4 and e['request_id'] == 11 for e in events[0]))
                self.assertEqual(cores[0].property_string(b'mute'), 'yes')
                cores[1].mute(False, 12)
                wait_for(lambda: any(e['id'] == 4 and e['request_id'] == 12 for e in events[1]))
                self.assertEqual(cores[1].property_string(b'mute'), 'no')
                surfaces[1].resize(480, 360)
                wait_for(lambda: (surfaces[1].grabFramebuffer().width() == round(480 * surfaces[1].devicePixelRatioF())
                                  and frame_is(1, 'blue')))
            finally:
                for surface in surfaces:
                    surface.shutdown()
                    surface.close()
                for core in cores:
                    if core.render_context:
                        self.fail('renderer survived surface shutdown')
                    done = threading.Event()
                    terminated.append(done)
                    core.close(done.set)
                deadline = time.monotonic() + 6
                while not all(done.is_set() for done in terminated) and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertTrue(all(done.is_set() for done in terminated), 'libmpv termination timed out')
                self.assertTrue(all(core.handle is None for core in cores))
