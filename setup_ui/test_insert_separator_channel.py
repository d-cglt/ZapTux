"""Adding a channel in the gap between groups of spreadsheet rows."""

import unittest
from typing import cast

from PySide6.QtWidgets import QApplication, QTableWidgetItem

from setup_ui.dialog import SetupDialog

APP = QApplication.instance() or QApplication([])


def channel(number):
    return {"number": number, "name": str(number), "type": "url", "source": "https://example.org"}


class InsertInGapTests(unittest.TestCase):
    def test_edit_gap_preserves_later_channel_numbers_and_roundtrips(self):
        dialog = SetupDialog({"channels": [channel(n) for n in (1, 2, 3, 11, 12)]})
        self.addCleanup(dialog.close)
        dialog.table.selectRow(3)
        cast(QTableWidgetItem, dialog.table.item(3, 1)).setText("New channel")
        cast(QTableWidgetItem, dialog.table.item(3, 2)).setText("https://example.org/new")
        self.assertEqual(dialog._selected_rows(), [3])
        self.assertEqual([row["number"] for row in dialog._channels], [1, 2, 3, 4, 11, 12])
        dialog.accept()
        saved = cast(dict, dialog.result_settings())
        self.assertEqual(saved["_channel_number_map"], {1: 1, 2: 2, 3: 3, 11: 11, 12: 12})
        reopened = SetupDialog(saved)
        self.addCleanup(reopened.close)
        self.assertEqual([(row["number"], row["name"]) for row in reopened._channels],
                         [(1, "1"), (2, "2"), (3, "3"), (4, "New channel"),
                          (11, "11"), (12, "12")])
        self.assertEqual(cast(QTableWidgetItem, reopened.table.item(3, 2)).text(), "https://example.org/new")
