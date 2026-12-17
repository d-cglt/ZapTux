"""Import shuffle preference coverage for lists and folder drops."""

import tempfile
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtWidgets import QApplication

from setup_ui.dialog import SetupDialog, _shuffle_available
from setup_ui.list_format import apply_import_shuffle, parse_list, serialize_list

APP = QApplication.instance() or QApplication([])


def channel(number, kind, source, **extra):
    return {"number": number, "name": str(number), "type": kind, "source": source, **extra}


class ImportShuffleTests(unittest.TestCase):
    def test_import_helper_only_enables_eligible_channels_and_preserves_seeds(self):
        channels = [channel(1, "directory", "/music", shuffle_seed="directory"),
                    channel(2, "url", "https://youtube.com/watch?v=x&list=abc", shuffle_seed="youtube"),
                    channel(3, "url", "https://youtube.com/watch?v=x"),
                    channel(4, "playlist", "/list.m3u"),
                    channel(5, "file", "/video")]
        parsed = parse_list(serialize_list(channels, []))
        before = [c["shuffle_seed"] for c in parsed["channels"]]
        apply_import_shuffle(parsed["channels"], True, _shuffle_available)
        self.assertEqual([c["shuffle"] for c in parsed["channels"]], [True, True, False, False, False])
        self.assertEqual([c["shuffle_seed"] for c in parsed["channels"]], before)
        self.assertFalse(parse_list(serialize_list(channels, []))["channels"][0]["shuffle"])

    def test_import_shuffle_applies_to_channels_not_live_pages(self):
        parsed = parse_list('https://youtube.com/@example\nhttps://youtube.com/@example/live\n', allow_m3u=True)
        apply_import_shuffle(parsed['channels'], True, _shuffle_available)
        self.assertEqual([c['shuffle'] for c in parsed['channels']], [True, False])

    def test_m3u_import_requires_explicit_opt_in(self):
        text = "https://youtube.com/playlist?list=abc\nhttps://example.org/video\n"
        parsed = parse_list(text, allow_m3u=True)
        self.assertEqual([c["shuffle"] for c in parsed["channels"]], [False, False])
        apply_import_shuffle(parsed["channels"], True, _shuffle_available)
        self.assertEqual([c["shuffle"] for c in parsed["channels"]], [True, False])
        self.assertFalse(parse_list(text, allow_m3u=True)["channels"][0]["shuffle"])

    def test_disabled_preference_preserves_native_shuffle(self):
        parsed = parse_list(serialize_list([channel(1, "directory", "/music", shuffle=True),
                                            channel(2, "directory", "/other")], []))
        apply_import_shuffle(parsed["channels"], False, _shuffle_available)
        self.assertEqual([c["shuffle"] for c in parsed["channels"]], [True, False])

    def test_folder_drop_uses_current_checkbox_not_initial_settings(self):
        with tempfile.TemporaryDirectory() as path:
            dialog = SetupDialog({"channels": [], "import_shuffle": False})
            self.addCleanup(dialog.close)
            dialog.import_shuffle.setChecked(True)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(path)])
            event = Mock()
            event.source.return_value = None
            event.possibleActions.return_value = Qt.DropAction.CopyAction
            event.mimeData.return_value = mime
            event.position.return_value = QPointF(0, 100000)
            dialog.table.dropEvent(event)
            event.accept.assert_called_once()
            self.assertTrue(dialog._channels[0]["shuffle"])
            self.assertTrue(dialog._channels[0]["shuffle_seed"])
            dialog.import_shuffle.setChecked(False)
            dialog.table.dropEvent(event)
            self.assertFalse(dialog._channels[-1]["shuffle"])
            self.assertNotEqual(dialog._channels[0]["shuffle_seed"], dialog._channels[-1]["shuffle_seed"])


if __name__ == "__main__":
    unittest.main()
