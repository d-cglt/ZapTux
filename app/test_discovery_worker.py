import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt

from app.discovery_worker import DiscoveryCache, DiscoveryWorker
from channels import Channel
from virtual_tv.discovery import Discovery, DiscoveryError, Media, YouTubeStart


class DiscoveryWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'private' / 'metadata.json'
        self.cache = DiscoveryCache(self.path)
        self.channel = Channel(1, 'Directory', 'directory', '/dir')
        self.media = (Media('/dir/a.mp4', 'a', 10),)

    def run_worker(self, channel=None, kind='directory'):
        worker = DiscoveryWorker(1, channel or self.channel, kind, self.cache)
        results, refreshes, progress = [], [], []
        worker.result.connect(lambda *args: results.append(args))
        worker.refreshed.connect(lambda *args: refreshes.append(args))
        worker.progress.connect(lambda *args: progress.append(args))
        worker.run()
        return results, refreshes, progress

    def test_real_disk_roundtrip_stale_refresh_and_failure(self):
        async def success(source):
            return self.media
        async def failure(source):
            raise DiscoveryError('failed')
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = success
            self.assertEqual(self.run_worker()[0][0][1], self.media)
            self.assertTrue(self.path.exists())
            if os.name == 'posix':
                self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(self.path.stat().st_mode & 0o077, 0)
            self.cache = DiscoveryCache(self.path)
            self.assertEqual(self.run_worker()[0][0][1], self.media)
            self.assertEqual(service.return_value.directory.call_count, 1)
            self.cache.disk.ttl = 0
            service.return_value.directory.side_effect = failure
            results, refreshes, _ = self.run_worker()
            self.assertEqual(results[0][1], self.media)
            self.assertEqual(refreshes, [])
            service.return_value.directory.side_effect = lambda source: success(source)
            results, refreshes, _ = self.run_worker()
            self.assertEqual(results[0][1], self.media)
            self.assertEqual(refreshes[0][1], self.media)

    def test_forced_directory_refresh_bypasses_fresh_cache(self):
        async def original(source):
            return self.media
        updated = (Media('/dir/new.mp4', 'new', 20),)
        async def replacement(source):
            return updated
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = original
            self.run_worker()
            service.return_value.directory.side_effect = replacement
            worker = DiscoveryWorker(2, self.channel, 'directory', self.cache, force_refresh=True)
            results = []
            worker.result.connect(lambda *args: results.append(args))
            worker.run()
        self.assertEqual(results, [(2, updated, None)])

    def test_real_youtube_progress(self):
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        async def run(service, *args, **kwargs):
            return {'entries': [{'id': 'a', 'title': 'A', 'duration': 10},
                                {'title': '[Private video]'}]}
        with patch.object(Discovery, '_run', run):
            results, _, progress = self.run_worker(channel, 'youtube')
        self.assertEqual(progress, [(1, 0, 2), (1, 1, 2), (1, 2, 2)])
        self.assertEqual(results[0][1][0].title, 'A')

    def test_cold_preview_concurrent_and_advisory(self):
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        async def scenario(fail=False):
            started, release = asyncio.Event(), asyncio.Event()
            previews, results, progress = [], [], []
            worker = DiscoveryWorker(7, channel, 'youtube', self.cache)
            worker.preview.connect(lambda *args: previews.append(args))
            worker.result.connect(lambda *args: results.append(args))
            worker.progress.connect(lambda *args: progress.append(args))
            async def full(source, progress):
                progress(0, 1)
                await started.wait()
                await release.wait()
                progress(1, 1)
                return self.media
            start = YouTubeStart(3, 2, self.media[0], 83)
            async def preview(source, rng):
                self.assertEqual(source, channel.source)
                self.assertTrue(callable(rng.random))
                started.set()
                if fail:
                    raise DiscoveryError('advisory')
                return start
            with patch('app.discovery_worker.Discovery') as service:
                service.return_value.youtube.side_effect = full
                service.return_value.youtube_random_start.side_effect = preview
                task = asyncio.create_task(worker._discover())
                await asyncio.wait_for(started.wait(), 2)
                await asyncio.sleep(0)
                if fail:
                    self.assertEqual(previews, [])
                else:
                    self.assertEqual(previews[0][:3], (7, self.media[0], 83))
                    self.assertIsInstance(previews[0][3], float)
                release.set()
                await asyncio.wait_for(task, 2)
            self.assertEqual(results, [(7, self.media, None)])
            self.assertEqual(progress, [(7, 0, 1), (7, 1, 1)])
        asyncio.run(scenario())
        self.path.unlink()
        asyncio.run(scenario(True))

    def test_preview_cancelled_on_full_completion_or_switch(self):
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        async def scenario(switch):
            started, cleaned = asyncio.Event(), asyncio.Event()
            previews = []
            worker = DiscoveryWorker(9, channel, 'youtube', self.cache)
            worker.preview.connect(lambda *args: previews.append(args))
            async def full(source, progress):
                await started.wait()
                if switch:
                    worker.cancel()
                    await asyncio.sleep(10)
                return self.media
            async def preview(source, now):
                started.set()
                try:
                    await asyncio.sleep(10)
                finally:
                    cleaned.set()
            with patch('app.discovery_worker.Discovery') as service:
                service.return_value.youtube.side_effect = full
                service.return_value.youtube_random_start.side_effect = preview
                await asyncio.wait_for(worker._discover(), 2)
            self.assertTrue(cleaned.is_set())
            self.assertEqual(previews, [])
        asyncio.run(scenario(True))
        asyncio.run(scenario(False))

    def test_cached_youtube_does_not_probe(self):
        channel = Channel(2, 'List', 'playlist', 'https://youtube.com/?list=PL')
        async def full(source, progress):
            return self.media
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.youtube.side_effect = full
            self.run_worker(channel, 'youtube')
            service.return_value.youtube_random_start.reset_mock()
            self.run_worker(channel, 'youtube')
            service.return_value.youtube_random_start.assert_not_called()
            self.cache.disk.ttl = 0
            self.run_worker(channel, 'youtube')
            service.return_value.youtube_random_start.assert_not_called()

    def test_real_directory_discovery_receives_directory_path(self):
        folder = Path(self.temp.name) / 'videos'
        folder.mkdir()
        video = folder / 'clip.mp4'
        video.touch()
        channel = Channel(3, 'Local', 'directory', str(folder))
        seen = []
        async def run(service, *args, **kwargs):
            seen.append(args[-1])
            return {'streams': [{'codec_type': 'video'}], 'format': {'duration': '12'}}
        with patch.object(Discovery, '_run', run):
            results, _, progress = self.run_worker(channel)
        self.assertEqual(seen, [str(video)])
        self.assertEqual(results[0][1], (Media(str(video), 'clip.mp4', 12),))
        self.assertEqual(progress, [])

    def test_cancelled_and_invalid_progress(self):
        worker = DiscoveryWorker(7, self.channel, 'directory', self.cache)
        progress, results = [], []
        worker.progress.connect(lambda *args: progress.append(args))
        worker.result.connect(lambda *args: results.append(args))
        for counts in ((0, 300), (120, 300), (300, 300), (-1, 3), (4, 3), (0, 0), (True, 3)):
            worker.report_progress(*counts)
        worker.cancel()
        worker.report_progress(1, 3)
        asyncio.run(worker._discover())
        self.assertEqual(progress, [(7, 0, 300), (7, 120, 300), (7, 300, 300)])
        self.assertEqual(results, [])

    def test_old_sequence_cannot_overwrite_new(self):
        key = 'directory:/dir'
        old, new = self.cache.begin(key), self.cache.begin(key)
        async def run():
            await self.cache.store(key, new, self.media)
            await self.cache.store(key, old, ())
            return await self.cache.load(key)
        cached = asyncio.run(run())
        self.assertIsNotNone(cached)
        if cached is None:
            self.fail('expected a cached result')
        self.assertEqual(cached.media, self.media)

    def test_worker_runs_discovery_off_caller_thread_and_cleans_up(self):
        caller = threading.get_ident()
        observed, results = [], []
        async def directory(source):
            observed.append((threading.get_ident(), asyncio.get_running_loop()))
            return self.media
        worker = DiscoveryWorker(1, self.channel, 'directory', self.cache)
        worker.result.connect(lambda *args: results.append(args), Qt.ConnectionType.DirectConnection)
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = directory
            worker.start()
            self.assertTrue(worker.wait(5000))
        self.assertEqual(results[0][1], self.media)
        self.assertNotEqual(observed[0][0], caller)
        self.assertTrue(observed[0][1].is_closed())
        self.assertIsNone(worker._loop)
        self.assertIsNone(worker._task)

    def test_worker_runs_without_asyncio_runner(self):
        caller = threading.get_ident()
        observed, results = [], []

        async def directory(source):
            observed.append((threading.get_ident(), asyncio.get_running_loop(), source))
            return self.media

        worker = DiscoveryWorker(1, self.channel, 'directory', self.cache)
        worker.result.connect(lambda *args: results.append(args), Qt.ConnectionType.DirectConnection)
        with patch.dict(asyncio.__dict__), patch('app.discovery_worker.Discovery') as service:
            asyncio.__dict__.pop('Runner', None)
            service.return_value.directory.side_effect = directory
            worker.start()
            self.assertTrue(worker.wait(5000))
        self.assertEqual(results, [(1, self.media, None)])
        self.assertEqual(len(observed), 1)
        self.assertNotEqual(observed[0][0], caller)
        self.assertTrue(observed[0][1].is_closed())
        self.assertEqual(observed[0][2], self.channel.source)
        self.assertIsNone(worker._loop)
        self.assertIsNone(worker._task)

    def test_disk_operations_share_executor_off_worker_thread(self):
        operations, discovery_threads = [], []
        original = self.cache._operation

        def operation(*args):
            operations.append((args[0], threading.current_thread()))
            return original(*args)

        async def directory(source):
            discovery_threads.append(threading.current_thread())
            return self.media

        worker = DiscoveryWorker(1, self.channel, 'directory', self.cache)
        with (patch.object(self.cache, '_operation', side_effect=operation),
              patch('app.discovery_worker.Discovery') as service):
            service.return_value.directory.side_effect = directory
            worker.start()
            self.assertTrue(worker.wait(5000))
        self.assertEqual([name for name, _ in operations], ['load', 'store'])
        self.assertIs(operations[0][1], operations[1][1])
        self.assertIsNot(operations[0][1], discovery_threads[0])
        self.assertIsNot(operations[0][1], threading.current_thread())

    def test_cancel_during_disk_load_does_not_emit_or_wait_for_disk(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        results = []
        original = self.cache._operation
        def operation(*args):
            entered.set()
            try:
                if not release.wait(5):
                    raise TimeoutError('load was not released')
                return original(*args)
            finally:
                finished.set()
        worker = DiscoveryWorker(1, self.channel, 'directory', self.cache)
        worker.result.connect(lambda *args: results.append(args), Qt.ConnectionType.DirectConnection)
        with patch.object(self.cache, '_operation', side_effect=operation):
            try:
                worker.start()
                self.assertTrue(entered.wait(5))
                worker.cancel()
                self.assertTrue(worker.wait(2000))
                self.assertEqual(results, [])
            finally:
                release.set()
                self.assertTrue(finished.wait(5))
                worker.wait(5000)

    def test_corrupt_cache_does_not_prevent_discovery(self):
        self.path.parent.mkdir()
        self.path.write_text('broken')
        async def success(source):
            return self.media
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = success
            self.assertEqual(self.run_worker()[0][0][1], self.media)
        self.assertEqual(self.path.read_text(), 'broken')


if __name__ == '__main__':
    unittest.main()
