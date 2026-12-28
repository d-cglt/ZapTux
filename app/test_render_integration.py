"""Window integration contracts for render sizing and opt-in diagnostics."""

from dataclasses import asdict
from unittest.mock import patch

from main import AppVideoWidget
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget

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

    def test_render_modes_startup_setup_and_replacement_without_reload(self):
        from dataclasses import replace
        for mode in (None, 'auto', 'hardware', 'software', 'software_low'):
            with self.subTest(mode=mode):
                self.store.save(replace(self.settings(), render_mode=mode))
                window = self.window()
                self.assertEqual(window.video.render_mode, mode)
                window.show_initial()
                self.app.processEvents()
                loads = list(window.video.loads)
                current = window.video.current
                next_mode = 'software_low' if mode != 'software_low' else 'auto'
                self.save_setup(window, render_mode=next_mode)
                self.assertEqual(self.store.load().render_mode, next_mode)
                self.assertEqual(window.video.render_mode, next_mode)
                self.assertEqual(window.video.loads, loads)
                self.assertIs(window.video.current, current)
                self.replace_video(window)
                self.assertEqual(window.video.render_mode, next_mode)

    def test_cancelled_or_failed_mode_save_does_not_change_player(self):
        from channels import ConfigError
        self.store.save(self.settings())
        window = self.window()
        original = window.video.render_mode
        data = asdict(window.settings)
        data['render_mode'] = 'hardware'
        for accepted, failure in ((False, False), (True, True)):
            with self.subTest(accepted=accepted), patch('main.SetupDialog') as dialog, \
                    patch('main.QMessageBox.warning'), \
                    patch.object(self.store, 'save', side_effect=ConfigError('failed') if failure else None,
                                 wraps=None if failure else self.store.save):
                dialog.return_value.exec.return_value = (QDialog.DialogCode.Accepted if accepted
                                                          else QDialog.DialogCode.Rejected)
                dialog.return_value.result_settings.return_value = data
                window.open_setup()
                self.assertEqual(window.video.render_mode, original)
                self.assertEqual(window.settings.render_mode, original)

    def test_overlay_created_when_switching_to_native_and_retained_for_software(self):
        from dataclasses import replace
        self.store.save(replace(self.settings(), render_mode='software'))
        class Overlay(QWidget):
            def attach_hud(self, hud):
                self.hud = hud
            def follow_host(self):
                pass
            def shutdown(self):
                pass
        with patch.object(QApplication, 'platformName', return_value='xcb'), \
                patch('app.native_overlay.NativeOverlay', Overlay):
            window = self.window()
            self.assertIsNone(window.native_overlay)
            self.save_setup(window, render_mode='auto')
            overlay = window.native_overlay
            self.assertIsNotNone(overlay)
            self.assertIs(window.hud.parentWidget(), overlay)
            self.assertIs(window.diagnostics_label.parentWidget(), overlay)
            self.save_setup(window, render_mode='software')
            self.assertIs(window.native_overlay, overlay)
            self.assertIs(window.hud.parentWidget(), overlay)

    def test_legacy_overlay_failure_recovers_native_host_on_later_setup(self):
        import os
        from dataclasses import replace
        from pathlib import Path

        from main import Window
        from PySide6.QtGui import QGuiApplication

        class Overlay(QWidget):
            def attach_hud(self, hud):
                self.hud = hud
            def follow_host(self):
                pass
            def shutdown(self):
                pass

        for mode in ('auto', 'hardware'):
            with self.subTest(mode=mode), patch.dict(os.environ, {'ZAPTUX_NATIVE_VIDEO': '1'}), \
                    patch.object(QApplication, 'platformName', return_value='xcb'), \
                    patch.object(QGuiApplication, 'platformName', return_value='xcb'), \
                    patch('mpv_handoff.video.X11Native') as x11, \
                    patch('app.native_overlay.NativeOverlay', side_effect=RuntimeError('test failure')) as overlay:
                self.store.save(replace(self.settings(), render_mode=None))
                x11.return_value.window_exists.return_value = True
                window = Window(self.store, lambda parent: AppVideoWidget(parent, audio='null'),
                                cache_path=Path(self.temp.name) / mode / 'metadata.json')
                window.video.defer_shutdown = False
                self.windows.append(window)
                window.video.timer.stop()
                self.assertIsNone(window.video._native_parent)
                self.assertIs(window.video._native_x11, x11.return_value)
                overlay.side_effect = Overlay
                self.save_setup(window, render_mode=mode)
                self.assertFalse(window.overlay_unavailable)
                self.assertIsNotNone(window.native_overlay)
                options = window.video._player_render_options(mode)
                self.assertEqual(options['render_backend'], 'native')
                self.assertGreater(options['native_parent'], 0)
                self.assertFalse(window.restart_requested)
                window.close()
                window.video._tick()
                self.app.processEvents()

    def test_failed_overlay_blocks_native_but_not_software(self):
        from dataclasses import replace
        for mode in ('auto', 'hardware'):
            with self.subTest(mode=mode), patch.object(QApplication, 'platformName', return_value='xcb'), \
                    patch('app.native_overlay.NativeOverlay', side_effect=RuntimeError('test failure')):
                self.store.save(replace(self.settings(), render_mode=mode))
                window = self.window()
                self.assertTrue(window.video.overlay_unavailable)
                self.assertEqual(window.video.render_mode, mode)
        widget = AppVideoWidget()
        widget.overlay_unavailable = True  # type: ignore[attr-defined]
        for mode in ('auto', 'hardware'):
            with self.assertRaisesRegex(RuntimeError, 'overlay unavailable'):
                widget._player_render_options(mode)
        self.assertEqual(widget._player_render_options('software'), {'render_backend': 'software'})
        widget.shutdown()

    def test_overlay_failure_auto_retries_software_but_hardware_errors(self):
        from mpv_handoff import video
        from mpv_handoff.test_live_race_widget import FakePlayer
        from mpv_handoff.test_native_fallback import FallbackPlayer
        FakePlayer.instances = []
        with patch.object(video, 'Player', FallbackPlayer):
            widget = AppVideoWidget(audio='null', max_processes=3, frame_size=(640, 360))
            widget.timer.stop()
            widget.overlay_unavailable = True  # type: ignore[attr-defined]
            widget.set_render_mode('auto')
            widget.load_file('auto')
            widget._tick()
            self.assertEqual(widget._waiting_mode, 'software')
            widget._tick()
            self.assertIsNotNone(widget.pending)
            self.assertEqual(widget.pending.render_backend, 'software')  # type: ignore[union-attr, attr-defined]
            widget.set_render_mode('hardware')
            widget.load_file('strict')
            widget._tick()
            self.assertEqual(widget.status[0], 'error')
            self.assertIsNone(widget.waiting)
            widget.shutdown()
            for player in FakePlayer.instances:
                player.reaped = True
            widget._tick()
            widget.deleteLater()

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

    def test_diagnostics_displays_selected_decoder(self):
        self.store.save(self.settings())
        window = self.window()
        self.save_setup(window, playback_diagnostics=True)
        for value, expected in ((None, 'Decoder: —'), ('no', 'Decoder: SW'),
                                ('vaapi-copy', 'Decoder: HW (vaapi-copy)')):
            with self.subTest(value=value):
                window.video.metrics.update(hwdec_current=value)
                window.update_diagnostics()
                self.assertIn(expected, window.diagnostics_label.text())

    def test_diagnostics_displays_buffering_without_stale_fps(self):
        self.store.save(self.settings())
        window = self.window()
        self.save_setup(window, playback_diagnostics=True)
        window.video.metrics.update(buffering=True, window_gui_acquired_fps=None, efficiency_percent=None)
        window.update_diagnostics()
        self.assertIn('Buffering', window.diagnostics_label.text())
        self.assertIn('GUI: — fps', window.diagnostics_label.text())
        window.video.metrics.update(buffering=False, window_gui_acquired_fps=2.0)
        window.update_diagnostics()
        self.assertNotIn('Buffering', window.diagnostics_label.text())
        self.assertIn('GUI: 2.0 fps', window.diagnostics_label.text())
        window.video.metrics.update(buffering=None)
        window.update_diagnostics()
        self.assertIn('Cache state unknown', window.diagnostics_label.text())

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
