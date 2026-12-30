import errno
import fcntl
import functools
import hashlib
import http.server
import json
import mmap
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from frame_config import FRAME_HEADER, FRAME_STORAGE
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
from video import Player, VideoWidget


class PlayerFrameTests(unittest.TestCase):
    def setUp(self):
        self.file = tempfile.TemporaryFile()  # noqa: SIM115
        self.file.truncate(4096)
        self.memory = mmap.mmap(self.file.fileno(), 4096)
        self.player = Player.__new__(Player)
        self.player.file = self.file
        self.player.memory = self.memory
        self.player.width, self.player.height = 1, 1
        self.player.image = None
        self.addCleanup(self.file.close)
        self.addCleanup(self.memory.close)

    def publish(self, width, height, values):
        self.memory[:FRAME_HEADER] = struct.pack('=II', width, height)
        self.memory[FRAME_HEADER:FRAME_HEADER + len(values) * 4] = b''.join(
            value.to_bytes(4, sys.byteorder) for value in values)

    def test_odd_width_colors_padding_and_snapshot_after_unlock(self):
        colors = [0x123456, 0xff0011, 0x00ee20, 0x0000ff, 0xabcdef, 0xffffff]
        for width, height in ((3, 2), (1, 2), (5, 1)):
            with self.subTest(width=width, height=height):
                values = [color | (padding << 24) for color, padding in
                          zip(colors[:width * height], (0, 1, 127, 128, 254, 255))]
                self.publish(width, height, values)
                original_flock = fcntl.flock
                def unlock_and_mutate(fd, operation, original_flock=original_flock, values=values):
                    original_flock(fd, operation)
                    if operation == fcntl.LOCK_UN:
                        self.memory[FRAME_HEADER:FRAME_HEADER + len(values) * 4] = bytes(len(values) * 4)
                with patch('video.fcntl.flock', side_effect=unlock_and_mutate):
                    image = self.player.frame()
                self.assertIsNotNone(image)
                assert image is not None
                self.assertEqual(image.format(), QImage.Format.Format_RGB32)
                self.assertEqual((image.width(), image.height()), (width, height))
                for i, value in enumerate(values):
                    self.assertEqual(image.pixel(i % width, i // width), 0xff000000 | (value & 0xffffff))
                target = QImage(width, height, QImage.Format.Format_ARGB32)
                target.fill(QColor('magenta'))
                painter = QPainter(target)
                painter.drawImage(0, 0, image)
                painter.end()
                for i, value in enumerate(values):
                    self.assertEqual(target.pixel(i % width, i // width), 0xff000000 | (value & 0xffffff))

    def test_lock_contention_empty_header_and_resize(self):
        self.publish(3, 1, [0x00112233, 0x80445566, 0xff778899])
        first = self.player.frame()
        lock_fd = os.open(f'/proc/self/fd/{self.file.fileno()}', os.O_RDWR)
        self.addCleanup(os.close, lock_fd)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            self.publish(1, 2, [0x00abcdef, 0xff123456])
            self.assertIsNone(self.player.frame())
            self.assertIs(self.player.image, first)
            self.assertEqual((self.player.width, self.player.height), (3, 1))
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        resized = self.player.frame()
        self.assertIsNotNone(first)
        self.assertIsNotNone(resized)
        assert first is not None and resized is not None
        self.assertEqual((self.player.width, self.player.height), (1, 2))
        self.assertEqual([resized.pixel(0, y) for y in range(2)], [0xffabcdef, 0xff123456])
        self.assertEqual(first.pixel(0, 0), 0xff112233)
        self.publish(0, 0, [])
        self.assertIsNone(self.player.frame())
        self.assertIs(self.player.image, resized)
        self.assertEqual((self.player.width, self.player.height), (1, 2))
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(lock_fd, fcntl.LOCK_UN)


class ExitedEventDrainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = VideoWidget(audio='null', frame_size=(2, 2))
        self.widget.timer.stop()
        self.parent, self.child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.parent.setblocking(False)
        self.addCleanup(self.parent.close)
        self.addCleanup(self.child.close)
        self.player = MagicMock()
        self.player.socket = self.parent
        self.player.events.side_effect = lambda: Player.events(self.player)
        self.player.exited.return_value = True
        self.player.retiring = self.player.loaded = self.player.has_frame = False
        self.player.frame_pending = self.player.dynamic = False
        self.player.image = None
        self.player.volume_sent = 100
        self.player.process.pid = 1234
        self.player.retire.side_effect = lambda: setattr(self.player, 'retiring', True)
        self.player.reap.return_value = False
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.widget.shutdown()
        self.widget.deleteLater()

    def send(self, kind, **values):
        self.child.send(json.dumps(dict(kind=kind, **values)).encode())

    def test_pending_log_hint_before_error_does_not_set_extractor_hint(self):
        self.widget.load_file('private-source', preserve_current_on_failure=True)
        self.widget.waiting = None
        self.widget.pending = self.player
        self.player.exited.return_value = False
        self.send('playback_log_diagnostic', classification='http_403')
        self.send('playback_log_diagnostic', classification='https://secret.invalid')
        self.send('playback_log_diagnostic', classification=['http_403'])
        self.send('error', detail='private detail')
        with self.assertLogs('zaptux.audio', level='WARNING') as captured:
            self.widget._tick()
        hints = [r.__dict__['playback_log_class'] for r in captured.records if hasattr(r, 'playback_log_class')]
        self.assertEqual(hints, ['http_403'])
        self.assertIsNone(self.widget.extractor_hint)
        self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))
        self.assertNotIn('private detail', repr([r.__dict__ for r in captured.records]))

    def test_timeout_drains_queued_hints_without_auth_retry(self):
        self.widget.load_file('source', preserve_current_on_failure=True)
        self.widget.waiting = None
        self.widget.pending = self.player
        self.player.exited.return_value = False
        self.widget.deadline = 0
        self.send('playback_log_diagnostic', classification='connection_timed_out')
        self.send('extractor_diagnostic', classification='http_403')
        with self.assertLogs('zaptux.audio', level='WARNING') as captured:
            self.widget._tick()
        self.assertEqual(self.widget.status[0], 'timeout')
        self.assertIsNone(self.widget.extractor_hint)
        self.assertEqual([r.__dict__['playback_log_class'] for r in captured.records if hasattr(r, 'playback_log_class')],
                         ['connection_timed_out'])
        self.assertEqual([r.__dict__['extractor_class'] for r in captured.records if hasattr(r, 'extractor_class')], ['http_403'])

    def test_timeout_logs_queued_worker_error_without_changing_timeout(self):
        self.widget.load_file('source', preserve_current_on_failure=True)
        self.widget.waiting = None
        self.widget.pending = self.player
        self.player.exited.return_value = False
        self.widget.deadline = 0
        self.send('error', error_kind='end_file', mpv_reason=4, mpv_error=-13, detail='secret')
        with self.assertLogs('zaptux.audio', level='WARNING') as captured:
            self.widget._tick()
        self.assertEqual(self.widget.status[0], 'timeout')
        failures = [r for r in captured.records if getattr(r, 'category', None) == 'timeout']
        self.assertEqual(len(failures), 1)
        self.assertEqual(tuple(failures[0].__dict__[key] for key in ('error_kind', 'mpv_reason', 'mpv_error')),
                         ('end_file', 4, -13))
        self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))

    def test_terminal_error_after_multiple_bounded_batches(self):
        for role in ('current', 'pending'):
            with self.subTest(role=role):
                self.player.retiring = False
                setattr(self.widget, role, self.player)
                if role == 'pending':
                    self.widget.phase = 'loading'
                    self.widget.deadline = time.monotonic() + 60
                for _ in range(128):
                    self.send('volume_ack', volume='100')
                self.send('error', detail='terminal failure')
                self.widget._tick()
                self.assertIs(getattr(self.widget, role), self.player)
                self.widget._tick()
                self.assertIs(getattr(self.widget, role), self.player)
                self.widget._tick()
                self.assertIsNone(getattr(self.widget, role))
                self.assertEqual(self.widget.status, ('error', 'terminal failure'))
                self.widget.retired.clear()
                self.widget.phase = None

    def test_real_process_exit_preserves_queued_terminal_error(self):
        code = ("import json, socket, sys; "
                "s = socket.socket(fileno=int(sys.argv[1])); "
                "[s.send(json.dumps({'kind': 'volume_ack', 'volume': '100'}).encode()) for _ in range(128)]; "
                "s.send(json.dumps({'kind': 'error', 'detail': 'process terminal'}).encode()); s.close()")
        process = subprocess.Popen([sys.executable, '-c', code, str(self.child.fileno())],
                                   pass_fds=(self.child.fileno(),))
        self.addCleanup(process.wait, timeout=2)
        self.player.process = process
        self.player._ownership_lost = False
        self.player.exited.side_effect = lambda: Player.exited(self.player)
        deadline = time.monotonic() + 3
        while not self.player.exited() and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertTrue(self.player.exited(), 'child did not exit')
        self.widget.current = self.player
        self.widget._tick()
        self.widget._tick()
        self.assertIs(self.widget.current, self.player)
        self.widget._tick()
        self.assertEqual(self.widget.status, ('error', 'process terminal'))

    def test_exited_pending_mute_ack_does_not_promote_player(self):
        self.widget.pending = self.player
        self.widget.phase = 'unmuting'
        self.widget.deadline = time.monotonic() + 60
        self.widget.handoff_mute_request = 7
        self.send('mute_ack', request=7, mute='no')
        for _ in range(64):
            self.send('volume_ack', volume='100')
        self.send('error', detail='terminal after ack')
        self.widget._tick()
        self.assertIs(self.widget.pending, self.player)
        self.assertIsNone(self.widget.current)
        self.widget._tick()
        self.assertEqual(self.widget.status, ('error', 'terminal after ack'))

    def test_live_pending_full_batch_defers_handoff_until_later_error(self):
        self.player.exited.return_value = False
        self.widget.pending = self.player
        self.widget.phase = 'loading'
        self.widget.deadline = time.monotonic() + 60
        self.player.frame.return_value = QImage(2, 2, QImage.Format.Format_RGB32)
        self.send('loaded', mute='yes')
        self.send('frame')
        for _ in range(62):
            self.send('volume_ack', volume='100')
        self.send('error', detail='later failure')
        self.widget._tick()
        self.assertEqual(self.widget.phase, 'loading')
        self.player.send.assert_not_called()
        self.widget._tick()
        self.assertEqual(self.widget.status, ('error', 'later failure'))

    def test_live_pending_full_batch_resumes_readiness_after_empty_drain(self):
        self.player.exited.return_value = False
        self.widget.pending = self.player
        self.widget.phase = 'loading'
        self.widget.deadline = time.monotonic() + 60
        self.player.frame.return_value = QImage(2, 2, QImage.Format.Format_RGB32)
        self.send('loaded', mute='yes')
        self.send('frame')
        for _ in range(62):
            self.send('volume_ack', volume='100')
        self.widget._tick()
        self.assertEqual(self.widget.phase, 'loading')
        self.widget._tick()
        self.assertEqual(self.widget.phase, 'unmuting')
        self.player.send.assert_called_once()

    def test_live_pending_full_batch_defers_mute_ack_without_losing_it(self):
        self.player.exited.return_value = False
        self.widget.pending = self.player
        self.widget.phase = 'unmuting'
        self.widget.deadline = time.monotonic() + 60
        self.widget.handoff_mute_request = 7
        self.send('mute_ack', request=7, mute='no')
        for _ in range(63):
            self.send('volume_ack', volume='100')
        self.widget._tick()
        self.assertIs(self.widget.pending, self.player)
        self.assertIsNone(self.widget.current)
        self.widget._tick()
        self.assertIs(self.widget.current, self.player)

    def test_live_pending_full_batch_mute_ack_then_error_does_not_promote(self):
        self.player.exited.return_value = False
        self.widget.pending = self.player
        self.widget.phase = 'unmuting'
        self.widget.deadline = time.monotonic() + 60
        self.widget.handoff_mute_request = 7
        self.send('mute_ack', request=7, mute='no')
        for _ in range(63):
            self.send('volume_ack', volume='100')
        self.send('error', detail='later failure')
        self.widget._tick()
        self.assertIs(self.widget.pending, self.player)
        self.assertIsNone(self.widget.current)
        self.widget._tick()
        self.assertEqual(self.widget.status, ('error', 'later failure'))

    def test_exit_between_empty_read_and_exit_check(self):
        self.widget.current = self.player
        self.player.exited.side_effect = [False, True, True]
        def events():
            yield from Player.events(self.player)
            self.send('error', detail='raced failure')
            self.player.events.side_effect = lambda: Player.events(self.player)
        self.player.events.side_effect = events
        self.widget._tick()
        self.assertIs(self.widget.current, self.player)
        self.widget._tick()
        self.assertIsNone(self.widget.current)
        self.assertEqual(self.widget.status, ('error', 'raced failure'))

    def test_exit_without_terminal_event_and_shutdown_during_backlog(self):
        self.widget.current = self.player
        for _ in range(65):
            self.send('volume_ack', volume='100')
        self.widget._tick()
        self.assertIs(self.widget.current, self.player)
        self.widget._tick()
        self.assertEqual(self.widget.status, ('error', 'player exited'))
        self.widget.retired.clear()
        self.player.retiring = False
        self.widget.current = self.player
        for _ in range(65):
            self.send('volume_ack', volume='100')
        self.widget._tick()
        self.widget.shutdown()
        self.assertIsNone(self.widget.current)
        self.assertTrue(self.player.retiring)


class AdaptiveRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = 100.0
        clock = patch('video.time.monotonic', lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.widget = VideoWidget(dynamic_resize=True)
        self.widget.timer.stop()
        self.widget.resize(3840, 2160)
        self.widget.show()
        self.widget._update_dynamic_size()
        self.now += .2
        self.widget._update_dynamic_size()
        self.player = MagicMock()
        self.player.loaded = True
        self.player.buffering = False
        self.player.retiring = False
        self.player.dynamic = True
        self.player.frame_pending = False
        self.player.exited.return_value = False
        self.player.width, self.player.height = self.widget.frame_size
        self.player.resize_wanted = self.player.resize_sent = self.widget.frame_size
        self.apply_resize = True
        def request_resize(dimensions):
            self.player.resize_wanted = dimensions
        def flush_resize():
            self.player.resize_sent = self.player.resize_wanted
        def frame():
            if self.apply_resize:
                self.player.width, self.player.height = self.player.resize_sent
            return QImage(2, 2, QImage.Format.Format_RGB32)
        self.player.request_resize.side_effect = request_resize
        self.player.flush_resize.side_effect = flush_resize
        self.player.frame.side_effect = frame
        self.events = []
        self.player.events.side_effect = lambda: iter(self.events.pop(0) if self.events else [])
        self.commands = []
        self.player.send.side_effect = lambda kind, **kw: self.commands.append((kind, kw))
        self.widget.current = self.player
        self.widget.status = ('loaded', None)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.widget.current = None
        self.widget.shutdown()
        self.widget._tick()
        self.widget.deleteLater()

    def tick(self, dt: float = 0, events=()):
        self.now += dt
        self.events.append(list(events))
        self.widget._tick()

    def reply(self, fps):
        request = self.widget._source_expected
        self.assertIsNotNone(request)
        self.tick(events=[{'kind': 'render_stats', 'request': request, 'source_fps': fps},
                          {'kind': 'frame'}])

    def exercise(self, copies_per_second, duration=2.1, fps=20):
        # Tick 20 times per second, optionally omitting a copy each second.
        for i in range(round(duration * 20)):
            events = []
            if i % 20 < copies_per_second:
                events.append({'kind': 'frame'})
            if self.widget._source_expected is not None:
                events.append({'kind': 'render_stats', 'request': self.widget._source_expected,
                               'source_fps': fps})
            self.tick(.05, events)

    def test_buffering_interrupts_measurement_and_resume_starts_fresh(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.exercise(10, 1.5)
        self.assertIsNotNone(self.widget._auto_started)
        self.tick(events=[{'kind': 'buffering', 'active': True}])
        sample = self.widget.sample_render_metrics()
        self.assertTrue(sample['buffering'])
        self.assertIsNone(sample['window_gui_acquired_fps'])
        self.assertIsNone(sample['efficiency_percent'])
        self.exercise(10, 3)
        self.assertIsNone(self.widget._auto_cap)
        self.assertIsNone(self.widget._auto_started)
        self.tick(events=[{'kind': 'buffering', 'active': False}])
        sample = self.widget.sample_render_metrics()
        self.assertFalse(sample['buffering'])
        self.assertEqual(sample['window_gui_acquired_frames'], 0)
        self.exercise(10, 1.5)
        self.assertIsNone(self.widget._auto_cap)
        self.exercise(10, .8)
        self.assertEqual(self.widget._auto_cap, 1440)

    def test_full_batch_resets_auto_before_buffering_in_next_batch(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.exercise(10, 1.95)
        self.assertIsNotNone(self.widget._auto_started)
        self.assertIsNone(self.widget._auto_cap)
        self.events.extend([[{'kind': 'volume_ack', 'volume': '100'}] * 64,
                            [{'kind': 'buffering', 'active': True}]])
        self.now += .1
        self.widget._tick()
        self.assertIsNone(self.widget._auto_cap)
        self.assertIsNone(self.widget._auto_started)
        self.assertFalse(self.player.buffering)
        self.now += .05
        self.widget._tick()
        self.assertTrue(self.player.buffering)
        self.assertIsNone(self.widget._auto_cap)
        self.tick(events=[{'kind': 'buffering', 'active': False}])
        self.exercise(10, 1.5)
        self.assertIsNone(self.widget._auto_cap)
        self.exercise(10, .8)
        self.assertEqual(self.widget._auto_cap, 1440)

    def test_full_batch_without_buffering_requires_fresh_auto_interval(self):
        self.tick()
        self.reply(20)
        self.exercise(10, 1.95)
        self.assertIsNotNone(self.widget._auto_started)
        self.tick(.1, [{'kind': 'volume_ack', 'volume': '100'}] * 64)
        self.assertIsNone(self.widget._auto_cap)
        self.assertIsNone(self.widget._auto_started)
        self.tick(.05, [{'kind': 'frame'}])
        self.assertIsNotNone(self.widget._auto_started)
        self.exercise(10, 1.5)
        self.assertIsNone(self.widget._auto_cap)
        self.exercise(10, .8)
        self.assertEqual(self.widget._auto_cap, 1440)

    def test_short_buffering_transition_in_one_batch_resets_observation(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.exercise(10, 1.5)
        epoch = self.widget.render_metrics()['player_epoch']
        self.tick(events=[{'kind': 'buffering', 'active': True},
                          {'kind': 'buffering', 'active': False}])
        self.assertFalse(self.widget.sample_render_metrics()['buffering'])
        self.assertEqual(self.widget.render_metrics()['player_epoch'], epoch + 2)
        self.assertIsNone(self.widget._auto_started)
        self.exercise(10, 1.5)
        self.assertIsNone(self.widget._auto_cap)

    def test_buffering_preserves_disabled_metrics_but_resets_auto(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.exercise(10, 1)
        self.widget.set_render_metrics_enabled(False)
        frozen = self.widget.render_metrics()
        self.assertGreater(frozen['gui_acquired_frames'], 0)
        for active in (True, False):
            self.tick(.1, [{'kind': 'buffering', 'active': active}])
            snapshot = self.widget.render_metrics()
            self.assertEqual(snapshot['buffering'], active)
            for key in ('frame_notifications', 'coalesced_notifications', 'gui_acquired_frames',
                        'elapsed_seconds', 'gui_acquired_fps', 'player_epoch'):
                self.assertEqual(snapshot[key], frozen[key], key)
            self.assertIsNone(self.widget._auto_started)
        self.widget.set_render_metrics_enabled(True)
        self.assertEqual(self.widget.render_metrics()['gui_acquired_frames'], 0)

    def test_coalesced_buffering_interrupt_resets_active_observation(self):
        self.player.buffering = False
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.exercise(10, 1.5)
        epoch = self.widget.render_metrics()['player_epoch']
        self.tick(events=[{'kind': 'buffering', 'active': False, 'interrupted': True}])
        self.assertEqual(self.widget.render_metrics()['player_epoch'], epoch + 1)
        self.assertIsNone(self.widget._auto_started)
        self.exercise(10, 1.5)
        self.assertIsNone(self.widget._auto_cap)

    def test_pending_buffering_does_not_affect_current_player(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        pending = MagicMock()
        pending.buffering = False
        pending.retiring = False
        pending.dynamic = False
        pending.frame_pending = False
        pending.exited.return_value = False
        pending.events.return_value = iter([{'kind': 'buffering', 'active': True}])
        self.widget.pending = pending
        self.tick(.1)
        self.assertTrue(pending.buffering)
        self.assertFalse(self.widget.sample_render_metrics()['buffering'])
        self.widget.pending = None
        self.widget.current = pending
        self.assertTrue(self.widget.sample_render_metrics()['buffering'])

    def test_low_fps_without_buffering_remains_measurable(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.widget.sample_render_metrics()
        self.exercise(2, 1)
        sample = self.widget.sample_render_metrics()
        self.assertFalse(sample['buffering'])
        self.assertAlmostEqual(sample['window_gui_acquired_fps'], 2.0)
        self.assertAlmostEqual(sample['efficiency_percent'], 10.0)

    def test_unknown_cache_state_disables_auto_until_known(self):
        self.player.buffering = None
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(20)
        self.exercise(10, 3)
        self.assertIsNone(self.widget.render_metrics()['buffering'])
        self.assertIsNone(self.widget._auto_cap)
        self.assertIsNone(self.widget._auto_started)
        self.tick(events=[{'kind': 'buffering', 'active': False}])
        self.exercise(10, 2.4)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.tick(events=[{'kind': 'buffering', 'active': None}])
        self.assertIsNone(self.widget.render_metrics()['buffering'])
        self.assertIsNone(self.widget._auto_started)

    def test_auto_threshold_steps_and_resize_reset(self):
        self.tick()
        self.reply(20)
        self.exercise(10, 1.95)
        self.assertIsNone(self.widget._auto_cap)
        self.exercise(10, .1)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.tick(.2)
        self.tick(.2)
        self.assertEqual(self.widget.frame_size, (2560, 1440))
        self.assertEqual(self.widget._auto_cap, 1440)
        self.exercise(10, 2.2)
        self.assertEqual(self.widget._auto_cap, 1080)
        self.exercise(20, 2.2)
        cap = self.widget._auto_cap
        self.assertIsNotNone(cap)
        assert cap is not None
        self.assertLessEqual(cap, 1080)

    def test_successful_window_starts_a_new_nonoverlapping_window(self):
        self.tick()
        self.reply(20)
        self.exercise(20, 2.1)
        self.assertIsNone(self.widget._auto_cap)
        previous_start = self.widget._auto_started
        self.assertIsNotNone(previous_start)
        self.exercise(10, 1.8)
        self.assertIsNone(self.widget._auto_cap)
        self.assertEqual(self.widget._auto_started, previous_start)
        self.exercise(10, .3)
        self.assertEqual(self.widget._auto_cap, 1440)

    def test_auto_reduces_below_95_percent_not_at_95(self):
        self.tick()
        self.reply(20)
        self.tick(events=[{'kind': 'frame'}])
        self.now += 2
        self.widget._source_at = self.now
        self.widget._last_copy_at = self.now
        self.widget._copy_times.clear()
        self.widget._copy_times.extend([self.now] * 38)
        self.widget._update_auto(self.now)
        self.assertIsNone(self.widget._auto_cap)
        self.now += 2
        self.widget._source_at = self.now
        self.widget._last_copy_at = self.now
        self.widget._copy_times.extend([self.now] * 37)
        self.widget._update_auto(self.now)
        self.assertEqual(self.widget._auto_cap, 1440)

    def test_auto_target_rates_and_two_second_threshold(self):
        for mode in ('auto', 'auto_session'):
            for source, copies, reduces in ((24, 46, False), (24, 45, True),
                                            (30, 57, False), (30, 56, True),
                                            (60, 80, False), (60, 57, False),
                                            (60, 56, True)):
                with self.subTest(mode=mode, source=source, copies=copies):
                    self.widget.set_render_resolution('720p')
                    self.widget.set_render_resolution(mode)
                    self.tick()
                    self.reply(source)
                    self.assertEqual(self.widget.sample_render_metrics()['target_fps'], min(source, 30))
                    self.now = float(int(self.now) + 1)
                    self.widget._auto_started = self.widget._source_at = self.widget._last_copy_at = self.now
                    self.now += 1.99
                    self.widget._source_at = self.widget._last_copy_at = self.now
                    self.widget._copy_times.clear()
                    self.widget._copy_times.extend([self.now] * copies)
                    self.widget._update_auto(self.now)
                    self.assertIsNone(self.widget._auto_cap)
                    self.now = self.widget._auto_started + 2.0
                    self.widget._source_at = self.widget._last_copy_at = self.now
                    self.widget._update_auto(self.now)
                    self.assertEqual(self.widget._auto_cap, 1440 if reduces else None)

    def test_selected_decoder_freshness_and_independent_source_fps(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        request = self.widget._source_expected
        self.tick(events=[{'kind': 'render_stats', 'request': request,
                           'source_fps': None, 'hwdec_current': 'no'}])
        sample = self.widget.sample_render_metrics()
        self.assertIsNone(sample['source_fps'])
        self.assertEqual(sample['hwdec_current'], 'no')
        self.now += 2
        self.assertEqual(self.widget.sample_render_metrics()['hwdec_current'], 'no')
        self.now += .01
        self.assertIsNone(self.widget.sample_render_metrics()['hwdec_current'])
        self.tick()
        self.tick(events=[{'kind': 'render_stats', 'request': self.widget._source_expected,
                           'source_fps': 25, 'hwdec_current': 'vaapi-copy'}])
        self.assertEqual(self.widget.sample_render_metrics()['hwdec_current'], 'vaapi-copy')
        self.tick(1)
        self.tick(events=[{'kind': 'render_stats', 'request': self.widget._source_expected,
                           'source_fps': 25, 'hwdec_current': 'https://secret.example/video'}])
        sample = self.widget.sample_render_metrics()
        self.assertEqual(sample['source_fps'], 25)
        self.assertIsNone(sample['hwdec_current'])

    def test_delayed_matching_stats_use_request_time_for_freshness(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        request = self.widget._source_expected
        self.tick(1.9, [{'kind': 'render_stats', 'request': request,
                         'source_fps': 25, 'hwdec_current': 'no'}])
        sample = self.widget.sample_render_metrics()
        self.assertEqual(sample['source_fps'], 25)
        self.assertEqual(sample['hwdec_current'], 'no')
        request = self.widget._source_expected
        self.now += .11
        sample = self.widget.sample_render_metrics()
        self.assertIsNone(sample['source_fps'])
        self.assertIsNone(sample['hwdec_current'])
        self.tick(2, [{'kind': 'render_stats', 'request': request,
                       'source_fps': 99, 'hwdec_current': 'cuda'}])
        sample = self.widget.sample_render_metrics()
        self.assertIsNone(sample['source_fps'])
        self.assertIsNone(sample['hwdec_current'])
        self.tick(events=[{'kind': 'render_stats', 'request': self.widget._source_expected,
                           'source_fps': 30, 'hwdec_current': 'no'}])
        sample = self.widget.sample_render_metrics()
        self.assertEqual(sample['source_fps'], 30)
        self.assertEqual(sample['hwdec_current'], 'no')

    def test_selected_decoder_rejects_stale_reply_and_resets_on_player_change(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        old_request = self.widget._source_expected
        self.tick(1)
        request = self.widget._source_expected
        self.tick(events=[{'kind': 'render_stats', 'request': old_request, 'hwdec_current': 'cuda'},
                          {'kind': 'render_stats', 'request': request, 'hwdec_current': 'no'}])
        self.assertEqual(self.widget.sample_render_metrics()['hwdec_current'], 'no')
        self.widget.current = None
        self.assertIsNone(self.widget.sample_render_metrics()['hwdec_current'])
        self.widget.current = self.player
        self.tick(events=[{'kind': 'render_stats', 'request': request, 'hwdec_current': 'cuda'}])
        self.assertIsNone(self.widget.sample_render_metrics()['hwdec_current'])

    def test_target_metrics_freshness_manual_and_source_ratio(self):
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(60)
        self.now += 1
        self.widget._render_metrics['gui_acquired_frames'] = 40
        sample = self.widget.sample_render_metrics()
        self.assertEqual(sample['target_fps'], 30)
        self.assertEqual(sample['source_fps'], 60)
        self.assertAlmostEqual(sample['efficiency_percent'], 100 * 40 / 60)
        self.now += 1
        self.assertEqual(self.widget.sample_render_metrics()['target_fps'], 30)
        self.now += .01
        sample = self.widget.sample_render_metrics()
        self.assertIsNone(sample['source_fps'])
        self.assertIsNone(sample['target_fps'])
        self.widget.set_render_resolution('720p')
        self.tick()
        self.reply(60)
        sample = self.widget.sample_render_metrics()
        self.assertEqual(sample['source_fps'], 60)
        self.assertIsNone(sample['target_fps'])
        self.exercise(10, 3, fps=60)
        self.assertIsNone(self.widget._auto_cap)

    def test_render_metrics_report_current_image_not_requested_size(self):
        self.player.image = None
        self.assertIsNone(self.widget.render_metrics()['render_size'])
        self.player.image = QImage(853, 480, QImage.Format.Format_RGB32)
        self.assertEqual(self.widget.render_metrics()['render_size'], (853, 480))
        self.widget.frame_size = (2560, 1440)
        self.assertEqual(self.widget.render_metrics()['render_size'], (853, 480))
        self.player.image = QImage(1280, 720, QImage.Format.Format_RGB32)
        self.assertEqual(self.widget.render_metrics()['render_size'], (1280, 720))

    def test_auto_does_not_reduce_at_or_above_source_rate(self):
        self.tick()
        self.reply(20)
        self.exercise(20, 4.0)
        self.assertIsNone(self.widget._auto_cap)

    def test_inactive_unknown_manual_and_small_window(self):
        self.tick()
        self.reply(None)
        self.exercise(10, 3, fps=0)
        self.assertIsNone(self.widget._auto_cap)
        self.tick(events=[{'kind': 'render_stats', 'request': self.widget._source_expected,
                           'source_fps': 20}])
        self.tick(3)
        self.assertIsNone(self.widget._auto_cap)
        self.widget.set_render_resolution('720p')
        self.assertIsNone(self.widget._source_fps)
        before = len(self.commands)
        self.tick(1)
        self.assertEqual(len(self.commands), before)
        self.widget.set_render_resolution('auto')
        self.widget.resize(300, 200)
        self.tick(.2)
        self.tick(.2)
        self.exercise(10, 3)
        self.assertEqual(self.widget.frame_size, (300, 200))
        self.assertIsNone(self.widget._auto_cap)

    def test_waits_for_worker_resize_and_new_sustained_observation(self):
        self.tick()
        self.reply(20)
        self.apply_resize = False
        self.exercise(10, 2.2)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.exercise(10, 5)
        self.assertEqual(self.widget.frame_size, (2560, 1440))
        self.assertNotEqual((self.player.width, self.player.height), self.widget.frame_size)
        self.assertIsNone(self.widget._auto_started)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.apply_resize = True
        self.exercise(10, 1.9)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.exercise(10, .3)
        self.assertEqual(self.widget._auto_cap, 1080)

    def test_unstable_playback_and_source_rates_reset_observation(self):
        self.tick()
        self.reply(20)
        self.exercise(10, 1.5)
        self.widget.hide()
        self.exercise(10, 3)
        self.assertIsNone(self.widget._auto_cap)
        self.widget.show()
        self.exercise(10, 1.5)
        self.widget.phase = 'loading'
        self.widget.deadline = self.now + 100
        self.exercise(10, 3)
        self.assertIsNone(self.widget._auto_cap)
        self.widget.phase = None
        self.widget.status = ('error', None)
        self.exercise(10, 3)
        self.assertIsNone(self.widget._auto_cap)
        self.widget.status = ('loaded', None)
        for fps in (20, 30, 20, 30, 20, 30):
            self.exercise(10, 1, fps=fps)
        self.assertIsNone(self.widget._auto_cap)
        self.exercise(10, 2.5, fps=30)
        self.assertEqual(self.widget._auto_cap, 1440)

    def test_invalid_fps_backpressure_and_bounded_rolling_window(self):
        self.player.send.side_effect = [BlockingIOError(), None]
        self.tick()
        self.assertIsNone(self.widget._source_expected)
        self.tick(.5)
        self.assertEqual(self.player.send.call_count, 1)
        self.tick(.5)
        self.assertIsNotNone(self.widget._source_expected)
        self.player.send.side_effect = lambda kind, **kw: self.commands.append((kind, kw))
        for value in (None, 0, -1, 0.00001, 241, float('nan'), float('inf'), True, 10**400):
            self.tick(events=[{'kind': 'render_stats', 'request': self.widget._source_expected,
                               'source_fps': value}, {'kind': 'frame'}])
            sample = self.widget.sample_render_metrics()
            self.assertIsNone(sample['source_fps'])
            self.assertIsNone(sample['target_fps'])
            self.tick(1)
        self.reply(20)
        self.exercise(20, 30)
        self.assertIsNone(self.widget._auto_cap)
        self.assertLessEqual(len(self.widget._copy_times), 41)

    def test_transient_low_rate_does_not_trigger_step(self):
        self.tick()
        self.reply(20)
        self.tick(.05)
        self.exercise(20, 1.9)
        self.assertIsNone(self.widget._auto_cap)
        self.exercise(20, 2.2)
        self.assertIsNone(self.widget._auto_cap)

    def test_stalled_gui_and_late_source_reply_restart_measurement(self):
        self.tick()
        self.reply(20)
        self.exercise(10, 1.5)
        self.assertIsNotNone(self.widget._auto_started)
        self.widget._source_next = self.now
        self.tick(events=[{'kind': 'frame'}])
        request = self.widget._source_expected
        self.assertIsNotNone(request)
        self.tick(3, [{'kind': 'render_stats', 'request': request, 'source_fps': 20},
                      {'kind': 'frame'}])
        self.assertIsNone(self.widget._auto_cap)
        self.assertIsNone(self.widget._auto_started)
        self.assertIsNone(self.widget.sample_render_metrics()['source_fps'])
        self.exercise(10, 1.8)
        self.assertIsNone(self.widget._auto_cap)

    def test_switching_manual_to_auto_restarts_at_full_size(self):
        self.tick()
        self.reply(20)
        self.exercise(10, 2.2)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.widget.set_render_resolution('720p')
        self.exercise(10, 1)
        self.assertEqual(self.widget.frame_size, (1280, 720))
        self.widget.set_render_resolution('auto')
        self.assertIsNone(self.widget._source_fps)
        self.exercise(20, 1)
        self.assertEqual(self.widget.frame_size, (3840, 2160))
        self.assertIsNone(self.widget._auto_cap)

    def test_session_cap_survives_player_changes_but_measurements_restart(self):
        self.widget.set_render_resolution('auto_session')
        self.tick()
        self.reply(20)
        self.exercise(10, 2.2)
        self.assertEqual(self.widget.get_session_render_cap(), 1440)
        self.tick(.2)
        self.tick(.2)
        self.exercise(10, 1)
        old_request = self.widget._source_expected
        self.assertIsNotNone(self.widget._auto_started)
        for current in (None, MagicMock(), self.player):
            self.widget.current = current
            self.widget.render_metrics()
            self.assertEqual(self.widget.get_session_render_cap(), 1440)
            self.assertIsNone(self.widget._source_fps)
            self.assertIsNone(self.widget._source_expected)
            self.assertIsNone(self.widget._auto_started)
            self.assertFalse(self.widget._copy_times)
        self.tick(events=[{'kind': 'render_stats', 'request': old_request, 'source_fps': 99}])
        self.assertIsNone(self.widget._source_fps)
        self.exercise(10, 1)
        self.assertEqual(self.widget.get_session_render_cap(), 1440)
        self.exercise(10, 1.3)
        self.assertEqual(self.widget.get_session_render_cap(), 1080)

    def test_auto_still_resets_cap_on_player_change(self):
        self.tick()
        self.reply(20)
        self.exercise(10, 2.2)
        self.assertEqual(self.widget._auto_cap, 1440)
        self.widget.current = None
        self.widget.render_metrics()
        self.assertIsNone(self.widget._auto_cap)
        self.widget.current = self.player

    def test_session_cap_export_restore_validation_and_mode_resets(self):
        for method, args in ((self.widget.get_session_render_cap, ()),
                             (self.widget.restore_session_render_cap, (720,))):
            with self.assertRaises(RuntimeError):
                method(*args)
        self.widget.set_render_resolution('auto_session')
        self.assertIsNone(self.widget.get_session_render_cap())
        for invalid in (True, 720.0, 0, 721, '720', [], float('nan')):
            with self.subTest(cap=invalid), self.assertRaises(ValueError):
                self.widget.restore_session_render_cap(invalid)
        for cap in (None, 2160, 1440, 1080, 720, 480, 360):
            self.widget.restore_session_render_cap(cap)
            self.assertEqual(self.widget.get_session_render_cap(), cap)
        self.widget.set_render_resolution('auto_session')
        self.assertEqual(self.widget.get_session_render_cap(), 360)
        for mode in ('720p', 'auto'):
            self.widget.set_render_resolution(mode)
            self.widget.set_render_resolution('auto_session')
            self.assertIsNone(self.widget.get_session_render_cap())
            self.widget.restore_session_render_cap(720)
        replacement = VideoWidget(dynamic_resize=True)
        replacement.timer.stop()
        try:
            replacement.set_render_resolution('auto_session')
            self.assertIsNone(replacement.get_session_render_cap())
            replacement.restore_session_render_cap(self.widget.get_session_render_cap())
            self.assertEqual(replacement.get_session_render_cap(), 720)
            replacement.restore_session_render_cap(None)
            self.assertIsNone(replacement.get_session_render_cap())
        finally:
            replacement.shutdown()
            replacement._tick()
            replacement.deleteLater()

    def test_session_restore_restarts_measurement_and_resizes(self):
        self.widget.set_render_resolution('auto_session')
        self.tick()
        self.reply(20)
        self.exercise(10, 1)
        stale = self.widget._source_expected
        self.widget.restore_session_render_cap(1080)
        self.assertIsNone(self.widget._source_fps)
        self.assertIsNone(self.widget._auto_started)
        self.tick(events=[{'kind': 'render_stats', 'request': stale, 'source_fps': 99}])
        self.assertIsNone(self.widget._source_fps)
        self.exercise(20, 1)
        self.assertEqual(self.widget.frame_size, (1920, 1080))
        self.assertEqual(self.widget.get_session_render_cap(), 1080)
        self.widget.restore_session_render_cap(None)
        self.exercise(20, 1)
        self.assertEqual(self.widget.frame_size, (3840, 2160))

    def test_stats_polling_stale_replies_and_ratio(self):
        self.tick()
        self.assertEqual([kind for kind, _ in self.commands], ['render_stats'])
        first = self.widget._source_expected
        self.tick(.5)
        self.assertEqual(len(self.commands), 1)
        self.tick(.5)
        second = self.widget._source_expected
        self.tick(events=[{'kind': 'render_stats', 'request': first, 'source_fps': 1},
                          {'kind': 'render_stats', 'request': second, 'source_fps': 10}])
        self.assertEqual(self.widget.sample_render_metrics()['source_fps'], 10)
        self.widget.set_render_metrics_enabled(True)
        self.tick()
        self.reply(10)
        self.exercise(20, 1, fps=10)
        sample = self.widget.sample_render_metrics()
        self.assertGreater(sample['window_gui_acquired_fps'], 10)
        self.assertEqual(sample['efficiency_percent'], 100)
        self.widget.set_render_resolution('720p')
        self.widget.set_render_metrics_enabled(False)
        count = len(self.commands)
        self.tick(2)
        self.assertEqual(len(self.commands), count)
        self.assertIsNone(self.widget.sample_render_metrics()['source_fps'])


class RealMpvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.video = str(Path(cls.tmp.name) / 'moving.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=160x90:rate=15:duration=12', '-f', 'lavfi', '-i',
                        'sine=frequency=440:duration=12', '-c:v', 'ffv1', '-c:a', 'pcm_s16le',
                        '-y', cls.video], check=True, timeout=30)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.widget = VideoWidget(audio='null', frame_size=(320, 180))
        self.frames = []
        self.widget.frame_changed.connect(lambda image: self.frames.append(hashlib.sha256(bytes(image.constBits())).digest()))

    def tearDown(self):
        self.widget.shutdown()
        self.wait(lambda: self.widget._shutdown_emitted, 5)

    def wait(self, predicate, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        self.fail(f'timed out: {self.widget.status}, phase={self.widget.phase}')

    def ready(self):
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        current = self.widget.current
        assert current is not None
        return current


    def test_real_worker_fallback_backend_reaches_application_log(self):
        with (patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '1', 'DISPLAY': ':65432'}),
              self.assertLogs('zaptux.audio', level='INFO') as captured):
            player = self.ready()
        records = [r for r in captured.records if getattr(r, 'renderer_backend', None)]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].__dict__['renderer_backend'], 'software')
        self.assertEqual(records[0].__dict__['worker_pid'], player.process.pid)
        self.assertNotIn(self.video, repr([r.__dict__ for r in captured.records]))

    @unittest.skipUnless(os.environ.get('ZAPTUX_RUN_EGL_TESTS') == '1' and os.environ.get('DISPLAY'),
                         'explicit X11 EGL test opt-in required')
    def test_real_egl_backend_reaches_application_log(self):
        with (patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '1'}),
              self.assertLogs('zaptux.audio', level='INFO') as captured):
            player = self.ready()
        records = [r for r in captured.records if getattr(r, 'renderer_backend', None)]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].__dict__['renderer_backend'], 'x11-egl')
        self.assertEqual(records[0].__dict__['worker_pid'], player.process.pid)
        self.assertNotIn(self.video, repr([r.__dict__ for r in captured.records]))

    def test_real_default_resolution_and_detail(self):
        video = str(Path(self.tmp.name) / 'detail.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        "nullsrc=size=1280x720:rate=5:duration=3,geq=lum='if(mod(X,4),235,16)':cb=128:cr=128",
                        '-c:v', 'ffv1', '-y', video], check=True, timeout=30)
        widget = VideoWidget(audio='null')
        try:
            self.assertEqual(widget.frame_size, (1280, 720))
            widget.load_file(video)
            self.wait(lambda: widget.status[0] == 'loaded')
            assert widget.current is not None and widget.current.image is not None
            image = widget.current.image
            self.assertEqual((image.width(), image.height()), (1280, 720))
            # Details spaced closer than a 320-pixel render could retain.
            row = [image.pixelColor(x, 360).red() for x in range(500, 516)]
            self.assertGreater(max(row) - min(row), 100)
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_real_4k_resolution_and_detail(self):
        video = str(Path(self.tmp.name) / 'detail-4k.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        "nullsrc=size=3840x2160:rate=1:duration=5,geq=lum='if(mod(X,4),235,16)':cb=128:cr=128",
                        '-c:v', 'ffv1', '-threads', '1', '-y', video], check=True, timeout=60)
        widget = VideoWidget(audio='null')
        try:
            widget.load_file(video, timeout=20, frame_size=(3840, 2160))
            self.wait(lambda: widget.status[0] == 'loaded', timeout=20)
            assert widget.current is not None and widget.current.image is not None
            image = widget.current.image
            self.assertEqual((image.width(), image.height()), (3840, 2160))
            # Four-pixel stripes cannot survive a 720p or 1080p intermediate surface.
            row = [image.pixelColor(x, 1080).red() for x in range(1500, 1516)]
            self.assertGreater(max(row) - min(row), 100)
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_real_handoff_between_different_frame_sizes(self):
        old = self.ready()
        assert old.image is not None
        self.assertEqual((old.image.width(), old.image.height()), (320, 180))
        self.widget.load_file(self.video, frame_size=(640, 360))
        self.wait(lambda: self.widget.pending is not None)
        incoming = self.widget.pending
        assert incoming is not None
        self.assertIs(self.widget.current, old)
        self.assertEqual((old.width, old.height), (320, 180))
        self.assertEqual((incoming.width, incoming.height), (640, 360))
        self.wait(lambda: self.widget.current is incoming and self.widget.status[0] == 'loaded')
        assert incoming.image is not None
        self.assertEqual((incoming.image.width(), incoming.image.height()), (640, 360))
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.current is not incoming and self.widget.status[0] == 'loaded')
        assert self.widget.current is not None and self.widget.current.image is not None
        self.assertEqual((self.widget.current.image.width(), self.widget.current.image.height()), (320, 180))

    def test_real_dynamic_resize_keeps_worker_and_frames_moving(self):
        widget = VideoWidget(audio='null', frame_size=(320, 180), dynamic_resize=True)
        widget.resize(320, 180)
        widget.show()
        try:
            widget.load_file(self.video)
            self.wait(lambda: widget.status[0] == 'loaded')
            player = widget.current
            assert player is not None
            pid = player.process.pid
            for width, height in ((640, 360), (240, 240), (480, 270)):
                widget.resize(width, height)
                self.wait(lambda width=width, height=height: player.image is not None and
                          (player.image.width(), player.image.height()) == (width, height))
                self.assertIs(widget.current, player)
                self.assertEqual(player.process.pid, pid)
                assert player.image is not None
                before = bytes(player.image.constBits())
                self.wait(lambda before=before: player.image is not None and bytes(player.image.constBits()) != before)
            widget.load_file(self.video, frame_size=(160, 90))
            self.wait(lambda: widget.current is not player and widget.status[0] == 'loaded')
            fixed = widget.current
            assert fixed is not None
            widget.resize(500, 300)
            self.wait(lambda: widget.frame_size == (500, 300))
            self.assertEqual((fixed.width, fixed.height), (160, 90))
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_real_render_cap_change_resizes_same_worker(self):
        widget = VideoWidget(audio='null', frame_size=(320, 180), dynamic_resize=True)
        widget.resize(800, 450)
        widget.show()
        widget.set_render_metrics_enabled(True)
        try:
            with patch.object(widget, 'devicePixelRatioF', return_value=2.0):
                widget.set_render_resolution('720p')
                widget.load_file(self.video)
                self.wait(lambda: widget.status[0] == 'loaded')
                player = widget.current
                assert player is not None
                self.wait(lambda: (player.width, player.height) == (1280, 720))
                widget.set_render_resolution('auto')
                self.wait(lambda: (player.width, player.height) == (1600, 900))
                self.assertIs(widget.current, player)
                self.assertGreater(widget.render_metrics()['gui_acquired_frames'], 0)
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_dynamic_resize_during_real_handoff_and_future_load(self):
        widget = VideoWidget(audio='null', frame_size=(320, 180), dynamic_resize=True)
        widget.resize(320, 180)
        widget.show()
        try:
            widget.load_file(self.video)
            self.wait(lambda: widget.status[0] == 'loaded')
            old = widget.current
            widget.load_file(self.video)
            self.wait(lambda: widget.pending is not None)
            incoming = widget.pending
            assert incoming is not None
            widget.resize(600, 400)
            self.wait(lambda: widget.frame_size == (600, 400))
            self.wait(lambda: widget.current is incoming and widget.status[0] == 'loaded')
            self.wait(lambda: incoming.image is not None and
                      (incoming.image.width(), incoming.image.height()) == (600, 400))
            self.assertIsNot(old, incoming)
            widget.load_file(self.video)
            self.wait(lambda: widget.current is not incoming and widget.status[0] == 'loaded')
            assert widget.current is not None
            self.assertEqual((widget.current.width, widget.current.height), (600, 400))
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_resize_retries_when_frame_storage_is_locked(self):
        widget = VideoWidget(audio='null', frame_size=(320, 180), dynamic_resize=True)
        widget.resize(320, 180)
        widget.show()
        lock_fd = None
        try:
            widget.load_file(self.video)
            self.wait(lambda: widget.status[0] == 'loaded')
            player = widget.current
            assert player is not None
            lock_fd = os.open(f'/proc/self/fd/{player.file.fileno()}', os.O_RDWR)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            widget.resize(400, 300)
            self.wait(lambda: player.resize_sent == (400, 300))
            self.assertEqual((player.width, player.height), (320, 180))
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            self.wait(lambda: (player.width, player.height) == (400, 300))
            self.assertIs(widget.current, player)
        finally:
            if lock_fd is not None:
                os.close(lock_fd)
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_real_worker_waits_for_parent_frame_lock_then_publishes(self):
        make_file = tempfile.TemporaryFile
        handles = []
        def locked_file():
            parent = make_file()
            fcntl.flock(parent.fileno(), fcntl.LOCK_SH)
            handles.append(parent)
            return parent

        try:
            with patch('video.tempfile.TemporaryFile', side_effect=locked_file), \
                 patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '0'}):
                self.widget.load_file(self.video)
                self.wait(lambda: self.widget.pending is not None and self.widget.pending.loaded)
                player = self.widget.pending
                assert player is not None
                end = time.monotonic() + 0.5
                while time.monotonic() < end:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertEqual(bytes(player.memory[:FRAME_HEADER]), bytes(FRAME_HEADER))
                self.assertFalse(self.frames)
                fcntl.flock(handles[0].fileno(), fcntl.LOCK_UN)
                self.wait(lambda: bool(self.frames))
        finally:
            if handles and not handles[0].closed:
                fcntl.flock(handles[0].fileno(), fcntl.LOCK_UN)

    def test_frame_storage_reservation_precedes_worker_launch(self):
        calls = []
        reserve = os.posix_fallocate
        def allocate(fd, offset, length):
            calls.append(('reserve', offset, length))
            reserve(fd, offset, length)
        def launch(args, **kwargs):
            self.assertEqual(calls, [('reserve', 0, FRAME_STORAGE)])
            stat = os.fstat(kwargs['pass_fds'][1])
            self.assertEqual(stat.st_size, FRAME_STORAGE)
            self.assertGreaterEqual(stat.st_blocks * 512, FRAME_STORAGE)
            calls.append(('launch',))
            return MagicMock()
        with patch('video.os.posix_fallocate', side_effect=allocate), \
             patch('video.subprocess.Popen', side_effect=launch):
            player = Player(self.video, 'null', (1, 1))
            player.resources.close()
        self.assertEqual(calls[-1], ('launch',))

    def test_reservation_failure_closes_file_and_never_starts_worker(self):
        make_file = tempfile.TemporaryFile
        for error in (errno.ENOSPC, errno.EOPNOTSUPP):
            with self.subTest(errno=error):
                files = []
                def create_file(files=files):
                    file = make_file()
                    files.append(file)
                    return file
                with patch('video.tempfile.TemporaryFile', side_effect=create_file), \
                     patch('video.os.posix_fallocate', side_effect=OSError(error, 'failure')), \
                     patch('video.subprocess.Popen') as launch, \
                     self.assertRaisesRegex(OSError, 'unable to reserve frame storage') as caught:
                    Player(self.video, 'null')
                self.assertEqual(caught.exception.errno, error)
                launch.assert_not_called()
                self.assertTrue(files[0].closed)

    def test_unavailable_reservation_fails_without_launch(self):
        with patch('video.os.posix_fallocate', None), patch('video.subprocess.Popen') as launch, \
             self.assertRaisesRegex(OSError, 'reservation is unavailable') as caught:
            Player(self.video, 'null')
        self.assertEqual(caught.exception.errno, errno.ENOTSUP)
        launch.assert_not_called()

    def test_reservation_failure_preserves_current_when_requested(self):
        old = self.ready()
        with patch('video.os.posix_fallocate', side_effect=OSError(errno.ENOSPC, 'full')):
            self.widget.load_file(self.video, preserve_current_on_failure=True)
            self.wait(lambda: self.widget.status[0] == 'error')
        self.assertIs(self.widget.current, old)
        self.assertFalse(old.retiring)
        self.assertIsNone(self.widget.pending)
        detail = self.widget.status[1]
        assert isinstance(detail, str)
        self.assertIn('unable to reserve frame storage', detail)

    def test_resize_backpressure_coalesces_latest(self):
        player = Player(self.video, 'null', (160, 90))
        try:
            with patch.object(player, 'send', side_effect=[BlockingIOError(), None]) as send:
                player.request_resize((300, 200))
                player.flush_resize()
                self.assertEqual(player.resize_sent, (160, 90))
                player.request_resize((400, 250))
                player.flush_resize()
                self.assertEqual(player.resize_sent, (400, 250))
                self.assertEqual(send.call_args.kwargs['frame_size'], (400, 250))
        finally:
            player.retire()
            self.wait(player.reap, 5)

    def test_physical_size_is_debounced_and_bounded(self):
        widget = VideoWidget(dynamic_resize=True)
        widget.resize(3000, 2000)
        widget.show()
        try:
            with patch.object(widget, 'devicePixelRatioF', return_value=2.0):
                widget._update_dynamic_size()
                self.assertEqual(widget.frame_size, (1280, 720))
                widget._size_changed_at -= 1
                widget._update_dynamic_size()
                width, height = widget.frame_size
                self.assertLessEqual(max(width, height), 3840)
                self.assertLessEqual(width * height, 3840 * 2160)
                self.assertAlmostEqual(width / height, 1.5, places=2)
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_render_resolution_caps_physical_size_and_changes_at_runtime(self):
        widget = VideoWidget(dynamic_resize=True)
        widget.resize(1920, 1080)
        widget.show()
        try:
            with patch.object(widget, 'devicePixelRatioF', return_value=2.0):
                for cap, expected in [('720p', (1280, 720)), ('1080p', (1920, 1080)),
                                      ('1440p', (2560, 1440)), ('2160p', (3840, 2160)),
                                      ('auto', (3840, 2160))]:
                    widget.set_render_resolution(cap)
                    widget._update_dynamic_size()
                    widget._size_changed_at -= 1
                    widget._update_dynamic_size()
                    self.assertEqual(widget.frame_size, expected)
                widget.resize(600, 900)
                widget.set_render_resolution('720p')
                widget._update_dynamic_size()
                widget._size_changed_at -= 1
                widget._update_dynamic_size()
                self.assertEqual(widget.frame_size, (480, 720))
                for invalid in ('4k', None, 720, []):
                    with self.assertRaises(ValueError):
                        widget.set_render_resolution(invalid)
                self.assertEqual(widget.render_resolution, '720p')
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_dynamic_size_updates_waiting_race_and_active_players(self):
        widget = VideoWidget(audio='null', dynamic_resize=True)
        widget.resize(300, 200)
        widget.show()
        try:
            widget.load_file(self.video)
            current, pending, candidate = MagicMock(), MagicMock(), MagicMock()
            for player in (current, pending, candidate):
                player.dynamic = True
            widget.current, widget.pending = current, pending
            widget.race_players = {'direct': (candidate, object())}
            widget.race_options = (self.video, 10, (1280, 720), 0)
            widget._race_dynamic = True
            widget._update_dynamic_size()
            widget._size_changed_at -= 1
            widget._update_dynamic_size()
            assert widget.waiting is not None
            self.assertEqual(widget.waiting[3], (300, 200))
            self.assertEqual(widget.race_options[2], (300, 200))
            for player in (current, pending, candidate):
                player.request_resize.assert_called_once_with((300, 200))
            widget.waiting = None
            widget.current = widget.pending = None
            widget.race_players = {}
            widget.race_options = None
        finally:
            widget.shutdown()
            self.wait(lambda: widget._shutdown_emitted, 5)

    def test_non_widescreen_source_is_letterboxed_without_stretching(self):
        video = str(Path(self.tmp.name) / 'four-three.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'color=c=red:size=160x120:rate=5:duration=3', '-c:v', 'ffv1',
                        '-y', video], check=True, timeout=30)
        self.widget.load_file(video)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        assert self.widget.current is not None and self.widget.current.image is not None
        image = self.widget.current.image
        self.assertEqual((image.width(), image.height()), (320, 180))
        self.assertGreater(image.pixelColor(160, 90).red(), 200)
        self.assertLess(image.pixelColor(10, 90).red(), 20)
        self.assertLess(image.pixelColor(310, 90).red(), 20)

    def test_frame_notifications_are_coalesced_per_tick(self):
        player = MagicMock()
        player.loaded = True
        player.retiring = False
        player.process.poll.return_value = None
        player.events.return_value = iter([{'kind': 'frame'}] * 40)
        player.frame.return_value = None
        self.widget.current = player
        try:
            self.widget._tick()
            player.frame.assert_called_once()
        finally:
            self.widget.current = None

    def test_render_metrics_count_coalescing_and_successful_reads(self):
        player = MagicMock()
        player.loaded = True
        player.retiring = False
        player.dynamic = False
        player.frame_pending = False
        player.exited.return_value = False
        player.events.side_effect = [iter([{'kind': 'frame'}] * 3),
                                    iter([{'kind': 'frame'}] * 2), iter([])]
        player.frame.side_effect = [None, QImage(2, 2, QImage.Format.Format_RGB32), None]
        self.widget.current = player
        try:
            self.widget.set_render_metrics_enabled(True)
            self.widget._tick()
            self.widget._tick()
            metrics = self.widget.render_metrics()
            sample = self.widget.sample_render_metrics()
            self.assertEqual(sample['window_gui_acquired_frames'], 1)
            self.assertGreater(sample['window_gui_acquired_fps'], 0)
            self.assertEqual(self.widget.sample_render_metrics()['window_gui_acquired_frames'], 0)
            self.assertEqual(metrics['frame_notifications'], 5)
            self.assertEqual(metrics['coalesced_notifications'], 4)
            self.assertEqual(metrics['gui_acquired_frames'], 1)

            self.assertGreater(metrics['gui_acquired_fps'], 0)
            self.widget.set_render_metrics_enabled(False)
            frozen = self.widget.render_metrics()
            self.widget._tick()
            self.assertEqual(self.widget.render_metrics(), frozen)
            self.widget.set_render_metrics_enabled(True)
            self.assertEqual(self.widget.render_metrics()['gui_acquired_frames'], 0)
            with self.assertRaises(TypeError):
                self.widget.set_render_metrics_enabled(1)
        finally:
            self.widget.current = None

    def test_metrics_ignore_pending_and_reset_on_current_change(self):
        def player():
            result = MagicMock()
            result.loaded = True
            result.retiring = False
            result.dynamic = False
            result.frame_pending = False
            result.exited.return_value = False
            result.frame.return_value = None
            result.events.return_value = [{'kind': 'frame'}, {'kind': 'frame'}]
            return result

        current, pending = player(), player()
        self.widget.current, self.widget.pending = current, pending
        try:
            self.widget.set_render_metrics_enabled(True)
            self.widget._tick()
            first = self.widget.sample_render_metrics()
            self.assertEqual(first['frame_notifications'], 2)
            self.assertEqual(first['coalesced_notifications'], 1)
            self.assertEqual(first['window_gui_acquired_frames'], 0)
            pending.send.assert_not_called()
            self.widget.current, self.widget.pending = pending, None
            changed = self.widget.render_metrics()
            self.assertGreater(changed['player_epoch'], first['player_epoch'])
            self.assertEqual(changed['frame_notifications'], 0)

        finally:
            self.widget.current = self.widget.pending = None


    def test_real_render_stats_protocol_with_auto_and_no_overlay(self):
        # FFV1 is decoded in software; do not infer decoding from the renderer.
        with patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '0'}):
            self.ready()
        self.wait(lambda: self.widget.sample_render_metrics()['hwdec_current'] is not None)
        sample = self.widget.sample_render_metrics()
        self.assertAlmostEqual(sample['source_fps'], 15.0, delta=0.1)
        self.assertEqual(sample['hwdec_current'], 'no')


    def test_real_start_offset_seeks_into_local_video(self):
        video = str(Path(self.tmp.name) / 'seek.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'color=red:size=160x90:rate=10:duration=3', '-f', 'lavfi', '-i',
                        'color=blue:size=160x90:rate=10:duration=3', '-filter_complex',
                        '[0:v][1:v]concat=n=2:v=1:a=0', '-c:v', 'ffv1', '-y', video],
                       check=True, timeout=30)
        self.widget.load_file(video, start_offset=4)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        assert self.widget.current is not None and self.widget.current.image is not None
        image = self.widget.current.image
        color = image.pixelColor(160, 90)
        self.assertGreater(color.blue(), 200)
        self.assertLess(color.red(), 40)

    def test_start_offset_reaches_worker_and_invalid_values_are_rejected(self):
        for offset in (-1, float('nan'), float('inf'), True, '1'):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.widget.load_file(self.video, start_offset=offset)
        self.widget.load_file(self.video, start_offset=4.5)
        with patch('video.Player') as player:
            player.return_value.process.poll.return_value = None
            player.return_value.events.return_value = iter(())
            player.return_value.loaded = False
            self.widget._tick()
            player.assert_called_once_with(self.video, 'null', (320, 180), start_offset=4.5, loop=False, volume=100)
            self.widget.pending = None
            self.widget.cancel_pending()

    def test_loop_reaches_player_and_startup_packet(self):
        self.widget.load_file(self.video, loop=True)
        with patch('video.Player') as player:
            player.return_value.process.poll.return_value = None
            player.return_value.events.return_value = iter(())
            player.return_value.loaded = False
            self.widget._tick()
            player.assert_called_once_with(self.video, 'null', (320, 180), start_offset=0, loop=True, volume=100)
            self.widget.pending = None
            self.widget.cancel_pending()
        for value in (True, False):
            packets = []
            def launch(args, *, packets=packets, **kwargs):
                with socket.socket(fileno=os.dup(int(args[2]))) as child:
                    packets.append(json.loads(child.recv(32768)))
                return MagicMock()
            with patch('video.subprocess.Popen', side_effect=launch):
                player = Player(self.video, 'null', (320, 180), loop=value)
                player.resources.close()
            self.assertIs(packets[0]['loop'], value)
        with self.assertRaises(TypeError):
            self.widget.load_file(self.video, loop='yes')  # type: ignore[arg-type]

    def test_youtube_max_height_queue_validation_and_packet(self):
        for value in (True, False, -1, 361, 720.0, '720', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.widget.load_file(self.video, youtube_max_height=value)
            with self.subTest(player_value=value), self.assertRaises(ValueError):
                Player(self.video, 'null', youtube_max_height=value)

        for value in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
            with self.subTest(value=value):
                self.widget.load_file(self.video, youtube_max_height=value)
                with patch('video.Player') as player:
                    player.return_value.process.poll.return_value = None
                    player.return_value.events.return_value = iter(())
                    player.return_value.loaded = False
                    self.widget._tick()
                    options = {'start_offset': 0, 'loop': False, 'volume': 100}
                    if value:
                        options['youtube_max_height'] = value
                    player.assert_called_once_with(self.video, 'null', (320, 180), **options)
                    self.widget.pending = None
                    self.widget.cancel_pending()
                packets = []
                def launch(args, *, packets=packets, **kwargs):
                    with socket.socket(fileno=os.dup(int(args[2]))) as child:
                        packets.append(json.loads(child.recv(32768)))
                    return MagicMock()
                with patch('video.subprocess.Popen', side_effect=launch):
                    player = Player(self.video, 'null', (320, 180), youtube_max_height=value)
                    player.resources.close()
                self.assertEqual(packets[0].get('youtube_max_height', 0), value)

        self.widget.load_file(self.video, youtube_max_height=720)
        self.widget.load_file(self.video)
        assert self.widget.waiting is not None
        self.assertEqual(self.widget.waiting[-1], 0)

    def test_real_loop_keeps_same_worker_playing_past_end(self):
        video = str(Path(self.tmp.name) / 'short.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=160x90:rate=10:duration=1', '-c:v', 'ffv1',
                        '-y', video], check=True, timeout=30)
        self.widget.load_file(video, loop=True)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        current = self.widget.current
        assert current is not None
        self.frames.clear()
        end = time.monotonic() + 2.5
        self.wait(lambda: time.monotonic() >= end, timeout=4)
        self.assertIs(self.widget.current, current)
        self.assertEqual(self.widget.status[0], 'loaded')
        self.assertFalse(current.exited())
        self.assertGreater(len(self.frames), 15)
        self.assertGreater(len(set(self.frames)), 2)
        self.widget.load_file(video)
        self.wait(lambda: self.widget.current is not current and self.widget.status[0] == 'loaded')
        self.wait(lambda: self.widget.status[0] == 'error', timeout=4)

    def test_frame_size_validation(self):
        for size in ((0, 180), (True, 180), (1.5, 180), (3841, 1), (1, 3841),
                     (3840, 2161), (2161, 3840), (1,), 'bad'):
            with self.subTest(size=size), self.assertRaises(ValueError):
                VideoWidget(frame_size=size)

    def test_per_load_frame_size_validation_and_queue_snapshot(self):
        self.widget.load_file(self.video, frame_size=(640, 360))
        waiting = self.widget.waiting
        generation = self.widget.generation
        for size in ((0, 1), (True, 1), (3841, 1), (3840, 2161), (1,), 'bad'):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.widget.load_file(self.video, frame_size=size)
            self.assertEqual(self.widget.waiting, waiting)
            self.assertEqual(self.widget.generation, generation)

        size = [800, 450]
        self.widget.load_file(self.video, frame_size=size)
        size[:] = [1, 1]
        self.widget.frame_size = (480, 270)
        blocker = MagicMock()
        blocker.reap.return_value = False
        self.widget.retired = [blocker, blocker, blocker]
        try:
            with patch('video.Player') as player:
                self.widget._tick()
                player.assert_not_called()
                self.widget.retired = []
                player.return_value.process.poll.return_value = None
                player.return_value.events.return_value = iter(())
                player.return_value.loaded = False
                self.widget._tick()
                player.assert_called_once_with(self.video, 'null', (800, 450),
                                               start_offset=0, loop=False, volume=100)
                self.widget.pending = None
                self.widget.cancel_pending()
        finally:
            self.widget.retired = []

        self.widget.load_file(self.video, frame_size=None)
        self.widget.frame_size = (320, 180)
        with patch('video.Player') as player:
            player.return_value.process.poll.return_value = None
            player.return_value.events.return_value = iter(())
            player.return_value.loaded = False
            self.widget._tick()
            player.assert_called_once_with(self.video, 'null', (480, 270),
                                           start_offset=0, loop=False, volume=100)
            self.widget.pending = None
            self.widget.cancel_pending()

    def test_volume_api_and_real_worker_handoff(self):
        self.assertEqual(self.widget.volume, 100)
        for value in (True, 1.5, '20', None):
            with self.subTest(value=value), self.assertRaises(TypeError):
                self.widget.set_volume(value)
        for value in (-1, 101):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.widget.set_volume(value)
        self.widget.set_volume(27)
        old = self.ready()
        assert old.volume is not None
        self.assertEqual(float(old.volume), 27)
        self.widget.set_volume(0)
        self.wait(lambda: old.volume is not None and float(old.volume) == 0)
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.pending is not None)
        pending = self.widget.pending
        assert pending is not None
        self.widget.set_volume(63)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        self.assertIs(self.widget.current, pending)
        self.wait(lambda: pending.volume is not None and float(pending.volume) == 63)
        self.widget.set_volume(100)
        self.wait(lambda: pending.volume is not None and float(pending.volume) == 100)

    def test_volume_retry_on_full_socket_coalesces_latest(self):
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        parent.setblocking(False)
        child.setblocking(False)
        parent.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        player = Player.__new__(Player)
        player.socket = parent
        player.volume_sent = 100
        player.volume_inflight = False
        while True:
            try:
                parent.send(b'full')
            except BlockingIOError:
                break
        self.widget.set_volume(5)
        self.widget._flush_volume(player)
        self.assertEqual(player.volume_sent, 100)
        self.widget.set_volume(42)
        while True:
            try:
                child.recv(4096)
            except BlockingIOError:
                break
        self.widget._flush_volume(player)
        self.assertEqual(json.loads(child.recv(4096)), {'kind': 'volume', 'value': 42})
        self.assertTrue(player.volume_inflight)
        self.widget.set_volume(99)
        self.widget._flush_volume(player)
        with self.assertRaises(BlockingIOError):
            child.recv(4096)
        player.volume_inflight = False
        self.widget._flush_volume(player)
        self.assertEqual(json.loads(child.recv(4096)), {'kind': 'volume', 'value': 99})

    def test_handoff_waits_for_backpressured_volume_before_unmute(self):
        pending = MagicMock()
        pending.loaded = True
        pending.has_frame = True
        pending.retiring = False
        pending.volume_sent = 100
        pending.volume_inflight = False
        pending.process.poll.return_value = None
        pending.events.side_effect = lambda: iter(())
        pending.send.side_effect = [BlockingIOError(), None, None]
        self.widget.pending = pending
        self.widget.phase = 'ready_unmute'
        self.widget.deadline = time.monotonic() + 5
        self.widget.set_volume(23)
        try:
            self.widget._tick()
            self.assertEqual(self.widget.phase, 'ready_unmute')
            pending.send.assert_called_once_with('volume', value=23)
            self.widget.set_volume(37)
            self.widget._tick()
            self.assertEqual(pending.send.call_args_list[1].kwargs, {'value': 37})
            self.assertEqual(pending.send.call_args_list[2].kwargs,
                                         {'value': False, 'request': self.widget.handoff_mute_request})
            self.assertEqual(self.widget.phase, 'unmuting')
        finally:
            self.widget.pending = None
            self.widget.phase = None

    def test_cancel_defers_restoration_until_latest_volume_is_queued(self):
        stats_patch = patch.object(self.widget, '_request_render_stats')
        stats_patch.start()
        self.addCleanup(stats_patch.stop)
        old = MagicMock()
        old.retiring = False
        old.volume_sent = 100
        old.volume_inflight = False
        old.process.poll.return_value = None
        old.events.side_effect = lambda: iter(())
        old.send.side_effect = [BlockingIOError(), None, None]
        self.widget.current = old
        self.widget.phase = 'muting'
        self.widget.deadline = time.monotonic() + 5
        self.widget.set_volume(11)
        try:
            self.widget.cancel_pending()
            self.assertIs(self.widget.restore_player, old)
            self.widget._tick()
            old.send.assert_called_once_with('volume', value=11)
            self.widget.set_volume(12)
            self.widget._tick()
            self.assertEqual(old.send.call_args_list[1].kwargs, {'value': 12})
            self.assertEqual(old.send.call_args_list[2].kwargs,
                                         {'value': False, 'request': self.widget.mute_request_id})
            self.assertIsNone(self.widget.restore_player)
        finally:
            self.widget.current = None
            self.widget.restore_player = None

    def test_stale_mute_ack_does_not_complete_successive_handoff(self):
        for outcome in ('cancel', 'failure'):
            with self.subTest(outcome=outcome):
                old, first, second = MagicMock(), MagicMock(), MagicMock()
                for player in (old, first, second):
                    player.retiring = False
                    player.loaded = player.has_frame = True
                    player.volume_sent = 100
                    player.volume_inflight = False
                    player.process.poll.return_value = None
                    player.events.side_effect = lambda: iter(())
                self.widget.current, self.widget.pending = old, first
                self.widget.phase = 'loading'
                self.widget.deadline = time.monotonic() + 5
                try:
                    self.widget._tick()
                    first_request = old.send.call_args.kwargs['request']
                    self.assertEqual(self.widget.phase, 'muting')
                    if outcome == 'cancel':
                        self.widget.cancel_pending()
                    else:
                        self.widget.preserve_current_on_failure = True
                        self.widget._fail('error', 'incoming failed')
                    restore_request = old.send.call_args.kwargs['request']
                    self.assertNotEqual(first_request, restore_request)
                    self.widget.pending = second
                    self.widget.phase = 'loading'
                    self.widget._tick()
                    second_request = old.send.call_args.kwargs['request']
                    self.assertNotEqual(first_request, second_request)
                    self.assertNotEqual(restore_request, second_request)
                    old.events.side_effect = lambda first_request=first_request, restore_request=restore_request: iter([
                                                           {'kind': 'mute_ack', 'mute': 'yes',
                                                            'request': first_request},
                                                           {'kind': 'mute_ack', 'mute': 'no',
                                                            'request': restore_request}])
                    self.widget._tick()
                    self.assertEqual(self.widget.phase, 'muting')
                    second.send.assert_not_called()
                    old.events.side_effect = lambda second_request=second_request: iter([
                        {'kind': 'mute_ack', 'mute': 'yes', 'request': second_request}])
                    self.widget._tick()
                    self.assertEqual(self.widget.phase, 'unmuting')
                    second.send.assert_called_once()
                finally:
                    self.widget.current = self.widget.pending = None
                    self.widget.phase = None
                    self.widget.retired = []

    def test_real_worker_survives_rapid_volume_updates(self):
        player = self.ready()
        for value in range(5000):
            self.widget.set_volume(value % 101)
        target = 4999 % 101
        self.wait(lambda: player.volume is not None and float(player.volume) == target)
        self.assertIs(self.widget.current, player)
        self.assertFalse(player.exited())
        self.assertEqual(self.widget.status[0], 'loaded')

    def test_volume_change_during_unmute_and_cancel_restores_old(self):
        old = self.ready()
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.phase == 'unmuting')
        self.widget.set_volume(14)
        self.widget.cancel_pending()
        self.wait(lambda: self.widget.restore_after is None and old.mute == 'no')
        self.wait(lambda: old.volume is not None and float(old.volume) == 14)
        self.assertIs(self.widget.current, old)
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        current = self.widget.current
        assert current is not None and current.volume is not None
        self.assertEqual(float(current.volume), 14)

    def test_delayed_incoming_keeps_old_moving_and_switches(self):
        old = self.ready()
        self.assertEqual(old.mute, 'no')
        self.assertIsNotNone(old.audio_codec)
        fifo = str(Path(self.tmp.name) / 'stream')
        os.mkfifo(fifo)
        try:
            self.frames.clear()
            self.widget.load_file(fifo, timeout=5)
            self.wait(lambda: self.widget.pending is not None)
            self.wait(lambda: len(set(self.frames)) >= 5, 3)
            self.assertIs(self.widget.current, old)
            self.widget.load_file(self.video)
            self.wait(lambda: self.widget.status[0] == 'loaded')
            self.assertIsNot(self.widget.current, old)
            self.assertEqual(old.mute, 'yes')
            assert self.widget.current is not None
            self.assertEqual(self.widget.current.mute, 'no')
            self.wait(lambda: old.process.returncode is not None)
        finally:
            os.unlink(fifo)

    def test_cancel_during_unmute_kills_incoming_before_restoring_old(self):
        old = self.ready()
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.phase == 'unmuting')
        pending = self.widget.pending
        assert pending is not None
        self.assertEqual(old.mute, 'yes')
        self.assertTrue(self.widget.cancel_pending())
        self.assertIsNotNone(self.widget.restore_after)
        self.wait(lambda: self.widget.restore_after is None)
        self.assertIsNotNone(pending.process.returncode)
        self.wait(lambda: old.mute == 'no')
        self.assertIs(self.widget.current, old)

    def test_stop_during_unmute_never_restores_old_and_reaps_both(self):
        old = self.ready()
        self.widget.load_file(self.video)
        self.wait(lambda: self.widget.phase == 'unmuting')
        pending = self.widget.pending
        assert pending is not None
        self.widget.stop()
        self.assertIsNone(self.widget.current)
        self.assertIsNone(self.widget.pending)
        self.assertIsNone(self.widget.restore_after)
        self.wait(lambda: old.process.returncode is not None and pending.process.returncode is not None)
        self.wait(lambda: not self.widget.retired)
        self.assertIsNone(self.widget.current)

    def test_rapid_supersession_respects_process_cap(self):
        old = self.ready()
        fifo = str(Path(self.tmp.name) / 'churn')
        os.mkfifo(fifo)
        workers = []
        try:
            for _ in range(5):
                self.widget.load_file(fifo)
                self.wait(lambda: self.widget.pending is not None)
                pending = self.widget.pending
                assert pending is not None
                workers.append(pending)
                self.assertLessEqual(len(self.widget.retired) + 2, self.widget.max_processes)
            self.widget.load_file(self.video)
            self.wait(lambda: self.widget.status[0] == 'loaded')
            self.assertIsNot(self.widget.current, old)
            self.wait(lambda: all(p.process.returncode is not None for p in workers))
        finally:
            os.unlink(fifo)

    def test_youtube_url_is_sent_only_in_startup_packet(self):
        url = 'https://www.youtube.com/watch?v=example&token=private'
        captured = {}

        def start(args, **kwargs):
            captured['args'] = args
            with socket.fromfd(kwargs['pass_fds'][0], socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
                captured['packet'] = json.loads(peer.recv(32768))
            return object()

        with patch('video.subprocess.Popen', side_effect=start):
            player = Player(url, 'null')
            player.resources.close()
        self.assertNotIn(url, captured['args'])
        self.assertEqual(captured['packet']['source'], url)
        self.assertEqual(captured['packet']['audio'], 'null')
        self.assertEqual(captured['packet']['frame_size'], [1280, 720])

    def test_mock_extractor_and_private_worker_arguments(self):
        fake_bin = Path(self.tmp.name) / 'fake-bin'
        fake_bin.mkdir(exist_ok=True)
        log = Path(self.tmp.name) / 'extractor-args.json'
        script = fake_bin / 'yt-dlp'
        script.write_text(
            f'#!{sys.executable}\n'
            'import json, os, sys\n'
            'if "--version" in sys.argv:\n'
            '    print("2025.01.01")\n'
            'else:\n'
            '    open(os.environ["FAKE_YTDL_LOG"], "w").write(json.dumps(sys.argv[1:]))\n'
            '    print(json.dumps({"id":"local", "title":"local", "extractor":"generic", '
            '"url":os.environ["FAKE_YTDL_VIDEO"], "protocol":"http", "ext":"mkv"}))\n'
        )
        script.chmod(0o755)
        # Loopback prevents fallback to a real external service if the hook fails.
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=self.tmp.name)
        with http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            url = f'http://127.0.0.1:{server.server_port}/watch?v=local&token=secret-value'
            video_url = f'http://127.0.0.1:{server.server_port}/moving.mkv'
            try:
                with patch.dict(os.environ, {'PATH': str(fake_bin) + os.pathsep + os.environ['PATH'],
                                             'FAKE_YTDL_LOG': str(log), 'FAKE_YTDL_VIDEO': video_url}):
                    self.widget.load_file(url, timeout=8, youtube_max_height=360)
                    self.wait(lambda: self.widget.pending is not None)
                    pending = self.widget.pending
                    assert pending is not None
                    args = Path(f'/proc/{pending.process.pid}/cmdline').read_bytes()
                    self.assertNotIn(b'secret-value', args)
                    self.assertNotIn(url.encode(), args)
                    self.wait(lambda: self.widget.status[0] in ('loaded', 'error'), 8)
                    self.assertTrue(log.exists(), self.widget.status)
                    self.assertEqual(self.widget.status[0], 'loaded', self.widget.status)
                    extractor_args = json.loads(log.read_text())
                    self.assertIn(url, extractor_args)
                    self.assertIn('--format-sort', extractor_args)
                    self.assertEqual(extractor_args[extractor_args.index('--format-sort') + 1], 'height~360')
                    self.assertIn('--format-sort-force', extractor_args)
                    self.assertIn('--format', extractor_args)
                    self.assertEqual(extractor_args[extractor_args.index('--format') + 1],
                                     'bestvideo*+bestaudio/best/bestvideo*')
            finally:
                server.shutdown()
                server_thread.join()

    def test_real_http_error_log_is_a_private_hint(self):
        class Forbidden(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_error(403)

            def log_message(self, format, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Forbidden)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            import app.main as app_main
            from mpv_handoff import network_diagnostics

            source = f'http://127.0.0.1:{server.server_port}/?token=secret'
            original_connect = socket.create_connection

            def connect(address, *args, **kwargs):
                if address == ('1.1.1.1', 443):
                    return MagicMock()
                return original_connect(address, *args, **kwargs)

            with (patch.object(network_diagnostics.socket, 'create_connection', side_effect=connect),
                  patch('urllib.request.getproxies', return_value={}),
                  self.assertLogs('zaptux.audio', level='WARNING') as captured):
                self.widget.load_file(source)
                self.wait(lambda: self.widget.status[0] in ('error', 'timeout'), 8)
                app_main.start_network_diagnostics(1, source)
                self.wait(lambda: any('network diagnostic channel=1' in r.getMessage()
                                      for r in captured.records), 4)
            self.assertIn('internet=confirmed source_http=unavailable', '\n'.join(captured.output))
            self.assertIn('http_403', [getattr(r, 'playback_log_class', None) for r in captured.records])
            if self.widget.extractor_hint is not None:
                self.assertEqual(self.widget.extractor_hint, 'http_403')
                self.assertIn('http_403', [getattr(r, 'extractor_class', None) for r in captured.records])
            self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

    def test_real_ytdl_hook_classification_does_not_log_extractor_text(self):
        fake_bin = Path(self.tmp.name) / 'failing-extractor-bin'
        fake_bin.mkdir(exist_ok=True)
        script = fake_bin / 'yt-dlp'
        script.write_text(
            f'#!{sys.executable}\n'
            'import sys\n'
            'print("ERROR: [generic] Requested format is not available https://user:password@example.invalid/?token=secret", file=sys.stderr)\n'
            'sys.exit(1)\n'
        )
        script.chmod(0o755)
        with (patch.dict(os.environ, {'PATH': str(fake_bin) + os.pathsep + os.environ['PATH']}),
              self.assertLogs('zaptux.audio', level='WARNING') as captured):
            self.widget.load_file('ytdl://https://example.invalid/?token=secret')
            self.wait(lambda: self.widget.status[0] in ('error', 'timeout'), 8)
        records = [r for r in captured.records if getattr(r, 'extractor_class', None)]
        self.assertEqual([r.__dict__['extractor_class'] for r in records], ['format_unavailable'], captured.output)
        self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))
        self.assertNotIn('password', repr([r.__dict__ for r in captured.records]))
        self.assertEqual(self.widget.extractor_hint, 'format_unavailable')

    def test_extractor_hint_is_validated_scoped_and_retained_until_reset(self):
        self.assertIsNone(self.widget.extractor_hint)
        self.widget.load_file('first', preserve_current_on_failure=True)
        current, pending = MagicMock(), MagicMock()
        for player in (current, pending):
            player.process.poll.return_value = None
            player.retiring = True
        current.events.return_value = iter([
            {'kind': 'extractor_diagnostic', 'classification': 'http_429'},
        ])
        pending.events.return_value = iter([
            {'kind': 'extractor_diagnostic', 'classification': 'http_403'},
            {'kind': 'extractor_diagnostic', 'classification': ['http_429']},
            {'kind': 'extractor_diagnostic', 'classification': 'secret-source'},
            {'kind': 'error', 'detail': 'failed'},
        ])
        self.widget.waiting = None
        self.widget.current, self.widget.pending = current, pending
        observed = []
        self.widget.status_changed.connect(lambda state, detail: observed.append((state, self.widget.extractor_hint)))
        with self.assertLogs('zaptux.audio', level='WARNING'):
            self.widget._tick()
        self.assertEqual(self.widget.extractor_hint, 'http_403')
        self.assertIn(('error', 'http_403'), observed)
        current.events.return_value = iter([{'kind': 'extractor_diagnostic', 'classification': 'http_429'}])
        with self.assertLogs('zaptux.audio', level='WARNING'):
            self.widget._tick()
        self.assertEqual(self.widget.extractor_hint, 'http_403')
        self.widget.load_file('second')
        self.assertIsNone(self.widget.extractor_hint)
        self.widget.extractor_hint = 'http_403'
        self.assertTrue(self.widget.cancel_pending())
        self.assertIsNone(self.widget.extractor_hint)
        self.widget.extractor_hint = 'http_429'
        self.assertFalse(self.widget.cancel_pending())
        self.assertIsNone(self.widget.extractor_hint)
        self.widget.current = None
        self.widget.retired = []

    def test_extractor_hint_only_published_for_pending_worker_error(self):
        for outcome in ('timeout', 'cancel', 'startup_failure', 'handoff_failure',
                        'worker_exit', 'other_player_error', 'success'):
            with self.subTest(outcome=outcome):
                self.widget.load_file('source', preserve_current_on_failure=True)
                player = MagicMock()
                player.process.poll.return_value = None
                player.retiring = True
                player.image = None
                player.events.return_value = iter([
                    {'kind': 'extractor_diagnostic', 'classification': 'http_403'},
                ])
                self.widget.waiting = None
                self.widget.pending = player
                with self.assertLogs('zaptux.audio', level='WARNING'):
                    self.widget._tick()
                self.assertIsNone(self.widget.extractor_hint)
                if outcome == 'cancel':
                    self.widget.cancel_pending()
                elif outcome == 'success':
                    self.widget.phase = 'unmuting'
                    self.widget.handoff_mute_request = 4
                    player.events.return_value = iter([
                        {'kind': 'mute_ack', 'mute': 'no', 'request': 4},
                        {'kind': 'extractor_diagnostic', 'classification': 'http_429'},
                    ])
                    with self.assertLogs('zaptux.audio', level='WARNING'):
                        self.widget._tick()
                    self.assertEqual(self.widget.status[0], 'loaded')
                    self.widget.current = None
                elif outcome == 'other_player_error':
                    other = MagicMock()
                    other.retiring = True
                    other.events.return_value = iter([{'kind': 'error', 'detail': 'failed'}])
                    self.widget.pending = other
                    with self.assertLogs('zaptux.audio', level='WARNING'):
                        self.widget._tick()
                else:
                    with self.assertLogs('zaptux.audio', level='WARNING'):
                        self.widget._fail('timeout' if outcome == 'timeout' else 'error',
                                          category=outcome, player=player)
                self.assertIsNone(self.widget.extractor_hint)
                self.widget.pending = None
                self.widget.retired = []

    def test_untrusted_extractor_class_is_not_logged(self):
        player = MagicMock()
        player.process.pid = 123
        player.process.poll.return_value = None
        player.retiring = True
        player.events.return_value = iter([
            {'kind': 'extractor_diagnostic', 'classification': 'secret-source'},
            {'kind': 'extractor_diagnostic', 'classification': ['http_403']},
            {'kind': 'extractor_diagnostic', 'classification': 'http_403'},
        ])
        self.widget.current = player
        with self.assertLogs('zaptux.audio', level='WARNING') as captured:
            self.widget._tick()
        self.assertEqual([r.__dict__['extractor_class'] for r in captured.records], ['http_403'])
        self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))
        self.widget.current = None

    def test_startup_failure_diagnostic_never_logs_source_or_exception(self):
        secret = 'https://user:password@example.invalid/video?token=secret'
        self.widget.load_file(secret)
        with (patch('video.Player', side_effect=OSError('private error ' + secret)),
              self.assertLogs('zaptux.audio', level='WARNING') as captured):
            self.widget._tick()
        self.assertEqual(self.widget.status, ('error', 'private error ' + secret))
        record = captured.records[0]
        self.assertEqual(record.__dict__['category'], 'startup_failure')
        self.assertEqual(record.__dict__['phase'], 'loading')
        self.assertGreaterEqual(record.__dict__['duration_seconds'], 0)
        self.assertEqual((record.__dict__['capacity_used'], record.__dict__['capacity_max']), (0, 3))
        self.assertNotIn(secret, record.getMessage())
        self.assertNotIn('private error', record.getMessage())
        self.assertIsNone(record.exc_info)

    def test_worker_error_diagnostic_does_not_log_detail(self):
        secret = 'token=private-worker-error'
        self.widget.load_file('private-source')
        player = MagicMock()
        player.events.return_value = iter([{'kind': 'error', 'detail': secret}])
        player.retiring = True
        self.widget.waiting = None
        self.widget.pending = player
        try:
            with self.assertLogs('zaptux.audio', level='WARNING') as captured:
                self.widget._tick()
            self.assertEqual(self.widget.status, ('error', secret))
            record = captured.records[0]
            self.assertEqual((record.__dict__['category'], record.__dict__['phase']), ('worker_error', 'loading'))
            self.assertEqual((record.__dict__['capacity_used'], record.__dict__['capacity_max']), (1, 3))
            self.assertNotIn(secret, record.getMessage())
        finally:
            self.widget.retired = []

    def test_current_end_file_and_async_diagnostics_are_structured_and_private(self):
        for event, expected in (
            ({'error_kind': 'end_file', 'mpv_reason': 4, 'mpv_error': -13}, (4, -13, None, None)),
            ({'error_kind': 'async', 'mpv_event_id': 5, 'mpv_error': -4, 'request': 1}, (None, -4, 5, 1)),
            ({'error_kind': 'end_file', 'mpv_reason': 'private', 'mpv_error': True}, (None, None, None, None)),
        ):
            with self.subTest(event=event):
                player = MagicMock()
                player.process.pid = 123
                player.process.poll.return_value = None
                player.retiring = True
                player.events.return_value = iter([dict(event, kind='error', detail='private-source')])
                self.widget.current = player
                with self.assertLogs('zaptux.audio', level='INFO') as captured:
                    self.widget._tick()
                record = next(r for r in captured.records if getattr(r, 'category', None) == 'worker_error')
                self.assertEqual(record.__dict__['role'], 'current')
                self.assertEqual((record.__dict__['mpv_reason'], record.__dict__['mpv_error'],
                                  record.__dict__['mpv_event_id'], record.__dict__['request']), expected)
                self.assertTrue(any(getattr(r, 'reason', None) == 'worker_error' for r in captured.records))
                self.assertNotIn('private', repr([r.__dict__ for r in captured.records]))
                self.widget.retired = []

    def test_cancellation_stop_and_exit_context(self):
        self.widget.load_file('private-source')
        with self.assertLogs('zaptux.audio', level='INFO') as captured:
            self.widget.load_file('another-private-source')
            self.widget.cancel_pending()
            self.widget.stop()
        reasons = [getattr(r, 'reason', None) for r in captured.records]
        self.assertIn('superseded', reasons)
        self.assertIn('cancelled', reasons)
        self.assertIn('stop', reasons)
        self.assertNotIn('private', repr([r.__dict__ for r in captured.records]))

        player = MagicMock()
        player.process.pid = 123
        player.exited.return_value = True
        player.exit_code = -9
        player.retiring = False
        player.events.return_value = iter(())
        player.volume_sent = self.widget.volume
        player.volume_inflight = False
        self.widget.current = player
        with self.assertLogs('zaptux.audio', level='INFO') as captured:
            self.widget._tick()
        record = next(r for r in captured.records if getattr(r, 'category', None) == 'worker_exit')
        self.assertEqual((record.__dict__['role'], record.__dict__['returncode']), ('current', -9))
        self.widget.retired = []

    def test_retirement_deadline_and_reap_exit_diagnostics(self):
        player = Player.__new__(Player)
        player.process = MagicMock()
        player.process.pid = 123
        player.process.returncode = None
        def poll():
            player.process.returncode = -9
            return -9
        player.process.poll.side_effect = poll
        player.kill_at = 0
        player.resources = MagicMock()
        event = MagicMock(si_status=9, si_code=os.CLD_KILLED)
        with (patch('video.os.killpg') as kill,
              patch('video.os.waitid', side_effect=[None, None, event, event]),
              self.assertLogs('zaptux.audio', level='INFO') as captured):
            self.assertFalse(player.reap())
            self.assertTrue(player.reap())
        self.assertEqual(kill.call_count, 2)
        self.assertEqual(captured.records[0].__dict__['reason'], 'retirement_deadline')
        self.assertEqual(captured.records[1].__dict__['returncode'], -9)
        player.resources.close.assert_called_once()

    def test_capacity_timeout_diagnostic(self):
        retired = [MagicMock(), MagicMock(), MagicMock()]
        for player in retired:
            player.reap.return_value = False
        self.widget.retired = retired
        try:
            self.widget.load_file('secret-source', timeout=1)
            self.widget.deadline = 0
            with self.assertLogs('zaptux.audio', level='WARNING') as captured:
                self.widget._tick()
            self.assertEqual(self.widget.status, ('timeout', None))
            record = captured.records[0]
            self.assertEqual((record.__dict__['category'], record.__dict__['phase']), ('timeout', 'waiting_capacity'))
            self.assertEqual((record.__dict__['capacity_used'], record.__dict__['capacity_max']), (3, 3))
            self.assertNotIn('secret-source', record.getMessage())
        finally:
            self.widget.retired = []

    def test_oversized_start_packet_retires_current(self):
        old = self.ready()
        self.widget.load_file('x' * 40000)
        self.wait(lambda: self.widget.status[0] == 'error')
        self.assertIn('IPC size limit', str(self.widget.status[1]))
        self.assertIsNone(self.widget.current)
        self.wait(lambda: old.process.returncode is not None)

    def test_preserve_current_on_startup_error_and_timeout(self):
        old = self.ready()
        states = []
        self.widget.status_changed.connect(lambda state, detail: states.append((state, detail)))
        self.widget.load_file('x' * 40000, preserve_current_on_failure=True)
        self.wait(lambda: self.widget.status[0] == 'error')
        detail = self.widget.status[1]
        assert isinstance(detail, str)
        self.assertIn('IPC size limit', detail)
        self.assertIs(self.widget.current, old)
        self.assertIsNone(self.widget.pending)
        self.assertNotIn('idle', [state for state, _ in states])
        fifo = str(Path(self.tmp.name) / 'preserve-blocked')
        os.mkfifo(fifo)
        try:
            self.widget.load_file(fifo, timeout=.5, preserve_current_on_failure=True)
            self.wait(lambda: self.widget.pending is not None)
            pending = self.widget.pending
            assert pending is not None
            self.wait(lambda: self.widget.status[0] == 'timeout')
            self.assertEqual(self.widget.status, ('timeout', None))
            self.assertIs(self.widget.current, old)
            self.assertIsNone(self.widget.pending)
            self.wait(lambda: pending.process.returncode is not None)
            self.assertFalse(old.exited())
            self.assertEqual(old.mute, 'no')
        finally:
            os.unlink(fifo)

    def test_preserve_current_on_incoming_error(self):
        old = self.ready()
        self.widget.load_file(str(Path(self.tmp.name) / 'missing-preserve'),
                              preserve_current_on_failure=True)
        self.wait(lambda: self.widget.status[0] == 'error')
        self.assertIs(self.widget.current, old)
        self.assertIsNone(self.widget.pending)
        self.assertFalse(old.exited())
        self.assertEqual(old.mute, 'no')

    def test_preserve_timeout_during_muting_restores_audio(self):
        old = self.ready()
        self.widget.load_file(self.video, preserve_current_on_failure=True)
        self.wait(lambda: self.widget.phase == 'muting')
        pending = self.widget.pending
        assert pending is not None
        self.widget.deadline = 0
        self.widget._tick()
        self.assertEqual(self.widget.status, ('timeout', None))
        self.assertIs(self.widget.current, old)
        self.assertIsNone(self.widget.pending)
        self.wait(lambda: pending.process.returncode is not None)
        self.wait(lambda: old.mute == 'no')

    def test_preserve_failure_during_unmute_reaps_before_restoring_audio(self):
        old = self.ready()
        self.widget.load_file(self.video, preserve_current_on_failure=True)
        self.wait(lambda: self.widget.phase == 'unmuting')
        pending = self.widget.pending
        assert pending is not None
        self.assertEqual(old.mute, 'yes')
        self.widget._fail('error', 'incoming failed')
        self.assertEqual(self.widget.status, ('error', 'incoming failed'))
        self.assertIs(self.widget.current, old)
        self.assertIsNone(self.widget.pending)
        self.assertIsNotNone(self.widget.restore_after)
        self.assertEqual(old.mute, 'yes')
        self.wait(lambda: self.widget.restore_after is None)
        self.assertIsNotNone(pending.process.returncode)
        self.wait(lambda: old.mute == 'no')
        self.assertEqual(self.widget.status, ('error', 'incoming failed'))

    def test_preserve_is_per_load_and_not_sticky(self):
        old = self.ready()
        self.widget.load_file('x' * 40000, preserve_current_on_failure=True)
        self.wait(lambda: self.widget.status[0] == 'error')
        self.assertIs(self.widget.current, old)
        self.widget.load_file('x' * 40000)
        self.wait(lambda: self.widget.status[0] == 'error')
        self.assertIsNone(self.widget.current)
        self.wait(lambda: old.process.returncode is not None)

    def test_failure_timeout_retire_previous_and_cancel_keeps_previous(self):
        old = self.ready()
        self.widget.load_file(str(Path(self.tmp.name) / 'missing'))
        self.wait(lambda: self.widget.status[0] == 'error')
        self.assertIsNone(self.widget.current)
        self.wait(lambda: old.process.returncode is not None)
        old = self.ready()
        fifo = str(Path(self.tmp.name) / 'blocked')
        os.mkfifo(fifo)
        try:
            self.widget.load_file(fifo, timeout=.5)
            self.wait(lambda: self.widget.pending is not None)
            blocked = self.widget.pending
            assert blocked is not None
            self.wait(lambda: self.widget.status[0] == 'timeout')
            self.wait(lambda: blocked.process.returncode is not None)
            self.assertIsNone(self.widget.current)
            self.wait(lambda: old.process.returncode is not None)
            old = self.ready()
            self.widget.load_file(fifo)
            self.wait(lambda: self.widget.pending is not None)
            pending = self.widget.pending
            assert pending is not None
            self.assertTrue(self.widget.cancel_pending())
            self.wait(lambda: pending.process.returncode is not None)
            self.assertIs(self.widget.current, old)
        finally:
            os.unlink(fifo)


if __name__ == '__main__':
    unittest.main()
