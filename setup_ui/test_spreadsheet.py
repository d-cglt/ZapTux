"""Focused tests for the setup dialog's spreadsheet-style channel editor."""

import unittest
from typing import cast
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QDragLeaveEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QTableWidgetItem

from setup_ui.dialog import MAX_CHANNEL_ROW, SetupDialog

APP = QApplication.instance() or QApplication([])


def channel(number, name):
    return {"number": number, "name": name, "type": "url",
            "source": "https://example.org/" + name}


class SpreadsheetTests(unittest.TestCase):
    def dialog(self, channels=()):
        dialog = SetupDialog({"channels": list(channels)})
        self.addCleanup(dialog.close)
        return dialog

    def select(self, dialog, *rows):
        dialog.table.clearSelection()
        dialog._select_rows(rows)

    def contents(self, dialog):
        return [(c["number"], c["name"]) for c in dialog._channels]

    def test_empty_sheet_has_100_numbered_editable_rows(self):
        dialog = self.dialog()
        self.assertEqual(dialog.table.rowCount(), 100)
        self.assertEqual([cast(QTableWidgetItem, dialog.table.item(i, 0)).text() for i in range(100)],
                         [str(i) for i in range(1, 101)])
        self.assertFalse(cast(QTableWidgetItem, dialog.table.item(0, 0)).flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertTrue(cast(QTableWidgetItem, dialog.table.item(0, 1)).flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertTrue(cast(QTableWidgetItem, dialog.table.item(0, 2)).flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertEqual(dialog._channels, [])

    def test_gaps_and_editing_empty_rows_by_name_or_source(self):
        dialog = self.dialog([channel(2, "B"), channel(5, "E")])
        self.assertEqual(dialog.table.rowCount(), 105)
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(0, 1)).text(), "")
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(1, 1)).text(), "B")
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(3, 1)).text(), "")
        cast(QTableWidgetItem, dialog.table.item(0, 1)).setText("  Name only  ")
        cast(QTableWidgetItem, dialog.table.item(3, 2)).setText(" https://example.org/source ")
        self.assertEqual(self.contents(dialog), [(1, "Name only"), (2, "B"), (4, ""), (5, "E")])
        self.assertEqual(cast(dict, dialog._rows[0])["source"], "")
        self.assertEqual(cast(dict, dialog._rows[3])["source"], "https://example.org/source")
        cast(QTableWidgetItem, dialog.table.item(0, 2)).setText("https://example.org/completed")
        cast(QTableWidgetItem, dialog.table.item(3, 1)).setText("Source first")
        self.assertEqual(cast(dict, dialog._rows[0])["source"], "https://example.org/completed")
        self.assertEqual(cast(dict, dialog._rows[3])["name"], "Source first")

    def test_unfinished_entries_save_and_reload(self):
        dialog = self.dialog()
        cast(QTableWidgetItem, dialog.table.item(1, 1)).setText("Name only")
        cast(QTableWidgetItem, dialog.table.item(4, 2)).setText("https://example.org/source")
        dialog.accept()
        saved = cast(dict, dialog.result_settings())
        self.assertIsNotNone(saved)
        self.assertEqual([(c["number"], c["name"], c["source"]) for c in saved["channels"]],
                         [(2, "Name only", ""), (5, "", "https://example.org/source")])
        reopened = SetupDialog(saved)
        self.addCleanup(reopened.close)
        self.assertEqual(cast(QTableWidgetItem, reopened.table.item(1, 1)).text(), "Name only")
        self.assertEqual(cast(QTableWidgetItem, reopened.table.item(4, 2)).text(), "https://example.org/source")
        self.assertEqual(cast(QTableWidgetItem, reopened.table.item(2, 1)).text(), "")

    def test_insert_empty_row_shifts_later_channels_and_selects_gap(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
        self.select(dialog, 1, 3)
        button = next(button for button in dialog.findChildren(QPushButton) if button.text() == "Insert")
        button.click()
        self.assertEqual(self.contents(dialog), [(1, "A"), (4, "C"), (6, "E")])
        self.assertEqual(dialog._selected_rows(), [1])
        self.assertEqual(dialog.table.currentRow(), 1)
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(1, 1)).text(), "")
        dialog.accept()
        saved = cast(dict, dialog.result_settings())
        self.assertEqual(saved["_channel_number_map"], {1: 1, 3: 4, 5: 6})

    def test_insert_with_no_selection_or_at_limit_does_not_change_channels(self):
        dialog = self.dialog([channel(1, "A")])
        dialog.table.clearSelection()
        dialog.insert_empty_row()
        self.assertEqual(self.contents(dialog), [(1, "A")])
        dialog._rows.extend([None] * (MAX_CHANNEL_ROW - len(dialog._rows) - 1))
        dialog._rows.append(channel(MAX_CHANNEL_ROW, "Last"))
        self.select(dialog, 0)
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.insert_empty_row()
        warning.assert_called_once()
        self.assertEqual(cast(dict, dialog._rows[0])["name"], "A")
        self.assertEqual(cast(dict, dialog._rows[-1])["name"], "Last")
        self.assertEqual(len(dialog._rows), MAX_CHANNEL_ROW)

    def test_renumber_selected_range_compacts_only_inside_range(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E"), channel(7, "G")])
        self.select(dialog, 1, 4)
        with patch("setup_ui.dialog.QMessageBox.question") as question:
            dialog.renumber_channels()
        question.assert_not_called()
        self.assertEqual(self.contents(dialog), [(1, "A"), (2, "C"), (3, "E"), (7, "G")])
        self.assertEqual(dialog._selected_rows(), [1, 2])

    def test_whole_renumber_requires_confirmation(self):
        dialog = self.dialog([channel(2, "B"), channel(5, "E")])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as question:
            dialog.renumber_channels()
        question.assert_called_once()
        self.assertEqual(self.contents(dialog), [(2, "B"), (5, "E")])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.renumber_channels()
        self.assertEqual(self.contents(dialog), [(1, "B"), (2, "E")])
        self.assertEqual(dialog._selected_rows(), [0, 1])

    def test_delete_clears_rows_without_shifting_and_confirms(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
        self.select(dialog, 0, 2)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as question:
            dialog.delete_channel()
        self.assertIn("2 selected", question.call_args.args[2])
        self.assertEqual(self.contents(dialog), [(1, "A"), (3, "C"), (5, "E")])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        self.assertEqual(self.contents(dialog), [(5, "E")])
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(0, 1)).text(), "")
        self.assertEqual(cast(QTableWidgetItem, dialog.table.item(2, 1)).text(), "")
        self.assertEqual(dialog._selected_rows(), [0, 2])

    def test_delete_empty_rows_shifts_later_channels_and_preserves_identity(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(6, "F")])
        self.select(dialog, 1, 3)
        with patch("setup_ui.dialog.QMessageBox.question") as question:
            dialog.delete_channel()
        question.assert_not_called()
        self.assertEqual(self.contents(dialog), [(1, "A"), (2, "C"), (4, "F")])
        self.assertEqual(dialog._selected_rows(), [1, 2])
        dialog.accept()
        saved = cast(dict, dialog.result_settings())
        self.assertEqual(saved["_channel_number_map"], {1: 1, 3: 2, 6: 4})

    def test_delete_mixed_selection_confirms_before_removing_empty_rows(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
        self.select(dialog, 0, 1, 2)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            dialog.delete_channel()
        self.assertEqual(self.contents(dialog), [(1, "A"), (3, "C"), (5, "E")])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        self.assertEqual(self.contents(dialog), [(4, "E")])
        self.assertEqual(dialog._selected_rows(), [0, 1])
        dialog.accept()
        saved = cast(dict, dialog.result_settings())
        self.assertEqual(saved["_channel_number_map"], {1: None, 3: None, 5: 4})

    def test_delete_trailing_empty_row_does_not_change_channels(self):
        dialog = self.dialog([channel(2, "B")])
        self.select(dialog, 10)
        with patch("setup_ui.dialog.QMessageBox.question") as question:
            dialog.delete_channel()
        question.assert_not_called()
        self.assertEqual(self.contents(dialog), [(2, "B")])
        self.assertEqual(dialog._selected_rows(), [10])

    def test_drag_hover_targets_and_drop_without_menu(self):
        dialog = self.dialog([channel(1, "A"), channel(2, "B"), channel(3, "C")])
        dialog.show()
        APP.processEvents()
        table = dialog.table
        table._drag_rows = [0]
        rect = table.visualRect(table.model().index(1, 0))
        for y, action in ((rect.top() + 1, "above"), (rect.center().y(), "swap"),
                          (rect.bottom() - 1, "below")):
            event = Mock()
            event.source.return_value = table
            event.position.return_value = QPointF(QPoint(rect.center().x(), y))
            table.dragMoveEvent(event)
            self.assertEqual(table._drop_preview, (1, action))
            event.accept.assert_called_once()
        table.viewport().repaint()
        table.dropEvent(event)
        event.accept.assert_called()
        self.assertIsNone(table._drop_preview)
        self.assertEqual(self.contents(dialog), [(1, "B"), (2, "A"), (3, "C")])
        table._drag_rows = [0, 1]
        event.position.return_value = QPointF(rect.center())
        table.dragMoveEvent(event)
        self.assertIn(table._drop_preview, ((1, "above"), (1, "below"), None))
        self.assertIsNone(table._drop_preview)  # Cannot drop onto a selected row.
        table._set_drop_preview((2, "above"))
        table.dragLeaveEvent(QDragLeaveEvent())
        self.assertIsNone(table._drop_preview)

    def test_insert_above_and_below_moves_rows_and_selects_them(self):
        for action, expected, selection in (
            ("above", [(1, "C"), (2, "A"), (5, "E")], [0]),
            ("below", [(1, "A"), (4, "E"), (5, "C")], [4]),
        ):
            with self.subTest(action=action):
                dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
                target = 0 if action == "above" else 4
                self.assertTrue(dialog.spreadsheet_drop([2], target, action))
                self.assertEqual(self.contents(dialog), expected)
                self.assertEqual(dialog._selected_rows(), selection)

    def test_drop_multiple_including_gap_and_swap(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
        self.assertTrue(dialog.spreadsheet_drop([1, 2], 4, "below"))
        self.assertEqual(self.contents(dialog), [(1, "A"), (3, "E"), (5, "C")])
        self.assertEqual(dialog._selected_rows(), [3, 4])
        self.assertFalse(dialog.spreadsheet_drop([3, 4], 0, "swap"))
        self.assertEqual(dialog._selected_rows(), [3, 4])
        self.assertTrue(dialog.spreadsheet_drop([4], 0, "swap"))
        self.assertEqual(self.contents(dialog), [(1, "C"), (3, "E"), (5, "A")])
        self.assertEqual(dialog._selected_rows(), [0])
        self.assertTrue(dialog.spreadsheet_drop([0], 1, "swap"))
        self.assertEqual(self.contents(dialog), [(2, "C"), (3, "E"), (5, "A")])
        self.assertEqual(dialog._selected_rows(), [1])

    def test_number_map_tracks_reorder_delete_and_replacement(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
        self.assertTrue(dialog.spreadsheet_drop([2], 0, "swap"))
        self.select(dialog, 4)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        cast(QTableWidgetItem, dialog.table.item(4, 1)).setText("Replacement")
        dialog.accept()
        result = cast(dict, dialog.result_settings())
        self.assertEqual(result["_channel_number_map"], {1: 3, 3: 1, 5: None})
        self.assertEqual([(c["number"], c["name"]) for c in result["channels"]],
                         [(1, "C"), (3, "A"), (5, "Replacement")])

    def test_number_map_clearing_cells_and_recreating_row(self):
        dialog = self.dialog([channel(2, "B"), channel(4, "D")])
        cast(QTableWidgetItem, dialog.table.item(1, 1)).setText("")
        cast(QTableWidgetItem, dialog.table.item(3, 2)).setText("")
        cast(QTableWidgetItem, dialog.table.item(3, 1)).setText("")
        cast(QTableWidgetItem, dialog.table.item(3, 2)).setText("https://example.org/new")
        dialog.accept()
        result = cast(dict, dialog.result_settings())
        self.assertEqual(result["_channel_number_map"], {2: 2, 4: None})
        self.assertEqual([(c["number"], c["source"]) for c in result["channels"]],
                         [(2, "https://example.org/B"), (4, "https://example.org/new")])

    def test_import_gaps_shift_originals_and_preserve_number_map(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C")])
        imported = {"channels": [channel(12, "Imported B"), channel(10, "Imported A")]}
        self.assertTrue(dialog._add_parsed_list(imported, 0))
        self.assertEqual(self.contents(dialog), [(1, "Imported A"), (3, "Imported B"), (4, "A"), (6, "C")])
        self.assertEqual(dialog._selected_rows(), [0, 2])
        dialog.accept()
        self.assertEqual(cast(dict, dialog.result_settings())["_channel_number_map"], {1: 4, 3: 6})

    def test_huge_numbers_block_editing_and_import_without_changes(self):
        dialog = self.dialog([channel(10**12, "Huge")])
        self.assertIn(str(MAX_CHANNEL_ROW), cast(str, dialog._sheet_error))
        self.assertFalse(dialog.table.isEnabled())
        self.assertLessEqual(dialog.table.rowCount(), 100)
        dialog.accept()
        self.assertIsNone(dialog.result_settings())

        dialog = self.dialog([channel(1, "A")])
        before = self.contents(dialog)
        self.assertFalse(dialog._add_parsed_list(
            {"channels": [channel(1, "First"), channel(10**12, "Huge")]}, 0))
        self.assertEqual(self.contents(dialog), before)
        dialog.accept()
        self.assertEqual(cast(dict, dialog.result_settings())["_channel_number_map"], {1: 1})

    def test_legacy_zero_migration_maps_original_numbers(self):
        dialog = self.dialog([channel(0, "Zero"), channel(1, "One"), channel(3, "Three")])
        self.assertEqual(self.contents(dialog), [(1, "One"), (2, "Zero"), (3, "Three")])
        dialog.accept()
        result = cast(dict, dialog.result_settings())
        self.assertEqual(result["_channel_number_map"], {0: 2, 1: 1, 3: 3})
        reopened = SetupDialog(result)
        self.addCleanup(reopened.close)
        reopened.accept()
        self.assertEqual(cast(dict, reopened.result_settings())["_channel_number_map"], {1: 1, 2: 2, 3: 3})

    def test_save_reload_preserves_gaps_and_row_changes(self):
        dialog = self.dialog([channel(1, "A"), channel(3, "C"), channel(5, "E")])
        self.assertTrue(dialog.spreadsheet_drop([0], 3, "swap"))
        dialog.accept()
        saved = cast(dict, dialog.result_settings())
        self.assertIsNotNone(saved)
        self.assertEqual([(c["number"], c["name"]) for c in saved["channels"]],
                         [(3, "C"), (4, "A"), (5, "E")])
        reopened = SetupDialog(saved)
        self.addCleanup(reopened.close)
        self.assertEqual(self.contents(reopened), [(3, "C"), (4, "A"), (5, "E")])
        self.assertEqual([cast(QTableWidgetItem, reopened.table.item(i, 1)).text() for i in range(5)], ["", "", "C", "A", "E"])


if __name__ == "__main__":
    unittest.main()
