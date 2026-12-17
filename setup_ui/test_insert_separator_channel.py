"""Channel insertion immediately before a selected separator."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from setup_ui.dialog import SetupDialog

APP = QApplication.instance() or QApplication([])


def channel(number):
    return {"number": number, "name": str(number), "type": "url", "source": "https://example.org"}


class InsertBeforeSeparatorTests(unittest.TestCase):
    def test_insert_after_previous_channel_without_renumbering_next_group(self):
        dialog = SetupDialog({"channels": [channel(n) for n in (1, 2, 3, 11, 12)], "separators": [3]})
        dialog.table.selectRow(3)
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.insert_channel()
            warning.assert_not_called()
        self.assertEqual([row["number"] for row in dialog._channels], [1, 2, 3, 4, 11, 12])
        self.assertEqual(dialog._separators, [4])
        self.assertEqual(dialog._selected_rows(), [3])
