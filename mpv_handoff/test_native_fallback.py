"""Auto native fallback contracts, driven without worker processes or X11."""
import json
import os
import socket
import unittest
from typing import Any, cast
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from mpv_handoff import video
from mpv_handoff.test_live_race_widget import REAL_PLAYER
from mpv_handoff.test_live_race_widget import FakePlayer as _FakePlayer
from mpv_handoff.test_render_modes import ModePlayer

FakePlayer: Any = _FakePlayer


class FallbackPlayer(ModePlayer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.native_window = None
        self.native_ready = False


class NativeFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakePlayer.instances = []
        self.player_patch = patch.object(video, 'Player', FallbackPlayer)
        self.platform_patch = patch.object(video.QGuiApplication, 'platformName', return_value='xcb')
        self.player_patch.start()
        self.platform_patch.start()
        self.addCleanup(self.player_patch.stop)
        self.addCleanup(self.platform_patch.stop)
        self.widget: Any = video.VideoWidget(audio='null', max_processes=3, frame_size=(640, 360))
        self.widget.timer.stop()
        self.widget._native_x11 = Mock()
        self.widget._native_parent = 42
        self.host_patch = patch.object(self.widget, '_native_host', return_value=42)
        self.host = self.host_patch.start()
        self.addCleanup(self.host_patch.stop)
        self.widget.set_render_mode('auto')
        self.addCleanup(self.cleanup_widget)

    def cleanup_widget(self):
        self.widget.shutdown()
        for player in FakePlayer.instances:
            player.reaped = True
        self.widget._tick()
        self.widget.deleteLater()

    def tick(self):
        self.widget._tick()

    def ready_native(self, player, window=100):
        player.emit('native_window', window=window)
        player.emit('native_ready')
        player.emit('loaded', mute='yes')
        self.tick()
        player.ack_last_mute()
        self.tick()

    def test_exited_native_backlog_preserves_fallback_classification(self):
        for race in (False, True):
            with self.subTest(race=race):
                if race:
                    self.widget.load_live_race('race')
                else:
                    self.widget.load_file('single')
                self.tick()
                player = FakePlayer.instances[-2] if race else self.widget.pending
                parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                self.addCleanup(parent.close)
                self.addCleanup(child.close)
                parent.setblocking(False)
                player.socket = parent
                player.events = lambda player=player: REAL_PLAYER.events(cast(video.Player, player))
                player.exited = lambda: True
                self.widget._native_x11.place.side_effect = OSError('window destroyed')
                events = ([{'kind': 'native_window', 'window': 100}]
                          + [{'kind': 'volume_ack', 'volume': '100'}] * 63
                          + [{'kind': 'error', 'error_kind': 'end_file', 'mpv_reason': 4, 'mpv_error': -20}])
                for event in events:
                    child.send(json.dumps(event).encode())
                self.tick()
                self.assertFalse(player.retiring)
                self.tick()
                self.assertTrue(player.retiring)
                self.assertEqual(self.widget._race_mode if race else self.widget._waiting_mode, 'software')
                self.widget._native_x11.place.assert_not_called()
                self.widget._native_x11.place.side_effect = None
                self.widget.cancel_pending()
                for retired in self.widget.retired:
                    retired.reaped = True
                self.tick()

    def test_live_native_full_batch_defers_placement_and_fallbacks_on_error(self):
        self.widget.load_live_race('race')
        self.tick()
        player, sibling = FakePlayer.instances[-2:]
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        parent.setblocking(False)
        player.socket = parent
        player.events = lambda: REAL_PLAYER.events(cast(video.Player, player))
        self.widget._native_x11.place.side_effect = OSError('window destroyed')
        events = ([{'kind': 'native_window', 'window': 100}, {'kind': 'native_ready'},
                   {'kind': 'loaded', 'mute': 'yes'}]
                  + [{'kind': 'volume_ack', 'volume': '100'}] * 61
                  + [{'kind': 'error', 'native_stage': 'create_window', 'detail': 'native failed'}])
        for event in events:
            child.send(json.dumps(event).encode())
        self.tick()
        self.assertIn('direct', self.widget.race_players)
        self.assertFalse(sibling.retiring)
        self.widget._native_x11.place.assert_not_called()
        self.tick()
        self.assertEqual(self.widget._race_mode, 'software')
        self.assertTrue(player.retiring and sibling.retiring)
        self.widget._native_x11.place.assert_not_called()
        self.widget._native_x11.place.side_effect = None

    def test_single_fallback_waits_for_capacity_and_handoff_hides_old(self):
        self.widget.max_processes = 2
        self.widget.load_file('old')
        self.tick()
        old = self.widget.pending
        self.ready_native(old)
        generation = self.widget.load_file('new', preserve_current_on_failure=True)
        self.tick()
        failed = self.widget.pending
        failed.emit('error', error_kind='end_file', mpv_reason=4, mpv_error=-20)
        self.tick()
        self.assertEqual(self.widget.generation, generation)
        self.assertIs(self.widget.current, old)
        self.assertTrue(failed.retiring)
        self.assertEqual(self.widget._waiting_mode, 'software')
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 2)
        failed.reaped = True
        self.tick()
        replacement = self.widget.pending
        self.assertEqual(replacement.render_backend, 'software')
        replacement.emit('loaded', mute='yes')
        replacement.emit('frame')
        self.tick()
        self.assertIs(self.widget.current, old)
        self.widget._native_x11.hide.assert_not_called()
        old.ack_last_mute()
        self.tick()
        replacement.ack_last_mute()
        self.tick()
        self.assertIs(self.widget.current, replacement)
        self.widget._native_x11.hide.assert_called_with(100)
        self.assertEqual(self.widget.generation, generation)

    def test_race_fallback_without_options_does_not_retire_players(self):
        self.widget.load_live_race('race')
        self.tick()
        players = list(FakePlayer.instances)
        self.widget.race_options = None
        self.assertFalse(self.widget._fallback_race())
        self.assertTrue(all(not player.retiring for player in players))

    def test_race_fallback_retires_both_and_cancellation_blocks_restart(self):
        generation = self.widget.load_live_race('race')
        self.tick()
        direct, stream = FakePlayer.instances
        direct.emit('error', error_kind='end_file', mpv_reason=4, mpv_error=-20)
        stream.emit('native_window', window=200)
        self.tick()
        self.assertTrue(direct.retiring and stream.retiring)
        self.assertIsNone(stream.native_window)
        self.widget._native_x11.place.assert_not_called()
        self.assertEqual(self.widget._race_mode, 'software')
        self.assertEqual(self.widget.generation, generation)
        self.widget.cancel_pending()
        direct.reaped = stream.reaped = True
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 2)
        self.assertIsNone(self.widget.race)

    def test_retired_candidate_late_window_event_cannot_change_handoff(self):
        self.widget.load_file('old')
        self.tick()
        old = self.widget.pending
        self.ready_native(old)
        self.widget.load_live_race('race')
        self.tick()
        direct, stream = FakePlayer.instances[-2:]
        direct.emit('error', native_stage='create_window')
        self.tick()
        self.widget._native_x11.reset_mock()
        stream.emit('native_window', window=200)
        stream.emit('native_ready')
        stream.emit('loaded', mute='yes')
        self.widget.cancel_pending()
        direct.reaped = stream.reaped = True
        self.tick()
        self.assertIs(self.widget.current, old)
        self.assertIsNone(self.widget.pending)
        self.assertIsNone(stream.native_window)
        self.widget._native_x11.place.assert_not_called()
        self.widget._native_x11.raise_window.assert_not_called()
        self.widget._native_x11.hide.assert_not_called()

    def test_race_relaunch_respects_capacity_and_preserves_mode(self):
        self.widget.load_live_race('race')
        self.tick()
        first, _second = FakePlayer.instances
        first.emit('error', native_stage='create_window')
        self.tick()
        self.widget.set_render_mode('hardware')
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 3)
        self.assertEqual(FakePlayer.instances[-1].render_backend, 'software')
        first.reaped = True
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 4)
        self.assertEqual(FakePlayer.instances[-1].render_backend, 'software')

    def test_host_failure_falls_back_but_hardware_is_strict(self):
        self.host.side_effect = RuntimeError('invalid native host')
        self.widget.load_file('auto')
        self.tick()
        self.assertEqual(self.widget._waiting_mode, 'software')
        self.tick()
        self.assertEqual(self.widget.pending.render_backend, 'software')
        self.widget.set_render_mode('hardware')
        self.widget.load_file('strict')
        self.tick()
        self.assertEqual(self.widget.status[0], 'error')
        self.assertIsNone(self.widget.waiting)

    def test_hardware_attribute_error_reports_single_startup_failure(self):
        self.widget.set_render_mode('hardware')
        self.host.side_effect = AttributeError('missing native symbol')
        self.widget.load_file('strict')
        self.tick()
        self.assertEqual(self.widget.status, ('error', 'missing native symbol'))
        self.assertIsNone(self.widget.phase)
        self.assertIsNone(self.widget.waiting)
        self.assertIsNone(self.widget.pending)
        self.assertEqual(FakePlayer.instances, [])

    def test_hardware_attribute_error_fails_race_candidates_without_fallback(self):
        self.widget.set_render_mode('hardware')
        self.host.side_effect = AttributeError('missing native symbol')
        self.widget.load_live_race('strict')
        self.widget.race.round = self.widget.race.MAX_ROUNDS
        self.tick()
        self.assertEqual(self.host.call_count, 2)
        self.assertEqual(self.widget.status, ('error', 'missing native symbol'))
        self.assertIsNone(self.widget.phase)
        self.assertIsNone(self.widget.race)
        self.assertEqual(FakePlayer.instances, [])

    def test_race_with_current_waits_for_both_native_slots(self):
        self.widget.set_render_resolution('auto_session')
        self.widget.load_file('old')
        self.tick()
        old = self.widget.pending
        self.ready_native(old)
        self.widget._auto_cap = 480
        generation = self.widget.load_live_race('race')
        self.tick()
        first, second = FakePlayer.instances[-2:]
        second.emit('error', native_stage='create_window')
        self.tick()
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 3)
        self.assertIs(self.widget.current, old)
        first.reaped = True
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 4)
        software = FakePlayer.instances[-1]
        self.assertEqual(software.render_backend, 'software')
        second.reaped = True
        self.tick()
        self.assertEqual(len(FakePlayer.instances), 5)
        software.emit('loaded', mute='yes')
        software.emit('frame')
        self.tick()
        self.assertIs(self.widget.current, old)
        old.ack_last_mute()
        self.tick()
        software.ack_last_mute()
        self.tick()
        self.assertIs(self.widget.current, software)
        self.assertEqual(self.widget._resolution_for(software), 'auto')
        self.assertIsNone(self.widget._auto_cap)
        self.assertEqual(self.widget.generation, generation)
        self.widget._native_x11.hide.assert_called_with(100)

    def test_single_fallback_adapts_unless_size_was_explicit(self):
        self.widget.resize(800, 450)
        self.widget.show()
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                if explicit:
                    self.widget.load_file('auto', frame_size=(640, 360))
                else:
                    self.widget.load_file('auto')
                self.tick()
                native = self.widget.pending
                native.emit('error', native_stage='create_window')
                self.tick()
                self.tick()
                software = self.widget.pending
                self.assertEqual(software.dynamic, not explicit)
                self.assertEqual((software.width, software.height), (640, 360) if explicit else (800, 450))
                self.widget.resize(1000, 500)
                self.tick()
                self.widget._size_changed_at -= 1
                self.tick()
                self.assertEqual(software.resize_wanted, (640, 360) if explicit else (1000, 500))
                self.widget.cancel_pending()
                for player in self.widget.retired:
                    player.reaped = True
                self.tick()
                self.widget.resize(800, 450)

    def test_race_fallback_adapts_unless_size_was_explicit(self):
        self.widget.resize(800, 450)
        self.widget.show()
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                if explicit:
                    self.widget.load_live_race('race', frame_size=(640, 360))
                else:
                    self.widget.load_live_race('race')
                self.tick()
                first, second = FakePlayer.instances[-2:]
                first.emit('error', native_stage='create_window')
                self.tick()
                first.reaped = second.reaped = True
                self.tick()
                replacements = FakePlayer.instances[-2:]
                for player in replacements:
                    self.assertEqual(player.render_backend, 'software')
                    self.assertEqual(player.dynamic, not explicit)
                    self.assertEqual((player.width, player.height), (640, 360) if explicit else (800, 450))
                self.widget.resize(1000, 500)
                self.tick()
                self.widget._size_changed_at -= 1
                self.tick()
                for player in replacements:
                    self.assertEqual(player.resize_wanted, (640, 360) if explicit else (1000, 500))
                self.widget.cancel_pending()
                for player in self.widget.retired:
                    player.reaped = True
                self.tick()
                self.widget.resize(800, 450)

    def test_fallback_software_cap_resets_per_video_in_auto_session(self):
        self.widget.resize(1600, 900)
        self.widget.show()
        self.widget.set_render_resolution('auto_session')
        for name in ('first', 'second'):
            self.widget.load_file(name)
            self.tick()
            native = self.widget.pending
            native.emit('error', native_stage='create_window')
            self.tick()
            self.tick()
            software = self.widget.pending
            self.assertEqual(software._render_mode, 'software')
            self.assertEqual((software.width, software.height), (1600, 900))
            software.emit('loaded', mute='yes')
            software.emit('frame')
            self.tick()
            if self.widget.current:
                self.widget.current.ack_last_mute()
                self.tick()
            software.ack_last_mute()
            self.tick()
            self.assertIs(self.widget.current, software)
            self.assertEqual(self.widget._resolution_for(software), 'auto')
            self.assertIsNone(self.widget._auto_cap)
            self.widget._auto_cap = 480
            native.reaped = True
            for player in self.widget.retired:
                player.reaped = True
            self.tick()

    def test_pre_ready_playback_errors_retry_once_in_auto(self):
        errors = (
            {'error_kind': 'end_file', 'mpv_reason': 4, 'mpv_error': -20},
            {'error_kind': 'async', 'mpv_event_id': 5, 'request': 1, 'mpv_error': -1},
        )
        for race in (False, True):
            for error in errors:
                with self.subTest(race=race, error=error):
                    if race:
                        generation = self.widget.load_live_race('race')
                    else:
                        generation = self.widget.load_file('single')
                    deadline = self.widget.race_deadline if race else self.widget.deadline
                    self.tick()
                    natives = list(self.widget.race_players.values()) if race else [(self.widget.pending, None)]
                    natives[0][0].emit('error', **error)
                    self.tick()
                    self.assertTrue(all(player.retiring for player, _ in natives))
                    self.assertEqual(self.widget.generation, generation)
                    self.assertEqual(self.widget.race_deadline if race else self.widget.deadline, deadline)
                    self.assertEqual(self.widget._race_mode if race else self.widget._waiting_mode, 'software')
                    for player, _ in natives:
                        player.reaped = True
                    self.tick()
                    replacements = ([entry[0] for entry in self.widget.race_players.values()]
                                    if race else [self.widget.pending])
                    self.assertEqual(len(replacements), 2 if race else 1)
                    self.assertTrue(all(p.render_backend == 'software' for p in replacements))
                    for player in replacements:
                        player.emit('error', **error)
                    if race:
                        self.widget.race.round = self.widget.race.MAX_ROUNDS
                    self.tick()
                    self.assertEqual(self.widget.status[0], 'error')
                    self.assertIsNone(self.widget.race if race else self.widget.waiting)
                    self.widget.cancel_pending()
                    for player in self.widget.retired:
                        player.reaped = True
                    self.tick()

    def test_playback_retry_does_not_extend_deadline_while_waiting_for_capacity(self):
        for race in (False, True):
            with self.subTest(race=race), patch.object(video.time, 'monotonic', return_value=100.0) as clock:
                self.widget.max_processes = 3 if race else 1
                if race:
                    self.widget.load_live_race('race', timeout=10)
                else:
                    self.widget.load_file('single', timeout=10)
                self.tick()
                players = ([entry[0] for entry in self.widget.race_players.values()]
                           if race else [self.widget.pending])
                players[0].emit('error', error_kind='end_file', mpv_reason=4, mpv_error=-20)
                self.tick()
                if race:
                    # Fill the remaining slot so the replacement cannot start.
                    self.widget.max_processes = 2
                    self.widget.race.round = self.widget.race.MAX_ROUNDS
                count = len(FakePlayer.instances)
                clock.return_value = 110.0
                self.tick()
                self.assertEqual(self.widget.status[0], 'timeout')
                self.assertEqual(len(FakePlayer.instances), count)
                for player in self.widget.retired:
                    player.reaped = True
                self.tick()

    def test_playback_errors_are_strict_in_hardware(self):
        for race in (False, True):
            with self.subTest(race=race):
                self.widget.set_render_mode('hardware')
                if race:
                    self.widget.load_live_race('race')
                else:
                    self.widget.load_file('single')
                self.tick()
                players = ([entry[0] for entry in self.widget.race_players.values()]
                           if race else [self.widget.pending])
                if race:
                    self.widget.race.round = self.widget.race.MAX_ROUNDS
                for player in players:
                    player.emit('error', error_kind='end_file', mpv_reason=4, mpv_error=-20)
                self.tick()
                self.assertEqual(self.widget.status[0], 'error')
                self.assertTrue(all(p.render_backend == 'native' for p in players))
                self.assertIsNone(self.widget.race if race else self.widget.waiting)
                for player in self.widget.retired:
                    player.reaped = True
                self.tick()

    def test_pre_ready_property_error_does_not_retry(self):
        for race in (False, True):
            with self.subTest(race=race):
                if race:
                    self.widget.load_live_race('race')
                else:
                    self.widget.load_file('single')
                self.tick()
                players = ([entry[0] for entry in self.widget.race_players.values()]
                           if race else [self.widget.pending])
                players[0].emit('error', error_kind='async', mpv_event_id=4, request=1)
                self.tick()
                self.assertEqual(self.widget._race_mode if race else self.widget._waiting_mode, 'auto')
                if race:
                    self.assertFalse(players[1].retiring)
                else:
                    self.assertEqual(self.widget.status[0], 'error')
                self.widget.cancel_pending()
                for player in self.widget.retired:
                    player.reaped = True
                self.tick()

    def test_ready_native_playback_error_does_not_retry(self):
        for race in (False, True):
            with self.subTest(race=race):
                if race:
                    self.widget.load_live_race('race')
                else:
                    self.widget.load_file('single')
                self.tick()
                player = (next(iter(self.widget.race_players.values()))[0]
                          if race else self.widget.pending)
                player.emit('native_window', window=100)
                player.emit('native_ready')
                player.emit('loaded', mute='yes')
                player.emit('error', error_kind='end_file', mpv_reason=4, mpv_error=-20)
                self.tick()
                self.assertEqual(self.widget._race_mode if race else self.widget._waiting_mode, 'auto')
                self.assertTrue(player.retiring)
                self.widget.cancel_pending()
                for retired in self.widget.retired:
                    retired.reaped = True
                self.tick()

    def test_race_media_error_does_not_change_backend(self):
        self.widget.load_live_race('race')
        self.tick()
        first, second = FakePlayer.instances
        first.emit('error', native_stage='initialize_mpv')
        self.tick()
        self.assertEqual(self.widget._race_mode, 'auto')
        self.assertFalse(second.retiring)
        self.assertEqual(len(FakePlayer.instances), 2)

    def test_race_host_failure_retires_started_candidate(self):
        self.host.side_effect = [42, RuntimeError('invalid native host')]
        generation = self.widget.load_live_race('race')
        self.tick()
        first = FakePlayer.instances[0]
        self.assertTrue(first.retiring)
        self.assertEqual(self.widget._race_mode, 'software')
        self.assertEqual(self.widget.generation, generation)
        self.tick()
        self.assertTrue(all(p.render_backend == 'software' for p in FakePlayer.instances[1:]))
        self.assertEqual(len(FakePlayer.instances), 3)

    def test_software_failure_does_not_retry_and_timeout_does_not_fallback(self):
        self.widget.load_file('auto')
        self.tick()
        native = self.widget.pending
        native.emit('error', native_stage='create_window')
        self.tick()
        self.tick()
        software = self.widget.pending
        software.emit('error', native_stage='create_window')
        self.tick()
        self.assertEqual(self.widget.status[0], 'error')
        self.assertIsNone(self.widget.waiting)
        native.reaped = software.reaped = True
        self.widget.load_file('timeout')
        self.tick()
        self.widget.deadline = 0
        self.tick()
        self.assertEqual(self.widget.status[0], 'timeout')
        self.assertIsNone(self.widget.waiting)

    def test_hardware_create_window_is_strict(self):
        self.widget.set_render_mode('hardware')
        self.widget.load_file('strict')
        self.tick()
        player = self.widget.pending
        player.emit('error', native_stage='create_window')
        self.tick()
        self.assertEqual(self.widget.status[0], 'error')
        self.assertIsNone(self.widget.waiting)
        self.assertEqual(len(FakePlayer.instances), 1)

    def test_non_create_errors_and_handoff_do_not_fallback(self):
        for stage in (None, 'initialize_mpv'):
            with self.subTest(stage=stage):
                self.widget.load_file('bad')
                self.tick()
                player = self.widget.pending
                player.emit('error', native_stage=stage)
                self.tick()
                self.assertEqual(self.widget.status[0], 'error')
                self.assertIsNone(self.widget.waiting)
                player.reaped = True
        self.widget.load_file('handoff')
        self.tick()
        player = self.widget.pending
        player.emit('native_window', window=101)
        player.emit('native_ready')
        player.emit('loaded', mute='yes')
        self.tick()
        self.assertEqual(self.widget.phase, 'unmuting')
        player.emit('error', native_stage='create_window')
        self.tick()
        self.assertEqual(self.widget.status[0], 'error')
        self.assertIsNone(self.widget.waiting)


if __name__ == '__main__':
    unittest.main()
