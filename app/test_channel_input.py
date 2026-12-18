"""Integration tests for numeric and random channel selection."""

from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QDialog

from app import app_test_support
from channels import Channel, Settings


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
