"""Integration tests for numeric and random channel selection."""

from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from app import app_test_support
from channels import Channel, Settings
from virtual_tv.discovery import Media


class ChannelInputTests(app_test_support.AppTestCase):
    def make_window(self):
        channels = (Channel(1, 'One', 'file', '/one'),
                    Channel(12, 'Twelve', 'file', '/twelve'),
                    Channel(23, 'Inactive', 'file', '/inactive', active=False),
                    Channel(24, 'Blank', 'file', '   '))
        self.store.save(Settings(False, 1, channels))
        return self.window()

    def send_key(self, window, key, modifiers=Qt.KeyboardModifier.NoModifier, repeat=False):
        event = QKeyEvent(QKeyEvent.Type.KeyPress, key, modifiers, '', repeat, 1)
        window.keyPressEvent(event)

    def test_f5_refreshes_once_then_advances_videos_without_rediscovery(self):
        channel = Channel(1, 'Folder', 'directory', '/dir')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.time.monotonic', return_value=100) as clock, patch('main.Window.start_pending') as start:
            window = self.window()
            window.discovering = True
            media = (Media('/a', 'a', 10), Media('/b', 'b', 10))
            window.on_discovery_result(window.discovery_generation, media, None)
            original = window.timeline
            start.reset_mock()
            self.key(window, Qt.Key.Key_F5)
            self.assertNotIn(channel, window.sessions)
            self.assertTrue(window.force_next_discovery)
            start.assert_called_once()
            window.discovering = True
            window.on_discovery_result(window.discovery_generation, media, None)
            refreshed = window.timeline
            self.assertIsNot(refreshed, original)
            start.reset_mock()
            loads = len(window.video.loads)
            with patch.object(window, 'full_reload_current_channel', wraps=window.full_reload_current_channel) as reload:
                for now in (111, 121, 131):
                    clock.return_value = now
                    window.advance_timeline()
                reload.assert_not_called()
            start.assert_not_called()
            self.assertIs(window.timeline, refreshed)
            transitions = window.video.loads[loads:]
            self.assertEqual(len(transitions), 3)
            self.assertNotEqual(transitions[0], transitions[1])
            self.assertEqual(transitions[0], transitions[2])

    def test_f5_stops_direct_playback_before_loading_and_logs_new_handoff(self):
        for kind in ('file', 'url'):
            with self.subTest(kind=kind):
                channel = Channel(1, 'Direct', kind, '/one' if kind == 'file' else 'https://example.test/live')
                self.store.save(Settings(False, 1, (channel,)))
                window = self.window()
                window.video.handoff.status = ('loaded', None)
                window.tick()
                old = window.video.current
                original_load = window.video.load_file
                with patch.object(window.video, 'stop', wraps=window.video.stop) as stop, \
                        patch.object(window.video, 'load_file') as load:
                    def check_load(*args, _window=window, _original_load=original_load, **kwargs):
                        stop.assert_called_once_with()
                        self.assertIsNone(_window.video.current)
                        self.assertIsNone(_window.live_channel)
                        return _original_load(*args, **kwargs)

                    load.side_effect = check_load
                    self.key(window, Qt.Key.Key_F5)
                    self.assertIn(old, window.video.handoff.retired)
                    self.assertEqual(window.video.status[0], 'loading')
                    attempt = window.channel_load_attempt
                    self.assertIsNotNone(attempt)
                    assert attempt is not None
                    self.assertEqual(attempt[1], 'reload')
                    self.assertIsNone(attempt[3])
                    window.tick()
                    self.assertIsNotNone(window.channel_load_attempt)
                    window.video.handoff.status = ('loaded', None)
                    window.tick()
                    self.assertIsNone(window.channel_load_attempt)
                    self.assertTrue(any('trigger=reload status=success' in line for line in window.channel_load_log))
                window.close()

    def test_f5_discards_paused_virtual_session(self):
        channel = Channel(1, 'Folder', 'directory', '/dir')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.Window.start_pending'):
            window = self.window()
            window.discovering = True
            window.on_discovery_result(window.discovery_generation, (Media('/a', 'a', 10),), None)
            paused = window.timeline
            self.assertIsNotNone(paused)
            assert paused is not None
            paused.depart()
            window.timeline = window.virtual_channel = window.timeline_position = None
            self.key(window, Qt.Key.Key_F5)
            self.assertNotIn(channel, window.sessions)
            window.discovering = True
            window.on_discovery_result(window.discovery_generation, (Media('/a', 'a', 10),), None)
            self.assertIsNot(window.timeline, paused)

    def test_f5_during_discovery_stops_old_player_and_ignores_old_result(self):
        channel = Channel(1, 'Folder', 'directory', '/dir')
        self.store.save(Settings(False, 1, (channel,)))
        with patch('main.Window.start_pending') as start:
            window = self.window()
            window.video.handoff.status = ('loaded', None)
            window.live_player = window.video.current
            window.live_channel = channel
            window.discovering = True
            generation = window.discovery_generation
            old = window.video.current
            self.key(window, Qt.Key.Key_F5)
            self.assertIn(old, window.video.handoff.retired)
            self.assertIsNone(window.video.current)
            self.assertIsNone(window.live_player)
            self.assertIsNone(window.live_channel)
            self.assertIsNone(window.loading_channel)
            self.assertGreater(window.discovery_generation, generation)
            self.assertTrue(window.force_next_discovery)
            self.assertEqual(window.pending, channel)
            window.discovering = True
            window.on_discovery_result(generation, (Media('/old', 'old', 10),), None)
            self.assertIsNone(window.timeline)
            start.assert_called()

    def test_normal_channel_change_keeps_current_player(self):
        window = self.make_window()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        old = window.video.current
        with patch.object(window.video, 'stop', wraps=window.video.stop) as stop:
            window.select(12)
            stop.assert_not_called()
            self.assertIs(window.video.current, old)
            self.assertNotIn(old, window.video.handoff.retired)
            self.assertEqual(window.video.loads[-1], '/twelve')

    def test_f5_ignores_repeat_setup_modal_and_closing(self):
        window = self.make_window()
        with patch.object(window, 'full_reload_current_channel') as reload:
            self.send_key(window, Qt.Key.Key_F5, repeat=True)
            window.setup_open = True
            self.key(window, Qt.Key.Key_F5)
            window.setup_open = False
            with patch('main.QApplication.activeModalWidget', return_value=object()):
                self.key(window, Qt.Key.Key_F5)
            window.closing = True
            self.key(window, Qt.Key.Key_F5)
            window.closing = False
            reload.assert_not_called()
            self.key(window, Qt.Key.Key_F5)
            reload.assert_called_once_with()

    def test_f5_delivered_to_playback_menu_and_volume_slider(self):
        window = self.make_window()
        window.show()
        self.app.processEvents()
        window.open_menu()
        self.app.processEvents()
        with patch.object(window, 'full_reload_current_channel') as reload:
            for target in (window.menu, window.volume_slider):
                target.setFocus()
                self.app.processEvents()
                QTest.keyClick(target, Qt.Key.Key_F5)
            self.assertEqual(reload.call_count, 2)
            for target in (window.menu, window.volume_slider):
                QApplication.sendEvent(target, QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_F5,
                                                        Qt.KeyboardModifier.NoModifier, '', True, 1))
            window.setup_open = True
            QTest.keyClick(window.menu, Qt.Key.Key_F5)
            window.setup_open = False
            with patch('main.QApplication.activeModalWidget', return_value=object()):
                QTest.keyClick(window.volume_slider, Qt.Key.Key_F5)
            window.closing = True
            QTest.keyClick(window.menu, Qt.Key.Key_F5)
            window.closing = False
            self.assertEqual(reload.call_count, 2)
        window.menu.hide()

    def test_f5_during_pending_navigation_or_numeric_entry_preserves_selection(self):
        for kind in ('navigation', 'numeric'):
            with self.subTest(kind=kind):
                window = self.make_window()
                window.show()
                self.app.processEvents()
                with patch('main.time.monotonic', return_value=10) as clock:
                    if kind == 'navigation':
                        QTest.keyClick(window, Qt.Key.Key_Up)
                        self.assertEqual(window.navigation_target, 12)
                        deadline = window.navigation_deadline
                    else:
                        QTest.keyClick(window, Qt.Key.Key_1)
                        QTest.keyClick(window, Qt.Key.Key_2)
                        self.assertEqual(window.numeric_digits, '12')
                        deadline = window.numeric_deadline
                    with patch.object(window, 'full_reload_current_channel', wraps=window.full_reload_current_channel) as reload:
                        QTest.keyClick(window, Qt.Key.Key_F5)
                        reload.assert_not_called()
                        self.assertEqual(window.selected, 1)
                        self.assertEqual(window.video.loads, ['/one'])
                        if kind == 'navigation':
                            self.assertEqual((window.navigation_target, window.navigation_deadline), (12, deadline))
                        else:
                            self.assertEqual((window.numeric_digits, window.numeric_deadline), ('12', deadline))
                            self.assertEqual(window.hud._number_input, '12')
                        clock.return_value = 11
                        window.tick()
                        self.assertEqual(window.selected, 12)
                        self.assertEqual(window.video.loads, ['/one', '/twelve'])
                        QTest.keyClick(window, Qt.Key.Key_F5)
                        reload.assert_called_once_with()
                        self.assertEqual(window.video.loads, ['/one', '/twelve', '/twelve'])
                window.close()

    def test_menu_f5_does_not_interrupt_pending_channel_input(self):
        for kind in ('navigation', 'numeric'):
            with self.subTest(kind=kind):
                window = self.make_window()
                window.show()
                self.app.processEvents()
                with patch('main.time.monotonic', return_value=10) as clock:
                    if kind == 'navigation':
                        QTest.keyClick(window, Qt.Key.Key_Up)
                    else:
                        QTest.keyClick(window, Qt.Key.Key_1)
                        QTest.keyClick(window, Qt.Key.Key_2)
                    window.open_menu()
                    self.app.processEvents()
                    with patch.object(window, 'full_reload_current_channel') as reload:
                        QTest.keyClick(window.volume_slider, Qt.Key.Key_F5)
                        reload.assert_not_called()
                        self.assertEqual(window.selected, 1)
                        clock.return_value = 11
                        window.tick()
                        self.assertEqual(window.selected, 12)
                        self.assertEqual(window.video.loads, ['/one', '/twelve'])
                window.menu.hide()
                window.close()

    def test_f5_without_playable_current_channel_does_not_select_fallback(self):
        window = self.make_window()
        for selected in (None, 23, 24, 99):
            with self.subTest(selected=selected):
                window.selected = selected
                with patch.object(window, 'select') as select:
                    self.key(window, Qt.Key.Key_F5)
                    select.assert_not_called()
                self.assertEqual(window.selected, selected)

    def test_numeric_entry_shows_digits_and_restores_banner(self):
        window = self.make_window()
        window.show()
        window.video.handoff.status = ('loaded', None)
        window.tick()
        original = window.hud._display
        window.hud.hide()
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_9)
            self.assertEqual(window.hud._number_input, '9')
            self.assertFalse(window.hud.isHidden())
            self.assertFalse(window.hud.hide_timer.isActive())
            self.key(window, Qt.Key.Key_9)
            self.assertEqual(window.hud._number_input, '99')
            window.tick()
            self.assertEqual(window.hud._number_input, '99')
            clock.return_value = 11
            window.tick()
            self.assertIsNone(window.hud._number_input)
            self.assertEqual(window.hud._display, original)
            self.assertEqual(window.selected, 1)

    def test_numeric_keypad_debounces_from_last_digit(self):
        window = self.make_window()
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_1)
            clock.return_value = 10.4
            self.send_key(window, Qt.Key.Key_2, Qt.KeyboardModifier.KeypadModifier)
            self.assertEqual(window.hud._number_input, '12')
            clock.return_value = 11.39
            window.tick()
            self.assertEqual(window.video.loads, ['/one'])
            self.assertEqual(self.store.load().last_channel, 1)
            clock.return_value = 11.4
            window.tick()
            self.assertEqual(window.video.loads, ['/one', '/twelve'])
            self.assertEqual(window.selected, 12)
            self.assertIsNone(window.hud._number_input)
            self.assertEqual(self.store.load().last_channel, 12)
            window.tick()
            self.assertEqual(window.video.loads, ['/one', '/twelve'])

    def test_invalid_numbers_do_not_switch_or_persist(self):
        window = self.make_window()
        with patch('main.time.monotonic', return_value=10) as clock:
            for digits in ('0', '99', '23', '24', '9' * 33):
                with self.subTest(digits=digits):
                    for digit in digits:
                        self.key(window, Qt.Key.Key_0 + int(digit))
                    clock.return_value += 1.0
                    window.tick()
                    self.assertEqual(window.selected, 1)
                    self.assertEqual(window.video.loads, ['/one'])
                    self.assertEqual(self.store.load().last_channel, 1)
                    self.assertEqual(window.numeric_digits, '')

    def test_auto_repeat_does_not_extend_or_duplicate_input(self):
        window = self.make_window()
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_1)
            clock.return_value = 10.4
            self.send_key(window, Qt.Key.Key_2, repeat=True)
            clock.return_value = 11.0
            window.tick()
            self.assertEqual(window.selected, 1)
            self.assertEqual(window.video.loads, ['/one', '/one'])

    def test_setup_navigation_and_close_interrupt_numeric_input(self):
        for interruption in ('setup', 'navigation', 'close'):
            with self.subTest(interruption=interruption):
                window = self.make_window()
                with patch('main.time.monotonic', return_value=10) as clock:
                    self.key(window, Qt.Key.Key_1)
                    self.key(window, Qt.Key.Key_2)
                    if interruption == 'setup':
                        with patch('main.SetupDialog') as dialog:
                            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
                            window.open_setup()
                    elif interruption == 'navigation':
                        self.key(window, Qt.Key.Key_Down)
                    else:
                        window.close()
                    self.assertIsNone(window.hud._number_input)
                    clock.return_value = 10.5
                    window.tick()
                    self.assertEqual(window.video.loads, ['/one'])
                    self.assertEqual(window.selected, 1)
                    if interruption == 'navigation':
                        clock.return_value = 11
                        window.tick()
                        self.assertEqual(window.selected, 12)
                    window.close()

    def test_numeric_input_interrupts_pending_navigation(self):
        window = self.make_window()
        with patch('main.time.monotonic', return_value=10) as clock:
            self.key(window, Qt.Key.Key_Up)
            self.key(window, Qt.Key.Key_1)
            clock.return_value = 11
            window.tick()
            self.assertEqual(window.selected, 1)
            self.assertEqual(window.video.loads, ['/one', '/one'])
            self.assertIsNone(window.navigation_target)

    def test_random_uses_only_playable_alternatives_and_clears_input(self):
        window = self.make_window()
        with patch('main.time.monotonic', return_value=10) as clock, patch('main.random.choice', return_value=12) as choice:
            self.key(window, Qt.Key.Key_1)
            self.key(window, Qt.Key.Key_F2)
            choice.assert_called_once_with([12])
            self.assertEqual(window.selected, 12)
            self.assertEqual(self.store.load().last_channel, 12)
            clock.return_value = 11
            window.tick()
            self.assertEqual(window.video.loads, ['/one', '/twelve'])
            self.send_key(window, Qt.Key.Key_F2, repeat=True)
            choice.assert_called_once()

    def test_random_single_and_no_playable_channels(self):
        window = self.make_window()
        with patch('main.random.choice', return_value=1) as choice:
            window.settings = Settings(False, 1, (Channel(1, 'One', 'file', '/one'),))
            self.key(window, Qt.Key.Key_F2)
            choice.assert_called_once_with([1])
            self.assertEqual(window.selected, 1)
            choice.reset_mock()
            window.settings = Settings(False, 1, (Channel(2, 'Inactive', 'file', '/two', active=False),
                                                   Channel(3, 'Blank', 'file', ' ')))
            self.key(window, Qt.Key.Key_F2)
            choice.assert_not_called()
            self.assertEqual(window.selected, 1)
