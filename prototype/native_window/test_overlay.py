"""Bounded XCB/XWayland overlay probe; no pointer motion or video-frame transport."""

import ctypes as C
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from demo import VideoHost
from native import X11, bind
from overlay import NativeOverlay, Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'app'))
from app_test_support import Video
from channels import Channel, ConfigStore, Settings
from main import Window


class ButtonEvent(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', C.c_void_p), ('window', C.c_ulong), ('root', C.c_ulong),
                ('subwindow', C.c_ulong), ('time', C.c_ulong), ('x', C.c_int),
                ('y', C.c_int), ('x_root', C.c_int), ('y_root', C.c_int),
                ('state', C.c_uint), ('button', C.c_uint), ('same_screen', C.c_int)]


class XEvent(C.Union):
    _fields_ = [('button', ButtonEvent), ('pad', C.c_long * 24)]


@unittest.skipUnless(os.environ.get('DISPLAY') and os.environ.get('QT_QPA_PLATFORM') == 'xcb',
                     'requires explicit Qt XCB and an X11 display')
class OverlayTest(unittest.TestCase):
    def test_video_hud_diagnostics_input_and_resize(self):
        app = QApplication.instance() or QApplication([])
        self.assertEqual(app.platformName(), 'xcb')
        with tempfile.TemporaryDirectory() as tmp:
            video = str(Path(tmp) / 'fixture.mkv')
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                            '-i', 'testsrc2=size=320x180:rate=15', '-t', '5', '-c:v',
                            'mpeg4', '-y', video], check=True, timeout=20)
            host = VideoHost(video)
            host.resize(400, 240)
            host.show()
            app.processEvents()
            messages = []
            host.message.connect(messages.append)
            host.start()
            store = ConfigStore(Path(tmp) / 'settings.json')
            store.save(Settings(fullscreen=False, channels=(Channel(1, 'Fixture', 'file', video),)))
            app_window = Window(store, Video, cache_path=Path(tmp) / 'cache.json')
            app_window.update_diagnostics()
            overlay = NativeOverlay(host, app_window.diagnostics_label)
            x = X11()
            try:
                def wait(predicate, label, timeout=12):
                    end = time.monotonic() + timeout
                    while time.monotonic() < end:
                        app.processEvents()
                        errors = [m for m in messages if m['type'] == 'error']
                        self.assertFalse(errors, repr(errors))
                        if predicate():
                            return
                        time.sleep(.02)
                    self.fail(f'timed out waiting for {label}: {messages[-8:]}')

                wait(lambda: any(m['type'] == 'sample' and m.get('current-vo') == 'gpu' and
                                 float(m.get('time-pos', '0')) > .3 for m in messages), 'mpv video')
                info = next(m for m in messages if m['type'] == 'window')
                overlay.follow_host()
                overlay.hud.set_number_input('4')
                overlay.diagnostics.show()
                wait(lambda: overlay.isVisible() and overlay.hud.isVisible(), 'overlay')
                overlay.update_input_shape()
                app.processEvents()
                image = overlay.grab().toImage()
                ratio = image.devicePixelRatio()
                def alpha(point):
                    return image.pixelColor(round(point.x() * ratio), round(point.y() * ratio)).alpha()
                transparent = alpha(QPoint(overlay.width() - 3, 3))
                hud_alpha = alpha(overlay.hud.geometry().topLeft() + QPoint(overlay.hud.width() // 2, 8))
                diag_alpha = alpha(overlay.diagnostics.geometry().topLeft() + QPoint(2, 2))
                print('EVIDENCE overlay alpha:', transparent, hud_alpha, diag_alpha, flush=True)
                self.assertEqual(transparent, 0)
                self.assertTrue(0 < hud_alpha < 255, hud_alpha)
                self.assertTrue(0 < diag_alpha < 255, diag_alpha)

                p, w, i = C.c_void_p, C.c_ulong, C.c_int
                shape_get = bind(overlay._xext, 'XShapeGetRectangles', C.POINTER(Rectangle),
                                 p, w, i, C.POINTER(i), C.POINTER(i))
                xfree = bind(x.lib, 'XFree', i, p)
                count, ordering = i(), i()
                rects = shape_get(x.display, int(overlay.winId()), 2, C.byref(count), C.byref(ordering))
                try:
                    shapes = [(rects[n].x, rects[n].y, rects[n].width, rects[n].height)
                              for n in range(count.value)]
                finally:
                    if rects:
                        xfree(rects)
                r = overlay.hud.geometry()
                dpr = overlay.devicePixelRatioF()
                expected = tuple(round(v * dpr) for v in (r.x(), r.y(), r.width(), r.height()))
                self.assertEqual(shapes, [expected])
                overlay.hud.hide()
                app.processEvents()
                overlay.update_input_shape()
                empty = shape_get(x.display, int(overlay.winId()), 2, C.byref(count), C.byref(ordering))
                try:
                    self.assertEqual(count.value, 0, 'hidden HUD must not intercept input')
                finally:
                    if empty:
                        xfree(empty)
                overlay.hud.show()
                app.processEvents()
                overlay.update_input_shape()
                print('EVIDENCE X11 input shape:', shapes, 'empty when HUD hidden; video child:',
                      hex(info['child']), flush=True)

                # XQueryTree orders siblings bottom-to-top. This checks X11 stacking,
                # not the Wayland compositor's final presentation.
                u = C.c_uint
                query = bind(x.lib, 'XQueryTree', i, p, w, C.POINTER(w), C.POINTER(w),
                             C.POINTER(C.POINTER(w)), C.POINTER(u))
                def tree(window):
                    root, parent, length = w(), w(), u()
                    children = C.POINTER(w)()
                    self.assertTrue(query(x.display, window, C.byref(root), C.byref(parent),
                                          C.byref(children), C.byref(length)))
                    try:
                        return parent.value, [children[n] for n in range(length.value)]
                    finally:
                        if children:
                            xfree(children)
                root = bind(x.lib, 'XDefaultRootWindow', w, p)(x.display)
                def top(window):
                    while True:
                        parent, _ = tree(window)
                        if parent == root:
                            return window
                        self.assertNotEqual(parent, 0)
                        window = parent
                host_top, overlay_top = top(int(host.winId())), top(int(overlay.winId()))
                _, siblings = tree(root)
                self.assertGreater(siblings.index(overlay_top), siblings.index(host_top))
                print('EVIDENCE X11 stacking host, overlay:', hex(host_top), hex(overlay_top), flush=True)

                wait(lambda: bool(tree(info['child'])[1]), 'mpv render child')
                render = tree(info['child'])[1][0]
                get_image = bind(x.lib, 'XGetImage', p, p, w, i, i, u, u, C.c_ulong, i)
                pixel = bind(x.lib, 'XGetPixel', C.c_ulong, p, i, i)
                destroy = bind(x.lib, 'XDestroyImage', i, p)
                def sample():
                    size = host.size() * host.devicePixelRatioF()
                    image = get_image(x.display, render, round(size.width() / 2) - 8,
                                      round(size.height() / 2) - 8, 16, 16, C.c_ulong(-1).value, 2)
                    self.assertTrue(image)
                    try:
                        return tuple(pixel(image, a, b) for b in range(16) for a in range(16))
                    finally:
                        destroy(image)
                first = sample()
                time.sleep(.4)
                app.processEvents()
                second = sample()
                self.assertGreater(len(set(first)), 1)
                self.assertNotEqual(first, second)
                print('EVIDENCE mpv render pixels changed with overlay shown:', hex(render), flush=True)

                clicked = []
                overlay.hud.menu_requested.connect(lambda: clicked.append('menu'))
                pos = overlay.hud.mapTo(overlay, overlay.hud._buttons()['menu'].center())
                send = bind(x.lib, 'XSendEvent', i, p, w, i, C.c_long, C.POINTER(XEvent))
                for kind, mask in ((4, 1 << 2), (5, 1 << 3)):
                    event = XEvent()
                    event.button = ButtonEvent(kind, 0, 1, x.display, int(overlay.winId()), root, 0, 0,
                                               round(pos.x() * dpr), round(pos.y() * dpr), 0, 0,
                                               0, 1, 1)
                    self.assertTrue(send(x.display, int(overlay.winId()), 0, mask, C.byref(event)))
                x.sync(x.display, 0)
                wait(lambda: bool(clicked), 'synthetic X11 HUD click', timeout=3)
                self.assertEqual(clicked, ['menu'])
                print('EVIDENCE synthetic XSendEvent HUD menu signal:', clicked, flush=True)

                host.resize(550, 310)
                wait(lambda: overlay.size() == host.size(), 'overlay resize')
                overlay.update_input_shape()
                self.assertEqual(overlay.pos(), host.mapToGlobal(QPoint(0, 0)))
                self.assertTrue(host.shutdown())
                print('EVIDENCE resize:', host.size(), 'worker clean shutdown', flush=True)
            finally:
                overlay.shutdown()
                overlay.close()
                host.shutdown()
                host.close()
                app_window.close()
                x.close(x.display)
                app.processEvents()
