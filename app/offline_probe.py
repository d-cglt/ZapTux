"""Isolated, silent availability checks; this module does not schedule probes.

A successful check is only a point-in-time observation. Discovery must complete
for directories, YouTube playlists and channels; an empty result is offline, but discovery
errors and timeouts are inconclusive. A nonempty collection is live only if its
first discovered candidate passes a silent mpv playback check; a failed check
is inconclusive because other candidates may work. Other playlist types are
unsupported. Playback checks are one-second attempts, not long-term health
checks. They require the mpv executable on PATH, independently of the libmpv
library used by the app; if unavailable the result is inconclusive.
Credentials may still be visible to local users in child process arguments
or to the source server; no tool output is retained or logged.
"""

import asyncio
import json
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from virtual_tv.discovery import (
    Discovery,
    DiscoveryError,
    _playlist_url,
    youtube_channel_url,
)


class _ProbeDiscovery(Discovery):
    async def _run(self, *args, unavailable_id=None):
        # Remain in the probe's process group so the parent can kill every helper.
        try:
            process = await asyncio.create_subprocess_exec(
                *args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL)
            output, _ = await process.communicate()
            if process.returncode:
                raise DiscoveryError('Metadata tool failed')
            return json.loads(output)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise DiscoveryError('Metadata tool unavailable or invalid response') from exc


def _check(kind, source):
    if kind in ('url', 'playlist'):
        try:
            _playlist_url(source)
        except DiscoveryError:
            try:
                parts = urlsplit(source)
                youtube_list = ((parts.hostname or '').lower() in (
                    'youtube.com', 'www.youtube.com', 'm.youtube.com',
                    'music.youtube.com', 'youtu.be', 'www.youtu.be') and
                    'list' in parse_qs(parts.query, keep_blank_values=True))
            except ValueError:
                return None
            if youtube_channel_url(source) and not youtube_list:
                kind = 'youtube_channel'
            elif kind == 'playlist' or youtube_list:
                return None
        else:
            kind = 'youtube'
    if kind in ('directory', 'youtube', 'youtube_channel'):
        async def discover():
            service = _ProbeDiscovery()
            if kind == 'directory':
                return await service.directory(source)
            playlist = (await service.youtube_channel_playlist(source)
                        if kind == 'youtube_channel' else source)
            return await service.youtube(playlist)
        try:
            media = asyncio.run(discover())
            if not media:
                return False
            return True if _play(media[0].source) is True else None
        except Exception:  # noqa: BLE001 - failures are inconclusive and may contain private data
            return None
    if kind not in ('file', 'url'):
        return None
    return _play(source)


def _play(source):
    try:
        result = subprocess.run(
            ['mpv', '--no-config', '--no-terminal', '--vo=null', '--ao=null',
             '--no-audio-display', '--no-osc', '--ytdl=yes', '--length=1',
             '--', source], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=False)
    except OSError:
        return None
    # mpv: 0 = played, 2 = no files played; other failures are infrastructure errors.
    return True if result.returncode == 0 else False if result.returncode == 2 else None


def probe(channel, timeout: float = 30, cancel_event=None):
    """Return True if playable, False if offline, or None if indeterminate.

    This is synchronous; call it from a background worker, not the GUI thread.
    Timeout covers the child process, including discovery and playback. A set
    threading.Event cancels the process group and returns None; cancellation
    is checked at least every 100 ms while waiting for the child.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout must be a positive finite number')
    if cancel_event is not None and cancel_event.is_set():
        return None
    deadline = time.monotonic() + timeout
    try:
        payload = json.dumps([channel.type, channel.source]).encode('utf-8')
        process = subprocess.Popen(
            [sys.executable, '-m', 'app.offline_probe'], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            cwd=Path(__file__).resolve().parent.parent)
    except (OSError, TypeError, ValueError, AttributeError):
        return None
    def stop():
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (cancel_event is not None and cancel_event.is_set()):
            stop()
            return None
        try:
            process.communicate(payload, timeout=min(remaining, 0.1) if cancel_event is not None else remaining)
        except subprocess.TimeoutExpired:
            # communicate retains the input buffer after a timeout.
            payload = None
            continue
        if cancel_event is not None and cancel_event.is_set():
            stop()
            return None
        return {0: True, 2: False}.get(process.returncode)


def _main():
    try:
        kind, source = json.load(sys.stdin)
        result = _check(kind, source)
    except Exception:  # noqa: BLE001 - never emit source or tool details
        result = None
    return 0 if result is True else 2 if result is False else 1


if __name__ == '__main__':
    sys.exit(_main())
