"""Focused mode-selection and software-sizing contracts without a display server."""
import json
import os
import socket
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from channels.config import ConfigStore
from channels.models import Settings
from mpv_handoff import video
from mpv_handoff.test_live_race_widget import FakePlayer
from setup_ui.dialog import SetupDialog


class ModePlayer(FakePlayer):
    def __init__(self, source, audio, frame_size, *, native_parent=None, render_backend=None, **options):
        super().__init__(source, audio, frame_size, **options)
        self.native_parent = native_parent
        self.render_backend = render_backend
        self.width, self.height = frame_size
        self.resize_wanted = self.resize_sent = frame_size

    def request_resize(self, size):
        self.resize_wanted = size

    def flush_resize(self):
        pass


class RenderModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakePlayer.instances = []
        self.player_patch = patch.object(video, 'Player', ModePlayer)
        self.player_patch.start()
        self.addCleanup(self.player_patch.stop)
        self.widget = video.VideoWidget(audio='null', dynamic_resize=True, frame_size=(3840, 2160))
        self.widget.timer.stop()
        self.widget.resize(3840, 2160)
        self.widget.show()
        self.addCleanup(self.cleanup_widget)

    def cleanup_widget(self):
        self.widget.shutdown()
        for player in FakePlayer.instances:
            player.reaped = True
        self.widget._tick()
        self.widget.deleteLater()

    def test_legacy_settings_setup_and_widget_preserve_resolution_until_selection(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'config.json')
            for resolution in ('auto', 'auto_session', '720p', '1080p', '1440p', '2160p'):
                with self.subTest(resolution=resolution):
                    store.path.write_text(json.dumps(legacy | {'render_resolution': resolution}))
                    settings = store.load()
                    dialog = SetupDialog(json.loads(json.dumps(asdict(settings))))
                    dialog.playback_diagnostics.setChecked(True)
                    dialog.accept()
                    result = dialog.result_settings()
                    result.pop('_channel_number_map')
                    store.save(Settings.from_dict(result))
                    settings = store.load()
                    self.assertIsNone(settings.render_mode)
                    self.assertEqual(settings.render_resolution, resolution)
                    self.widget.set_render_mode(settings.render_mode)
                    self.widget.set_render_resolution(settings.render_resolution)
                    player = ModePlayer('legacy', 'null', (3840, 2160))
                    player.dynamic, player._render_mode = True, settings.render_mode
                    self.widget.current = player
                    self.widget._auto_cap = 720 if resolution == 'auto_session' else None
                    self.widget._metrics_player = None
                    self.widget._sync_metrics_player()
                    self.assertEqual(self.widget._resolution_for(player), resolution)
                    if resolution == 'auto_session':
                        self.assertEqual(self.widget.get_session_render_cap(), 720)
                    with patch.object(video.time, 'monotonic', side_effect=[100.0, 100.2]):
                        self.widget._update_dynamic_size()
                        self.widget._update_dynamic_size()
                    expected = 720 if resolution == 'auto_session' else video.RENDER_HEIGHTS[resolution]
                    self.assertEqual(player.resize_wanted[1], expected or 2160)
                    dialog = SetupDialog(json.loads(json.dumps(asdict(settings))))
                    dialog.render_mode.setCurrentIndex(dialog.render_mode.findData('software'))
                    dialog.accept()
                    result = dialog.result_settings()
                    result.pop('_channel_number_map')
                    store.save(Settings.from_dict(result))
                    selected = store.load()
                    self.assertEqual(selected.render_mode, 'software')
                    self.assertEqual(selected.render_resolution, resolution)
                    player._render_mode = selected.render_mode
                    self.assertEqual(self.widget._resolution_for(player), 'auto')
                    self.widget.current = None

    def test_validation(self):
        for mode in (None, 'auto', 'hardware', 'software', 'software_low'):
            self.widget.set_render_mode(mode)
            self.assertEqual(self.widget.render_mode, mode)
        for mode in ('native', '', True, [], 42):
            with self.assertRaises(ValueError):
                self.widget.set_render_mode(mode)

    def test_xcb_selection_is_lazy_and_software_ignores_native_host(self):
        x11 = Mock()
        with patch.object(video.QGuiApplication, 'platformName', return_value='xcb'), \
             patch.object(video, 'X11Native', return_value=x11) as factory, \
             patch.object(self.widget, 'winId', return_value=123), \
             patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': '0'}):
            self.widget.set_render_mode('hardware')
            factory.assert_not_called()
            self.widget.load_file('native')
            self.widget.set_render_mode('software')
            self.widget._tick()
            native = FakePlayer.instances[-1]
            self.assertEqual((native.native_parent, native.render_backend), (123, 'native'))
            factory.assert_called_once()
            self.widget.load_file('software')
            self.widget._tick()
            software = FakePlayer.instances[-1]
            self.assertEqual((software.native_parent, software.render_backend), (None, 'software'))
            self.widget.set_render_mode(None)
            self.widget.load_file('legacy')
            self.widget._tick()
            legacy = FakePlayer.instances[-1]
            self.assertEqual((legacy.native_parent, legacy.render_backend), (None, None))
            self.widget.set_render_mode('auto')
            self.widget.load_file('auto')
            for player in self.widget.retired:
                player.reaped = True
            self.widget._tick()
            auto = FakePlayer.instances[-1]
            self.assertEqual((auto.native_parent, auto.render_backend), (123, 'native'))

    def test_auto_and_hardware_availability(self):
        with patch.object(video.QGuiApplication, 'platformName', return_value='offscreen'):
            self.widget.set_render_mode('hardware')
            self.widget.load_file('unavailable')
            self.widget._tick()
            self.assertEqual(self.widget.status[0], 'error')
            self.assertIn('requires Qt xcb', self.widget.status[1])
            self.widget.set_render_mode('auto')
            self.widget.load_file('auto')
            self.widget._tick()
            self.assertEqual(FakePlayer.instances[-1].render_backend, 'software')
        with patch.object(video.QGuiApplication, 'platformName', return_value='xcb'), \
             patch.object(video, 'X11Native', side_effect=OSError('no X11')):
            self.widget.set_render_mode('hardware')
            self.widget.load_file('unavailable')
            self.widget._tick()
            self.assertIn('native X11 rendering unavailable', self.widget.status[1])

    def test_non_xcb_auto_uses_software_sizing_for_single_and_race(self):
        self.widget.dynamic_resize = False
        self.widget.resize(1600, 900)
        self.widget.set_render_resolution('720p')
        self.widget.set_render_mode('auto')
        with patch.object(video.QGuiApplication, 'platformName', return_value='wayland'):
            for race in (False, True):
                for fixed in (False, True):
                    with self.subTest(race=race, fixed=fixed):
                        load = self.widget.load_live_race if race else self.widget.load_file
                        load('video', **({'frame_size': (640, 360)} if fixed else {}))
                        self.widget._tick()
                        players = ([p for p, _ in self.widget.race_players.values()] if race
                                   else [self.widget.pending])
                        self.assertEqual(len(players), 2 if race else 1)
                        for player in players:
                            self.assertEqual(player.render_backend, 'software')
                            self.assertEqual(player._render_mode, 'software')
                            self.assertEqual(player.dynamic, not fixed)
                            self.assertEqual((player.width, player.height),
                                             (640, 360) if fixed else (1600, 900))
                            self.assertEqual(self.widget._resolution_for(player), 'auto')
                        self.widget.resize(1000, 500)
                        with patch.object(video.time, 'monotonic', side_effect=[100.0, 100.2]):
                            self.widget._update_dynamic_size()
                            self.widget._update_dynamic_size()
                        for player in players:
                            self.assertEqual(player.resize_wanted, (640, 360) if fixed else (1000, 500))
                        self.widget.cancel_pending()
                        for player in self.widget.retired:
                            player.reaped = True
                        self.widget._tick()
                        self.widget.resize(1600, 900)

    def test_non_xcb_auto_resets_adaptive_cap_after_handoff(self):
        self.widget.dynamic_resize = False
        self.widget.resize(1920, 1080)
        self.widget.set_render_resolution('auto_session')
        self.widget.set_render_mode('auto')
        with patch.object(video.QGuiApplication, 'platformName', return_value='wayland'):
            self.widget.load_file('first')
            self.widget._tick()
            first = self.widget.pending
            first.emit('loaded', mute='yes')
            first.emit('frame')
            self.widget._tick()
            first.ack_last_mute()
            self.widget._tick()
            self.assertIs(self.widget.current, first)
            first.buffering = False
            self.widget.frame_size = self.widget._size_observed = (1920, 1080)
            self.widget._source_fps = 30
            self.widget._source_at = self.widget._last_copy_at = 100.0
            self.widget._update_auto(100.0)
            self.widget._source_at = self.widget._last_copy_at = 102.1
            self.widget._copy_times.extend([102.1] * 10)
            self.widget._update_auto(102.1)
            self.assertEqual(self.widget._auto_cap, 720)
            self.widget.load_file('second')
            self.widget._tick()
            second = self.widget.pending
            self.assertEqual((second.width, second.height), (1920, 1080))
            second.emit('loaded', mute='yes')
            second.emit('frame')
            self.widget._tick()
            first.ack_last_mute()
            self.widget._tick()
            second.ack_last_mute()
            self.widget._tick()
            self.assertIs(self.widget.current, second)
            self.assertIsNone(self.widget._auto_cap)
            self.assertEqual(self.widget._resolution_for(second), 'auto')

    def test_race_captures_mode_and_low_caps_initial_and_resizes(self):
        self.widget.set_render_mode('software_low')
        self.widget.load_live_race('race')
        self.widget.set_render_mode('hardware')
        self.widget._tick()
        self.assertEqual(len(FakePlayer.instances), 2)
        for player in FakePlayer.instances:
            self.assertEqual((player.width, player.height), (1280, 720))
            self.assertEqual(player.render_backend, 'software')
        with patch.object(video.time, 'monotonic', side_effect=[100.0, 100.2]):
            self.widget._update_dynamic_size()
            self.widget._update_dynamic_size()
        for player in FakePlayer.instances:
            self.assertLessEqual(player.resize_wanted[1], 720)
        self.widget.resize(640, 360)
        with patch.object(video.time, 'monotonic', side_effect=[101.0, 101.2]):
            self.widget._update_dynamic_size()
            self.widget._update_dynamic_size()
        for player in FakePlayer.instances:
            self.assertEqual(player.resize_wanted, (640, 360))
        self.widget.load_file('fixed', frame_size=(1920, 1080))
        # The new request selects hardware; the already running race remains software.
        self.assertTrue(all(p.render_backend == 'software' for p in FakePlayer.instances))

    def test_low_fixed_size_and_software_auto_per_video(self):
        self.widget.set_render_resolution('1080p')
        self.widget.set_render_mode('software_low')
        self.widget.load_file('fixed', frame_size=(1920, 1080))
        self.assertEqual(self.widget.waiting[3], (1280, 720))
        self.widget.load_file('dynamic')
        self.widget._tick()
        player = self.widget.pending
        self.assertEqual((player.width, player.height), (1280, 720))
        self.widget.current, self.widget.pending = player, None
        self.widget._auto_cap = 480
        self.widget._metrics_player = None
        self.widget._sync_metrics_player()
        self.assertIsNone(self.widget._auto_cap)
        self.assertEqual(self.widget._resolution_for(player), 'auto')
        self.widget.set_render_mode('hardware')
        self.assertEqual(self.widget._resolution_for(player), 'auto')

    def test_software_enables_dynamic_sizing_with_legacy_fixed_widget_default(self):
        self.widget.dynamic_resize = False
        self.widget.set_render_mode('software')
        self.widget.load_file('video')
        self.assertTrue(self.widget._waiting_dynamic)
        self.widget._tick()
        self.assertTrue(self.widget.pending.dynamic)
        self.widget.load_file('fixed', frame_size=(640, 360))
        self.assertFalse(self.widget._waiting_dynamic)

    def test_both_software_modes_adapt_and_next_load_starts_fresh(self):
        for mode, initial, expected in (('software', (3840, 2160), 1440),
                                        ('software_low', (1280, 720), 480)):
            with self.subTest(mode=mode):
                self.widget.stop()
                self.widget.set_render_resolution('1080p')
                self.widget.set_render_mode(mode)
                self.widget.load_file('video')
                self.widget._tick()
                player = self.widget.pending
                self.widget.current, self.widget.pending = player, None
                self.widget._sync_metrics_player()
                player.loaded, player.buffering = True, False
                self.widget.status, self.widget.phase = ('loaded', None), None
                self.widget.frame_size = initial
                self.widget._size_observed = initial
                self.widget._source_fps = 30
                self.widget._source_at = self.widget._last_copy_at = 100.0
                self.widget._update_auto(100.0)
                self.widget._source_at = self.widget._last_copy_at = 102.1
                self.widget._copy_times.extend([102.1] * 10)
                self.widget._update_auto(102.1)
                self.assertEqual(self.widget._auto_cap, expected)
                self.widget.load_file('next')
                self.assertEqual(self.widget.waiting[3], initial)

    def test_player_forwards_backend_in_start_packet(self):
        self.player_patch.stop()
        packets = []
        def spawn(args, **kwargs):
            with socket.fromfd(int(args[2]), socket.AF_UNIX, socket.SOCK_SEQPACKET) as child:
                packets.append(json.loads(child.recv(video.MAX_START_PACKET)))
            return Mock(pid=123)
        with patch.object(video.subprocess, 'Popen', side_effect=spawn):
            for backend, parent in ((None, None), ('software', None), ('native', 99)):
                player = video.Player('test', 'null', (2, 2), render_backend=backend, native_parent=parent)
                player.resources.close()
        self.assertNotIn('render_backend', packets[0])
        self.assertEqual(packets[1]['render_backend'], 'software')
        self.assertEqual((packets[2]['render_backend'], packets[2]['native_parent']), ('native', 99))
        with self.assertRaises(ValueError):
            video.Player('test', 'null', (2, 2), render_backend='native')
