"""Bounded, private restart snapshots for virtual-TV sessions.

Snapshots are disposable cache data, not configuration. Only clean shutdown is
checkpointed; wall time bridges processes, while live sessions use monotonic time.
"""

import hashlib
import json
import math
import os
import tempfile
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QThread

from app.youtube_session_worker import ResolvedItems, YouTubeSessionCursor
from virtual_tv.cache import DiskCache
from virtual_tv.session import INACTIVITY_SECONDS, Session

MAX_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 10000


def key(channel):
    identity = asdict(channel)
    identity.pop('offline_count')
    identity.pop('offline_last_date')
    return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def snapshot(sessions, monotonic, wall):
    entries = {}
    for channel, session in sessions.items():
        if isinstance(session, Session) and session._order is None:
            continue
        departed = session._departed
        if session._watching:
            departed = monotonic
        elif departed is None:
            continue
        departed = float(departed)
        if monotonic - departed >= INACTIVITY_SECONDS:
            continue
        common = {'saved': wall, 'away': max(0, monotonic - departed),
                  'anchor_age': monotonic - float(session._anchor_time)}
        if isinstance(session, Session):
            order = session._order
            if order is None:
                continue
            common.update(kind='folder', media=[asdict(m) for m in session.media],
                          order=list(order), position=float(session._anchor_position))
        else:
            cursor = session.cursor
            common.update(kind='youtube', media=[asdict(m) for m in session._media],
                          offset=float(session._anchor_offset), count=cursor.count,
                          order=list(cursor.order), next=cursor.next_position,
                          resolved=[[i, asdict(m) if m else None] for i, m in cursor.resolved.entries],
                          duration=cursor.scheduled_duration)
        entries[key(channel)] = common
    return {'version': 1, 'entries': entries}


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('invalid number')
    return float(value)


def _media(data, channel, youtube):
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_ITEMS:
        raise ValueError('invalid media')
    media = DiskCache._media(data)
    for item in media:
        if youtube:
            url = urlsplit(item.source)
            query = parse_qs(url.query, keep_blank_values=True)
            ids = query.get('v', [])
            if (url.scheme != 'https' or url.netloc != 'www.youtube.com' or url.path != '/watch'
                    or url.fragment or set(query) != {'v'} or len(ids) != 1 or not ids[0]
                    or not all(c.isascii() and (c.isalnum() or c in '_-') for c in ids[0])):
                raise ValueError('unsafe URL')
        else:
            root = Path(channel.source).expanduser().resolve()
            if not Path(item.source).is_absolute() or not Path(item.source).resolve().is_relative_to(root):
                raise ValueError('unsafe path')
    return media


def restore(data, channels, monotonic, wall, youtube_class):
    result = {}
    if not isinstance(data, dict) or set(data) != {'version', 'entries'} or data['version'] != 1 or not isinstance(data['entries'], dict) or len(data['entries']) > 256:
        return result
    for channel in channels:
        try:
            item = data['entries'].get(key(channel))
            if not isinstance(item, dict):
                continue
            saved = _number(item['saved'])
            elapsed = wall - saved
            if elapsed < 0 or _number(item['away']) + elapsed >= INACTIVITY_SECONDS:
                continue
            age = _number(item['anchor_age']) + elapsed
            anchor = monotonic - age
            kind = item['kind']
            if kind == 'folder' and channel.type == 'directory':
                media = _media(item['media'], channel, False)
                order = item['order']
                if (not isinstance(order, list) or not 1 <= len(order) <= len(media)
                        or any(type(i) is not int or not 0 <= i < len(media) for i in order)
                        or len(set(order)) != len(order)):
                    raise ValueError('invalid order')
                session = Session(media, shuffle=channel.shuffle)
                session._order = tuple(order)
                session._duration = sum((session._durations[i] for i in order), Fraction())
                session._anchor_position = Fraction(_number(item['position']))
                session._anchor_time = anchor
                session._last_time = monotonic
                session._watching = False
                session._departed = monotonic - (_number(item['away']) + elapsed)
                session.generation = 1
            elif kind == 'youtube' and channel.type in ('url', 'playlist'):
                media = _media(item['media'], channel, True)
                count, order, next_position = item['count'], item['order'], item['next']
                if (type(count) is not int or not 1 <= count <= MAX_ITEMS or not isinstance(order, list)
                        or not 1 <= len(order) <= count
                        or any(type(i) is not int or not 1 <= i <= count for i in order)
                        or len(set(order)) != len(order)
                        or type(next_position) is not int or not 0 <= next_position < len(order)):
                    raise ValueError('invalid cursor')
                resolved = item['resolved']
                if not isinstance(resolved, list) or len(resolved) > count:
                    raise ValueError('invalid resolved')
                pairs = []
                for pair in resolved:
                    if not isinstance(pair, list) or len(pair) != 2 or type(pair[0]) is not int or not 1 <= pair[0] <= count:
                        raise ValueError('invalid resolved')
                    pairs.append((pair[0], None if pair[1] is None else _media([pair[1]], channel, True)[0]))
                if len({i for i, _ in pairs}) != len(pairs):
                    raise ValueError('duplicate index')
                offset = _number(item['offset'])
                duration = _number(item['duration'])
                if offset >= media[0].duration or not math.isclose(duration, sum(m.duration for m in media) - offset, rel_tol=1e-9, abs_tol=1e-5):
                    raise ValueError('invalid duration')
                cursor = YouTubeSessionCursor(count, tuple(order), next_position, ResolvedItems(tuple(pairs)), duration)
                session = youtube_class(media[0], offset, anchor, cursor)
                session.append(media[1:])
                session._last_time = monotonic
                session._watching = False
                session._departed = monotonic - (_number(item['away']) + elapsed)
            else:
                continue
            result[channel] = session
        except (ValueError, TypeError, KeyError, OverflowError, OSError, RecursionError):
            continue
    return result


def load(path):
    try:
        with Path(path).open('rb') as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        return json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None


def save(path, data):
    try:
        raw = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode()
        if len(raw) > MAX_BYTES or len(data['entries']) > 256:
            raw = b'{"version":1,"entries":{}}'
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == 'posix':
            os.chmod(path.parent, 0o700)
        name = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
                name = file.name
                file.write(raw)
                file.flush()
                os.fsync(file.fileno())
            os.replace(name, path)
            name = None
        finally:
            if name is not None:
                os.unlink(name)
    except (OSError, ValueError, TypeError, OverflowError):
        pass


class SaveWorker(QThread):
    def __init__(self, path, data, parent=None):
        super().__init__(parent)
        self.path, self.data = path, data

    def run(self):
        save(self.path, self.data)
