"""Tests for AppRun's OpenSSL and Requests trust handling."""

import contextlib
import http.server
import io
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock


APPRUN = Path(__file__).with_name('AppRun')
ROOT = APPRUN.parent.parent
SOURCE = APPRUN.read_text().split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
TRUST_VARS = ('SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE')


def clean_env(**updates):
    env = dict(os.environ)
    for key in (*TRUST_VARS, 'PYTHONPATH', 'PYTHONHOME', 'OPENSSL_CONF'):
        env.pop(key, None)
    env.update(updates)
    return env


class TrustSelectionTests(unittest.TestCase):
    def select(self, *, cafile=None, capath=None, openssl_cafile=None, openssl_capath=None,
               valid=(), env=None):
        class SSLError(Exception):
            pass

        class Context:
            def load_verify_locations(self, cafile):
                if cafile not in valid:
                    raise SSLError('invalid')

            def cert_store_stats(self):
                return {'x509': 1}

        fake_ssl = types.SimpleNamespace(
            SSLError=SSLError, PROTOCOL_TLS_CLIENT=1, SSLContext=lambda _: Context(),
            get_default_verify_paths=lambda: types.SimpleNamespace(
                cafile=cafile, capath=capath, openssl_cafile=openssl_cafile, openssl_capath=openssl_capath))
        output, error = io.StringIO(), io.StringIO()
        with mock.patch.dict(sys.modules, {'ssl': fake_ssl}), mock.patch.object(sys, 'argv', ['-', '/bundle']), \
                mock.patch.dict(os.environ, env or {}, clear=True), \
                mock.patch.object(sys, 'path', list(sys.path)), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            try:
                exec(compile(SOURCE, str(APPRUN), 'exec'), {})
            except SystemExit as exc:
                self.assertEqual(exc.code, 1)
        return output.getvalue().strip(), error.getvalue()

    def test_distro_bundles_precede_certifi_even_with_default_capath(self):
        for system in ('/etc/ssl/certs/ca-certificates.crt', '/etc/pki/tls/certs/ca-bundle.crt',
                       '/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem'):
            with self.subTest(system=system):
                self.assertEqual(self.select(cafile='/broken-build-host', capath='/etc/ssl/certs',
                                             valid={system, '/bundle'})[0], system)

    def test_explicit_file_and_directory_policy(self):
        self.assertEqual(self.select(valid={'/admin'}, env={'SSL_CERT_FILE': '/admin'})[0], '/admin')
        self.assertIn('SSL_CERT_DIR', self.select(valid={'/admin'},
                      env={'SSL_CERT_FILE': '/admin', 'SSL_CERT_DIR': '/dir'})[1])
        self.assertIn('SSL_CERT_FILE', self.select(valid={'/bundle'},
                      env={'SSL_CERT_FILE': '/invalid'})[1])
        self.assertEqual(self.select(valid={'/bundle'}, env={'SSL_CERT_FILE': '', 'SSL_CERT_DIR': '',
                                                             'REQUESTS_CA_BUNDLE': '',
                                                             'CURL_CA_BUNDLE': ''})[0], '/bundle')

    def test_fallback_requires_a_parseable_bundle(self):
        self.assertEqual(self.select(valid={'/bundle'})[0], '/bundle')
        self.assertIn('no usable CA bundle', self.select()[1])

    def test_existing_default_trust_blocks_certifi_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / 'certs'
            directory.mkdir()
            bad_file = root / 'broken.pem'
            bad_file.write_text('not a certificate')
            (directory / '12345678.0').write_text('hash entry')
            for kwargs in ({'capath': str(directory)}, {'openssl_capath': str(directory)},
                           {'cafile': str(bad_file)}, {'openssl_cafile': str(bad_file)}):
                with self.subTest(default=kwargs):
                    result, error = self.select(valid={'/bundle'}, **kwargs)
                    self.assertEqual(result, '')
                    self.assertIn('SSL_CERT_FILE', error)
                    self.assertIn('combined CA bundle', error)
            # A usable system bundle still wins, even if a default is unusable.
            system = '/etc/ssl/certs/ca-certificates.crt'
            self.assertEqual(self.select(cafile=str(bad_file), capath=str(directory),
                                         valid={system, '/bundle'})[0], system)

    def test_absent_or_empty_defaults_allow_certifi_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / 'empty'
            empty.mkdir()
            self.assertEqual(self.select(openssl_cafile=str(root / 'missing'),
                                         openssl_capath=str(empty), valid={'/bundle'})[0], '/bundle')
            self.assertEqual(self.select(openssl_capath=str(root / 'missing-dir'),
                                         valid={'/bundle'})[0], '/bundle')
            dangling = root / 'dangling'
            dangling.symlink_to(root / 'missing')
            self.assertIn('SSL_CERT_FILE', self.select(openssl_cafile=str(dangling),
                                                       valid={'/bundle'})[1])


class LauncherTests(unittest.TestCase):
    def run_launcher(self, updates, selection='/fallback'):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            launcher = root / 'AppRun'
            launcher.write_text(APPRUN.read_text())
            launcher.chmod(0o755)
            bindir = root / 'usr/bin'
            bindir.mkdir(parents=True)
            python = bindir / 'python3'
            python.write_text('#!/bin/sh\nif [ "$1" = -S ]; then echo probe >> "$TEST_LOG"; '
                              'printf "%s\\n" "$TEST_SELECTION"; exit "${TEST_STATUS:-0}"; fi\n'
                              'printf "%s|%s|%s|%s\\n" "${SSL_CERT_FILE-unset}" '
                              '"${SSL_CERT_DIR-unset}" "${REQUESTS_CA_BUNDLE-unset}" '
                              '"${CURL_CA_BUNDLE-unset}" >> "$TEST_LOG"\n')
            python.chmod(0o755)
            log = root / 'log'
            env = clean_env(TEST_LOG=str(log), TEST_SELECTION=selection, **updates)
            result = subprocess.run([str(launcher), '--package-check'], env=env,
                                    capture_output=True, text=True, timeout=10)
            return log.read_text().splitlines(), result.stderr, result.returncode

    def test_selected_file_reaches_all_clients(self):
        lines, _, status = self.run_launcher({'SSL_CERT_DIR': ''}, '/system')
        self.assertEqual(status, 0)
        self.assertEqual(lines, ['probe', '/system||/system|unset'])
        lines, _, status = self.run_launcher({'REQUESTS_CA_BUNDLE': '/explicit'}, '/system')
        self.assertEqual(status, 0)
        self.assertEqual(lines, ['probe', '/system||/explicit|unset'])
        lines, _, status = self.run_launcher({'REQUESTS_CA_BUNDLE': '', 'CURL_CA_BUNDLE': ''}, '/system')
        self.assertEqual(status, 0)
        self.assertEqual(lines, ['probe', '/system||/system|'])

    def test_probe_failure_never_launches_application(self):
        lines, stderr, status = self.run_launcher({'TEST_STATUS': '1'})
        self.assertNotEqual(status, 0)
        self.assertEqual(lines, ['probe'])
        self.assertIn('refusing to launch', stderr)
        lines, stderr, status = self.run_launcher({}, '')
        self.assertNotEqual(status, 0)
        self.assertEqual(lines, ['probe'])
        self.assertIn('no CA file', stderr)


@unittest.skipUnless(shutil.which('openssl') and (ROOT / 'build/streamlink-site/streamlink').is_dir(),
                     'requires openssl and the staged Streamlink dependencies')
class RealTLSIntegrationTests(unittest.TestCase):
    def test_local_tls_with_staged_streamlink_and_explicit_trust(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('trusted', 'other'):
                subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                                '-keyout', str(root / f'{name}.key'), '-out', str(root / f'{name}.pem'),
                                '-days', '1', '-subj', f'/CN={name}',
                                '-addext', 'basicConstraints=critical,CA:TRUE',
                                '-addext', 'subjectAltName=DNS:localhost'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            capath = root / 'ca-dir'
            capath.mkdir()
            shutil.copy(root / 'trusted.pem', capath / 'trusted.pem')
            subprocess.run(['openssl', 'rehash', str(capath)], check=True, timeout=10)

            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'ok')

                def log_message(self, format, *args):
                    pass

            server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(root / 'trusted.pem', root / 'trusted.key')
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 5)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            app = root / 'app'
            bindir = app / 'usr/bin'
            share = app / 'usr/share'
            bindir.mkdir(parents=True)
            share.mkdir()
            site = app / 'usr/lib/streamlink-site'
            site.mkdir(parents=True)
            (site / 'certifi').symlink_to(ROOT / 'build/streamlink-site/certifi', target_is_directory=True)
            launcher = app / 'AppRun'
            launcher.write_text(APPRUN.read_text())
            launcher.chmod(0o755)
            python = bindir / 'python3'
            python.write_text(f'#!/bin/sh\nif [ "$1" = -S ] && [ "${{TEST_PROBE_FAIL:-}}" = 1 ]; then exit 7; fi\n'
                              f'unset PYTHONHOME PYTHONPATH\nexec "{sys.executable}" "$@"\n')
            python.chmod(0o755)
            (share / 'zaptux-package-check.py').write_text(
                'import sys, urllib.request\n'
                f'sys.path.insert(0, {str(ROOT / "build/streamlink-site")!r})\n'
                'import streamlink\n'
                'for f in (lambda: urllib.request.urlopen(sys.argv[1], timeout=3).read(), '
                'lambda: streamlink.Streamlink().http.get(sys.argv[1], timeout=3).content):\n'
                '    try: print(f().decode())\n'
                '    except Exception: print("TLS_ERROR")\n')
            # AppRun's package check does not forward arguments.
            (share / 'zaptux-package-check.py').write_text(
                (share / 'zaptux-package-check.py').read_text().replace(
                    'sys.argv[1]', repr(f'https://localhost:{server.server_port}/')))
            hostile = root / 'hostile'
            hostile.mkdir()
            (hostile / 'ssl.py').write_text(f'open({str(root / "executed")!r}, "w").write("bad")\n')
            base = clean_env(NO_PROXY='localhost,127.0.0.1', no_proxy='localhost,127.0.0.1')
            trusted, other = str(root / 'trusted.pem'), str(root / 'other.pem')
            cases = [({'SSL_CERT_FILE': trusted}, ['ok', 'ok']),
                     ({'SSL_CERT_FILE': other}, ['TLS_ERROR', 'TLS_ERROR']),
                     ({'SSL_CERT_FILE': trusted, 'REQUESTS_CA_BUNDLE': '',
                       'CURL_CA_BUNDLE': ''}, ['ok', 'ok']),
                     ({'SSL_CERT_FILE': trusted, 'SSL_CERT_DIR': '',
                       'REQUESTS_CA_BUNDLE': trusted, 'CURL_CA_BUNDLE': trusted}, ['ok', 'ok']),
                     ({}, ['TLS_ERROR', 'TLS_ERROR']),
                     ({'SSL_CERT_FILE': '', 'SSL_CERT_DIR': '', 'REQUESTS_CA_BUNDLE': '',
                       'CURL_CA_BUNDLE': ''}, ['TLS_ERROR', 'TLS_ERROR'])]
            for updates, expected in cases:
                with self.subTest(updates=updates):
                    result = subprocess.run([str(launcher), '--package-check'], cwd=hostile,
                                            env=dict(base, **updates), capture_output=True, text=True,
                                            timeout=15, check=True)
                    self.assertEqual(result.stdout.splitlines(), expected, result.stderr)
            rejected = [
                {'SSL_CERT_DIR': str(capath)},
                {'SSL_CERT_DIR': str(capath), 'SSL_CERT_FILE': trusted},
                {'SSL_CERT_DIR': '/one:/two', 'SSL_CERT_FILE': trusted},
                {'SSL_CERT_DIR': '', 'SSL_CERT_FILE': trusted, 'REQUESTS_CA_BUNDLE': other},
                {'SSL_CERT_DIR': '', 'SSL_CERT_FILE': trusted, 'CURL_CA_BUNDLE': other},
                {'SSL_CERT_DIR': '', 'SSL_CERT_FILE': str(root / 'missing.pem')},
                {'SSL_CERT_DIR': '', 'SSL_CERT_FILE': trusted, 'TEST_PROBE_FAIL': '1'},
            ]
            for updates in rejected:
                with self.subTest(rejected=updates):
                    result = subprocess.run([str(launcher), '--package-check'], cwd=hostile,
                                            env=dict(base, **updates), capture_output=True, text=True,
                                            timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, '')
                    self.assertIn('refusing to launch', result.stderr)
            (share / 'zaptux-package-check.py').write_text(
                'import os, ssl\n'
                'print(os.environ["SSL_CERT_FILE"])\n'
                'print(repr(os.environ["SSL_CERT_DIR"]))\n'
                'print(ssl.create_default_context().cert_store_stats()["x509"])\n')
            result = subprocess.run([str(launcher), '--package-check'], cwd=hostile, env=base,
                                    capture_output=True, text=True, timeout=15, check=True)
            selected, directory, count = result.stdout.splitlines()
            self.assertTrue(Path(selected).is_file())
            self.assertEqual(directory, "''")
            self.assertGreater(int(count), 0)
            host_bundles = ('/etc/ssl/certs/ca-certificates.crt', '/etc/pki/tls/certs/ca-bundle.crt',
                            '/etc/ssl/ca-bundle.pem', '/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem',
                            '/etc/ssl/cert.pem')
            for path in host_bundles:
                try:
                    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    context.load_verify_locations(cafile=path)
                except (OSError, ssl.SSLError):
                    continue
                if context.cert_store_stats()['x509']:
                    self.assertEqual(selected, path)
                    break
            self.assertFalse((root / 'executed').exists())


if __name__ == '__main__':
    unittest.main()
