"""App integration tests for virtual-channel discovery and caching."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import patch

from main import Window, YouTubeSession

from app import app_test_support
from app.discovery_worker import DiscoveryCache
from channels import Channel, Settings
from virtual_tv.discovery import Media, YouTubeStart
from virtual_tv.session import INACTIVITY_SECONDS, Session


class FixedRandom:
    def __init__(self, offset=0.1):
        self.offset = offset
        self.shuffles = 0

    def randrange(self, *args):
        return 0 if len(args) == 1 else args[-1] - 1

    def random(self):
        return self.offset

    def shuffle(self, values):
        self.shuffles += 1
        values.reverse()


def session_factory(rng):
    def create(media, **kwargs):
        return Session(media, rng=rng, **kwargs)
    return create


class AppDiscoveryTests(app_test_support.AppTestCase):
    def test_channel_url_uses_youtube_session_but_live_stays_direct(self):
        channel = Channel(1, 'GOG', 'url', 'https://www.youtube.com/@gog')
        self.assertEqual(Window.discovery_kind(channel), 'youtube')
        self.assertIsNone(Window.discovery_kind(
            Channel(2, 'Live', 'url', 'https://www.youtube.com/@gog/live')))
        media = Media('https://youtube.com/watch?v=abcdefghijk', 'Video', 12000, 1)
        self.store.save(Settings(False, 1, (channel,)))
        with patch('app.youtube_session_worker.Discovery') as service:
            async def resolve(source):
                return 'https://youtube.com/playlist?list=UUexample'
            async def start(source, rng):
                self.assertIn('list=UUexample', source)
                return YouTubeStart(1, 1, media, 10)
            service.return_value.youtube_channel_playlist.side_effect = resolve
            service.return_value.youtube_random_start.side_effect = start
            window = self.window()
            self.wait_for(lambda: window.timeline is not None)
            self.assertEqual(window.video.loads, [media.source])
            self.assertGreaterEqual(window.video.load_options[-1]['start_offset'], 10.0)
            self.assertLess(window.video.load_options[-1]['start_offset'], 11.0)

    def test_virtual_directory_positions_and_cycles(self):
        media = (Media('/a', 'a', 10), Media('/b', 'b', 20))
        async def directory(source):
            return media
        channel = Channel(2, 'Directory', 'directory', '/dir', shuffle=False)
        self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'), channel)))
        rng = FixedRandom(0.5)
        with (patch('app.discovery_worker.Discovery') as service, patch('main.time') as clock,
              patch('main.Session', side_effect=session_factory(rng))):
            service.return_value.directory.side_effect = directory
            clock.monotonic.return_value = 3
            window = self.window()
            window.video.handoff.status = ('loaded', None)
            window.tick()
            old = window.video.current
            window.select(2)
            self.assertIs(window.video.current, old)
            self.wait_for(lambda: window.timeline is not None)
            self.assertEqual(window.video.loads, ['/one', '/a'])
            self.assertAlmostEqual(window.video.load_options[-1]['start_offset'], 5)
            window.tick()
            self.assertEqual(len(window.video.loads), 2)
            clock.monotonic.return_value = 8
            window.tick()
            self.assertEqual(window.video.loads[-1], '/b')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 0)
            clock.monotonic.return_value = 29
            window.tick()
            self.assertEqual(window.video.loads[-1], '/a')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 1)
            self.wait_for(lambda: not window.discovery_workers)

    def test_youtube_list_shuffle_and_stale_cancel(self):
        entered, cancelled = threading.Event(), threading.Event()
        media = {i: Media(f'https://x/{i}', str(i), 3600, i) for i in range(1, 4)}
        async def start(source, rng):
            if 'slow' in source:
                entered.set()
                try:
                    await asyncio.sleep(10)
                finally:
                    cancelled.set()
            return YouTubeStart(3, 2, media[2], 0)
        async def items(source, indices, count):
            return tuple((i, media[i]) for i in indices)
        channels = (Channel(1, 'One', 'file', '/one'),
                    Channel(2, 'Slow', 'playlist', 'https://youtube.com/playlist?list=slow'),
                    Channel(3, 'List', 'url', 'https://youtube.com/watch?v=x&list=ok', shuffle=True))
        self.store.save(Settings(False, 1, channels))
        rng = FixedRandom()
        with (patch('app.youtube_session_worker.Discovery') as service,
              patch('app.youtube_session_worker.random.Random', return_value=rng)):
            service.return_value.youtube_random_start.side_effect = start
            service.return_value.youtube_items.side_effect = items
            window = self.window()
            window.select(2)
            self.wait_for(entered.is_set)
            window.select(3)
            self.wait_for(lambda: cancelled.is_set() and isinstance(window.timeline, YouTubeSession)
                          and window.timeline.cursor.scheduled_duration >= 10800)
            assert isinstance(window.timeline, YouTubeSession)
            self.assertEqual(window.timeline.cursor.order, (2, 1, 3))
            self.assertEqual(rng.shuffles, 1)
            self.assertEqual(window.video.loads, ['/one', media[2].source])
            self.assertEqual([call.args[1] for call in service.return_value.youtube_items.call_args_list],
                             [(1,), (3,)])
            self.wait_for(lambda: not window.discovery_workers)

    def test_discovery_empty_and_close_during_discovery(self):
        async def directory(source):
            if source == '/slow':
                await asyncio.sleep(10)
            return ()
        channels = (Channel(1, 'Empty', 'directory', '/empty'), Channel(2, 'Slow', 'directory', '/slow'))
        self.store.save(Settings(False, 1, channels))
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = directory
            window = self.window()
            self.wait_for(lambda: window.unsupported)
            self.assertEqual(window.hud._display, (1, 'Empty', 'offline'))
            window.select(2)
            window.close()
            self.wait_for(lambda: window.shutdown_complete)
            self.assertFalse(window.discovery_workers)

    def test_progress_ignores_stale_generations_and_preserves_live_video(self):
        entered = threading.Event()
        async def directory(source):
            entered.set()
            await asyncio.sleep(10)
        channels = (Channel(1, 'Live', 'file', '/live'), Channel(2, 'Directory', 'directory', '/dir'))
        self.store.save(Settings(False, 1, channels))
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = directory
            window = self.window()
            window.video.handoff.status = ('loaded', None)
            window.tick()
            old = window.video.current
            window.select(2)
            self.wait_for(entered.is_set)
            generation = window.discovery_generation
            worker = next(iter(window.discovery_workers))
            worker.report_progress(120, 300)
            self.wait_for(lambda: window.hud._progress == (120, 300))
            self.assertIs(window.video.current, old)
            self.assertEqual(window.hud._display, (2, 'Directory', 'loading'))
            window.select(1)
            window.on_discovery_progress(generation, 200, 300)
            self.assertEqual(window.hud._display, (1, 'Live', 'live'))
            self.assertIsNone(window.hud._progress)
            self.assertIs(window.video.current, old)
            self.wait_for(lambda: not window.discovery_workers)

    def test_youtube_starts_before_background_fetch_finishes(self):
        entered, release = threading.Event(), threading.Event()
        first = Media('/first', 'first', 3600, 1)
        second = Media('/second', 'second', 10000, 2)
        async def start(source, rng):
            return YouTubeStart(2, 1, first, 5)
        async def items(source, indices, count):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            return ((2, second),)
        channels = (Channel(1, 'Live', 'file', '/live'),
                    Channel(2, 'YouTube', 'playlist', 'https://youtube.com/?list=PL'))
        self.store.save(Settings(False, 1, channels))
        with patch('app.youtube_session_worker.Discovery') as service:
            service.return_value.youtube_random_start.side_effect = start
            service.return_value.youtube_items.side_effect = items
            window = self.window()
            window.video.handoff.status = ('loaded', None)
            window.tick()
            old = window.video.current
            try:
                window.select(2)
                self.wait_for(lambda: entered.is_set() and window.timeline is not None)
                self.assertIs(window.video.current, old)
                self.assertEqual(window.video.loads, ['/live', '/first'])
                self.assertGreaterEqual(window.video.load_options[-1]['start_offset'], 5)
                self.assertFalse(window.discovering)
                self.assertIsNone(window.hud._progress)
                assert isinstance(window.timeline, YouTubeSession)
                self.assertEqual(window.timeline.cursor.order, (1, 2))
                self.assertNotIn(2, window.timeline.cursor.resolved)
            finally:
                release.set()
            self.wait_for(lambda: isinstance(window.timeline, YouTubeSession)
                          and 2 in window.timeline.cursor.resolved)
            self.assertEqual(window.video.loads, ['/live', '/first'])
            self.wait_for(lambda: not window.discovery_workers)

    def test_real_youtube_start_uses_selected_index_and_elapsed_offset(self):
        from virtual_tv.discovery import Discovery

        seen = []
        entered, release = threading.Event(), threading.Event()
        async def run(service, *args, **kwargs):
            self.assertIn('--playlist-items', args)
            selection = args[args.index('--playlist-items') + 1]
            seen.append(selection)
            if len(seen) > 1:
                entered.set()
                while not release.is_set():
                    await asyncio.sleep(.01)
            bounds = selection.split(':')
            first, last = int(bounds[0]), int(bounds[-1])
            return {'playlist_count': 20, 'entries': [
                {'id': f'video{index}', 'playlist_index': index, 'duration': 1000}
                for index in range(first, min(last, 20) + 1)]}

        channel = Channel(1, 'YouTube', 'playlist', 'https://youtube.com/?list=PL')
        self.store.save(Settings(False, 1, (channel,)))
        with (patch.object(Discovery, '_run', run),
              patch('app.youtube_session_worker.time') as worker_clock,
              patch('app.youtube_session_worker.random.Random', return_value=FixedRandom(0.5)),
              patch('main.time') as gui_clock):
            worker_clock.monotonic.return_value = 100
            gui_clock.monotonic.return_value = 102.5
            window = self.window()
            try:
                self.wait_for(lambda: entered.is_set() and window.timeline is not None)
                self.assertEqual(seen[:2], ['1:16', '17'])
                self.assertEqual(window.video.loads[-1], 'https://www.youtube.com/watch?v=video16')
                self.assertEqual(window.video.load_options[-1]['start_offset'], 502.5)
                assert isinstance(window.timeline, YouTubeSession)
                position = window.timeline.position(102.5)
                assert position is not None
                self.assertEqual(window.timeline.cursor.count, 20)
                self.assertEqual(position.media.playlist_index, 16)
                self.assertEqual(position.offset, 502.5)
            finally:
                release.set()
            self.wait_for(lambda: not window.discovery_workers)

    def test_cancelled_or_failed_youtube_handoff(self):
        entered, cancelled = threading.Event(), threading.Event()
        attempts = []
        async def start(source, rng):
            attempts.append(1)
            if len(attempts) == 1:
                entered.set()
                try:
                    await asyncio.sleep(10)
                finally:
                    cancelled.set()
            raise RuntimeError('private failure')
        channels = (Channel(1, 'Live', 'file', '/live'),
                    Channel(2, 'YouTube', 'playlist', 'https://youtube.com/?list=PL'))
        self.store.save(Settings(False, 1, channels))
        with patch('app.youtube_session_worker.Discovery') as service:
            service.return_value.youtube_random_start.side_effect = start
            window = self.window()
            window.video.handoff.status = ('loaded', None)
            window.tick()
            old = window.video.current
            window.select(2)
            self.wait_for(entered.is_set)
            generation = window.discovery_generation
            window.select(1)
            self.wait_for(cancelled.is_set)
            self.assertIs(window.video.current, old)
            window.on_youtube_failed(generation, 'stale failure')
            self.assertFalse(window.unsupported)
            window.select(2)
            self.wait_for(lambda: window.unsupported)
            self.assertIsNone(window.video.current)
            self.assertEqual(window.video.loads, ['/live'])
            self.assertEqual(window.hud._display, (2, 'YouTube', 'offline'))
            window.select(1)
            self.assertEqual(window.video.loads, ['/live', '/live'])
            window.video.handoff.status = ('loaded', None)
            window.tick()
            old = window.video.current
            self.wait_for(lambda: not window.discovery_workers)

            async def started(source, rng):
                return YouTubeStart(2, 1, Media('/first', 'first', 3600, 1), 0)
            async def blocked_items(source, indices, count):
                await asyncio.sleep(10)
            service.return_value.youtube_random_start.side_effect = started
            service.return_value.youtube_items.side_effect = blocked_items
            window.select(2)
            self.wait_for(lambda: window.timeline is not None)
            pending_generation = window.video.handoff.generation
            self.assertEqual(window.video.loads[-1], '/first')
            self.assertIs(window.video.current, old)
            window.select(1)
            window.video.handoff.finish(pending_generation)
            self.assertIs(window.video.current, old)
            self.assertEqual(window.hud._display, (1, 'Live', 'live'))
            self.wait_for(lambda: not window.discovery_workers)

    def test_stale_disk_playback_refresh_and_generation(self):
        channel = Channel(2, 'Directory', 'directory', '/dir')
        self.store.save(Settings(False, 1, (Channel(1, 'Live', 'file', '/live'), channel)))
        path = Path(self.temp.name) / 'cache' / 'metadata.json'
        cache = DiscoveryCache(path)
        old = (Media('/old', 'old', 10),)
        asyncio.run(cache.store('directory:/dir', cache.begin('directory:/dir'), old))
        entered, release = threading.Event(), threading.Event()
        async def directory(source):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            return (Media('/new', 'new', 10),)
        with patch('app.discovery_worker.Discovery') as service, patch('main.time') as clock:
            service.return_value.directory.side_effect = directory
            clock.monotonic.return_value = 1
            window = self.window()
            window.discovery_cache.disk.ttl = 0
            window.video.handoff.status = ('loaded', None)
            window.tick()
            previous = window.video.current
            window.select(2)
            self.wait_for(lambda: entered.is_set() and window.timeline is not None)
            self.assertIs(window.video.current, previous)
            self.assertEqual(window.video.loads[-1], '/old')
            window.video.handoff.status = ('loaded', None)
            window.tick()
            count = len(window.video.loads)
            window.on_discovery_refresh(window.discovery_generation, (Media('/old', 'renamed', 10),))
            self.assertEqual(len(window.video.loads), count)
            release.set()
            self.wait_for(lambda: not window.discovery_workers)
            self.assertEqual(window.video.loads[-1], '/old')
            self.assertNotIn('/new', window.video.loads)
            window.select(1)
            count = len(window.video.loads)
            window.on_discovery_refresh(window.discovery_generation - 1, old)
            self.assertEqual(len(window.video.loads), count)
            self.wait_for(lambda: not window.discovery_workers)

    def test_cancelled_worker_disk_store_is_drained_before_cleanup(self):
        entered, release = threading.Event(), threading.Event()
        channels = (Channel(1, 'Live', 'file', '/live'),
                    Channel(2, 'Directory', 'directory', '/dir'))
        self.store.save(Settings(False, 1, channels))

        async def directory(source):
            return (Media('/video', 'video', 10),)

        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = directory
            window = self.window()
            original = window.discovery_cache.disk.store_sync

            def blocked_store(*args):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError('store was not released')
                return original(*args)

            with patch.object(window.discovery_cache.disk, 'store_sync', side_effect=blocked_store):
                try:
                    window.select(2)
                    self.wait_for(entered.is_set)
                    lock_path = Path(self.temp.name) / 'cache' / 'metadata.json.lock'
                    self.assertTrue(lock_path.exists())
                    window.select(1)
                    self.wait_for(lambda: not window.discovery_workers)
                    self.assertFalse(self.wait_for_disk(timeout=0))
                    self.assertTrue(lock_path.exists())
                finally:
                    release.set()
                    self.assertTrue(self.wait_for_disk())
                self.assertFalse(lock_path.exists())

    def test_youtube_background_fetch_has_no_full_playlist_progress(self):
        entered, release = threading.Event(), threading.Event()
        first = Media('/first', 'first', 3600, 1)
        async def start(source, rng):
            return YouTubeStart(2, 1, first, 0)
        async def items(source, indices, count):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            return ((2, Media('/second', 'second', 10000, 2)),)
        channel = Channel(1, 'YouTube', 'playlist', 'https://youtube.com/?list=PL')
        self.store.save(Settings(False, 1, (channel,)))
        with (patch('app.youtube_session_worker.Discovery') as service,
              patch('main.DiscoveryWorker') as full_worker):
            service.return_value.youtube_random_start.side_effect = start
            service.return_value.youtube_items.side_effect = items
            window = self.window()
            try:
                self.wait_for(lambda: entered.is_set() and window.timeline is not None)
                self.assertIsNone(window.hud._progress)
                assert window.hud._display is not None
                self.assertNotEqual(window.hud._display[2], 'preparing')
                self.assertEqual(window.video.loads, ['/first'])
                full_worker.assert_not_called()
                service.return_value.youtube.assert_not_called()
            finally:
                release.set()
            self.wait_for(lambda: not window.discovery_workers)
            self.assertIsNone(window.hud._progress)

    def test_running_discovery_is_cancelled_on_switch(self):
        entered, cancelled = threading.Event(), threading.Event()
        async def directory(source):
            entered.set()
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.set()
        channels = (Channel(1, 'Slow', 'directory', '/slow'), Channel(2, 'File', 'file', '/file'))
        self.store.save(Settings(False, 1, channels))
        with patch('app.discovery_worker.Discovery') as service:
            service.return_value.directory.side_effect = directory
            window = self.window()
            self.wait_for(entered.is_set)
            window.select(2)
            self.wait_for(cancelled.is_set)
            self.wait_for(lambda: not window.discovery_workers)
            self.assertEqual(window.video.loads, ['/file'])

    def test_live_virtual_reselection_and_cache_revisit(self):
        async def directory(source):
            return (Media('/a', 'a', 10), Media('/b', 'b', 10))
        channels = (Channel(1, 'Directory', 'directory', '/dir'), Channel(2, 'File', 'file', '/file'))
        self.store.save(Settings(False, 1, channels))
        with (patch('app.discovery_worker.Discovery') as service, patch('main.time') as clock,
              patch('main.Session', side_effect=session_factory(FixedRandom()))):
            service.return_value.directory.side_effect = directory
            clock.monotonic.return_value = 1
            window = self.window()
            self.wait_for(lambda: window.timeline is not None)
            self.wait_for(lambda: not window.discovery_workers)
            window.video.handoff.status = ('loaded', None)
            window.tick()
            old = window.video.current
            window.select(2)
            window.select(1)
            self.assertIs(window.video.current, old)
            self.assertEqual(window.video.loads, ['/a', '/file'])
            self.assertEqual(service.return_value.directory.call_count, 1)
            window.select(2)
            window.video.handoff.status = ('loaded', None)
            window.tick()
            clock.monotonic.return_value = 11
            window.select(1)
            self.wait_for(lambda: window.timeline is not None)
            self.assertEqual(window.video.loads[-1], '/b')
            self.assertEqual(service.return_value.directory.call_count, 1)
            self.wait_for(lambda: not window.discovery_workers)

    def test_shuffled_session_reorders_only_after_three_hours_away(self):
        class ChangingRandom(FixedRandom):
            def shuffle(self, values):
                self.shuffles += 1
                if self.shuffles == 1:
                    values.reverse()

        rng = ChangingRandom(0.5)
        media = tuple(Media('/' + name, name, 10) for name in ('a', 'b', 'c'))
        async def directory(source):
            return media
        channels = (Channel(1, 'Directory', 'directory', '/dir', shuffle=True),
                    Channel(2, 'File', 'file', '/file'))
        self.store.save(Settings(False, 1, channels))
        with (patch('app.discovery_worker.Discovery') as service, patch('main.time') as clock,
              patch('main.Session', side_effect=session_factory(rng))):
            service.return_value.directory.side_effect = directory
            clock.monotonic.return_value = 100
            window = self.window()
            self.wait_for(lambda: window.timeline is not None)
            self.wait_for(lambda: not window.discovery_workers)
            session = window.timeline
            assert session is not None
            self.assertEqual(window.video.loads[-1], '/a')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 5)
            clock.monotonic.return_value = 105
            window.tick()
            self.assertEqual(window.video.loads[-1], '/c')
            window.select(2)
            clock.monotonic.return_value = 105 + INACTIVITY_SECONDS - 1
            window.select(1)
            self.assertIs(window.timeline, session)
            self.assertEqual(rng.shuffles, 1)
            self.assertEqual(window.video.loads[-1], '/a')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 9)
            window.select(2)
            clock.monotonic.return_value += INACTIVITY_SECONDS
            window.select(1)
            self.assertEqual(session.generation, 2)
            self.assertEqual(rng.shuffles, 2)
            self.assertEqual(window.video.loads[-1], '/a')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 5)
            clock.monotonic.return_value += 5
            window.tick()
            self.assertEqual(window.video.loads[-1], '/b')
            self.assertEqual(rng.shuffles, 2)
            self.assertEqual(service.return_value.directory.call_count, 1)

    def test_return_to_live_virtual_after_boundary_loads_current_entry(self):
        async def directory(source):
            return (Media('/a', 'a', 10), Media('/b', 'b', 10))
        channels = (Channel(1, 'Directory', 'directory', '/dir'), Channel(2, 'File', 'file', '/file'))
        self.store.save(Settings(False, 1, channels))
        with (patch('app.discovery_worker.Discovery') as service, patch('main.time') as clock,
              patch('main.Session', side_effect=session_factory(FixedRandom()))):
            service.return_value.directory.side_effect = directory
            clock.monotonic.return_value = 1
            window = self.window()
            self.wait_for(lambda: window.timeline is not None)
            self.wait_for(lambda: not window.discovery_workers)
            window.video.handoff.status = ('loaded', None)
            window.tick()
            window.select(2)
            clock.monotonic.return_value = 12
            window.select(1)
            self.assertEqual(window.video.loads[-1], '/b')
            self.assertEqual(window.video.load_options[-1]['start_offset'], 2)
            self.assertEqual(service.return_value.directory.call_count, 1)

