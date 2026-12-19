"""Exercise the worker's real libmpv TLS path with a private local CA."""
import ctypes.util
import http.server
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path


WORKER_DIR = Path(__file__).resolve().parent
CHILD = r'''
import sys, time
sys.path.insert(0, sys.argv[1])
from worker import Core
core = Core('null')
try:
    core.load(sys.argv[2], 1)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        event = core.poll_event()
        if event and event['id'] == 8:
            sys.exit(0)
        if event and event['id'] == 7:
            sys.exit(2)
        time.sleep(.01)
    sys.exit(3)
finally:
    core._destroy(core.handle)
'''


@unittest.skipUnless(shutil.which('openssl') and ctypes.util.find_library('mpv'),
                     'requires openssl and libmpv')
class WorkerTLSTests(unittest.TestCase):
    def test_trusted_untrusted_and_hostname_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('server', 'other'):
                subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                                '-keyout', str(root / (name + '.key')),
                                '-out', str(root / (name + '.pem')), '-days', '1',
                                '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            with wave.open(str(root / 'audio.wav'), 'wb') as audio:
                audio.setparams((1, 2, 8000, 8000, 'NONE', 'not compressed'))
                audio.writeframes(b'\0\0' * 8000)

            class Handler(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, directory=tmp, **kwargs)

                def log_message(self, format, *args):
                    pass

            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(root / 'server.pem', root / 'server.key')
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for host, ca, expected in (('localhost', 'server', 0),
                                           ('localhost', 'other', 2),
                                           ('127.0.0.1', 'server', 2)):
                    with self.subTest(host=host, ca=ca):
                        env = dict(os.environ, SSL_CERT_FILE=str(root / (ca + '.pem')))
                        env.pop('ZAPTUX_LIBMPV', None)
                        url = f'https://{host}:{server.server_port}/audio.wav'
                        result = subprocess.run([sys.executable, '-c', CHILD, str(WORKER_DIR), url],
                                                env=env, capture_output=True, timeout=15)
                        self.assertEqual(result.returncode, expected, result.stderr.decode(errors='replace'))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
