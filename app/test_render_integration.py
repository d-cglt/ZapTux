"""Window integration contracts for render sizing and opt-in diagnostics."""

from dataclasses import asdict
from unittest.mock import patch

from PySide6.QtWidgets import QDialog, QLabel

from app import app_test_support
from channels import Channel, Settings


class RenderIntegrationTests(app_test_support.AppTestCase):
    def settings(self, resolution='auto'):
        return Settings(False, 1, (Channel(1, 'One', 'file', '/one'),),
                        youtube_max_height=480, render_resolution=resolution)

    def save_setup(self, window, **options):
        data = asdict(window.settings)
        data['channels'] = list(data['channels'])
        data['separators'] = list(data['separators'])
        data.update(options)
        with patch('main.SetupDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.result_settings.return_value = data
            window.open_setup()

    def replace_video(self, window):
        old = window.video
        window.video_resetting = True
        window.on_shutdown_finished()
        self.assertIsNot(window.video, old)
        return old

    def test_startup_applies_every_saved_resolution(self):
        for resolution in ('auto', 'auto_session', '720p', '1080p', '1440p', '2160p'):
            with self.subTest(resolution=resolution):
                self.store.save(self.settings(resolution))
                window = self.window()
                self.assertIn(resolution, window.video.render_resolution_calls)
                self.assertEqual(window.video.render_resolution, resolution)
                self.assertEqual(window.settings.youtube_max_height, 480)

    def test_setup_save_applies_resolution_and_reset_to_auto(self):
        self.store.save(self.settings('720p'))
        window = self.window()
        for resolution in ('1440p', 'auto_session', 'auto'):
            with self.subTest(resolution=resolution):
                self.save_setup(window, render_resolution=resolution)
                self.assertEqual(self.store.load().render_resolution, resolution)
                self.assertEqual(window.video.render_resolution, resolution)
                self.assertTrue(window.video.render_resolution_calls)
                self.assertEqual(window.video.render_resolution_calls[-1], resolution)
                self.assertEqual(window.settings.youtube_max_height, 480)

    def test_video_replacement_reapplies_latest_resolution(self):
        self.store.save(self.settings('720p'))
        window = self.window()
        self.save_setup(window, render_resolution='2160p')
        self.replace_video(window)
        self.assertEqual(window.video.render_resolution, '2160p')
        self.assertIn('2160p', window.video.render_resolution_calls)
        self.save_setup(window, render_resolution='auto')
        self.replace_video(window)
        self.assertEqual(window.video.render_resolution, 'auto')
        self.assertIn('auto', window.video.render_resolution_calls)

    def test_session_cap_survives_video_replacement_and_unchanged_setup(self):
        self.store.save(self.settings('auto_session'))
        window = self.window()
        self.assertIsNone(window.video.get_session_render_cap())
        window.video.restore_session_render_cap(720)

        self.save_setup(window, playback_diagnostics=True)
        self.assertEqual(self.store.load().render_resolution, 'auto_session')
        self.assertEqual(window.video.get_session_render_cap(), 720)
        self.replace_video(window)
        self.assertEqual(window.video.render_resolution, 'auto_session')
        self.assertEqual(window.video.get_session_render_cap(), 720)
        self.replace_video(window)
        self.assertEqual(window.video.get_session_render_cap(), 720)

    def test_resolution_changes_discard_session_cap(self):
        for resolution in ('auto', '1080p'):
            with self.subTest(resolution=resolution):
                self.store.save(self.settings('auto_session'))
                window = self.window()
                window.video.restore_session_render_cap(720)
                self.save_setup(window, render_resolution=resolution)
                self.assertEqual(self.store.load().render_resolution, resolution)
                self.assertEqual(window.video.render_resolution, resolution)
                self.assertIsNone(window.video.get_session_render_cap())
                self.replace_video(window)
                self.assertIsNone(window.video.get_session_render_cap())
                self.save_setup(window, render_resolution='auto_session')
                self.assertEqual(window.video.render_resolution, 'auto_session')
                self.assertIsNone(window.video.get_session_render_cap())
                self.replace_video(window)
                self.assertIsNone(window.video.get_session_render_cap())

    def test_saved_diagnostics_apply_on_startup(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.store.save(Settings(False, 1, (Channel(1, 'One', 'file', '/one'),),
                                         playback_diagnostics=enabled))
                window = self.window()
                window.show_initial()
                self.app.processEvents()
                self.assertEqual(window.video.metrics_enabled, enabled)
                self.assertEqual(window.diagnostics_timer.isActive(), enabled)
                self.assertEqual(window.diagnostics_label.isVisible(), enabled)

    def test_diagnostics_toggle_samples_and_hides_overlay(self):
        self.store.save(self.settings())
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        label = window.diagnostics_label
        self.assertNotIn('Playback diagnostics', [action.text() for action in window.menu.actions()])
        self.assertIsInstance(label, QLabel)
        self.assertTrue(window.video_area.surface.isAncestorOf(label))
        self.assertFalse(label.isVisible())
        self.assertFalse(window.video.metrics_enabled)

        self.save_setup(window, playback_diagnostics=True)
        self.assertTrue(self.store.load().playback_diagnostics)
        self.assertTrue(window.video.metrics_enabled)
        window.video.metrics.update(window_gui_acquired_fps=27.5, source_fps=30.0, target_fps=30.0,
                                    efficiency_percent=91.7, render_size=(1920, 1080))
        self.wait_for(lambda: window.video.metrics_samples > 0 and '27.5' in label.text())
        self.assertTrue(label.isVisible())
        self.assertIn('30.0', label.text())
        self.assertIn('92%', label.text())
        self.assertIn('1920 × 1080', label.text())
        self.assertIn('Auto target: 30.0 fps', label.text())
        self.assertIn('fps', label.text().lower())
        self.assertIn('gui', label.text().lower())
        self.assertIn('source', label.text().lower())
        self.assertNotIn('drop', label.text().lower())
        window.video.metrics.update(window_gui_acquired_fps=20.0, source_fps=None, target_fps=None,
                                    efficiency_percent=None, render_size=None)
        self.wait_for(lambda: '20.0' in label.text())
        self.assertIn('—', label.text())
        self.assertNotIn('%', label.text())
        self.assertIn('Rendering: —', label.text())
        self.assertIn('Auto target: —', label.text())

        self.save_setup(window, playback_diagnostics=False)
        self.assertFalse(self.store.load().playback_diagnostics)
        self.assertFalse(window.video.metrics_enabled)
        self.assertFalse(label.isVisible())
        self.save_setup(window, playback_diagnostics=True)
        self.assertTrue(window.video.metrics_enabled)
        window.video.metrics.update(window_gui_acquired_fps=12.5, source_fps=25.0, target_fps=25.0,
                                    efficiency_percent=50.0, render_size=(854, 480))
        self.wait_for(lambda: '12.5' in label.text())
        self.assertIn('50%', label.text())
        self.assertIn('25.0', label.text())
        self.assertIn('854 × 480', label.text())
        self.assertIn('Auto target: 25.0 fps', label.text())

    def test_diagnostics_state_survives_video_replacement(self):
        self.store.save(self.settings())
        window = self.window()
        window.show_initial()
        self.app.processEvents()
        self.save_setup(window, playback_diagnostics=True)
        old = window.video
        old.metrics.update(window_gui_acquired_fps=27.5, source_fps=30.0, efficiency_percent=91.7)
        self.wait_for(lambda: '27.5' in window.diagnostics_label.text())
        self.replace_video(window)
        self.assertTrue(window.settings.playback_diagnostics)
        self.assertTrue(window.video.metrics_enabled)
        window.video.metrics.update(window_gui_acquired_fps=11.5, source_fps=23.0, efficiency_percent=50.0)
        self.wait_for(lambda: '11.5' in window.diagnostics_label.text())
        self.assertIn('50%', window.diagnostics_label.text())
        self.assertIn('23.0', window.diagnostics_label.text())
        self.save_setup(window, playback_diagnostics=False)
        self.assertFalse(window.video.metrics_enabled)
        self.replace_video(window)
        self.assertFalse(window.settings.playback_diagnostics)
        self.assertFalse(window.video.metrics_enabled)
        self.assertFalse(window.diagnostics_label.isVisible())
