"""Fast, offline tests for network diagnostics."""

import io
import socket
import threading
import time
import unittest
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from mpv_handoff import network_diagnostics as diag

S = diag.Status
URL = 'https://example.test/stream?token=secret'


def response(status, location=None):
    obj = MagicMock()
    obj.__enter__.return_value = obj
    obj.status = status
    obj.headers = {'Location': location} if location else {}
    return obj


class NetworkDiagnosticsTests(unittest.TestCase):
    def test_connectivity_only_never_probes_source(self):
        with patch.object(diag.socket, 'create_connection') as connect, patch.object(diag, '_source_probe') as source:
            self.assertEqual(diag.diagnose_connectivity(), S.CONFIRMED)
        connect.assert_called_once()
        source.assert_not_called()
        with patch.object(diag.socket, 'create_connection', side_effect=OSError('private')):
            self.assertEqual(diag.diagnose_connectivity(), S.UNKNOWN)

    def run_probe(self, outcomes, url=URL):
        opener = MagicMock()
        opener.open.side_effect = outcomes
        with patch.object(diag.socket, 'create_connection') as connect, \
             patch.object(diag, 'build_opener', return_value=opener):
            result = diag.diagnose(url)
        connect.assert_called_once()
        self.assertEqual(connect.call_args.args[0], ('1.1.1.1', 443))
        return result, opener

    def test_success_only_means_http_response_and_no_body_read(self):
        resp = response(200)
        result, opener = self.run_probe([resp])
        self.assertEqual(result, diag.DiagnosticResult(S.CONFIRMED, S.REACHABLE))
        self.assertEqual(opener.open.call_args.args[0].get_method(), 'GET')
        resp.read.assert_not_called()
        resp.__exit__.assert_called_once()
        self.assertNotIn('secret', repr(result))

    def test_http_errors_and_other_status(self):
        for code, expected in [(403, S.UNAVAILABLE), (404, S.UNAVAILABLE),
                               (503, S.UNAVAILABLE), (304, S.UNKNOWN), (206, S.REACHABLE)]:
            with self.subTest(code=code):
                resp = response(code)
                result, _ = self.run_probe([resp])
                self.assertEqual(result.source, expected)
                resp.read.assert_not_called()
        error = HTTPError(URL, 403, 'private', Message(), io.BytesIO(b'body'))
        result, _ = self.run_probe([error])
        self.assertEqual(result.source, S.UNAVAILABLE)
        self.assertTrue(error.fp.closed)

    def test_redirects_validated_and_bounded(self):
        headers = Message()
        headers['Location'] = '/next'
        redirect = HTTPError(URL, 302, 'redirect', headers, io.BytesIO(b'body'))
        result, opener = self.run_probe([redirect, response(200)])
        self.assertEqual(result.source, S.REACHABLE)
        self.assertEqual(opener.open.call_args.args[0].full_url, 'https://example.test/next')
        self.assertTrue(redirect.fp.closed)
        for location in ('file:///etc/passwd', 'http://user:pass@example.test/', None):
            with self.subTest(location=location):
                result, opener = self.run_probe([response(302, location)])
                self.assertEqual(result.source, S.UNKNOWN)
                self.assertEqual(opener.open.call_count, 1)
        result, opener = self.run_probe([response(302, '/loop') for _ in range(6)])
        self.assertEqual(result.source, S.UNKNOWN)
        self.assertEqual(opener.open.call_count, 6)

    def test_failed_connectivity_is_inconclusive_and_skips_source(self):
        for error in (TimeoutError(), OSError('secret')):
            with self.subTest(error=error), \
                 patch.object(diag.socket, 'create_connection', side_effect=error), \
                 patch.object(diag, 'build_opener') as opener:
                self.assertEqual(diag.diagnose(URL), diag.DiagnosticResult(S.UNKNOWN, S.NOT_CHECKED))
                opener.assert_not_called()

    def test_source_errors_are_inconclusive(self):
        for error in (URLError('secret'), TimeoutError('secret'), OSError('secret')):
            with self.subTest(error=error):
                result, _ = self.run_probe([error])
                self.assertEqual(result, diag.DiagnosticResult(S.CONFIRMED, S.UNKNOWN))
                self.assertNotIn('secret', repr(result))

    def test_invalid_urls_do_not_touch_network(self):
        urls = [None, '', 'file:///etc/passwd', '//example.test', 'http://user:pass@example.test',
                'http://example.test:99999', 'http://example.test:', 'http://example.test:0',
                'http://[::1', 'http://example.test\\@127.0.0.1', 'http://example.test\n.evil/',
                'http://example.test%00.evil/', 'http://-invalid.test', 'http://é.test',
                'http://example.test/' + 'a' * 8192]
        with patch.object(diag.socket, 'create_connection') as connect:
            for url in urls:
                with self.subTest(url=url):
                    self.assertEqual(diag.diagnose(url), diag.DiagnosticResult(S.NOT_CHECKED, S.INVALID_URL))
            connect.assert_not_called()

    def test_deadline_and_worker_capacity(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def blocked(*args, **kwargs):
            entered.set()
            release.wait(1)
            finished.set()
            return response(200)
        try:
            opener = MagicMock()
            opener.open.side_effect = blocked
            with patch.object(diag.socket, 'create_connection'), patch.object(diag, 'build_opener', return_value=opener):
                start = time.monotonic()
                result = diag.diagnose(URL, timeout=0.05)
                self.assertTrue(entered.is_set())
                self.assertLess(time.monotonic() - start, 0.5)
                self.assertEqual(result, diag.DiagnosticResult(S.CONFIRMED, S.UNKNOWN))
                release.set()
                self.assertTrue(finished.wait(1))
        finally:
            release.set()
        with patch.object(diag._WORKERS, 'acquire', return_value=False), \
             patch.object(diag.socket, 'create_connection') as connect:
            self.assertEqual(diag.diagnose(URL), diag.DiagnosticResult(S.UNKNOWN, S.NOT_CHECKED))
            connect.assert_not_called()

    def test_real_local_http_success_and_failure(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == '/available' else 404)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        original_connect = socket.create_connection

        def connect(address, *args, **kwargs):
            if address == ('1.1.1.1', 443):
                return MagicMock()
            return original_connect(address, *args, **kwargs)

        try:
            with (patch.object(diag.socket, 'create_connection', side_effect=connect),
                  patch('urllib.request.getproxies', return_value={})):
                base = f'http://127.0.0.1:{server.server_port}'
                self.assertEqual(diag.diagnose(base + '/available'),
                                 diag.DiagnosticResult(S.CONFIRMED, S.REACHABLE))
                self.assertEqual(diag.diagnose(base + '/missing'),
                                 diag.DiagnosticResult(S.CONFIRMED, S.UNAVAILABLE))
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

    def test_timeout_validation(self):
        for timeout in (0, -1, 5.1, float('nan'), float('inf'), True, '1'):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                diag.diagnose(URL, timeout=timeout)  # type: ignore[arg-type]


if __name__ == '__main__':
    unittest.main()
