"""Behavioral tests for editing populated setup spreadsheet numbers."""

import copy
import unittest
from typing import cast
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QTableWidgetItem

from setup_ui.dialog import MAX_CHANNEL_ROW, SetupDialog

APP = QApplication.instance() or QApplication([])


def channel(number, name):
    return {"number": number, "name": name, "type": "directory",
            "source": "/media/" + name, "active": False, "shuffle": True,
            "shuffle_seed": "seed-" + name, "offline_count": number + 10}


class NumberEditTests(unittest.TestCase):
    def dialog(self, *channels):
        dialog = SetupDialog({"channels": list(channels)})
        self.addCleanup(dialog.close)
        return dialog

    def edit(self, dialog, source, target):
        dialog.table.item(source - 1, 0).setText(str(target))

    def assert_saved(self, dialog, original, positions):
        dialog.accept()
        result = dialog.result_settings()
        self.assertIsNotNone(result)
        self.assertEqual(result["_channel_number_map"], positions)
        expected = []
        for number, record in original.items():
            record = copy.deepcopy(record)
            record["number"] = positions[number]
            expected.append(record)
        self.assertEqual(sorted(result["channels"], key=lambda c: c["number"]),
                         sorted(expected, key=lambda c: c["number"]))

    def choice(self, dialog, name):
        seen = []

        def execute():
            boxes = dialog.findChildren(QMessageBox)
            self.assertTrue(boxes, "Expected an occupied-number prompt")
            box = boxes[-1]
            buttons = box.buttons()
            seen.extend(button.text().replace("&", "").lower() for button in buttons)
            matches = [button for button in buttons if name in button.text().lower()]
            self.assertEqual(len(matches), 1, f"Expected {name!r} among {seen!r}")
            matches[0].click()
            return 0

        return seen, patch.object(QMessageBox, "exec", autospec=True, side_effect=execute)

    def test_only_populated_number_cells_are_editable(self):
        dialog = self.dialog(channel(2, "B"))
        editable = Qt.ItemFlag.ItemIsEditable
        self.assertTrue(cast(QTableWidgetItem, dialog.table.item(1, 0)).flags() & editable)
        self.assertFalse(cast(QTableWidgetItem, dialog.table.item(0, 0)).flags() & editable)

    def test_free_target_moves_selects_and_preserves_metadata_and_identity(self):
        dialog = self.dialog(channel(2, "B"), channel(5, "E"))
        original = {c["number"]: copy.deepcopy(c) for c in dialog._channels}
        with patch.object(QMessageBox, "exec", autospec=True) as prompt:
            self.edit(dialog, 2, 4)
        prompt.assert_not_called()
        self.assertEqual(dialog._selected_rows(), [3])
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(1, 1)).text(), "")
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(3, 1)).text(), "B")
        self.assert_saved(dialog, original, {2: 4, 5: 5})

    def test_occupied_target_offers_insert_swap_and_cancel(self):
        for choice, positions, selected in (
            ("insert", {1: 3, 3: 2, 4: 4, 6: 6}, [2]),
            ("swap", {1: 3, 3: 1, 4: 4, 6: 6}, [2]),
            ("cancel", {1: 1, 3: 3, 4: 4, 6: 6}, None),
        ):
            with self.subTest(choice=choice):
                dialog = self.dialog(*(channel(n, str(n)) for n in (1, 3, 4, 6)))
                original = {c["number"]: copy.deepcopy(c) for c in dialog._channels}
                seen, mock = self.choice(dialog, choice)
                with mock as prompt:
                    self.edit(dialog, 1, 3)
                prompt.assert_called_once()
                for label in ("insert", "swap", "cancel"):
                    self.assertTrue(any(label in text for text in seen), seen)
                if selected is not None:
                    self.assertEqual(dialog._selected_rows(), selected)
                self.assertEqual(cast(QTableWidgetItem, dialog.table.item(positions[1] - 1, 1)).text(), "1")
                self.assert_saved(dialog, original, positions)

    def test_insert_upwards_uses_exact_requested_number(self):
        dialog = self.dialog(*(channel(n, str(n)) for n in (1, 2, 4, 6)))
        original = {c["number"]: copy.deepcopy(c) for c in dialog._channels}
        _, mock = self.choice(dialog, "insert")
        with mock as prompt:
            self.edit(dialog, 6, 2)
        prompt.assert_called_once()
        self.assertEqual(dialog._selected_rows(), [1])
        self.assert_saved(dialog, original, {1: 1, 2: 3, 4: 5, 6: 2})

    def test_invalid_numbers_do_not_mutate_or_leave_invalid_text(self):
        for value in ("0", "-1", str(MAX_CHANNEL_ROW + 1), "abc", "1.5", ""):
            with self.subTest(value=value):
                dialog = self.dialog(channel(2, "B"), channel(5, "E"))
                original = {c["number"]: copy.deepcopy(c) for c in dialog._channels}
                with patch.object(QMessageBox, "warning"), patch.object(QMessageBox, "exec", autospec=True):
                    self.edit(dialog, 2, value)
                self.assertEqual(cast(QTableWidgetItem, dialog.table.item(1, 0)).text(), "2")
                self.assert_saved(dialog, original, {2: 2, 5: 5})

    def test_free_target_near_and_beyond_displayed_rows(self):
        for offset in (-1, 5):
            with self.subTest(offset=offset):
                dialog = self.dialog(channel(1, "A"))
                original = {c["number"]: copy.deepcopy(c) for c in dialog._channels}
                target = dialog.table.rowCount() + offset
                self.assertLessEqual(target, MAX_CHANNEL_ROW)
                with patch.object(QMessageBox, "exec", autospec=True) as prompt:
                    self.edit(dialog, 1, target)
                prompt.assert_not_called()
                self.assertEqual(dialog._selected_rows(), [target - 1])
                self.assertEqual(cast(QTableWidgetItem, dialog.table.item(target - 1, 1)).text(), "A")
                self.assert_saved(dialog, original, {1: target})


if __name__ == "__main__":
    unittest.main()
