"""Headless interaction tests for the standalone setup dialog."""

import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from setup_ui.dialog import ChannelDialog, SetupDialog
from setup_ui.list_format import parse_list, serialize_list

APP = QApplication.instance() or QApplication([])


def channel(number, name="News", kind="url", source="https://example.org"):
    return {"number": number, "name": name, "type": kind, "source": source}


class ListIntegrationTests(unittest.TestCase):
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
            self.assertEqual(exported["separators"], [1])
            self.assertEqual(exported["channels"][0]["name"], "News")
        self.load(dialog, serialize_list([channel(8, "Imported")], []))
        dialog.reject()
        self.assertIsNone(dialog.result_settings())
        self.assertEqual(original["channels"][0]["name"], "News")

    def test_export_errors_leave_existing_file_untouched(self):
        dialog = SetupDialog({"channels": [channel(1), channel(1)]})
        with patch("setup_ui.dialog.QMessageBox.warning") as warning, \
                patch("setup_ui.dialog.QFileDialog.getSaveFileName") as choose:
            dialog.export_list()
            warning.assert_called_once()
            choose.assert_not_called()
        dialog = SetupDialog({"channels": [channel(1)]})
        with tempfile.TemporaryDirectory() as directory, \
                patch("setup_ui.dialog.QFileDialog.getSaveFileName", return_value=(directory, "")), \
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
        self.assertEqual(result["separators"], [9, 9])
        self.assertTrue(result["channels"][0]["locked"])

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

    def test_add_m3u_at_selection_and_append_after_separator(self):
        dialog = SetupDialog({"channels": [channel(1, "A"), channel(4, "B")]})
        dialog.table.selectRow(1)
        self.assertFalse(self.load(dialog, "#EXTM3U\n#EXTINF:-1,New\nhttps://example.org/a\n", add=True))
        self.assertEqual([c["name"] for c in dialog._channels], ["A", "New", "B"])
        dialog = SetupDialog({"channels": [channel(1, "A")], "separators": [10]})
        self.assertFalse(self.load(dialog, "#EXTM3U\nhttps://example.org/a\n", add=True))
        self.assertEqual(dialog._channels[-1]["number"], 21)

    def test_add_m3u_after_trailing_separator_starts_next_group(self):
        dialog = SetupDialog({"channels": [channel(51, "News"), channel(61, "Radio")],
                              "separators": [51, 61]})
        playlist = "#EXTM3U\n#EXTINF:-1,First\nhttps://example.org/a\n#EXTINF:-1,Second\nhttps://example.org/b\n"
        self.assertFalse(self.load(dialog, playlist, add=True))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("News", 51), ("Radio", 61), ("First", 71), ("Second", 72)])
        self.assertEqual(dialog._separators, [51, 61])
        dialog.accept()
        restored = SetupDialog(dialog.result_settings())
        self.assertEqual([c["number"] for c in restored._channels], [51, 61, 71, 72])

    def test_add_list_after_adjacent_separators_starts_next_group(self):
        dialog = SetupDialog({"channels": [channel(61, "Radio")], "separators": [61, 61]})
        self.assertFalse(self.load(dialog, "#EXTM3U\nhttps://example.org/a\n", add=True))
        self.assertEqual([c["number"] for c in dialog._channels], [61, 81])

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

    def test_add_json_separators_and_ignore_locks(self):
        dialog = SetupDialog({"channels": [channel(1, "A")]})
        text = serialize_list([dict(channel(5, "B"), locked=True), channel(21, "C")], [5])
        self.assertFalse(self.load(dialog, text, add=True))
        self.assertEqual([c["name"] for c in dialog._channels], ["A", "B", "C"])
        self.assertFalse(dialog._channels[1]["locked"])
        self.assertEqual(len(dialog._separators), 1)
        self.assertLessEqual(dialog._channels[1]["number"], dialog._separators[0])
        self.assertGreater(dialog._channels[2]["number"], dialog._separators[0])

    def test_add_segments_between_locked_rows_preserves_existing_rows(self):
        settings = {"channels": [dict(channel(1, "Before"), locked=True, extra="keep"),
                                 dict(channel(40, "After"), locked=True), channel(51, "Later")],
                    "separators": [50]}
        dialog = SetupDialog(settings)
        original = list(dialog._rows)
        text = serialize_list([dict(channel(1, "First"), locked=True),
                               dict(channel(21, "Second"), locked=True)], [1])
        dialog.table.selectRow(1)
        self.assertFalse(self.load(dialog, text, add=True))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("Before", 1), ("First", 2), ("Second", 11), ("After", 40), ("Later", 51)])
        self.assertTrue(all(any(row is old for row in dialog._rows) for old in original))
        self.assertEqual(dialog._channels[0]["extra"], "keep")
        self.assertEqual([c["locked"] for c in dialog._channels], [True, False, False, True, False])
        self.assertEqual(dialog._separators, [2, 50])
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["separators"], [2, 50])

    def test_imported_segments_conflict_with_locked_row_without_changes(self):
        dialog = SetupDialog({"channels": [channel(1), dict(channel(10, "Locked"), locked=True)],
                              "separators": [30]})
        original = list(dialog._rows)
        before = serialize_list(dialog._channels, dialog._separators)
        dialog.table.selectRow(1)
        text = serialize_list([channel(1, "First"), channel(21, "Second")], [1])
        self.assertTrue(self.load(dialog, text, add=True))
        self.assertEqual(serialize_list(dialog._channels, dialog._separators), before)
        self.assertTrue(all(a is b for a, b in zip(original, dialog._rows)))

    def test_conflict_and_invalid_input_are_atomic(self):
        dialog = SetupDialog({"channels": [channel(1, "A"), dict(channel(2, "Locked"), locked=True)]})
        before = serialize_list(dialog._channels, dialog._separators)
        dialog.table.selectRow(1)
        self.assertTrue(self.load(dialog, "#EXTM3U\nhttps://example.org/a\n", add=True))
        self.assertEqual(serialize_list(dialog._channels, dialog._separators), before)
        self.assertTrue(self.load(dialog, "not JSON"))
        self.assertEqual(serialize_list(dialog._channels, dialog._separators), before)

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

    def test_separator_conflict_is_atomic(self):
        dialog = SetupDialog({"channels": [channel(1), dict(channel(2, "Locked"), locked=True)]})
        before = serialize_list(dialog._channels, dialog._separators)
        dialog.table.selectRow(1)
        text = serialize_list([channel(1, "Added")], [1])
        self.assertTrue(self.load(dialog, text, add=True))
        self.assertEqual(serialize_list(dialog._channels, dialog._separators), before)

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


class SetupTests(unittest.TestCase):
    def item(self, dialog, row, column):
        item = dialog.table.item(row, column)
        assert item is not None
        return item

    def saved_channels(self, dialog):
        result = dialog.result_settings()
        assert result is not None
        return result["channels"]

    def test_offline_counter_read_only_and_reorder_with_separator(self):
        first = channel(1) | {"offline_count": 4, "offline_last_date": "2026-01-02"}
        settings = {"channels": [first, channel(11, "Other")], "separators": [1]}
        dialog = SetupDialog(settings)
        header = dialog.table.horizontalHeaderItem(4)
        assert header is not None
        self.assertEqual(header.text(), "Offline counter")
        for row, expected in enumerate(("4", "", "0")):
            item = self.item(dialog, row, 4)
            self.assertEqual(item.text(), expected)
            self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        # Even programmatic item changes must not modify the channel or index FIELDS.
        self.item(dialog, 0, 4).setText("99")
        self.assertEqual(dialog._channels[0]["offline_count"], 4)
        dialog._refresh()
        dialog._preview_reorder([2], 0)
        dialog._clear_preview()
        self.assertTrue(dialog.reorder_channels([2], 0))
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
        self.assertEqual([c["number"] for c in result["channels"]], [0, 9])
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

    def test_duplicate_and_blank_block_save(self):
        dialog = SetupDialog({"channels": [channel(1), channel(1)]})
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.accept()
            self.assertIsNone(dialog.result_settings())
            warning.assert_called_once()
        dialog._channels[1]["number"] = 2
        dialog._channels[1]["source"] = "  "
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.accept()
            self.assertIsNone(dialog.result_settings())
            warning.assert_called_once()

    def test_add_edit_delete(self):
        settings = {"channels": [dict(channel(3), extra="kept")]}
        dialog = SetupDialog(settings)
        for column, value in enumerate(("8", "Edited", "/tmp/a")):
            self.item(dialog, 0, column).setText(value)
        dialog.insert_channel()
        self.item(dialog, 1, 1).setText("Added")
        self.item(dialog, 1, 2).setText("source")
        dialog.table.selectRow(1)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        dialog.accept()
        result = dialog.result_settings()
        if result is None:
            self.fail("Save did not produce settings")
        self.assertEqual(result["channels"], [dict(channel(8, "Edited", "file", "/tmp/a"), extra="kept", locked=False, active=True, shuffle=False, offline_count=0, shuffle_seed=dialog._channels[0]["shuffle_seed"])])
        self.assertEqual(settings["channels"][0]["number"], 3)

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
            dialog.insert_channel()
            row = dialog._selected_rows()[0]
            self.item(dialog, row, 1).setText("New")
            self.item(dialog, row, 2).setText(directory)
            self.assertEqual(dialog._rows[row]["type"], "directory")
            dialog.accept()
            self.assertEqual(self.saved_channels(dialog)[-1]["type"], "directory")
            self.assertEqual(original[0]["type"], "playlist")

    def test_inline_validation_and_states(self):
        dialog = SetupDialog({"channels": [channel(1), channel(2)]})
        self.assertTrue(dialog.table.verticalHeader().isHidden())
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            self.item(dialog, 0, 0).setText("-1")
            self.item(dialog, 0, 2).setText("")
            self.assertEqual(warning.call_count, 2)
        self.assertEqual(self.item(dialog, 0, 0).text(), "1")
        dialog.table.selectRow(0)
        dialog.toggle_lock()
        dialog.toggle_active()
        item = self.item(dialog, 0, 0)
        self.assertTrue(item.font().italic())
        self.assertTrue(item.font().strikeOut())
        self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEditable)
        self.item(dialog, 0, 1).setText("Changed")
        dialog.accept()
        saved = self.saved_channels(dialog)
        self.assertEqual((saved[0]["locked"], saved[0]["active"], saved[0]["name"]),
                         (True, False, "Changed"))
        self.assertEqual((saved[1]["locked"], saved[1]["active"]), (False, True))
        dialog.toggle_lock()
        dialog.toggle_active()
        self.assertFalse(self.item(dialog, 0, 0).font().italic())
        self.assertFalse(self.item(dialog, 0, 0).font().strikeOut())

    def test_reorder_multiple_skips_locked_numbers(self):
        channels = [channel(n, str(n)) for n in (0, 2, 3, 4, 5, 21, 30)]
        channels[4]["locked"] = True
        dialog = SetupDialog({"channels": channels})
        self.assertTrue(dialog.reorder_channels([4, 5, 6], 2))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("0", 0), ("2", 2), ("21", 3), ("30", 4),
                          ("5", 5), ("3", 6), ("4", 7)])
        self.assertEqual(dialog._selected_rows(), [2, 3, 4])
        self.assertFalse(dialog.reorder_channels([4], 0))
        dialog.accept()
        self.assertEqual([c["number"] for c in self.saved_channels(dialog)], [0, 2, 3, 4, 5, 6, 7])

    def test_reorder_sparse_and_zero_preserves_unaffected_numbers(self):
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in (0, 10, 20, 100, 200)]})
        self.assertTrue(dialog.reorder_channels([3], 1))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("0", 0), ("100", 10), ("10", 11), ("20", 20), ("200", 200)])
        self.assertTrue(dialog.reorder_channels([4], 0))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("200", 0), ("0", 1), ("100", 10), ("10", 11), ("20", 20)])

    def test_number_collision_insert_swap_and_cancel(self):
        for choice, expected in (
                ("insert", [(2, "B"), (3, "A"), (4, "C"), (5, "D")]),
                ("swap", [(1, "C"), (2, "B"), (3, "A"), (4, "D")]),
                (None, [(1, "A"), (2, "B"), (3, "C"), (4, "D")])):
            with self.subTest(choice=choice):
                dialog = SetupDialog({"channels": [channel(i, name) for i, name in
                                                    ((1, "A"), (2, "B"), (3, "C"), (4, "D"))]})
                with patch.object(dialog, "_number_collision_choice", return_value=choice):
                    self.item(dialog, 0, 0).setText("3")
                self.assertEqual([(c["number"], c["name"]) for c in dialog._channels], expected)
                dialog.close()

    def test_number_collision_locked_and_blocked_insertion(self):
        locked = dict(channel(3, "C"), locked=True)
        dialog = SetupDialog({"channels": [channel(1, "A"), channel(2, "B"), locked]})
        with patch("setup_ui.dialog.QMessageBox.warning") as warning, \
             patch.object(dialog, "_number_collision_choice") as choice:
            self.item(dialog, 0, 0).setText("3")
            warning.assert_called_once()
            choice.assert_not_called()
            self.assertEqual(self.item(dialog, 0, 0).text(), "1")
        with patch("setup_ui.dialog.QMessageBox.warning") as warning, \
             patch.object(dialog, "_number_collision_choice", return_value="insert"):
            self.item(dialog, 0, 0).setText("2")
            warning.assert_called_once()
            self.assertEqual([(c["number"], c["name"]) for c in dialog._channels],
                             [(1, "A"), (2, "B"), (3, "C")])
            self.assertEqual(self.item(dialog, 0, 0).text(), "1")
        dialog.close()

    def test_number_edit_and_add_keep_sorted_selection(self):
        dialog = SetupDialog({"channels": [channel(30, "C"), channel(0, "A"), channel(10, "B")]})
        self.assertEqual([c["name"] for c in dialog._channels], ["A", "B", "C"])
        dialog._select_rows([0, 2])
        self.item(dialog, 2, 0).setText("5")
        self.assertEqual([c["name"] for c in dialog._channels], ["A", "C", "B"])
        self.assertEqual(dialog._selected_rows(), [0, 1])
        dialog.table.clearSelection()
        dialog.table.selectRow(1)
        dialog.insert_channel()
        self.item(dialog, 1, 1).setText("D")
        self.item(dialog, 1, 2).setText("source")
        self.assertEqual([c["name"] for c in dialog._channels], ["A", "D", "C", "B"])
        self.assertEqual(dialog._selected_rows(), [1])
        self.assertTrue(dialog.reorder_channels([2], 1))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("A", 0), ("C", 5), ("D", 6), ("B", 10)])

    def test_internal_drop_moves_selected_rows(self):
        dialog = SetupDialog({"channels": [channel(1, "A"), channel(2, "B"), channel(3, "C")]})
        dialog._select_rows([0, 1])
        event = Mock()
        event.source.return_value = dialog.table
        event.position.return_value = QPointF(0, 100000)
        dialog.table.dropEvent(event)
        event.acceptProposedAction.assert_called_once()
        self.assertEqual([c["number"] for c in dialog._channels], [3, 4, 5])
        self.assertEqual([c["name"] for c in dialog._channels], ["C", "A", "B"])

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

    def test_drag_preview_is_reversible_and_matches_drop(self):
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in (1, 2, 3, 4)]})
        dialog._select_rows([0, 1])
        original = [c["number"] for c in dialog._channels]
        dialog._preview_reorder([0, 1], 4)
        self.assertEqual([c["number"] for c in dialog._channels], original)
        preview = {c["name"]: int(self.item(dialog, row, 0).text())
                   for row, c in enumerate(dialog._channels)}
        self.assertEqual(self.item(dialog, 0, 0).foreground().color().name(), "#ff0000")
        dialog._clear_preview()
        self.assertEqual([int(self.item(dialog, row, 0).text()) for row in range(4)], original)
        self.assertTrue(dialog.reorder_channels([0, 1], 4))
        self.assertEqual({c["name"]: c["number"] for c in dialog._channels}, preview)

    def test_visual_preview_moves_group_to_top_and_restores_on_cancel(self):
        settings = {"channels": [channel(n, str(n)) for n in range(1, 7)]}
        dialog = SetupDialog(settings)
        dialog._select_rows([4, 5])
        before = [c.copy() for c in dialog._channels]
        dialog._preview_reorder([4, 5], 0)
        header = dialog.table.verticalHeader()
        self.assertEqual([header.logicalIndex(i) for i in range(6)], [4, 5, 0, 1, 2, 3])
        self.assertEqual([self.item(dialog, i, 0).text() for i in range(6)],
                         ["3", "4", "5", "6", "1", "2"])
        self.assertTrue(all(self.item(dialog, i, 0).foreground().color().name() == "#ff0000"
                            for i in range(6)))
        self.assertEqual(dialog._channels, before)
        self.assertEqual([c["number"] for c in settings["channels"]], list(range(1, 7)))
        dialog._clear_preview()
        self.assertEqual([header.logicalIndex(i) for i in range(6)], list(range(6)))
        self.assertEqual(dialog._selected_rows(), [4, 5])
        self.assertEqual([self.item(dialog, i, 0).text() for i in range(6)],
                         [str(i) for i in range(1, 7)])

    def test_qt_drag_move_and_drop_live_preview(self):
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in (14, 21, 22, 35, 36, 37)],
                              "separators": [14]})
        dialog.show()
        APP.processEvents()
        table = dialog.table
        dialog._select_rows([5, 6])
        mime = QMimeData()
        mime.setData("application/x-qabstractitemmodeldatalist", b"test")
        action = Qt.DropAction.MoveAction
        buttons = Qt.MouseButton.LeftButton
        modifiers = Qt.KeyboardModifier.NoModifier

        class Enter(QDragEnterEvent):
            def source(self):
                return table

        class Move(QDragMoveEvent):
            def source(self):
                return table

        class Drop(QDropEvent):
            def source(self):
                return table

        point = table.visualRect(table.model().index(2, 0)).topLeft() + QPoint(5, 2)

        def drag_exec(_action):
            enter = Enter(point, action, mime, buttons, modifiers)
            QApplication.sendEvent(table.viewport(), enter)
            self.assertTrue(enter.isAccepted())
            move = Move(point, action, mime, buttons, modifiers)
            QApplication.sendEvent(table.viewport(), move)
            self.assertTrue(move.isAccepted())
            self.assertEqual([table.verticalHeader().logicalIndex(i) for i in range(7)],
                             [0, 1, 5, 6, 2, 3, 4])
            self.assertEqual([self.item(dialog, i, 0).text() for i in (5, 6, 2)], ["21", "22", "23"])
            # Qt sends another move at the same position, now occupied by a selected row.
            move = Move(point, action, mime, buttons, modifiers)
            QApplication.sendEvent(table.viewport(), move)
            self.assertTrue(move.isAccepted())
            drop = Drop(QPointF(point), action, mime, buttons, modifiers)
            QApplication.sendEvent(table.viewport(), drop)
            self.assertTrue(drop.isAccepted())
            return action

        # Synthetic Qt events cannot carry Qt's native drag source; bypass only
        # the base enter check while retaining viewport dispatch for move and drop.
        with (patch.object(type(table), "dragEnterEvent", lambda self, event: event.acceptProposedAction()),
              patch("setup_ui.dialog.QDrag") as drag):
            drag.return_value.exec.side_effect = drag_exec
            table.startDrag(action)
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("14", 14), ("36", 21), ("37", 22), ("21", 23), ("22", 24), ("35", 35)])
        self.assertEqual(dialog._separators, [14])
        dialog.close()

    def test_qt_drag_move_rejects_separator_before_locked_channel(self):
        dialog = SetupDialog({"channels": [dict(channel(1, "locked"), locked=True), channel(2, "two")],
                              "separators": [1]})
        dialog.show()
        APP.processEvents()
        table = dialog.table
        dialog._select_rows([1])
        table._drag_rows = [1]
        point = table.visualRect(table.model().index(0, 0)).topLeft() + QPoint(5, 2)
        mime = QMimeData()

        class Move(QDragMoveEvent):
            def source(self):
                return table

        class Drop(QDropEvent):
            def source(self):
                return table

        args = (Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        move = Move(point, *args)
        table.dragMoveEvent(move)
        self.assertFalse(move.isAccepted())
        self.assertFalse(dialog._preview_active)
        drop = Drop(QPointF(point), *args)
        table.dropEvent(drop)
        self.assertFalse(drop.isAccepted())
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels], [("locked", 1), ("two", 2)])
        self.assertEqual(dialog._separators, [1])
        dialog.close()

    def test_visual_target_retarget_and_drop_after_reorder(self):
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in range(1, 7)]})
        dialog.show()
        APP.processEvents()
        table = dialog.table
        table._drag_rows = [4, 5]
        dialog._select_rows([4, 5])
        dialog._preview_reorder([4, 5], 0)
        table._preview_target = 0
        event = Mock()
        event.source.return_value = table
        rect = table.visualRect(table.model().index(1, 0))
        event.position.return_value = QPointF(rect.center().x(), rect.bottom() - 1)
        self.assertEqual(table._drop_target(event), 2)
        dialog._preview_reorder([4, 5], 2)
        table._preview_target = 2
        header = table.verticalHeader()
        self.assertEqual([header.logicalIndex(i) for i in range(6)], [0, 1, 4, 5, 2, 3])
        rect = table.visualRect(table.model().index(4, 0))
        event.position.return_value = QPointF(rect.center())
        table.dropEvent(event)
        event.acceptProposedAction.assert_called_once()
        self.assertEqual([c["name"] for c in dialog._channels], ["1", "2", "5", "6", "3", "4"])
        self.assertEqual([header.logicalIndex(i) for i in range(6)], list(range(6)))
        dialog.close()

    def test_visual_preview_locked_separator_and_scroll(self):
        channels = [channel(n, str(n)) for n in range(1, 41)]
        channels[4]["locked"] = True
        dialog = SetupDialog({"channels": channels, "separators": [10]})
        dialog.show()
        APP.processEvents()
        table = dialog.table
        table.verticalScrollBar().setValue(10)
        scroll = table.verticalScrollBar().value()
        dialog._select_rows([4, 11])
        dialog._preview_reorder([4, 11], 0)
        header = table.verticalHeader()
        self.assertEqual(header.logicalIndex(0), 11)
        self.assertEqual(header.logicalIndex(4), 4)
        self.assertEqual(table.verticalScrollBar().value(), scroll)
        self.assertEqual(dialog._separators, [10])
        dialog._clear_preview()
        self.assertEqual(table.verticalScrollBar().value(), scroll)
        self.assertEqual([header.logicalIndex(i) for i in range(table.rowCount())],
                         list(range(table.rowCount())))
        self.assertEqual(dialog._selected_rows(), [4, 11])
        dialog.close()

    def test_preview_retarget_noop_and_drop_uses_drag_selection(self):
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in (1, 2, 3, 4)]})
        dialog._select_rows([0, 1])
        dialog.table._drag_rows = [0, 1]
        dialog._preview_reorder([0, 1], 4)
        dialog._preview_reorder([0, 1], 2)
        self.assertEqual([self.item(dialog, row, 0).text() for row in range(4)], ["1", "2", "3", "4"])
        dialog._preview_reorder([0, 1], 4)
        dialog.table.clearSelection()
        dialog.table.selectRow(3)
        event = Mock()
        event.source.return_value = dialog.table
        event.position.return_value = QPointF(0, 100000)
        dialog.table.dropEvent(event)
        event.acceptProposedAction.assert_called_once()
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("3", 3), ("4", 4), ("1", 5), ("2", 6)])
        self.assertEqual(dialog._selected_rows(), [2, 3])
        self.assertFalse(dialog._preview_active)

    def test_preview_locked_selection_and_cancelled_drag(self):
        dialog = SetupDialog({"channels": [channel(1), dict(channel(2), locked=True), channel(3)]})
        dialog._select_rows([0, 1])
        dialog._preview_reorder([0, 1], 3)
        self.assertEqual(self.item(dialog, 1, 0).text(), "2")
        self.assertEqual(self.item(dialog, 1, 0).foreground().color().name(), "#808080")
        with patch("setup_ui.dialog.QDrag"):
            dialog.table.startDrag(Qt.DropAction.MoveAction)
        self.assertEqual([self.item(dialog, row, 0).text() for row in range(3)], ["1", "2", "3"])
        self.assertEqual(dialog._selected_rows(), [0, 1])

    def test_multiple_and_empty_segments(self):
        dialog = SetupDialog({"channels": [channel(5), channel(25)], "separators": [2, 10]})
        dialog.renumber_channels()
        self.assertEqual([c["number"] for c in dialog._channels], [11, 21])
        self.assertEqual(dialog._separators, [0, 11])

    def test_separators_renumber_and_persistence(self):
        settings = {"channels": [channel(n, str(n)) for n in (2, 14, 30, 40)]}
        dialog = SetupDialog(settings)
        dialog.table.selectRow(1)
        dialog.insert_separator()
        self.assertEqual(dialog._separators, [14])
        self.assertEqual([c["number"] for c in dialog._channels], [2, 14, 21, 22])
        dialog.renumber_channels()
        self.assertEqual([c["number"] for c in dialog._channels], [1, 2, 11, 12])
        self.assertEqual(dialog._separators, [2])
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["separators"], [2])
        self.assertNotIn("separators", settings)
        restored = SetupDialog(result)
        self.assertEqual(restored._separators, [2])

    def test_insert_separator_without_selection_appends(self):
        for channels in ([], [channel(5)]):
            with self.subTest(channels=channels):
                dialog = SetupDialog({"channels": channels})
                dialog.table.clearSelection()
                dialog.insert_separator()
                self.assertEqual(dialog._separators, [5 if channels else 0])
                dialog.insert_separator()
                self.assertEqual(dialog._separators, [5, 10] if channels else [0, 10])
                dialog.accept()
                restored = SetupDialog(dialog.result_settings())
                self.assertEqual(restored._separators, dialog._separators)

    def test_insert_separator_preserves_prior_and_locked_numbers(self):
        channels = [channel(2), channel(14), channel(15), dict(channel(25), locked=True), channel(40)]
        dialog = SetupDialog({"channels": channels})
        dialog.table.selectRow(1)
        dialog.insert_separator()
        self.assertEqual([c["number"] for c in dialog._channels], [2, 14, 21, 25, 26])
        self.assertEqual(dialog._separators, [14])
        self.assertEqual(self.item(dialog, 2, 0).text(), "")
        self.assertEqual(self.item(dialog, 2, 1).text(), "── Separator ──")
        self.assertFalse(self.item(dialog, 2, 0).flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertEqual(dialog._selected_rows(), [1])

    def test_insert_separator_refuses_locked_conflicts_atomically(self):
        for settings in (
            {"channels": [channel(14), channel(15), dict(channel(20), locked=True)]},
            {"channels": [channel(14), channel(15), channel(19), dict(channel(30), locked=True)], "separators": [19]},
        ):
            with self.subTest(settings=settings):
                dialog = SetupDialog(settings)
                dialog.table.selectRow(0)
                before = [c.copy() for c in dialog._channels]
                boundaries = list(dialog._separators)
                with patch("setup_ui.dialog.QMessageBox.warning") as warning:
                    dialog.insert_separator()
                    warning.assert_called_once()
                self.assertEqual(dialog._channels, before)
                self.assertEqual(dialog._separators, boundaries)
                self.assertEqual(dialog._selected_rows(), [0])

    def test_insert_separator_shifts_later_groups(self):
        numbers = (1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 21)
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in numbers], "separators": [6, 14]})
        dialog.table.selectRow(2)
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.insert_separator()
            warning.assert_not_called()
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [(str(old), new) for old, new in zip(numbers, (1, 2, 3, 11, 12, 13, 21, 22, 23, 24, 31))])
        self.assertEqual(dialog._separators, [3, 13, 24])
        dialog.accept()
        restored = SetupDialog(dialog.result_settings())
        self.assertEqual(restored._separators, [3, 13, 24])

    def test_insert_with_existing_boundary_only_changes_following_segment(self):
        dialog = SetupDialog({"channels": [channel(n) for n in (14, 15, 16, 29, 40)], "separators": [29]})
        dialog.table.selectRow(0)
        dialog.insert_separator()
        self.assertEqual([c["number"] for c in dialog._channels], [14, 21, 22, 23, 40])
        self.assertEqual(dialog._separators, [14, 29])
        self.assertEqual(self.item(dialog, 5, 0).text(), "")

    def test_remove_any_separator_and_cancel(self):
        settings = {"channels": [channel(5), channel(20)], "separators": [2, 10, 11]}
        dialog = SetupDialog(settings)
        self.assertEqual(dialog.table.rowCount(), 5)
        dialog.table.selectRow(0)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            dialog.delete_channel()
        self.assertEqual(dialog._separators, [2, 10, 11])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
            dialog.table.selectRow(1)
            dialog.delete_channel()
        self.assertEqual(dialog._separators, [11])
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["separators"], [11])
        other = SetupDialog(settings)
        other.table.selectRow(0)
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            other.delete_channel()
        other.reject()
        self.assertEqual(settings["separators"], [2, 10, 11])
        self.assertIsNone(other.result_settings())

    def test_separator_after_14_starts_next_segment_at_21(self):
        dialog = SetupDialog({"channels": [channel(n) for n in range(1, 16)], "separators": [14]})
        dialog.renumber_channels()
        self.assertEqual(dialog._channels[-1]["number"], 21)
        self.assertEqual(dialog._separators, [14])

    def test_renumber_locked_and_impossible_is_atomic(self):
        dialog = SetupDialog({"channels": [channel(5), dict(channel(9), locked=True), channel(20)],
                              "separators": [9]})
        dialog.renumber_channels()
        self.assertEqual([c["number"] for c in dialog._channels], [1, 9, 11])
        self.assertEqual(dialog._separators, [9])
        dialog = SetupDialog({"channels": [channel(0), dict(channel(1), locked=True)]})
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.renumber_channels()
            warning.assert_called_once()
        self.assertEqual([c["number"] for c in dialog._channels], [0, 1])

    def test_duplicate_separator_rows_round_trip_and_renumber(self):
        settings = {"channels": [channel(5), channel(25)], "separators": [10, 10, 2]}
        dialog = SetupDialog(settings)
        self.assertEqual([self.item(dialog, i, 0).text() for i in range(5)], ["", "5", "", "", "25"])
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(result["separators"], [2, 10, 10])
        dialog = SetupDialog(settings)
        dialog.renumber_channels()
        self.assertEqual(dialog._separators, [0, 11, 20])
        self.assertEqual([c["number"] for c in dialog._channels], [11, 31])

    def test_insert_adjacent_separator_and_delete_mixed_rows(self):
        dialog = SetupDialog({"channels": [channel(5), channel(25)], "separators": [10]})
        dialog.table.selectRow(1)
        dialog.insert_separator()
        self.assertEqual(dialog._separators, [10, 20])
        self.assertEqual([c["number"] for c in dialog._channels], [5, 31])
        dialog.table.clearSelection()
        dialog._select_rows([0, 1])
        dialog.toggle_lock()
        self.assertTrue(dialog._channels[0]["locked"])
        with patch("setup_ui.dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dialog.delete_channel()
        self.assertEqual(dialog._separators, [20])
        self.assertEqual([c["number"] for c in dialog._channels], [31])

    def test_drag_separator_preview_cancel_and_drop(self):
        dialog = SetupDialog({"channels": [channel(5), channel(15), channel(25)], "separators": [10]})
        dialog._preview_reorder([1], 3)
        self.assertEqual(self.item(dialog, 1, 0).text(), "")
        self.assertEqual(self.item(dialog, 3, 0).text(), "21")
        self.assertEqual(self.item(dialog, 3, 0).foreground().color().name(), "#ff0000")
        self.assertEqual(dialog._separators, [10])
        dialog._clear_preview()
        self.assertEqual(self.item(dialog, 1, 0).text(), "")
        self.assertEqual(self.item(dialog, 3, 0).text(), "25")
        self.assertTrue(dialog.reorder_channels([1], 3))
        self.assertEqual(dialog._separators, [15])
        dialog.accept()
        self.assertEqual(SetupDialog(dialog.result_settings())._separators, [15])

    def test_drag_mixed_rows_and_separator_past_locked_channel(self):
        dialog = SetupDialog({"channels": [channel(1, "A"), channel(5, "B"), channel(10, "C")],
                              "separators": [2]})
        self.assertTrue(dialog.reorder_channels([0, 1], 4))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [("B", 5), ("C", 10), ("A", 11)])
        self.assertEqual(dialog._separators, [11])
        dialog = SetupDialog({"channels": [dict(channel(1), locked=True), channel(2)], "separators": [1]})
        self.assertFalse(dialog.reorder_channels([1], 0))
        self.assertEqual(dialog._separators, [1])
        self.assertEqual([c["number"] for c in dialog._channels], [1, 2])

    def test_drag_separator_renumbers_segment_and_preview_matches_drop(self):
        channels = [channel(n, str(n)) for n in (1, 14, 15, 16, 25, 28, 40)]
        channels[4]["locked"] = True
        dialog = SetupDialog({"channels": channels, "separators": [2, 29]})
        dialog._preview_reorder([1], 3)
        preview = {entry["name"]: int(self.item(dialog, row, 0).text())
                   for row, entry in enumerate(dialog._rows) if isinstance(entry, dict)}
        self.assertEqual(preview, {"1": 1, "14": 14, "15": 21, "16": 22,
                                   "25": 25, "28": 26, "40": 40})
        for row in (3, 4, 6):
            self.assertEqual(self.item(dialog, row, 0).foreground().color().name(), "#ff0000")
        self.assertEqual(self.item(dialog, 1, 0).text(), "")
        self.assertTrue(dialog.reorder_channels([1], 3))
        self.assertEqual({c["name"]: c["number"] for c in dialog._channels}, preview)
        self.assertEqual(dialog._separators, [14, 29])

    def test_drag_separator_shifts_later_groups(self):
        numbers = (1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 21)
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in numbers],
                              "separators": [1, 6, 14]})
        before = [c.copy() for c in dialog._channels]
        dialog._preview_reorder([1], 4)
        self.assertTrue(dialog._preview_active)
        preview = {entry["name"]: int(self.item(dialog, row, 0).text())
                   for row, entry in enumerate(dialog._rows) if isinstance(entry, dict)}
        self.assertEqual(dialog._channels, before)
        self.assertEqual(dialog._separators, [1, 6, 14])
        dialog._clear_preview()
        self.assertEqual(dialog._channels, before)
        self.assertEqual([self.item(dialog, row, 0).text() for row, entry in enumerate(dialog._rows)
                          if isinstance(entry, dict)], [str(n) for n in numbers])
        dialog._preview_reorder([1], 4)
        self.assertTrue(dialog.reorder_channels([1], 4))
        self.assertEqual({c["name"]: c["number"] for c in dialog._channels}, preview)
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         [(str(old), new) for old, new in zip(numbers, (1, 2, 3, 11, 12, 13, 21, 22, 23, 24, 31))])
        self.assertEqual(dialog._separators, [3, 13, 24])

    def test_drag_mixed_selection_shifts_later_groups(self):
        numbers = (1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 21)
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in numbers],
                              "separators": [1, 6, 14]})
        self.assertTrue(dialog.reorder_channels([1, 2], 4))
        self.assertEqual([(c["name"], c["number"]) for c in dialog._channels],
                         list(zip(("1", "3", "2", "4", "5", "6", "11", "12", "13", "14", "21"),
                                  (1, 3, 11, 12, 13, 14, 21, 22, 23, 24, 31))))
        self.assertEqual(dialog._separators, [3, 14, 24])
        self.assertEqual(dialog._selected_rows(), [2, 3])

    def test_drag_separator_failure_is_atomic_for_locks(self):
        cases = (
            {"channels": [channel(1), channel(14), channel(15), dict(channel(20), locked=True)],
             "separators": [2]},
            {"channels": [channel(1), channel(14), channel(15), channel(19),
                          dict(channel(30), locked=True)], "separators": [2, 19]},
        )
        for settings in cases:
            with self.subTest(settings=settings):
                dialog = SetupDialog(settings)
                dialog._select_rows([1])
                before = [c.copy() for c in dialog._channels]
                boundaries = list(dialog._separators)
                dialog._preview_reorder([1], 3)
                self.assertFalse(dialog._preview_active)
                self.assertFalse(dialog.reorder_channels([1], 3))
                self.assertEqual(dialog._channels, before)
                self.assertEqual(dialog._separators, boundaries)
                self.assertEqual(dialog._selected_rows(), [1])
                self.assertEqual(self.item(dialog, 1, 0).text(), "")

    def test_drag_multiple_separators_and_mixed_selection(self):
        dialog = SetupDialog({"channels": [channel(n, str(n)) for n in (1, 5, 15, 25, 35)],
                              "separators": [2, 10]})
        self.assertTrue(dialog.reorder_channels([1, 3], 6))
        self.assertEqual(dialog._separators, [25, 30])
        self.assertEqual([c["number"] for c in dialog._channels], [1, 5, 15, 25, 41])
        self.assertEqual(dialog._selected_rows(), [4, 5])
        self.assertEqual([self.item(dialog, row, 0).text() for row in (4, 5)], ["", ""])

    def test_drag_separator_after_another_preserves_selected_identity(self):
        dialog = SetupDialog({"channels": [channel(1), channel(25)], "separators": [2, 10]})
        selected = dialog._rows[1]
        self.assertTrue(dialog.reorder_channels([1], 3))
        self.assertEqual(dialog._separators, [10, 20])
        self.assertIs(dialog._rows[2], selected)
        self.assertEqual(dialog._selected_rows(), [2])
        self.assertEqual(dialog._channels[-1]["number"], 31)

    def test_adjacent_insert_reload_and_renumber(self):
        dialog = SetupDialog({"channels": [channel(5), channel(6), channel(7)]})
        dialog.table.selectRow(0)
        dialog.insert_separator()
        dialog.table.selectRow(1)
        dialog.insert_separator()
        self.assertEqual(dialog._separators, [5, 10])
        self.assertEqual([c["number"] for c in dialog._channels], [5, 21, 22])
        dialog.accept()
        restored = SetupDialog(dialog.result_settings())
        self.assertEqual(restored._separators, [5, 10])
        self.assertEqual([c["number"] for c in restored._channels], [5, 21, 22])
        restored.renumber_channels()
        self.assertEqual(restored._separators, [1, 10])
        self.assertEqual([c["number"] for c in restored._channels], [1, 21, 22])

    def test_insert_before_adjacent_and_legacy_duplicates(self):
        dialog = SetupDialog({"channels": [channel(5), channel(6), channel(25)], "separators": [5, 5]})
        dialog.table.selectRow(2)
        dialog.insert_separator()
        self.assertEqual(dialog._separators, [5, 5, 20])
        self.assertEqual([c["number"] for c in dialog._channels], [5, 31, 32])
        dialog = SetupDialog({"channels": [channel(5), channel(6)], "separators": [5]})
        dialog.table.selectRow(0)
        dialog.insert_separator()
        self.assertEqual(dialog._separators, [5, 10])
        self.assertEqual([c["number"] for c in dialog._channels], [5, 21])

    def test_adjacent_drag_preview_and_atomic_locked_failure(self):
        for locked in (False, True):
            channels = [channel(1), channel(5), dict(channel(15), locked=locked), channel(16)]
            dialog = SetupDialog({"channels": channels, "separators": [2, 5]})
            before = [c.copy() for c in dialog._channels]
            dialog._preview_reorder([1], 4)
            if locked:
                self.assertFalse(dialog._preview_active)
                self.assertFalse(dialog.reorder_channels([1], 4))
                self.assertEqual(dialog._channels, before)
                self.assertEqual(dialog._separators, [2, 5])
            else:
                self.assertEqual(self.item(dialog, 4, 0).text(), "21")
                self.assertTrue(dialog.reorder_channels([1], 4))
                self.assertEqual(dialog._separators, [5, 10])
                self.assertEqual([c["number"] for c in dialog._channels], [1, 5, 21, 22])

    def test_adjacent_insert_locked_failure_is_atomic(self):
        dialog = SetupDialog({"channels": [channel(5), dict(channel(15), locked=True)], "separators": [5]})
        dialog.table.selectRow(1)
        before = [c.copy() for c in dialog._channels]
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.insert_separator()
            warning.assert_called_once()
        self.assertEqual(dialog._channels, before)
        self.assertEqual(dialog._separators, [5])
        self.assertEqual(dialog._selected_rows(), [1])

    def test_adjacent_locked_positions_and_renumber_failure(self):
        dialog = SetupDialog({"channels": [channel(5), dict(channel(25), locked=True), channel(30)],
                              "separators": [5]})
        dialog.table.selectRow(1)
        dialog.insert_separator()
        self.assertEqual([c["number"] for c in dialog._channels], [5, 25, 26])
        self.assertEqual(dialog._separators, [5, 10])
        dialog = SetupDialog({"channels": [channel(5), dict(channel(20), locked=True)],
                              "separators": [5, 5]})
        before = [c.copy() for c in dialog._channels]
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.renumber_channels()
            warning.assert_called_once()
        self.assertEqual(dialog._channels, before)
        self.assertEqual(dialog._separators, [5, 5])

    def test_insert_channel_after_trailing_separator(self):
        dialog = SetupDialog({"channels": [channel(1)], "separators": [100]})
        dialog.insert_channel()
        self.assertEqual([self.item(dialog, i, 0).text() for i in range(3)], ["1", "", "101"])
        self.assertEqual(dialog._selected_rows(), [2])

    def test_separator_before_zero_is_rejected(self):
        dialog = SetupDialog({"channels": [channel(0), channel(5)], "separators": [1]})
        self.assertFalse(dialog.reorder_channels([1], 0))
        self.assertEqual(dialog._separators, [1])
        self.assertEqual([c["number"] for c in dialog._channels], [0, 5])

    def test_separator_validation_and_cancel(self):
        for value in ([-1], [True], [1.5], ["1"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SetupDialog({"separators": value})
        with self.assertRaises(TypeError):
            SetupDialog({"separators": {}})
        settings = {"channels": [channel(1)], "separators": []}
        dialog = SetupDialog(settings)
        dialog.table.selectRow(0)
        dialog.insert_separator()
        dialog.reject()
        self.assertEqual(settings["separators"], [])
        self.assertIsNone(dialog.result_settings())

    def test_insert_requires_completion_before_save(self):
        dialog = SetupDialog({"channels": [channel(1), channel(2)]})
        dialog.table.selectRow(1)
        dialog.insert_channel()
        self.assertEqual([c["number"] for c in dialog._channels], [1, 2, 3])
        self.assertEqual(dialog._selected_rows(), [1])
        with patch("setup_ui.dialog.QMessageBox.warning") as warning:
            dialog.accept()
            warning.assert_called_once()
        self.assertIsNone(dialog.result_settings())
        self.item(dialog, 1, 1).setText("New")
        self.item(dialog, 1, 2).setText("source")
        dialog.accept()
        self.assertEqual(self.saved_channels(dialog)[1]["name"], "New")

    def test_bad_input_shape(self):
        for settings in ({"channels": [channel(-1)]}, {"channels": [{}]},
                                 {"channels": [dict(channel(1), locked=1)]},
                                 {"channels": [dict(channel(1), active="yes")]}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                SetupDialog(settings)
        for settings in (None, {"fullscreen": 1}, {"channels": {}}):
            with self.subTest(settings=settings), self.assertRaises(TypeError):
                SetupDialog(settings)


class ChannelTests(unittest.TestCase):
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
