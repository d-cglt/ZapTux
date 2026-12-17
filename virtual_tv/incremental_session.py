"""An append-only, non-looping virtual-TV schedule with no discovery or I/O."""

import time
from bisect import bisect_right
from fractions import Fraction

from virtual_tv.discovery import Media
from virtual_tv.session import INACTIVITY_SECONDS, Position, _seconds


class IncrementalSession:
    """Schedule occurrences in the order supplied by the caller.

    ``first`` plays at ``offset`` at ``now``; construction starts watching and
    creates generation 1. ``append(media)`` accepts an iterable of additional
    occurrences, atomically, without changing the anchor. Indices start at zero
    and identify occurrences, not playlist indices. All intervals are half-open.

    Time-taking calls must be chronological, including queries and failed expiry
    arrivals; equal times are allowed. A clock can be injected for omitted times.
    While away the schedule continues. After three hours away, ``expired`` is
    true and ``arrive`` raises RuntimeError: the caller must create a new session
    with a new anchor. No automatic renewal, looping, discovery, or shuffle is
    performed. Instances are not thread-safe.
    """

    def __init__(self, first, offset=0, now=None, *, clock=time.time):
        self._clock = clock
        duration = self._duration(first)
        offset = _seconds(offset)
        if not 0 <= offset < duration:
            raise ValueError('invalid starting offset')
        self._anchor_time = _seconds(clock() if now is None else now)
        self._last_time = self._anchor_time
        self._anchor_offset = offset
        self._media = [first]
        self._ends = [duration]
        self._departed = None
        self._watching = True
        self.generation = 1

    @staticmethod
    def _duration(media):
        if not isinstance(media, Media):
            raise TypeError('each occurrence must be Media')
        duration = _seconds(media.duration)
        if duration <= 0:
            raise ValueError('media durations must be positive')
        return duration

    def _time(self, now):
        value = _seconds(self._clock() if now is None else now)
        if value < self._last_time:
            raise ValueError('session calls must be chronological')
        self._last_time = value
        return value

    def append(self, media):
        """Append an iterable of Media occurrences in order; an empty one is valid."""
        items = tuple(media)
        durations = tuple(self._duration(item) for item in items)
        end = self._ends[-1]
        for item, duration in zip(items, durations):
            end += duration
            self._media.append(item)
            self._ends.append(end)

    def _position(self, now):
        elapsed = self._anchor_offset + now - self._anchor_time
        index = bisect_right(self._ends, elapsed)
        if index == len(self._media):
            return None
        start = self._ends[index - 1] if index else Fraction()
        return Position(self._media[index], index, elapsed - start, 0)

    def position(self, now=None):
        """Return the known occurrence at now, or None at or beyond the buffer end."""
        return self._position(self._time(now))

    def replay_tail_if_exhausted(self, now=None):
        """Rebase an exhausted buffer to its last prepared occurrence, preserving order."""
        now = self._time(now)
        position = self._position(now)
        if position is None:
            start = self._ends[-2] if len(self._ends) > 1 else self._anchor_offset
            self._anchor_time = now + self._anchor_offset - start
            self.generation += 1
            position = self._position(now)
        return position

    def skip_current(self, now=None):
        """Advance past the current failed occurrence without discarding the queue."""
        now = self._time(now)
        position = self._position(now)
        if position is None:
            return None
        remaining = self._ends[position.index] - (self._anchor_offset + now - self._anchor_time)
        self._anchor_time -= remaining
        return self._position(now)

    def coverage_seconds(self, now=None):
        """Return nonnegative seconds remaining until the known buffer ends."""
        now = self._time(now)
        return max(Fraction(), self._ends[-1] - self._anchor_offset - (now - self._anchor_time))

    def expired(self, now=None):
        """Whether the current uninterrupted absence has reached three hours."""
        now = self._time(now)
        return self._departed is not None and now - self._departed >= INACTIVITY_SECONDS

    def depart(self, now=None):
        """Record when watching stopped; departing twice is an error."""
        if not self._watching:
            raise RuntimeError('cannot depart when not watching')
        now = self._time(now)
        self._watching = False
        self._departed = now

    def arrive(self, now=None):
        """Resume watching and return the position, unless the session expired."""
        now = self._time(now)
        if self._departed is not None and now - self._departed >= INACTIVITY_SECONDS:
            raise RuntimeError('session expired; create a new session')
        self._watching = True
        self._departed = None
        return self._position(now)
