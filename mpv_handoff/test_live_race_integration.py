"""Real widget live-race handoffs with gated, entirely local media."""

import ctypes.util
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtWidgets import QApplication

from mpv_handoff import video


@unittest.skipUnless(sys.platform == 'linux' and hasattr(os, 'waitid'), 'requires Linux process groups')
class LiveRaceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg or not (os.environ.get('ZAPTUX_LIBMPV') or ctypes.util.find_library('mpv')):
            raise unittest.SkipTest('requires ffmpeg and libmpv')
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        cls.old_media = root / 'old.mkv'
        cls.stream_media = root / 'stream.ts'
        subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                        'testsrc2=size=96x64:rate=15:duration=20', '-c:v', 'ffv1',
                        str(cls.old_media)], check=True, timeout=30)
        subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                        'testsrc2=size=96x64:rate=15:duration=5', '-c:v', 'mpeg2video',
                        '-f', 'mpegts', str(cls.stream_media)], check=True, timeout=30)
        cls.data = cls.stream_media.read_bytes()
        cls.site = root / 'site'
        package = cls.site / 'streamlink'
        package.mkdir(parents=True)
        (package / '__init__.py').write_text('''
import os
import time
from pathlib import Path

class Streamlink:
    def streams(self, source):
        Path(os.environ['RACE_PRODUCER_PID']).write_text(str(os.getpid()))
        return {'best': Stream()}

class Stream:
    def open(self):
        self.file = open(os.environ['RACE_MEDIA'], 'rb')
        return self

    def read(self, size):
        deadline = time.monotonic() + 15
        while not Path(os.environ['RACE_GATE']).exists():
            if time.monotonic() >= deadline:
                return b''
            time.sleep(.01)
        data = self.file.read(size)
        if not data:
            self.file.seek(0)
            data = self.file.read(size)
        return data

    def close(self):
        self.file.close()
''')

    def setUp(self):
        self.case_tmp = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.addCleanup(self.case_tmp.cleanup)
        root = Path(self.case_tmp.name)
        self.fifo = root / 'direct.fifo'
        os.mkfifo(self.fifo)
        self.gate = root / 'gate'
        self.marker = root / 'producer.pid'
        env = mock.patch.dict(os.environ, {
            'ZAPTUX_STREAMLINK_SITE': str(self.site), 'RACE_MEDIA': str(self.stream_media),
            'RACE_GATE': str(self.gate), 'RACE_PRODUCER_PID': str(self.marker),
        })
        env.start()
        self.addCleanup(env.stop)
        self.players = []
        players = self.players
        real_player = video.Player

        class ObservedPlayer(real_player):
            def __init__(self, *args, **kwargs):
                self.transport = kwargs.get('transport', 'direct')
                self.observed_events = []
                super().__init__(*args, **kwargs)
                players.append(self)

            def events(self):
                for event in super().events():
                    self.observed_events.append(event['kind'])
                    yield event

        player_patch = mock.patch.object(video, 'Player', ObservedPlayer)
        player_patch.start()
        self.addCleanup(player_patch.stop)
        self.widget = video.VideoWidget(audio='null', max_processes=3, frame_size=(96, 64))
        self.addCleanup(self.cleanup_widget)
        self.writer_stop = threading.Event()
        self.writer = None

    def wait(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        self.fail(f'timed out: status={self.widget.status}, phase={self.widget.phase}, '
                  f'events={[(p.transport, p.observed_events[-10:]) for p in self.players]}')

    def cleanup_widget(self):
        self.writer_stop.set()
        if self.writer is not None:
            self.writer.join(timeout=2)
            self.assertFalse(self.writer.is_alive(), 'FIFO writer did not terminate')
        self.widget.shutdown()
        self.wait(lambda: self.widget._shutdown_emitted, timeout=8)
        self.widget.deleteLater()

    def start_direct_media(self):
        def write_fifo():
            fd = None
            try:
                while not self.writer_stop.is_set():
                    if fd is None:
                        try:
                            fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
                        except OSError:
                            self.writer_stop.wait(.01)
                            continue
                    for offset in range(0, len(self.data), 4096):
                        chunk = memoryview(self.data)[offset:offset + 4096]
                        while chunk and not self.writer_stop.is_set():
                            try:
                                chunk = chunk[os.write(fd, chunk):]
                            except BlockingIOError:
                                self.writer_stop.wait(.01)
                            except BrokenPipeError:
                                return
            finally:
                if fd is not None:
                    os.close(fd)
        self.writer = threading.Thread(target=write_fifo, daemon=True)
        self.writer.start()

    def start_race(self):
        self.widget.load_file(str(self.old_media), timeout=10, loop=True)
        self.wait(lambda: self.widget.status[0] == 'loaded')
        old = self.widget.current
        assert old is not None
        hashes = set()
        def old_frame(image):
            if self.widget.current is old:
                hashes.add(hashlib.sha256(bytes(image.constBits())).digest())
        self.widget.frame_changed.connect(old_frame)
        self.widget.load_live_race(str(self.fifo), timeout=12)
        self.wait(lambda: len(self.widget.race_players) == 2 and self.marker.exists())
        candidates = {name: entry[0] for name, entry in self.widget.race_players.items()}
        self.assertEqual(set(candidates), {'direct', 'streamlink'})
        self.assertEqual(len({p.process.pid for p in [old, *candidates.values()]}), 3)
        producer_pid = int(self.marker.read_text())
        self.assertEqual(os.getpgid(producer_pid), candidates['streamlink'].process.pid)
        self.wait(lambda: len(hashes) >= 2)
        self.assertIs(self.widget.current, old)
        self.assertFalse(old.retiring)
        self.assertEqual(old.mute, 'no')
        self.assertTrue(all(not p.has_frame for p in candidates.values()))
        return old, candidates, producer_pid

    def assert_cleaned(self, players, producer_pid):
        self.wait(lambda: not self.widget.retired and all(p.process.returncode is not None for p in players), timeout=8)
        def producer_gone():
            try:
                state = Path(f'/proc/{producer_pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
            except FileNotFoundError:
                return True
            return state in ('Z', 'X')
        self.wait(producer_gone, timeout=5)
        for player in players:
            self.assertTrue(player.memory.closed)
            self.assertEqual(player.socket.fileno(), -1)

    def test_each_real_candidate_can_win_and_stop_cleans_up(self):
        for winner_name in ('direct', 'streamlink'):
            with self.subTest(winner=winner_name):
                if winner_name == 'streamlink':
                    self.marker.unlink(missing_ok=True)
                    self.gate.unlink(missing_ok=True)
                    self.writer_stop.clear()
                    self.writer = None
                old, candidates, producer_pid = self.start_race()
                if winner_name == 'direct':
                    self.start_direct_media()
                else:
                    self.gate.touch()
                winner = candidates[winner_name]
                loser = candidates['streamlink' if winner_name == 'direct' else 'direct']
                self.wait(lambda winner=winner: self.widget.current is winner and self.widget.status[0] == 'loaded', timeout=12)
                self.assertTrue(winner.loaded and winner.has_frame)
                loaded_index = winner.observed_events.index('loaded')
                self.assertIn('frame', winner.observed_events[loaded_index + 1:])
                self.assertFalse(loser.has_frame)
                self.assertTrue(old.retiring and loser.retiring)
                self.assertEqual(winner.mute, 'no')
                self.widget.stop()
                self.assertIsNone(self.widget.current)
                self.assert_cleaned([old, *candidates.values()], producer_pid)
                self.writer_stop.set()
                if self.writer is not None:
                    self.writer.join(timeout=2)
                    self.assertFalse(self.writer.is_alive())

    def test_shutdown_during_blocked_race_cleans_all_workers(self):
        old, candidates, producer_pid = self.start_race()
        self.widget.shutdown()
        self.wait(lambda: self.widget._shutdown_emitted, timeout=8)
        self.assertIsNone(self.widget.current)
        self.assertFalse(self.widget.race_players)
        self.assert_cleaned([old, *candidates.values()], producer_pid)


if __name__ == '__main__':
    unittest.main()
