"""Single-threaded generation gate; call pump() regularly from the owner thread."""

import logging
import queue
import time

logger = logging.getLogger(__name__)


class Controller:
    """Generation gate tested with a fake renderer, not real video rendering.

    Real video cannot use this lifecycle: attach occurs after FILE_LOADED, but
    libmpv needs its render context before video load. No real handoff is verified.
    factory(path, emit) returns an attempt with start() and nonblocking retire();
    emit accepts (kind, value). Retirement has no reclamation timing guarantee or
    overlap cap. Fake renderer attach/detach run on the caller; detach precedes
    retirement, and attach must undo partial attachment on failure.
    """

    def __init__(self, factory, renderer, clock=time.monotonic):
        self.factory, self.renderer, self.clock = factory, renderer, clock
        self.events = queue.SimpleQueue()
        self.generation = 0
        self.pending = None
        self.active = None
        self.status = ('idle', None)

    def load(self, path, timeout):
        if timeout <= 0:
            raise ValueError('timeout must be positive')
        self.cancel()
        generation = self.generation
        attempt = self.factory(path, lambda kind, value=None: self.events.put((generation, kind, value)))
        self.pending = (generation, attempt, self.clock() + timeout)
        self.status = ('loading', None)
        try:
            attempt.start()
        except Exception as exc:
            logger.exception('Failed to start isolated attempt')
            self.pending = None
            attempt.retire()
            self.status = ('error', str(exc))
        return generation

    def cancel(self):
        self.generation += 1
        if self.pending:
            self.pending[1].retire()
            self.pending = None
        if self.active:
            attempt = self.active
            self.active = None
            try:
                self.renderer.detach()
            finally:
                attempt.retire()
        self.status = ('idle', None)

    close = cancel

    def pump(self):
        # Deadline wins over queued events: a delayed owner must not accept a
        # result after its deadline, even if it was emitted earlier.
        if self.pending and self.clock() >= self.pending[2]:
            self.pending[1].retire()
            self.pending = None
            self.status = ('timeout', None)
        while not self.events.empty():
            generation, kind, value = self.events.get_nowait()
            if not self.pending or generation != self.pending[0]:
                continue
            attempt = self.pending[1]
            if kind == 'loaded':
                self.pending = None
                try:
                    self.renderer.attach(value)
                except Exception as exc:
                    logger.exception('Failed to attach isolated renderer')
                    # attach must roll back partial renderer creation on error.
                    attempt.retire()
                    self.status = ('error', str(exc))
                else:
                    self.active = attempt
                    self.status = ('loaded', None)
            elif kind == 'error':
                self.pending = None
                attempt.retire()
                self.status = ('error', str(value))
