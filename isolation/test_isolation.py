import ctypes.util
import tempfile
import time
import unittest
import wave
from pathlib import Path

from controller import Controller
from mpv_attempt import MpvAttempt


class FakeAttempt:
    def __init__(self, path, emit):
        self.path, self.emit = path, emit
        self.retired = False

    def start(self):
        pass

    def retire(self):
        self.retired = True


class Renderer:
    def __init__(self):
        self.core = None
        self.history = []

    def attach(self, core):
        assert self.core is None
        self.core = core
        self.history.append(('attach', core))

    def detach(self):
        assert self.core is not None
        self.history.append(('detach', self.core))
        self.core = None


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.attempts = []
        self.renderer = Renderer()
        def factory(path, emit):
            attempt = FakeAttempt(path, emit)
            self.attempts.append(attempt)
            return attempt
        self.controller = Controller(factory, self.renderer, lambda: self.now)

    def test_out_of_order_and_handoff(self):
        c = self.controller
        c.load('old', 10)
        old = self.attempts[-1]
        c.load('new', 10)
        new = self.attempts[-1]
        new.emit('loaded', 'new')
        old.emit('loaded', 'old')
        c.pump()
        self.assertTrue(old.retired)
        self.assertEqual(self.renderer.core, 'new')
        c.load('third', 10)
        self.assertTrue(new.retired)
        self.attempts[-1].emit('loaded', 'third')
        c.pump()
        self.assertEqual(self.renderer.history, [('attach', 'new'), ('detach', 'new'), ('attach', 'third')])
        c.close()
        self.assertIsNone(self.renderer.core)

    def test_timeout_beats_queued_completion(self):
        c = self.controller
        c.load('slow', 2)
        slow = self.attempts[-1]
        slow.emit('loaded', 'slow')
        self.now = 2
        c.pump()
        self.assertEqual(c.status, ('timeout', None))
        self.assertTrue(slow.retired)
        c.load('fast', 2)
        slow.emit('error', 'late failure')
        self.attempts[-1].emit('loaded', 'fast')
        c.pump()
        self.assertEqual(self.renderer.core, 'fast')

    def test_cancel_and_late_completion(self):
        c = self.controller
        c.load('cancelled', 1)
        attempt = self.attempts[-1]
        c.cancel()
        attempt.emit('loaded', 'cancelled')
        c.pump()
        self.assertTrue(attempt.retired)
        self.assertEqual(c.status, ('idle', None))
        self.assertIsNone(self.renderer.core)

    def test_rapid_retirements_can_overlap_until_fake_reclamation(self):
        c = self.controller
        # Keep simulated resources alive until explicitly reclaimed, regardless
        # of retirement, to model cleanup that has not finished yet.
        outstanding = set()
        for index in range(100):
            c.load(str(index), 10)
            outstanding.add(self.attempts[-1])
        retired = self.attempts[:-1]
        self.assertEqual(len(outstanding), 100)
        self.assertTrue(all(attempt.retired for attempt in retired))
        self.assertFalse(self.attempts[-1].retired)

        for attempt in reversed(retired):
            attempt.emit('loaded', attempt.path)
        self.attempts[-1].emit('loaded', 'latest')
        c.pump()
        self.assertEqual(self.renderer.history, [('attach', 'latest')])
        self.assertEqual(c.status, ('loaded', None))
        c.close()
        self.assertTrue(self.attempts[-1].retired)
        self.assertEqual(len(outstanding), 100)
        for attempt in self.attempts:
            outstanding.remove(attempt)  # Simulated cleanup completion.
        self.assertFalse(outstanding)

    def test_error_and_attach_failure_retire(self):
        c = self.controller
        c.load('bad', 1)
        self.attempts[-1].emit('error', 'failed')
        c.pump()
        self.assertEqual(c.status, ('error', 'failed'))
        self.assertTrue(self.attempts[-1].retired)
        c.load('bad renderer', 1)
        def fail(core):
            raise RuntimeError('attach failed')
        self.renderer.attach = fail
        self.attempts[-1].emit('loaded', object())
        c.pump()
        self.assertEqual(c.status, ('error', 'attach failed'))
        self.assertTrue(self.attempts[-1].retired)


class RealMpvTests(unittest.TestCase):
    def test_rejects_nonlocal_input(self):
        controller = Controller(MpvAttempt, Renderer())
        controller.load('https://example.invalid/video', 1)
        self.assertEqual(controller.status[0], 'error')
        self.assertIsNone(controller.pending)

    @unittest.skipUnless(ctypes.util.find_library('mpv'), 'libmpv unavailable')
    def test_local_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sample.wav'
            with wave.open(str(path), 'wb') as audio:
                audio.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
                audio.writeframes(b'\0\0' * 8000)
            renderer = Renderer()
            controller = Controller(MpvAttempt, renderer)
            try:
                controller.load(str(path), 8)
                deadline = time.monotonic() + 10
                while controller.status[0] == 'loading' and time.monotonic() < deadline:
                    controller.pump()
                    time.sleep(0.01)
                self.assertEqual(controller.status, ('loaded', None))
                self.assertIsNotNone(renderer.core)
            finally:
                controller.close()


if __name__ == '__main__':
    unittest.main()
