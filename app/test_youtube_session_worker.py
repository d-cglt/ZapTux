import asyncio
import copy
import threading
import unittest
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import FrozenInstanceError
from random import Random
from typing import NoReturn
from unittest.mock import patch

from PySide6.QtCore import Qt

from app.youtube_session_worker import (
    ResolvedItems,
    YouTubeSessionCursor,
    YouTubeSessionWorker,
)
from channels import Channel
from virtual_tv.discovery import DiscoveryError, Media, PlaylistChanged, YouTubeStart


class FakeDiscovery:
    youtube_random_start: Callable[[str, Random], Awaitable[YouTubeStart]]
    youtube_items: Callable[[str, Iterable[int], int], Awaitable[tuple[tuple[int, Media | None], ...]]]
    youtube_channel_playlist: Callable[[str], Awaitable[str]]
    youtube_snapshot: Callable[[str], Awaitable[tuple[str | None, ...]]]

    def __init__(self, start, items, events):
        self.start = start
        self.items: dict[int, Media | None] = items
        self.events = events
        self.youtube_random_start = self._youtube_random_start
        self.youtube_items = self._youtube_items
        self.requests = []

    async def _youtube_random_start(self, source, rng):
        self.events.append('random')
        return self.start

    async def _youtube_items(self, source, indices, expected_count):
        self.events.append('fetch')
        self.requests.append(tuple(indices))
        return tuple((i, self.items[i]) for i in indices)


class YouTubeSessionWorkerTests(unittest.TestCase):
    def setUp(self):
        self.channel = Channel(1, 'YouTube', 'playlist', 'https://youtube.com/?list=PL')
        self.media = {i: Media(str(i), str(i), 3600, i) for i in range(1, 5)}
        self.events = []
        self.service = FakeDiscovery(YouTubeStart(4, 2, self.media[2], 1800),
                                     self.media, self.events)

    def run_worker(self, channel=None, cursor=None, anchor=None):
        worker = YouTubeSessionWorker(9, channel or self.channel, cursor, anchor)
        starts, batches, failures = [], [], []
        worker.session_started.connect(lambda *args: (self.events.append('started'), starts.append(args)))
        worker.batch.connect(lambda *args: (self.events.append('batch'), batches.append(args)))
        worker.failed.connect(lambda *args: failures.append(args))
        with patch('app.youtube_session_worker.Discovery', return_value=self.service), \
             patch('app.youtube_session_worker.time.monotonic', return_value=100):
            worker.run()
        return starts, batches, failures

    def test_start_timeout_has_one_worker_event_per_attempt(self):
        from virtual_tv.discovery import Discovery
        service = Discovery(timeout=0.01)

        async def blocked(*args, **kwargs):
            await asyncio.sleep(10)

        service._run = blocked
        worker = YouTubeSessionWorker(9, self.channel)
        with patch('app.youtube_session_worker.Discovery', return_value=service):
            worker.run()
        events = [(stage, outcome) for stage, outcome, _ in worker.take_diagnostics()]
        self.assertEqual(events.count(('startup', 'timeout')), 3)
        self.assertEqual(events.count(('first_page', 'timeout')), 3)
        self.assertNotIn(('first_page', 'cancelled'), events)

    def test_start_retry_stages_are_fixed_and_bounded(self):
        from virtual_tv.discovery import ExtractorFailure
        worker = YouTubeSessionWorker(9, self.channel)
        attempts = 0

        async def start(source, rng):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ExtractorFailure('https://secret/title')
            return self.service.start

        self.service.youtube_random_start = start
        with patch('app.youtube_session_worker.Discovery', return_value=self.service):
            worker.run()
        events = worker.take_diagnostics()
        self.assertEqual([(stage, outcome) for stage, outcome, _ in events],
                         [('startup', 'extractor_failure'), ('startup', 'success')])
        self.assertNotIn('secret', str(events))
        self.assertEqual(worker.take_diagnostics(), ())

    def test_start_then_ordered_rolling_coverage_and_resume(self):
        starts, batches, failures = self.run_worker()
        self.assertFalse(failures)
        self.assertEqual(self.events, ['random', 'started', 'fetch', 'batch',
                                       'fetch', 'batch', 'fetch', 'batch'])
        self.assertEqual(starts[0][:3], (9, self.service.start, 100))
        initial = starts[0][3]
        self.assertEqual(initial.order, (2, 3, 4, 1))
        self.assertEqual(initial.scheduled_duration, 1800)
        self.assertEqual([len(batch) for _, batch, _ in batches], [1, 1, 1])
        self.assertEqual([m.playlist_index for _, batch, _ in batches for m in batch], [3, 4, 1])
        cursor = batches[-1][2]
        self.assertGreaterEqual(cursor.scheduled_duration, 10800)
        self.assertEqual(dict(initial.resolved), {2: self.media[2]})
        self.assertEqual(copy.deepcopy(cursor), cursor)
        with self.assertRaises(FrozenInstanceError):
            cursor.count = 5
        starts2, batches2, failures2 = self.run_worker(cursor=cursor, anchor=-4000)
        self.assertFalse(starts2 or failures2)
        self.assertGreaterEqual(batches2[-1][2].scheduled_duration, 14900)
        self.assertEqual(self.service.requests, [(3,), (4,), (1,), (2,)])

    def test_channel_resolves_uploads_for_start_and_resume(self):
        channel = Channel(1, 'GOG', 'url', 'https://www.youtube.com/@gog')
        uploads = 'https://www.youtube.com/playlist?list=UUNeU-ameY0dcKiltExqvhIw'
        calls = []
        async def resolve(source):
            calls.append(('resolve', source))
            return uploads
        async def start(source, rng):
            calls.append(('start', source))
            return self.service.start
        async def items(source, indices, count):
            calls.append(('items', source))
            return tuple((i, self.media[i]) for i in indices)
        self.service.youtube_channel_playlist = resolve
        self.service.youtube_random_start = start
        self.service.youtube_items = items
        starts, batches, failures = self.run_worker(channel)
        self.assertFalse(failures)
        self.assertEqual(calls[0], ('resolve', channel.source))
        self.assertTrue(all(source == uploads for _, source in calls[1:]))
        calls.clear()
        _, _, failures = self.run_worker(channel, cursor=batches[-1][2], anchor=-4000)
        self.assertFalse(failures)
        self.assertEqual(calls[0], ('resolve', channel.source))
        self.assertTrue(all(source == uploads for _, source in calls[1:]))
        self.assertTrue(starts)

    def test_channel_resolution_retries_on_start_and_resume_and_exhausts(self):
        channel = Channel(1, 'GOG', 'url', 'https://www.youtube.com/@gog')
        uploads = 'https://youtube.com/playlist?list=UUexample'
        calls = []
        async def resolve(source):
            calls.append(source)
            if len(calls) < 3:
                raise DiscoveryError('transient')
            return uploads
        self.service.youtube_channel_playlist = resolve
        starts, batches, failures = self.run_worker(channel)
        self.assertTrue(starts and batches)
        self.assertFalse(failures)
        self.assertEqual(calls, [channel.source] * 3)
        calls.clear()
        _, batches2, failures = self.run_worker(channel, cursor=batches[-1][2], anchor=-4000)
        self.assertTrue(batches2)
        self.assertFalse(failures)
        self.assertEqual(calls, [channel.source] * 3)
        async def fail(source):
            calls.append(source)
            raise DiscoveryError('private channel details')
        calls.clear()
        self.service.youtube_channel_playlist = fail
        starts, batches, failures = self.run_worker(channel)
        self.assertFalse(starts or batches)
        self.assertEqual(failures, [(9, 'Unable to prepare YouTube session')])
        self.assertEqual(calls, [channel.source] * 3)

    def test_elapsed_time_extends_coverage_during_resolution(self):
        async def fetch(source, indices, expected_count):
            clock[0] += 2000
            return tuple((i, self.media[i]) for i in indices)
        self.service.youtube_items = fetch
        clock = [100]
        worker = YouTubeSessionWorker(9, self.channel)
        batches, failures = [], []
        worker.batch.connect(lambda *args: batches.append(args))
        worker.failed.connect(lambda *args: failures.append(args))
        with patch('app.youtube_session_worker.Discovery', return_value=self.service), \
             patch('app.youtube_session_worker.time.monotonic', side_effect=lambda: clock[0]):
            worker.run()
        self.assertFalse(failures)
        self.assertGreaterEqual(batches[-1][2].scheduled_duration, 10800 + clock[0] - 100)

    def test_shuffle_order_is_fixed_and_rotated(self):
        channel = Channel(1, 'YouTube', 'playlist', self.channel.source, shuffle=True)
        class Rng:
            def shuffle(self, order):
                order.reverse()
        with patch('app.youtube_session_worker.random.Random', return_value=Rng()):
            starts, batches, failures = self.run_worker(channel)
        self.assertFalse(failures)
        self.assertEqual(starts[0][3].order, (2, 1, 4, 3))
        self.assertEqual([m.playlist_index for _, batch, _ in batches for m in batch], [1, 4, 3])

    def test_wrap_unavailable_and_cache(self):
        self.service.start = YouTubeStart(2, 1, self.media[1], 0)
        self.service.items = {1: self.media[1], 2: None}
        starts, batches, failures = self.run_worker()
        self.assertFalse(failures)
        self.assertEqual([m.playlist_index for _, batch, _ in batches for m in batch], [1, 1])
        self.assertEqual(self.service.requests, [(2,)])
        self.assertEqual([batch for _, batch, _ in batches], [(), (self.media[1],), (), (self.media[1],)])
        self.assertIsNone(batches[0][2].resolved[2])
        self.assertEqual(batches[0][2].next_position, 0)
        self.assertIsNone(batches[-1][2].resolved[2])
        self.assertNotIn(2, starts[0][3].resolved)

    def test_all_unavailable_resume_and_occurrence_limit(self):
        cursor = YouTubeSessionCursor(2, (1, 2), 0, ResolvedItems(((1, None), (2, None))), 0)
        self.service.items = {1: None, 2: None}
        _, _, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertEqual(failures[0][1], 'Unable to prepare YouTube session')
        short = Media('x', 'x', 0.00001, 1)
        cursor = YouTubeSessionCursor(1, (1,), 0, ResolvedItems(((1, short),)), 0)
        self.service.items = {1: short}
        with patch('app.youtube_session_worker.MAX_OCCURRENCES', 3):
            _, _, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertEqual(failures[0][1], 'Unable to prepare YouTube session')

    def test_changed_playlist_reconciles_identity_and_defers_unknown_entries(self):
        old = YouTubeSessionCursor(4, (1, 2, 3, 4), 1,
                                   ResolvedItems(((1, self.media[1]), (2, self.media[2]),
                                                  (3, self.media[3]))), 3600)
        new = ('4', '3', '1')
        async def changed(source, indices, count):
            raise PlaylistChanged()
        async def snapshot(source):
            return new
        self.service.youtube_items = changed
        self.service.youtube_snapshot = snapshot
        starts, batches, failures = self.run_worker(cursor=old, anchor=100)
        self.assertFalse(starts or failures)
        self.assertEqual(batches[0][1], ())
        self.assertEqual(batches[0][2].order, (2, 3))
        self.assertEqual(set(batches[0][2].resolved), {2, 3})
        self.assertEqual([m.source for _, batch, _ in batches for m in batch], ['3', '1'])
        self.assertEqual(batches[0][2].scheduled_duration, 3600)

    def test_recovered_cursor_keeps_additions_out_across_wraps_and_resume(self):
        cursor = YouTubeSessionCursor(2, (1, 2), 0,
                                      ResolvedItems(((1, self.media[1]),)), 0)
        async def changed(*args):
            raise PlaylistChanged()
        async def snapshot(source):
            return ('new', '1', 'unresolved-old')
        self.service.youtube_items = changed
        self.service.youtube_snapshot = snapshot
        _, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(failures)
        recovered = batches[-1][2]
        self.assertEqual(recovered.count, 3)
        self.assertEqual(recovered.order, (2,))
        self.assertEqual([m.source for _, batch, _ in batches for m in batch], ['1'] * 3)
        async def probe(source, indices, count):
            self.assertEqual((indices, count), ((2,), 3))
            return ((2, Media('new', 'new', 3600, 2)),)
        self.service.youtube_items = probe
        _, batches, failures = self.run_worker(cursor=recovered, anchor=-3500)
        self.assertFalse(failures)
        self.assertEqual([m.source for _, batch, _ in batches for m in batch], ['1'])
        self.assertEqual(batches[-1][2].order, (2,))

    def test_recovery_retries_snapshot_and_preserves_duplicate_occurrences(self):
        duplicate = Media('same', 'same', 3600, 1)
        cursor = YouTubeSessionCursor(3, (1, 2, 3), 0,
                                      ResolvedItems(((1, duplicate), (2, duplicate))), 0)
        calls = []
        async def changed(*args):
            raise PlaylistChanged()
        async def snapshot(source):
            calls.append(source)
            if len(calls) == 1:
                raise DiscoveryError('transient snapshot failure')
            return ('4', 'same', 'same', '3')
        self.service.youtube_items = changed
        self.service.youtube_snapshot = snapshot
        _, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(failures)
        self.assertEqual(len(calls), 2)
        self.assertEqual(batches[0][2].order, (2, 3))
        self.assertEqual([m.source for _, batch, _ in batches for m in batch], ['same', 'same', 'same'])

    def test_recovery_skips_unavailable_and_fails_if_no_known_survive(self):
        cursor = YouTubeSessionCursor(3, (1, 2, 3), 0,
                                      ResolvedItems(((1, self.media[1]), (2, self.media[2]),
                                                     (3, None))), 0)
        async def changed(*args):
            raise PlaylistChanged()
        async def mixed(source):
            return (None, '2', 'new', None)
        self.service.youtube_items = changed
        self.service.youtube_snapshot = mixed
        _, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(failures)
        self.assertEqual(batches[0][2].order, (2,))
        self.assertEqual([m.source for _, batch, _ in batches for m in batch], ['2'] * 3)
        async def unavailable(source):
            return (None, None, 'new', None)
        self.service.youtube_snapshot = unavailable
        _, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(batches)
        self.assertEqual(failures, [(9, 'Unable to prepare YouTube session')])

    def test_resume_probe_discards_cached_video_if_now_unavailable(self):
        cursor = YouTubeSessionCursor(2, (1, 2), 0,
                                      ResolvedItems(((1, self.media[1]), (2, self.media[2]))), 3600)
        self.service.items = {1: None, 2: self.media[2]}
        _, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(failures)
        self.assertIsNone(batches[0][2].resolved[1])
        self.assertEqual([m.source for _, batch, _ in batches for m in batch], ['2', '2'])

    def test_recovery_retries_are_bounded_and_do_not_restart_playback(self):
        cursor = YouTubeSessionCursor(4, (1, 2, 3, 4), 0, ResolvedItems(), 0)
        calls = []
        async def changed(*args):
            raise PlaylistChanged()
        async def snapshot(source):
            calls.append(source)
            raise PlaylistChanged()
        self.service.youtube_items = changed
        self.service.youtube_snapshot = snapshot
        starts, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(starts or batches)
        self.assertEqual(len(calls), 3)
        self.assertEqual(failures, [(9, 'Unable to prepare YouTube session')])

    def test_recovery_with_no_known_survivors_fails_closed(self):
        cursor = YouTubeSessionCursor(2, (1, 2), 0,
                                      ResolvedItems(((1, self.media[1]),)), 3600)
        async def changed(*args):
            raise PlaylistChanged()
        async def snapshot(source):
            return ('new', 'unknown', 'another')
        self.service.youtube_items = changed
        self.service.youtube_snapshot = snapshot
        starts, batches, failures = self.run_worker(cursor=cursor, anchor=100)
        self.assertFalse(starts or batches)
        self.assertEqual(failures, [(9, 'Unable to prepare YouTube session')])

    def test_discovery_errors_get_three_total_attempts(self):
        calls = []
        async def fail(*args):
            calls.append(1)
            raise DiscoveryError('transient')
        self.service.youtube_random_start = fail
        self.assertEqual(self.run_worker()[2], [(9, 'Unable to prepare YouTube session')])
        self.assertEqual(len(calls), 3)
        calls.clear()
        cursor = YouTubeSessionCursor(4, (1, 2, 3, 4), 0, ResolvedItems(), 0)
        self.service.youtube_items = fail
        self.assertEqual(self.run_worker(cursor=cursor, anchor=100)[2],
                         [(9, 'Unable to prepare YouTube session')])
        self.assertEqual(len(calls), 3)
        calls.clear()
        async def changed(*args):
            raise PlaylistChanged()
        self.service.youtube_items = changed
        self.service.youtube_snapshot = fail
        self.assertEqual(self.run_worker(cursor=cursor, anchor=100)[2],
                         [(9, 'Unable to prepare YouTube session')])
        self.assertEqual(len(calls), 3)

    def test_recovery_retries_initial_start(self):
        calls = []
        async def start(source, rng):
            calls.append(1)
            if len(calls) < 3:
                raise PlaylistChanged()
            return self.service.start
        self.service.youtube_random_start = start
        starts, _, failures = self.run_worker()
        self.assertEqual(len(calls), 3)
        self.assertTrue(starts)
        self.assertFalse(failures)

    def test_failure_does_not_expose_exception_details(self):
        async def fail(source, rng):
            raise RuntimeError('private https://example.com/secret')
        self.service.youtube_random_start = fail
        starts, batches, failures = self.run_worker()
        self.assertFalse(starts or batches)
        self.assertEqual(failures, [(9, 'Unable to prepare YouTube session')])

    def test_cancel_inflight_and_before_start(self):
        async def scenario():
            entered = asyncio.Event()
            cancelled = asyncio.Event()
            async def block(source, rng) -> YouTubeStart:
                entered.set()
                try:
                    await asyncio.sleep(30)
                finally:
                    cancelled.set()
                raise AssertionError('worker was not cancelled')
            self.service.youtube_random_start = block
            worker = YouTubeSessionWorker(1, self.channel)
            events = []
            worker.session_started.connect(lambda *args: events.append(args))
            worker.failed.connect(lambda *args: events.append(args))
            with patch('app.youtube_session_worker.Discovery', return_value=self.service):
                task = asyncio.create_task(worker._prepare())
                await asyncio.wait_for(entered.wait(), 1)
                threading.Thread(target=worker.cancel).start()
                await asyncio.wait_for(task, 1)
            self.assertTrue(cancelled.is_set())
            self.assertFalse(events)
        asyncio.run(scenario())
        worker = YouTubeSessionWorker(1, self.channel)
        worker.cancel()
        with patch('app.youtube_session_worker.Discovery') as service:
            worker.run()
        service.assert_not_called()

    def test_cancel_during_channel_and_snapshot_retries(self):
        async def scenario(phase):
            channel = Channel(1, 'GOG', 'url', 'https://www.youtube.com/@gog') if phase == 'channel' else self.channel
            cursor = None if phase == 'channel' else YouTubeSessionCursor(
                2, (1, 2), 0, ResolvedItems(((1, self.media[1]),)), 0)
            worker = YouTubeSessionWorker(9, channel, cursor, 100 if cursor else None)
            entered = asyncio.Event()
            calls, events = [], []
            async def block(*args) -> NoReturn:
                calls.append(1)
                if len(calls) == 1:
                    raise DiscoveryError('retry')
                entered.set()
                await asyncio.sleep(30)
                raise AssertionError('worker was not cancelled')
            async def changed(*args):
                raise PlaylistChanged()
            if phase == 'channel':
                self.service.youtube_channel_playlist = block
            else:
                self.service.youtube_items = changed
                self.service.youtube_snapshot = block
            worker.session_started.connect(lambda *args: events.append(args))
            worker.batch.connect(lambda *args: events.append(args))
            worker.failed.connect(lambda *args: events.append(args))
            with patch('app.youtube_session_worker.Discovery', return_value=self.service):
                task = asyncio.create_task(worker._prepare())
                await asyncio.wait_for(entered.wait(), 1)
                worker.cancel()
                await asyncio.wait_for(task, 1)
            self.assertEqual(len(calls), 2)
            self.assertFalse(events)
        for phase in ('channel', 'snapshot'):
            with self.subTest(phase=phase):
                asyncio.run(scenario(phase))

    def test_cancel_after_discovery_error_stops_retry_immediately(self):
        channel = Channel(1, 'GOG', 'url', 'https://www.youtube.com/@gog')
        worker = YouTubeSessionWorker(9, channel)
        calls, events = [], []
        async def resolve(source):
            calls.append(source)
            worker.cancel()
            raise DiscoveryError('cancelled')
        self.service.youtube_channel_playlist = resolve
        worker.failed.connect(lambda *args: events.append(args))
        with patch('app.youtube_session_worker.Discovery', return_value=self.service):
            worker.run()
        self.assertEqual(calls, [channel.source])
        self.assertFalse(events)

    def test_worker_runs_without_asyncio_runner(self):
        caller = threading.get_ident()
        observed, starts, failures = [], [], []
        original = self.service.youtube_random_start

        async def start(source, rng):
            observed.append((threading.get_ident(), asyncio.get_running_loop(), source))
            return await original(source, rng)

        self.service.youtube_random_start = start
        worker = YouTubeSessionWorker(9, self.channel)
        worker.session_started.connect(lambda *args: starts.append(args), Qt.ConnectionType.DirectConnection)
        worker.failed.connect(lambda *args: failures.append(args), Qt.ConnectionType.DirectConnection)
        with patch.dict(asyncio.__dict__), patch('app.youtube_session_worker.Discovery', return_value=self.service):
            asyncio.__dict__.pop('Runner', None)
            worker.start()
            self.assertTrue(worker.wait(5000))
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0][0], 9)
        self.assertFalse(failures)
        self.assertEqual(len(observed), 1)
        self.assertNotEqual(observed[0][0], caller)
        self.assertTrue(observed[0][1].is_closed())
        self.assertEqual(observed[0][2], self.channel.source)
        self.assertIsNone(worker._loop)
        self.assertIsNone(worker._task)

    def test_real_qthread_signals(self):
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance() or QCoreApplication([])
        worker = YouTubeSessionWorker(1, self.channel)
        events = []
        worker.started.connect(lambda: events.append(('thread', ())), Qt.ConnectionType.DirectConnection)
        worker.session_started.connect(lambda *args: events.append(('started', args)), Qt.ConnectionType.DirectConnection)
        worker.batch.connect(lambda *args: events.append(('batch', args)), Qt.ConnectionType.DirectConnection)
        with patch('app.youtube_session_worker.Discovery', return_value=self.service):
            worker.start()
            self.assertTrue(worker.wait(3000))
        self.assertIsNotNone(app)
        self.assertEqual([event[0] for event in events], ['thread', 'started', 'batch', 'batch', 'batch'])
        self.assertEqual(len(events[1][1]), 4)


if __name__ == '__main__':
    unittest.main()
