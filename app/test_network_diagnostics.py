"""Integration checks for playback network-diagnostic logging."""

import queue
import threading
import unittest
from unittest.mock import MagicMock, patch

import main

from app import app_test_support
from channels import Channel, Settings
from mpv_handoff.network_diagnostics import DiagnosticResult, Status


class NetworkDiagnosticTriggerTests(app_test_support.AppTestCase):
    def test_failed_url_triggers_diagnostics(self):
        channel = Channel(1, 'Online', 'url', 'https://example.test/stream')
        self.store.save(Settings(False, 1, (channel,)))
        window = self.window()
        window.loading_channel = channel
        window.video.handoff.status = ('error', 'failed')
        with patch.object(main, 'start_network_diagnostics') as start:
            window.tick()
        start.assert_called_once_with(1, channel.source)


class YouTubeConnectivityTests(app_test_support.AppTestCase):
    def test_terminal_failure_visible_and_stale_results_discarded(self):
        channel = Channel(1, 'secret title', 'url', 'https://youtube.com/playlist?list=secret')
        other = Channel(2, 'other', 'file', '/tmp/other')
        self.store.save(Settings(False, 1, (channel, other)))
        with patch.object(main.Window, 'start_youtube_worker'):
            window = self.window()
            with patch.object(main, 'start_youtube_connectivity_check') as start:
                window.on_youtube_failed(window.discovery_generation, 'secret error')
                results = start.call_args.args[0]
                results.put(Status.CONFIRMED)
                window.tick()
                self.assertIn('network diagnostic channel=1 internet=confirmed', window.channel_load_log)
                from setup_ui.dialog import SetupDialog
                dialog = SetupDialog({}, window, channel_load_log_snapshot=lambda: tuple(window.channel_load_log))
                self.addCleanup(dialog.close)
                self.assertIn('internet=confirmed', dialog.channel_load_log_view.toPlainText())
                self.assertNotIn('secret', dialog.channel_load_log_view.toPlainText())
                self.assertNotIn('secret', '\n'.join(window.channel_load_log))
                window.select(1, fresh=True)
                window.on_youtube_failed(window.discovery_generation, 'secret error')
                results = start.call_args.args[0]
                window.select(2)
                results.put(Status.UNKNOWN)
                window.tick()
                self.assertFalse(any('inconclusive' in e for e in window.channel_load_log))
            window.discovery_workers.clear()

    def test_inconclusive_and_repeated_offline_only_one_check(self):
        channel = Channel(1, 'private', 'url', 'https://youtube.com/playlist?list=private')
        self.store.save(Settings(False, 1, (channel,)))
        with patch.object(main.Window, 'start_youtube_worker'):
            window = self.window()
            with patch.object(main, 'start_youtube_connectivity_check') as start:
                window.on_youtube_failed(window.discovery_generation, 'private')
                window.show_offline(channel, reason='youtube_discovery_failed')
                start.assert_called_once()
                start.call_args.args[0].put(Status.UNKNOWN)
                window.tick()
                self.assertIn('network diagnostic channel=1 internet=inconclusive', window.channel_load_log)
            window.discovery_workers.clear()


class YouTubeConnectivityWorkerTests(unittest.TestCase):
    def test_worker_cap_and_cleanup(self):
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        def probe():
            entered.set()
            release.wait(2)
            finished.set()
            return Status.CONFIRMED
        slots = threading.BoundedSemaphore(1)
        results = queue.Queue(maxsize=1)
        busy = queue.Queue(maxsize=1)
        with patch.object(main, '_network_diagnostics_slots', slots), patch.object(main, 'diagnose_connectivity', side_effect=probe):
            try:
                main.start_youtube_connectivity_check(results)
                self.assertTrue(entered.wait(1))
                main.start_youtube_connectivity_check(busy)
                self.assertEqual(busy.get_nowait(), Status.UNKNOWN)
            finally:
                release.set()
                self.assertTrue(finished.wait(2))
            self.assertEqual(results.get(timeout=2), Status.CONFIRMED)
            self.assertTrue(slots.acquire(timeout=2))
            slots.release()


class NetworkDiagnosticLoggingTests(unittest.TestCase):
    def test_result_is_logged_without_source_url(self):
        source = 'https://example.test/stream?token=secret'
        result = DiagnosticResult(Status.CONFIRMED, Status.REACHABLE)
        with (patch.object(main, 'diagnose_network', return_value=result) as diagnose,
              patch.object(main.threading, 'Thread', side_effect=lambda **kw: MagicMock(start=kw['target'])),
              self.assertLogs('zaptux.audio', level='WARNING') as logs):
            main.start_network_diagnostics(1, source)
        diagnose.assert_called_once_with(source)
        self.assertIn('internet=confirmed source_http=reachable', logs.output[0])
        self.assertNotIn('secret', str(logs.output))

    def test_failure_is_reported_without_exception_details(self):
        with (patch.object(main, 'diagnose_network', side_effect=RuntimeError('secret')),
              patch.object(main.threading, 'Thread', side_effect=lambda **kw: MagicMock(start=kw['target'])),
              self.assertLogs('zaptux.audio', level='WARNING') as logs):
            main.start_network_diagnostics(1, 'https://example.test/')
        self.assertIn('result=unavailable', logs.output[0])
        self.assertNotIn('secret', str(logs.output))
