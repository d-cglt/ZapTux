"""In-memory virtual-TV session for one channel, with no I/O or persistence.

Supply the complete ordered discovery result when constructing a session. Create a
new instance when the playlist or shuffle setting changes. Times are finite Unix
seconds (or any consistent seconds-based clock); calls must be chronological.
"""

import random
import time
from dataclasses import dataclass, field
from fractions import Fraction

from virtual_tv.discovery import Media

INACTIVITY_SECONDS = 3 * 60 * 60


def _seconds(value):
    if isinstance(value, (bool, str, bytes, bytearray)):
        raise TypeError('seconds must be a finite number')
    try:
        return Fraction(value)
    except TypeError as exc:
        raise TypeError('seconds must be a finite number') from exc
    except (ValueError, OverflowError, ZeroDivisionError) as exc:
        raise ValueError('seconds must be a finite number') from exc


@dataclass(frozen=True)
class Position:
    """Media occurrence, its original input index, and its offset in seconds."""

    media: Media
    index: int
    offset: Fraction
    cycle: int = field(default=0, compare=False)


class Session:
    """A single channel's cyclic schedule, created or renewed on arrival.

    ``arrive()`` starts watching and returns a Position. ``depart()`` records the
    last time watching ended; a subsequent arrival at least three hours later
    starts a new random schedule. Repeated arrivals while watching never expire
    the session. ``position()`` resolves the existing schedule without changing
    watching state, including while away; it does not itself expire a session.

    Each method accepts an optional ``now`` in seconds, otherwise ``clock()`` is
    used. The injected ``rng`` must provide randrange, random and shuffle with
    the same contracts as random.Random. Shuffle is chosen once per session;
    start occurrence and offset are independently selected. The input index
    distinguishes duplicate media. A new session can instead be anchored with
    ``arrive(now, anchor=(input_index, offset))``; ``now`` is the anchor time,
    so later positions include elapsed time. Position.cycle identifies wraps of
    the fixed order. Entry boundaries are half-open. This class is not thread-safe,
    and does not discover media, control playback or persist.
    """

    def __init__(self, media, *, shuffle=False, rng=None, clock=time.time):
        self.media = tuple(media)
        if not self.media or not all(isinstance(item, Media) for item in self.media):
            raise ValueError('media must be a non-empty iterable of Media')
        self._durations = tuple(_seconds(item.duration) for item in self.media)
        if any(duration <= 0 for duration in self._durations):
            raise ValueError('media durations must be positive')
        if not isinstance(shuffle, bool):
            raise TypeError('shuffle must be a boolean')
        self.shuffle = shuffle
        self._rng = rng if rng is not None else random.Random()
        self._clock = clock
        self._last_time = None
        self._departed = None
        self._watching = False
        self._order = None
        self.generation = 0
        self._duration = sum(self._durations, Fraction())

    def _time(self, now):
        value = _seconds(self._clock() if now is None else now)
        if self._last_time is not None and value < self._last_time:
            raise ValueError('session calls must be chronological')
        return value

    def _start(self, now, anchor=None):
        order = list(range(len(self.media)))
        if self.shuffle:
            self._rng.shuffle(order)
        if anchor is None:
            index = self._rng.randrange(len(order))
            offset = _seconds(self._rng.random()) * self._durations[index]
        else:
            index, offset = anchor
            if type(index) is not int or not 0 <= index < len(order):
                raise ValueError('invalid anchor index')
            offset = _seconds(offset)
        if not 0 <= offset < self._durations[index]:
            raise ValueError('invalid starting offset')
        self._order = tuple(order)
        self._duration = sum(self._durations, Fraction())
        self.generation += 1
        self._anchor_time = now
        self._anchor_position = sum((self._durations[i] for i in order[:order.index(index)]), Fraction()) + offset

    def arrive(self, now=None, *, anchor=None):
        """Start or resume watching. A new session may use (input index, offset)."""
        now = self._time(now)
        if self._order is None or (not self._watching and self._departed is not None and
                                   now - self._departed >= INACTIVITY_SECONDS):
            self._start(now, anchor)
        elif anchor is not None:
            raise ValueError('anchor is only valid when starting a session')
        self._watching = True
        self._departed = None
        self._last_time = now
        return self._position(now)

    def depart(self, now=None):
        """Stop watching and record the departure time; requires watching."""
        if not self._watching:
            raise RuntimeError('cannot depart when not watching')
        now = self._time(now)
        self._watching = False
        self._departed = now
        self._last_time = now

    def position(self, now=None):
        """Return the schedule position without starting or expiring a session."""
        if self._order is None:
            raise RuntimeError('arrive before requesting a position')
        now = self._time(now)
        self._last_time = now
        return self._position(now)

    def _restrict(self, indices, now):
        """Rebase the schedule onto surviving occurrences, preserving the current one."""
        current = self._position(now)
        old_order = self._order
        assert old_order is not None and current is not None
        order = tuple(index for index in old_order if index in indices)
        if not order:
            return None
        if current.index in indices:
            index, offset, cycle = current.index, current.offset, current.cycle
        else:
            start = old_order.index(current.index)
            index = next(old_order[(start + step) % len(old_order)]
                         for step in range(1, len(old_order) + 1)
                         if old_order[(start + step) % len(old_order)] in indices)
            offset = Fraction()
            cycle = current.cycle + (old_order.index(index) <= start)
        self._order = order
        self._duration = sum((self._durations[i] for i in order), Fraction())
        self._anchor_time = now
        self._anchor_position = (cycle * self._duration + offset +
                                 sum((self._durations[i] for i in order[:order.index(index)]), Fraction()))
        return self._position(now)

    def _position(self, now):
        order = self._order
        if order is None:
            raise RuntimeError('arrive before requesting a position')
        cycle, offset = divmod(self._anchor_position + now - self._anchor_time, self._duration)
        for index in order:
            if offset < self._durations[index]:
                return Position(self.media[index], index, offset, int(cycle))
            offset -= self._durations[index]
        raise AssertionError('session duration invariant violated')


class LocalDirectoryRecovery:
    """Opt-in recovery for a started directory Session; performs no filesystem I/O.

    Feed complete successful directory snapshots to refresh(). New sources are
    ignored until a new Session is created. Call failed() once per failed player
    load or unsuccessful recovery attempt, and succeeded() once playback loads.
    A None result means no candidate is currently available, not necessarily
    offline: only offline after three consecutive failed attempts. Callers must
    arrange retries and discard stale player/discovery events themselves.
    """

    MAX_ATTEMPTS = 3

    def __init__(self, session):
        if not isinstance(session, Session) or session._order is None:
            raise ValueError('recovery requires a started Session')
        self.session = session
        self._available = {item.source for item in session.media}
        self._failed = set()
        self.attempts = 0

    @property
    def offline(self):
        return self.attempts >= self.MAX_ATTEMPTS

    def _apply(self, now):
        session = self.session
        now = session._time(now)
        order = session._order
        assert order is not None
        indices = {index for index in order
                   if session.media[index].source in self._available - self._failed}
        result = session._restrict(indices, now) if indices else None
        session._last_time = now
        return result

    def refresh(self, media, now=None):
        """Apply a complete discovery snapshot, ignoring additions and metadata changes."""
        self._available &= {item.source for item in media}
        return self._apply(now)

    def failed(self, now=None, *, source=None):
        """Record one failed attempt and choose the next surviving occurrence."""
        session = self.session
        now = session._time(now)
        if self.offline:
            return None
        self.attempts += 1
        if source is not None:
            self._failed.add(source)
        if self.offline:
            session._last_time = now
            return None
        return self._apply(now)

    def succeeded(self):
        """Reset the consecutive failure count after confirmed playback."""
        self.attempts = 0
