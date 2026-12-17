"""Qt viewport dispatch tests for external folder drops."""

import os
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication

from setup_ui.dialog import SetupDialog

APP = QApplication.instance() or QApplication([])


def channel(number, name, locked=False):
    return {"number": number, "name": name, "type": "url", "source": "https://example.org", "locked": locked}


class FolderDropTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.first = os.path.join(self.temp.name, "First folder")
        self.second = os.path.join(self.temp.name, "Second")
        os.mkdir(self.first)
        os.mkdir(self.second)
        self.dialog = SetupDialog({"channels": [channel(1, "A"), channel(5, "B")]})
        self.dialog.show()
        APP.processEvents()
        self.addCleanup(self.dialog.close)

    def dispatch(self, urls, point, actions=Qt.DropAction.CopyAction | Qt.DropAction.MoveAction):
        mime = QMimeData()
        mime.setUrls(urls)
        buttons, modifiers = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        enter = QDragEnterEvent(point, actions, mime, buttons, modifiers)
        QApplication.sendEvent(self.dialog.table.viewport(), enter)
        if not enter.isAccepted():
            return enter, None, None
        move = QDragMoveEvent(point, actions, mime, buttons, modifiers)
        QApplication.sendEvent(self.dialog.table.viewport(), move)
        if not move.isAccepted():
            return enter, move, None
        drop = QDropEvent(QPointF(point), actions, mime, buttons, modifiers)
        QApplication.sendEvent(self.dialog.table.viewport(), drop)
        return enter, move, drop

    def point(self, row, bottom=False):
        rect = self.dialog.table.visualRect(self.dialog.table.model().index(row, 0))
        return QPoint(rect.left() + 5, rect.bottom() - 2 if bottom else rect.top() + 2)

    def test_multiple_at_selected_row_copy_and_save_roundtrip(self):
        self.dialog.table.selectRow(1)
        events = self.dispatch([QUrl.fromLocalFile(self.second), QUrl.fromLocalFile(self.first)], self.point(1))
        for event in events:
            assert event is not None
            self.assertTrue(event.isAccepted())
            self.assertEqual(event.dropAction(), Qt.DropAction.CopyAction)
        self.assertEqual([(c["name"], c["number"]) for c in self.dialog._channels],
                         [("A", 1), ("Second", 2), ("First folder", 3), ("B", 5)])
        self.dialog.accept()
        result = self.dialog.result_settings()
        assert result is not None
        self.assertEqual([c["source"] for c in result["channels"][1:3]], [self.second, self.first])
        self.assertTrue(all(c["type"] == "directory" for c in result["channels"][1:3]))
        reopened = SetupDialog(result)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened._channels, result["channels"])
        self.assertTrue(os.path.isdir(self.first))

    def test_nonfolders_remote_mixed_and_move_only_rejected(self):
        file_path = os.path.join(self.temp.name, "file")
        with open(file_path, "w") as f:
            f.write("test")
        before = deepcopy(self.dialog._channels)
        good = QUrl.fromLocalFile(self.first)
        for urls, actions in [([QUrl.fromLocalFile(file_path)], Qt.DropAction.CopyAction),
                              ([good, QUrl.fromLocalFile(file_path)], Qt.DropAction.CopyAction),
                              ([good, QUrl.fromLocalFile(file_path + "missing")], Qt.DropAction.CopyAction),
                              ([good, QUrl("https://example.org/folder")], Qt.DropAction.CopyAction),
                              ([QUrl("file://remote/tmp")], Qt.DropAction.CopyAction),
                              ([good], Qt.DropAction.MoveAction), ([], Qt.DropAction.CopyAction)]:
            with self.subTest(urls=urls, actions=actions):
                enter, _, _ = self.dispatch(urls, self.point(0), actions)
                self.assertFalse(enter.isAccepted())
                self.assertEqual(self.dialog._channels, before)

    def test_locked_conflict_is_atomic(self):
        self.dialog.close()
        self.dialog = SetupDialog({"channels": [channel(1, "A"), channel(2, "Locked", True)]})
        self.dialog.show()
        APP.processEvents()
        before = deepcopy(self.dialog._channels)
        with patch("setup_ui.channel_table.QMessageBox.warning") as warning:
            enter, move, drop = self.dispatch([QUrl.fromLocalFile(self.first)], self.point(1))
        warning.assert_called_once()
        self.assertIn("Try another drop position", warning.call_args.args[2])
        assert move is not None and drop is not None
        self.assertTrue(enter.isAccepted())
        self.assertTrue(move.isAccepted())
        self.assertFalse(drop.isAccepted())
        self.assertEqual(self.dialog._channels, before)

    def test_root_name_and_append(self):
        _, _, drop = self.dispatch([QUrl.fromLocalFile(os.path.abspath(os.sep))], self.point(1, True))
        assert drop is not None
        self.assertTrue(drop.isAccepted())
        self.assertTrue(self.dialog._channels[-1]["name"].strip())
        self.assertEqual(self.dialog._channels[-1]["source"], os.path.abspath(os.sep))


if __name__ == "__main__":
    unittest.main()
