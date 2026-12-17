import json
import unittest

from channels import ValidationError
from setup_ui.list_format import parse_list, serialize_list


class ListFormatTests(unittest.TestCase):
    def test_native_round_trip_and_flags(self):
        channels = [
            {"number": 9, "name": "Télé", "type": "url", "source": "https://example.test/a", "locked": True, "active": False},
            {"number": 2, "name": "Local", "type": "playlist", "source": "/tmp/a"},
        ]
        text = serialize_list(channels, [2, 2, 9])
        data = json.loads(text)
        self.assertEqual((data["format"], data["version"]), ("zaptux-channel-list", 1))
        result = parse_list(text)
        self.assertEqual([c["number"] for c in result["channels"]], [2, 9])
        self.assertEqual(result["separators"], [2, 2, 9])
        self.assertEqual((result["channels"][1]["locked"], result["channels"][1]["active"]), (True, False))
        self.assertEqual((result["channels"][0]["locked"], result["channels"][0]["active"]), (False, True))
        self.assertEqual(parse_list(serialize_list(**result)), result)

    def test_offline_history_imported_but_not_exported(self):
        channel = {"number": 1, "name": "News", "type": "url", "source": "https://example.test",
                   "offline_count": 4, "offline_last_date": "2026-01-02"}
        native = {"format": "zaptux-channel-list", "version": 1, "channels": [channel], "separators": []}
        parsed = parse_list(json.dumps(native))
        self.assertEqual(parsed["channels"][0]["offline_count"], 4)
        self.assertEqual(parsed["channels"][0]["offline_last_date"], "2026-01-02")
        exported = json.loads(serialize_list(**parsed))["channels"][0]
        self.assertNotIn("offline_count", exported)
        self.assertNotIn("offline_last_date", exported)
        self.assertEqual(parsed["channels"][0]["offline_count"], 4)
        self.assertEqual(parse_list(json.dumps(native | {"channels": [exported]}))["channels"][0]["offline_count"], 0)

    def test_invalid_native(self):
        base = {"format": "zaptux-channel-list", "version": 1, "channels": [], "separators": []}
        invalid = [base | {"version": True}, base | {"version": 2}, base | {"format": "other"},
                   base | {"separators": [True]}, base | {"channels": {}}, base | {"extra": 1},
                   base | {"channels": [{"number": 1, "name": "x", "type": "file", "source": "x", "locked": 1}]},
                   base | {"channels": [{"number": 1, "name": "x", "type": "file", "source": "x"}] * 2}]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValidationError):
                parse_list(json.dumps(item), allow_m3u=True)
        for text in ('{"format": 1, "format": 2}', '{', '[]', '', None):
            with self.subTest(text=text), self.assertRaises(ValidationError):
                parse_list(text, allow_m3u=True)
        with self.assertRaises(ValidationError):
            serialize_list([], [-1])

    def test_m3u_opt_in_and_sources(self):
        text = '\ufeff#EXTM3U x-tvg-url="ignored"\n#EXTINF:-1 tvg-name="A,B" group-title="Group", First, HD\nhttps://example.test/a\n#EXTVLCOPT:http-user-agent=x\n#EXTINF:0,Second\nhttps://example.test/a\n#EXTINF:-1,Local\n../video.mp4\nC:\\Videos\\a.mp4\nfile:///tmp/x\nrtsp://example.test/live\n'
        with self.assertRaises(ValidationError):
            parse_list(text)
        result = parse_list(text, allow_m3u=True)
        self.assertEqual(result['separators'], [])
        channels = result['channels']
        self.assertEqual([c['number'] for c in channels], list(range(1, 7)))
        self.assertEqual([c['type'] for c in channels], ['url', 'url', 'file', 'file', 'file', 'url'])
        self.assertEqual([c['name'] for c in channels[:3]], ['First, HD', 'Second', 'Local'])
        self.assertEqual(channels[3]['name'], 'C:\\Videos\\a.mp4')
        self.assertEqual(channels[2]['source'], '../video.mp4')
        self.assertEqual(channels[4]['source'], '/tmp/x')
        self.assertTrue(all(not c['locked'] and c['active'] for c in channels))

    def test_m3u_invalid_and_empty_playlist(self):
        self.assertEqual(parse_list('#EXTM3U\n# comment\n', True), {'channels': [], 'separators': []})
        for text in ('#EXTINF:-1 no comma\nsource', '#EXTINF:-1,Missing\n',
                     '#EXTINF:-1,First\n#EXTINF:-1,Second\nsource',
                     '#EXTINF:-1,\n#EXTINF:-1,Second\nsource',
                     '#EXTINF -1,Name\nsource', '#EXTINF:garbage,Name\nsource',
                     '#EXTINF:,Name\nsource', '#EXTM3U\nsource\x00bad',
                     'null', 'true', '123', '"source"', '"unterminated'):
            with self.subTest(text=text), self.assertRaises(ValidationError):
                parse_list(text, True)

    def test_file_uris_and_relative_paths(self):
        result = parse_list('#EXTM3U\nfile:///tmp/a%20b%23c\nFILE://localhost/tmp/caf%C3%A9\n'
                            './relative%20literal.mp4\n../other.mp4\n', True)
        self.assertEqual([c['source'] for c in result['channels']],
                         ['/tmp/a b#c', '/tmp/café', './relative%20literal.mp4', '../other.mp4'])
        self.assertTrue(all(c['type'] == 'file' for c in result['channels']))
        for uri in ('file://remote/tmp/a', 'file:relative', 'file:///tmp/a?query',
                    'file:///tmp/a#fragment', 'file:///tmp/%ZZ', 'file:///tmp/%FF',
                    'file:///tmp/%00', 'file://user@localhost/tmp/a'):
            with self.subTest(uri=uri), self.assertRaises(ValidationError):
                parse_list('#EXTM3U\n' + uri, True)


if __name__ == '__main__':
    unittest.main()
