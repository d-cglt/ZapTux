"""Native handoff protocol tests; no worker or display server is required."""
import ctypes as C
import json
import os
import socket
import unittest
from typing import cast
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from mpv_handoff import video
from mpv_handoff.test_live_race_widget import FakePlayer
from mpv_handoff.x11_native import X11Native, _XcbError


class NativePlayer(FakePlayer):
    def __init__(self, *args, native_parent=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.native_parent = native_parent
        self.native_window = None
        self.native_ready = False

    def frame(self):
        raise AssertionError('native mode must not acquire a QImage')


class NativeControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakePlayer.instances = []
        self.patch = patch.object(video, 'Player', NativePlayer)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.widget = video.VideoWidget(audio='null')
        self.widget.timer.stop()
        self.x = Mock()
        self.widget._native_x11 = self.x
        self.widget._native_parent = 42
        host = patch.object(self.widget, 'winId', return_value=42)
        host.start()
        self.addCleanup(host.stop)
        self.widget.resize(100, 50)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.widget.shutdown()
        for player in FakePlayer.instances:
            player.reaped = True
        self.widget._tick()
        self.widget.deleteLater()

    def tick(self):
        self.widget._tick()

    def launch(self):
        self.widget.load_file('test')
        self.tick()
        return cast(NativePlayer, FakePlayer.instances[-1])

    def ready(self, player, window):
        player.emit('native_ready')
        player.emit('native_window', window=window)
        player.emit('loaded', mute='yes')
        self.tick()

    def ack(self, player):
        player.ack_last_mute()
        self.tick()

    def test_native_handoff_waits_for_ready_and_mute_ack(self):
        first = self.launch()
        self.assertEqual(first.native_parent, 42)
        first.emit('loaded', mute='yes')
        first.emit('native_ready')
        self.tick()
        self.assertEqual(self.widget.phase, 'loading')
        first.emit('native_window', window=100)
        self.tick()
        self.assertEqual(self.widget.phase, 'unmuting')
        self.assertIsNone(first.image)
        self.ack(first)
        self.assertIs(self.widget.current, first)
        self.x.raise_window.assert_called_with(100)
        second = self.launch()
        self.ready(second, 101)
        self.assertEqual(self.widget.phase, 'muting')
        self.assertEqual(self.x.raise_window.call_count, 1)
        self.ack(first)
        self.assertEqual(self.widget.phase, 'unmuting')
        self.ack(second)
        self.assertIs(self.widget.current, second)
        self.x.raise_window.assert_called_with(101)
        self.x.hide.assert_called_with(100)
        self.assertIsNone(self.widget.render_metrics()['gui_acquired_fps'])
        self.assertIsNone(self.widget.sample_render_metrics()['window_gui_acquired_fps'])
        self.widget.stop()
        self.x.hide.assert_called_with(101)

    def test_native_failure_diagnostics_are_allowlisted(self):
        for stage, error, expected in (('create_window', 3, ('create_window', 3)),
                                       ('secret-source', 3, (None, None)),
                                       (['secret-source'], 3, (None, None)),
                                       ('initialize_mpv', True, ('initialize_mpv', None)),
                                       ('create_window', 256, ('create_window', None))):
            with self.subTest(stage=stage, error=error), self.assertLogs('zaptux.audio', level='WARNING') as logs:
                self.widget._diagnose_failure('worker_error', event={'native_stage': stage, 'x11_error': error,
                                                                     'detail': 'secret-source'})
            record = logs.records[0]
            self.assertEqual((record.__dict__['native_stage'], record.__dict__['x11_error']), expected)
            self.assertNotIn('secret-source', record.getMessage())

    def test_native_race_and_cancel_hide_candidates(self):
        old = self.launch()
        self.ready(old, 10)
        self.ack(old)
        self.widget.load_live_race('test')
        self.tick()
        direct, stream = FakePlayer.instances[-2:]
        for player, window in ((direct, 11), (stream, 12)):
            player.emit('native_window', window=window)
        self.tick()
        stream.emit('loaded', mute='yes')
        stream.emit('native_ready')
        self.tick()
        self.assertIs(self.widget.pending, stream)
        self.x.hide.assert_any_call(11)
        self.assertIs(self.widget.current, old)
        self.widget.cancel_pending()
        self.x.hide.assert_any_call(12)
        self.assertIs(self.widget.current, old)

    def test_physical_resize_and_offscreen_candidates(self):
        player = self.launch()
        with patch.object(self.widget, 'devicePixelRatioF', return_value=2.0):
            self.ready(player, 123)
            self.x.place.assert_called_with(123, 200, 100, False)
            self.ack(player)
            self.x.place.assert_called_with(123, 200, 100, True)
            self.widget.resize(150, 70)
            self.tick()
            self.x.place.assert_called_with(123, 300, 140, True)

    def test_invalid_window_fails_without_raising_it(self):
        player = self.launch()
        player.emit('native_window', window=True)
        self.tick()
        self.assertEqual(self.widget.status[0], 'error')
        self.x.raise_window.assert_not_called()


class X11HelperTests(unittest.TestCase):
    def test_window_query_only_treats_bad_window_as_missing(self):
        x = X11Native.__new__(X11Native)
        x.connection = 1
        x._get_attributes = Mock(return_value='cookie')
        x._error = Mock(return_value=0)
        x._free = Mock()
        for code in (3, 10):
            error = _XcbError(0, code)
            def reply(connection, cookie, error_out, error=error):
                C.cast(error_out, C.POINTER(C.c_void_p))[0] = C.cast(C.pointer(error), C.c_void_p).value
            x._attributes_reply = reply
            if code == 3:
                self.assertFalse(x.window_exists(5))
            else:
                with self.assertRaisesRegex(OSError, 'error 10'):
                    x.window_exists(5)
        x._attributes_reply = Mock(return_value=None)
        with self.assertRaisesRegex(OSError, 'no reply'):
            x.window_exists(5)

    def test_checked_geometry_stacking_and_hide(self):
        x = X11Native.__new__(X11Native)
        x.connection = 1
        requests = []
        def configure(connection, window, mask, values):
            count = 4 if mask == 0x0f else 1
            requests.append((window, mask, [values[i] for i in range(count)]))
            return 'cookie'
        x._configure = configure
        x._unmap = Mock(return_value='unmap')
        x._checked = Mock()
        x.place(5, 800, 600, False)
        x.place(5, 800, 600, True)
        x.raise_window(5)
        x.hide(5)
        self.assertEqual(requests, [(5, 15, [0xffff8000, 0xffff8000, 800, 600]),
                                    (5, 15, [0, 0, 800, 600]), (5, 64, [0])])
        x._unmap.assert_called_once_with(1, 5)
        self.assertEqual(x._checked.call_count, 4)

    def test_checked_x_error_is_freed_and_raised(self):
        x = X11Native.__new__(X11Native)
        x.connection = 1
        error = _XcbError(0, 10)
        pointer = C.cast(C.pointer(error), C.c_void_p).value
        x._check = Mock(return_value=pointer)
        x._free = Mock()
        x._error = Mock(return_value=0)
        with self.assertRaisesRegex(OSError, 'error 10'):
            x._checked('cookie')
        x._free.assert_called_once_with(pointer)

    def test_hide_ignores_only_destroyed_window(self):
        x = X11Native.__new__(X11Native)
        x.connection = 1
        x._unmap = Mock(return_value='cookie')
        x._free = Mock()
        x._error = Mock(return_value=0)
        for code in (3, 10):
            with self.subTest(code=code):
                error = _XcbError(0, code)
                x._check = Mock(return_value=C.cast(C.pointer(error), C.c_void_p).value)
                if code == 3:
                    x.hide(5)
                else:
                    with self.assertRaisesRegex(OSError, 'error 10'):
                        x.hide(5)


class NativeOptInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_only_exact_opt_in_on_xcb_and_initialization_failure_falls_back(self):
        for env, platform, expected in [('1', 'xcb', True), ('0', 'xcb', False), ('1', 'wayland', False)]:
            with self.subTest(env=env, platform=platform), patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': env}), \
                    patch.object(video.QGuiApplication, 'platformName', return_value=platform), \
                    patch.object(video, 'X11Native') as x:
                widget = video.VideoWidget()
                widget.timer.stop()
                self.assertEqual(x.called, expected)
                self.assertEqual(widget._native_parent is not None, expected)
                widget.shutdown()
        with patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': '1'}), \
                patch.object(video.QGuiApplication, 'platformName', return_value='xcb'), \
                patch.object(video, 'X11Native', side_effect=RuntimeError('unavailable')):
            widget = video.VideoWidget()
            widget.timer.stop()
            self.assertIsNone(widget._native_parent)
            widget.shutdown()

    def test_missing_native_host_fails_without_destroying_window(self):
        host, x11 = Mock(), Mock()
        host._native_parent, host._native_x11 = 42, x11
        host.winId.return_value = 200
        x11.window_exists.return_value = False
        with patch.object(video.QGuiApplication, 'sync'), self.assertRaisesRegex(RuntimeError, 'invalid native host'):
            video.VideoWidget._native_host(host)
        host.destroy.assert_not_called()

    def test_native_host_is_created_on_demand(self):
        with patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': '1'}), \
                patch.object(video.QGuiApplication, 'platformName', return_value='xcb'), \
                patch.object(video, 'X11Native'), \
                patch.object(video.VideoWidget, 'winId', return_value=456) as win_id:
            widget = video.VideoWidget()
            widget.timer.stop()
            try:
                win_id.assert_not_called()
                self.assertEqual(widget._native_host(), 456)
                self.assertEqual(widget._native_parent, 456)
                win_id.assert_called_once()
            finally:
                widget.shutdown()

    def test_player_start_packet_and_validation(self):
        packets = []
        def launch(args, **kwargs):
            with socket.socket(fileno=os.dup(int(args[2]))) as child:
                packets.append(json.loads(child.recv(32768)))
            return Mock(pid=999)
        with patch.object(video.subprocess, 'Popen', side_effect=launch):
            for parent in (None, 1234):
                player = video.Player('test', 'null', (2, 2), native_parent=parent)
                player.resources.close()
        self.assertNotIn('native_parent', packets[0])
        self.assertEqual(packets[1]['native_parent'], 1234)
        for invalid in (True, 0, -1, 2**32, '42'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                video.Player('test', 'null', native_parent=invalid)


if __name__ == '__main__':
    unittest.main()
