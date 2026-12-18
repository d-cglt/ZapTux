import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from mpv_handoff.streamlink_producer import Producer

FAKE = '''
import os, subprocess, sys, time
class Streamlink:
    def streams(self, url):
        print('diagnostic should not enter the media pipe')
        if url == 'fail':
            raise RuntimeError('secret source failure')
        if url.startswith('descendant:'):
            child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
            open(url.split(':', 1)[1], 'w').write(str(child.pid))
            return {'best': Stream(True)}
        if url == 'qualities':
            return {name: Quality(name) for name in ('best', '600p30', '600p60', '840p', '1080p60', '720p_extra')}
        if url == 'unrecognized':
            return {'best': Quality('best'), '720p60_alt': Quality('wrong')}
        if url == 'blocked':
            return {'best': Stream(True)}
        return {'best': Stream(False)}
class Quality:
    def __init__(self, name): self.name = name
    def open(self): return self
    def read(self, size):
        if hasattr(self, 'done'): return b''
        self.done = True
        return self.name.encode()
    def close(self): pass
class Stream:
    def __init__(self, blocked): self.blocked = blocked
    def open(self): return self
    def read(self, size):
        if self.blocked:
            return b'x' * size
        if hasattr(self, 'done'): return b''
        self.done = True
        return b'\\x00\\xffmedia\\n'
    def close(self): pass
'''


class ProducerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.bin = root / 'bin'
        self.bin.mkdir()
        (self.bin / 'python3').symlink_to(sys.executable)
        cli = self.bin / 'streamlink'
        cli.write_text('#!/bin/sh\nexit 99\n')
        cli.chmod(0o755)
        site = root / 'lib/streamlink-site/streamlink'
        site.mkdir(parents=True)
        (site / '__init__.py').write_text(FAKE)
        self.env = mock.patch.dict(os.environ, {'PATH': str(self.bin)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def start(self, url):
        producer = Producer.start(url)
        self.addCleanup(producer.cancel)
        return producer

    def test_binary_output_eof_and_reap(self):
        producer = self.start('secret://source?token=private')
        self.assertEqual(producer.stream.read(), b'\x00\xffmedia\n')
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if Path(f'/proc/{producer._process.pid}/stat').read_text().split(') ')[1].startswith('Z'):
                break
            time.sleep(0.01)
        self.assertTrue(producer.cancel())
        self.assertEqual(producer.returncode, 0)
        self.assertTrue(producer.cancel())

    def test_failure_is_silent_and_nonzero(self):
        producer = self.start('fail')
        self.assertEqual(producer.stream.read(), b'')
        self.assertTrue(producer.cancel())
        self.assertNotEqual(producer.returncode, 0)

    def test_blocked_pipe_cancel_and_no_source_in_process_arguments(self):
        source = 'blocked'
        producer = self.start(source)
        cmdline = Path(f'/proc/{producer._process.pid}/cmdline').read_bytes().split(b'\0')
        self.assertNotIn(source.encode(), cmdline)
        start = time.monotonic()
        self.assertTrue(producer.cancel(timeout=1))
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertIsNotNone(producer.returncode)

    def test_cancel_kills_same_group_descendant(self):
        pidfile = Path(self.tmp.name) / 'pid'
        producer = self.start('descendant:' + str(pidfile))
        deadline = time.monotonic() + 2
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(pidfile.exists())
        pid = int(pidfile.read_text())
        self.assertTrue(producer.cancel())
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                state = Path(f'/proc/{pid}/stat').read_text().split(') ')[1][0]
            except FileNotFoundError:
                break
            if state == 'Z':
                break
            time.sleep(0.01)
        else:
            self.fail('descendant remained alive')

    def test_explicit_development_stage_without_packaged_cli(self):
        site = self.bin.parent / 'lib/streamlink-site'
        with mock.patch.dict(os.environ, {'ZAPTUX_STREAMLINK_SITE': str(site), 'PATH': ''}):
            producer = self.start('source')
            self.assertEqual(producer.stream.read(), b'\x00\xffmedia\n')
            self.assertTrue(producer.cancel())
        with (mock.patch.dict(os.environ, {'ZAPTUX_STREAMLINK_SITE': str(site / 'missing')}),
              self.assertRaisesRegex(OSError, 'development stage')):
            Producer.start('source')

    def test_quality_selection_in_child(self):
        for height, expected in ((0, b'best'), (720, b'600p60'),
                                 (1080, b'1080p60'), (480, b'600p60'),
                                 (1440, b'1080p60')):
            with self.subTest(height=height):
                producer = Producer.start('qualities', max_height=height)
                self.addCleanup(producer.cancel)
                self.assertEqual(producer.stream.read(), expected)
                self.assertTrue(producer.cancel())
        producer = Producer.start('unrecognized', max_height=720)
        self.addCleanup(producer.cancel)
        self.assertEqual(producer.stream.read(), b'best')
        self.assertTrue(producer.cancel())

    def test_worker_owned_stop_preserves_group_and_pipe(self):
        producer = Producer.start('blocked', worker_owned=True)
        self.addCleanup(producer.stream.close)
        self.addCleanup(producer.stop_worker)
        self.assertEqual(os.getpgid(producer._process.pid), os.getpgrp())
        with self.assertRaises(RuntimeError):
            producer.cancel()
        self.assertTrue(producer.stop_worker())
        self.assertIsNotNone(producer.returncode)
        self.assertFalse(producer.stream.closed)
        self.assertTrue(producer.stop_worker())

    def test_worker_stop_timeout_retry_and_exited_child(self):
        producer = Producer.start('blocked', worker_owned=True)
        self.addCleanup(producer.stream.close)
        self.addCleanup(producer.stop_worker)
        with mock.patch.object(producer._process, 'wait', side_effect=subprocess.TimeoutExpired('child', 0)):
            self.assertFalse(producer.stop_worker(timeout=0))
        self.assertFalse(producer.stream.closed)
        self.assertTrue(producer.stop_worker())
        producer = Producer.start('fail', worker_owned=True)
        self.addCleanup(producer.stream.close)
        self.addCleanup(producer.stop_worker)
        self.assertEqual(producer.stream.read(), b'')
        self.assertTrue(producer.stop_worker())
        self.assertNotEqual(producer.returncode, 0)
        self.assertFalse(producer.stream.closed)

    def test_ownership_height_and_timeout_validation(self):
        for value in (True, False, -1, 361, 720.0, '720', None, []):
            with self.subTest(height=value), self.assertRaises(ValueError):
                Producer.start('source', max_height=value)
        for value in (0, 1, None, 'true'):
            with self.subTest(worker_owned=value), self.assertRaises(ValueError):
                Producer.start('source', worker_owned=value)
        producer = self.start('blocked')
        with self.assertRaises(RuntimeError):
            producer.stop_worker()
        worker = Producer.start('blocked', worker_owned=True)
        self.addCleanup(worker.stream.close)
        self.addCleanup(worker.stop_worker)
        for timeout in (-1, float('inf'), float('nan')):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    producer.cancel(timeout)
                with self.assertRaises(ValueError):
                    worker.stop_worker(timeout)

    def test_bad_input_and_missing_runtime(self):
        for value in ('', 'x' * 4097, 'a\0b', '\ud800'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Producer.start(value)
        with self.assertRaises(TypeError):
            Producer.start(None)
        (self.bin / 'python3').unlink()
        with self.assertRaises(OSError):
            Producer.start('source')

    def test_unreaped_timeout_can_be_retried(self):
        producer = self.start('blocked')
        with mock.patch.object(producer._process, 'wait', side_effect=subprocess.TimeoutExpired('child', 0)):
            self.assertFalse(producer.cancel(timeout=0))
        self.assertTrue(producer.cancel())


if __name__ == '__main__':
    unittest.main()
