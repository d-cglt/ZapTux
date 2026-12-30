import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from channels import Channel, ConfigError, ConfigStore, Settings, ValidationError


class ChannelTests(unittest.TestCase):
    def test_validation(self):
        for values in [(-1, 'a', 'url', 'x'), (True, 'a', 'url', 'x'),
                       (1, None, 'url', 'x'), (1, 'a', 'other', 'x'),
                       (1, 'a', 'file', None)]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Channel(*values)
        for kind in ('url', 'file', 'playlist', 'directory'):
            Channel(0, 'a', kind, 'x')
        channel = Channel(1, 'a', 'url', 'x')
        with self.assertRaises(ValidationError):
            Settings(channels=(channel, channel))
        with self.assertRaises(ValidationError):
            Settings(last_channel=True)
        with self.assertRaises(ValidationError):
            Settings(fullscreen=json.loads('1'))

    def test_unfinished_rows_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'config.json')
            settings = Settings(False, 0, (Channel(0, '', 'file', ''),
                                           Channel(1, '  ', 'url', '  ')))
            store.save(settings)
            self.assertEqual(store.load(), settings)

    def test_round_trip_and_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'nested' / 'config.json')
            self.assertEqual(store.load(), Settings())
            settings = Settings(False, 99, (Channel(9, 'Nine', 'file', '/tmp/video'),
                                            Channel(2, 'Deux', 'url', 'https://example.com')))
            store.save(settings)
            self.assertEqual(store.load(), settings)
            self.assertEqual([c.number for c in store.load().channels], [2, 9])
            self.assertEqual(json.loads(store.path.read_text())['last_channel'], 99)

    def test_settings_options_legacy_defaults_and_round_trip(self):
        legacy = {'fullscreen': False, 'last_channel': 2, 'channels': [], 'separators': [3]}
        defaults = {'startup_window': 'last', 'startup_channel': 'last',
                    'startup_channel_number': 1, 'always_on_top': False,
                    'import_shuffle': False, 'aspect_ratio': '16:9', 'borderless_windowed': False,
                    'banner_mode': 'auto', 'youtube_max_height': 0, 'auto_renumber': False, 'render_resolution': 'auto',
                                        'playback_diagnostics': False}
        legacy_settings = Settings.from_dict(legacy)
        self.assertEqual(Settings(False, 2, (), (3,), 'fullscreen', 'channel', 7, True, True, '4:3'),
                         Settings(False, 2, (), (3,), 'fullscreen', 'channel', 7, True, True, '4:3', True))
        for field, value in defaults.items():
            self.assertEqual(getattr(legacy_settings, field), value)
        options = {'startup_window': 'fullscreen', 'startup_channel': 'channel',
                   'startup_channel_number': 7, 'always_on_top': True,
                   'import_shuffle': True, 'aspect_ratio': '4:3', 'borderless_windowed': True,
                   'banner_mode': 'always', 'youtube_max_height': 720, 'auto_renumber': True, 'render_resolution': '1080p',
                                      'playback_diagnostics': True}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            self.assertEqual(store.load(), legacy_settings)
            settings = Settings(False, 2, (), (3,), **options)
            store.save(settings)
            self.assertEqual(store.load(), settings)
            serialized = json.loads(path.read_text())
            for field, value in options.items():
                self.assertEqual(serialized[field], value)

    def test_legacy_full_reload_channels_is_ignored_and_not_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            store = ConfigStore(path)
            for value in (True, False, 'obsolete'):
                with self.subTest(value=value):
                    data = {'fullscreen': False, 'last_channel': None, 'channels': [],
                            'full_reload_channels': value}
                    path.write_text(json.dumps(data))
                    settings = store.load()
                    self.assertFalse(hasattr(settings, 'full_reload_channels'))
                    store.save(settings)
                    self.assertNotIn('full_reload_channels', json.loads(path.read_text()))

    def test_fresh_and_legacy_defaults_and_explicit_saved_values(self):
        fresh_defaults = {'borderless_windowed': True, 'import_shuffle': True,
                          'auto_remove_after': 3, 'offline_check_interval_days': 3}
        legacy_defaults = {'borderless_windowed': False, 'import_shuffle': False,
                           'auto_remove_after': 0, 'offline_check_interval_days': 0}
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        fresh = Settings()
        loaded_legacy = Settings.from_dict(legacy)
        for field, fresh_value in fresh_defaults.items():
            with self.subTest(fresh_field=field):
                self.assertEqual(getattr(fresh, field), fresh_value)
            with self.subTest(legacy_field=field):
                self.assertEqual(getattr(loaded_legacy, field), legacy_defaults[field])
            for value in (legacy_defaults[field], fresh_value):
                with self.subTest(saved_field=field, value=value):
                    loaded = Settings.from_dict(legacy | {field: value})
                    self.assertEqual(getattr(loaded, field), value)
                    for missing in legacy_defaults.keys() - {field}:
                        self.assertEqual(getattr(loaded, missing), legacy_defaults[missing])
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'config.json')
            for values in (legacy_defaults, fresh_defaults):
                with self.subTest(saved=values):
                    settings = Settings(**values)
                    store.save(settings)
                    serialized = json.loads(store.path.read_text())
                    self.assertEqual({field: serialized[field] for field in values}, values)
                    self.assertEqual(store.load(), settings)

    def test_volume_legacy_default_and_round_trip(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        self.assertEqual(Settings().volume, 100)
        self.assertEqual(Settings.from_dict(legacy).volume, 100)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            self.assertEqual(store.load().volume, 100)
            for volume in (0, 37, 100):
                with self.subTest(volume=volume):
                    store.save(Settings(volume=volume))
                    self.assertEqual(json.loads(path.read_text())['volume'], volume)
                    self.assertEqual(ConfigStore(path).load().volume, volume)

    def test_volume_invalid_is_rejected_without_overwriting(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            store = ConfigStore(path)
            for volume in (-1, 101, True, False, 37.0, '37', None, []):
                with self.subTest(volume=volume):
                    with self.assertRaises(ValidationError):
                        Settings(volume=cast(Any, volume))
                    path.write_text(json.dumps(legacy | {'volume': volume}))
                    original = path.read_bytes()
                    with self.assertRaises(ConfigError):
                        store.load()
                    with self.assertRaises(ConfigError):
                        store.save(Settings())
                    self.assertEqual(path.read_bytes(), original)

    def test_youtube_max_height_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'config.json')
            for height in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
                with self.subTest(height=height):
                    settings = Settings(youtube_max_height=height)
                    store.save(settings)
                    self.assertEqual(json.loads(store.path.read_text())['youtube_max_height'], height)
                    self.assertEqual(store.load(), settings)

    def test_render_mode_migration_and_round_trip(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        self.assertEqual(Settings().render_mode, 'hardware')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            store = ConfigStore(path)
            for resolution in ('auto', 'auto_session', '720p', '1080p', '1440p', '2160p'):
                with self.subTest(legacy_resolution=resolution):
                    path.write_text(json.dumps(legacy | {'render_resolution': resolution}))
                    settings = store.load()
                    self.assertIsNone(settings.render_mode)
                    self.assertEqual(settings.render_resolution, resolution)
                    store.save(settings)
                    self.assertEqual(json.loads(path.read_text())['render_resolution'], resolution)
                    self.assertIsNone(json.loads(path.read_text())['render_mode'])
                    self.assertEqual(store.load(), settings)
            for mode in ('auto', 'hardware', 'software', 'software_low'):
                with self.subTest(mode=mode):
                    settings = Settings(render_mode=mode, render_resolution='auto_session')
                    store.save(settings)
                    self.assertEqual(json.loads(path.read_text())['render_mode'], mode)
                    self.assertEqual(store.load(), settings)

    def test_render_resolution_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'config.json')
            for resolution in ('auto', 'auto_session', '720p', '1080p', '1440p', '2160p'):
                with self.subTest(resolution=resolution):
                    settings = Settings(render_resolution=resolution, youtube_max_height=480)
                    store.save(settings)
                    persisted = json.loads(store.path.read_text())
                    self.assertEqual(persisted['render_resolution'], resolution)
                    self.assertEqual(persisted['youtube_max_height'], 480)
                    self.assertEqual(store.load(), settings)

    def test_legacy_auto_aspect_ratio_is_migrated_on_load(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': [], 'aspect_ratio': 'auto'}
        self.assertEqual(Settings(aspect_ratio='auto').aspect_ratio, 'auto')
        self.assertEqual(Settings.from_dict(legacy).aspect_ratio, '16:9')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            settings = store.load()
            self.assertEqual(settings.aspect_ratio, '16:9')
            self.assertEqual(settings.banner_mode, 'auto')
            store.save(settings)
            persisted = json.loads(path.read_text())
            self.assertEqual(persisted['aspect_ratio'], '16:9')
            self.assertEqual(persisted['banner_mode'], 'auto')
            self.assertEqual(store.load(), settings)

    def test_settings_options_strict_validation(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        valid = {'startup_window': ('last', 'fullscreen', 'windowed'),
                 'startup_channel': ('last', 'channel'),
                 'startup_channel_number': (0, 1, 2147483647),
                 'always_on_top': (False, True), 'import_shuffle': (False, True), 'auto_renumber': (False, True),
                 'aspect_ratio': ('16:9', '4:3'), 'borderless_windowed': (False, True),
                 'banner_mode': ('auto', 'always'), 'youtube_max_height': (0, 144, 240, 360, 480, 720, 1080, 1440, 2160),
                 'render_resolution': ('auto', 'auto_session', '720p', '1080p', '1440p', '2160p'),
                 'render_mode': (None, 'auto', 'hardware', 'software', 'software_low'),
                 'playback_diagnostics': (False, True)}
        invalid = {'startup_window': ('other', None, [], 1),
                   'startup_channel': ('other', None, [], 1),
                   'startup_channel_number': (True, False, 1.0, '1', None, -1, 2147483648),
                   'always_on_top': (0, 1, 'false', None),
                   'import_shuffle': (0, 1, 'false', None), 'auto_renumber': (0, 1, 'false', None),
                   'aspect_ratio': ('other', None, [], 1), 'borderless_windowed': (0, 1, 'false', None),
                   'banner_mode': ('other', '', None, [], 1, True),
                   'youtube_max_height': (True, False, -1, 1, 360.0, '720', None, [], 2161),
                   'render_resolution': ('', 'Auto', '480p', '720', 720, True, None, [], {}),
                   'render_mode': ('', 'Auto', 'software-low', 1, True, [], {}),
                   'playback_diagnostics': (0, 1, 'false', None, [], {})}
        for field, values in valid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assertEqual(getattr(Settings.from_dict(legacy | {field: value}), field), value)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            store = ConfigStore(path)
            for field, values in invalid.items():
                for value in values:
                    with self.subTest(field=field, value=value):
                        with self.assertRaises(ValidationError):
                            Settings(**{field: value})
                        path.write_text(json.dumps(legacy | {field: value}))
                        original = path.read_bytes()
                        with self.assertRaises(ConfigError):
                            store.load()
                        with self.assertRaises(ConfigError):
                            store.save(Settings())
                        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(ValidationError):
            Settings.from_dict(legacy | {'unknown': True})

    def test_borderless_geometry_legacy_and_round_trip(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        self.assertIsNone(Settings().borderless_geometry)
        self.assertIsNone(Settings.from_dict(legacy).borderless_geometry)
        self.assertIsNone(Settings.from_dict(legacy | {'borderless_geometry': None}).borderless_geometry)
        geometry = (-2147483648, 2147483647, 1, 2147483647)
        self.assertEqual(Settings(borderless_geometry=list(geometry)).borderless_geometry, geometry)  # type: ignore[arg-type]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            self.assertIsNone(store.load().borderless_geometry)
            settings = Settings(borderless_geometry=geometry)
            store.save(settings)
            self.assertEqual(json.loads(path.read_text())['borderless_geometry'], list(geometry))
            self.assertEqual(store.load(), settings)
            self.assertIsInstance(store.load().borderless_geometry, tuple)

    def test_borderless_geometry_invalid(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        invalid = (True, '1,2,3,4', {}, [], [1, 2, 3], [1, 2, 3, 4, 5],
                   [True, 0, 1, 1], [0, False, 1, 1], [0, 0, True, 1],
                   [0, 0, 1, 1.0], ['0', 0, 1, 1],
                   [-2147483649, 0, 1, 1], [0, 2147483648, 1, 1],
                   [0, 0, 0, 1], [0, 0, 1, -1],
                   [0, 0, 2147483648, 1], [0, 0, 1, 2147483648])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            store = ConfigStore(path)
            for value in invalid:
                with self.subTest(value=value):
                    with self.assertRaises(ValidationError):
                        Settings(borderless_geometry=value)  # type: ignore[arg-type]
                    with self.assertRaises(ValidationError):
                        Settings.from_dict(legacy | {'borderless_geometry': value})
                    path.write_text(json.dumps(legacy | {'borderless_geometry': value}))
                    with self.assertRaises(ConfigError):
                        store.load()

    def test_separator_legacy_round_trip_and_validation(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        self.assertEqual(Settings.from_dict(legacy).separators, ())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            self.assertEqual(store.load().separators, ())
            settings = Settings(separators=(14, 0, 14))
            store.save(settings)
            self.assertEqual(json.loads(path.read_text())['separators'], [14, 0, 14])
            self.assertEqual(store.load(), settings)
            for invalid in (None, {}, '1', 1, [True], [-1], [1.0], ['1'], [None]):
                with self.subTest(invalid=invalid):
                    path.write_text(json.dumps(legacy | {'separators': invalid}))
                    original = path.read_bytes()
                    with self.assertRaises(ConfigError):
                        store.load()
                    with self.assertRaises(ConfigError):
                        store.save(Settings())
                    self.assertEqual(path.read_bytes(), original)
        for invalid in (None, '1', [False], [-1], [1.0]):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                Settings(separators=json.loads(json.dumps(invalid)))
        with self.assertRaises(ValidationError):
            Settings.from_dict(legacy | {'separators': (1,)})

    def test_channel_flags_legacy_defaults_and_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            legacy = {'fullscreen': True, 'last_channel': 1, 'channels': [
                {'number': 1, 'name': 'One', 'type': 'file', 'source': '/one'},
                {'number': 2, 'name': 'Two', 'type': 'file', 'source': '/two', 'locked': True},
                {'number': 3, 'name': 'Three', 'type': 'file', 'source': '/three', 'active': False}]}
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            settings = store.load()
            self.assertEqual([(c.locked, c.active) for c in settings.channels],
                             [(False, True), (True, True), (False, False)])
            store.save(settings)
            self.assertEqual(store.load(), settings)
            self.assertEqual([(c['locked'], c['active']) for c in json.loads(path.read_text())['channels']],
                             [(False, True), (True, True), (False, False)])

    def test_channel_flags_require_booleans_and_reject_unknown_fields(self):
        base = {'number': 1, 'name': 'One', 'type': 'file', 'source': '/one'}
        for extra in ({'locked': 1}, {'active': None}, {'active': 'false'}, {'unknown': True}):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                Settings.from_dict({'fullscreen': True, 'last_channel': None,
                                    'channels': [base | extra]})

    def test_offline_metadata_defaults_round_trip_and_identity(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': [
            {'number': 1, 'name': 'One', 'type': 'file', 'source': '/one'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            original = store.load().channels[0]
            self.assertEqual((original.offline_count, original.offline_last_date), (0, None))
            self.assertEqual(store.load().auto_remove_after, 0)
            updated = Channel(1, 'One', 'file', '/one', offline_count=3, offline_last_date='2024-02-29')
            self.assertEqual(original, updated)
            self.assertEqual(hash(original), hash(updated))
            self.assertEqual({original: 'session'}[updated], 'session')
            store.save(Settings(channels=(updated,), auto_remove_after=2147483647))
            data = json.loads(path.read_text())
            self.assertEqual(data['auto_remove_after'], 2147483647)
            self.assertEqual(data['channels'][0]['offline_count'], 3)
            self.assertEqual(data['channels'][0]['offline_last_date'], '2024-02-29')
            loaded = store.load()
            self.assertEqual((loaded.channels[0].offline_count, loaded.channels[0].offline_last_date),
                             (3, '2024-02-29'))
            self.assertEqual(loaded.auto_remove_after, 2147483647)

    def test_offline_metadata_strict_validation(self):
        base = {'number': 1, 'name': 'One', 'type': 'file', 'source': '/one'}
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': [base]}
        invalid = {'offline_count': (True, False, -1, 1.0, '1', None),
                   'offline_last_date': (True, 1, '', '2024-2-29', '20240229', '2023-02-29',
                                         '2024-04-31', '0000-01-01', '2024-01-01\n', '２０２４-01-01')}
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValidationError):
                        Channel(**(base | {field: value}))
                    with self.assertRaises(ValidationError):
                        Settings.from_dict(legacy | {'channels': [base | {field: value}]})
        for value in (True, False, -1, 2147483648, 1.0, '1', None):
            with self.subTest(auto_remove_after=value):
                with self.assertRaises(ValidationError):
                    Settings(auto_remove_after=value)  # type: ignore[arg-type]
                with self.assertRaises(ValidationError):
                    Settings.from_dict(legacy | {'auto_remove_after': value})
        for value in (0, 1, 2147483647):
            self.assertEqual(Settings.from_dict(legacy | {'auto_remove_after': value}).auto_remove_after, value)
        for value in (None, '0001-01-01', '9999-12-31', '2024-02-29'):
            self.assertEqual(Channel(**base, offline_last_date=value).offline_last_date, value)

    def test_offline_check_interval_defaults_validation_and_round_trip(self):
        legacy = {'fullscreen': True, 'last_channel': None, 'channels': []}
        self.assertEqual(Settings().offline_check_interval_days, 3)
        self.assertEqual(Settings.from_dict(legacy).offline_check_interval_days, 0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(legacy))
            store = ConfigStore(path)
            self.assertEqual(store.load().offline_check_interval_days, 0)
            for value in (0, 1, 2147483647):
                with self.subTest(value=value):
                    store.save(Settings(offline_check_interval_days=value))
                    self.assertEqual(json.loads(path.read_text())['offline_check_interval_days'], value)
                    self.assertEqual(store.load().offline_check_interval_days, value)
            for value in (True, False, -1, 2147483648, 1.0, '1', None):
                with self.subTest(value=value):
                    with self.assertRaises(ValidationError):
                        Settings(offline_check_interval_days=value)  # type: ignore[arg-type]
                    path.write_text(json.dumps(legacy | {'offline_check_interval_days': value}))
                    original = path.read_bytes()
                    with self.assertRaises(ConfigError):
                        store.load()
                    with self.assertRaises(ConfigError):
                        store.save(Settings())
                    self.assertEqual(path.read_bytes(), original)

    def test_bad_files_preserved_on_load_and_save(self):
        bad_values = ['{', '{"fullscreen": true, "fullscreen": false}',
                      json.dumps({'fullscreen': True, 'last_channel': None, 'channels': [
                          {'number': -1, 'name': 'bad', 'type': 'url', 'source': 'x'}]}),
                      '[]', '\udcff']
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            for value in bad_values:
                original = value.encode('utf-8', errors='surrogateescape')
                path.write_bytes(original)
                with self.subTest(value=repr(value)):
                    with self.assertRaises(ConfigError):
                        ConfigStore(path).load()
                    with self.assertRaises(ConfigError):
                        ConfigStore(path).save(Settings())
                    self.assertEqual(path.read_bytes(), original)
            path.unlink()
            ConfigStore(path).save(Settings())

    def test_io_errors_preserve_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            store = ConfigStore(path)
            store.save(Settings())
            original = path.read_bytes()
            with patch('channels.config.os.replace', side_effect=PermissionError('denied')), self.assertRaises(ConfigError):
                store.save(Settings(fullscreen=False))
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).glob('*.tmp')), [])
            with patch('pathlib.Path.open', side_effect=PermissionError('denied')):
                with self.assertRaises(ConfigError):
                    store.load()
                with self.assertRaises(ConfigError):
                    store.save(Settings())


if __name__ == '__main__':
    unittest.main()
