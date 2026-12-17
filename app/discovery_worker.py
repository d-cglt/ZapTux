"""Run cancellable metadata discovery and disk cache access off the GUI thread."""

import asyncio
import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QLockFile, QThread, Signal

from virtual_tv.cache import CacheError, DiskCache, run_disk
from virtual_tv.discovery import Discovery

log = logging.getLogger(__name__)


class DiscoveryCache:
    """Coordinate disk operations and prevent older workers overwriting newer ones."""

    _instances: ClassVar[dict[Path, 'DiscoveryCache']] = {}
    _instances_lock = threading.Lock()

    @classmethod
    def shared(cls, path):
        path = Path(path).absolute()
        with cls._instances_lock:
            if path not in cls._instances:
                cls._instances[path] = cls(path)
            return cls._instances[path]

    def __init__(self, path):
        self.path = Path(path)
        self.disk = DiskCache(self.path, ttl=300, max_entries=32)
        self._lock = threading.Lock()
        self._sequence = 0
        self._latest = {}

    def begin(self, key):
        with self._lock:
            self._sequence += 1
            self._latest[key] = self._sequence
            return self._sequence

    def _operation(self, operation, key, sequence=None, media=None):
        try:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            if os.name == 'posix':
                os.chmod(self.path.parent, 0o700)
            lock = QLockFile(str(self.path) + '.lock')
            if not lock.tryLock(1000):
                raise CacheError('Cache lock unavailable')
            try:
                if operation == 'load':
                    return self.disk.load_sync(key)
                with self._lock:
                    current = self._latest.get(key) == sequence
                if current:
                    return self.disk.store_sync(key, media)
            finally:
                lock.unlock()
        except (OSError, CacheError, ValueError) as exc:
            log.warning('Discovery cache unavailable: %s', type(exc).__name__)
            return None

    async def load(self, key, *, executor=None):
        return await run_disk(self._operation, 'load', key, executor=executor)

    async def store(self, key, sequence, media, *, executor=None):
        await run_disk(self._operation, 'store', key, sequence, media, executor=executor)


class DiscoveryWorker(QThread):
    result = Signal(int, object, object)
    refreshed = Signal(int, object)
    progress = Signal(int, int, int)
    preview = Signal(int, object, object, object)

    def __init__(self, generation, channel, kind, cache, parent=None, *, force_refresh=False):
        super().__init__(parent)
        self.generation, self.channel, self.kind = generation, channel, kind
        self.force_refresh = force_refresh
        self.cache = cache
        self.key = f'{kind}:{channel.source}'
        self.sequence = cache.begin(self.key)
        self._lock = threading.Lock()
        self._loop = self._task = None
        self._cancelled = False

    def cancel(self):
        with self._lock:
            self._cancelled = True
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)

    def report_progress(self, completed, total):
        """Forward processed YouTube playlist item counts unless cancelled."""
        if (type(completed) is not int or type(total) is not int
                or total <= 0 or not 0 <= completed <= total):
            return
        with self._lock:
            cancelled = self._cancelled
        if not cancelled:
            self.progress.emit(self.generation, completed, total)

    async def _preview_youtube(self, service):
        try:
            start = await service.youtube_random_start(self.channel.source, random.Random())
            anchor_time = time.monotonic()
            with self._lock:
                cancelled = self._cancelled
            if not cancelled:
                self.preview.emit(self.generation, start.media, start.offset, anchor_time)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Preview is advisory; do not expose tool output or interrupt discovery.
            log.exception('YouTube preview failed: %s', type(exc).__name__, exc_info=False)

    async def _discover(self, executor=None):
        loop = asyncio.get_running_loop()
        with self._lock:
            self._loop, self._task = loop, asyncio.current_task()
            cancelled = self._cancelled
        cached = None
        try:
            if cancelled:
                return
            if not self.force_refresh:
                cached = await self.cache.load(self.key, executor=executor)
            if cached is not None:
                self.result.emit(self.generation, cached.media, None)
                if not cached.stale:
                    return
            service = Discovery()
            if self.kind == 'youtube':
                probe = (asyncio.create_task(self._preview_youtube(service))
                         if cached is None else None)
                try:
                    media = await service.youtube(self.channel.source, progress=self.report_progress)
                finally:
                    if probe is not None:
                        probe.cancel()
                        await asyncio.gather(probe, return_exceptions=True)
            else:
                media = await service.directory(self.channel.source)
            with self._lock:
                cancelled = self._cancelled
            if cancelled:
                return
            if cached is None:
                self.result.emit(self.generation, media, None)
            else:
                self.refreshed.emit(self.generation, media)
            await self.cache.store(self.key, self.sequence, media, executor=executor)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            # Exception details may include private URLs or paths.
            log.exception('Discovery failed for channel %s (%s): %s',
                          self.channel.number, self.kind, type(exc).__name__, exc_info=False)
            if cached is None:
                self.result.emit(self.generation, None, str(exc))
        finally:
            with self._lock:
                self._loop = self._task = None

    def run(self):
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='discovery-disk')
        try:
            with asyncio.Runner() as runner:
                runner.run(self._discover(executor))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
