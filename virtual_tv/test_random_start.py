import asyncio
import random
import unittest
from unittest.mock import AsyncMock, Mock

from virtual_tv import Discovery, DiscoveryError

URL = 'https://youtube.com/watch?v=x&list=PL'


def playlist(discovery, entries):
    calls = []

    async def run(*args, **kwargs):
        selection = args[args.index('--playlist-items') + 1]
        calls.append(selection)
        bounds = [int(value) for value in selection.split(':')]
        return {'playlist_count': len(entries), 'entries': entries[bounds[0] - 1:bounds[-1]]}

    discovery._run = AsyncMock(side_effect=run)
    return calls


class YouTubeItemsTests(unittest.IsolatedAsyncioTestCase):
    async def test_order_duplicates_unavailable_and_bounded_ranges(self):
        discovery = Discovery()
        entries = [{'id': str(i), 'playlist_index': i, 'duration': i} for i in range(1, 23)]
        entries[2] = {'title': '[Deleted video]', 'playlist_index': 3}
        calls = playlist(discovery, entries)
        indices = [22, 3, 1, 3, *range(4, 21), 2]
        result = await discovery.youtube_items(URL, indices, 22)
        self.assertEqual([index for index, _ in result], indices)
        for index, media in result:
            if index == 3:
                self.assertIsNone(media)
            else:
                self.assertEqual(media.playlist_index, index)
                self.assertEqual(media.duration, index)
        self.assertEqual(calls, ['1:16', '17:20', '22'])
        self.assertIsNone(discovery.cached_youtube(URL))

    async def test_invalid_inputs_and_empty_request(self):
        discovery = Discovery()
        discovery._run = AsyncMock()
        for count in (True, 0, -1, 1.5, None):
            with self.subTest(count=count), self.assertRaises(DiscoveryError):
                await discovery.youtube_items(URL, [], count)
        for index in (True, 0, -1, 4, 1.5, '1'):
            with self.subTest(index=index), self.assertRaises(DiscoveryError):
                await discovery.youtube_items(URL, [index], 3)
        self.assertEqual(await discovery.youtube_items(URL, [], 3), ())
        discovery._run.assert_not_awaited()

    async def test_count_and_metadata_errors(self):
        for response in (
            {'playlist_count': 4, 'entries': [{'id': 'a', 'duration': 1}]},
            {'playlist_count': 3, 'entries': [{'id': 'a', 'duration': 1, 'playlist_index': 2}]},
            {'playlist_count': 3, 'entries': [{}]},
        ):
            with self.subTest(response=response):
                discovery = Discovery()
                discovery._run = AsyncMock(return_value=response)
                with self.assertRaises(DiscoveryError):
                    await discovery.youtube_items(URL, [1], 3)

    async def test_timeout_and_cancellation(self):
        discovery = Discovery(timeout=0.01)
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def slow(*args, **kwargs):
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.set()

        discovery._run = AsyncMock(side_effect=slow)
        with self.assertRaisesRegex(DiscoveryError, 'timed out'):
            await discovery.youtube_items(URL, [1], 1)
        self.assertTrue(cancelled.is_set())
        started.clear()
        cancelled.clear()
        task = asyncio.create_task(discovery.youtube_items(URL, [1], 1))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(cancelled.is_set())


class RandomStartTests(unittest.IsolatedAsyncioTestCase):
    async def test_random_index_and_offset(self):
        discovery = Discovery()
        calls = playlist(discovery, [
            {'id': str(i), 'playlist_index': i, 'duration': i * 10}
            for i in range(1, 4)])
        rng = Mock()
        rng.randrange.return_value = 3
        rng.random.return_value = 0.25
        result = await discovery.youtube_random_start(URL, rng)
        self.assertEqual((result.playlist_count, result.index, result.offset), (3, 3, 7.5))
        self.assertEqual(result.media.playlist_index, 3)
        self.assertEqual(result.media.source, 'https://www.youtube.com/watch?v=3')
        rng.randrange.assert_called_once_with(1, 4)
        rng.random.assert_called_once_with()
        self.assertEqual(calls, ['1', '3'])
        self.assertIsNone(discovery.cached_youtube(URL))

    async def test_skips_unavailable_and_wraps(self):
        discovery = Discovery()
        calls = playlist(discovery, [{'id': 'a', 'duration': 8},
                                     {'title': '[Deleted video]'},
                                     {'title': '[Private video]'}])
        rng = Mock()
        rng.randrange.return_value = 2
        rng.random.return_value = 0.5
        result = await discovery.youtube_random_start(URL, rng)
        self.assertEqual((result.index, result.offset), (1, 4))
        self.assertEqual(calls, ['1', '2:3', '1'])
        rng.randrange.assert_called_once_with(1, 4)
        rng.random.assert_called_once_with()

    async def test_all_unavailable_is_bounded(self):
        discovery = Discovery()
        calls = playlist(discovery, [{'title': '[Private video]'}] * 20)
        rng = Mock()
        rng.randrange.return_value = 18
        with self.assertRaisesRegex(DiscoveryError, 'no available videos'):
            await discovery.youtube_random_start(URL, rng)
        self.assertEqual(calls, ['1', '18:20', '1:16', '17'])
        rng.random.assert_not_called()

    async def test_invalid_batch_and_count(self):
        for responses in [
            [{'playlist_count': 0, 'entries': []}],
            [{'playlist_count': 2, 'entries': [{}]},
             {'playlist_count': 2, 'entries': [{'playlist_index': 2}, {'playlist_index': 1}]}],
        ]:
            with self.subTest(responses=responses):
                discovery = Discovery()
                discovery._run = AsyncMock(side_effect=responses)
                rng = Mock()
                rng.randrange.return_value = 1
                with self.assertRaises(DiscoveryError):
                    await discovery.youtube_random_start(URL, rng)

    async def test_seeded_rng_and_cancellation(self):
        discovery = Discovery()
        playlist(discovery, [{'id': 'a', 'duration': 10}])
        result = await discovery.youtube_random_start(URL, random.Random(42))
        self.assertGreaterEqual(result.offset, 0)
        self.assertLess(result.offset, result.media.duration)
        started = asyncio.Event()

        async def slow(*args, **kwargs):
            started.set()
            await asyncio.sleep(10)

        discovery._run = AsyncMock(side_effect=slow)
        task = asyncio.create_task(discovery.youtube_random_start(URL, random.Random()))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
