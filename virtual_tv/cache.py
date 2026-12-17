"""Async disk cache for discovery results.

Async methods run filesystem work in a worker thread. Synchronous methods block
the caller and are intended for code already running outside the GUI/event loop.
Use one DiskCache instance per cache file; concurrent operations are serialized. Separate
instances/processes must coordinate writes externally. The cache contains media
sources and titles in plaintext: choose a private directory and do not cache
secrets. No source, key, or filesystem path is logged by this module.
"""

import asyncio
import hashlib
import json
import math
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .discovery import Media


async def run_disk(operation, *args, executor=None):
    """Run one blocking operation without relying on the loop's default executor.

    A caller-provided executor can be reused across operations. Otherwise a
    temporary executor is shut down without waiting; cancelled disk work may
    still finish in its thread.
    """
    owned = executor is None
    if owned:
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='disk-cache')
    try:
        return await asyncio.get_running_loop().run_in_executor(executor, operation, *args)
    finally:
        if owned:
            executor.shutdown(wait=False)


class CacheError(Exception):
    """The cache is unreadable, invalid, or could not be updated."""


@dataclass(frozen=True)
class CachedMedia:
    media: tuple[Media, ...]
    age: float
    stale: bool


class DiskCache:
    """Versioned, size-bounded cache at a caller-provided file path.

    ``await load(key)`` returns CachedMedia (including expired entries) or None.
    ``await store(key, media)`` atomically replaces a successful result, and
    ``await clear()`` explicitly removes the whole cache. Keys are nonempty
    strings; use distinct, canonical keys for different discovery sources.
    TTL controls freshness, not retention: stale results remain playable until
    evicted by a later store or explicitly cleared. Oldest stores are evicted
    first to honor both max_entries and max_bytes. Corrupt or unsupported files
    raise CacheError and are never modified except by an explicit clear().

    Cancellation cannot stop a filesystem operation already running in its
    worker thread. A successful store may therefore finish after cancellation.
    """

    def __init__(self, path, *, ttl=300, max_entries=32, max_bytes=4 * 1024 * 1024):
        if (isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or
                not math.isfinite(ttl) or ttl < 0 or
                isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1 or
                isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 128):
            raise ValueError('Invalid cache settings')
        self.path = Path(path)
        self.ttl = ttl
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    @staticmethod
    def _key(key):
        if not isinstance(key, str) or not key:
            raise ValueError('Cache key must be a nonempty string')
        return hashlib.sha256(key.encode('utf-8')).hexdigest()

    @staticmethod
    def _media(items):
        if not isinstance(items, (list, tuple)):
            raise TypeError('Invalid media tuple')
        result = []
        for item in items:
            if isinstance(item, Media):
                source, title, duration = item.source, item.title, item.duration
                playlist_index = item.playlist_index
            elif (isinstance(item, dict) and
                  set(item) in ({'source', 'title', 'duration'},
                                {'source', 'title', 'duration', 'playlist_index'})):
                source, title, duration = item['source'], item['title'], item['duration']
                playlist_index = item.get('playlist_index')
            else:
                raise ValueError('Invalid media tuple')
            if (not isinstance(source, str) or not source or not isinstance(title, str) or
                    isinstance(duration, bool) or not isinstance(duration, (int, float)) or
                    not math.isfinite(duration) or duration <= 0 or
                    (playlist_index is not None and
                     (isinstance(playlist_index, bool) or not isinstance(playlist_index, int) or
                      playlist_index <= 0))):
                raise ValueError('Invalid media tuple')
            result.append(Media(source, title, duration, playlist_index))
        return tuple(result)

    def _read(self):
        try:
            with self.path.open('rb') as file:
                raw = file.read(self.max_bytes + 1)
        except FileNotFoundError:
            return {}
        except OSError:
            raise CacheError('Cannot read cache') from None
        try:
            if len(raw) > self.max_bytes:
                raise ValueError
            data = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
            if (not isinstance(data, dict) or set(data) != {'version', 'entries'} or
                    type(data['version']) is not int or data['version'] != 1 or
                    not isinstance(data['entries'], dict) or len(data['entries']) > self.max_entries):
                raise ValueError
            for key, entry in data['entries'].items():
                if (len(key) != 64 or any(c not in '0123456789abcdef' for c in key) or
                        not isinstance(entry, dict) or set(entry) != {'stored_at', 'media'}):
                    raise ValueError
                timestamp = entry['stored_at']
                if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or
                        not math.isfinite(timestamp) or timestamp < 0):
                    raise ValueError
                self._media(entry['media'])
            return data['entries']
        except (ValueError, TypeError, UnicodeDecodeError, RecursionError, OverflowError):
            raise CacheError('Invalid or unsupported cache; preserved unchanged') from None

    async def load(self, key):
        """Return the cached tuple and age, even when stale; None means absent."""
        return await run_disk(self.load_sync, key)

    def load_sync(self, key):
        """Load a cache entry synchronously; call outside latency-sensitive threads."""
        return self._load(self._key(key))

    def _load(self, key):
        with self._lock:
            entry = self._read().get(key)
            if entry is None:
                return None
            age = max(0.0, time.time() - entry['stored_at'])
            return CachedMedia(self._media(entry['media']), age, age >= self.ttl)

    async def store(self, key, media):
        """Persist a complete successful discovery result; reject invalid input."""
        await run_disk(self.store_sync, key, media)

    def store_sync(self, key, media):
        """Store a result synchronously; call outside latency-sensitive threads."""
        self._store(self._key(key), media)

    def _store(self, key, media):
        media = self._media(media)
        with self._lock:
            entries = self._read()
            entries[key] = {'stored_at': time.time(), 'media': [
                {'source': item.source, 'title': item.title, 'duration': item.duration,
                 **({'playlist_index': item.playlist_index} if item.playlist_index is not None else {})}
                for item in media]}
            while True:
                raw = json.dumps({'version': 1, 'entries': entries}, ensure_ascii=True,
                                 allow_nan=False, separators=(',', ':')).encode('utf-8')
                if len(entries) <= self.max_entries and len(raw) <= self.max_bytes:
                    break
                candidates = [k for k in entries if k != key]
                if not candidates:
                    raise CacheError('Cache entry exceeds size limit')
                del entries[min(candidates, key=lambda k: entries[k]['stored_at'])]
            temp = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode='wb', dir=self.path.parent, delete=False) as file:
                    temp = file.name
                    file.write(raw)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temp, self.path)
                temp = None
            except OSError:
                raise CacheError('Cannot write cache') from None
            finally:
                if temp is not None:
                    try:
                        os.unlink(temp)
                    except OSError:
                        pass

    async def clear(self):
        """Explicitly remove the cache, including a corrupt or unsupported file."""
        await run_disk(self.clear_sync)

    def clear_sync(self):
        """Remove the cache synchronously; call outside latency-sensitive threads."""
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                raise CacheError('Cannot clear cache') from None
