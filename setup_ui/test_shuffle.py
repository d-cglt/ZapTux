import json
import tempfile
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidgetItem

from channels import ValidationError
from setup_ui.dialog import SetupDialog
from setup_ui.list_format import parse_list, serialize_list

APP = QApplication.instance() or QApplication([])


def channel(number, kind, source, **extra):
    return dict(number=number, name='Channel', type=kind, source=source, **extra)


def table_item(dialog: SetupDialog, row: int, column: int) -> QTableWidgetItem:
    item = dialog.table.item(row, column)
    assert item is not None
    return item


class ShuffleSetupTests(unittest.TestCase):
    def test_eligibility_and_checkbox_editing(self):
        channels = [channel(1, 'directory', '/music'),
                    channel(2, 'url', 'https://www.youtube.com/watch?v=x&list=abc'),
                    channel(3, 'url', 'https://youtu.be/x?list=abc'),
                    channel(4, 'url', 'https://youtube.com/watch?v=x'),
                    channel(5, 'url', 'https://youtube.com.evil.test/?list=x'),
                    channel(6, 'playlist', 'https://youtube.com/?list=x'),
                    channel(7, 'file', '/file')]
        dialog = SetupDialog({'channels': channels, 'separators': [7]})
        for row in range(len(channels)):
            item = table_item(dialog, row, 3)
            self.assertEqual(bool(item.flags() & Qt.ItemFlag.ItemIsUserCheckable), row in (0, 1, 2, 5))
        self.assertFalse(table_item(dialog, 7, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable)
        table_item(dialog, 1, 3).setCheckState(Qt.CheckState.Checked)
        seed = dialog._channels[1]['shuffle_seed']
        table_item(dialog, 1, 2).setText('https://youtube.com/watch?v=x')
        self.assertFalse(table_item(dialog, 1, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable)
        self.assertTrue(dialog._channels[1]['shuffle'])
        table_item(dialog, 1, 2).setText('https://youtube.com/playlist?list=x')
        self.assertEqual(table_item(dialog, 1, 3).checkState(), Qt.CheckState.Checked)
        self.assertTrue(dialog.spreadsheet_drop([1], 19, 'swap'))
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        updated = next(c for c in result['channels'] if c['number'] == 20)
        self.assertEqual(updated['shuffle_seed'], seed)
        self.assertTrue(updated['shuffle'])

    def test_channel_urls_enable_shuffle_and_live_does_not(self):
        dialog = SetupDialog({'channels': [channel(1, 'url', 'https://www.youtube.com/@example'),
                                            channel(2, 'playlist', 'https://www.youtube.com/@example/videos'),
                                            channel(3, 'url', 'https://www.youtube.com/@example/live')]})
        self.addCleanup(dialog.close)
        for row, expected in enumerate((True, True, False)):
            self.assertEqual(bool(table_item(dialog, row, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable), expected)
        table_item(dialog, 0, 3).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(dialog._channels[0]['shuffle'])

    def test_source_type_changes_update_eligibility(self):
        dialog = SetupDialog({'channels': [channel(1, 'playlist', '/old')]})
        self.assertFalse(table_item(dialog, 0, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable)
        with tempfile.TemporaryDirectory() as directory:
            table_item(dialog, 0, 2).setText(directory)
            self.assertEqual(dialog._channels[0]['type'], 'directory')
            self.assertTrue(table_item(dialog, 0, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable)
            table_item(dialog, 0, 3).setCheckState(Qt.CheckState.Checked)
            table_item(dialog, 0, 2).setText('/missing/file')
            self.assertEqual(dialog._channels[0]['type'], 'file')
            self.assertFalse(table_item(dialog, 0, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable)
            self.assertTrue(dialog._channels[0]['shuffle'])
            table_item(dialog, 0, 2).setText('https://youtube.com/playlist?list=x')
            self.assertEqual(dialog._channels[0]['type'], 'url')
            self.assertEqual(table_item(dialog, 0, 3).checkState(), Qt.CheckState.Checked)
            self.assertTrue(table_item(dialog, 0, 3).flags() & Qt.ItemFlag.ItemIsUserCheckable)

    def test_native_round_trip_and_add_preserves_identity(self):
        original = channel(42, 'directory', '/music', shuffle=True, shuffle_seed='stable-seed')
        parsed = parse_list(serialize_list([original], []))
        self.assertEqual(parsed['channels'][0]['shuffle_seed'], 'stable-seed')
        dialog = SetupDialog({'channels': [channel(1, 'file', '/a')]})
        self.assertTrue(dialog._add_parsed_list(parsed, 0))
        imported = next(c for c in dialog._channels if c['type'] == 'directory')
        self.assertNotEqual(imported['number'], 42)
        self.assertEqual((imported['shuffle'], imported['shuffle_seed']), (True, 'stable-seed'))
        dialog.accept()
        result = dialog.result_settings()
        assert result is not None
        self.assertEqual(parse_list(serialize_list(result['channels'], []))['channels'][0]['shuffle_seed'], 'stable-seed')

    def test_native_parser_legacy_defaults_and_invalid_shuffle(self):
        legacy = {'format': 'zaptux-channel-list', 'version': 1,
                  'channels': [channel(1, 'directory', '/music')], 'separators': []}
        parsed = parse_list(json.dumps(legacy))
        self.assertFalse(parsed['channels'][0]['shuffle'])
        self.assertTrue(parsed['channels'][0]['shuffle_seed'])
        self.assertEqual(parse_list(serialize_list(**parsed)), parsed)
        for extra in ({'shuffle': 1}, {'shuffle_seed': ''}, {'shuffle_seed': 12}):
            legacy['channels'][0] = channel(1, 'directory', '/music', **extra)
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                parse_list(json.dumps(legacy))

    def test_invalid_fields_and_cancel(self):
        for extra in ({'shuffle': 1}, {'shuffle_seed': ''}, {'shuffle_seed': 12}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                SetupDialog({'channels': [channel(1, 'directory', '/a', **extra)]})
        original = {'channels': [channel(1, 'directory', '/a')]}
        dialog = SetupDialog(original)
        table_item(dialog, 0, 3).setCheckState(Qt.CheckState.Checked)
        dialog.reject()
        self.assertIsNone(dialog.result_settings())
        self.assertNotIn('shuffle', original['channels'][0])
