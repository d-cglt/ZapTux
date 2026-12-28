"""Contract tests for the widget's two-transport live handoff.

These tests drive the widget's existing tick and worker protocol directly; no
worker, resolver, network, or wall-clock wait is involved.  Each round gets a
fresh pair of Players and timeout is assumed to apply to candidate startup,
not to the entire five-round operation.
"""
import json
import os
import socket
import unittest
from types import SimpleNamespace
from typing import ClassVar, cast
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from mpv_handoff import video

REAL_PLAYER = video.Player


class FakePlayer:
    instances: ClassVar[list['FakePlayer']] = []

    def __init__(self, source, audio, frame_size, *, start_offset=0, loop=False,
                 volume=100, youtube_max_height=0, transport='direct'):
        self.socket: socket.socket
        self.source, self.transport = source, transport
        self.youtube_max_height = youtube_max_height
        self.process = SimpleNamespace(pid=1000 + len(self.instances))
        self.loaded = self.has_frame = self.retiring = False
        self.frame_pending = self.dynamic = False
        self.audio_codec = self.volume = None
        self.mute: str | None = None
        self.volume_sent, self.volume_inflight = volume, False
        self.image = None
        self.queue, self.commands = [], []
        self.killed = self.reaped = False
        self.instances.append(self)

    def send(self, kind, **values):
        self.commands.append((kind, values))

    def events(self):
        events, self.queue = self.queue, []
        return iter(events)

    def emit(self, kind, **values):
        self.queue.append(dict(kind=kind, **values))

    def frame(self):
        self.image = QImage(2, 2, QImage.Format.Format_RGB32)
        return self.image

    def retire(self):
        self.retiring = True

    def kill_group(self):
        self.killed = True
        return True

    def exited(self) -> bool:
        return False

    def reap(self):
        return self.reaped

    def ack_last_mute(self):
        kind, values = self.commands[-1]
        assert kind == 'mute'
        self.emit('mute_ack', mute='yes' if values['value'] else 'no',
                  request=values['request'])


class LiveRaceWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakePlayer.instances = []
        self.now = 100.0
        self.player_patch = patch.object(video, 'Player', FakePlayer)
        self.clock_patch = patch.object(video.time, 'monotonic', lambda: self.now)
        self.player_patch.start()
        self.clock_patch.start()
        self.addCleanup(self.player_patch.stop)
        self.addCleanup(self.clock_patch.stop)
        self.widget = video.VideoWidget(audio='null', max_processes=3, frame_size=(2, 2))
        self.widget.timer.stop()
        self.statuses = []
        self.widget.status_changed.connect(lambda state, detail: self.statuses.append(state))
        self.addCleanup(self.cleanup_widget)

    def cleanup_widget(self):
        self.widget.shutdown()
        for player in FakePlayer.instances:
            player.reaped = True
        self.widget._tick()
        self.widget.deleteLater()

    def tick(self, count=1):
        for _ in range(count):
            self.widget._tick()

    def start(self):
        self.widget.load_live_race('https://example.invalid/live', timeout=60,
                                   youtube_max_height=720)
        self.tick(2)
        players = FakePlayer.instances
        self.assertEqual(len(players), 2)
        self.assertEqual({p.transport for p in players}, {'direct', 'streamlink'})
        for p in players:
            self.assertEqual(p.source, 'https://example.invalid/live')
            self.assertEqual(p.youtube_max_height, 720)
        return {p.transport: p for p in players}

    def ready(self, player):
        player.emit('loaded', mute='yes', volume=100)
        player.emit('frame')
        self.tick()

    def complete_handoff(self, winner, old=None):
        if old is not None:
            self.assertEqual(old.commands[-1][0], 'mute')
            self.assertTrue(old.commands[-1][1]['value'])
            old.ack_last_mute()
            self.tick()
        self.assertEqual(winner.commands[-1][0], 'mute')
        self.assertFalse(winner.commands[-1][1]['value'])
        winner.ack_last_mute()
        self.tick()
        self.assertIs(self.widget.current, winner)
        self.assertEqual(self.widget.status[0], 'loaded')

    def test_timeout_logs_queued_candidate_error(self):
        players = self.start()
        players['direct'].emit('error', error_kind='end_file', mpv_reason=4, mpv_error=-13, detail='secret')
        self.now += 60
        with self.assertLogs('zaptux.audio', level='WARNING') as captured:
            self.tick()
        failures = [r for r in captured.records if getattr(r, 'category', None) == 'timeout'
                    and getattr(r, 'error_kind', None) == 'end_file']
        self.assertEqual(len(failures), 1)
        self.assertEqual(tuple(failures[0].__dict__[key] for key in ('role', 'mpv_reason', 'mpv_error')),
                         ('candidate', 4, -13))
        self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))

    def test_exited_candidate_drains_bounded_batches_before_failure(self):
        players = self.start()
        player = players['direct']
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        parent.setblocking(False)
        player.socket = parent
        player.events = lambda: REAL_PLAYER.events(cast(video.Player, player))
        player.exited = lambda: True
        for _ in range(128):
            child.send(json.dumps({'kind': 'volume_ack', 'volume': '100'}).encode())
        child.send(json.dumps({'kind': 'error', 'detail': 'candidate terminal'}).encode())
        self.tick()
        self.assertIn('direct', self.widget.race_players)
        self.tick()
        self.assertIn('direct', self.widget.race_players)
        self.tick()
        self.assertNotIn('direct', self.widget.race_players)
        self.assertEqual(self.widget.race_failure, ('error', 'candidate terminal', 'worker_error'))

    def test_full_batch_does_not_win_before_later_error(self):
        players = self.start()
        player = players['direct']
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        parent.setblocking(False)
        player.socket = parent
        player.events = lambda: REAL_PLAYER.events(cast(video.Player, player))
        for event in ([{'kind': 'loaded', 'mute': 'yes'}, {'kind': 'frame'}]
                      + [{'kind': 'volume_ack', 'volume': '100'}] * 62
                      + [{'kind': 'error', 'detail': 'later failure'}]):
            child.send(json.dumps(event).encode())
        self.tick()
        self.assertIn('direct', self.widget.race_players)
        self.assertFalse(players['streamlink'].retiring)
        self.assertIsNone(self.widget.pending)
        self.tick()
        self.assertEqual(self.widget.race_failure, ('error', 'later failure', 'worker_error'))
        self.assertFalse(players['streamlink'].retiring)

    def test_full_batch_readiness_wins_after_empty_drain(self):
        player = self.start()['direct']
        player.queue = ([{'kind': 'loaded', 'mute': 'yes'}, {'kind': 'frame'}]
                        + [{'kind': 'volume_ack', 'volume': '100'}] * 62)
        self.tick()
        self.assertIn('direct', self.widget.race_players)
        self.tick()
        self.assertIs(self.widget.pending, player)

    def test_candidate_exit_races_with_empty_read(self):
        player = self.start()['direct']
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        parent.setblocking(False)
        player.socket = parent
        exited = [False]
        player.exited = lambda: exited[0]
        def events():
            yield from REAL_PLAYER.events(cast(video.Player, player))
            child.send(json.dumps({'kind': 'error', 'detail': 'raced candidate'}).encode())
            exited[0] = True
            player.events = lambda: REAL_PLAYER.events(cast(video.Player, player))
        player.events = events
        self.tick()
        self.assertIn('direct', self.widget.race_players)
        self.tick()
        self.assertEqual(self.widget.race_failure, ('error', 'raced candidate', 'worker_error'))

    def test_normal_loaded_logs_allowlisted_backend_and_player_identity(self):
        secret = 'https://user:password@example.invalid/?token=secret'
        self.widget.load_file(secret)
        self.tick()
        player = FakePlayer.instances[-1]
        for field, expected in (({'backend': 'x11-egl'}, 'x11-egl'),
                                ({'backend': 'software'}, 'software'),
                                ({}, 'unknown'), ({'backend': None}, 'unknown'),
                                ({'backend': [secret]}, 'unknown'),
                                ({'backend': secret}, 'unknown')):
            with self.subTest(field=field):
                player.emit('loaded', mute='yes', volume=100, **field)
                with self.assertLogs('zaptux.audio', level='INFO') as captured:
                    self.tick()
                record = next(r for r in captured.records if hasattr(r, 'renderer_backend'))
                self.assertEqual(record.__dict__['renderer_backend'], expected)
                self.assertEqual(record.__dict__['worker_pid'], player.process.pid)
                self.assertEqual(record.__dict__['role'], 'pending')
                self.assertEqual(record.__dict__['generation'], self.widget.generation)
                self.assertNotIn(secret, repr([r.__dict__ for r in captured.records]))

    def test_race_loaded_logs_backend_for_each_candidate(self):
        players = self.start()
        players['direct'].emit('loaded', mute='yes', backend='x11-egl')
        players['streamlink'].emit('loaded', mute='yes', backend='software')
        with self.assertLogs('zaptux.audio', level='INFO') as captured:
            self.tick()
        records = [r for r in captured.records if hasattr(r, 'renderer_backend')]
        self.assertEqual(len(records), 2)
        for record in records:
            values = record.__dict__
            self.assertEqual(values['role'], 'candidate')
            self.assertEqual(values['worker_pid'], players[values['transport']].process.pid)
            self.assertEqual(values['generation'], self.widget.generation)
            self.assertEqual(values['renderer_backend'],
                             'x11-egl' if values['transport'] == 'direct' else 'software')
        self.assertNotIn('https://example.invalid/live', repr([r.__dict__ for r in captured.records]))

    def test_metrics_ignore_race_candidate_until_current(self):
        self.widget.set_render_metrics_enabled(True)
        candidates = self.start()
        winner = candidates['direct']
        self.ready(winner)
        self.assertEqual(self.widget.render_metrics()['gui_acquired_frames'], 0)
        self.assertFalse(any(kind == 'render_stats' for p in candidates.values() for kind, _ in p.commands))
        self.complete_handoff(winner)
        self.assertEqual(self.widget.render_metrics()['gui_acquired_frames'], 0)
        winner.emit('frame')
        self.tick()
        self.assertEqual(self.widget.render_metrics()['gui_acquired_frames'], 1)

    def test_session_cap_survives_live_race_retry_and_handoff(self):
        self.widget.set_render_resolution('auto_session')
        self.widget.restore_session_render_cap(720)
        candidates = self.start()
        for player in candidates.values():
            player.emit('error', detail='failed')
        self.tick()
        self.assertEqual(self.widget.get_session_render_cap(), 720)
        for player in candidates.values():
            player.reaped = True
        self.now += 3.1
        self.tick(3)
        winner = FakePlayer.instances[-2]
        self.ready(winner)
        self.complete_handoff(winner)
        self.assertEqual(self.widget.get_session_render_cap(), 720)
        self.tick()
        request = self.widget._source_expected
        winner.emit('render_stats', request=request, source_fps=25)
        self.tick()
        self.assertEqual(self.widget.sample_render_metrics()['source_fps'], 25)
        self.widget.stop()
        self.assertIsNone(self.widget.sample_render_metrics()['source_fps'])
        self.assertEqual(self.widget.get_session_render_cap(), 720)

    def test_render_stats_follow_winner_and_reject_stale_candidate_reply(self):
        candidates = self.start()
        winner, loser = candidates['direct'], candidates['streamlink']
        self.ready(winner)
        self.assertFalse(any(kind == 'render_stats' for p in candidates.values() for kind, _ in p.commands))
        self.complete_handoff(winner)
        self.tick()
        request = self.widget._source_expected
        self.assertIsNotNone(request)
        loser.emit('render_stats', request=request, source_fps=99, hwdec_current='cuda')
        winner.emit('render_stats', request=request, source_fps=25, hwdec_current='no')
        self.tick()
        sample = self.widget.sample_render_metrics()
        self.assertEqual(sample['source_fps'], 25)
        self.assertEqual(sample['hwdec_current'], 'no')
        self.widget.current = None
        sample = self.widget.sample_render_metrics()
        self.assertIsNone(sample['source_fps'])
        self.assertIsNone(sample['hwdec_current'])
        self.widget.current = cast(video.Player, winner)
        self.tick()
        winner.emit('render_stats', request=request, source_fps=99, hwdec_current='cuda')
        self.tick()
        sample = self.widget.sample_render_metrics()
        self.assertIsNone(sample['source_fps'])
        self.assertIsNone(sample['hwdec_current'])

    def test_each_transport_can_win_only_after_loaded_and_frame(self):
        for name in ('direct', 'streamlink'):
            with self.subTest(winner=name):
                if FakePlayer.instances:
                    self.tearDown_subcase()
                candidates = self.start()
                winner = candidates[name]
                loser = candidates['streamlink' if name == 'direct' else 'direct']
                winner.emit('frame')
                self.tick()
                winner.emit('loaded', mute='yes', volume=100)
                self.tick()
                self.assertIsNone(self.widget.current)
                self.assertFalse(any(k == 'mute' for k, _ in winner.commands))
                winner.emit('frame')
                self.tick()
                self.complete_handoff(winner)
                self.assertTrue(loser.retiring)
                loser.emit('loaded', mute='yes', volume=100)
                loser.emit('frame')
                loser.emit('error', detail='late')
                self.tick()
                self.assertIs(self.widget.current, winner)
                self.assertEqual(self.widget.status[0], 'loaded')

    def tearDown_subcase(self):
        self.widget.stop()
        for p in FakePlayer.instances:
            p.reaped = True
        self.tick()
        FakePlayer.instances = []
        self.statuses.clear()

    def test_one_candidate_error_does_not_fail_other(self):
        candidates = self.start()
        candidates['direct'].emit('error', detail='failed')
        self.tick()
        self.assertNotIn('error', self.statuses)
        self.assertTrue(candidates['direct'].retiring)
        self.ready(candidates['streamlink'])
        self.complete_handoff(candidates['streamlink'])

    def test_both_fail_five_rounds_with_four_three_second_waits(self):
        self.start()
        for round_number in range(5):
            players = FakePlayer.instances[round_number * 2:round_number * 2 + 2]
            self.assertEqual(len(players), 2)
            self.assertEqual({p.transport for p in players}, {'direct', 'streamlink'})
            for p in players:
                p.emit('error', detail='failed')
            self.tick()
            for p in players:
                self.assertTrue(p.retiring)
                p.reaped = True
            if round_number < 4:
                self.assertNotIn('error', self.statuses)
                self.now += 2.999
                self.tick(2)
                self.assertEqual(len(FakePlayer.instances), 2 * (round_number + 1))
                self.now += 0.001
                self.tick(3)
                self.assertEqual(len(FakePlayer.instances), 2 * (round_number + 2))
            else:
                self.assertIn(self.widget.status[0], ('error', 'timeout'))
                self.now += 10
                self.tick(3)
                self.assertEqual(len(FakePlayer.instances), 10)

    def test_stale_previous_round_events_cannot_win_new_round(self):
        first = self.start()
        for p in first.values():
            p.emit('error', detail='failed')
        self.tick()
        for p in first.values():
            p.reaped = True
        self.now += 3
        self.tick(3)
        self.assertEqual(len(FakePlayer.instances), 4)
        stale = first['direct']
        stale.emit('loaded', mute='yes', volume=100)
        stale.emit('frame')
        stale.emit('error', detail='stale')
        self.tick()
        self.assertIsNone(self.widget.current)
        self.assertNotIn('error', self.statuses)
        winner = FakePlayer.instances[-1]
        self.ready(winner)
        self.complete_handoff(winner)

    def test_cancel_during_retry_wait_prevents_another_round(self):
        candidates = self.start()
        for p in candidates.values():
            p.emit('error', detail='failed')
        self.tick()
        self.assertTrue(self.widget.cancel_pending())
        for p in candidates.values():
            self.assertTrue(p.retiring)
            p.reaped = True
        self.now += 30
        self.tick(3)
        self.assertEqual(len(FakePlayer.instances), 2)
        self.assertNotIn('error', self.statuses)

    def test_capacity_and_restoration_waits_eventually_timeout(self):
        for blocked in ('capacity', 'restoration'):
            with self.subTest(blocked=blocked):
                if FakePlayer.instances:
                    self.tearDown_subcase()
                old = FakePlayer('old', 'null', (2, 2))
                old.loaded = old.has_frame = True
                self.widget.current = cast(video.Player, old)
                blocker = FakePlayer('retiring', 'null', (2, 2))
                blocker.retire()
                self.widget.retired.append(cast(video.Player, blocker))
                if blocked == 'capacity':
                    blocker2 = FakePlayer('retiring2', 'null', (2, 2))
                    blocker2.retire()
                    self.widget.retired.append(cast(video.Player, blocker2))
                else:
                    self.widget.restore_after = (cast(video.Player, blocker), cast(video.Player, old))
                self.widget.load_live_race('blocked', timeout=1)
                for _ in range(40):
                    self.tick()
                    if self.widget.status[0] in ('error', 'timeout'):
                        break
                    self.now += 1
                self.assertIn(self.widget.status[0], ('error', 'timeout'),
                              'race must not wait forever for capacity or restoration')
                self.assertIs(self.widget.current, old)
                self.assertFalse(any(p.source == 'blocked' for p in FakePlayer.instances))
                self.widget.stop()
                for p in FakePlayer.instances:
                    p.reaped = True
                self.tick()
                FakePlayer.instances = []
                self.statuses.clear()

    def test_frame_lock_retry_needs_no_new_frame_event(self):
        winner = self.start()['direct']
        original_frame = winner.frame
        with patch.object(winner, 'frame', side_effect=[None, original_frame()]) as frame:
            winner.emit('loaded', mute='yes', volume=100)
            winner.emit('frame')
            self.tick()
            self.assertEqual(frame.call_count, 1)
            self.assertIsNone(self.widget.current)
            self.tick()
            self.assertGreaterEqual(frame.call_count, 2)
        self.complete_handoff(winner)

    def test_reentrant_idle_newer_race_or_shutdown_is_not_overwritten(self):
        for action in ('race', 'shutdown'):
            with self.subTest(action=action):
                if action == 'shutdown':
                    self.tearDown_subcase()
                candidates = self.start()
                invoked = []

                def on_status(state, detail, *, invoked=invoked, action=action):
                    if state != 'idle' or invoked:
                        return
                    invoked.append(True)
                    if action == 'race':
                        self.widget.load_live_race('newest', timeout=60)
                    else:
                        self.widget.shutdown()

                self.widget.status_changed.connect(on_status)
                try:
                    self.widget.load_live_race('outer', timeout=60)
                finally:
                    self.widget.status_changed.disconnect(on_status)
                self.assertEqual(invoked, [True])
                for p in candidates.values():
                    self.assertTrue(p.retiring)
                    p.reaped = True
                self.tick(3)
                if action == 'race':
                    newer = [p for p in FakePlayer.instances if p.source == 'newest']
                    self.assertEqual(len(newer), 2)
                    self.assertFalse(any(p.source == 'outer' for p in FakePlayer.instances))
                    self.ready(newer[0])
                    self.complete_handoff(newer[0])
                else:
                    self.assertTrue(self.widget.closed)
                    self.assertFalse(any(p.source == 'outer' for p in FakePlayer.instances))
                    self.assertTrue(all(p.retiring for p in FakePlayer.instances))

    def test_candidate_extractor_diagnostic_logs_only_fixed_class(self):
        candidates = self.start()
        for p in candidates.values():
            p.emit('extractor_diagnostic', classification='secret-source-url')
            p.emit('extractor_diagnostic', classification=['http_403'])
            p.emit('extractor_diagnostic', classification='http_403', detail='secret-detail')
        with self.assertLogs('zaptux.audio', level='WARNING') as captured:
            self.tick()
        records = [r for r in captured.records if hasattr(r, 'extractor_class')]
        self.assertEqual([r.__dict__['extractor_class'] for r in records], ['http_403', 'http_403'])
        self.assertNotIn('secret', repr([r.__dict__ for r in captured.records]))
        self.assertNotIn('error', self.statuses)

    def test_capacity_below_three_rejected_without_starting_players(self):
        widget = video.VideoWidget(audio='null', max_processes=2, frame_size=(2, 2))
        widget.timer.stop()
        try:
            with self.assertRaises((ValueError, RuntimeError)):
                widget.load_live_race('https://example.invalid/live', timeout=60)
            widget._tick()
            self.assertEqual(FakePlayer.instances, [])
        finally:
            widget.shutdown()
            widget._tick()
            widget.deleteLater()

    def test_cancel_supersede_and_stop_retire_candidates_and_ignore_late_events(self):
        for action in ('cancel', 'supersede', 'stop'):
            with self.subTest(action=action):
                if FakePlayer.instances:
                    self.tearDown_subcase()
                candidates = self.start()
                if action == 'cancel':
                    self.assertTrue(self.widget.cancel_pending())
                elif action == 'supersede':
                    self.widget.load_file('replacement', timeout=60)
                else:
                    self.widget.stop()
                for p in candidates.values():
                    self.assertTrue(p.retiring)
                    p.emit('loaded', mute='yes', volume=100)
                    p.emit('frame')
                    p.emit('error', detail='stale')
                    p.reaped = True
                self.tick(2)
                self.assertNotIn(self.widget.current, candidates.values())
                self.assertNotIn('error', self.statuses)
                self.now += 20
                self.tick(2)
                self.assertFalse(any(p.transport == 'streamlink' for p in FakePlayer.instances[2:]))

    def test_cancel_after_winner_unmute_waits_for_death_before_restoring_old_audio(self):
        old = FakePlayer('old', 'null', (2, 2))
        old.loaded = old.has_frame = True
        old.mute = 'no'
        self.widget.current = cast(video.Player, old)
        # Exclude the manually installed current player from candidate accounting.
        FakePlayer.instances = []
        candidates = self.start()
        winner, loser = candidates['direct'], candidates['streamlink']
        self.ready(winner)
        old.ack_last_mute()
        self.tick()
        self.assertEqual(winner.commands[-1][0], 'mute')
        self.assertFalse(winner.commands[-1][1]['value'])
        self.widget.cancel_pending()
        self.assertTrue(winner.killed)
        self.assertTrue(winner.retiring)
        self.assertTrue(loser.retiring)
        self.assertFalse(any(k == 'mute' and not v['value'] for k, v in old.commands))
        winner.emit('mute_ack', mute='no', request=winner.commands[-1][1]['request'])
        self.tick()
        self.assertFalse(any(k == 'mute' and not v['value'] for k, v in old.commands))
        winner.reaped = True
        self.tick()
        self.assertTrue(any(k == 'mute' and not v['value'] for k, v in old.commands))
        self.assertIs(self.widget.current, old)
        self.assertNotEqual(self.widget.status[0], 'loaded')


if __name__ == '__main__':
    unittest.main()
