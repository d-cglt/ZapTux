"""Pure virtual playback timeline, independent of media and the system clock.

Pass only available entries, in a stable input order. Durations are seconds;
integer, float, Decimal and Fraction values are interpreted exactly as supplied.
Optional shuffle algorithm identifier: ``sha256-rank-v1``. Duplicate entries
are retained. The seed affects the schedule only when shuffle is enabled.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256

EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
SHUFFLE_ALGORITHM = 'sha256-rank-v1'


def _seconds(value):
    if isinstance(value, (bool, str, bytes, bytearray)):
        raise TypeError('seconds must be a finite number')
    try:
        result = Fraction(value)
    except TypeError as exc:
        raise TypeError('seconds must be a finite number') from exc
    except (ValueError, OverflowError, ZeroDivisionError) as exc:
        raise ValueError('seconds must be a finite number') from exc
    return result


@dataclass(frozen=True)
class Entry:
    """An opaque caller-provided identifier and a finite positive duration."""

    identifier: object
    duration: object

    def __post_init__(self):
        duration = _seconds(self.duration)
        if duration <= 0:
            raise ValueError('duration must be positive')
        object.__setattr__(self, 'duration', duration)


@dataclass(frozen=True)
class Position:
    """Current entry, its original input index, cycle number and offset in seconds."""

    entry: Entry
    index: int
    cycle: int
    offset: Fraction


class Timeline:
    """Repeating timeline anchored at EPOCH, including before the epoch.

    Entries play in input order unless ``shuffle=True``, in which case ``seed``
    is a stable string identifier used for the deterministic per-cycle shuffle.
    ``at`` accepts an aware datetime or exact seconds relative to EPOCH. Intervals
    are half-open: an exact end boundary belongs to the next entry or cycle.
    """

    def __init__(self, entries, seed, shuffle=False):
        self.entries = tuple(entries)
        if not self.entries or not all(isinstance(entry, Entry) for entry in self.entries):
            raise ValueError('entries must be a non-empty iterable of Entry objects')
        if not isinstance(seed, str):
            raise TypeError('seed must be a string')
        if not isinstance(shuffle, bool):
            raise TypeError('shuffle must be a boolean')
        self.seed = seed
        self.shuffle = shuffle
        self.duration = sum((entry.duration for entry in self.entries), Fraction())

    def order(self, cycle):
        """Return original input indices in the deterministic order for a cycle."""
        if not isinstance(cycle, int) or isinstance(cycle, bool):
            raise TypeError('cycle must be an integer')
        if not self.shuffle:
            return tuple(range(len(self.entries)))
        seed = self.seed.encode('utf-8')
        prefix = (SHUFFLE_ALGORITHM.encode('ascii') + b'\0' +
                  str(len(seed)).encode('ascii') + b':' + seed + b':' +
                  str(cycle).encode('ascii') + b':')
        return tuple(sorted(range(len(self.entries)),
                            key=lambda index: (sha256(prefix + str(index).encode('ascii')).digest(), index)))

    def at(self, when):
        """Resolve an aware datetime or seconds since EPOCH to a Position."""
        if isinstance(when, datetime):
            if when.tzinfo is None or when.utcoffset() is None:
                raise ValueError('datetime must be timezone-aware')
            delta = when - EPOCH
            elapsed = Fraction(delta.days * 86400 + delta.seconds) + Fraction(delta.microseconds, 1000000)
        else:
            elapsed = _seconds(when)
        cycle, offset = divmod(elapsed, self.duration)
        for index in self.order(cycle):
            entry = self.entries[index]
            if offset < entry.duration:
                return Position(entry, index, cycle, offset)
            offset -= entry.duration
        raise AssertionError('timeline duration invariant violated')

