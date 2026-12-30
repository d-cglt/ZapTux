# Virtual-TV metadata discovery

`Discovery` provides independent asynchronous metadata lookup; it does not play media or integrate with the application. It needs `yt-dlp` on PATH for YouTube and `ffprobe` for directories. YouTube extraction may also require yt-dlp's current JavaScript runtime and supporting components. No new Python dependency is required.

```python
from virtual_tv import Discovery, DiscoveryError

service = Discovery(ttl=300, cache_size=32, timeout=60)
try:
    videos = await service.youtube('https://www.youtube.com/playlist?list=...')
    local = await service.directory('/path/to/videos')
except DiscoveryError as error:
    print(error)
# Each result is an immutable tuple of Media(source, title, duration).
```

Run the coroutine on an asyncio event loop integrated with Qt or in a dedicated worker thread; do not call `asyncio.run()` on the GUI thread. Create and cancel tasks on that loop. Cancellation propagates and terminates the active tool's process group; callers must await cancelled tasks. Directory filesystem operations use an explicit thread executor: cancelling a lookup cannot interrupt a filesystem call already running there. Use one service per event loop.

`youtube_channel_url(source)` (also exported from `virtual_tv`) returns a canonical `https://www.youtube.com/.../videos` URL for supported channel URLs, or `None` otherwise. It accepts channel handles, `/channel/UC...`, `/user/...`, and `/c/...`, optionally followed by `/videos`; other channel tabs and URLs containing a `list` parameter are not channel sources. `await service.youtube_channel_playlist(source)` resolves a supported channel URL to its canonical uploads playlist URL using a flat yt-dlp lookup limited to item 1. It raises `DiscoveryError` for unsupported URLs, invalid channel metadata, extraction failures, or timeouts; cancellation propagates. The result is not cached and can be passed to the existing playlist APIs. Channel resolution does not require `playlist_count`.

YouTube list URLs are normalized to the whole playlist. Order and duplicates are preserved. Finite durations from flat playlist metadata are used directly; entries needing more information are resolved concurrently with a bounded worker count. Flat metadata may omit availability or live-status fields, so those entries cannot be guaranteed playable without a separate lookup. Progress reports count processed entries after the initial playlist metadata arrives. Entries explicitly marked `[Deleted video]` or `[Private video]`, or reported as private in metadata, are excluded. Per-video errors with exact known yt-dlp messages for private videos or videos removed by the uploader are also excluded. Other extraction failures, including unrecognized unavailable-video messages, fail the entire lookup rather than guessing. Live, unknown, zero and non-finite durations fail discovery. A transient failure never yields a partial list. Site behavior and the installed yt-dlp version may affect availability and completeness; no live YouTube test is claimed.

For a new session start, `await service.youtube_random_start(url, rng)` takes an RNG such as `random.Random()` and returns a `YouTubeStart` with the full reported `playlist_count`, the playable `index`, `media`, and an offset in seconds. It fetches up to the first 16 positions and tries them in random order without replacement, selecting a random offset in the first usable video. It has an overall timeout and raises `DiscoveryError` if none of those entries is usable or if extraction fails; later entries are not tried during startup. This initial selection is restricted to the first 16 positions, not the full playlist.

Directories are non-recursive and sorted by case-folded filename, then filename. Only common video extensions are probed, and files without a video stream are excluded. Probe failures fail the lookup. File changes are not automatically observed while cached. Results (including empty results) have a bounded, in-memory TTL cache; `refresh=True` bypasses it and `clear()` removes cached entries. Failed refreshes and expired entries retain the last successful result until eviction or clearing; callers can explicitly retrieve it with `cached_youtube(url)` or `await cached_directory(path)` (both return `None` when absent). These methods may return stale data and do not initiate discovery. Concurrent calls are independent, and `clear()` does not cancel in-flight calls. Timeouts apply per external tool invocation, not to the whole playlist; callers can impose an overall deadline with `asyncio.wait_for()`.

Run tests from the project root: `python3 -m unittest discover -s virtual_tv -t . -v`.
