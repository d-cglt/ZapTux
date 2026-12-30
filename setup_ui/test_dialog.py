"""Headless interaction tests for the standalone setup dialog."""

import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from setup_ui.dialog import ChannelDialog, SetupDialog
from setup_ui.list_format import parse_list, serialize_list

APP = QApplication.instance() or QApplication([])


def channel(number, name="News", kind="url", source="https://example.org"):
    return {"number": number, "name": name, "type": kind, "source": source}


class FakeProgress(QObject):
    canceled = Signal()

    def __init__(self, *args):
        super().__init__()

    def setWindowModality(self, modality):
        pass

    def setAutoClose(self, enabled):
        pass

    def show(self):
        pass

    def close(self):
        pass


class DialogTestCase(unittest.TestCase):
    def setUp(self):
        for name in ("question", "warning"):
            modal = patch(f"setup_ui.dialog.QMessageBox.{name}", side_effect=AssertionError(f"Unexpected {name} dialog"))
            modal.start()
            self.addCleanup(modal.stop)


class FullReloadDialogTests(DialogTestCase):
    def test_standalone_channel_log_is_empty_and_read_only(self):
        dialog = SetupDialog({})
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.channel_load_log_view.isReadOnly())
        self.assertEqual(dialog.channel_load_log_view.toPlainText(), '')
        self.assertFalse(dialog._channel_load_log_timer.isActive())

    def test_legacy_full_reload_option_is_removed_on_save(self):
        for value in (False, True):
            with self.subTest(value=value):
                settings = {'channels': [channel(1)], 'full_reload_channels': value}
                dialog = SetupDialog(settings)
                self.addCleanup(dialog.close)
                self.assertFalse(hasattr(dialog, 'full_reload_channels'))
                self.assertIsNone(dialog.result_settings())
                dialog.accept()
                result = dialog.result_settings()
                self.assertIsNotNone(result)
                assert result is not None
                self.assertNotIn('full_reload_channels', result)
                self.assertIs(settings['full_reload_channels'], value)

    def test_channel_log_updates_while_open(self):
        events = ['first']
        dialog = SetupDialog({}, channel_load_log_snapshot=lambda: events)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.channel_load_log_view.toPlainText(), 'first')
        events.append('second')
        QTest.qWait(300)
        self.assertEqual(dialog.channel_load_log_view.toPlainText(), 'first\nsecond')
        dialog.reject()
        self.assertFalse(dialog._channel_load_log_timer.isActive())


class ListIntegrationTests(DialogTestCase):
    def setUp(self):
        super().setUp()
        progress = patch("setup_ui.dialog.QProgressDialog", FakeProgress)
        progress.start()
        self.addCleanup(progress.stop)

    def wait_for_load(self, dialog):
        for _ in range(100):
            if dialog._list_reply is None:
                return
            QTest.qWait(10)
        self.fail("list load did not finish")

    def load(self, dialog, text, add=False, answer=QMessageBox.StandardButton.Yes):
        with tempfile.NamedTemporaryFile(delete=False) as file:
            file.write(text.encode("utf-8"))
            path = file.name
        try:
            with patch("setup_ui.dialog.QMessageBox.question", return_value=answer), \
                    patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog._load_list(path, add)
                self.wait_for_load(dialog)
                return warning.call_args_list
        finally:
            os.unlink(path)

    def test_export_and_save_cancel(self):
        original = {"channels": [channel(1)], "separators": [1], "extra": 7}
        dialog = SetupDialog(original)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "list.json")
            with patch("setup_ui.dialog.QFileDialog.getSaveFileName", return_value=(path, "")):
                dialog.export_list()
            with open(path, encoding="utf-8") as file:
                exported = parse_list(file.read())
            self.assertEqual(exported["separators"], [])
            self.assertEqual(exported["channels"][0]["name"], "News")
        self.load(dialog, serialize_list([channel(8, "Imported")], []))
        dialog.reject()
        self.assertIsNone(dialog.result_settings())
        self.assertEqual(original["channels"][0]["name"], "News")
        self.assertEqual(original["separators"], [1])

    def test_export_errors_leave_existing_file_untouched(self):
        dialog = SetupDialog({"channels": [channel(1)]})
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "list.json")
            with open(path, "w", encoding="utf-8") as file:
                file.write("original")
            with patch("setup_ui.dialog.serialize_list", side_effect=ValueError("invalid")), \
                    patch("setup_ui.dialog.QMessageBox.warning") as warning, \
                    patch("setup_ui.dialog.QFileDialog.getSaveFileName") as choose:
                dialog.export_list()
                warning.assert_called_once()
                choose.assert_not_called()
            with open(path, encoding="utf-8") as file:
                self.assertEqual(file.read(), "original")
            with patch("setup_ui.dialog.QFileDialog.getSaveFileName", return_value=(directory, "")), \
                    patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog.export_list()
                warning.assert_called_once()

    def test_import_confirmation_and_json_only(self):
        dialog = SetupDialog({"channels": [channel(1)]})
        text = serialize_list([dict(channel(9, "New"), locked=True)], [9, 9])
        self.load(dialog, text, answer=QMessageBox.StandardButton.No)
        self.assertEqual(dialog._channels[0]["name"], "News")
        self.assertTrue(self.load(dialog, "#EXTM3U\nhttps://example.org/a\n"))
        self.assertEqual(dialog._channels[0]["name"], "News")
        self.assertFalse(self.load(dialog, text))
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["separators"], [])
        self.assertFalse(result["channels"][0]["locked"])
        self.assertEqual(result["channels"][0]["number"], 9)

    def test_import_shuffle_preference_for_replace_and_add(self):
        imported = [dict(channel(1, "Directory", "directory", "/music"), shuffle_seed="dir-seed"),
                    dict(channel(2, "Playlist", "playlist", "https://youtube.com/playlist?list=x"),
                         shuffle_seed="playlist-seed"),
                    channel(3, "Other playlist", "playlist", "/local.m3u"),
                    dict(channel(4, "Already shuffled", "directory", "/other"), shuffle=True)]
        text = serialize_list(imported, [])
        for add in (False, True):
            for enabled in (False, True):
                with self.subTest(add=add, enabled=enabled):
                    dialog = SetupDialog({"channels": [channel(10, "Existing", "directory", "/existing")],
                                          "import_shuffle": not enabled})
                    self.addCleanup(dialog.close)
                    dialog.import_shuffle.setChecked(enabled)
                    self.assertFalse(self.load(dialog, text, add=add))
                    by_name = {c["name"]: c for c in dialog._channels}
                    self.assertEqual(by_name["Directory"]["shuffle"], enabled)
                    self.assertEqual(by_name["Playlist"]["shuffle"], enabled)
                    self.assertFalse(by_name["Other playlist"]["shuffle"])
                    self.assertTrue(by_name["Already shuffled"]["shuffle"])
                    self.assertEqual(by_name["Directory"]["shuffle_seed"], "dir-seed")
                    self.assertEqual(by_name["Playlist"]["shuffle_seed"], "playlist-seed")
                    if add:
                        self.assertFalse(by_name["Existing"]["shuffle"])
                    else:
                        self.assertNotIn("Existing", by_name)
                    dialog.accept()
                    result = dialog.result_settings()
                    assert result is not None
                    self.assertEqual(next(c for c in result["channels"] if c["name"] == "Playlist")["shuffle"], enabled)

    def test_add_m3u_applies_import_shuffle(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                dialog = SetupDialog({"import_shuffle": enabled})
                self.addCleanup(dialog.close)
                self.assertFalse(self.load(dialog, "#EXTM3U\nhttps://youtube.com/playlist?list=x\n"
                                                  "https://example.org/video\n", add=True))
                self.assertEqual([c["shuffle"] for c in dialog._channels], [enabled, False])

    def test_add_m3u_at_selection_and_append(self):
        dialog = SetupDialog({"channels": [channel(1, "A"), channel(4, "B")]})
        dialog.table.selectRow(0)
        self.assertFalse(self.load(dialog, "#EXTM3U\n#EXTINF:-1,New\nhttps://example.org/a\n", add=True))
        self.assertEqual([(c["number"], c["name"]) for c in dialog._channels],
                         [(1, "New"), (2, "A"), (5, "B")])
        dialog.table.clearSelection()
        self.assertFalse(self.load(dialog, "#EXTM3U\n#EXTINF:-1,Last\nhttps://example.org/b\n", add=True))
        self.assertEqual((dialog._channels[-1]["number"], dialog._channels[-1]["name"]), (6, "Last"))


    def test_local_m3u_relative_and_json_paths(self):
        dialog = SetupDialog({})
        playlist = "#EXTM3U\nsub/movie #1.mp4\n/absolute/movie.mp4\nfile:///tmp/media.mp4\n"
        self.assertFalse(self.load(dialog, playlist, add=True))
        self.assertEqual([c["source"] for c in dialog._channels],
                         [os.path.join(tempfile.gettempdir(), "sub/movie #1.mp4"),
                          "/absolute/movie.mp4", "/tmp/media.mp4"])
        self.assertTrue(all(c["type"] == "file" for c in dialog._channels))
        text = serialize_list([channel(1, "JSON", "file", "relative/movie.mp4")], [])
        self.assertFalse(self.load(dialog, text, add=True))
        self.assertEqual(next(c for c in dialog._channels if c["name"] == "JSON")["source"], "relative/movie.mp4")

    def test_add_json_legacy_metadata_and_gaps(self):
        dialog = SetupDialog({"channels": [channel(1, "A")]})
        text = serialize_list([dict(channel(5, "B"), locked=True), channel(7, "C")], [5])
        self.assertFalse(self.load(dialog, text, add=True))
        self.assertEqual([(c["number"], c["name"]) for c in dialog._channels], [(1, "A"), (2, "B"), (4, "C")])
        self.assertFalse(dialog._channels[1]["locked"])
        self.assertEqual(dialog._separators, [])
        self.assertEqual(dialog._selected_rows(), [1, 3])


    def test_invalid_input_is_atomic(self):
        dialog = SetupDialog({"channels": [channel(1, "A"), channel(2, "B")]})
        before = serialize_list(dialog._channels, [])
        self.assertTrue(self.load(dialog, "not JSON"))
        self.assertEqual(serialize_list(dialog._channels, []), before)
        self.assertFalse(self.load(dialog, "#EXTM3U\n", add=True))
        self.assertEqual(serialize_list(dialog._channels, []), before)

    def test_http_success_and_failure(self):
        payload = serialize_list([channel(7, "Remote")], []).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/missing":
                    self.send_error(404)
                elif self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/nested/list.m3u")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    body = b"#EXTM3U\nmedia/one.mp4?token=1\n/root.mp4\nhttps://example.org/live\nfile:///tmp/local.mp4\n"
                    self.wfile.write(body if self.path == "/nested/list.m3u" else payload)

            def log_message(self, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            dialog = SetupDialog({"channels": [channel(1)]})
            base = f"http://127.0.0.1:{server.server_port}"
            with patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog._load_list(base + "/missing", True)
                self.wait_for_load(dialog)
                warning.assert_called_once()
                self.assertEqual(len(dialog._channels), 1)
            with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                dialog._load_list(base + "/list", False)
                self.wait_for_load(dialog)
                self.assertEqual(dialog._channels[0]["name"], "Remote")
            dialog = SetupDialog({})
            with patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog._load_list(base + "/redirect", True)
                self.wait_for_load(dialog)
                warning.assert_not_called()
            self.assertEqual([(c["source"], c["type"]) for c in dialog._channels],
                             [(base + "/nested/media/one.mp4?token=1", "url"), (base + "/root.mp4", "url"),
                              ("https://example.org/live", "url"), ("/tmp/local.mp4", "file")])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


    def test_cancel_timeout_and_size_limit(self):
        dialog = SetupDialog({"channels": [channel(1)]})
        with tempfile.NamedTemporaryFile() as file, patch("setup_ui.dialog.MAX_LIST_BYTES", 4):
            file.write(b"12345")
            file.flush()
            with patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog._load_list(file.name, True)
                self.wait_for_load(dialog)
                warning.assert_called_once()
            dialog._load_list(file.name, True)
            progress = dialog._list_progress
            assert progress is not None
            progress.canceled.emit()
            QTest.qWait(20)
            self.assertEqual(len(dialog._channels), 1)
            dialog._load_list(file.name, True)
            with patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog._list_timeout()
                warning.assert_called_once()
            self.assertIsNone(dialog._list_reply)


class SetupTests(DialogTestCase):
    def item(self, dialog, row, column):
        item = dialog.table.item(row, column)
        assert item is not None
        return item

    def saved_channels(self, dialog):
        result = dialog.result_settings()
        assert result is not None
        return result["channels"]

    def test_initial_current_channel_selected_and_visible(self):
        settings = {"channels": [channel(n) | {"locked": n == 45, "active": n != 45}
                                 for n in range(60)],
                    "separators": [2, 2, 30], "last_channel": 7}
        dialog = SetupDialog(settings, None, current_channel_number=45)
        self.addCleanup(dialog.close)
        dialog.show()
        QTest.qWait(50)
        row = 44
        self.assertEqual(dialog._selected_rows(), [row])
        self.assertEqual(dialog.table.currentRow(), row)
        self.assertTrue(dialog.table.hasFocus())
        self.assertEqual(self.item(dialog, row, 0).text(), "45")
        self.assertTrue(dialog.table.viewport().rect().contains(
            dialog.table.visualItemRect(self.item(dialog, row, 0))))
        self.assertIsNone(dialog.result_settings())
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["last_channel"], 7)
        self.assertNotIn("current_channel_number", result)
        self.assertEqual(settings["last_channel"], 7)
        self.assertTrue(settings["channels"][45]["locked"])

    def test_initial_current_channel_zero(self):
        dialog = SetupDialog({"channels": [channel(0), channel(1)]}, current_channel_number=0)
        self.addCleanup(dialog.close)
        dialog.show()
        QTest.qWait(10)
        self.assertEqual(dialog._selected_rows(), [1])
        self.assertEqual(dialog.table.currentRow(), 1)

    def test_initial_current_channel_absent_or_missing(self):
        settings = {"channels": [channel(0), channel(4)], "separators": [0], "last_channel": 4}
        for kwargs in ({}, {"current_channel_number": None}, {"current_channel_number": 3}):
            with self.subTest(kwargs=kwargs):
                dialog = SetupDialog(settings, None, **kwargs)
                self.addCleanup(dialog.close)
                dialog.show()
                QTest.qWait(10)
                self.assertEqual(dialog._selected_rows(), [])
                self.assertEqual(dialog.table.currentRow(), -1)
                dialog.reject()
                self.assertIsNone(dialog.result_settings())

    def test_offline_counter_read_only_and_reorder(self):
        first = channel(1) | {"offline_count": 4, "offline_last_date": "2026-01-02"}
        settings = {"channels": [first, channel(11, "Other")], "separators": [1]}
        dialog = SetupDialog(settings)
        header = dialog.table.horizontalHeaderItem(4)
        assert header is not None
        self.assertEqual(header.text(), "Offline counter")
        for row, expected in ((0, "4"), (1, ""), (10, "0")):
            item = self.item(dialog, row, 4)
            self.assertEqual(item.text(), expected)
            self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        self.item(dialog, 0, 4).setText("99")
        self.assertEqual(dialog._channels[0]["offline_count"], 4)
        dialog._refresh()
        self.assertTrue(dialog.spreadsheet_drop([10], 0, "swap"))
        dialog.accept()
        result = self.saved_channels(dialog)
        self.assertEqual([(c["name"], c["offline_count"]) for c in result], [("Other", 0), ("News", 4)])
        self.assertEqual(result[1]["offline_last_date"], "2026-01-02")
        self.assertNotIn("offline_count", settings["channels"][1])

    def test_save_sorts_preserves_and_copies(self):
        settings = {"channels": [channel(9), channel(0)], "last_channel": 9,
                    "extra": {"value": 1}}
        dialog = SetupDialog(settings)

        dialog.accept()
        result = dialog.result_settings()
        if result is None:
            self.fail("Save did not produce settings")
        self.assertEqual([c["number"] for c in result["channels"]], [1, 9])
        self.assertNotIn("fullscreen", result)
        self.assertEqual(result["last_channel"], 9)
        result["extra"]["value"] = 2
        self.assertEqual(settings["extra"]["value"], 1)
        saved_again = dialog.result_settings()
        if saved_again is None:
            self.fail("Saved settings are unavailable")
        self.assertEqual(saved_again["extra"]["value"], 1)
        self.assertEqual(settings["channels"][0]["number"], 9)

    def test_cancel_and_close_discard(self):
        settings = {"channels": [channel(1)]}
        dialog = SetupDialog(settings)
        dialog.table.selectRow(0)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        dialog.reject()
        self.assertIsNone(dialog.result_settings())
        self.assertEqual(len(settings["channels"]), 1)
        dialog = SetupDialog(settings)
        dialog.close()
        self.assertIsNone(dialog.result_settings())

    def test_duplicate_numbers_block_save_and_partial_rows_are_saved(self):
        dialog = SetupDialog({"channels": [channel(1), channel(1)]})
        self.assertIsNotNone(dialog._sheet_error)
        dialog.accept()
        self.assertIsNone(dialog.result_settings())
        dialog = SetupDialog({"channels": [channel(1)]})
        self.item(dialog, 0, 2).setText("  ")
        dialog.accept()
        self.assertEqual(self.saved_channels(dialog)[0]["source"], "")

    def test_add_edit_delete(self):
        settings = {"channels": [dict(channel(3), extra="kept")]}
        dialog = SetupDialog(settings)
        self.item(dialog, 2, 1).setText("Edited")
        self.item(dialog, 2, 2).setText("/tmp/a")
        self.item(dialog, 7, 1).setText("Added")
        self.item(dialog, 7, 2).setText("source")
        dialog.table.selectRow(7)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        dialog.accept()
        saved = self.saved_channels(dialog)
        self.assertEqual([(c["number"], c["name"], c["type"], c["source"], c["extra"]) for c in saved],
                         [(3, "Edited", "file", "/tmp/a", "kept")])
        self.assertEqual(settings["channels"][0]["name"], "News")

    def test_source_inference_and_legacy_types(self):
        with tempfile.TemporaryDirectory() as directory:
            file_path = os.path.join(directory, "video.mp4")
            with open(file_path, "w") as stream:
                stream.write("video")
            original = [channel(1, kind="playlist", source="https://example.org/list"),
                        channel(2, kind="directory", source="/missing/directory"),
                        channel(3, kind="file", source="https://example.org/video")]
            dialog = SetupDialog({"channels": original})
            self.assertEqual(dialog.table.columnCount(), 5)
            headers = [dialog.table.horizontalHeaderItem(i) for i in range(5)]
            self.assertTrue(all(header is not None for header in headers))
            self.assertEqual([header.text() for header in headers if header is not None],
                             ["Number", "Name", "Source", "Shuffle", "Offline counter"])
            self.item(dialog, 0, 1).setText("Renamed")
            dialog.accept()
            self.assertEqual([c["type"] for c in self.saved_channels(dialog)],
                             ["playlist", "directory", "file"])

            for source, expected in (("HTTP://example.org/live", "url"),
                                     ("https://example.org/live", "url"),
                                     ("rtmp://example.org/live", "url"),
                                     (directory, "directory"),
                                     (file_path, "file"),
                                     (os.path.join(directory, "missing"), "file")):
                with self.subTest(source=source):
                    self.item(dialog, 0, 2).setText(source)
                    self.assertEqual(dialog._channels[0]["type"], expected)
            row = 3
            self.item(dialog, row, 1).setText("New")
            self.item(dialog, row, 2).setText(directory)
            inserted = dialog._rows[row]
            assert inserted is not None
            self.assertEqual(inserted["type"], "directory")
            dialog.accept()
            self.assertEqual(self.saved_channels(dialog)[-1]["type"], "directory")
            self.assertEqual(original[0]["type"], "playlist")

    def test_activation_and_row_states(self):
        dialog = SetupDialog({"channels": [channel(1), channel(2)]})
        self.assertTrue(dialog.table.verticalHeader().isHidden())
        self.assertTrue(self.item(dialog, 0, 0).flags() & Qt.ItemFlag.ItemIsEditable)
        dialog._select_rows([0, 2])
        dialog.toggle_active()
        self.assertEqual(dialog._selected_rows(), [0, 2])
        self.assertTrue(self.item(dialog, 0, 0).font().strikeOut())
        self.item(dialog, 0, 1).setText("Changed")
        dialog.accept()
        saved = self.saved_channels(dialog)
        self.assertEqual((saved[0]["active"], saved[0]["name"]), (False, "Changed"))
        self.assertTrue(saved[1]["active"])
        dialog.toggle_active()
        self.assertFalse(self.item(dialog, 0, 0).font().strikeOut())


    def test_start_drag_uses_move_action(self):
        dialog = SetupDialog({"channels": [channel(1), channel(2)]})
        dialog.table.selectRow(0)
        with patch("setup_ui.dialog.QDrag") as drag:
            dialog.table.startDrag(Qt.DropAction.MoveAction)
        drag.return_value.setMimeData.assert_called_once()
        drag.return_value.exec.assert_called_once_with(Qt.DropAction.MoveAction)
        self.assertEqual(len(dialog._channels), 2)

    def test_delete_confirmation_and_multiple_rows(self):
        dialog = SetupDialog({"channels": [channel(1), channel(2), channel(3)]})
        dialog._select_rows([0, 2])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            dialog.delete_channel()
        self.assertEqual(len(dialog._channels), 3)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        self.assertEqual([c["number"] for c in dialog._channels], [2])


    def test_legacy_separator_validation(self):
        for value in ([-1], [True], [1.5], ["1"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SetupDialog({"separators": value})
        with self.assertRaises(TypeError):
            SetupDialog({"separators": {}})


    def test_bad_input_shape(self):
        for settings in ({"channels": [channel(-1)]}, {"channels": [{}]},
                                 {"channels": [dict(channel(1), locked=1)]},
                                 {"channels": [dict(channel(1), active="yes")]}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                SetupDialog(settings)
        for settings in (None, {"fullscreen": 1}, {"channels": {}}):
            with self.subTest(settings=settings), self.assertRaises(TypeError):
                SetupDialog(settings)


class ChannelTests(DialogTestCase):
    def test_validation(self):
        dialog = ChannelDialog()
        dialog.name.setText("Name")
        dialog.source.setText("source")
        for number in ("", "-1", "1.5", "١"):
            dialog.number.setText(number)
            with patch("setup_ui.dialog.QMessageBox.warning") as warning:
                dialog.accept()
                warning.assert_called_once()
                self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        dialog.number.setText("0")
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_browse_and_cancel_browse(self):
        dialog = ChannelDialog()
        self.assertFalse(dialog.browse.isEnabled())
        dialog.kind.setCurrentText("file")
        with patch("setup_ui.dialog.QFileDialog.getOpenFileName", return_value=("/tmp/file", "")):
            dialog.browse.click()
        self.assertEqual(dialog.source.text(), "/tmp/file")
        dialog.kind.setCurrentText("directory")
        with patch("setup_ui.dialog.QFileDialog.getExistingDirectory", return_value="/tmp/dir"):
            dialog.browse.click()
        self.assertEqual(dialog.source.text(), "/tmp/dir")
        dialog.kind.setCurrentText("playlist")
        with patch("setup_ui.dialog.QFileDialog.getOpenFileName", return_value=("", "")):
            dialog.browse.click()
        self.assertEqual(dialog.source.text(), "/tmp/dir")


if __name__ == "__main__":
    unittest.main()
