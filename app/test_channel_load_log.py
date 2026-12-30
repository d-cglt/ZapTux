"""Attempt-scoped, privacy-safe channel load diagnostics."""

from unittest.mock import patch

from PySide6.QtCore import QTimer
from setup_ui.dialog import SetupDialog
from main import CHANNEL_LOAD_LOG_LIMIT

from app import app_test_support
from channels import Channel, Settings


class ChannelLoadLogTests(app_test_support.AppTestCase):
    def test_worker_stages_are_bounded_private_and_generation_scoped(self):
        from app.youtube_session_worker import YouTubeSessionWorker
        channel = Channel(1, 'private', 'file', '/private')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        worker = YouTubeSessionWorker(window.discovery_generation, channel)
        for _ in range(250):
            worker._record_diagnostic('first_page', 'extractor_failure', 1.25)
        worker._record_diagnostic('secret stage', 'secret error', 1)
        window.drain_youtube_diagnostics(worker)
        self.assertEqual(len(window.channel_load_log), CHANNEL_LOAD_LOG_LIMIT)
        self.assertIn('stage=first_page outcome=extractor_failure elapsed_seconds=1.250', window.channel_load_log[-1])
        self.assertNotIn('secret', '\n'.join(window.channel_load_log))
        worker._record_diagnostic('startup', 'timeout', 2)
        worker.generation -= 1
        window.drain_youtube_diagnostics(worker)
        self.assertNotIn('stage=startup', '\n'.join(window.channel_load_log))
        self.assertEqual(worker.take_diagnostics(), ())

    def test_display_events_are_safe_and_bounded(self):
        channel = Channel(1, 'secret title', 'url', 'https://secret.example/private')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            self.assertEqual(tuple(window.channel_load_log),
                             ('channel load start channel=1 trigger=startup',))
            clock.return_value = 12.5
            window.finish_channel_load('failed')
            self.assertEqual(window.channel_load_log[-1],
                             'channel load result channel=1 trigger=startup status=failed elapsed_seconds=2.500')
            window.channel_load_trigger = 'secret trigger'
            window.channel_load_armed = True
            window.begin_channel_load(channel)
            window.finish_channel_load('secret error')
            self.assertIn('trigger=other status=other', window.channel_load_log[-1])
            for _ in range(CHANNEL_LOAD_LOG_LIMIT):
                window.channel_load_armed = True
                window.begin_channel_load(channel)
                window.finish_channel_load('success')
        self.assertEqual(len(window.channel_load_log), CHANNEL_LOAD_LOG_LIMIT)
        self.assertIn('status=success', window.channel_load_log[-1])
        self.assertNotIn('secret', '\n'.join(window.channel_load_log))
        self.assertNotIn('https://', '\n'.join(window.channel_load_log))
        self.assertNotIn('trigger=startup', '\n'.join(window.channel_load_log))

    def test_modal_dialog_shows_prior_and_live_events_and_stops_timer(self):
        channel = Channel(1, 'private title', 'url', 'https://secret.example/private')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        dialog = SetupDialog({}, window, channel_load_log_snapshot=lambda: tuple(window.channel_load_log))
        self.assertTrue(dialog.channel_load_log_view.isReadOnly())
        self.assertIn('channel load start channel=1', dialog.channel_load_log_view.toPlainText())
        observed = []
        def finish():
            window.finish_channel_load('success')
        def close():
            observed.append(dialog.channel_load_log_view.toPlainText())
            dialog.reject()
        QTimer.singleShot(10, finish)
        QTimer.singleShot(600, close)
        dialog.exec()
        self.assertIn('status=success', observed[0])
        self.assertNotIn('private', observed[0])
        self.assertNotIn('https://', observed[0])
        self.assertFalse(dialog._channel_load_log_timer.isActive())

    def test_reload_waits_for_new_player_and_logs_elapsed_without_private_data(self):
        channel = Channel(1, 'secret title', 'url', 'https://secret.example/private')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        old = window.video.current
        with patch('main.time.monotonic', return_value=100) as clock, self.assertLogs('zaptux.audio', 'INFO') as logs:
            window.full_reload_current_channel()
            clock.return_value = 103
            # Retiring the old player must not complete the reload.
            window.tick()
            self.assertIsNone(window.video.current)
            self.assertIn(old, window.video.handoff.retired)
            self.assertFalse(any('channel load result' in line for line in logs.output))
            clock.return_value = 107.25
            window.video.handoff.status = ('loaded', None)
            window.tick()
            window.tick()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=reload status=success elapsed_seconds=7.250', results[0])
        self.assertTrue(any('stage=playback_handoff outcome=success' in event
                            for event in window.channel_load_log))
        self.assertNotIn('secret', '\n'.join(results))
        self.assertNotIn('https://', '\n'.join(results))

    def test_superseded_discovery_and_stale_result_do_not_finish_new_attempt(self):
        first = Channel(1, 'private first', 'directory', '/private/first')
        second = Channel(2, 'private second', 'file', '/private/second')
        self.store.save(Settings(False, 1, (first, second)))
        with patch('main.DiscoveryWorker'), patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            generation = window.discovery_generation
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                clock.return_value = 12
                window.select(2)
                window.on_discovery_result(generation, (), 'private error')
                clock.return_value = 17
                window.video.handoff.status = ('loaded', None)
                window.tick()
            window.discovery_workers.clear()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 2)
        self.assertIn('channel=1 trigger=startup status=cancelled elapsed_seconds=2.000', results[0])
        self.assertIn('channel=2 trigger=selection status=success elapsed_seconds=5.000', results[1])
        self.assertNotIn('private', '\n'.join(results))

    def test_auth_retries_share_attempt_until_terminal_failure(self):
        channel = Channel(1, 'private', 'url', 'https://secret.example/token')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=20) as clock, patch('main.start_network_diagnostics'):
            window = self.window()
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                window.video.fail_load(hint='authentication_required')
                clock.return_value = 21
                window.tick()
                clock.return_value = 24
                window.tick()
                window.video.fail_load(hint='authentication_required')
                window.direct_auth_retries = 5
                clock.return_value = 29
                window.tick()
                window.tick()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=startup status=failed elapsed_seconds=9.000', results[0])
        self.assertNotIn('secret', '\n'.join(results))

    def test_discovery_failure_does_not_log_error_details(self):
        channel = Channel(1, 'secret title', 'directory', '/secret/path')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.DiscoveryWorker'), patch('main.time.monotonic', return_value=40) as clock:
            window = self.window()
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                clock.return_value = 44
                window.on_discovery_result(window.discovery_generation, (), 'secret error')
            window.discovery_workers.clear()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=startup status=failed elapsed_seconds=4.000', results[0])
        self.assertNotIn('secret', '\n'.join(results))

    def test_auth_retry_success_includes_retry_wait(self):
        channel = Channel(1, 'private', 'url', 'https://secret.example/token')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=50) as clock:
            window = self.window()
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                window.video.fail_load(hint='authentication_required')
                clock.return_value = 51
                window.tick()
                clock.return_value = 54
                window.tick()
                clock.return_value = 58
                window.video.handoff.status = ('loaded', None)
                window.tick()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=startup status=success elapsed_seconds=8.000', results[0])

    def test_navigation_cancels_pending_load_before_debounce_and_setup(self):
        first = Channel(1, 'private', 'file', '/private/first')
        second = Channel(2, 'other', 'file', '/private/second')
        self.store.save(Settings(False, 1, (first, second)))
        with patch('main.time.monotonic', return_value=10) as clock:
            window = self.window()
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                clock.return_value = 12
                window.navigate(1)
                self.assertIsNone(window.channel_load_attempt)
                clock.return_value = 20
                window.navigate(-1)
                with patch('main.SetupDialog') as dialog:
                    dialog.return_value.exec.return_value = 0
                    window.run_setup()
                window.close()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=startup status=cancelled elapsed_seconds=2.000', results[0])
        self.assertNotIn('private', '\n'.join(results))

    def test_navigation_cancels_discovery_and_ignores_stale_result(self):
        first = Channel(1, 'private', 'directory', '/private/first')
        second = Channel(2, 'other', 'file', '/private/second')
        self.store.save(Settings(False, 1, (first, second)))
        with patch('main.DiscoveryWorker') as worker_class, patch('main.time.monotonic', return_value=30) as clock:
            window = self.window()
            generation = window.discovery_generation
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                clock.return_value = 33
                window.navigate(1)
                worker_class.return_value.cancel.assert_called_once()
                window.on_discovery_result(generation, (), 'private error')
                clock.return_value = 35
                window.tick()
                window.video.handoff.status = ('loaded', None)
                clock.return_value = 37
                window.tick()
            window.discovery_workers.clear()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 2)
        self.assertIn('channel=1 trigger=startup status=cancelled elapsed_seconds=3.000', results[0])
        self.assertIn('channel=2 trigger=selection status=success elapsed_seconds=2.000', results[1])

    def test_navigation_to_same_channel_does_not_cancel_attempt(self):
        channel = Channel(1, 'private', 'file', '/private')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=40) as clock:
            window = self.window()
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                clock.return_value = 42
                window.navigate(1)
                self.assertIsNotNone(window.channel_load_attempt)
                clock.return_value = 43
                window.video.handoff.status = ('loaded', None)
                window.navigation_target = window.navigation_deadline = None
                window.tick()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=startup status=success elapsed_seconds=3.000', results[0])

    def test_close_cancels_pending_attempt_once(self):
        channel = Channel(1, 'private', 'file', '/private')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=30) as clock:
            window = self.window()
            with self.assertLogs('zaptux.audio', 'INFO') as logs:
                clock.return_value = 32
                window.close()
                window.close()
        results = [line for line in logs.output if 'channel load result' in line]
        self.assertEqual(len(results), 1)
        self.assertIn('channel=1 trigger=startup status=cancelled elapsed_seconds=2.000', results[0])
