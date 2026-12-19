import asyncio
import contextvars
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from virtual_tv import Discovery, DiscoveryError, youtube_channel_url
from virtual_tv.discovery import PlaylistChanged, _run_filesystem


class ChannelURLTests(unittest.TestCase):
    def test_supported_channel_urls(self):
        channel_id = 'UCNeU-ameY0dcKiltExqvhIw'
        for path in ('/@gog', '/channel/' + channel_id, '/user/example', '/c/example'):
            for suffix in ('', '/', '/videos', '/videos/'):
                with self.subTest(path=path, suffix=suffix):
                    self.assertEqual(youtube_channel_url('http://m.youtube.com' + path + suffix + '?x=1#about'),
                                     'https://www.youtube.com' + path + '/videos')

    def test_unsupported_and_ambiguous_urls(self):
        for source in (None, '', 'youtube.com/@gog', 'https://evil.youtube.com/@gog',
                       'https://youtube.com.evil.test/@gog', 'https://user@youtube.com/@gog',
                       'https://youtube.com:443/@gog', 'https://youtube.com:bad/@gog',
                       'https://youtube.com/@gog/live', 'https://youtube.com/@gog/streams',
                       'https://youtube.com/@gog/shorts', 'https://youtube.com/@gog/about',
                       'https://youtube.com/@gog/videos/extra', 'https://youtube.com/@gog//videos',
                       'https://youtube.com/channel/UCshort', 'https://youtube.com/channel/XXNeU-ameY0dcKiltExqvhIw',
                       'https://youtube.com/user/', 'https://youtube.com/watch?v=abc',
                       'https://youtube.com/@gog?list=PL', 'https://youtube.com/@gog?list=',
                       'https://youtube.com/@gog?list=PL&list=OTHER',
                       'https://youtube.com/@gog%2Flive', 'https://youtube.com/@go g'):
            with self.subTest(source=source):
                self.assertIsNone(youtube_channel_url(source))


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_channel_playlist_resolution(self):
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={
            'channel_id': 'UCNeU-ameY0dcKiltExqvhIw', 'playlist_count': None, 'entries': []})
        result = await discovery.youtube_channel_playlist('https://youtube.com/@gog?feature=shared')
        self.assertEqual(result, 'https://www.youtube.com/playlist?list=UUNeU-ameY0dcKiltExqvhIw')
        discovery._run.assert_awaited_once_with(
            'yt-dlp', '--ignore-config', '--no-warnings', '--no-ignore-errors',
            '--flat-playlist', '--dump-single-json', '--playlist-items', '1', '--',
            'https://www.youtube.com/@gog/videos')

    async def test_channel_playlist_rejects_bad_input_and_metadata(self):
        discovery = Discovery()
        discovery._run = AsyncMock()
        for source in ('https://youtube.com/@gog/live', 'https://youtube.com/@gog?list=PL'):
            with self.subTest(source=source), self.assertRaises(DiscoveryError):
                await discovery.youtube_channel_playlist(source)
        discovery._run.assert_not_awaited()
        for data in (None, [], {}, {'channel_id': None}, {'channel_id': 123},
                     {'channel_id': 'UCshort'}, {'channel_id': 'XXNeU-ameY0dcKiltExqvhIw'},
                     {'channel_id': 'UCNeU-ameY0dcKiltExqvhIw\n'},
                     {'channel_id': 'UCNeU-ameY0dcKiltExqvhI!'},
                     {'entries': [{'channel_id': 'UCNeU-ameY0dcKiltExqvhIw'}]}):
            discovery._run = AsyncMock(return_value=data)
            with self.subTest(data=data), self.assertRaisesRegex(DiscoveryError, 'Invalid YouTube channel metadata'):
                await discovery.youtube_channel_playlist('https://youtube.com/@gog')

    async def test_channel_timeout_failure_and_cancellation(self):
        discovery = Discovery()
        for error, message in ((TimeoutError(), 'timed out'),
                               (DiscoveryError('Metadata tool failed: yt-dlp (exit 1)'), 'Metadata tool failed')):
            discovery._run = AsyncMock(side_effect=error)
            with self.subTest(error=error), self.assertRaisesRegex(DiscoveryError, message):
                await discovery.youtube_channel_playlist('https://youtube.com/@gog')
        discovery._run = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await discovery.youtube_channel_playlist('https://youtube.com/@gog')

    async def test_channel_url_with_list_keeps_playlist_precedence(self):
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={'entries': []})
        await discovery.youtube('https://youtube.com/@gog/videos?list=PL123')
        assert discovery._run.await_args is not None
        self.assertEqual(discovery._run.await_args.args[-1],
                         'https://www.youtube.com/playlist?list=PL123')
    async def test_incremental_count_change_precedes_out_of_range_validation(self):
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={'playlist_count': 2, 'entries': []})
        with self.assertRaises(PlaylistChanged):
            await discovery.youtube_items('https://youtube.com/?list=PL', (3,), 3)
        discovery._run = AsyncMock(return_value={'playlist_count': 0, 'entries': []})
        with self.assertRaises(PlaylistChanged):
            await discovery.youtube_items('https://youtube.com/?list=PL', (1,), 3)

    async def test_youtube_snapshot_validates_count_and_preserves_positions(self):
        discovery = Discovery()
        entry = {'id': 'a', 'duration': 2}
        discovery._run = AsyncMock(side_effect=[
            {'playlist_count': 3, 'entries': [entry, {'title': '[Private video]'}, entry]},
            {'playlist_count': 3, 'entries': [entry]},
        ])
        snapshot = await discovery.youtube_snapshot('https://youtube.com/?list=PL')
        self.assertEqual(snapshot, ('https://www.youtube.com/watch?v=a', None,
                                    'https://www.youtube.com/watch?v=a'))
        self.assertEqual(discovery._run.await_count, 2)
        discovery._run = AsyncMock(side_effect=[
            {'entries': [entry, entry, entry]},
            {'playlist_count': 2, 'entries': [entry]},
        ])
        with self.assertRaises(PlaylistChanged):
            await discovery.youtube_snapshot('https://youtube.com/?list=PL')
        discovery._run = AsyncMock(return_value={'playlist_count': 3, 'entries': [entry, entry, entry]})
        with self.assertRaisesRegex(DiscoveryError, 'size'):
            await discovery.youtube_snapshot('https://youtube.com/?list=PL', max_items=2)

    async def test_youtube_snapshot_excludes_explicitly_unavailable_entries(self):
        discovery = Discovery()
        entries = [
            {'id': 'private', 'availability': 'private'},
            {'id': 'restricted', 'availability': 'needs_auth'},
            {'id': 'unknown', 'availability': None},
            {'id': 'public', 'availability': 'public'},
            {'id': 'missing'},
        ]
        discovery._run = AsyncMock(side_effect=[
            {'entries': entries}, {'playlist_count': 5, 'entries': entries[:1]},
        ])
        self.assertEqual(await discovery.youtube_snapshot('https://youtube.com/?list=PL'),
                         (None, None, None, 'https://www.youtube.com/watch?v=public',
                          'https://www.youtube.com/watch?v=missing'))

    async def test_large_snapshot_uses_only_flat_listing_and_count_probe(self):
        discovery = Discovery()
        entries = [{'id': str(i)} for i in range(3136)]
        discovery._run = AsyncMock(side_effect=[
            {'entries': entries}, {'playlist_count': len(entries), 'entries': entries[:1]},
        ])
        discovery._youtube_entry = AsyncMock(side_effect=AssertionError('unexpected video extraction'))
        snapshot = await discovery.youtube_snapshot('https://youtube.com/?list=PL')
        self.assertEqual(len(snapshot), 3136)
        self.assertEqual(discovery._run.await_count, 2)
        discovery._youtube_entry.assert_not_awaited()

    async def test_youtube_order_duplicates_unavailable_and_cache(self):
        discovery = Discovery()
        discovery._run = AsyncMock(side_effect=[
            {'entries': [{'id': 'b'}, {'title': '[Deleted video]'}, {'id': 'a'}, {'id': 'b'}]},
            {'title': 'B', 'duration': 2}, {'title': 'A', 'duration': 1},
            {'title': 'B', 'duration': 2},
        ])
        url = 'https://www.youtube.com/watch?v=other&list=PL123&index=3'
        result = await discovery.youtube(url)
        self.assertEqual([x.title for x in result], ['B', 'A', 'B'])
        self.assertEqual([x.duration for x in result], [2, 1, 2])
        self.assertEqual([x.playlist_index for x in result], [1, 3, 4])
        self.assertEqual(discovery._run.call_args_list[0].args[-1],
                         'https://www.youtube.com/playlist?list=PL123')
        self.assertIs(await discovery.youtube(url), result)
        self.assertEqual(discovery._run.await_count, 4)

    async def test_youtube_original_indices_partial_and_invalid_metadata(self):
        url = 'https://youtube.com/?list=PL'
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={'playlist_count': 5, 'entries': [
            {'id': 'same', 'duration': 1, 'playlist_index': 2},
            {'id': 'unknown', 'duration': 1},
            {'id': 'same', 'duration': 1, 'playlist_index': 5}]})
        result = await discovery.youtube(url)
        self.assertEqual([item.playlist_index for item in result], [2, None, 5])
        for indices in ([2, 2], [3, 2], [True, 2], [0, 2], [1, 6]):
            discovery = Discovery()
            discovery._run = AsyncMock(return_value={'playlist_count': 5, 'entries': [
                {'id': 'a', 'duration': 1, 'playlist_index': indices[0]},
                {'id': 'b', 'duration': 1, 'playlist_index': indices[1]}]})
            with self.subTest(indices=indices), self.assertRaises(DiscoveryError):
                await discovery.youtube(url)

    async def test_flat_metadata_fallback_order_and_progress(self):
        discovery = Discovery(youtube_concurrency=2)
        progress = []
        async def run(*args, **kwargs):
            if not kwargs:
                return {'entries': [
                    {'id': 'flat', 'title': 'Flat', 'duration': 3},
                    {'id': 'slow', 'duration': None},
                    {'title': '[Private video]'},
                    {'id': 'fast', 'duration': float('nan')},
                    {'id': 'flat', 'title': 'Again', 'duration': 4},
                    {'id': 'string', 'duration': '5'},
                ]}
            video_id = kwargs['unavailable_id']
            if video_id == 'slow':
                await asyncio.sleep(.02)
            return {'title': video_id, 'duration': 7}
        discovery._run = AsyncMock(side_effect=run)
        url = 'https://youtube.com/?list=PL'
        result = await discovery.youtube(url, progress=lambda done, total: progress.append((done, total)))
        self.assertEqual([x.title for x in result], ['Flat', 'slow', 'fast', 'Again', 'string'])
        self.assertEqual([x.duration for x in result], [3, 7, 7, 4, 7])
        self.assertEqual(discovery._run.await_count, 4)
        self.assertEqual(progress, [(i, 6) for i in range(7)])
        progress.clear()
        self.assertIs(await discovery.youtube(url, progress=lambda *args: progress.append(args)), result)
        self.assertEqual(progress, [(5, 5)])

    async def test_flat_live_status_requires_finite_confirmation(self):
        discovery = Discovery()
        entries = [
            {'id': 'none', 'duration': 1},
            {'id': 'normal', 'duration': 2, 'live_status': 'not_live'},
            {'id': 'finished', 'duration': 3, 'live_status': 'was_live'},
            {'id': 'unknown', 'duration': 4, 'live_status': 'unknown'},
            {'id': 'processing', 'duration': 5, 'live_status': 'post_live'},
            {'id': 'live', 'duration': 6, 'is_live': True},
            {'id': 'upcoming', 'duration': 7, 'live_status': 'is_upcoming'},
        ]
        async def run(*args, **kwargs):
            if not kwargs:
                return {'entries': entries}
            return {'title': kwargs['unavailable_id'], 'duration': 8, 'live_status': 'was_live'}
        discovery._run = AsyncMock(side_effect=run)
        result = await discovery.youtube('https://youtube.com/?list=PL')
        self.assertEqual([item.duration for item in result], [1, 2, 3, 8, 8, 8, 8])
        self.assertEqual({call.kwargs['unavailable_id'] for call in discovery._run.call_args_list[1:]},
                         {'unknown', 'processing', 'live', 'upcoming'})

    async def test_uncertain_live_fallback_fails_closed(self):
        url = 'https://youtube.com/?list=PL'
        for status in ('unknown', 'post_live', 'is_live', 'is_upcoming', 'future_status'):
            with self.subTest(status=status):
                discovery = Discovery()
                discovery._run = AsyncMock(side_effect=[
                    {'entries': [{'id': 'video', 'duration': 5, 'live_status': status}]},
                    {'duration': 5, 'live_status': status},
                ])
                with self.assertRaisesRegex(DiscoveryError, 'live status'):
                    await discovery.youtube(url)
                self.assertIsNone(discovery.cached_youtube(url))
        discovery = Discovery()
        discovery._run = AsyncMock(side_effect=[
            {'entries': [{'id': 'video', 'duration': 5, 'live_status': 'unknown'}]},
            DiscoveryError('transient'),
        ])
        with self.assertRaisesRegex(DiscoveryError, 'transient'):
            await discovery.youtube(url)
        self.assertIsNone(discovery.cached_youtube(url))

    async def test_explicit_uncertainty_and_restrictions_fall_back(self):
        url = 'https://youtube.com/?list=PL'
        for field, value in (('live_status', None), ('is_live', None), ('is_live', 0),
                             ('availability', None), ('availability', 'needs_auth'),
                             ('availability', 'subscriber_only'), ('availability', 'premium_only'),
                             ('availability', 'unknown')):
            with self.subTest(field=field, value=value):
                discovery = Discovery()
                discovery._run = AsyncMock(side_effect=[
                    {'entries': [{'id': 'video', 'duration': 5, field: value}]},
                    {'duration': 6, 'live_status': 'not_live', 'availability': 'public'},
                ])
                result = await discovery.youtube(url)
                self.assertEqual(result[0].duration, 6)
                self.assertEqual(discovery._run.await_count, 2)

                discovery = Discovery()
                discovery._run = AsyncMock(side_effect=[
                    {'entries': [{'id': 'video', 'duration': 5, field: value}]},
                    {'duration': 6, field: value},
                ])
                with self.assertRaises(DiscoveryError):
                    await discovery.youtube(url)
                self.assertIsNone(discovery.cached_youtube(url))

    async def test_flat_available_status_and_missing_fields(self):
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={'entries': [
            {'id': 'omitted', 'duration': 1},
            {'id': 'public', 'duration': 2, 'availability': 'public', 'is_live': False},
            {'id': 'unlisted', 'duration': 3, 'availability': 'unlisted', 'live_status': 'was_live'},
        ]})
        result = await discovery.youtube('https://youtube.com/?list=PL')
        self.assertEqual([item.duration for item in result], [1, 2, 3])
        self.assertEqual(discovery._run.await_count, 1)

    async def test_large_flat_playlist_yields_throttles_and_cancels(self):
        url = 'https://youtube.com/?list=PL'
        entries = [{'id': str(i), 'duration': 1} for i in range(10000)]
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={'entries': entries})
        progress = []
        task = asyncio.create_task(discovery.youtube(url, progress=lambda *args: progress.append(args)))
        while len(progress) < 2 and not task.done():
            await asyncio.sleep(0)
        self.assertFalse(task.done())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        self.assertIsNone(discovery.cached_youtube(url))
        self.assertLess(progress[-1][0], len(entries))

        progress.clear()
        result = await asyncio.wait_for(discovery.youtube(url, progress=lambda *args: progress.append(args)), 2)
        self.assertEqual(len(result), len(entries))
        self.assertEqual(progress[0], (0, len(entries)))
        self.assertEqual(progress[-1], (len(entries), len(entries)))
        self.assertLessEqual(len(progress), 101)
        self.assertEqual(progress, sorted(set(progress)))

    async def test_fallback_concurrency_and_failure_cleanup(self):
        discovery = Discovery(youtube_concurrency=2)
        started = asyncio.Event()
        release = asyncio.Event()
        active = 0
        maximum = 0
        async def run(*args, **kwargs):
            nonlocal active, maximum
            if not kwargs:
                return {'entries': [{'id': str(i)} for i in range(8)]}
            active += 1
            maximum = max(maximum, active)
            if active == 2:
                started.set()
            try:
                await release.wait()
                if kwargs['unavailable_id'] == '0':
                    raise DiscoveryError('transient')
                await asyncio.sleep(10)
            finally:
                active -= 1
        discovery._run = AsyncMock(side_effect=run)
        url = 'https://youtube.com/?list=PL'
        task = asyncio.create_task(discovery.youtube(url))
        await asyncio.wait_for(started.wait(), 1)
        self.assertEqual(maximum, 2)
        release.set()
        with self.assertRaisesRegex(DiscoveryError, 'transient'):
            await asyncio.wait_for(task, 1)
        self.assertEqual(active, 0)
        self.assertIsNone(discovery.cached_youtube(url))

    async def test_youtube_cancellation_cleans_workers(self):
        discovery = Discovery(youtube_concurrency=2)
        started = asyncio.Event()
        active = 0
        async def run(*args, **kwargs):
            nonlocal active
            if not kwargs:
                return {'entries': [{'id': str(i)} for i in range(5)]}
            active += 1
            if active == 2:
                started.set()
            try:
                await asyncio.sleep(10)
            finally:
                active -= 1
        discovery._run = AsyncMock(side_effect=run)
        task = asyncio.create_task(discovery.youtube('https://youtube.com/?list=PL'))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(active, 0)
        self.assertIsNone(discovery.cached_youtube('https://youtube.com/?list=PL'))

    async def test_empty_progress_and_invalid_concurrency(self):
        for value in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                Discovery(youtube_concurrency=cast(Any, value))
        discovery = Discovery()
        discovery._run = AsyncMock(return_value={'entries': []})
        progress = []
        url = 'https://youtube.com/?list=PL'
        await discovery.youtube(url, progress=lambda *args: progress.append(args))
        await discovery.youtube(url, progress=lambda *args: progress.append(args))
        self.assertEqual(progress, [(0, 0), (0, 0)])

    async def test_errors_not_cached_and_refresh(self):
        discovery = Discovery()
        discovery._run = AsyncMock(side_effect=[DiscoveryError('network'), {'entries': []}, {'entries': []}])
        url = 'https://youtube.com/playlist?list=PL'
        with self.assertRaises(DiscoveryError):
            await discovery.youtube(url)
        self.assertEqual(await discovery.youtube(url), ())
        await discovery.youtube(url, refresh=True)
        self.assertEqual(discovery._run.await_count, 3)

    async def test_failed_refresh_retains_expired_and_fresh_cache(self):
        discovery = Discovery(ttl=0.01)
        discovery._run = AsyncMock(side_effect=[{'entries': []}, DiscoveryError('network'),
                                                DiscoveryError('network')])
        url = 'https://youtube.com/?list=PL'
        self.assertEqual(await discovery.youtube(url), ())
        with self.assertRaises(DiscoveryError):
            await discovery.youtube(url, refresh=True)
        self.assertEqual(discovery.cached_youtube(url), ())
        await asyncio.sleep(.02)
        with self.assertRaises(DiscoveryError):
            await discovery.youtube(url)
        self.assertEqual(discovery.cached_youtube(url), ())
        discovery.clear()
        self.assertIsNone(discovery.cached_youtube(url))

    async def test_recognized_extractor_errors_and_transient_errors(self):
        discovery = Discovery()
        real_run = discovery._run
        async def run(*args, **kwargs):
            if not kwargs:
                return {'entries': [{'id': 'deleted'}, {'id': 'private'}, {'id': 'ok'}]}
            video_id = kwargs['unavailable_id']
            if video_id == 'ok':
                return {'title': 'OK', 'duration': 1}
            message = ('This video has been removed by the uploader' if video_id == 'deleted'
                       else "Private video. Sign in if you've been granted access to this video")
            error = f'ERROR: [youtube] {video_id}: {message}'
            return await real_run(sys.executable, '-c',
                                  f'import sys; sys.stderr.write({error!r}); sys.exit(1)',
                                  unavailable_id=video_id)
        discovery._run = AsyncMock(side_effect=run)
        result = await discovery.youtube('https://youtube.com/?list=PL')
        self.assertEqual([item.title for item in result], ['OK'])
        error = 'ERROR: [youtube] x: Video unavailable'
        with self.assertRaises(DiscoveryError):
            await real_run(sys.executable, '-c',
                           f'import sys; sys.stderr.write({error!r}); sys.exit(1)',
                           unavailable_id='x')

    async def test_public_timeouts_and_directory_stale_cache(self):
        discovery = Discovery(ttl=.01)
        discovery._run = AsyncMock(side_effect=TimeoutError())
        with self.assertRaisesRegex(DiscoveryError, 'YouTube metadata request timed out'):
            await discovery.youtube('https://youtube.com/?list=PL')
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'a.mp4').touch()
            discovery._run = AsyncMock(side_effect=[
                {'streams': [{'codec_type': 'video'}], 'format': {'duration': '2'}},
                TimeoutError(),
            ])
            result = await discovery.directory(folder)
            with self.assertRaisesRegex(DiscoveryError, 'Local metadata request timed out'):
                await discovery.directory(folder, refresh=True)
            self.assertEqual(await discovery.cached_directory(folder), result)

    async def test_reject_ambiguous_metadata_and_urls(self):
        discovery = Discovery()
        for url in ('https://evil.test/?list=PL', 'https://youtube.com/watch?v=x',
                    'https://youtube.com/?list=a&list=b'):
            with self.assertRaises(DiscoveryError):
                await discovery.youtube(url)
        discovery._run = AsyncMock(side_effect=[{'entries': [{'id': 'x'}]},
                                                {'title': 'live', 'duration': float('nan')}])
        with self.assertRaises(DiscoveryError):
            await discovery.youtube('https://youtube.com/?list=PL')

    async def test_filesystem_executor_context_and_cancellation(self):
        loop = asyncio.get_running_loop()
        original_executor = vars(loop)['_default_executor']
        value = contextvars.ContextVar('filesystem_test', default='missing')
        value.set('caller')
        self.assertEqual(await _run_filesystem(value.get), 'caller')
        self.assertIs(vars(loop)['_default_executor'], original_executor)

        started = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()

        def blocking_operation():
            loop.call_soon_threadsafe(started.set)
            try:
                release.wait(5)
            finally:
                finished.set()

        task = asyncio.create_task(_run_filesystem(blocking_operation))
        try:
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
            self.assertFalse(finished.is_set())
            self.assertIs(vars(loop)['_default_executor'], original_executor)
        finally:
            release.set()
        for _ in range(100):
            if finished.is_set():
                break
            await asyncio.sleep(.01)
        self.assertTrue(finished.is_set())

    async def test_directory_order_and_audio_exclusion(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('b.MP4', 'A.mkv', 'ignore.txt', 'audio.mp4'):
                Path(folder, name).touch()
            discovery = Discovery()
            discovery._run = AsyncMock(side_effect=[
                {'streams': [{'codec_type': 'video'}], 'format': {'duration': '3.5'}},
                {'streams': [{'codec_type': 'audio'}]},
                {'streams': [{'codec_type': 'video'}], 'format': {'duration': '2'}},
            ])
            result = await discovery.directory(folder)
            self.assertEqual([x.title for x in result], ['A.mkv', 'b.MP4'])
            self.assertEqual([x.duration for x in result], [3.5, 2])
            self.assertEqual([x.playlist_index for x in result], [None, None])

    async def test_source_discovery_uses_path_extractor_without_js_runtime_flags(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / 'yt-dlp'
            arguments = Path(folder) / 'arguments.json'
            executable.write_text(
                f'#!{sys.executable}\n'
                'import json, sys\n'
                f'open({str(arguments)!r}, "w").write(json.dumps(sys.argv[1:]))\n'
                'assert "--js-runtimes" not in sys.argv\n'
                'print(json.dumps({"channel_id": "UCNeU-ameY0dcKiltExqvhIw"}))\n'
            )
            executable.chmod(0o755)
            with patch.dict(os.environ, {'PATH': folder}):
                result = await Discovery().youtube_channel_playlist('https://youtube.com/@gog')
            self.assertEqual(result, 'https://www.youtube.com/playlist?list=UUNeU-ameY0dcKiltExqvhIw')
            args = json.loads(arguments.read_text())
            self.assertIn('--ignore-config', args)
            self.assertEqual(args[-1], 'https://www.youtube.com/@gog/videos')

    async def test_subprocess_failure_timeout_and_cancellation(self):
        discovery = Discovery(timeout=0.1)
        with self.assertRaises(DiscoveryError):
            await discovery._run(sys.executable, '-c', 'import sys; sys.exit(1)')
        with self.assertRaises(TimeoutError):
            await discovery._run(sys.executable, '-c', 'import time; time.sleep(10)')
        with tempfile.TemporaryDirectory() as folder:
            marker = str(Path(folder) / 'pid')
            code = ('import os,time,pathlib; pathlib.Path(' + repr(marker) +
                    ').write_text(str(os.getpid())); time.sleep(10)')
            task = asyncio.create_task(Discovery()._run(sys.executable, '-c', code))
            for _ in range(100):
                if Path(marker).exists():
                    break
                await asyncio.sleep(.01)
            pid = int(Path(marker).read_text())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    async def test_real_ffprobe(self):
        import shutil
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.skipTest('ffmpeg and ffprobe required')
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'clip.mp4')
            process = await asyncio.create_subprocess_exec(
                'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=16x16:r=5',
                '-t', '1', '-c:v', 'mpeg4', '-y', path)
            self.assertEqual(await process.wait(), 0)
            result = await Discovery().directory(folder)
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0].source, path)
            self.assertGreater(result[0].duration, 0)


if __name__ == '__main__':
    unittest.main()
