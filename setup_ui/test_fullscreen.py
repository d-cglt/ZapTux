"""Tests for preserving the host-managed fullscreen setting."""

import unittest

from PySide6.QtWidgets import QApplication, QCheckBox

from setup_ui.dialog import SetupDialog

APP = QApplication.instance() or QApplication([])


class FullscreenTests(unittest.TestCase):
    def test_save_preserves_fullscreen_without_a_control(self):
        for value in (True, False):
            with self.subTest(fullscreen=value):
                settings = {"fullscreen": value}
                dialog = SetupDialog(settings)
                self.assertFalse(any(box.text() == "Start fullscreen"
                                     for box in dialog.findChildren(QCheckBox)))
                dialog.accept()
                result = dialog.result_settings()
                assert result is not None
                self.assertIs(result["fullscreen"], value)
                self.assertIs(settings["fullscreen"], value)

    def test_omitted_fullscreen_stays_absent_on_save(self):
        settings = {}
        dialog = SetupDialog(settings)
        self.assertFalse(any(box.text() == "Start fullscreen"
                             for box in dialog.findChildren(QCheckBox)))
        dialog.accept()
        result = dialog.result_settings()
        if result is None:
            self.fail("Save did not produce settings")
        self.assertNotIn("fullscreen", result)
        self.assertNotIn("fullscreen", settings)

    def test_cancel_does_not_return_or_modify_fullscreen(self):
        for value in (True, False):
            with self.subTest(fullscreen=value):
                settings = {"fullscreen": value}
                dialog = SetupDialog(settings)
                dialog.reject()
                self.assertIsNone(dialog.result_settings())
                self.assertIs(settings["fullscreen"], value)
