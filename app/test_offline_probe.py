import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app import offline_probe
from channels import Channel
from virtual_tv.discovery import DiscoveryError


def channel(kind, source='https://example.test/secret'):
    return Channel(1, 'Test', kind, source)


class OfflineProbeTests(unittest.TestCase):
    def test_direct_mpv_is_silent_and_does_not_use_shell(self):
        for code, expected in ((0, True), (2, False), (1, None), (-9, None)):
            with self.subTest(code=code), patch.object(offline_probe.subprocess, 'run', return_value=SimpleNamespace(returncode=code)) as run:
                self.assertIs(offline_probe._check('url', '-secret'), expected)
                args, options = run.call_args
                self.assertEqual(args[0][-2:], ['--', '-secret'])
                self.assertIn('--vo=null', args[0])
                self.assertIn('--ao=null', args[0])
                self.assertEqual(options['stdout'], subprocess.DEVNULL)
                self.assertEqual(options['stderr'], subprocess.DEVNULL)
                self.assertFalse(options.get('shell', False))
        with patch.object(offline_probe.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertIsNone(offline_probe._check('file', '/missing'))

    def test_discovery_results_and_errors(self):
        for kind, source, method in (('directory', '/dir', 'directory'),
                                     ('playlist', 'https://youtube.com/playlist?list=PL', 'youtube'),
                                     ('url', 'https://youtube.com/watch?v=x&list=PL', 'youtube')):
            candidate = SimpleNamespace(source='candidate-secret')
            for result, playback, expected in (((candidate,), True, True),
                                                ((candidate,), False, None),
                                                ((candidate,), None, None),
                                                ((), True, False),
                                                (DiscoveryError('private'), True, None)):
                with (self.subTest(kind=kind, result=result, playback=playback),
                      patch.object(offline_probe, '_ProbeDiscovery') as service,
                      patch.object(offline_probe, '_play', return_value=playback) as play):
                    operation = AsyncMock(side_effect=result if isinstance(result, Exception) else None,
                                          return_value=result)
                    setattr(service.return_value, method, operation)
                    self.assertIs(offline_probe._check(kind, source), expected)
                    operation.assert_awaited_once_with(source)
                    if isinstance(result, tuple) and result:
                        play.assert_called_once_with(candidate.source)
                    else:
                        play.assert_not_called()

    def test_channel_resolves_uploads_and_preserves_collection_outcomes(self):
        source = 'https://www.youtube.com/@example'
        uploads = 'https://www.youtube.com/playlist?list=UUexample'
        candidate = SimpleNamespace(source='candidate')
        for kind in ('url', 'playlist'):
            for result, playback, expected in (((candidate,), True, True), ((candidate,), False, None),
                                                ((), True, False), (DiscoveryError('private'), True, None)):
                with (self.subTest(kind=kind, result=result, playback=playback),
                      patch.object(offline_probe, '_ProbeDiscovery') as service,
                      patch.object(offline_probe, '_play', return_value=playback) as play):
                    service.return_value.youtube_channel_playlist = AsyncMock(return_value=uploads)
                    service.return_value.youtube = AsyncMock(
                        side_effect=result if isinstance(result, Exception) else None, return_value=result)
                    self.assertIs(offline_probe._check(kind, source), expected)
                    service.return_value.youtube_channel_playlist.assert_awaited_once_with(source)
                    service.return_value.youtube.assert_awaited_once_with(uploads)
                    if isinstance(result, tuple) and result:
                        play.assert_called_once_with(candidate.source)
                    else:
                        play.assert_not_called()

    def test_channel_resolution_failure_is_inconclusive(self):
        with (patch.object(offline_probe, '_ProbeDiscovery') as service,
              patch.object(offline_probe, '_play') as play):
            service.return_value.youtube_channel_playlist = AsyncMock(side_effect=DiscoveryError('private'))
            service.return_value.youtube = AsyncMock()
            self.assertIsNone(offline_probe._check('url', 'https://youtube.com/@example'))
            service.return_value.youtube.assert_not_awaited()
            play.assert_not_called()

    def test_channel_live_url_is_played_directly(self):
        source = 'https://youtube.com/@example/live'
        with (patch.object(offline_probe, '_ProbeDiscovery') as service,
              patch.object(offline_probe, '_play', return_value=True) as play):
            self.assertIs(offline_probe._check('url', source), True)
            play.assert_called_once_with(source)
            service.assert_not_called()

    def test_collection_candidate_uses_silent_mpv_and_failed_candidate_is_inconclusive(self):
        candidate = SimpleNamespace(source='https://youtube.com/watch?v=video')
        for code, expected in ((0, True), (2, None), (1, None)):
            with (self.subTest(code=code), patch.object(offline_probe, '_ProbeDiscovery') as service,
                  patch.object(offline_probe.subprocess, 'run', return_value=SimpleNamespace(returncode=code)) as run):
                service.return_value.youtube = AsyncMock(return_value=(candidate,))
                self.assertIs(offline_probe._check('playlist', 'https://youtube.com/?list=PL'), expected)
                self.assertEqual(run.call_args.args[0][-2:], ['--', candidate.source])
                self.assertEqual(run.call_args.kwargs['stdout'], subprocess.DEVNULL)
                self.assertEqual(run.call_args.kwargs['stderr'], subprocess.DEVNULL)

    def test_unsupported_playlist_does_not_launch_tools(self):
        with patch.object(offline_probe.subprocess, 'run') as run:
            self.assertIsNone(offline_probe._check('playlist', 'https://example.test/list.m3u'))
            self.assertIsNone(offline_probe._check('playlist', 'https://youtube.com/?list='))
            run.assert_not_called()

    def test_metadata_subprocess_suppresses_stderr_and_stays_in_group(self):
        async def run():
            process = Mock(returncode=0)
            process.communicate = AsyncMock(return_value=(b'{"entries": []}', None))
            with patch('asyncio.create_subprocess_exec', new_callable=AsyncMock, return_value=process) as spawn:
                self.assertEqual(await offline_probe._ProbeDiscovery()._run('tool', 'secret'), {'entries': []})
                self.assertEqual(spawn.call_args.kwargs['stderr'], subprocess.DEVNULL)
                self.assertNotIn('start_new_session', spawn.call_args.kwargs)
        asyncio.run(run())

    def test_parent_passes_source_on_stdin_and_maps_results(self):
        for code, expected in ((0, True), (2, False), (1, None)):
            process = Mock(returncode=code)
            with patch.object(offline_probe.subprocess, 'Popen', return_value=process) as spawn:
                self.assertIs(offline_probe.probe(channel('file', '/secret'), timeout=3), expected)
                args, options = spawn.call_args
                self.assertNotIn('/secret', args[0])
                self.assertTrue(options['start_new_session'])
                self.assertEqual(options['stdout'], subprocess.DEVNULL)
                self.assertEqual(options['stderr'], subprocess.DEVNULL)
                self.assertIn(b'/secret', process.communicate.call_args.args[0])

    def test_timeout_kills_process_group(self):
        process = Mock(pid=123)
        process.communicate.side_effect = [subprocess.TimeoutExpired('worker', 1), (None, None)]
        with (patch.object(offline_probe.subprocess, 'Popen', return_value=process),
              patch.object(offline_probe.os, 'killpg') as kill,
              patch.object(offline_probe.time, 'monotonic', side_effect=[0, 0, 2])):
            self.assertIsNone(offline_probe.probe(channel('url'), timeout=1))
            kill.assert_called_once_with(123, offline_probe.signal.SIGKILL)
            self.assertEqual(process.communicate.call_count, 2)

    def test_cancel_before_start_and_after_completion(self):
        event = threading.Event()
        event.set()
        with patch.object(offline_probe.subprocess, 'Popen') as spawn:
            self.assertIsNone(offline_probe.probe(channel('url'), cancel_event=event))
            spawn.assert_not_called()
        event.clear()
        process = Mock(returncode=0)
        process.communicate.side_effect = lambda *args, **kwargs: event.set()
        with (patch.object(offline_probe.subprocess, 'Popen', return_value=process),
              patch.object(offline_probe.os, 'killpg')):
            self.assertIsNone(offline_probe.probe(channel('url'), cancel_event=event))

    def test_real_cancellation_terminates_process_group(self):
        event = threading.Event()
        spawned = threading.Event()
        children = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            process = real_popen([sys.executable, '-c', 'import time; time.sleep(10)'], **kwargs)
            children.append(process)
            spawned.set()
            return process
        result = []
        with patch.object(offline_probe.subprocess, 'Popen', side_effect=spawn):
            worker = threading.Thread(target=lambda: result.append(
                offline_probe.probe(channel('url'), timeout=5, cancel_event=event)))
            worker.start()
            try:
                self.assertTrue(spawned.wait(2))
                start = time.monotonic()
                event.set()
                worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertLess(time.monotonic() - start, 1)
                self.assertEqual(result, [None])
                self.assertIsNotNone(children[0].poll())
            finally:
                event.set()
                worker.join(3)

    def test_missing_mpv_is_inconclusive_even_with_worker(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'PATH': directory}):
            self.assertIsNone(offline_probe.probe(channel('file', '/missing'), timeout=5))

    @unittest.skipUnless(shutil.which('mpv'), 'mpv executable not installed')
    def test_real_mpv_direct_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'audio.wav')
            with wave.open(path, 'wb') as audio:
                audio.setparams((1, 2, 8000, 8000, 'NONE', 'not compressed'))
                audio.writeframes(b'\x00\x00' * 8000)
            self.assertIs(offline_probe.probe(channel('file', path), timeout=10), True)
            self.assertIs(offline_probe.probe(channel('file', path + '.missing'), timeout=10), False)

    def test_invalid_timeout(self):
        for timeout in (0, -1, float('inf'), float('nan'), True, '1'):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                offline_probe.probe(channel('url'), timeout)  # type: ignore[arg-type]

    def test_real_worker_and_timeout(self):
        self.assertIsNone(offline_probe.probe(channel('playlist'), timeout=5))
        # Exercise process-group cleanup with a real child that never finishes.
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            return real_popen([sys.executable, '-c', 'import time; time.sleep(10)'], **kwargs)
        start = time.monotonic()
        with patch.object(offline_probe.subprocess, 'Popen', side_effect=spawn):
            self.assertIsNone(offline_probe.probe(channel('url'), timeout=0.15))
        self.assertLess(time.monotonic() - start, 3)


if __name__ == '__main__':
    unittest.main()
