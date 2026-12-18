"""App integration tests for navigation, playback, setup, and display."""

import time
from typing import Any, cast
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMessageBox

from app import app_test_support
from channels import Channel, ConfigError, Settings
from setup_ui.dialog import SetupDialog


class AppTests(app_test_support.AppTestCase):
    def test_window_title_and_logo(self):
        window = self.window()
        self.assertEqual(window.windowTitle(), 'ZapTux')
        self.assertFalse(window.windowIcon().pixmap(32, 32).isNull())

    def test_youtube_quality_applies_only_to_youtube_urls(self):
        channels = (Channel(1, 'YouTube', 'url', 'https://youtu.be/example'),
                    Channel(2, 'Other', 'url', 'https://youtube.com.example/video'),
                    Channel(3, 'File', 'file', '/video'))
        self.store.save(Settings(False, 1, channels, youtube_max_height=480))
        window = self.window()
        self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'youtube_max_height': 480, 'preserve_current_on_failure': True})
        window.select(2)
        self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'preserve_current_on_failure': True})
        window.select(3)
        self.assertEqual(window.video.load_options[-1], {})

    def test_high_resolution_youtube_uses_matching_render_frame(self):
        for height, frame in ((1080, (1920, 1080)), (1440, (2560, 1440)),
                              (2160, (3840, 2160))):
            with self.subTest(height=height):
                channel = Channel(1, 'YouTube', 'url', 'https://youtu.be/example')
                self.store.save(Settings(False, 1, (channel,), youtube_max_height=height))
                window = self.window()
                self.assertEqual(window.video.load_options[-1],
                                 {'timeout': 60, 'youtube_max_height': height, 'frame_size': frame, 'preserve_current_on_failure': True})

    def test_direct_youtube_live_routing_and_quality(self):
        cases = (('https://www.youtube.com/@station/live', 'live_race'),
                 ('https://m.youtube.com/channel/abc/live/?feature=share', 'live_race'),
                 ('https://youtube.com/live/video123', 'live_race'),
                 ('https://youtube.com/watch?v=video123', 'file'),
                 ('https://youtu.be/video123', 'file'),
                 ('https://youtube.com.example/@station/live', 'file'),
                 ('https://example.test/live', 'file'),
                 ('https://youtube.com/live/video123/extra', 'file'))
        for source, method in cases:
            with self.subTest(source=source):
                self.store.save(Settings(False, 1, (Channel(1, 'URL', 'url', source),), youtube_max_height=1080))
                window = self.window()
                self.assertEqual(window.video.load_methods[-1], method)
                if method == 'live_race':
                    self.assertEqual(window.video.load_options[-1],
                                     {'timeout': 60, 'youtube_max_height': 1080, 'frame_size': (1920, 1080)})
                else:
                    self.assertTrue(window.video.load_options[-1]['preserve_current_on_failure'])

    def test_live_url_falls_back_when_race_unavailable(self):
        channels = (Channel(1, 'Old', 'file', '/old'),
                    Channel(2, 'Live', 'url', 'https://youtube.com/@station/live'))
        for missing in (True, False):
            with self.subTest(missing=missing), patch.object(app_test_support.Video, 'load_live_race', None), \
                    patch('main.time.monotonic', return_value=10) as clock:
                if missing:
                    delattr(app_test_support.Video, 'load_live_race')
                self.store.save(Settings(False, 1, channels, youtube_max_height=1080))
                window = self.window()
                window.video.handoff.status = ('loaded', None)
                window.tick()
                old = window.video.current
                window.select(2)
                options = {'timeout': 60, 'youtube_max_height': 1080, 'frame_size': (1920, 1080),
                           'preserve_current_on_failure': True}
                self.assertEqual(window.video.load_methods[-1], 'file')
                self.assertEqual(window.video.load_options[-1], options)
                window.video.fail_load(hint='authentication_required')
                window.tick()
                self.assertIs(window.video.current, old)
                self.assertIsNone(window.offline_static)
                self.assertEqual(window.direct_auth_retry_at, 13)
                clock.return_value = 13
                window.tick()
                self.assertEqual(window.video.load_methods[-1], 'file')
                self.assertEqual(window.video.load_options[-1], options)
                self.assertEqual(window.video.loads.count(channels[1].source), 2)

    def test_live_race_waits_for_terminal_result_and_does_not_retry_auth(self):
        channels = (Channel(1, 'Old', 'file', '/old'),
                    Channel(2, 'Live', 'url', 'https://youtube.com/@station/live'))
        self.store.save(Settings(False, 1, channels))
        window = self.window()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        old = window.video.current
        window.select(2)
        with patch.object(window, 'observe_channel', wraps=window.observe_channel) as observe:
            for _ in range(5):
                window.tick()
                self.assertIsNone(window.offline_static)
                self.assertIs(window.video.current, old)
                observe.assert_not_called()
            window.video.fail_load(hint='authentication_required')
            window.tick()
            self.assertEqual(window.offline_static, 'waiting')
            self.assertIsNone(window.direct_auth_retry_at)
            self.assertEqual(window.video.loads.count(channels[1].source), 1)
            observe.assert_not_called()

    def test_live_race_terminal_failures_do_not_record_offline(self):
        channel = Channel(1, 'Live', 'url', 'https://youtube.com/@station/live',
                          offline_count=1, offline_last_date='2000-01-01')
        for state in ('error', 'timeout'):
            with self.subTest(state=state):
                self.store.save(Settings(False, 1, (channel,), auto_remove_after=2))
                window = self.window()
                with patch.object(window, 'observe_channel', wraps=window.observe_channel) as observe:
                    window.video.fail_load(state=state)
                    window.tick()
                    self.app.processEvents()
                    observe.assert_not_called()
                self.assertEqual(window.offline_static, 'waiting')
                self.assertEqual(window.settings.channels[0], channel)
                self.assertEqual(self.store.load().channels[0], channel)
                self.assertEqual(window.selected, 1)
                window.close()

    def test_offline_observation_after_race_success_and_for_other_sources(self):
        cases = (('https://youtube.com/@station/live', True),
                 ('https://example.test/live', False))
        for source, race_succeeds in cases:
            with self.subTest(source=source):
                channel = Channel(1, 'Channel', 'url', source)
                self.store.save(Settings(False, 1, (channel,), auto_remove_after=1))
                window = self.window()
                if race_succeeds:
                    window.video.handoff.status = ('loaded', None)
                    window.tick()
                with patch.object(window, 'observe_channel', wraps=window.observe_channel) as observe:
                    window.video.fail_load()
                    window.tick()
                    observe.assert_called_once_with(channel, False)
                self.assertFalse(window.settings.channels[0].active)
                self.assertEqual(window.settings.channels[0].offline_count, 1)
                window.close()

    def test_live_race_success_and_timeout(self):
        channel = Channel(1, 'Live', 'url', 'https://youtube.com/@station/live')
        for state in ('loaded', 'timeout'):
            with self.subTest(state=state):
                self.store.save(Settings(False, 1, (channel,)))
                window = self.window()
                window.video.handoff.status = (state, None)
                window.tick()
                self.assertIsNone(window.direct_auth_retry_at)
                if state == 'loaded':
                    self.assertIsNone(window.offline_static)
                    self.assertEqual(window.hud._display, (1, 'Live', 'live'))
                else:
                    self.assertEqual(window.offline_static, 'waiting')
                self.assertEqual(window.video.loads.count(channel.source), 1)

    def test_live_race_navigation_and_close_cancel_late_completion(self):
        channels = (Channel(1, 'Old', 'file', '/old'),
                    Channel(2, 'Live', 'url', 'https://youtube.com/@station/live'))
        for action in ('navigate', 'close'):
            with self.subTest(action=action):
                self.store.save(Settings(False, 1, channels))
                window = self.window()
                window.video.handoff.status = ('loaded', None)
                window.tick()
                old = window.video.current
                window.select(2)
                generation = window.video.handoff.generation
                if action == 'navigate':
                    window.select(1)
                else:
                    window.close()
                window.video.handoff.finish(generation)
                window.tick()
                self.assertEqual(window.video.loads.count(channels[1].source), 1)
                self.assertIsNone(window.direct_auth_retry_at)
                if action == 'navigate':
                    self.assertIs(window.video.current, old)
                    self.assertIsNone(window.offline_static)
                else:
                    self.assertTrue(window.video.stopped)
                    self.assertIsNone(window.video.current)

    def test_playback_logs_channel_and_failure_without_source_or_error_details(self):
        source = 'https://example.test/secret?token=private'
        self.store.save(Settings(False, 1, (Channel(1, 'Private', 'url', source),)))
        with self.assertLogs('zaptux.audio', level='INFO') as captured:
            window = self.window()
            window.video.handoff.status = ('error', 'private error https://example.test/secret?token=private')
            window.tick()
        output = '\n'.join(captured.output)
        self.assertIn('channel load channel=1 path=direct_url', output)
        self.assertIn('channel playback failure channel=1 state=error', output)
        self.assertIn('channel offline channel=1 reason=player_error', output)
        self.assertNotIn('private', output)
        self.assertNotIn('example.test', output)

    def test_direct_url_retries_preserve_old_until_handoff_or_offline(self):
        channels = (Channel(1, 'Old', 'file', '/old'),
                    Channel(2, 'URL', 'url', 'https://example.test/live'))
        for outcome in ('success', 'exhausted', 'non_auth', 'timeout', 'initial_error', 'initial_timeout'):
            with self.subTest(outcome=outcome), patch('main.time.monotonic', return_value=10) as clock:
                self.store.save(Settings(False, 1, channels))
                window = self.window()
                window.video.handoff.status = ('loaded', None)
                window.tick()
                old = window.video.current
                window.select(2)
                with patch.object(window.video, 'stop', wraps=window.video.stop) as stop:
                    attempts = 6 if outcome == 'exhausted' else 1 if outcome.startswith('initial_') else 2
                    for attempt in range(attempts):
                        self.assertTrue(window.video.load_options[-1].get('preserve_current_on_failure'))
                        self.assertIs(window.video.current, old)
                        self.assertNotIn(old, window.video.handoff.retired)
                        if attempt == attempts - 1 and outcome == 'success':
                            window.video.handoff.status = ('loaded', None)
                            window.tick()
                            self.assertIsNot(window.video.current, old)
                            self.assertIsNone(window.direct_auth_channel)
                            stop.assert_not_called()
                            break
                        state = 'timeout' if attempt == attempts - 1 and outcome in ('timeout', 'initial_timeout') else 'error'
                        hint = 'http_403' if attempt == attempts - 1 and outcome in ('non_auth', 'initial_error') else 'authentication_required'
                        window.video.fail_load(state, hint)
                        self.assertIs(window.video.current, old)
                        window.tick()
                        if attempt == attempts - 1:
                            self.assertEqual(window.offline_static, 'waiting')
                            self.assertIsNone(window.video.current)
                            self.assertIn(old, window.video.handoff.retired)
                            stop.assert_called_once()
                        else:
                            self.assertIsNone(window.offline_static)
                            self.assertIs(window.video.current, old)
                            stop.assert_not_called()
                            clock.return_value += 3
                            window.tick()
                            self.assertIs(window.video.current, old)
                            stop.assert_not_called()

    def test_retry_navigation_or_close_with_old_player(self):
        channels = (Channel(1, 'Old', 'file', '/old'),
                    Channel(2, 'URL', 'url', 'https://example.test/live'))
        for action in ('navigate', 'close'):
            for inflight in (False, True):
                with self.subTest(action=action, inflight=inflight), patch('main.time.monotonic', return_value=10) as clock:
                    self.store.save(Settings(False, 1, channels))
                    window = self.window()
                    window.video.handoff.status = ('loaded', None)
                    window.tick()
                    old = window.video.current
                    window.select(2)
                    window.video.fail_load(hint='authentication_required')
                    window.tick()
                    if inflight:
                        clock.return_value = 13
                        window.tick()
                    generation = window.video.handoff.generation
                    self.assertIs(window.video.current, old)
                    if action == 'navigate':
                        window.select(1)
                        self.assertIs(window.video.current, old)
                    else:
                        window.close()
                        self.assertIsNone(window.video.current)
                        self.assertTrue(window.video.stopped)
                    window.video.handoff.finish(generation)
                    clock.return_value = 30
                    window.tick()
                    self.assertIsNone(window.direct_auth_channel)
                    self.assertEqual(window.video.loads.count(channels[1].source), 2 if inflight else 1)
                    if action == 'navigate':
                        self.assertIs(window.video.current, old)

    def test_direct_url_auth_retries_are_delayed_bounded_and_private(self):
        source = 'https://example.test/secret?token=private'
        self.store.save(Settings(False, 1, (Channel(1, 'URL', 'url', source),)))
        with patch('main.time.monotonic', return_value=10) as clock, \
                self.assertLogs('zaptux.audio', level='INFO') as captured:
            window = self.window()
            with patch.object(window, 'observe_channel', wraps=window.observe_channel) as observe:
                for attempt in range(6):
                    window.video.extractor_hint = 'authentication_required'
                    window.video.handoff.status = ('error', 'private error')
                    window.tick()
                    if attempt == 5:
                        break
                    self.assertIsNone(window.offline_static)
                    observe.assert_not_called()
                    clock.return_value += 2.99
                    window.tick()
                    self.assertEqual(len(window.video.loads), attempt + 1)
                    clock.return_value += 0.01
                    window.tick()
                    self.assertEqual(len(window.video.loads), attempt + 2)
                    self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'preserve_current_on_failure': True})
                    window.tick()
                    self.assertEqual(len(window.video.loads), attempt + 2)
                self.assertEqual(window.offline_static, 'waiting')
                observe.assert_called_once()
                window.tick()
                self.assertEqual(len([s for s in window.video.loads if s == source]), 6)
        output = '\n'.join(captured.output)
        self.assertIn('auth retry scheduled channel=1 attempt=1', output)
        self.assertIn('auth retry channel=1 attempt=5', output)
        self.assertIn('auth retries exhausted channel=1 retries=5', output)
        self.assertNotIn('private', output)
        self.assertNotIn('example.test', output)

    def test_direct_url_auth_retry_success_and_reselection_reset(self):
        source = 'https://youtu.be/example'
        self.store.save(Settings(False, 1, (Channel(1, 'URL', 'url', source),), youtube_max_height=480))
        with patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            window.video.extractor_hint = 'authentication_required'
            window.video.handoff.status = ('error', None)
            window.tick()
            clock.return_value = 13
            window.tick()
            self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'youtube_max_height': 480, 'preserve_current_on_failure': True})
            window.video.handoff.status = ('loaded', None)
            window.tick()
            self.assertIsNone(window.direct_auth_channel)
            self.assertEqual(window.direct_auth_retries, 0)
            self.assertEqual(window.hud._display, (1, 'URL', 'live'))
            window.select(1)
            self.assertEqual(len(window.video.loads), 2)

    def test_direct_auth_retry_rejects_other_failures_and_files(self):
        cases = (('url', 'error', None), ('url', 'error', 'http_403'),
                 ('url', 'timeout', 'authentication_required'),
                 ('file', 'error', 'authentication_required'))
        for kind, state, hint in cases:
            with self.subTest(kind=kind, state=state, hint=hint):
                source = 'https://example.test/live' if kind == 'url' else '/video'
                self.store.save(Settings(False, 1, (Channel(1, 'Channel', kind, source),)))
                window = self.window()
                window.video.extractor_hint = hint
                window.video.handoff.status = (state, 'private detail')
                window.tick()
                self.assertIsNone(window.direct_auth_retry_at)
                self.assertEqual(window.offline_static, 'waiting')

    def test_direct_auth_retry_non_auth_after_retry_goes_offline(self):
        self.store.save(Settings(False, 1, (Channel(1, 'URL', 'url', 'https://example.test/live'),)))
        with patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            window.video.extractor_hint = 'authentication_required'
            window.video.handoff.status = ('error', None)
            window.tick()
            clock.return_value = 13
            window.tick()
            window.video.extractor_hint = 'http_403'
            window.video.handoff.status = ('error', None)
            window.tick()
            self.assertIsNone(window.direct_auth_channel)
            self.assertEqual(window.offline_static, 'waiting')

    def test_direct_auth_retry_navigation_and_close_cancel_waiting_and_loading(self):
        channels = (Channel(1, 'URL', 'url', 'https://example.test/live'),
                    Channel(2, 'File', 'file', '/video'))
        for action in ('navigate', 'close'):
            for inflight in (False, True):
                with self.subTest(action=action, inflight=inflight):
                    self.store.save(Settings(False, 1, channels))
                    with patch('main.time.monotonic', return_value=10) as clock:
                        window = self.window()
                        window.video.extractor_hint = 'authentication_required'
                        window.video.handoff.status = ('error', None)
                        window.tick()
                        if inflight:
                            clock.return_value = 13
                            window.tick()
                        generation = window.video.handoff.generation
                        if action == 'navigate':
                            window.navigate(1)
                        else:
                            window.close()
                        window.video.handoff.finish(generation)
                        clock.return_value = 30
                        window.tick()
                        self.assertEqual(window.video.loads.count(channels[0].source), 2 if inflight else 1)
                        self.assertIsNone(window.direct_auth_channel)
                        if action == 'navigate':
                            self.assertEqual(window.video.loads[-1], '/video')

    def test_direct_auth_retry_pauses_during_setup_and_revalidates(self):
        channel = Channel(1, 'URL', 'url', 'https://example.test/live')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            window.video.extractor_hint = 'authentication_required'
            window.video.handoff.status = ('error', None)
            window.tick()
            clock.return_value = 14
            with patch('main.SetupDialog') as dialog:
                def reject():
                    window.tick()
                    self.assertEqual(len(window.video.loads), 1)
                    return QDialog.DialogCode.Rejected
                dialog.return_value.exec.side_effect = reject
                window.open_setup()
            window.tick()
            self.assertEqual(len(window.video.loads), 2)
            window.video.extractor_hint = 'authentication_required'
            window.video.handoff.status = ('error', None)
            window.tick()
            window.settings = Settings(False, 1, (Channel(1, 'Changed', 'url', 'https://example.test/new'),))
            clock.return_value = 20
            window.tick()
            self.assertEqual(len(window.video.loads), 2)
            self.assertIsNone(window.direct_auth_channel)

    def test_direct_auth_retry_reselection_and_setup_change_reset_budget(self):
        channel = Channel(1, 'URL', 'url', 'https://example.test/old')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            window.video.extractor_hint = 'authentication_required'
            window.video.handoff.status = ('error', None)
            window.tick()
            clock.return_value = 13
            window.tick()
            self.assertEqual(window.direct_auth_retries, 1)
            window.select(1)
            self.assertEqual(window.direct_auth_retries, 0)
            window.video.extractor_hint = 'authentication_required'
            window.video.handoff.status = ('error', None)
            window.tick()
            with patch('main.SetupDialog') as dialog:
                dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
                dialog.return_value.result_settings.return_value = {
                    'fullscreen': False, 'last_channel': 1,
                    'channels': [{'number': 1, 'name': 'New', 'type': 'url',
                                  'source': 'https://example.test/new'}]}
                window.open_setup()
            self.assertIsNone(window.direct_auth_channel)
            self.assertEqual(window.video.loads[-1], 'https://example.test/new')
            clock.return_value = 30
            window.tick()
            self.assertEqual(window.video.loads.count(channel.source), 3)

    def test_selection_persistence_and_keys(self):
        self.store.save(Settings(False, 8, (Channel(8, 'URL', 'url', 'https://example.test/live'),
                                               Channel(2, 'File', 'file', '/tmp/video'))))
        window = self.window()
        self.assertEqual(window.video.loads[-1], 'https://example.test/live')
        self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'preserve_current_on_failure': True})
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_Up)
            self.assertEqual(window.video.loads, ['https://example.test/live'])
            self.assertEqual(self.store.load().last_channel, 8)
            clock.return_value = 11
            window.tick()
            self.assertEqual(window.video.loads[-1], '/tmp/video')
            self.assertEqual(window.video.load_options[-1], {})
            self.assertEqual(self.store.load().last_channel, 2)
            self.key(window, Qt.Key.Key_Down)
            clock.return_value = 12
            window.tick()
            self.assertEqual(window.selected, 8)
            self.assertEqual(window.video.load_options[-1], {'timeout': 60, 'preserve_current_on_failure': True})
        self.key(window, Qt.Key.Key_F11)
        self.assertTrue(window.isFullScreen())
        self.key(window, Qt.Key.Key_Escape)
        self.assertTrue(window.video.stopped)

    def test_separators_survive_navigation_and_setup_save(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                             Channel(11, 'Eleven', 'file', '/eleven')), (1,)))
        window = self.window()
        window.select(11)
        self.assertEqual(self.store.load().separators, (1,))
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            def result_settings():
                data = dialog.call_args.args[0]
                self.assertEqual(data['separators'], [1])
                return data
            dialog.return_value.result_settings.side_effect = result_settings
            window.open_setup()
        self.assertEqual(self.store.load().separators, (1,))
        self.assertEqual([c.number for c in self.store.load().channels], [1, 11])
        self.assertEqual(window.selected, 11)

    def test_blank_sources_are_skipped_for_startup_selection_and_navigation(self):
        channels = (Channel(1, '', 'file', '  '), Channel(2, '', 'file', '/two'),
                    Channel(3, 'Unfinished', 'url', ''), Channel(4, 'Four', 'file', '/four'))
        self.store.save(Settings(False, 1, channels))
        window = self.window()
        self.assertEqual(window.selected, 2)
        self.assertEqual(window.video.loads, ['/two'])
        window.select(3)
        self.assertEqual(window.selected, 2)
        window.navigate(1)
        self.assertEqual(window.navigation_target, 4)
        window.navigate(1)
        self.assertEqual(window.navigation_target, 2)
        window.settings = Settings(False, 1, (channels[0], channels[2]))
        window.select(1)
        self.assertIsNone(window.selected)
        window.navigate(1)
        self.assertIsNone(window.navigation_target)
        self.assertNotIn('', window.video.loads)
        self.assertNotIn('  ', window.video.loads)

    def test_setup_number_map_preserves_selected_identity_without_persisting_map(self):
        channels = (Channel(1, 'One', 'file', '/one'), Channel(2, 'Two', 'file', '/two'))
        self.store.save(Settings(False, 2, channels))
        window = self.window()
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = {
                'fullscreen': False, 'last_channel': 2,
                'channels': [{'number': 1, 'name': 'Two', 'type': 'file', 'source': '/two'},
                             {'number': 2, 'name': 'One', 'type': 'file', 'source': '/one'}],
                '_channel_number_map': {1: 2, 2: 1}}
            window.open_setup()
        self.assertEqual(window.selected, 1)
        self.assertEqual(self.store.load().last_channel, 1)
        self.assertEqual(window.video.loads[-1], '/two')
        self.assertNotIn('_channel_number_map', self.store.path.read_text())

    def test_real_setup_swap_preserves_playing_channel_on_restart(self):
        channels = (Channel(1, 'One', 'file', '/one'), Channel(2, 'Two', 'file', '/two'))
        self.store.save(Settings(False, 2, channels))
        window = self.window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(window.selected, 2)
        self.assertEqual(window.video.loads[-1], '/two')
        result = {}

        def swap_and_accept():
            dialog = self.app.activeModalWidget()
            result['dialog'] = dialog
            if isinstance(dialog, SetupDialog):
                try:
                    result['selected_row'] = dialog.table.currentRow()
                    result['swapped'] = dialog.spreadsheet_drop([1], 0, 'swap')
                finally:
                    dialog.accept()
            elif dialog is not None:
                dialog.close()

        QTimer.singleShot(0, swap_and_accept)
        window.open_setup()
        self.assertIsInstance(result.get('dialog'), SetupDialog)
        self.assertEqual(result.get('selected_row'), 1)
        self.assertTrue(result.get('swapped'))
        saved = self.store.load()
        self.assertEqual([(c.number, c.name, c.source) for c in saved.channels],
                         [(1, 'Two', '/two'), (2, 'One', '/one')])
        self.assertEqual(saved.last_channel, 1)
        self.assertNotIn('_channel_number_map', self.store.path.read_text())
        self.assertEqual(window.selected, 1)
        self.assertEqual(window.video.loads[-1], '/two')

        restarted = self.window()
        self.assertEqual(restarted.selected, 1)
        self.assertEqual(restarted.video.loads[-1], '/two')

    def test_real_setup_number_edit_tracks_playing_channel(self):
        channels = (Channel(1, 'One', 'file', '/one'), Channel(2, 'Two', 'file', '/two'))
        self.store.save(Settings(False, 2, channels))
        window = self.window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(window.selected, 2)
        self.assertEqual(window.video.loads, ['/two'])
        result = {}

        def edit_and_accept():
            dialog = self.app.activeModalWidget()
            result['dialog'] = dialog
            if isinstance(dialog, SetupDialog):
                try:
                    result['selected_row'] = dialog.table.currentRow()
                    item = dialog.table.item(1, 0)
                    assert item is not None
                    item.setText('4')
                finally:
                    dialog.accept()
            elif dialog is not None:
                dialog.close()

        QTimer.singleShot(0, edit_and_accept)
        window.open_setup()
        self.assertIsInstance(result.get('dialog'), SetupDialog)
        self.assertEqual(result.get('selected_row'), 1)
        saved = self.store.load()
        self.assertEqual([(c.number, c.name, c.source) for c in saved.channels],
                         [(1, 'One', '/one'), (4, 'Two', '/two')])
        self.assertEqual(saved.last_channel, 4)
        self.assertNotIn('_channel_number_map', self.store.path.read_text())
        self.assertEqual(window.selected, 4)
        self.assertEqual(window.video.loads[-1], '/two')

    def test_setup_number_map_deleted_selection_falls_back(self):
        self.store.save(Settings(False, 2, (Channel(1, 'One', 'file', '/one'),
                                             Channel(2, 'Two', 'file', '/two'))))
        window = self.window()
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = {
                'fullscreen': False, 'last_channel': 2,
                'channels': [{'number': 1, 'name': 'One', 'type': 'file', 'source': '/one'},
                             {'number': 2, 'name': 'Replacement', 'type': 'file', 'source': '/replacement'}],
                '_channel_number_map': {2: None}}
            window.open_setup()
        self.assertEqual(window.selected, 1)

    def test_setup_deleting_watched_channel_selects_next_playable_and_wraps(self):
        channels = (Channel(1, 'One', 'file', '/one'), Channel(2, 'Two', 'file', '/two'),
                    Channel(3, 'Inactive', 'file', '/three', active=False),
                    Channel(4, 'Blank', 'file', ''), Channel(6, 'Six', 'file', '/six'))
        for deleted, expected in ((2, 6), (6, 1)):
            with self.subTest(deleted=deleted):
                self.store.save(Settings(False, deleted, channels))
                window = self.window()
                window.show()
                result = {}

                def delete_and_accept(result=result):
                    dialog = self.app.activeModalWidget()
                    if isinstance(dialog, SetupDialog):
                        try:
                            result['row'] = dialog.table.currentRow()
                            with patch('setup_ui.dialog.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                                dialog.delete_channel()
                        finally:
                            dialog.accept()

                QTimer.singleShot(0, delete_and_accept)
                window.open_setup()
                self.assertEqual(result['row'], deleted - 1)
                self.assertEqual(window.selected, expected)
                self.assertEqual(self.store.load().last_channel, expected)
                self.assertEqual(window.video.loads[-1], '/six' if expected == 6 else '/one')
                window.close()

    def test_inactive_selection_and_navigation(self):
        self.store.save(Settings(False, 2, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Inactive', 'file', '/two', active=False),
                                               Channel(3, 'Locked', 'file', '/three', locked=True))))
        window = self.window()
        self.assertEqual(window.selected, 1)
        self.assertEqual(self.store.load().last_channel, 1)
        with patch('main.time.monotonic', return_value=10) as clock:
            window.navigate(1)
            self.assertEqual(window.navigation_target, 3)
            window.navigate(1)
            self.assertEqual(window.navigation_target, 1)
            window.navigate(-1)
            self.assertEqual(window.navigation_target, 3)
            clock.return_value = 11
            window.tick()
        self.assertEqual(window.selected, 3)
        window.select(2)
        self.assertEqual(window.selected, 1)
        self.assertNotIn('/two', window.video.loads)

    def test_all_inactive_startup_and_deactivation_stop_playback(self):
        inactive = Channel(1, 'One', 'file', '/one', active=False)
        self.store.save(Settings(False, 1, (inactive,)))
        with patch('main.SetupDialog') as dialog:
            window = self.window()
            self.app.processEvents()
            dialog.assert_not_called()
        self.assertIsNone(window.selected)
        self.assertEqual(window.video.loads, [])
        self.assertIn('No active channels', window.status.text())
        self.assertEqual(self.store.load().last_channel, 1)
        window.navigate(1)
        self.assertIsNone(window.navigation_target)
        active = Channel(1, 'One', 'file', '/one')
        window.settings = Settings(False, 1, (active,))
        window.select(1)
        self.app.processEvents()
        self.assertEqual(window.video.loads, ['/one'])
        old = window.video
        old.handoff.status = ('loaded', None)
        window.settings = Settings(False, 1, (inactive,))
        window.select(1)
        self.assertTrue(old.stopped)
        self.assertIsNone(window.selected)
        self.assertIn('No active channels', window.status.text())

    def test_navigation_debounce_wraparound_and_visible_handoff(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'),
                                               Channel(3, 'Three', 'file', '/three'))))
        window = self.window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_Down)
            self.assertEqual(window.hud._display, (3, 'Three', 'loading'))
            clock.return_value = 10.8
            self.key(window, Qt.Key.Key_Up)
            self.key(window, Qt.Key.Key_Up)
            self.assertEqual(window.hud._display, (2, 'Two', 'loading'))
            clock.return_value = 11.0
            window.tick()
            self.assertEqual(window.video.loads, ['/one'])
            self.assertTrue(window.status.isHidden())
            self.assertEqual(window.hud._display, (2, 'Two', 'loading'))
            clock.return_value = 11.8
            window.tick()
            self.assertEqual(window.video.loads, ['/one', '/two'])
            self.assertTrue(window.status.isHidden())
            self.assertEqual(window.hud._display, (2, 'Two', 'loading'))
            window.video.handoff.status = ('loaded', None)
            window.tick()
            self.assertEqual(window.hud._display, (2, 'Two', 'live'))

    def test_navigation_cancels_inflight_and_ignores_late_completion(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'))))
        window = self.window()
        generation = window.video.handoff.generation
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_Up)
            self.assertEqual(window.video.handoff.status, ('idle', None))
            self.assertIsNone(window.video.handoff.current)
            window.video.handoff.finish(generation)
            self.assertEqual(window.video.handoff.status, ('idle', None))
            clock.return_value = 10.9
            window.tick()
            self.assertEqual(window.video.loads, ['/one'])
            clock.return_value = 11
            window.tick()
            self.assertEqual(window.video.loads, ['/one', '/two'])
            self.assertFalse(window.status.isHidden())

    def test_return_to_live_channel_cancels_pending_without_reload(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'))))
        window = self.window()
        window.video.handoff.status = ('loaded', None)
        current = window.video.current
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_Up)
            clock.return_value = 11
            window.tick()
            generation = window.video.handoff.generation
            self.assertEqual(window.video.loads, ['/one', '/two'])
            self.key(window, Qt.Key.Key_Down)
            window.video.handoff.finish(generation)
            clock.return_value = 12
            window.tick()
            self.assertIs(window.video.current, current)
            self.assertEqual(window.video.loads, ['/one', '/two'])
            self.assertEqual(window.hud._display, (1, 'One', 'live'))

    def test_software_widget_loads_without_readiness_check(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        self.assertFalse(hasattr(window.video, 'isValid'))
        self.assertEqual(window.video.loads, ['/one'])

    def test_setup_receives_current_channel_without_changing_playback_or_settings(self):
        channels = (Channel(1, 'One', 'file', '/one'),
                    Channel(410, 'Two', 'file', '/two'))
        for state in ('loading', 'playing', 'handoff', 'offline', 'no_player'):
            with self.subTest(state=state):
                self.store.save(Settings(False, 410, channels))
                window = self.window()
                if state != 'loading':
                    window.video.handoff.status = ('loaded', None)
                    window.tick()
                if state == 'handoff':
                    window.select(1)
                elif state == 'offline':
                    window.show_offline(channels[1], reason='test')
                    window.tick()
                    window.video.handoff.status = ('loaded', None)
                    window.tick()
                elif state == 'no_player':
                    window.video.stop()
                current = window.video.current
                loads = list(window.video.loads)
                settings = self.store.load()
                with patch('main.SetupDialog') as dialog:
                    dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
                    window.open_setup()
                self.assertEqual(dialog.call_args.kwargs['current_channel_number'],
                                 1 if state == 'handoff' else 410)
                self.assertIs(window.video.current, current)
                self.assertEqual(window.video.loads, loads)
                self.assertEqual(self.store.load(), settings)
                window.close()

    def test_navigation_canceled_by_setup_and_exit(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'))))
        window = self.window()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_Up)
            with patch('main.SetupDialog') as dialog:
                dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
                window.open_setup()
            self.assertEqual(window.hud._display, (1, 'One', 'live'))
            clock.return_value = 12
            window.tick()
            self.assertEqual(window.video.loads, ['/one'])
            self.key(window, Qt.Key.Key_Up)
            window.close()
            clock.return_value = 14
            window.tick()
            self.assertEqual(window.video.loads, ['/one'])

    def test_failed_target_and_unsupported_show_offline_and_retire_video(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'),
                                               Channel(3, 'List', 'playlist', 'list.m3u'))))
        window = self.window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        for state in ('error', 'timeout'):
            window.select(1)
            window.video.handoff.status = ('loaded', None)
            window.tick()
            window.select(2)
            self.assertTrue(window.status.isHidden())
            window.video.handoff.status = (state, 'failed')
            window.tick()
            self.assertIsNone(window.video.current)
            self.assertFalse(window.status.isHidden())
            self.assertEqual(window.status.text(), '')
            self.assertEqual(window.hud._display, (2, 'Two', 'offline'))
        window.select(1)
        window.video.handoff.status = ('loaded', None)
        window.tick()
        window.select(3)
        window.tick()
        self.assertIsNone(window.video.current)
        self.assertFalse(window.status.isHidden())
        self.assertEqual(window.status.text(), '')
        self.assertEqual(window.hud._display, (3, 'List', 'offline'))

    def test_playback_error_without_current_shows_status(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.video.handoff.status = ('error', 'failed')
        window.tick()
        self.assertFalse(window.status.isHidden())
        self.assertEqual(window.status.text(), '')

    def test_missing_last_and_unsupported_source(self):
        self.store.save(Settings(False, 99, (Channel(7, 'List', 'playlist', 'list.m3u'),)))
        window = self.window()
        self.assertEqual(window.selected, 7)
        self.assertEqual(window.status.text(), '')
        self.assertEqual(window.video.loads, [])

    def test_empty_config_opens_setup_and_cancel_does_not_save(self):
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            window = self.window()
            self.app.processEvents()
            dialog.assert_called_once()
        self.assertFalse(self.store.path.exists())
        self.assertIsNone(window.selected)

    def test_corrupt_config_never_opens_setup_or_saves(self):
        self.store.path.write_text('{broken', encoding='utf-8')
        window = self.window()
        with patch('main.SetupDialog') as dialog:
            self.key(window, Qt.Key.Key_F12)
            dialog.assert_not_called()
        self.assertIn('Configuration error', window.status.text())
        self.assertEqual(self.store.path.read_text(), '{broken')

    def test_setup_save_sorted_and_save_failure_not_applied(self):
        self.store.save(Settings(False))
        window = self.window()
        result = {'fullscreen': False, 'last_channel': None, 'channels': [
            {'number': 9, 'name': 'nine', 'type': 'file', 'source': '/nine'},
            {'number': 1, 'name': 'one', 'type': 'url', 'source': 'https://example.test'}]}
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = result
            self.key(window, Qt.Key.Key_F12)
        self.assertEqual([c.number for c in self.store.load().channels], [1, 9])
        self.assertEqual(window.selected, 1)
        with patch('main.SetupDialog') as dialog, patch.object(self.store, 'save', side_effect=ConfigError('failed')), patch('main.QMessageBox.warning'):
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = {'fullscreen': True, 'last_channel': None, 'channels': []}
            window.open_setup()
        self.assertEqual(len(window.settings.channels), 2)
        self.assertFalse(window.isFullScreen())

    def test_setup_deactivating_selected_channel_switches_to_active(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'))))
        window = self.window()
        result = {'fullscreen': False, 'last_channel': 1, 'channels': [
            {'number': 1, 'name': 'One', 'type': 'file', 'source': '/one', 'active': False},
            {'number': 2, 'name': 'Two', 'type': 'file', 'source': '/two', 'locked': True}]}
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = result
            window.open_setup()
        self.assertEqual(window.selected, 2)
        self.assertEqual(window.video.loads, ['/one', '/two'])
        self.assertEqual(self.store.load().last_channel, 2)
        self.assertTrue(self.store.load().channels[1].locked)

    def test_setup_does_not_change_display_mode(self):
        self.store.save(Settings(False, 1, (Channel(1, 'x', 'file', '/x'),)))
        window = self.window()
        window.show()
        result = {'fullscreen': True, 'last_channel': 1, 'channels': [
            {'number': 1, 'name': 'x', 'type': 'file', 'source': '/x'}]}
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = result
            window.open_setup()
            self.assertFalse(window.isFullScreen())
            self.assertFalse(self.store.load().fullscreen)
            self.key(window, Qt.Key.Key_F11)
            result['fullscreen'] = False
            window.open_setup()
            self.assertTrue(window.isFullScreen())
            self.assertTrue(self.store.load().fullscreen)

    def test_hud_loading_live_and_offline(self):
        self.store.save(Settings(False, 1, (Channel(1, '<News>', 'file', '/x'),
                                               Channel(2, 'Other', 'file', '/y'))))
        window = self.window()
        window.show()
        hud = window.hud
        self.assertEqual(hud._display, (1, '<News>', 'loading'))
        self.assertEqual(window.status.text(), '')
        self.assertEqual(window.status.grab().toImage().pixelColor(10, 10).name(), '#090c12')
        self.assertFalse(hud.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(hud.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertFalse(hud.hide_timer.isActive())
        window.tick()
        self.assertFalse(hud.isHidden())

        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(hud._display, (1, '<News>', 'live'))
        self.assertEqual(hud.hide_timer.interval(), 3000)
        hud.hide_timer.start(30)
        window.tick()
        QTest.qWait(60)
        self.assertTrue(hud.isHidden())
        window.tick()
        self.assertTrue(hud.isHidden())

        window.video.handoff.status = ('error', 'failed')
        window.tick()
        self.assertEqual(hud._display, (1, '<News>', 'offline'))
        self.assertFalse(hud.isHidden())
        self.assertTrue(hud.hide_timer.isActive())
        self.key(window, Qt.Key.Key_Up)
        self.assertEqual(hud._display, (2, 'Other', 'loading'))
        self.assertFalse(hud.hide_timer.isActive())
        parent = hud.parentWidget()
        self.assertIsNotNone(parent)
        if parent is None:
            self.fail('HUD has no parent widget')
        self.assertTrue(QTest.qWaitForWindowExposed(window))

        def resize_and_wait(width, height):
            window.resize(width, height)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                QTest.qWait(10)
                handle = window.windowHandle()
                if (handle is not None and handle.width() == width and handle.height() == height
                        and parent.width() == width and parent.height() == width * 9 // 16):
                    return
            self.fail(f'window resize to {width}x{height} was not delivered')

        resize_and_wait(700, 400)
        self.assertEqual(hud.geometry().left(), 16)
        self.assertEqual(hud.width(), parent.width() - 32)
        self.assertEqual(hud.geometry().bottom(), parent.height() - 17)
        self.assertEqual(hud.height(), 56)
        image = hud.grab().toImage()
        pixel = image.pixelColor(image.width() // 2, image.height() // 2)
        self.assertEqual(pixel.alpha(), 217)
        for actual, expected in zip((pixel.red(), pixel.green(), pixel.blue()), (34, 49, 70)):
            self.assertLessEqual(abs(actual - expected), 1)
        self.assertTrue(any(image.pixelColor(x, y).alpha() == 255
                            for y in range(image.height())
                            for x in range(image.width())),
                        'banner text and controls must remain opaque')
        resize_and_wait(250, 150)
        self.assertEqual(hud.geometry().left(), 8)
        self.assertEqual(hud.width(), parent.width() - 16)
        self.assertEqual(hud.geometry().bottom(), parent.height() - 9)
        hud.update_hud(Channel(2, 'A very long title ' * 30, 'file', '/y'), 'loading')
        long_title = hud.grab().toImage()
        hud.update_hud(Channel(2, 'Short', 'file', '/y'), 'loading')
        short_title = hud.grab().toImage()
        state_font = QFont(hud.font())
        state_font.setPointSize(11)
        state_font.setBold(True)
        width = QFontMetrics(state_font).boundingRect('Loading').width() + 8 + 16
        self.assertEqual(long_title.copy(long_title.width() - width, 0, width, long_title.height()),
                         short_title.copy(short_title.width() - width, 0, width, short_title.height()))

    def test_progress_label_is_not_obscured_by_title_on_narrow_banner(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show()
        hud = window.hud
        window.resize(250, 150)
        self.app.processEvents()
        hud.update_hud(Channel(1, 'Long title ' * 30, 'file', '/one'), 'loading', (120, 300))
        long_title = hud.grab().toImage()
        hud.update_hud(Channel(1, 'Short', 'file', '/one'), 'loading', (120, 300))
        short_title = hud.grab().toImage()
        state_font = QFont(hud.font())
        state_font.setPointSize(11)
        state_font.setBold(True)
        width = QFontMetrics(state_font).horizontalAdvance('Loading 120/300') + 8 + 16
        self.assertEqual(long_title.copy(long_title.width() - width, 0, width, long_title.height()),
                         short_title.copy(short_title.width() - width, 0, width, short_title.height()))
        hud.update_hud(Channel(1, 'Short', 'file', '/one'), 'live')
        self.assertIsNone(hud._progress)

    def test_banner_displays_all_channel_number_digits(self):
        self.store.save(Settings(False, 100, (Channel(100, 'One', 'file', '/one'),)))
        window = self.window()
        window.show()
        hud = window.hud
        self.app.processEvents()
        hud.update_hud(Channel(100, 'One', 'file', '/one'), 'loading')
        first = hud.grab().toImage()
        hud.update_hud(Channel(101, 'One', 'file', '/one'), 'loading')
        second = hud.grab().toImage()
        scale = first.devicePixelRatio()
        start = round((hud._buttons()['up'].right() + 1 + 14) * scale)
        width = round(60 * scale)
        self.assertNotEqual(first.copy(start, 0, width, first.height()),
                            second.copy(start, 0, width, second.height()))

    def test_banner_mouse_controls_and_threshold(self):
        from PySide6.QtCore import QPoint

        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                               Channel(2, 'Two', 'file', '/two'))))
        window = self.window()
        window.show()
        hud = window.hud
        window.video.handoff.status = ('loaded', None)
        window.tick()
        hud.hide()
        hud._mouse_anchor = None
        hud.notify_mouse_move(QPoint(0, 0))
        hud.notify_mouse_move(QPoint(10, 0))
        self.assertTrue(hud.isHidden())
        hud.notify_mouse_move(QPoint(15, 0))
        self.assertFalse(hud.isHidden())
        buttons = hud._buttons()
        self.assertLess(buttons['menu'].right(), buttons['down'].left())
        self.assertLess(buttons['down'].right(), buttons['up'].left())
        with patch('main.time.monotonic', return_value=10) as clock:
            QTest.mouseClick(hud, Qt.MouseButton.LeftButton, pos=hud._buttons()['up'].center())
            self.assertEqual(window.navigation_target, 2)
            self.assertEqual(window.video.loads, ['/one'])
            clock.return_value = 11
            window.tick()
            self.assertEqual(window.video.loads, ['/one', '/two'])
        self.assertEqual(window.video.cursor().shape(), Qt.CursorShape.ArrowCursor)
        QTest.mouseClick(hud, Qt.MouseButton.LeftButton, pos=hud._buttons()['menu'].center())
        self.assertTrue(window.menu.isVisible())
        self.assertTrue(hud._menu_open)
        self.assertEqual([action.text() for action in window.menu.actions() if action.text()],
                         ['Settings\tF12', 'Fullscreen\tF11', 'Exit\tEsc'])
        self.assertTrue(any(cast(Any, action).defaultWidget() is window.volume_slider.parentWidget()
                            for action in window.menu.actions() if hasattr(action, 'defaultWidget')))
        hud._hide_if_idle()
        self.assertFalse(hud.isHidden())
        window.menu.hide()
        self.assertFalse(hud._menu_open)
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            next(action for action in window.menu.actions() if action.text() == 'Settings\tF12').trigger()
            dialog.assert_called_once()
        window.mode_action.trigger()
        self.assertTrue(window.isFullScreen())
        window.open_menu()
        self.assertEqual(window.mode_action.text(), 'Windowed\tF11')
        window.menu.hide()
        window.mode_action.trigger()
        self.assertFalse(window.isFullScreen())
        self.assertEqual(hud.focusPolicy(), Qt.FocusPolicy.NoFocus)
        next(action for action in window.menu.actions() if action.text() == 'Exit\tEsc').trigger()
        self.assertTrue(window.closing)

    def test_fullscreen_mouse_and_alt_enter(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show()
        self.app.processEvents()
        QTest.mouseDClick(window.status, Qt.MouseButton.LeftButton)
        self.assertTrue(window.isFullScreen())
        self.assertTrue(self.store.load().fullscreen)
        QTest.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
        self.assertFalse(window.isFullScreen())
        self.assertFalse(self.store.load().fullscreen)
        QTest.keyClick(window, Qt.Key.Key_Enter,
                       Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.KeypadModifier)
        self.assertTrue(window.isFullScreen())
        QTest.mouseDClick(window.video, Qt.MouseButton.LeftButton)
        self.assertFalse(window.isFullScreen())
        QTest.mouseDClick(window.hud, Qt.MouseButton.LeftButton, pos=window.hud._buttons()['menu'].center())
        self.assertFalse(window.isFullScreen())
        self.assertFalse(self.store.load().fullscreen)

    def test_display_state_persistence_and_external_changes(self):
        self.assertTrue(Settings().fullscreen)
        self.store.save(Settings(True, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.showFullScreen()
        self.assertTrue(self.store.load().fullscreen)
        self.key(window, Qt.Key.Key_F11)
        self.assertFalse(self.store.load().fullscreen)
        restarted = self.window()
        restarted.show()
        self.assertFalse(restarted.isFullScreen())
        self.assertFalse(self.store.load().fullscreen)
        restarted.showFullScreen()
        self.assertTrue(self.store.load().fullscreen)
        restarted.showMinimized()
        self.assertTrue(self.store.load().fullscreen)
        restarted.showNormal()
        self.assertFalse(self.store.load().fullscreen)
        restarted.mode_action.trigger()
        self.assertTrue(self.store.load().fullscreen)
        again = self.window()
        again.showFullScreen()
        self.assertTrue(again.isFullScreen())
        self.assertTrue(self.store.load().fullscreen)

    def test_initial_show_does_not_persist_intermediate_window_state(self):
        self.store.save(Settings(True, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        show_fullscreen = window.showFullScreen

        def show_with_intermediate_states():
            window.show()
            show_fullscreen()

        with patch.object(window, 'showFullScreen', side_effect=show_with_intermediate_states), \
             patch.object(self.store, 'save', wraps=self.store.save) as save:
            window.show_initial()
            self.app.processEvents()
            save.assert_not_called()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(self.store.load().fullscreen)
        window.showNormal()
        self.assertFalse(self.store.load().fullscreen)

    def test_delayed_startup_wm_state_is_reasserted_without_saving(self):
        self.store.save(Settings(True, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show_initial()
        self.assertTrue(window.initial_display_pending)
        with patch.object(self.store, 'save', wraps=self.store.save) as save:
            # Simulate Qt accepting a stale window-manager state after show_initial.
            window.display_tracking = False
            window.setWindowState(Qt.WindowState.WindowNoState)
            window.display_tracking = True
            window.handle_display_change(True)
            self.assertTrue(window.isFullScreen())
            self.assertTrue(window.initial_display_reasserted)
            save.assert_not_called()
            # An explicit state change must still be persisted immediately.
            window.showNormal()
            self.assertFalse(window.initial_display_pending)
            self.assertFalse(self.store.load().fullscreen)
            save.assert_called_once()

    def test_external_change_after_startup_is_persisted(self):
        self.store.save(Settings(True, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show_initial()
        self.wait_for(lambda: not window.initial_display_pending, timeout=2)
        window.display_tracking = False
        window.setWindowState(Qt.WindowState.WindowNoState)
        window.display_tracking = True
        window.handle_display_change(True)
        self.assertFalse(self.store.load().fullscreen)

    def test_display_save_failure_keeps_saved_settings_and_can_retry(self):
        self.store.save(Settings(True, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show_initial()
        with patch.object(self.store, 'save', side_effect=ConfigError('failed')), \
             patch('main.QMessageBox.warning') as warning:
            self.key(window, Qt.Key.Key_F11)
            warning.assert_called_once()
        self.assertFalse(window.isFullScreen())
        self.assertTrue(window.settings.fullscreen)
        self.assertTrue(self.store.load().fullscreen)
        window.persist_display_mode()
        self.assertFalse(window.settings.fullscreen)
        self.assertFalse(self.store.load().fullscreen)

    def test_corrupt_config_display_toggle_does_not_save(self):
        self.store.path.write_text('{broken', encoding='utf-8')
        window = self.window()
        window.showFullScreen()
        self.key(window, Qt.Key.Key_F11)
        self.assertFalse(window.isFullScreen())
        self.assertEqual(self.store.path.read_text(), '{broken')

    def test_space_toggles_persistent_banner(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        hud = window.hud
        hud.hide()
        self.key(window, Qt.Key.Key_Space)
        self.assertTrue(hud._pinned)
        self.assertFalse(hud.isHidden())
        self.assertFalse(hud.hide_timer.isActive())
        hud._hide_if_idle()
        self.assertFalse(hud.isHidden())
        hud.update_hud(Channel(1, 'One', 'file', '/one'), 'offline')
        self.assertFalse(hud.hide_timer.isActive())
        self.key(window, Qt.Key.Key_Space)
        self.assertFalse(hud._pinned)
        self.assertTrue(hud.isHidden())
        self.assertFalse(hud.hide_timer.isActive())

    def test_banner_hover_keeps_it_visible(self):
        from PySide6.QtCore import QEvent

        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        hud = window.hud
        self.app.sendEvent(hud, QEvent(QEvent.Type.Enter))
        hud._hide_if_idle()
        self.assertFalse(hud.isHidden())
        self.assertFalse(hud.hide_timer.isActive())
        self.app.sendEvent(hud, QEvent(QEvent.Type.Leave))
        self.assertTrue(hud.hide_timer.isActive())
        hud.update_hud(Channel(1, 'One', 'file', '/one'), 'loading')
        hud._hide_if_idle()
        self.assertFalse(hud.isHidden())
        self.assertFalse(hud.hide_timer.isActive())

    def test_hud_unsupported_and_no_channels(self):
        self.store.save(Settings(False, 7, (Channel(7, 'List', 'playlist', 'list.m3u'),)))
        window = self.window()
        self.assertEqual(window.hud._display, (7, 'List', 'offline'))
        self.assertTrue(window.hud.hide_timer.isActive())
        window.tick()
        self.assertEqual(window.hud._display, (7, 'List', 'offline'))
        window.settings = Settings(False)
        window.select(None)
        self.assertTrue(window.hud.isHidden())
        self.assertFalse(window.hud.hide_timer.isActive())

    def test_empty_channels_shutdown_and_queue_new_selection(self):
        channel = Channel(1, 'One', 'file', '/one')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        old = window.video
        old.handoff.status = ('loaded', None)
        old.load_file('/pending')
        old.defer_shutdown = True
        window.settings = Settings(False)
        window.select(None)
        self.assertTrue(old.stopped)
        self.assertIsNone(old.current)
        self.assertEqual(old.status[0], 'idle')
        self.assertTrue(window.video_resetting)
        self.assertIn('No channels', window.status.text())
        window.settings = Settings(False, 1, (channel,))
        window.select(1)
        window.tick()
        self.assertEqual(old.loads, ['/one', '/pending'])
        old.shutdown_finished.emit()
        self.assertIsNot(window.video, old)
        self.assertEqual(window.video.loads, ['/one'])
        self.assertFalse(window.video_resetting)

    def test_close_during_empty_channel_shutdown_waits(self):
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),)))
        window = self.window()
        window.show()
        old = window.video
        old.defer_shutdown = True
        window.settings = Settings(False)
        window.select(None)
        window.close()
        self.assertFalse(window.isVisible())
        self.assertFalse(window.shutdown_complete)
        old.shutdown_finished.emit()
        self.assertTrue(window.shutdown_complete)
        self.assertFalse(window.isVisible())
        self.assertIs(window.video, old)

    def test_shutdown_waits_for_retirement(self):
        self.store.save(Settings(False, 1, (Channel(1, 'x', 'file', '/x'),)))
        window = self.window()
        window.show()
        window.video.defer_shutdown = True
        finished = []
        window.shutdown_finished.connect(lambda: finished.append(True))
        window.close()
        self.assertEqual(finished, [])
        self.assertFalse(window.isVisible())
        self.assertFalse(window.shutdown_complete)
        self.assertTrue(window.video.stopped)
        window.tick()
        self.assertFalse(window.isVisible())
        window.video.shutdown_finished.emit()
        self.assertTrue(window.shutdown_complete)
        self.assertEqual(finished, [True])
        self.assertFalse(window.isVisible())


