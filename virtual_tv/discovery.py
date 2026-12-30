"""Discover ordered finite media using cancellable external metadata tools."""

import asyncio
import contextvars
import json
import logging
import math
import os
import re
import signal
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ParamSpec, TypeVar
from urllib.parse import parse_qs, urlencode, urlsplit


class DiscoveryError(Exception):
    """Discovery could not produce a trustworthy complete result."""


class ExtractorFailure(DiscoveryError):
    """The metadata tool could not start or returned a failure."""


class InvalidMetadata(DiscoveryError):
    """The metadata tool returned malformed metadata."""


def diagnostic_category(exc):
    """Classify only known exception types, never exception text."""
    if isinstance(exc, asyncio.CancelledError):
        return 'cancelled'
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or isinstance(
            exc.__cause__, (TimeoutError, asyncio.TimeoutError)):
        return 'timeout'
    if isinstance(exc, ExtractorFailure):
        return 'extractor_failure'
    if isinstance(exc, (InvalidMetadata, TypeError, ValueError, KeyError)):
        return 'invalid_metadata'
    return 'other'


class PlaylistChanged(DiscoveryError):
    """The playlist count changed since the session was prepared."""


class _UnavailableVideo(DiscoveryError):
    """A per-video extractor error explicitly identifies a deleted/private video."""


@dataclass(frozen=True)
class Media:
    source: str
    title: str
    duration: float
    playlist_index: int | None = None


@dataclass(frozen=True)
class YouTubeStart:
    playlist_count: int
    index: int
    media: Media
    offset: float


# Extension filtering is intentionally explicit; ffprobe verifies actual video.
_VIDEO_EXTENSIONS = frozenset({'.mp4', '.mkv', '.webm', '.avi', '.mov', '.m4v',
                               '.mpeg', '.mpg', '.ts', '.m2ts', '.ogv', '.wmv', '.flv'})
_UNAVAILABLE_TITLES = frozenset({'[deleted video]', '[private video]'})
_FINITE_LIVE_STATUSES = ('not_live', 'was_live')
_AVAILABLE_STATUSES = ('public', 'unlisted')
_YOUTUBE_START_BATCH_SIZE = 16
_YOUTUBE_BATCH_SIZE = 64
_YOUTUBE_PROGRESS_UPDATES = 100

log = logging.getLogger('zaptux.audio')


def _confirmed_or_missing(metadata, key, values):
    return key not in metadata or metadata[key] in values


def _finite_live(metadata):
    return (('is_live' not in metadata or metadata['is_live'] is False) and
            _confirmed_or_missing(metadata, 'live_status', _FINITE_LIVE_STATUSES))


def _available(metadata):
    return _confirmed_or_missing(metadata, 'availability', _AVAILABLE_STATUSES)
_UNAVAILABLE_ERRORS = frozenset({
    'Private video',
    "Private video. Sign in if you've been granted access to this video",
    'This video has been removed by the uploader',
    'Video unavailable. This video has been removed by the uploader',
})


def _duration(value):
    if isinstance(value, bool):
        raise DiscoveryError('Missing or invalid finite duration')
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DiscoveryError('Missing or invalid finite duration') from exc
    if not math.isfinite(result) or result <= 0:
        raise DiscoveryError('Missing or invalid finite duration')
    return result


def youtube_channel_url(source):
    """Return a canonical channel videos URL, or None for unsupported sources.

    URLs containing a list parameter are left to playlist discovery instead.
    """
    if not isinstance(source, str) or any(c.isspace() or ord(c) < 32 for c in source):
        return None
    try:
        parts = urlsplit(source)
        if (parts.scheme.lower() not in ('http', 'https') or
                (parts.hostname or '').lower() not in
                ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com') or
                parts.username is not None or parts.password is not None or parts.port is not None or
                'list' in parse_qs(parts.query, keep_blank_values=True)):
            return None
        path = parts.path.rstrip('/')
        match = re.fullmatch(r'(/@[A-Za-z0-9._-]+|/channel/UC[A-Za-z0-9_-]{22}|/(?:user|c)/[A-Za-z0-9._-]+)(?:/videos)?', path)
        if match is None:
            return None
        return 'https://www.youtube.com' + match.group(1) + '/videos'
    except ValueError:
        return None


def _playlist_url(source):
    try:
        parts = urlsplit(source)
        host = (parts.hostname or '').lower()
        ids = parse_qs(parts.query).get('list', [])
        if (parts.scheme.lower() not in ('http', 'https') or
                host not in ('youtube.com', 'www.youtube.com', 'm.youtube.com',
                             'music.youtube.com', 'youtu.be', 'www.youtu.be') or
                len(ids) != 1 or not ids[0] or parts.username or parts.password):
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise DiscoveryError('Expected a YouTube URL with one list parameter') from exc
    # Discard video, index and tracking parameters so the entire list is extracted.
    return 'https://www.youtube.com/playlist?' + urlencode({'list': ids[0]})


_P = ParamSpec('_P')
_T = TypeVar('_T')


async def _run_filesystem(operation: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Run blocking filesystem work without the event loop's default executor.

    Cancellation does not stop work already running in the thread; shutdown does
    not wait for it, so a stalled filesystem cannot block the event loop.
    """
    context = contextvars.copy_context()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='discovery-filesystem')
    try:
        return await asyncio.get_running_loop().run_in_executor(
            executor, lambda: context.run(operation, *args, **kwargs))
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _directory_files(source):
    path = Path(source).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise DiscoveryError('Directory source is not a directory')
    return tuple(sorted((p for p in path.iterdir()
                         if p.suffix.lower() in _VIDEO_EXTENSIONS and p.is_file()),
                        key=lambda p: (p.name.casefold(), p.name)))


class Discovery:
    """Loop-bound discovery service. Await methods from an asyncio event loop.

    Successful results are immutable tuples cached for `ttl` seconds; errors and
    cancellations are never cached. `clear()` invalidates the cache. Use a new
    instance per event loop, and cancel outstanding tasks on shutdown.
    """

    def __init__(self, *, ttl: float = 300, cache_size: int = 32, timeout: float = 60,
                 yt_dlp='yt-dlp', ffprobe='ffprobe', youtube_concurrency: int = 4):
        if (not math.isfinite(ttl) or ttl < 0 or cache_size < 0 or
                not math.isfinite(timeout) or timeout <= 0 or
                isinstance(youtube_concurrency, bool) or not isinstance(youtube_concurrency, int) or
                youtube_concurrency < 1):
            raise ValueError('Invalid cache, timeout or concurrency settings')
        self.ttl, self.cache_size, self.timeout = ttl, cache_size, timeout
        self.youtube_concurrency = youtube_concurrency
        self.yt_dlp, self.ffprobe = yt_dlp, ffprobe
        self.diagnostic_callback: Callable[[str, str, float], None] | None = None
        self._cache = OrderedDict()

    def clear(self):
        self._cache.clear()

    async def _cached(self, key, loader, refresh, progress=None):
        now = time.monotonic()
        cached = self._cache.get(key)
        if not refresh and cached and cached[0] > now:
            self._cache.move_to_end(key)
            if progress is not None:
                progress(len(cached[1]), len(cached[1]))
            return cached[1]
        result = await loader()
        if self.ttl and self.cache_size:
            self._cache[key] = (time.monotonic() + self.ttl, result)
            self._cache.move_to_end(key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return result

    def cached_youtube(self, source):
        """Return the last cached result, even if expired, or None if absent."""
        cached = self._cache.get(('youtube', _playlist_url(source)))
        return cached[1] if cached is not None else None

    async def cached_directory(self, source):
        """Return the last cached directory result, even if expired, or None."""
        try:
            key = await _run_filesystem(lambda: str(Path(source).expanduser().resolve()))
        except (OSError, RuntimeError) as exc:
            raise DiscoveryError('Cannot resolve directory') from exc
        cached = self._cache.get(('directory', key))
        return cached[1] if cached is not None else None

    async def youtube(self, source, *, refresh=False, progress=None):
        """Discover a YouTube `list=` URL, preserving playlist order and repeats.

        `progress`, if supplied, is called synchronously with (completed, total):
        initially and periodically as entries complete, including unavailable entries,
        and at completion. A cache hit calls it once with (result length, result length).
        Callback exceptions abort discovery and are not cached. Flat durations are
        used only when live and availability metadata are absent or indicate a finite,
        accessible video; explicit uncertainty requires a per-video lookup. Missing
        fields are accepted even on lookup because YouTube often omits them, so they
        cannot establish certainty that a video is finite or accessible.
        """
        url = _playlist_url(source)
        return await self._cached(('youtube', url), lambda: self._youtube(url, progress), refresh, progress)

    @contextmanager
    def diagnostic_stage(self, stage, *, deferred_cancellation=None):
        started = time.monotonic()
        result = ['success']
        try:
            yield result
        except BaseException as exc:
            result[0] = diagnostic_category(exc)
            raise
        finally:
            event = (stage, result[0], max(0.0, time.monotonic() - started))
            if result[0] == 'cancelled' and deferred_cancellation is not None:
                deferred_cancellation.append(event)
            else:
                callback = getattr(self, 'diagnostic_callback', None)
                if callback is not None:
                    callback(*event)

    async def youtube_channel_playlist(self, source):
        """Resolve a channel URL to its canonical uploads playlist URL.

        Raises DiscoveryError for unsupported URLs, failed extraction, or invalid
        channel metadata. Results are not cached; cancellation propagates.
        """
        url = youtube_channel_url(source)
        if url is None:
            raise DiscoveryError('Expected a YouTube channel videos URL without a playlist')
        try:
            data = await self._run(self.yt_dlp, '--ignore-config', '--no-warnings',
                                   '--no-ignore-errors', '--flat-playlist', '--dump-single-json',
                                   '--playlist-items', '1', '--', url)
        except (TimeoutError, asyncio.TimeoutError) as exc:  # noqa: UP041 - distinct on Python 3.10
            raise DiscoveryError('YouTube channel metadata request timed out') from exc
        channel_id = data.get('channel_id') if isinstance(data, dict) else None
        if not isinstance(channel_id, str) or re.fullmatch(r'UC[A-Za-z0-9_-]{22}', channel_id) is None:
            raise InvalidMetadata('Invalid YouTube channel metadata')
        return 'https://www.youtube.com/playlist?list=UU' + channel_id[2:]

    async def _youtube_start_items(self, url, first, last, expected_count=None, *, allow_short=False):
        selection = str(first) if first == last else f'{first}:{last}'
        data = await self._run(self.yt_dlp, '--ignore-config', '--no-warnings',
                               '--no-ignore-errors', '--flat-playlist', '--dump-single-json',
                               '--playlist-items', selection, '--', url)
        if not isinstance(data, dict):
            raise InvalidMetadata('Invalid YouTube playlist metadata')
        count = data.get('playlist_count')
        entries = data.get('entries')
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise InvalidMetadata('Invalid or inconsistent YouTube playlist metadata')
        if expected_count is not None and count != expected_count:
            raise PlaylistChanged('YouTube playlist count changed')
        expected_length = max(0, min(last, count) - first + 1) if allow_short else last - first + 1
        if count < 1 or not isinstance(entries, list) or len(entries) != expected_length:
            raise InvalidMetadata('Invalid or inconsistent YouTube playlist metadata')
        for index, entry in enumerate(entries, first):
            if not isinstance(entry, dict):
                raise InvalidMetadata('Invalid YouTube playlist metadata')
            if 'playlist_index' in entry and (isinstance(entry['playlist_index'], bool) or
                    not isinstance(entry['playlist_index'], int) or entry['playlist_index'] != index):
                raise InvalidMetadata('Inconsistent YouTube playlist index')
        return count, entries

    async def youtube_items(self, source, indices, expected_count):
        """Fetch requested 1-based positions as ordered ``(index, Media | None)`` pairs.

        Duplicate positions are preserved; unavailable videos have a None value.
        Each nonempty request verifies the playlist count. Results are not cached.
        """
        url = _playlist_url(source)
        if isinstance(expected_count, bool) or not isinstance(expected_count, int) or expected_count < 1:
            raise DiscoveryError('Invalid expected YouTube playlist count')
        indices = tuple(indices)
        if any(isinstance(index, bool) or not isinstance(index, int) or
               index < 1 or index > expected_count for index in indices):
            raise DiscoveryError('Invalid YouTube playlist index')

        async def lookup():
            requested = sorted(set(indices))
            result = {}
            pos = 0
            while pos < len(requested):
                first = requested[pos]
                end = pos + 1
                while (end < len(requested) and requested[end] == requested[end - 1] + 1 and
                       end - pos < _YOUTUBE_START_BATCH_SIZE):
                    end += 1
                _, entries = await self._youtube_start_items(url, first, requested[end - 1], expected_count)
                for index, entry in zip(requested[pos:end], entries):
                    try:
                        media = await self._youtube_entry(entry)
                    except (TypeError, ValueError, KeyError) as exc:
                        raise DiscoveryError('Invalid YouTube playlist metadata') from exc
                    result[index] = replace(media, playlist_index=index) if media is not None else None
                pos = end
            return tuple((index, result[index]) for index in indices)

        try:
            return await asyncio.wait_for(lookup(), self.timeout)
        except (TimeoutError, asyncio.TimeoutError) as exc:  # noqa: UP041 - distinct on Python 3.10
            raise DiscoveryError('YouTube items request timed out') from exc

    async def youtube_snapshot(self, source, max_items=10000):
        """Return current video URLs by position, without per-video extraction.

        Verify the complete flat result with a final count probe. Equal-count
        edits and changes during extraction that restore the count are invisible.
        """
        url = _playlist_url(source)

        async def lookup():
            data = await self._run(self.yt_dlp, '--ignore-config', '--no-warnings',
                                   '--no-ignore-errors', '--flat-playlist', '--dump-single-json',
                                   '--', url)
            if not isinstance(data, dict) or not isinstance(data.get('entries'), list):
                raise DiscoveryError('Invalid YouTube playlist metadata')
            entries = data['entries']
            if not entries or len(entries) > max_items:
                raise DiscoveryError('Invalid YouTube playlist snapshot size')
            count = data.get('playlist_count')
            if count is not None:
                if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                    raise DiscoveryError('Invalid YouTube playlist count')
                if count != len(entries):
                    raise PlaylistChanged('Inconsistent YouTube playlist count')
            result = []
            for index, entry in enumerate(entries, 1):
                if not isinstance(entry, dict):
                    raise DiscoveryError('Invalid YouTube playlist metadata')
                entry_index = entry.get('playlist_index', index)
                if isinstance(entry_index, bool) or entry_index != index:
                    raise DiscoveryError('Inconsistent YouTube playlist index')
                if (str(entry.get('title', '')).strip().lower() in _UNAVAILABLE_TITLES or
                        not _available(entry)):
                    result.append(None)
                    continue
                video_id = entry.get('id')
                if not isinstance(video_id, str) or not video_id or not all(
                        c.isascii() and (c.isalnum() or c in '_-') for c in video_id):
                    raise DiscoveryError('Invalid YouTube video identity')
                result.append('https://www.youtube.com/watch?' + urlencode({'v': video_id}))
            await self._youtube_start_items(url, 1, 1, len(entries))
            return tuple(result)

        try:
            return await asyncio.wait_for(lookup(), self.timeout)
        except (TimeoutError, asyncio.TimeoutError) as exc:  # noqa: UP041 - distinct on Python 3.10
            raise DiscoveryError('YouTube snapshot request timed out') from exc

    async def youtube_random_start(self, source, rng):
        """Choose a playable video from the first 16 positions and a random offset.

        Candidates are tried in random order without replacement. If none are
        available, fail rather than scan the rest of the playlist. A reliable
        total count and a complete first page are required. Results are not cached.
        ``rng`` supplies ``randrange(start, stop)`` and ``random()``.
        """
        with self.diagnostic_stage('playlist_resolution'):
            url = _playlist_url(source)

        deferred_cancellation = []

        async def request(stage, first, last):
            started = time.monotonic()
            log.info('youtube random-start playlist %s started', stage)
            outcome = 'success'
            try:
                with self.diagnostic_stage('first_page', deferred_cancellation=deferred_cancellation):
                    return await self._youtube_start_items(url, first, last, allow_short=True)
            except asyncio.CancelledError:
                outcome = 'cancelled'
                raise
            except (TimeoutError, asyncio.TimeoutError):  # noqa: UP041 - distinct on Python 3.10
                outcome = 'timeout'
                raise
            except Exception:
                outcome = 'failure'
                raise
            finally:
                if outcome != 'cancelled':
                    log.info('youtube random-start playlist %s outcome=%s elapsed=%.3fs',
                             stage, outcome, time.monotonic() - started)

        async def lookup():
            count, entries = await request('batch', 1, _YOUTUBE_START_BATCH_SIZE)
            candidates = list(enumerate(entries, 1))
            while candidates:
                index, entry = candidates.pop(rng.randrange(0, len(candidates)))
                try:
                    with self.diagnostic_stage('video_metadata',
                                               deferred_cancellation=deferred_cancellation) as result:
                        media = await self._youtube_entry(entry)
                        if media is None:
                            result[0] = 'unavailable'
                except (TypeError, ValueError, KeyError) as exc:
                    raise DiscoveryError('Invalid YouTube playlist metadata') from exc
                if media is not None:
                    media = replace(media, playlist_index=index)
                    return YouTubeStart(count, index, media, rng.random() * media.duration)
            raise DiscoveryError('YouTube playlist has no available videos in the first 16 entries')

        def report_deferred(outcome):
            callback = getattr(self, 'diagnostic_callback', None)
            for stage, _cancelled, elapsed in deferred_cancellation:
                if stage == 'first_page':
                    log.info('youtube random-start playlist batch outcome=%s elapsed=%.3fs', outcome, elapsed)
                if callback is not None:
                    callback(stage, outcome, elapsed)

        try:
            return await asyncio.wait_for(lookup(), self.timeout)
        except (TimeoutError, asyncio.TimeoutError) as exc:  # noqa: UP041 - distinct on Python 3.10
            report_deferred('timeout')
            log.info('youtube random-start outcome=timeout')
            raise DiscoveryError('YouTube start request timed out') from exc
        except asyncio.CancelledError:
            report_deferred('cancelled')
            raise

    async def directory(self, source, *, refresh=False):
        """Discover non-recursive local video files in case-insensitive name order."""
        # Resolving and scanning potentially slow filesystems must not block the GUI.
        try:
            key = await _run_filesystem(lambda: str(Path(source).expanduser().resolve(strict=True)))
        except (OSError, RuntimeError) as exc:
            raise DiscoveryError('Cannot access directory') from exc
        return await self._cached(('directory', key), lambda: self._directory(key), refresh)

    async def _run(self, *args, unavailable_id=None):
        try:
            process = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=True)
        except OSError as exc:
            raise ExtractorFailure(f'Cannot start metadata tool: {args[0]}') from exc
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), self.timeout)
        except BaseException:
            # Kill the process group too: extractors may launch helper processes.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.communicate()
            raise
        if process.returncode:
            # Only recognize exact per-video extractor messages; never expose stderr.
            if unavailable_id is not None:
                prefix = f'ERROR: [youtube] {unavailable_id}: '
                lines = stderr.decode('utf-8', errors='replace').splitlines()
                if len(lines) == 1 and lines[0].startswith(prefix) and lines[0][len(prefix):] in _UNAVAILABLE_ERRORS:
                    raise _UnavailableVideo('Video is deleted or private')
            # Tool output may contain private URLs or paths; do not expose it.
            raise ExtractorFailure(f'Metadata tool failed: {args[0]} (exit {process.returncode})')
        try:
            return json.loads(stdout)
        except (ValueError, UnicodeDecodeError) as exc:
            raise InvalidMetadata(f'Invalid metadata from {args[0]}') from exc

    async def _youtube_entry(self, entry):
        if not isinstance(entry, dict):
            raise TypeError
        if (str(entry.get('title', '')).strip().lower() in _UNAVAILABLE_TITLES or
                entry.get('availability') == 'private'):
            return
        video_id = entry.get('id')
        if not isinstance(video_id, str) or not video_id or not all(c.isascii() and (c.isalnum() or c in '_-') for c in video_id):
            raise ValueError
        video_url = 'https://www.youtube.com/watch?' + urlencode({'v': video_id})
        duration = entry.get('duration')
        if (isinstance(duration, (int, float)) and not isinstance(duration, bool) and
                _finite_live(entry) and _available(entry)):
            try:
                duration = _duration(duration)
            except DiscoveryError:
                pass
            else:
                return Media(video_url, str(entry.get('title') or video_id), duration)
        try:
            video = await self._run(self.yt_dlp, '--ignore-config', '--no-warnings',
                                    '--no-ignore-errors', '--no-playlist', '--dump-single-json', '--',
                                    video_url, unavailable_id=video_id)
        except _UnavailableVideo:
            return
        if not isinstance(video, dict):
            raise TypeError
        if (video.get('availability') == 'private' or
                str(video.get('title', '')).strip().lower() in _UNAVAILABLE_TITLES):
            return
        if not _finite_live(video):
            raise DiscoveryError('Video live status is not confirmed finite')
        if not _available(video):
            raise DiscoveryError('Video availability is not confirmed accessible')
        return Media(video_url, str(video.get('title') or video_id), _duration(video.get('duration')))

    async def _youtube(self, url, progress=None):
        try:
            data = await self._run(self.yt_dlp, '--ignore-config', '--no-warnings',
                                   '--no-ignore-errors', '--flat-playlist', '--dump-single-json',
                                   '--', url)
            entries = data['entries']
            if not isinstance(entries, list):
                raise TypeError
            count = data.get('playlist_count')
            if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < len(entries)):
                raise ValueError
            indices = []
            previous = 0
            for entry in entries:
                if not isinstance(entry, dict):
                    raise TypeError
                index = entry.get('playlist_index')
                if index is not None:
                    if (isinstance(index, bool) or not isinstance(index, int) or index <= previous or
                            (count is not None and index > count)):
                        raise ValueError
                    previous = index
                indices.append(index)
            complete = ((count is None or count == len(entries)) and
                        all(index is None or index == position
                            for position, index in enumerate(indices, 1)))
            if complete:
                indices = list(range(1, len(entries) + 1))
            result: list[Media | None] = [None] * len(entries)
            completed = 0
            if progress is not None:
                progress(0, len(entries))

            async def process(index, entry):
                media = await self._youtube_entry(entry)
                result[index] = replace(media, playlist_index=indices[index]) if media is not None else None

            pending = iter(enumerate(entries))
            progress_step = max(1, (len(entries) + _YOUTUBE_PROGRESS_UPDATES - 1) // _YOUTUBE_PROGRESS_UPDATES)

            async def worker():
                nonlocal completed
                batch = 0
                for index, entry in pending:
                    await process(index, entry)
                    completed += 1
                    if progress is not None and (completed % progress_step == 0 or completed == len(entries)):
                        progress(completed, len(entries))
                    batch += 1
                    if batch == _YOUTUBE_BATCH_SIZE:
                        batch = 0
                        await asyncio.sleep(0)

            workers = [asyncio.create_task(worker()) for _ in range(min(self.youtube_concurrency, len(entries)))]
            try:
                await asyncio.gather(*workers)
            except BaseException:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                raise
            return tuple(item for item in result if item is not None)
        except (KeyError, TypeError, ValueError) as exc:
            raise DiscoveryError('Invalid YouTube playlist metadata') from exc
        except (TimeoutError, asyncio.TimeoutError) as exc:  # noqa: UP041 - distinct on Python 3.10
            raise DiscoveryError('YouTube metadata request timed out') from exc

    async def _directory(self, source):
        try:
            files = await _run_filesystem(_directory_files, source)
            result = []
            for path in files:
                data = await self._run(self.ffprobe, '-v', 'error', '-show_entries',
                                       'format=duration:stream=codec_type', '-of', 'json', str(path))
                if not isinstance(data, dict) or not isinstance(data.get('streams'), list):
                    raise DiscoveryError('Invalid local media metadata')
                if not any(stream.get('codec_type') == 'video' for stream in data['streams'] if isinstance(stream, dict)):
                    continue
                metadata = data.get('format')
                if not isinstance(metadata, dict):
                    raise DiscoveryError('Invalid local media metadata')
                result.append(Media(str(path), path.name, _duration(metadata.get('duration'))))
            return tuple(result)
        except (TimeoutError, asyncio.TimeoutError) as exc:  # noqa: UP041 - distinct on Python 3.10
            raise DiscoveryError('Local metadata request timed out') from exc
        except (OSError, RuntimeError) as exc:
            raise DiscoveryError('Cannot scan directory') from exc
