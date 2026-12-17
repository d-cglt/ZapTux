import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from channels import ConfigStore, Settings, ValidationError


class ShuffleModelTests(unittest.TestCase):
    def test_legacy_identity_is_repeatable_and_survives_renumber_and_save(self):
        data = {'fullscreen': True, 'last_channel': None, 'channels': [
            {'number': 7, 'name': 'Music', 'type': 'directory', 'source': '/music'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text(json.dumps(data))
            store = ConfigStore(path)
            original = store.load().channels[0]
            self.assertFalse(original.shuffle)
            self.assertEqual(original.shuffle_seed, store.load().channels[0].shuffle_seed)
            updated = replace(original, number=12, name='Changed', shuffle=True)
            store.save(Settings(channels=(updated,)))
            self.assertEqual(store.load().channels[0], updated)
            self.assertEqual(updated.shuffle_seed, original.shuffle_seed)

    def test_validation(self):
        for fields in ({'shuffle': 1}, {'shuffle': 'false'}, {'shuffle_seed': ''},
                       {'shuffle_seed': 42}, {'shuffle_seed': '  '}):
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                data = {'fullscreen': True, 'last_channel': None, 'channels': [
                    {'number': 1, 'name': 'Music', 'type': 'directory', 'source': '/music'} | fields]}
                Settings.from_dict(data)
