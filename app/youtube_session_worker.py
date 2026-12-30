"""Incrementally prepare a cancellable, rolling YouTube session off the GUI thread."""

import asyncio
import math
import random
import threading
import time
from collections import defaultdict, deque
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace

from PySide6.QtCore import QThread, Signal

from virtual_tv.discovery import (
    Discovery,
    DiscoveryError,
    Media,
    PlaylistChanged,
    diagnostic_category,
    youtube_channel_url,
)

COVERAGE_SECONDS = 10800

MAX_OCCURRENCES = 10000
MAX_DISCOVERY_ATTEMPTS = 3


@dataclass(frozen=True)
class ResolvedItems(Mapping):
    """Immutable, copy-safe index-to-Media-or-None mapping."""

    entries: tuple[tuple[int, Media | None], ...] = ()

    def __getitem__(self, key):
        for index, media in self.entries:
            if index == key:
                return media
        raise KeyError(key)

    def __iter__(self):
        return (index for index, _ in self.entries)

    def __len__(self):
        return len(self.entries)


@dataclass(frozen=True)
class YouTubeSessionCursor:
    """Snapshot after the start or an emitted batch; positions are zero-based."""

    count: int
    order: tuple[int, ...]
    next_position: int
    resolved: ResolvedItems
    scheduled_duration: float


class YouTubeSessionWorker(QThread):
    session_started = Signal(int, object, object, object)
    batch = Signal(int, object, object)
    failed = Signal(int, str)

    def __init__(self, generation, channel, cursor=None, anchor_time=None, parent=None):
        super().__init__(parent)
        self.generation, self.channel = generation, channel
        self.cursor, self.anchor_time = cursor, anchor_time
        self._lock = threading.Lock()
        self._loop = self._task = None
        self._cancelled = False
        self._diagnostics = deque(maxlen=200)
        self._diagnostics_lock = threading.Lock()

    def _record_diagnostic(self, stage, outcome, elapsed):
        with self._diagnostics_lock:
            self._diagnostics.append((stage, outcome, elapsed))

    @contextmanager
    def _diagnostic_stage(self, stage):
        started = time.monotonic()
        outcome = 'success'
        try:
            yield
        except BaseException as exc:
            outcome = diagnostic_category(exc)
            raise
        finally:
            self._record_diagnostic(stage, outcome, max(0.0, time.monotonic() - started))

    def take_diagnostics(self):
        with self._diagnostics_lock:
            events = tuple(self._diagnostics)
            self._diagnostics.clear()
        return events

    def cancel(self):
        with self._lock:
            self._cancelled = True
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)

    def _is_cancelled(self):
        with self._lock:
            return self._cancelled

    async def _prepare(self):
        with self._lock:
            self._loop, self._task = asyncio.get_running_loop(), asyncio.current_task()
            cancelled = self._cancelled
        try:
            if cancelled:
                return
            service = Discovery()
            if self.cursor is None:
                service.diagnostic_callback = self._record_diagnostic
            source = self.channel.source
            if youtube_channel_url(source) is not None:
                for attempt in range(MAX_DISCOVERY_ATTEMPTS):
                    try:
                        with self._diagnostic_stage('channel_resolution'):
                            source = await service.youtube_channel_playlist(source)
                        break
                    except DiscoveryError:
                        if self._is_cancelled():
                            raise asyncio.CancelledError
                        if attempt + 1 == MAX_DISCOVERY_ATTEMPTS:
                            raise
            if self._is_cancelled():
                return
            cursor, anchor = self.cursor, self.anchor_time
            if cursor is None:
                rng = random.Random()
                for attempt in range(MAX_DISCOVERY_ATTEMPTS):
                    try:
                        with self._diagnostic_stage('startup'):
                            start = await service.youtube_random_start(source, rng)
                        break
                    except DiscoveryError:
                        if self._is_cancelled():
                            raise asyncio.CancelledError
                        if attempt + 1 == MAX_DISCOVERY_ATTEMPTS:
                            raise
                else:
                    raise DiscoveryError('YouTube start attempts exhausted')
                anchor = time.monotonic()
                order = list(range(1, start.playlist_count + 1))
                if self.channel.shuffle:
                    rng.shuffle(order)
                position = order.index(start.index)
                order = tuple(order[position:] + order[:position])
                cursor = YouTubeSessionCursor(start.playlist_count, order, 1 % len(order),
                                              ResolvedItems(((start.index, start.media),)),
                                              start.media.duration - start.offset)
                if self._is_cancelled():
                    return
                service.diagnostic_callback = None
                self.session_started.emit(self.generation, start, anchor, cursor)
            elif anchor is None:
                raise ValueError('anchor_time is required when resuming a session')

            resolved = dict(cursor.resolved.entries)
            position, duration = cursor.next_position, cursor.scheduled_duration
            skipped = occurrences = changes = 0
            # A resumed cursor may be fully cached, so probe once even if no
            # unresolved index would otherwise cause a count check.
            probe = self.cursor is not None
            while duration < COVERAGE_SECONDS + max(0, time.monotonic() - anchor):
                if self._is_cancelled():
                    return
                index = cursor.order[position]
                try:
                    if probe or index not in resolved:
                        for attempt in range(MAX_DISCOVERY_ATTEMPTS):
                            try:
                                items = await service.youtube_items(source, (index,), cursor.count)
                                if len(items) != 1 or items[0][0] != index:
                                    raise DiscoveryError('Invalid YouTube items response')
                                break
                            except PlaylistChanged:
                                raise
                            except DiscoveryError:
                                if self._is_cancelled():
                                    raise asyncio.CancelledError
                                if attempt + 1 == MAX_DISCOVERY_ATTEMPTS:
                                    raise
                        else:
                            raise DiscoveryError('YouTube item attempts exhausted')
                        if index not in resolved or items[0][1] is None:
                            resolved[index] = items[0][1]
                        probe = False
                except PlaylistChanged:
                    while True:
                        if self._is_cancelled():
                            return
                        changes += 1
                        if changes > MAX_DISCOVERY_ATTEMPTS:
                            raise DiscoveryError('YouTube playlist recovery attempts exhausted')
                        try:
                            snapshot = await service.youtube_snapshot(source)
                            break
                        except DiscoveryError:
                            if self._is_cancelled():
                                raise asyncio.CancelledError
                            continue
                    if self._is_cancelled():
                        return
                    if not snapshot or len(snapshot) > MAX_OCCURRENCES:
                        raise DiscoveryError('Invalid YouTube playlist snapshot')
                    # Unknown old entries cannot be distinguished from additions.
                    # Retain only identities resolved before the change.
                    by_source = defaultdict(deque)
                    for new_index, video_source in enumerate(snapshot, 1):
                        if video_source is not None:
                            by_source[video_source].append(new_index)
                    order, retained = [], {}
                    for old_index in cursor.order[position:] + cursor.order[:position]:
                        media = resolved.get(old_index)
                        if media is not None and by_source[media.source]:
                            new_index = by_source[media.source].popleft()
                            order.append(new_index)
                            retained[new_index] = replace(media, playlist_index=new_index)
                    if not order:
                        raise DiscoveryError('No known videos remain in YouTube playlist')
                    resolved = retained
                    cursor = YouTubeSessionCursor(len(snapshot), tuple(order), 0,
                                                  ResolvedItems(tuple(resolved.items())), duration)
                    position = skipped = 0
                    probe = False
                    self.batch.emit(self.generation, (), cursor)
                    continue
                if self._is_cancelled():
                    return
                media = resolved[index]
                position = (position + 1) % len(cursor.order)
                if media is None:
                    skipped += 1

                else:
                    skipped = 0
                    if not math.isfinite(media.duration) or media.duration <= 0:
                        raise DiscoveryError('Invalid YouTube video duration')
                    if occurrences >= MAX_OCCURRENCES:
                        raise DiscoveryError('YouTube session occurrence limit exceeded')
                    occurrences += 1
                    duration += media.duration
                snapshot = YouTubeSessionCursor(cursor.count, cursor.order, position,
                                                ResolvedItems(tuple(resolved.items())), duration)
                self.batch.emit(self.generation, (media,) if media is not None else (), snapshot)
                if skipped >= len(cursor.order):
                    raise DiscoveryError('YouTube playlist has no available videos')
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            pass

        except Exception:  # noqa: BLE001 - prevent worker failures from leaking private URLs
            if not self._is_cancelled():
                self.failed.emit(self.generation, 'Unable to prepare YouTube session')
        finally:
            with self._lock:
                self._loop = self._task = None

    def run(self):
        asyncio.run(self._prepare())
