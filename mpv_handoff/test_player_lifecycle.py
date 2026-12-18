"""Lifecycle contract tests using real, isolated Linux process groups."""

import os
import select
import signal
import subprocess
import sys
import time
import unittest
from typing import cast
from unittest.mock import Mock, patch

from mpv_handoff.video import Player

LEADER_WITH_CHILD = r'''
import os
import sys

child = os.fork()
if child:
    print(child, flush=True)
    os._exit(0)
os.close(1)
while os.read(0, 1):
    pass
'''


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def child_stopped(pid):
    try:
        with open(f'/proc/{pid}/stat', encoding='ascii') as stat:
            # A zombie has stopped even if its new parent has not reaped it yet.
            return stat.read().rsplit(')', 1)[1].split()[0] in ('Z', 'X')
    except FileNotFoundError:
        return True


@unittest.skipUnless(sys.platform == 'linux' and hasattr(os, 'waitid'),
                     'requires Linux waitid and /proc')
class PlayerLifecycleTests(unittest.TestCase):
    def start_player(self, code):
        process = subprocess.Popen([sys.executable, '-c', code], start_new_session=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(self.cleanup_process, process)
        player = Player.__new__(Player)
        player.process = process
        player.kill_at = None
        player.resources = Mock()
        return player

    @staticmethod
    def cleanup_process(process):
        # Closing stdin also releases a surviving same-group child; never kill a
        # group after its leader may have been reaped and its PID reused.
        process.stdin.close()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        process.stdout.close()

    def start_exited_leader(self):
        player = self.start_player(LEADER_WITH_CHILD)
        stdout = player.process.stdout
        stdin = player.process.stdin
        assert stdout is not None and stdin is not None
        ready, _, _ = select.select([stdout], [], [], 3)
        self.assertTrue(ready, 'leader did not report its child')
        child = int(stdout.readline())

        def cleanup_child():
            stdin.close()
            self.assertTrue(wait_until(lambda: child_stopped(child)),
                            'child did not stop during cleanup')

        self.addCleanup(cleanup_child)
        self.assertTrue(wait_until(lambda: os.waitid(os.P_PID, player.process.pid,
                                                    os.WEXITED | os.WNOHANG | os.WNOWAIT)),
                        'leader did not exit')
        self.assertFalse(child_stopped(child), 'child exited prematurely')
        return player, child

    def test_exited_observes_without_reaping(self):
        player, _ = self.start_exited_leader()
        self.assertTrue(player.exited())
        self.assertTrue(player.exited())
        self.assertIsNone(player.process.returncode)
        self.assertIsNotNone(os.waitid(os.P_PID, player.process.pid,
                                      os.WEXITED | os.WNOHANG | os.WNOWAIT))

    def test_reap_signals_group_before_reaping_exited_leader(self):
        player, child = self.start_exited_leader()
        real_killpg = os.killpg
        signals = []

        def checked_killpg(pgid, sig):
            self.assertEqual(pgid, player.process.pid)
            self.assertEqual(sig, signal.SIGKILL)
            self.assertIsNone(player.process.returncode)
            self.assertIsNotNone(os.waitid(os.P_PID, pgid,
                                          os.WEXITED | os.WNOHANG | os.WNOWAIT))
            signals.append((pgid, sig))
            real_killpg(pgid, sig)

        with patch('mpv_handoff.video.os.killpg', side_effect=checked_killpg):
            self.assertTrue(player.reap())
        self.assertTrue(signals, 'reap did not signal the process group')
        self.assertTrue(wait_until(lambda: child_stopped(child)), 'child survived group kill')
        self.assertIsNotNone(player.process.returncode)
        cast(Mock, player.resources).close.assert_called_once()

    def test_stalled_worker_is_killed_after_retirement_deadline(self):
        player = self.start_player('import time; time.sleep(60)')
        self.assertFalse(player.exited())
        player.kill_at = time.monotonic() - 1
        real_killpg = os.killpg
        signals = []

        def checked_killpg(pgid, sig):
            self.assertEqual((pgid, sig), (player.process.pid, signal.SIGKILL))
            self.assertIsNone(player.process.returncode)
            signals.append((pgid, sig))
            real_killpg(pgid, sig)

        with patch('mpv_handoff.video.os.killpg', side_effect=checked_killpg):
            self.assertTrue(wait_until(player.reap), 'stalled worker was not reaped')
        self.assertTrue(signals)
        self.assertEqual(player.process.returncode, -signal.SIGKILL)
        cast(Mock, player.resources).close.assert_called_once()

    def assert_missing_ownership_does_not_signal(self, method):
        player, child = self.start_exited_leader()
        # Simulate another owner reaping the leader while its child remains alive.
        pid, status = os.waitpid(player.process.pid, 0)
        self.assertEqual(pid, player.process.pid)
        try:
            with patch('mpv_handoff.video.os.killpg') as killpg:
                getattr(player, method)()
            killpg.assert_not_called()
            self.assertFalse(child_stopped(child))
        finally:
            player.process.returncode = os.waitstatus_to_exitcode(status)

    def test_kill_group_with_missing_ownership_does_not_signal(self):
        self.assert_missing_ownership_does_not_signal('kill_group')

    def test_reap_with_missing_ownership_does_not_signal(self):
        self.assert_missing_ownership_does_not_signal('reap')


if __name__ == '__main__':
    unittest.main()
