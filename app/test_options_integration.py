"""Integration coverage for startup and live viewing options."""

from dataclasses import asdict, replace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from app import app_test_support
from channels import Channel, ConfigError, Settings


class OptionsIntegrationTests(app_test_support.AppTestCase):
    def settings(self, **changes):
        return replace(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),
                                           Channel(2, 'Two', 'file', '/two'),
                                           Channel(3, 'Inactive', 'file', '/three', active=False))), **changes)

    def test_menu_volume_controls_player_and_survives_video_replacement(self):
        self.store.save(self.settings())
        window = self.window()
        self.assertEqual(window.volume_slider.value(), 100)
        self.assertEqual(window.video.volume, 100)
        window.volume_slider.setValue(37)
        self.assertEqual(window.volume_label.text(), '37%')
        self.assertEqual(window.video.volume, 37)
        window.show_offline(window.settings.channels[0])
        window.volume_slider.setValue(0)
        self.assertEqual(window.video.volume, 0)
        window.video_resetting = True
        window.volume_slider.setValue(65)
        self.assertEqual(window.video.volume, 0)
        window.on_shutdown_finished()
        self.assertEqual(window.video.volume, 65)
        self.assertEqual(window.volume_label.text(), '65%')

    def test_saved_volume_restored_at_startup(self):
        for volume in (0, 37, 100):
            with self.subTest(volume=volume):
                self.store.save(self.settings(volume=volume))
                window = self.window()
                self.assertEqual(window.settings.volume, volume)
                self.assertEqual(window.volume_slider.value(), volume)
                self.assertEqual(window.volume_label.text(), f'{volume}%')
                self.assertEqual(window.video.volume, volume)

    def test_changed_volume_persists_and_is_restored_after_restart(self):
        for volume in (42, 0):
            with self.subTest(volume=volume):
                self.store.save(self.settings(volume=80))
                window = self.window()
                window.volume_slider.setValue(volume)
                self.assertEqual(window.settings.volume, volume)
                self.assertEqual(self.store.load().volume, volume)
                window.close()
                self.app.processEvents()
                restarted = self.window()
                self.assertEqual(restarted.volume_slider.value(), volume)
                self.assertEqual(restarted.volume_label.text(), f'{volume}%')
                self.assertEqual(restarted.video.volume, volume)

    def test_volume_save_failure_preserves_saved_configuration(self):
        self.store.save(self.settings(volume=80))
        window = self.window()
        original = self.store.path.read_bytes()
        with patch.object(self.store, 'save', side_effect=ConfigError('save failed')) as save, \
                patch('main.QMessageBox.warning') as warning:
            window.volume_slider.setValue(0)
        self.assertEqual(save.call_args.args[0].volume, 0)
        warning.assert_called_once()
        self.assertEqual(self.store.path.read_bytes(), original)
        self.assertEqual(self.store.load().volume, 80)
        self.assertEqual(window.settings.volume, 80)
        self.assertEqual(window.volume_slider.value(), 0)
        self.assertEqual(window.video.volume, 0)
        restarted = self.window()
        self.assertEqual(restarted.volume_slider.value(), 80)
        self.assertEqual(restarted.video.volume, 80)

    def test_banner_preference_applies_and_space_persists(self):
        self.store.save(self.settings(banner_mode='always'))
        window = self.window()
        self.assertTrue(window.hud._pinned)
        self.key(window, Qt.Key.Key_Space)
        self.assertFalse(window.hud._pinned)
        self.assertEqual(self.store.load().banner_mode, 'auto')
        self.key(window, Qt.Key.Key_Space)
        self.assertEqual(self.store.load().banner_mode, 'always')
        self.assertTrue(self.window().hud._pinned)
        data = asdict(window.settings)
        data['channels'] = list(data['channels'])
        data['separators'] = list(data['separators'])
        data['banner_mode'] = 'auto'
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = data
            window.open_setup()
        self.assertFalse(window.hud._pinned)
        self.assertEqual(self.store.load().banner_mode, 'auto')

    def test_startup_channel_and_fallback(self):
        for mode, number, expected in [('last', 2, 1), ('channel', 2, 2),
                                       ('channel', 3, 1), ('channel', 99, 1)]:
            with self.subTest(mode=mode, number=number):
                self.store.save(self.settings(startup_channel=mode, startup_channel_number=number))
                window = self.window()
                self.assertEqual(window.selected, expected)
                self.assertEqual(self.store.load().last_channel, expected)

    def test_startup_window_override_and_guard(self):
        for saved, mode, expected in [(False, 'last', False), (True, 'last', True),
                                      (False, 'fullscreen', True), (True, 'windowed', False)]:
            with self.subTest(saved=saved, mode=mode):
                self.store.save(self.settings(fullscreen=saved, startup_window=mode))
                window = self.window()
                with patch.object(self.store, 'save', wraps=self.store.save) as save:
                    window.show_initial()
                    self.app.processEvents()
                    self.assertEqual(window.isFullScreen(), expected)
                    window.display_tracking = False
                    window.setWindowState(Qt.WindowState.WindowNoState if expected else Qt.WindowState.WindowFullScreen)
                    window.display_tracking = True
                    window.handle_display_change(True)
                    self.assertEqual(window.isFullScreen(), expected)
                    save.assert_not_called()
                self.assertEqual(self.store.load().fullscreen, saved)

    def test_live_options_preserve_mode_and_selection(self):
        for fullscreen in (False, True):
            with self.subTest(fullscreen=fullscreen):
                self.store.save(self.settings(fullscreen=fullscreen))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                data = asdict(window.settings)
                data['channels'] = list(data['channels'])
                data['separators'] = list(data['separators'])
                data.update(always_on_top=True, aspect_ratio='4:3', startup_window='windowed',
                            startup_channel='channel', startup_channel_number=2)
                with patch('main.SetupDialog') as dialog:
                    dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
                    dialog.return_value.result_settings.return_value = data
                    self.key(window, Qt.Key.Key_F12)
                self.app.processEvents()
                self.assertTrue(window.isVisible())
                self.assertEqual(window.isFullScreen(), fullscreen)
                self.assertEqual(self.store.load().fullscreen, fullscreen)
                self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
                self.assertEqual(window.video_area.aspect, '4:3')
                self.assertEqual(window.selected, 1)
                self.assertEqual(window.settings.startup_channel_number, 2)
                data['always_on_top'] = False
                data['aspect_ratio'] = '16:9'
                with patch('main.SetupDialog') as dialog:
                    dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
                    dialog.return_value.result_settings.return_value = data
                    window.open_setup()
                self.assertFalse(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
                self.assertTrue(window.isVisible())
                self.assertEqual(window.isFullScreen(), fullscreen)
                self.assertEqual(window.video_area.aspect, '16:9')

    def test_disabling_borderless_saves_its_geometry(self):
        self.store.save(self.settings(borderless_windowed=True))
        window = self.window()
        window.show_initial()
        window.setGeometry(40, 50, 640, 360)
        self.app.processEvents()
        geometry = window.geometry().getRect()
        data = asdict(window.settings)
        data['channels'] = list(data['channels'])
        data['separators'] = list(data['separators'])
        data['borderless_windowed'] = False
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = data
            window.open_setup()
        self.assertEqual(self.store.load().borderless_geometry, geometry)
        self.assertFalse(window.settings.borderless_windowed)

    def test_initial_aspect_hud_and_hidden_flag_change(self):
        self.store.save(self.settings(aspect_ratio='4:3', always_on_top=True))
        window = self.window()
        self.assertFalse(window.isVisible())
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        window.settings = replace(window.settings, always_on_top=False)
        window.apply_live_options()
        self.assertFalse(window.isVisible())
        window.resize(1000, 600)
        window.show()
        self.app.processEvents()
        self.assertIs(window.hud.parentWidget(), window.video_area.surface)
        self.assertEqual(window.video_area.aspect, '4:3')
        self.assertTrue(window.video_area.surface.rect().contains(window.hud.geometry()))
        window.video_area.set_aspect('16:9')
        self.app.processEvents()
        self.assertTrue(window.video_area.surface.rect().contains(window.hud.geometry()))
