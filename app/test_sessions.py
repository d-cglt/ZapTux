"""Integration coverage for in-memory virtual channel sessions."""

import json
from unittest.mock import patch

from app import app_test_support
from channels import Channel, Settings
from virtual_tv.discovery import Media
from virtual_tv.session import INACTIVITY_SECONDS, Session


class AppSessionTests(app_test_support.AppTestCase):
    def test_clean_restart_restores_folder_session(self):
        channel = Channel(1, 'Folder', 'directory', self.temp.name, shuffle=True)
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.Window.start_pending'):
            window = self.window()
            window.discovering = True
            window.on_discovery_result(window.discovery_generation,
                                       (Media(self.temp.name + '/a', 'a', 100),), None)
            original = window.timeline
            self.assertIsInstance(original, Session)
            assert isinstance(original, Session)
            window.close()
            self.wait_for(lambda: window.session_save_worker is None)
            restarted = self.window()
            self.assertIn(channel, restarted.sessions)
            restored = restarted.sessions[channel]
            self.assertIsInstance(restored, Session)
            assert isinstance(restored, Session)
            self.assertEqual(restored._order, original._order)
            self.assertEqual(restarted.video.loads[-1], self.temp.name + '/a')

    def test_empty_sessions_skip_save_without_snapshot(self):
        channel = Channel(1, 'Live', 'file', '/live')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        window.video.defer_shutdown = True
        window.close()
        self.assertIsNone(window.session_save_worker)
        self.assertFalse(window.session_path.exists())
        window.video.shutdown_finished.emit()
        self.assertTrue(window.shutdown_complete)

    def test_empty_sessions_clear_previous_snapshot(self):
        channel = Channel(1, 'Live', 'file', '/live')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        window.session_path.parent.mkdir(parents=True, exist_ok=True)
        window.session_path.write_text('{"version":1,"entries":{"stale":{}}}')
        window.close()
        self.assertIsNotNone(window.session_save_worker)
        self.wait_for(lambda: window.session_save_worker is None)
        data = json.loads(window.session_path.read_text())
        self.assertEqual(data['entries'], {})

    def test_preview_anchor_matches_occurrence_without_restart(self):
        live = Channel(1, 'Live', 'file', '/live')
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL', shuffle=True)
        self.store.save(Settings(False, 1, (live, channel)))
        window = self.window()
        first = Media('/same', 'first', 10, 1)
        chosen = Media('/same', 'second', 10, 3)
        with patch('main.time.monotonic', return_value=100), patch.object(window, 'start_pending'):
            window.select(2)
            window.discovering = True
            generation = window.discovery_generation
            window.on_discovery_preview(generation, chosen, 2, 98)
            self.assertEqual(window.video.load_options[-1]['start_offset'], 4)
            loads = len(window.video.loads)
            window.on_discovery_result(generation, (first, chosen), None)
            self.assertEqual(len(window.video.loads), loads)
            assert window.timeline is not None
            position = window.timeline.position(100)
            assert position is not None
            self.assertEqual(position.index, 1)
            self.assertEqual(position.offset, 4)
            window.on_discovery_preview(generation, first, 0, 100)
            self.assertEqual(len(window.video.loads), loads)

    def test_preview_boundary_before_full_result_loads_next_occurrence(self):
        live = Channel(1, 'Live', 'file', '/live')
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        self.store.save(Settings(False, 1, (live, channel)))
        window = self.window()
        first = Media('/a', 'a', 10, 1)
        second = Media('/b', 'b', 20, 2)
        with patch('main.time') as clock, patch.object(window, 'start_pending'):
            clock.monotonic.return_value = 100
            window.select(2)
            window.discovering = True
            window.on_discovery_preview(window.discovery_generation, first, 8, 100)
            self.assertEqual(window.video.loads[-1], '/a')
            clock.monotonic.return_value = 103
            window.on_discovery_result(window.discovery_generation, (first, second), None)
            self.assertEqual(window.video.loads[-1], '/b')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 1)
            self.assertEqual(window.video.loads.count('/a'), 1)

    def test_failed_preview_is_retried_on_full_result(self):
        live = Channel(1, 'Live', 'file', '/live')
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        self.store.save(Settings(False, 1, (live, channel)))
        window = self.window()
        chosen = Media('/a', 'a', 100, 1)
        with patch('main.time.monotonic', return_value=100), patch.object(window, 'start_pending'):
            window.select(2)
            window.discovering = True
            window.on_discovery_preview(window.discovery_generation, chosen, 2, 98)
            window.video.handoff.status = ('error', 'preview failed')
            count = len(window.video.loads)
            window.on_discovery_result(window.discovery_generation, (chosen,), None)
            self.assertEqual(len(window.video.loads), count + 1)
            self.assertEqual(window.video.load_options[-1]['start_offset'], 4)

    def test_revisit_progress_and_expiry(self):
        live = Channel(1, 'Live', 'file', '/live')
        channel = Channel(2, 'Folder', 'directory', '/dir')
        self.store.save(Settings(False, 1, (live, channel)))
        window = self.window()
        with patch('main.time.monotonic', return_value=100) as clock, patch.object(window, 'start_pending'):
            window.select(2)
            window.discovering = True
            window.on_discovery_result(window.discovery_generation, (Media('/a', 'a', 100),), None)
            session = window.timeline
            assert session is not None
            position = session.position(100)
            assert position is not None
            start = position.offset
            window.select(1)
            clock.return_value = 110
            window.select(2)
            self.assertIs(window.timeline, session)
            position = session.position(110)
            assert position is not None
            self.assertEqual(position.offset, (start + 10) % 100)
            generation = session.generation
            window.select(1)
            clock.return_value = 110 + INACTIVITY_SECONDS
            window.select(2)
            self.assertEqual(session.generation, generation + 1)

    def test_stale_preview_and_unmatched_anchor_do_not_control_session(self):
        live = Channel(1, 'Live', 'file', '/live')
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        self.store.save(Settings(False, 1, (live, channel)))
        window = self.window()
        with patch('main.time.monotonic', return_value=100), patch.object(window, 'start_pending'):
            window.select(2)
            window.discovering = True
            generation = window.discovery_generation
            preview = Media('/a', 'a', 10, 1)
            window.on_discovery_preview(generation - 1, preview, 0, 100)
            self.assertFalse(window.discovery_preview)
            window.on_discovery_preview(generation, preview, 0, 100)
            window.on_discovery_result(generation, (Media('/b', 'b', 10, 1),), None)
            self.assertEqual(window.video.loads[-1], '/b')
