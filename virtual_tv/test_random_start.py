import asyncio
import random
import unittest
from unittest.mock import AsyncMock, Mock, patch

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
    async def test_timeout_and_user_cancellation_have_distinct_stage_outcomes(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                service = Discovery(timeout=0.02)
                events, entered = [], asyncio.Event()
                service.diagnostic_callback = lambda *event, events=events: events.append(event)

                async def blocked(*args, entered=entered, **kwargs):
                    entered.set()
                    await asyncio.sleep(10)

                service._run = AsyncMock(side_effect=blocked)
                task = asyncio.create_task(service.youtube_random_start(URL, random.Random()))
                await entered.wait()
                if cancel:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    with self.assertRaises(DiscoveryError):
                        await task
                self.assertEqual([(stage, outcome) for stage, outcome, _ in events],
                                 [('playlist_resolution', 'success'),
                                  ('first_page', 'cancelled' if cancel else 'timeout')])

    async def test_unavailable_candidate_is_not_success(self):
        service = Discovery()
        events = []
        service.diagnostic_callback = lambda *event: events.append(event)
        playlist(service, [{'title': '[Deleted video]'}, {'id': 'secret', 'duration': 1}])
        rng = Mock()
        rng.randrange.return_value = 0
        rng.random.return_value = 0
        await service.youtube_random_start(URL, rng)
        self.assertEqual([outcome for stage, outcome, _ in events if stage == 'video_metadata'],
                         ['unavailable', 'success'])
        self.assertNotIn('secret', str(events))

    async def test_distinct_asyncio_timeout_type_is_classified_and_wrapped(self):
        from virtual_tv.discovery import diagnostic_category
        class LegacyTimeout(Exception):
            pass
        service = Discovery()
        service._run = AsyncMock(side_effect=LegacyTimeout('private'))
        with patch('virtual_tv.discovery.asyncio.TimeoutError', LegacyTimeout):
            self.assertEqual(diagnostic_category(LegacyTimeout()), 'timeout')
            with self.assertRaises(DiscoveryError) as caught:
                await service.youtube_channel_playlist('https://youtube.com/@channel')
            self.assertEqual(diagnostic_category(caught.exception), 'timeout')

    async def test_visible_stages_use_fixed_private_categories(self):
        from virtual_tv.discovery import ExtractorFailure
        rng = Mock()
        rng.randrange.return_value = 0
        rng.random.return_value = 0.5
        for response, outcome in (({'playlist_count': 1, 'entries': [{'id': 'secret', 'duration': 2}]}, 'success'),
                                  ({'playlist_count': 'private'}, 'invalid_metadata'),
                                  (ExtractorFailure('https://secret/title'), 'extractor_failure')):
            with self.subTest(outcome=outcome):
                discovery = Discovery()
                events = []
                discovery.diagnostic_callback = lambda *event, events=events: events.append(event)
                discovery._run = AsyncMock(side_effect=response if isinstance(response, Exception) else None,
                                           return_value=response)
                if outcome == 'success':
                    await discovery.youtube_random_start(URL, rng)
                    self.assertEqual([event[0] for event in events],
                                                         ['playlist_resolution', 'first_page', 'video_metadata'])
                else:
                    with self.assertRaises(DiscoveryError):
                        await discovery.youtube_random_start(URL, rng)
                self.assertEqual(events[1][1], outcome)
                self.assertTrue(all(event[2] >= 0 for event in events))
                self.assertNotIn('secret', str(events))

    async def test_playlist_request_diagnostics_success_and_failure_are_private(self):
        secret = 'https://example.com/private-media-identifier'
        rng = Mock()
        rng.randrange.return_value = 0
        rng.random.return_value = 0.5
        for failed_request in (None, 1):
            with self.subTest(failed_request=failed_request):
                discovery = Discovery(yt_dlp=secret)
                calls = 0

                async def run(*args, failed_request=failed_request, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == failed_request:
                        raise DiscoveryError(secret)
                    return {'playlist_count': 1, 'entries': [{'id': 'private-media-identifier', 'duration': 10}]}

                discovery._run = AsyncMock(side_effect=run)
                with self.assertLogs('zaptux.audio', level='INFO') as captured:
                    if failed_request:
                        with self.assertRaises(DiscoveryError):
                            await discovery.youtube_random_start(URL, rng)
                    else:
                        await discovery.youtube_random_start(URL, rng)
                messages = '\n'.join(captured.output)
                self.assertIn('playlist batch started', messages)
                self.assertIn('playlist batch outcome=' + ('failure' if failed_request else 'success'), messages)
                self.assertIn('elapsed=', messages)
                for private in (URL, secret, 'private-media-identifier', 'youtube.com'):
                    self.assertNotIn(private, messages)

    async def test_playlist_request_diagnostics_timeout_and_cancellation(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                discovery = Discovery(timeout=0.05)
                started = asyncio.Event()
                cleaned = asyncio.Event()

                async def slow(*args, started=started, cleaned=cleaned, **kwargs):
                    started.set()
                    try:
                        await asyncio.sleep(10)
                    finally:
                        cleaned.set()

                discovery._run = AsyncMock(side_effect=slow)
                with self.assertLogs('zaptux.audio', level='INFO') as captured:
                    task = asyncio.create_task(discovery.youtube_random_start(URL, random.Random()))
                    await asyncio.wait_for(started.wait(), 1)
                    if cancel:
                        task.cancel()
                    with self.assertRaises(asyncio.CancelledError if cancel else DiscoveryError):
                        await task
                self.assertTrue(cleaned.is_set())
                messages = '\n'.join(captured.output)
                self.assertIn('playlist batch outcome=' + ('cancelled' if cancel else 'timeout') + ' elapsed=',
                              messages)
                self.assertEqual('random-start outcome=timeout' in messages, not cancel)
                self.assertNotIn(URL, messages)

    async def test_playlist_request_inner_timeout_is_reported(self):
        discovery = Discovery()
        discovery._run = AsyncMock(side_effect=TimeoutError('private stderr'))
        with self.assertLogs('zaptux.audio', level='INFO') as captured, self.assertRaisesRegex(DiscoveryError, 'timed out'):
            await discovery.youtube_random_start(URL, random.Random())
        messages = '\n'.join(captured.output)
        self.assertIn('playlist batch outcome=timeout elapsed=', messages)
        self.assertIn('random-start outcome=timeout', messages)
        self.assertNotIn('private stderr', messages)

    async def test_random_index_and_offset(self):
        discovery = Discovery()
        calls = playlist(discovery, [
            {'id': str(i), 'playlist_index': i, 'duration': i * 10}
            for i in range(1, 4)])
        rng = Mock()
        rng.randrange.return_value = 2
        rng.random.return_value = 0.25
        result = await discovery.youtube_random_start(URL, rng)
        self.assertEqual((result.playlist_count, result.index, result.offset), (3, 3, 7.5))
        self.assertEqual(result.media.playlist_index, 3)
        self.assertEqual(result.media.source, 'https://www.youtube.com/watch?v=3')
        rng.randrange.assert_called_once_with(0, 3)
        rng.random.assert_called_once_with()
        self.assertEqual(calls, ['1:16'])
        self.assertIsNone(discovery.cached_youtube(URL))

    async def test_skips_unavailable_without_replacement(self):
        discovery = Discovery()
        calls = playlist(discovery, [{'id': 'a', 'duration': 8},
                                     {'title': '[Deleted video]'},
                                     {'title': '[Private video]'}])
        rng = Mock()
        rng.randrange.side_effect = [1, 1, 0]
        rng.random.return_value = 0.5
        result = await discovery.youtube_random_start(URL, rng)
        self.assertEqual((result.index, result.offset), (1, 4))
        self.assertEqual(calls, ['1:16'])
        self.assertEqual(rng.randrange.call_count, 3)
        rng.random.assert_called_once_with()

    async def test_all_unavailable_is_bounded(self):
        discovery = Discovery()
        calls = playlist(discovery, [{'title': '[Private video]'}] * 20)
        rng = Mock()
        rng.randrange.return_value = 0
        with self.assertRaisesRegex(DiscoveryError, 'no available videos'):
            await discovery.youtube_random_start(URL, rng)
        self.assertEqual(calls, ['1:16'])
        self.assertEqual(rng.randrange.call_count, 16)
        rng.random.assert_not_called()

    async def test_invalid_batch_and_count(self):
        for response in [
            {'playlist_count': 0, 'entries': []},
            {'playlist_count': 2, 'entries': [{}]},
            {'playlist_count': 2, 'entries': [{'playlist_index': 2}, {'playlist_index': 1}]},
        ]:
            with self.subTest(response=response):
                discovery = Discovery()
                discovery._run = AsyncMock(return_value=response)
                rng = Mock()
                rng.randrange.return_value = 1
                with self.assertRaises(DiscoveryError):
                    await discovery.youtube_random_start(URL, rng)

    async def test_first_page_preserves_total_count_and_index(self):
        for count in (1, 15, 16, 17, 100):
            with self.subTest(count=count):
                discovery = Discovery()
                calls = playlist(discovery, [
                    {'id': str(i), 'playlist_index': i, 'duration': 10}
                    for i in range(1, count + 1)])
                rng = Mock()
                rng.randrange.return_value = min(count, 16) - 1
                rng.random.return_value = 0.9
                result = await discovery.youtube_random_start(URL, rng)
                self.assertEqual((result.playlist_count, result.index, result.media.playlist_index),
                                 (count, min(count, 16), min(count, 16)))
                self.assertEqual(result.offset, 9)
                self.assertEqual(calls, ['1:16'])
                self.assertIsNone(discovery.cached_youtube(URL))

    async def test_untrustworthy_page_counts_and_indices_fail(self):
        entry = {'id': 'a', 'duration': 1}
        responses = [
            {'entries': [entry]},
            {'playlist_count': None, 'entries': [entry]},
            {'playlist_count': True, 'entries': [entry]},
            {'playlist_count': 1, 'entries': [entry, entry]},
            {'playlist_count': 17, 'entries': [entry] * 15},
            {'playlist_count': 15, 'entries': [entry] * 16},
            {'playlist_count': 16, 'entries': [entry] * 15 + [{'id': 'a', 'duration': 1, 'playlist_index': 17}]},
            {'playlist_count': 1, 'entries': [None]},
        ]
        for response in responses:
            with self.subTest(response=response):
                discovery = Discovery()
                discovery._run = AsyncMock(return_value=response)
                with self.assertRaises(DiscoveryError):
                    await discovery.youtube_random_start(URL, random.Random(1))

    async def test_per_video_unavailable_and_extractor_failure(self):
        from virtual_tv.discovery import _UnavailableVideo

        for failure in (_UnavailableVideo('private'), DiscoveryError('extractor failure')):
            with self.subTest(failure=type(failure).__name__):
                discovery = Discovery()
                discovery._run = AsyncMock(side_effect=[
                    {'playlist_count': 2, 'entries': [{'id': 'a'}, {'id': 'b', 'duration': 4}]},
                    failure,
                ])
                rng = Mock()
                rng.randrange.return_value = 0
                rng.random.return_value = 0.5
                if isinstance(failure, _UnavailableVideo):
                    result = await discovery.youtube_random_start(URL, rng)
                    self.assertEqual((result.playlist_count, result.index, result.offset), (2, 2, 2))
                else:
                    with self.assertRaisesRegex(DiscoveryError, 'extractor failure'):
                        await discovery.youtube_random_start(URL, rng)
                    rng.random.assert_not_called()

    async def test_per_video_lookup_timeout_and_cancellation(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                discovery = Discovery(timeout=0.03)
                started, cleaned = asyncio.Event(), asyncio.Event()

                async def run(*args, started=started, cleaned=cleaned, **kwargs):
                    if '--flat-playlist' in args:
                        return {'playlist_count': 1, 'entries': [{'id': 'a'}]}
                    started.set()
                    try:
                        await asyncio.sleep(10)
                    finally:
                        cleaned.set()

                discovery._run = AsyncMock(side_effect=run)
                task = asyncio.create_task(discovery.youtube_random_start(URL, random.Random()))
                await asyncio.wait_for(started.wait(), 1)
                if cancel:
                    task.cancel()
                with self.assertRaises(asyncio.CancelledError if cancel else DiscoveryError):
                    await task
                self.assertTrue(cleaned.is_set())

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
