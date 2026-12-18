"""Deterministic, single-owner coordination for a two-candidate live race.

The caller starts candidates only when capacity is available, delivers events
with the returned attempt tokens, and calls advance with monotonic time. This
module does not launch, stop, or clean up any resources.
"""

import math
from dataclasses import dataclass


@dataclass(frozen=True, eq=False)
class Attempt:
    """Opaque identity for one candidate's attempt in one round."""

    round: int
    candidate: str


class LiveRace:
    """Five rounds of direct versus streamlink, separated by three seconds.

    State is active, waiting, won, exhausted, or cancelled. start() returns an
    attempt only for an unstarted candidate in an active round. ready() and
    fail() ignore stale, duplicate, or foreign attempt tokens. fail() takes a
    monotonic timestamp; after both fail, advance() starts the next round at
    or after retry_at. Times passed to accepted failures and advance() must be
    finite and nondecreasing. All methods must be called serially by one owner.
    """

    CANDIDATES = ('direct', 'streamlink')
    MAX_ROUNDS = 5
    RETRY_DELAY = 3.0

    def __init__(self):
        self.state = 'active'
        self.round = 1
        self.winner = None
        self.retry_at = None
        self._attempts = {}
        self._failed = set()
        self._last_time = None

    def start(self, candidate):
        if candidate not in self.CANDIDATES:
            raise ValueError('unknown candidate')
        if self.state != 'active' or candidate in self._attempts:
            return None
        attempt = Attempt(self.round, candidate)
        self._attempts[candidate] = attempt
        return attempt

    def _running(self, attempt):
        return (self.state == 'active' and isinstance(attempt, Attempt)
                and self._attempts.get(attempt.candidate) is attempt
                and attempt.candidate not in self._failed)

    def _time(self, now):
        if not math.isfinite(now) or (self._last_time is not None and now < self._last_time):
            raise ValueError('time must be finite and nondecreasing')
        self._last_time = now

    def ready(self, attempt):
        if not self._running(attempt):
            return False
        self.winner = attempt
        self.state = 'won'
        return True

    def fail(self, attempt, now):
        if not self._running(attempt):
            return False
        self._time(now)
        self._failed.add(attempt.candidate)
        if len(self._failed) == len(self.CANDIDATES):
            if self.round == self.MAX_ROUNDS:
                self.state = 'exhausted'
            else:
                self.retry_at = now + self.RETRY_DELAY
                self.state = 'waiting'
        return True

    def advance(self, now):
        """Open a waiting round when its deadline has elapsed; return if opened."""
        if self.state != 'waiting':
            return False
        self._time(now)
        if now < self.retry_at:
            return False
        self.round += 1
        self._attempts.clear()
        self._failed.clear()
        self.retry_at = None
        self.state = 'active'
        return True

    def cancel(self):
        """Cancel an unfinished race; return whether its state changed."""
        if self.state not in ('active', 'waiting'):
            return False
        self.state = 'cancelled'
        self.retry_at = None
        return True
