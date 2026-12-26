"""Opt-in EGL live-race test using gated, local media and null audio.

Run: ZAPTUX_RUN_EGL_TESTS=1 python3 -m unittest -v mpv_handoff.test_egl_live_race
Qt uses offscreen; the workers require an EGL-capable X11 DISPLAY, ffmpeg and libmpv.
"""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from mpv_handoff import test_live_race_integration, video


@unittest.skipUnless(os.environ.get('ZAPTUX_RUN_EGL_TESTS') == '1', 'explicit EGL test opt-in required')
@unittest.skipUnless(os.environ.get('DISPLAY'), 'an X11 display is required')
class EglLiveRaceTests(test_live_race_integration.LiveRaceIntegrationTests):
    # Only the two-winner race is instrumented by this focused test.
    test_shutdown_during_blocked_race_cleans_all_workers = None  # type: ignore[assignment]

    def setUp(self):
        self.logs = {}
        self.events_by_pid = {}
        self.addCleanup(self.close_logs)
        real_popen = subprocess.Popen
        real_events = video.Player.events

        def popen(*args, **kwargs):
            command = args[0] if args else kwargs.get('args', [])
            if isinstance(command, (list, tuple)) and len(command) > 1 and str(command[1]).endswith('/mpv_handoff/worker.py'):
                log = tempfile.TemporaryFile(mode='w+b')  # noqa: SIM115
                kwargs['stderr'] = log
                try:
                    process = real_popen(*args, **kwargs)
                except BaseException:
                    log.close()
                    raise
                self.logs[process.pid] = log
                return process
            return real_popen(*args, **kwargs)

        def observed_events(player):
            for event in real_events(player):
                self.events_by_pid.setdefault(player.process.pid, []).append(dict(event))
                yield event

        env = mock.patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '1'})
        env.start()
        self.addCleanup(env.stop)
        popen_patch = mock.patch.object(subprocess, 'Popen', side_effect=popen)
        popen_patch.start()
        self.addCleanup(popen_patch.stop)
        events_patch = mock.patch.object(video.Player, 'events', observed_events)
        events_patch.start()
        self.addCleanup(events_patch.stop)
        super().setUp()

    def close_logs(self):
        for log in self.logs.values():
            log.close()

    def log_text(self, pid):
        return os.pread(self.logs[pid].fileno(), 65536, 0).decode('utf-8', 'replace')

    def start_race(self):
        old, candidates, producer = super().start_race()
        for name, player in candidates.items():
            pid = player.process.pid
            self.wait(lambda pid=pid: 'render backend=' in self.log_text(pid), timeout=8)
            log = self.log_text(pid)
            self.assertIn('render backend=x11-egl', log, (name, pid, log))
            self.assertNotIn('using software', log, (name, pid, log))
            print(f'BLOCKED candidate={name} pid={pid} backend=x11-egl producer_pid={producer}', flush=True)
        return old, candidates, producer

    def assert_cleaned(self, players, producer_pid):
        super().assert_cleaned(players, producer_pid)
        candidates = players[1:]
        loaded = [(p, e) for p in candidates for e in self.events_by_pid.get(p.process.pid, [])
                  if e.get('kind') == 'loaded']
        self.assertEqual(len(loaded), 1, loaded)
        player, event = loaded[0]
        self.assertEqual(event.get('backend'), 'x11-egl', event)
        self.assertTrue(player.has_frame)
        print(f'WINNER candidate={player.transport} pid={player.process.pid} '
              f'loaded_backend={event.get("backend")} frame={player.has_frame} '
              'all_workers_cleaned=yes producer_cleaned=yes', flush=True)
