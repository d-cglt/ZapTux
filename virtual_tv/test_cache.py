import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from virtual_tv.cache import CacheError, DiskCache
from virtual_tv.discovery import Media


class DiskCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'nested' / 'cache.json'
        self.cache = DiskCache(self.path, ttl=10)
        self.media = (Media('/video', 'Title', 2.5), Media('/video', 'Title', 2.5))

    async def test_roundtrip_stale_refresh_and_clear(self):
        self.assertIsNone(await self.cache.load('directory:test'))
        with patch('virtual_tv.cache.time.time', return_value=100):
            await self.cache.store('directory:test', self.media)
        other = DiskCache(self.path, ttl=10)
        with patch('virtual_tv.cache.time.time', return_value=111):
            cached = await other.load('directory:test')
            assert cached is not None
            self.assertEqual(cached.media, self.media)
            self.assertEqual(cached.age, 11)
            self.assertTrue(cached.stale)
            await other.store('directory:test', ())
            fresh = await other.load('directory:test')
            assert fresh is not None
            self.assertEqual(fresh.media, ())
            self.assertEqual(fresh.age, 0)
            self.assertFalse(fresh.stale)
        await other.clear()
        self.assertIsNone(await other.load('directory:test'))

    async def test_playlist_indices_roundtrip_and_legacy_entries(self):
        media = (Media('https://example.test/video', 'Repeated', 2, 1),
                 Media('https://example.test/video', 'Repeated', 2, 3),
                 Media('/local', 'Local', 4))
        await self.cache.store('playlist', media)
        cached = await self.cache.load('playlist')
        assert cached is not None
        self.assertEqual(cached.media, media)

        self.path.parent.mkdir(exist_ok=True)
        legacy = {'version': 1, 'entries': {self.cache._key('legacy'): {
            'stored_at': 1, 'media': [
                {'source': '/old', 'title': 'Old', 'duration': 1},
                {'source': '/null', 'title': 'Null', 'duration': 2, 'playlist_index': None}]}}}
        self.path.write_text(json.dumps(legacy))
        cached = await self.cache.load('legacy')
        assert cached is not None
        self.assertEqual(cached.media, (Media('/old', 'Old', 1), Media('/null', 'Null', 2)))
        await self.cache.store('other', media)
        cached = await self.cache.load('legacy')
        assert cached is not None
        self.assertIsNone(cached.media[0].playlist_index)

    async def test_invalid_playlist_indices_preserve_cache(self):
        await self.cache.store('key', self.media)
        original = self.path.read_bytes()
        for index in (True, False, 0, -1, 1.5, '1', [], {}):
            entry = {'source': 'x', 'title': 'y', 'duration': 1, 'playlist_index': index}
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    await self.cache.store('key', [entry])
                self.assertEqual(self.path.read_bytes(), original)
                data = json.loads(original)
                data['entries'][self.cache._key('key')]['media'] = [entry]
                raw = json.dumps(data).encode()
                self.path.write_bytes(raw)
                with self.assertRaises(CacheError):
                    await self.cache.load('key')
                with self.assertRaises(CacheError):
                    await self.cache.store('other', ())
                self.assertEqual(self.path.read_bytes(), raw)
                self.path.write_bytes(original)

    async def test_sync_and_async_interfaces_share_validation_and_entries(self):
        self.cache.store_sync('key', self.media)
        cached = await self.cache.load('key')
        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached.media, self.media)
        await self.cache.store('key', ())
        cached = self.cache.load_sync('key')
        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached.media, ())
        with self.assertRaises(ValueError):
            self.cache.load_sync('')
        with self.assertRaises(TypeError):
            self.cache.store_sync('key', 'invalid')
        self.cache.clear_sync()
        self.assertIsNone(await self.cache.load('key'))

    async def test_corruption_and_unknown_version_are_preserved(self):
        self.path.parent.mkdir()
        for raw in (b'{broken', b'{"version":2,"entries":{}}',
                    b'{"version":1,"entries":{"bad":{}}}', b'\xff'):
            self.path.write_bytes(raw)
            for operation in (self.cache.load('key'), self.cache.store('key', self.media)):
                with self.assertRaises(CacheError):
                    await operation
                self.assertEqual(self.path.read_bytes(), raw)
        await self.cache.clear()
        await self.cache.store('key', self.media)
        cached = await self.cache.load('key')
        assert cached is not None
        self.assertEqual(cached.media, self.media)

    async def test_bounded_eviction_and_oversized_entry_preserves_old_data(self):
        cache = DiskCache(self.path, max_entries=2, max_bytes=500)
        for index in range(3):
            with patch('virtual_tv.cache.time.time', return_value=100 + index):
                await cache.store(str(index), self.media)
        self.assertIsNone(await cache.load('0'))
        self.assertIsNotNone(await cache.load('1'))
        before = self.path.read_bytes()
        with self.assertRaises(CacheError):
            await cache.store('large', (Media('x' * 1000, 'large', 1),))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertLessEqual(len(before), 500)

    async def test_atomic_failure_retains_original_and_removes_temp(self):
        await self.cache.store('key', self.media)
        before = self.path.read_bytes()
        with (patch('virtual_tv.cache.os.replace', side_effect=OSError('secret')),
              self.assertRaisesRegex(CacheError, '^Cannot write cache$')):
            await self.cache.store('key', ())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    async def test_invalid_media_and_invalid_file_are_rejected(self):
        with self.assertRaises(TypeError):
            await self.cache.store('key', 'not a media tuple')
        for media in ((Media('x', 'y', float('nan')),), (Media('', 'y', 1),),
                      (Media('x', 'y', True),)):
            with self.assertRaises(ValueError):
                await self.cache.store('key', media)
        self.path.parent.mkdir()
        entry = {'stored_at': 1, 'media': [{'source': 'x', 'title': 'y', 'duration': -1}]}
        raw = json.dumps({'version': 1, 'entries': {'a' * 64: entry}}).encode()
        self.path.write_bytes(raw)
        with self.assertRaises(CacheError):
            await self.cache.load('key')
        self.assertEqual(self.path.read_bytes(), raw)

    async def test_concurrent_operations_and_worker_thread(self):
        main_thread = threading.get_ident()
        original = self.cache._read
        threads = []

        def read():
            threads.append(threading.get_ident())
            return original()

        with patch.object(self.cache, '_read', side_effect=read):
            await asyncio.gather(*(self.cache.store(str(i), self.media) for i in range(10)))
            results = await asyncio.gather(*(self.cache.load(str(i)) for i in range(10)))
        self.assertTrue(all(result is not None and result.media == self.media for result in results))
        self.assertTrue(threads and all(thread != main_thread for thread in threads))

    async def test_cancelled_store_finishes_and_executor_thread_exits(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original = self.cache.store_sync
        threads = []

        def store(key, media):
            threads.append(threading.current_thread())
            entered.set()
            try:
                if not release.wait(5):
                    raise TimeoutError('store was not released')
                original(key, media)
            finally:
                finished.set()

        with patch.object(self.cache, 'store_sync', side_effect=store):
            task = asyncio.create_task(self.cache.store('key', self.media))
            try:
                for _ in range(500):
                    if entered.is_set():
                        break
                    await asyncio.sleep(0.01)
                self.assertTrue(entered.is_set())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                release.set()
            for _ in range(500):
                if finished.is_set() and not threads[0].is_alive():
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(finished.is_set())
            self.assertFalse(threads[0].is_alive())
        cached = await self.cache.load('key')
        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached.media, self.media)

    async def test_reject_oversized_file_without_modifying_it(self):
        self.path.parent.mkdir()
        raw = b'x' * (self.cache.max_bytes + 1)
        self.path.write_bytes(raw)
        with self.assertRaises(CacheError):
            await self.cache.load('key')
        with self.assertRaises(CacheError):
            await self.cache.store('key', ())
        self.assertEqual(self.path.read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
