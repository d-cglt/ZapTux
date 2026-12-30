"""Focused window integration tests for incremental YouTube sessions."""

import unittest
from typing import ClassVar
from unittest.mock import patch

from main import YouTubeSession
from PySide6.QtCore import QObject, QPoint, Qt, Signal

from app import app_test_support
from app.youtube_session_worker import ResolvedItems, YouTubeSessionCursor
from channels import Channel, Settings
from virtual_tv.discovery import Media, YouTubeStart
from virtual_tv.incremental_session import IncrementalSession
from virtual_tv.session import INACTIVITY_SECONDS


class ControlledWorker(QObject):
    session_started = Signal(int, object, object, object)
    batch = Signal(int, object, object)
    failed = Signal(int, str)
    finished = Signal()
    instances: ClassVar[list['ControlledWorker']] = []

    def __init__(self, generation, channel, cursor=None, anchor_time=None, parent=None):
        super().__init__(parent)
        self.generation, self.channel = generation, channel
        self.cursor, self.anchor_time = cursor, anchor_time
        self.cancelled = False
        self.instances.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


class IncrementalAppTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        connectivity_patch = patch('main.start_youtube_connectivity_check')
        connectivity_patch.start()
        self.addCleanup(connectivity_patch.stop)
        ControlledWorker.instances = []
        self.youtube = Channel(2, 'YouTube', 'playlist', 'https://youtube.com/playlist?list=PL')
        self.store.save(Settings(False, 1, (Channel(1, 'File', 'file', '/one'), self.youtube)))
        self.first = Media('https://video/2', 'second', 10, 2)
        self.second = Media('https://video/3', 'third', 20, 3)
        self.start = YouTubeStart(3, 2, self.first, 4)
        self.cursor = YouTubeSessionCursor(3, (2, 3, 1), 1,
                                           ResolvedItems(((2, self.first),)), 6)
        self.next_cursor = YouTubeSessionCursor(3, (2, 3, 1), 2,
                                                ResolvedItems(((2, self.first), (3, self.second))), 26)
        worker_patch = patch('main.YouTubeSessionWorker', ControlledWorker)
        worker_patch.start()
        self.addCleanup(worker_patch.stop)
        clock_patch = patch('main.time')
        self.clock = clock_patch.start()
        self.clock.monotonic.return_value = 100
        self.addCleanup(clock_patch.stop)
        discovery_patch = patch('main.DiscoveryWorker')
        self.full_discovery = discovery_patch.start()
        self.addCleanup(discovery_patch.stop)

    def tearDown(self):
        for window in self.windows:
            for worker in list(window.discovery_workers):
                worker.finished.emit()
        super().tearDown()

    def begin(self):
        window = self.window()
        window.select(2)
        worker = ControlledWorker.instances[-1]
        return window, worker

    def emit_start(self, worker):
        worker.session_started.emit(worker.generation, self.start, 100, self.cursor)

    def test_youtube_quality_applies_to_virtual_session_items(self):
        self.store.save(Settings(False, 1, (Channel(1, 'File', 'file', '/one'), self.youtube),
                                 youtube_max_height=2160))
        window, worker = self.begin()
        self.assertNotIn('youtube_max_height', window.video.load_options[-1])
        self.emit_start(worker)
        self.assertEqual(window.video.load_options[-1]['youtube_max_height'], 2160)
        self.assertNotIn('frame_size', window.video.load_options[-1])
        worker.batch.emit(worker.generation, (self.second,), self.next_cursor)
        self.clock.monotonic.return_value = 106
        window.advance_timeline()
        self.assertEqual(window.video.load_options[-1]['youtube_max_height'], 2160)
        self.assertNotIn('frame_size', window.video.load_options[-1])

    def test_random_start_loads_immediately_without_full_discovery(self):
        window, worker = self.begin()
        self.assertTrue(window.discovering)
        self.assertEqual(window.video.loads, ['/one'])
        self.assertIsNone(worker.cursor)
        self.assertIsNone(worker.anchor_time)
        self.emit_start(worker)
        self.assertIsInstance(window.timeline, IncrementalSession)
        self.assertFalse(window.discovering)
        self.assertEqual(window.video.loads, ['/one', self.first.source])
        self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'start_offset': 4.0,
                                                         'preserve_current_on_failure': True})
        assert isinstance(window.timeline, YouTubeSession)
        self.assertIs(window.timeline.cursor, self.cursor)
        self.full_discovery.assert_not_called()

    def test_cached_session_waiting_for_refill_keeps_attempt_until_handoff(self):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.finished.emit()
        session = window.timeline
        window.select(1)
        self.clock.monotonic.return_value = 110
        with patch.object(session, 'position', return_value=None):
            window.select(2)
        attempt = window.channel_load_attempt
        self.assertIsNotNone(attempt)
        assert attempt is not None
        self.assertEqual(attempt[0], 2)
        refill = ControlledWorker.instances[-1]
        self.clock.monotonic.return_value = 112
        refill.batch.emit(refill.generation, (self.second,), self.next_cursor)
        window.video.handoff.status = ('loaded', None)
        self.clock.monotonic.return_value = 115
        window.tick()
        self.assertIsNone(window.channel_load_attempt)
        self.assertTrue(any('channel=2 trigger=selection status=success elapsed_seconds=5.000' in event
                            for event in window.channel_load_log))

    def test_cached_session_waiting_refill_failure_finishes_attempt(self):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.finished.emit()
        session = window.timeline
        window.select(1)
        self.clock.monotonic.return_value = 110
        with patch.object(session, 'position', return_value=None):
            window.select(2)
            refill = ControlledWorker.instances[-1]
            refill.failed.emit(refill.generation, 'private failure')
            self.clock.monotonic.return_value = 114
            window.tick()
        self.assertIsNone(window.channel_load_attempt)
        self.assertTrue(any('channel=2 trigger=selection status=failed elapsed_seconds=4.000' in event
                            for event in window.channel_load_log))
        self.assertNotIn('private failure', '\n'.join(window.channel_load_log))

    def test_return_after_prepared_buffer_ends_replays_tail_and_refills(self):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.batch.emit(worker.generation, (self.second,), self.next_cursor)
        worker.finished.emit()
        session = window.timeline
        window.select(1)
        self.clock.monotonic.return_value = 200
        window.select(2)

        self.assertIs(window.timeline, session)
        self.assertEqual(window.video.loads[-1], self.second.source)
        self.assertEqual(window.video.load_options[-1]['start_offset'], 0.0)
        refill = ControlledWorker.instances[-1]
        self.assertIs(refill.cursor, self.next_cursor)
        self.assertEqual(refill.anchor_time, 194.0)
        assert window.timeline is not None
        position = window.timeline.position(219)
        assert position is not None
        self.assertEqual(position.media, self.second)

    def test_append_does_not_restart_and_boundary_loads_next_occurrence(self):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.batch.emit(worker.generation, (self.second,), self.next_cursor)
        self.assertEqual(window.video.loads, ['/one', self.first.source])
        assert isinstance(window.timeline, YouTubeSession)
        self.assertIs(window.timeline.cursor, self.next_cursor)
        self.clock.monotonic.return_value = 105.9
        window.advance_timeline()
        self.assertEqual(len(window.video.loads), 2)
        self.clock.monotonic.return_value = 106
        window.advance_timeline()
        self.assertEqual(window.video.loads[-1], self.second.source)
        self.assertEqual(window.video.load_options[-1]['start_offset'], 0)
        self.assertEqual(len(window.video.loads), 3)

    def test_same_channel_handoff_updates_hud_without_revealing_it(self):
        window, worker = self.begin()
        window.show()
        self.emit_start(worker)
        worker.batch.emit(worker.generation, (self.second,), self.next_cursor)
        window.video.handoff.status = ('loaded', None)
        window.tick()
        hud = window.hud
        hud.hide()

        self.clock.monotonic.return_value = 106
        window.tick()
        self.assertEqual(window.video.loads[-1], self.second.source)
        self.assertEqual(hud._display, (2, 'YouTube', 'loading'))
        self.assertTrue(hud.isHidden())
        hud._mouse_anchor = None
        hud.notify_mouse_move(QPoint(0, 0))
        hud.notify_mouse_move(QPoint(15, 0))
        self.assertFalse(hud.isHidden())
        hud.hide()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(hud._display, (2, 'YouTube', 'live'))
        self.assertTrue(hud.isHidden())

        hud._mouse_anchor = None
        hud.notify_mouse_move(QPoint(0, 0))
        hud.notify_mouse_move(QPoint(15, 0))
        self.assertFalse(hud.isHidden())
        hud.hide()
        self.key(window, Qt.Key.Key_Space)
        self.assertFalse(hud.isHidden())
        self.key(window, Qt.Key.Key_Space)
        hud.hide()
        window.select(1)
        self.assertFalse(hud.isHidden())
        self.assertEqual(hud._display, (1, 'File', 'loading'))

    def test_waiting_for_next_video_does_not_reveal_banner(self):
        window, worker = self.begin()
        window.show()
        self.emit_start(worker)
        window.video.handoff.status = ('loaded', None)
        window.tick()
        window.hud.hide()
        self.clock.monotonic.return_value = 106
        window.tick()
        self.assertIsNone(window.timeline_position)
        self.assertTrue(window.status.isHidden())
        self.assertIs(window.stack.currentWidget(), window.video)
        self.assertEqual(window.hud._display, (2, 'YouTube', 'loading'))
        self.assertTrue(window.hud.isHidden())
        worker.batch.emit(worker.generation, (self.second,), self.next_cursor)
        window.tick()
        self.assertEqual(window.video.loads[-1], self.second.source)
        self.assertTrue(window.hud.isHidden())

    @patch('main.start_youtube_connectivity_check')
    def test_failed_youtube_items_skip_and_stop_after_three_attempts(self, check):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.batch.emit(worker.generation, (self.second, self.first), self.next_cursor)
        for attempt in range(1, 4):
            window.video.handoff.status = ('error', 'unavailable')
            window.tick()
            self.assertEqual(window.virtual_failures, attempt)
            assert window.hud._display is not None
            if attempt < 3:
                self.assertEqual(window.hud._display[2], 'loading')
                check.assert_not_called()
            else:
                self.assertEqual(window.hud._display[2], 'offline')
                check.assert_called_once()

    def test_auth_hint_on_virtual_item_uses_virtual_failure_recovery(self):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.batch.emit(worker.generation, (self.second, self.first), self.next_cursor)
        window.video.extractor_hint = 'authentication_required'
        window.video.handoff.status = ('error', 'unavailable')
        window.tick()
        self.assertEqual(window.virtual_failures, 1)
        self.assertIsNone(window.direct_auth_retry_at)
        self.assertEqual(window.video.loads[-1], self.second.source)

    def test_resynchronised_cursor_keeps_session_and_player(self):
        window, worker = self.begin()
        self.emit_start(worker)
        window.video.handoff.status = ('loaded', None)
        window.tick()
        session, player = window.timeline, window.video.current
        worker.batch.emit(worker.generation, (), self.next_cursor)
        self.assertIs(window.timeline, session)
        self.assertIs(window.video.current, player)
        assert isinstance(window.timeline, YouTubeSession)
        self.assertIs(window.timeline.cursor, self.next_cursor)
        self.assertFalse(window.discovering)

    def test_stale_start_batch_and_failure_are_ignored_after_switch(self):
        window, old = self.begin()
        window.select(1)
        self.assertTrue(old.cancelled)
        window.select(2)
        current = ControlledWorker.instances[-1]
        old.session_started.emit(old.generation, self.start, 100, self.cursor)
        self.assertTrue(window.discovering)
        self.assertIsNone(window.timeline)
        self.emit_start(current)
        session = window.timeline
        assert isinstance(session, YouTubeSession)
        loads = list(window.video.loads)
        old.batch.emit(old.generation, (self.second,), self.next_cursor)
        old.failed.emit(old.generation, 'stale failure')
        self.assertIs(window.timeline, session)
        self.assertIs(session.cursor, self.cursor)
        self.assertFalse(session.refill_failed)
        self.assertFalse(window.unsupported)
        self.assertEqual(window.video.loads, loads)
        self.clock.monotonic.return_value = 106
        self.assertIsNone(session.position())

    def test_revisit_resumes_cursor_then_expiry_starts_fresh(self):
        window, worker = self.begin()
        self.emit_start(worker)
        worker.batch.emit(worker.generation, (self.second,), self.next_cursor)
        self.clock.monotonic.return_value = 102
        window.select(1)
        self.assertTrue(worker.cancelled)
        self.clock.monotonic.return_value = 107
        window.select(2)
        resumed = ControlledWorker.instances[-1]
        assert isinstance(window.timeline, YouTubeSession)
        self.assertIs(window.timeline.cursor, self.next_cursor)
        self.assertIs(resumed.cursor, self.next_cursor)
        self.assertEqual(resumed.anchor_time, 100)
        self.assertEqual(window.video.loads[-1], self.second.source)
        self.assertEqual(window.video.load_options[-1]['start_offset'], 1)
        previous_session = window.timeline
        window.select(1)
        self.clock.monotonic.return_value = 107 + INACTIVITY_SECONDS
        window.select(2)
        fresh = ControlledWorker.instances[-1]
        self.assertIsNot(fresh, resumed)
        self.assertIsNone(fresh.cursor)
        self.assertIsNone(fresh.anchor_time)
        self.assertIsNone(window.timeline)
        self.assertNotIn(previous_session, window.sessions.values())
        self.assertTrue(window.discovering)
        self.full_discovery.assert_not_called()


if __name__ == '__main__':
    unittest.main()
