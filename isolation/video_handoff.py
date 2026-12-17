"""Single-renderer, core-per-attempt handoff.

All methods except retirement completion run on one owner thread. An attempt
implements start(), poll() and retire(finished). Retirement frees the renderer
before asynchronous core destruction; no new renderer is created before then.
"""

import logging
import math
import queue
import time

logger = logging.getLogger(__name__)


class VideoHandoff:
    def __init__(self, factory, max_retired=2, clock=time.monotonic):
        if not isinstance(max_retired, int) or isinstance(max_retired, bool) or max_retired < 1:
            raise ValueError('max_retired must be a positive integer')
        self.factory, self.max_retired, self.clock = factory, max_retired, clock
        self.generation = 0
        self.status = ('idle', None)
        self.current = None
        self.waiting = None
        self.retired = set()
        self.completions = queue.SimpleQueue()
        self.closed = False
        self.broken = False

    def load(self, path, timeout):
        if self.closed:
            raise RuntimeError('handoff is closed')
        if self.broken:
            raise RuntimeError('renderer teardown failed; handoff cannot be reused')
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('timeout must be finite and positive')
        self.generation += 1
        self.waiting = (self.generation, path, self.clock() + timeout)
        self.status = ('loading', None)
        self._retire_current()
        self.pump()
        return self.generation

    def cancel_pending(self):
        """Cancel a waiting/loading request, leaving loaded playback untouched."""
        if self.status[0] != 'loading':
            return False
        self.generation += 1
        self.waiting = None
        self._retire_current()
        self.status = ('idle', None)
        return True

    def cancel(self):
        if self.broken:
            raise RuntimeError('renderer teardown failed; handoff cannot be reused')
        self.generation += 1
        self.waiting = None
        self.status = ('idle', None)
        self._retire_current()

    def close(self):
        if not self.closed:
            self.closed = True
            self.cancel()

    def _retire_current(self):
        if self.current is None:
            return
        generation, attempt, _ = self.current
        self.current = None
        self.retired.add(generation)
        try:
            attempt.retire(lambda: self.completions.put(generation))
        except Exception as exc:
            self.broken = True
            self.status = ('error', f'renderer teardown failed: {exc}')
            raise

    def pump(self):
        while True:
            try:
                self.retired.discard(self.completions.get_nowait())
            except queue.Empty:
                break
        if self.closed or self.broken:
            return
        now = self.clock()
        if self.waiting and now >= self.waiting[2]:
            self.waiting = None
            self.status = ('timeout', None)
        if self.current and self.status[0] == 'loading' and now >= self.current[2]:
            self._retire_current()
            self.status = ('timeout', None)
        if self.waiting and len(self.retired) < self.max_retired:
            generation, path, deadline = self.waiting
            self.waiting = None
            try:
                attempt = self.factory(path, generation)
            except Exception as exc:
                logger.exception('Failed to create video attempt')
                self.status = ('error', str(exc))
            else:
                self.current = (generation, attempt, deadline)
                try:
                    attempt.start()
                except Exception as exc:
                    logger.exception('Failed to start video attempt')
                    self._retire_current()
                    self.status = ('error', str(exc))
        if self.current and self.status[0] == 'loading' and self.clock() >= self.current[2]:
            self._retire_current()
            self.status = ('timeout', None)
            return
        if self.current:
            try:
                events = self.current[1].poll()
                for kind, value in events:
                    if self.status[0] == 'loading' and self.clock() >= self.current[2]:
                        self._retire_current()
                        self.status = ('timeout', None)
                        break
                    if kind == 'loaded' and self.status[0] == 'loading':
                        self.status = ('loaded', None)
                    elif kind == 'error':
                        self._retire_current()
                        self.status = ('error', str(value))
                        break
            except Exception as exc:
                if self.broken:
                    raise
                logger.exception('Failed to poll video attempt')
                self._retire_current()
                self.status = ('error', str(exc))
