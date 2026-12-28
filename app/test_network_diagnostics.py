"""Integration checks for playback network-diagnostic logging."""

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
