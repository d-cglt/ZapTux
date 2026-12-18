"""Real worker/Streamlink pipe integration with entirely local fake inputs."""

import ctypes.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from mpv_handoff.video import Player


def wait_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def stopped(pid):
    try:
        state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
    except FileNotFoundError:
        return True
    return state in ('Z', 'X')


@unittest.skipUnless(sys.platform == 'linux' and hasattr(os, 'waitid'), 'requires Linux process groups')
class StreamlinkWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg or not (os.environ.get('ZAPTUX_LIBMPV') or ctypes.util.find_library('mpv')):
            raise unittest.SkipTest('requires ffmpeg and libmpv')
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        cls.fixture = root / 'fixture.ts'
        subprocess.run([
            ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
            '-f', 'lavfi', '-i', 'testsrc2=size=64x48:rate=15',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000',
            '-t', '4', '-c:v', 'mpeg2video', '-c:a', 'mp2', '-f', 'mpegts', str(cls.fixture),
        ], check=True, timeout=20)
        cls.bin = root / 'usr/bin'
        cls.bin.mkdir(parents=True)
        (cls.bin / 'python3').symlink_to(sys.executable)
        cli = cls.bin / 'streamlink'
        cli.write_text('#!/bin/sh\nexit 99\n')
        cli.chmod(0o755)
        site = root / 'usr/lib/streamlink-site/streamlink'
        site.mkdir(parents=True)
        cls.marker = root / 'producer.pid'
        (site / '__init__.py').write_text(
            f'FIXTURE_PATH = {str(cls.fixture)!r}\nMARKER_PATH = {str(cls.marker)!r}\n' + '''
import os
import time
from pathlib import Path

FIXTURE = Path(FIXTURE_PATH)
MARKER = Path(MARKER_PATH)

class Streamlink:
    def streams(self, source):
        MARKER.write_text(str(os.getpid()))
        if source == 'fail':
            raise RuntimeError('synthetic failure')
        if source not in ('source', 'blocked'):
            raise ValueError('unexpected source')
        return {'best': Stream(source)}

class Stream:
    def __init__(self, source):
        self.source = source

    def open(self):
        if self.source == 'source':
            self.file = FIXTURE.open('rb')
        return self

    def read(self, size):
        if self.source == 'blocked':
            time.sleep(60)
            return b''
        data = self.file.read(size)
        if not data:
            self.file.seek(0)
            data = self.file.read(size)
        return data

    def close(self):
        if self.source == 'source':
            self.file.close()
''')

    def setUp(self):
        self.marker.unlink(missing_ok=True)
        path = mock.patch.dict(os.environ, {'PATH': str(self.bin) + os.pathsep + os.environ.get('PATH', '')})
        path.start()
        self.addCleanup(path.stop)

    def start_player(self, source):
        player = Player(source, 'null', frame_size=(64, 48), transport='streamlink')
        self.addCleanup(self.cleanup_player, player)
        return player

    def cleanup_player(self, player):
        if getattr(player, '_test_reaped', False):
            return
        player.retire()
        self.assertTrue(wait_until(player.reap, timeout=5), 'player could not be retired and reaped')

    def producer_pid(self, player):
        self.assertTrue(wait_until(lambda: self.marker.exists() and self.marker.stat().st_size > 0),
                        'producer did not start')
        pid = int(self.marker.read_text())
        self.assertNotEqual(player.process.pid, os.getpgrp())
        self.assertEqual(os.getpgid(player.process.pid), player.process.pid)
        self.assertEqual(os.getpgid(pid), player.process.pid)
        return pid

    def test_local_stream_loads_frame_and_retires_producer(self):
        player = self.start_player('source')
        pid = self.producer_pid(player)
        events = []
        loaded = False
        frame_after_loaded = False

        def ready():
            nonlocal loaded, frame_after_loaded
            for event in player.events():
                events.append(event)
                if event['kind'] == 'loaded':
                    loaded = True
                    self.assertTrue(event.get('audio_codec'), event)
                elif event['kind'] == 'frame' and loaded:
                    frame_after_loaded = True
                elif event['kind'] == 'error':
                    self.fail(f'worker failed during playback: {event}')
            return loaded and frame_after_loaded

        self.assertTrue(wait_until(ready, timeout=10), f'no loaded/frame sequence: {events}')
        image = player.frame()
        self.assertIsNotNone(image)
        assert image is not None
        self.assertEqual((image.width(), image.height()), (64, 48))
        self.assertFalse(stopped(pid))
        player.retire()
        self.assertTrue(wait_until(player.reap), 'player did not reap')
        self._mark_reaped(player)
        self.assertTrue(wait_until(lambda: stopped(pid)), 'producer survived retirement')

    def _mark_reaped(self, player):
        player._test_reaped = True

    def test_producer_failure_reports_error(self):
        player = self.start_player('fail')
        events = []

        def failed():
            events.extend(player.events())
            return any(event['kind'] == 'error' for event in events)

        self.assertTrue(wait_until(failed, timeout=10), f'no error event: {events}')
        self.assertFalse(any(event['kind'] == 'loaded' for event in events))

    def test_retirement_stops_blocked_producer(self):
        player = self.start_player('blocked')
        pid = self.producer_pid(player)
        self.assertFalse(stopped(pid))
        player.retire()
        self.assertTrue(wait_until(player.reap), 'blocked player did not reap')
        self._mark_reaped(player)
        self.assertTrue(wait_until(lambda: stopped(pid)), 'blocked producer survived retirement')


if __name__ == '__main__':
    unittest.main()
