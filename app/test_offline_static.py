"""Offline static controller transitions and real-player smoke coverage."""

import ctypes.util
import hashlib
import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from main import OFFLINE_STATIC_SOURCE, Window
from PySide6.QtTest import QTest

from app import app_test_support
from channels import Channel, Settings


class OfflineStaticTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.one = Channel(1, 'One', 'file', '/one')
        self.two = Channel(2, 'Two', 'file', '/two')
        self.store.save(Settings(False, 1, (self.one, self.two)))
        self.w = self.window()
        # The shared fake keeps this on its handoff; the real widget exposes it directly.
        self.w.video.retired = self.w.video.handoff.retired

    def go_offline(self):
        self.w.video.handoff.status = ('error', 'unavailable')
        self.w.tick()
        self.assertEqual(self.w.offline_static, 'waiting')
        self.assertEqual(self.w.hud._display, (1, 'One', 'offline'))

    def test_virtual_channel_retries_after_15_seconds_with_fresh_discovery(self):
        directory = Channel(1, 'Folder', 'directory', '/dir')
        self.w.settings = Settings(False, 1, (directory, self.two))
        with patch('main.time.monotonic', return_value=100) as clock, \
             patch.object(self.w, 'start_pending'), \
             patch.object(self.w, 'select', wraps=self.w.select) as select:
            self.w.show_offline(directory)
            self.assertEqual(self.w.offline_retry_at, 115)
            self.w.tick()
            clock.return_value = 114.9
            self.w.tick()
            select.assert_not_called()
            clock.return_value = 115
            self.w.tick()
            select.assert_called_once_with(1, fresh=True)
            self.assertEqual(self.w.pending, directory)
            self.assertTrue(self.w.force_next_discovery)
            self.assertIsNone(self.w.offline_retry_at)
            select.reset_mock()
            self.w.pending = None
            clock.return_value = 116
            self.w.show_offline(directory)
            self.assertEqual(self.w.offline_retry_at, 131)
            clock.return_value = 131
            self.w.tick()
            select.assert_called_once_with(1, fresh=True)

    def test_failed_automatic_retry_preserves_static_and_hidden_banner(self):
        directory = Channel(1, 'Folder', 'directory', '/dir')
        self.w.settings = Settings(False, 1, (directory, self.two))
        self.w.show()
        with patch('main.time.monotonic', return_value=100) as clock, \
             patch.object(self.w, 'start_pending'):
            self.w.show_offline(directory)
            self.w.tick_offline_static()
            self.w.video.handoff.status = ('loaded', None)
            self.w.tick_offline_static()
            static_player = self.w.video.current
            self.w.hud.hide()
            clock.return_value = 115
            self.w.tick()
            self.assertTrue(self.w.offline_retrying)
            self.assertIs(self.w.video.current, static_player)
            self.assertTrue(self.w.hud.isHidden())
            self.w.pending = None
            self.w.show_offline(directory)
            self.assertIs(self.w.video.current, static_player)
            self.assertEqual(self.w.offline_static, 'active')
            self.assertEqual(self.w.offline_retry_at, 130)
            self.assertTrue(self.w.hud.isHidden())
            self.w.video.handoff.status = ('error', 'failed retry')
            self.w.tick_offline_static()
            self.assertIs(self.w.video.current, static_player)
            self.assertEqual(self.w.offline_static, 'active')

    def test_successful_automatic_retry_hands_off_from_static(self):
        from virtual_tv.discovery import Media
        directory = Channel(1, 'Folder', 'directory', '/dir')
        self.w.settings = Settings(False, 1, (directory, self.two))
        with patch('main.time.monotonic', return_value=100) as clock, \
             patch.object(self.w, 'start_pending'):
            self.w.show_offline(directory)
            self.w.tick_offline_static()
            self.w.video.handoff.status = ('loaded', None)
            self.w.tick_offline_static()
            static_player = self.w.video.current
            clock.return_value = 115
            self.w.tick()
            self.w.pending = None
            self.w.discovering = True
            self.w.on_discovery_result(self.w.discovery_generation, (Media('/dir/video', 'v', 30),), None)
            self.assertIs(self.w.video.current, static_player)
            self.assertTrue(self.w.offline_retrying)
            self.w.video.handoff.status = ('loaded', None)
            self.w.tick()
            self.assertFalse(self.w.offline_retrying)
            self.assertIsNot(self.w.video.current, static_player)
            assert self.w.hud._display is not None
            self.assertEqual(self.w.hud._display[2], 'live')

    def test_virtual_retry_is_cancelled_on_channel_switch(self):
        directory = Channel(1, 'Folder', 'directory', '/dir')
        self.w.settings = Settings(False, 1, (directory, self.two))
        with patch('main.time.monotonic', return_value=100) as clock:
            self.w.show_offline(directory)
            self.w.select(2)
            self.assertIsNone(self.w.offline_retry_at)
            clock.return_value = 120
            self.w.tick()
            self.assertEqual(self.w.selected, 2)

    def test_waits_for_retired_players_and_repeated_ticks_are_idempotent(self):
        retired = object()
        self.w.video.retired.add(retired)
        with patch.object(self.w.video, 'stop', wraps=self.w.video.stop) as stop:
            self.go_offline()
            for _ in range(3):
                self.w.show_offline(self.one)
                self.w.tick()
            stop.assert_called_once()
            self.assertEqual(self.w.video.loads, ['/one'])
            self.assertEqual(self.w.offline_static, 'waiting')
            self.w.video.retired.remove(retired)
            for _ in range(3):
                self.w.tick()
            self.assertEqual(self.w.video.loads, ['/one', OFFLINE_STATIC_SOURCE])
            self.assertEqual(self.w.video.load_options[-1], {})
            self.assertEqual(self.w.offline_static, 'loading')
            stop.assert_called_once()

    def test_loaded_static_keeps_hud_offline(self):
        self.go_offline()
        self.w.tick()
        self.w.video.handoff.finish(self.w.video.handoff.generation)
        for _ in range(3):
            self.w.tick()
        self.assertEqual(self.w.offline_static, 'active')
        self.assertEqual(self.w.hud._display, (1, 'One', 'offline'))
        self.assertIs(self.w.stack.currentWidget(), self.w.video)
        self.assertTrue(self.w.status.isHidden())
        self.assertEqual(self.w.video.loads, ['/one', OFFLINE_STATIC_SOURCE])
        self.assertIsNone(self.w.live_channel)

    def test_failure_does_not_retry(self):
        for failure in ('error', 'timeout', 'exception'):
            with self.subTest(failure=failure):
                if failure != 'error':
                    self.w.select(1)
                self.go_offline()
                if failure == 'exception':
                    with patch.object(self.w.video, 'load_file', side_effect=OSError('missing')) as load:
                        self.w.tick()
                        load.assert_called_once_with(OFFLINE_STATIC_SOURCE)
                else:
                    self.w.tick()
                    self.w.video.handoff.status = (failure, 'failed')
                    self.w.tick()
                self.assertEqual(self.w.offline_static, 'failed')
                loads = list(self.w.video.loads)
                for _ in range(3):
                    self.w.tick()
                self.assertEqual(self.w.video.loads, loads)
                self.assertEqual(self.w.offline_static, 'failed')
                self.assertEqual(self.w.hud._display, (1, 'One', 'offline'))

    def test_switch_while_waiting_does_not_start_static(self):
        self.w.video.retired.add(object())
        self.go_offline()
        self.w.select(2)
        self.w.video.retired.clear()
        self.w.tick()
        self.assertIsNone(self.w.offline_static)
        self.assertEqual(self.w.video.loads, ['/one', '/two'])
        self.assertEqual(self.w.hud._display, (2, 'Two', 'loading'))

    def test_switch_cancels_loading_and_ignores_late_static_completion(self):
        self.go_offline()
        self.w.tick()
        generation = self.w.video.handoff.generation
        self.w.select(2)
        self.w.video.handoff.finish(generation)
        self.w.tick()
        self.assertIsNone(self.w.offline_static)
        self.assertEqual(self.w.video.loads, ['/one', OFFLINE_STATIC_SOURCE, '/two'])
        self.assertEqual(self.w.video.status[0], 'loading')
        self.assertIsNone(self.w.video.current)
        self.assertEqual(self.w.hud._display, (2, 'Two', 'loading'))
        self.w.video.handoff.finish(self.w.video.handoff.generation)
        self.w.tick()
        self.assertEqual(self.w.hud._display, (2, 'Two', 'live'))
        self.assertEqual(self.w.live_channel, self.two)

    def test_switch_from_playing_static_keeps_offline_player_until_new_channel_loads(self):
        self.go_offline()
        self.w.tick()
        self.w.video.handoff.finish(self.w.video.handoff.generation)
        self.w.tick()
        static_player = self.w.video.current
        self.w.select(2)
        self.w.tick()
        self.assertIs(self.w.video.current, static_player)
        self.assertIsNone(self.w.live_channel)
        self.assertEqual(self.w.hud._display, (2, 'Two', 'loading'))
        self.w.video.handoff.finish(self.w.video.handoff.generation)
        self.w.tick()
        self.assertEqual(self.w.live_channel, self.two)
        self.assertEqual(self.w.hud._display, (2, 'Two', 'live'))

    def test_close_cancels_pending_static_and_prevents_further_ticks(self):
        self.go_offline()
        self.w.tick()
        generation = self.w.video.handoff.generation
        self.w.video.defer_shutdown = True
        self.w.close()
        self.assertTrue(self.w.closing)
        self.assertTrue(self.w.video.stopped)
        self.w.video.handoff.finish(generation)
        for _ in range(3):
            self.w.tick()
        self.assertIsNone(self.w.video.current)
        self.assertEqual(self.w.video.loads, ['/one', OFFLINE_STATIC_SOURCE])
        self.assertFalse(self.w.isVisible())
        self.assertFalse(self.w.shutdown_complete)


class StaticMetadataTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffprobe'), 'ffprobe required')
    def test_live_static_metadata(self):
        self.assertTrue(OFFLINE_STATIC_SOURCE.startswith('av://lavfi:'))
        graph = OFFLINE_STATIC_SOURCE.removeprefix('av://lavfi:')
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-f', 'lavfi', '-read_intervals', '%+0.1',
             '-show_streams', '-of', 'json', graph],
            check=True, capture_output=True, text=True, timeout=10,
        )
        streams = json.loads(result.stdout)['streams']
        video = next(stream for stream in streams if stream['codec_type'] == 'video')
        audio = next(stream for stream in streams if stream['codec_type'] == 'audio')
        self.assertEqual((video['width'], video['height']), (720, 576))
        self.assertEqual(video['sample_aspect_ratio'], '64:45')
        self.assertEqual(video['display_aspect_ratio'], '16:9')
        self.assertEqual(video['avg_frame_rate'], '50/1')
        self.assertEqual(video['pix_fmt'], 'yuv420p')
        self.assertEqual(audio['channels'], 1)
        self.assertEqual(audio['sample_rate'], '48000')


@unittest.skipUnless(ctypes.util.find_library('mpv'), 'libmpv required')
class RealOfflineStaticTests(app_test_support.AppTestCase):
    def test_missing_channel_plays_real_static_and_shuts_down(self):
        from mpv_handoff.video import VideoWidget

        self.store.save(Settings(False, 1, (Channel(1, 'Missing', 'file',
                                                    str(Path(self.temp.name) / 'missing.mp4')),),
                                 render_mode=None))
        window = Window(self.store, lambda parent: VideoWidget(parent, audio='null', frame_size=(160, 90)),
                        cache_path=Path(self.temp.name) / 'cache' / 'metadata.json')
        window.show()

        def wait_for(predicate, seconds=10):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                QTest.qWait(20)
                if predicate():
                    return True
            return False

        try:
            self.assertTrue(wait_for(lambda: window.offline_static in ('active', 'failed')),
                            f'static did not settle: {window.offline_static}, {window.video.status}')
            self.assertEqual(window.offline_static, 'active', window.video.status)
            self.assertEqual(window.hud._display, (1, 'Missing', 'offline'))
            self.assertIs(window.stack.currentWidget(), window.video)
            self.assertTrue(wait_for(lambda: window.video.current is not None and
                                     window.video.current.image is not None), 'no static frame')
            player = window.video.current

            def bright_frame():
                image = player.image
                return image is not None and all(
                    sum(image.pixelColor(x, y).red()
                        for x in range(left, right) for y in range(10, 80)) / ((right - left) * 70) > 30
                    for left, right in ((0, 5), (10, 20), (70, 90), (140, 150), (155, 160)))

            self.assertTrue(wait_for(bright_frame), 'static did not brighten after startup')
            image = player.image.copy()
            self.assertEqual((image.width(), image.height()), (160, 90))
            # Check strips inside both edges as well as the center: pillarboxes can
            # extend well beyond the outermost pixels when a 4:3 source is fitted.
            for left, right in ((0, 5), (10, 20), (70, 90), (140, 150), (155, 160)):
                values = [image.pixelColor(x, y).red()
                          for x in range(left, right) for y in range(10, 80)]
                with self.subTest(strip=(left, right)):
                    self.assertGreater(sum(values) / len(values), 30, 'dark vertical bar')
                    self.assertGreater(max(values) - min(values), 30, 'static lacks noise')
            first = hashlib.sha256(bytes(image.constBits())).digest()
            self.assertTrue(wait_for(lambda: window.video.current is not None and
                                     window.video.current.image is not None and
                                     hashlib.sha256(bytes(window.video.current.image.constBits())).digest() != first),
                            'static frame did not change over time')
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                QTest.qWait(20)
                self.assertIs(window.video.current, player, 'static player changed')
                self.assertEqual(window.offline_static, 'active', window.video.status)
            self.assertIsNotNone(player.image)
            self.assertNotEqual(hashlib.sha256(bytes(player.image.constBits())).digest(), first,
                                'static stopped producing new frames')
        finally:
            window.close()
            self.assertTrue(wait_for(lambda: window.shutdown_complete), 'window shutdown timed out')
