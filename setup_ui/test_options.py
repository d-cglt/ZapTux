"""Tests for setup options and their working-copy behavior."""

import unittest
from copy import deepcopy
from typing import cast

from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QTabWidget,
)

from channels.models import Settings
from setup_ui.dialog import SetupDialog

APP = QApplication.instance() or QApplication([])


class OptionsTests(unittest.TestCase):
    def test_missing_settings_default_and_save(self):
        settings = {"fullscreen": True, "other": {"value": 3}}
        dialog = SetupDialog(settings)
        tabs = dialog.findChild(QTabWidget)
        assert tabs is not None
        self.assertIn("Options", [tabs.tabText(i) for i in range(tabs.count())])
        self.assertEqual(dialog.auto_remove_after.value(), 3)
        self.assertEqual(dialog.offline_check_interval_days.value(), 3)
        self.assertEqual(dialog.youtube_max_height.currentData(), 0)
        self.assertIsNone(dialog.render_mode.currentData())
        self.assertFalse(dialog.playback_diagnostics.isChecked())
        self.assertFalse(dialog.startup_channel_number.isEnabled())
        self.assertTrue(dialog.borderless_windowed.isChecked())
        self.assertTrue(dialog.import_shuffle.isChecked())
        self.assertEqual(dialog.borderless_windowed.text(), 'Borderless when windowed')
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual({key: result[key] for key in (
            "startup_window", "startup_channel", "startup_channel_number",
            "always_on_top", "import_shuffle", "aspect_ratio", "borderless_windowed", "auto_remove_after", "banner_mode")}, {
                "startup_window": "last", "startup_channel": "last",
                "startup_channel_number": 1, "always_on_top": False,
                "import_shuffle": True, "aspect_ratio": "16:9", "borderless_windowed": True,
                                "auto_remove_after": 3, "banner_mode": "auto"})
        self.assertEqual(settings, {"fullscreen": True, "other": {"value": 3}})
        self.assertFalse(result["auto_renumber"])
        self.assertEqual(result["offline_check_interval_days"], 3)
        self.assertEqual(result["youtube_max_height"], 0)
        self.assertIsNone(result["render_mode"])
        self.assertNotIn("render_resolution", result)
        self.assertIs(result["playback_diagnostics"], False)
        self.assertTrue(result["fullscreen"])
        result["other"]["value"] = 4
        saved_again = dialog.result_settings()
        assert saved_again is not None
        self.assertEqual(saved_again["other"]["value"], 3)

    def test_standalone_defaults_and_explicit_values_are_preserved(self):
        defaults = {"borderless_windowed": True, "import_shuffle": True,
                    "auto_remove_after": 3, "offline_check_interval_days": 3}
        legacy_values = {"borderless_windowed": False, "import_shuffle": False,
                         "auto_remove_after": 0, "offline_check_interval_days": 0}
        for settings, expected in (({}, defaults), (legacy_values, legacy_values), (defaults, defaults)):
            with self.subTest(settings=settings):
                original = deepcopy(settings)
                dialog = SetupDialog(settings)
                self.assertEqual(dialog.borderless_windowed.isChecked(), expected["borderless_windowed"])
                self.assertEqual(dialog.import_shuffle.isChecked(), expected["import_shuffle"])
                self.assertEqual(dialog.auto_remove_after.value(), expected["auto_remove_after"])
                self.assertEqual(dialog.offline_check_interval_days.value(), expected["offline_check_interval_days"])
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual({key: result[key] for key in expected}, expected)
                self.assertEqual(settings, original)

    def test_existing_values_and_save_controls(self):
        settings = {"startup_window": "fullscreen", "startup_channel": "channel",
                    "startup_channel_number": 42, "always_on_top": True,
                    "import_shuffle": True, "aspect_ratio": "4:3", "borderless_windowed": True,
                                        "auto_remove_after": 12}
        original = deepcopy(settings)
        dialog = SetupDialog(settings)
        self.assertEqual(dialog.startup_window.currentData(), "fullscreen")
        self.assertEqual(dialog.startup_channel.currentData(), "channel")
        self.assertEqual(dialog.startup_channel_number.value(), 42)
        self.assertTrue(dialog.startup_channel_number.isEnabled())
        self.assertTrue(dialog.always_on_top.isChecked())
        self.assertTrue(dialog.import_shuffle.isChecked())
        self.assertEqual(dialog.auto_remove_after.value(), 12)
        self.assertTrue(dialog.borderless_windowed.isChecked())
        self.assertEqual(dialog.aspect_ratio.currentData(), "4:3")
        dialog.startup_channel.setCurrentIndex(dialog.startup_channel.findData("last"))
        self.assertFalse(dialog.startup_channel_number.isEnabled())
        dialog.startup_channel.setCurrentIndex(dialog.startup_channel.findData("channel"))
        self.assertTrue(dialog.startup_channel_number.isEnabled())
        self.assertEqual(dialog.startup_channel_number.value(), 42)
        dialog.startup_window.setCurrentIndex(dialog.startup_window.findData("windowed"))
        dialog.startup_channel_number.setValue(7)
        dialog.always_on_top.setChecked(False)
        dialog.import_shuffle.setChecked(False)
        dialog.auto_remove_after.setValue(3)
        dialog.borderless_windowed.setChecked(False)
        dialog.aspect_ratio.setCurrentIndex(dialog.aspect_ratio.findData("16:9"))
        buttons = dialog.findChild(QDialogButtonBox)
        assert buttons is not None
        buttons.button(QDialogButtonBox.StandardButton.Save).click()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual([result[key] for key in settings], ["windowed", "channel", 7, False, False, "16:9", False, 3])
        self.assertEqual(settings, original)

    def test_legacy_auto_renumber_values_do_not_compact_and_save_disabled(self):
        for value in (False, True, 0, 1, "true", None):
            with self.subTest(value=value):
                settings = {"auto_renumber": value, "channels": [
                    {"number": 5, "name": "Existing", "type": "url", "source": "https://example.org"}
                ]}
                original = deepcopy(settings)
                dialog = SetupDialog(settings)
                item = dialog.table.item(1, 1)
                assert item is not None
                item.setText("New")
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertIs(result["auto_renumber"], False)
                self.assertEqual([(c["number"], c["name"]) for c in result["channels"]],
                                 [(2, "New"), (5, "Existing")])
                self.assertEqual(settings, original)

    def test_offline_check_interval_load_save_and_invalid_values(self):
        for value in (0, 1, 2147483647):
            with self.subTest(value=value):
                settings = {'offline_check_interval_days': value}
                dialog = SetupDialog(settings)
                self.assertEqual(dialog.offline_check_interval_days.value(), value)
                dialog.offline_check_interval_days.setValue(7)
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result['offline_check_interval_days'], 7)
                self.assertEqual(settings['offline_check_interval_days'], value)
        for value in (True, -1, 2147483648, 1.0, '1', None):
            with self.subTest(invalid=value):
                self.assertEqual(SetupDialog({'offline_check_interval_days': value}).offline_check_interval_days.value(), 0)

    def test_youtube_quality_load_save_and_invalid_values(self):
        choices = [("Auto", 0), ("144p", 144), ("240p", 240), ("360p", 360),
                           ("480p", 480), ("720p", 720), ("1080p", 1080),
                           ("1440p", 1440), ("2160p", 2160)]
        for label, value in choices:
            with self.subTest(value=value):
                settings = {"youtube_max_height": value}
                dialog = SetupDialog(settings)
                self.assertEqual(dialog.youtube_max_height.currentText(), label)
                self.assertEqual(dialog.youtube_max_height.currentData(), value)
                dialog.youtube_max_height.setCurrentIndex(dialog.youtube_max_height.findData(value))
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result["youtube_max_height"], value)
                self.assertEqual(settings["youtube_max_height"], value)
        for value in (True, False, -1, 360.0, "720", None, 2161):
            with self.subTest(invalid=value):
                self.assertEqual(SetupDialog({"youtube_max_height": value}).youtube_max_height.currentData(), 0)
        dialog = SetupDialog({})
        self.assertEqual([(dialog.youtube_max_height.itemText(i), dialog.youtube_max_height.itemData(i))
                          for i in range(dialog.youtube_max_height.count())], choices)
        dialog.youtube_max_height.setCurrentIndex(dialog.youtube_max_height.findData(720))
        dialog.reject()
        self.assertIsNone(dialog.result_settings())

    def test_render_mode_choices_migration_and_cancel(self):
        choices = [("Hardware", "hardware"), ("Software", "software"), ("Software (low)", "software_low")]
        self.assertEqual(Settings().render_mode, "hardware")
        dialog = SetupDialog({"render_mode": Settings().render_mode})
        self.assertEqual(dialog.render_mode.currentData(), "hardware")
        self.assertEqual([(dialog.render_mode.itemText(i), dialog.render_mode.itemData(i))
                          for i in range(dialog.render_mode.count())], choices)
        self.assertIn("next video load", dialog.render_mode.toolTip())
        for label, value in choices:
            with self.subTest(value=value):
                settings = {"render_mode": value, "render_resolution": "auto_session"}
                dialog = SetupDialog(settings)
                self.assertEqual(dialog.render_mode.currentText(), label)
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result["render_mode"], value)
                self.assertEqual(result["render_resolution"], "auto_session")
                self.assertEqual(settings, {"render_mode": value, "render_resolution": "auto_session"})
        for resolution in ("auto", "auto_session", "720p", "1080p", "1440p", "2160p", "future"):
            for explicit_none in (False, True):
                with self.subTest(legacy_resolution=resolution, explicit_none=explicit_none):
                    settings: dict[str, str | None] = {"render_resolution": resolution}
                    if explicit_none:
                        settings["render_mode"] = None
                    dialog = SetupDialog(settings)
                    self.assertIsNone(dialog.render_mode.currentData())
                    self.assertEqual(dialog.render_mode.currentText(), "Legacy (keep previous resolution)")
                    dialog.accept()
                    result = dialog.result_settings()
                    assert result is not None
                    self.assertIsNone(result["render_mode"])
                    self.assertEqual(result["render_resolution"], resolution)
                    dialog = SetupDialog(settings)
                    dialog.render_mode.setCurrentIndex(dialog.render_mode.findData("hardware"))
                    dialog.accept()
                    result = dialog.result_settings()
                    assert result is not None
                    self.assertEqual(result["render_mode"], "hardware")
                    self.assertEqual(result["render_resolution"], resolution)
        for value in ("future", "", 720, True, [], {}):

            with self.subTest(unknown=value):
                dialog = SetupDialog({"render_mode": value})
                self.assertIsNone(dialog.render_mode.currentData())
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result["render_mode"], value)
                dialog = SetupDialog({"render_mode": value})
                dialog.render_mode.setCurrentIndex(dialog.render_mode.findData("hardware"))
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result["render_mode"], "hardware")
        settings = {"render_mode": "auto", "render_resolution": "auto_session"}
        dialog = SetupDialog(settings)
        self.assertEqual(dialog.render_mode.currentData(), "hardware")
        self.assertEqual(dialog.render_mode.findData("auto"), -1)
        self.assertIn("does not automatically fall back", dialog.render_mode.toolTip())
        self.assertTrue(any("Previously saved Auto" in label.text() for label in dialog.findChildren(QLabel)))
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["render_mode"], "hardware")
        self.assertEqual(result["render_resolution"], "auto_session")
        self.assertEqual(settings["render_mode"], "auto")
        dialog = SetupDialog(settings)
        dialog.reject()
        self.assertIsNone(dialog.result_settings())
        dialog = SetupDialog(settings)
        dialog.render_mode.setCurrentIndex(dialog.render_mode.findData("software"))
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["render_mode"], "software")
        dialog = SetupDialog({"render_mode": "future"})
        dialog.render_mode.activated.emit(dialog.render_mode.currentIndex())
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertIsNone(result["render_mode"])
        dialog = SetupDialog({})
        dialog.render_mode.setCurrentIndex(dialog.render_mode.findData("software_low"))
        dialog.reject()
        self.assertIsNone(dialog.result_settings())

    def test_playback_diagnostics_load_save_and_cancel(self):
        for value in (False, True):
            with self.subTest(value=value):
                settings = {"playback_diagnostics": value}
                dialog = SetupDialog(settings)
                self.assertEqual(dialog.playback_diagnostics.isChecked(), value)
                dialog.playback_diagnostics.setChecked(not value)
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result["playback_diagnostics"], not value)
                self.assertEqual(settings["playback_diagnostics"], value)
        for value in (0, 1, "true", None):
            self.assertFalse(SetupDialog({"playback_diagnostics": value}).playback_diagnostics.isChecked())
        dialog = SetupDialog({})
        dialog.playback_diagnostics.setChecked(True)
        dialog.reject()
        self.assertIsNone(dialog.result_settings())

    def test_borderless_toggle_preserves_aspect(self):
        for aspect in ("16:9", "4:3"):
            with self.subTest(aspect=aspect):
                dialog = SetupDialog({"aspect_ratio": aspect})
                dialog.borderless_windowed.setChecked(True)
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertTrue(result["borderless_windowed"])
                self.assertEqual(result["aspect_ratio"], aspect)

    def test_options_layout_and_choices(self):
        dialog = SetupDialog({})
        tabs = dialog.findChild(QTabWidget)
        assert tabs is not None
        page = tabs.widget(1)
        assert page is not None
        options = page.layout()
        self.assertIsInstance(options, QFormLayout)
        assert isinstance(options, QFormLayout)
        label = options.labelForField(dialog.startup_channel_number)
        assert isinstance(label, QLabel)
        self.assertEqual(label.text(), "Channel number at start")
        channels_page = tabs.widget(0)
        assert channels_page is not None
        renumber_buttons = [button for button in channels_page.findChildren(QPushButton)
                            if button.text() == "Renumber"]
        self.assertEqual(len(renumber_buttons), 1)
        self.assertFalse(page.isAncestorOf(renumber_buttons[0]))
        self.assertEqual(tabs.tabText(tabs.indexOf(dialog.diagnostics_tab)), "Diagnostics")
        self.assertIs(dialog.diagnostics_tab.layout(), dialog.diagnostics_layout)
        self.assertGreaterEqual(dialog.diagnostics_layout.indexOf(dialog.playback_diagnostics), 0)
        self.assertFalse(page.isAncestorOf(dialog.playback_diagnostics))
        for checkbox in (dialog.borderless_windowed, dialog.always_on_top, dialog.import_shuffle):
            _row, role = cast(tuple[int, QFormLayout.ItemRole], options.getWidgetPosition(checkbox))
            self.assertEqual(role, QFormLayout.ItemRole.FieldRole)
        for spinbox in (dialog.auto_remove_after, dialog.offline_check_interval_days):

            for i in range(options.rowCount()):
                field = options.itemAt(i, QFormLayout.ItemRole.FieldRole)
                layout = field.layout() if field else None
                if layout and layout.indexOf(spinbox) >= 0:
                    item = layout.itemAt(layout.indexOf(spinbox) + 1)
                    assert item is not None
                    label = item.widget()
                    assert isinstance(label, QLabel)
                    self.assertEqual(label.text(), "(0 disables)")
                    break
            else:
                self.fail("Offline spinbox row not found")
        self.assertEqual([dialog.aspect_ratio.itemData(i) for i in range(dialog.aspect_ratio.count())], ["16:9", "4:3"])
        self.assertEqual([(dialog.banner_mode.itemText(i), dialog.banner_mode.itemData(i)) for i in range(dialog.banner_mode.count())],
                         [("Auto-hide", "auto"), ("Always shown", "always")])
        label = options.labelForField(dialog.render_mode)
        assert isinstance(label, QLabel)
        self.assertEqual(label.text(), "Rendering")
        label = options.labelForField(dialog.banner_mode)
        assert isinstance(label, QLabel)
        self.assertEqual(label.text(), "Channel banner (Spacebar)")
        self.assertEqual(dialog.always_on_top.text(), "Always on top")
        self.assertEqual(dialog.import_shuffle.text(), "Shuffle newly imported folders and playlists")
        for checkbox in (dialog.always_on_top, dialog.import_shuffle):
            self.assertIsNone(options.labelForField(checkbox))

    def test_legacy_aspect_and_banner_values(self):
        for aspect in ("auto", "invalid", None):
            with self.subTest(aspect=aspect):
                dialog = SetupDialog({"aspect_ratio": aspect, "banner_mode": "always"})
                self.assertEqual(dialog.aspect_ratio.currentData(), "16:9")
                self.assertEqual(dialog.banner_mode.currentData(), "always")
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertEqual(result["aspect_ratio"], "16:9")
                self.assertEqual(result["banner_mode"], "always")
        dialog = SetupDialog({"banner_mode": "invalid"})
        self.assertEqual(dialog.banner_mode.currentData(), "auto")
        dialog.banner_mode.setCurrentIndex(dialog.banner_mode.findData("always"))
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["banner_mode"], "always")

    def test_cancel_and_close_discard_edits(self):
        for close in (False, True):
            with self.subTest(close=close):
                settings = {"startup_window": "last", "startup_channel_number": 5}
                original = deepcopy(settings)
                dialog = SetupDialog(settings)
                dialog.startup_window.setCurrentIndex(dialog.startup_window.findData("fullscreen"))
                dialog.startup_channel_number.setValue(8)
                dialog.borderless_windowed.setChecked(True)
                item = dialog.table.item(1, 1)
                assert item is not None
                item.setText("Unsaved channel")
                dialog.auto_remove_after.setValue(9)
                dialog.offline_check_interval_days.setValue(7)
                if close:
                    dialog.close()
                else:
                    buttons = dialog.findChild(QDialogButtonBox)
                    assert buttons is not None
                    buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
                self.assertIsNone(dialog.result_settings())
                self.assertEqual(settings, original)


if __name__ == "__main__":
    unittest.main()
