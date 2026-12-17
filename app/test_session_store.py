"""Restart snapshots preserve schedules, but never trust cache contents."""

import copy
import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from app.session_store import key, load, restore, save, snapshot
from app.youtube_session_worker import ResolvedItems, YouTubeSessionCursor
from channels import Channel
from virtual_tv.discovery import Media
from virtual_tv.incremental_session import IncrementalSession
from virtual_tv.session import LocalDirectoryRecovery, Session


class YouTubeSession(IncrementalSession):
    def __init__(self, first, offset, anchor_time, cursor):
        super().__init__(first, offset, anchor_time)
        self.anchor_time = anchor_time
        self.cursor = cursor


class SessionStoreTests(unittest.TestCase):
    def test_folder_restart_order_progress_and_expiry(self):
        channel = Channel(1, 'Folder', 'directory', '/videos', shuffle=True)
        session = Session((Media('/videos/a', 'a', 10), Media('/videos/b', 'b', 20)), shuffle=True)
        session.arrive(100, anchor=(0, 3))
        session.depart(110)
        data = snapshot({channel: session}, 120, 1000)
        resumed = restore(data, [channel], 50, 1020, YouTubeSession)[channel]
        self.assertEqual(resumed._order, session._order)
        self.assertEqual(resumed.arrive(50), session.position(140))
        self.assertNotIn(channel, restore(data, [channel], 50, 11790, YouTubeSession))
        self.assertNotIn(channel, restore(data, [channel], 50, 999, YouTubeSession))

    def test_restricted_folder_roundtrip_preserves_cycles_and_duration(self):
        channel = Channel(1, 'Folder', 'directory', '/videos')
        media = tuple(Media('/videos/' + name, name, duration)
                      for name, duration in (('a', 10), ('b', 20), ('c', 30)))
        session = Session(media)
        session.arrive(100, anchor=(0, 0))
        recovery = LocalDirectoryRecovery(session)
        recovery.refresh((media[0], media[2]), 232)
        self.assertGreaterEqual(session._anchor_position, session._duration)
        data = snapshot({channel: session}, 235, 1000)
        resumed = restore(data, [channel], 50, 1007, YouTubeSession)[channel]
        expected = session.position(242)
        actual = resumed.arrive(50)
        self.assertEqual(resumed._duration, 40)
        self.assertEqual((actual.index, actual.offset, actual.cycle),
                         (expected.index, expected.offset, expected.cycle))
        expected = session.position(282)
        actual = resumed.position(90)
        self.assertEqual((actual.index, actual.offset, actual.cycle),
                         (expected.index, expected.offset, expected.cycle))

    def test_folder_subset_validation_and_all_media_paths_checked(self):
        channel = Channel(1, 'Folder', 'directory', '/videos')
        session = Session((Media('/videos/a', 'a', 10), Media('/videos/b', 'b', 20)))
        session.arrive(0, anchor=(0, 0))
        data = snapshot({channel: session}, 1, 100)
        for order in ([], [0, 0], [-1], [2], [True], [0, 1, 0], '0'):
            with self.subTest(order=order):
                invalid = copy.deepcopy(data)
                invalid['entries'][key(channel)]['order'] = order
                self.assertEqual(restore(invalid, [channel], 1, 100, YouTubeSession), {})
        invalid = copy.deepcopy(data)
        invalid['entries'][key(channel)]['order'] = [0]
        invalid['entries'][key(channel)]['media'][1]['source'] = '/etc/passwd'
        self.assertEqual(restore(invalid, [channel], 1, 100, YouTubeSession), {})
        for position in (-1, float('inf'), float('nan'), True):
            invalid = copy.deepcopy(data)
            invalid['entries'][key(channel)]['position'] = position
            self.assertEqual(restore(invalid, [channel], 1, 100, YouTubeSession), {})

    def test_offline_metadata_preserves_legacy_key_and_restores_session(self):
        channel = Channel(1, 'Folder', 'directory', '/videos')
        old_identity = asdict(channel)
        del old_identity['offline_count']
        del old_identity['offline_last_date']
        old_key = hashlib.sha256(json.dumps(old_identity, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
        updated = replace(channel, offline_count=4, offline_last_date='2024-02-29')
        self.assertEqual(key(channel), old_key)
        self.assertEqual(key(updated), old_key)
        self.assertNotEqual(key(replace(channel, name='Changed')), old_key)
        session = Session((Media('/videos/a', 'a', 10),))
        session.arrive(1)
        data = snapshot({channel: session}, 2, 100)
        self.assertIn(old_key, data['entries'])
        self.assertIn(updated, restore(data, [updated], 3, 101, YouTubeSession))

    def test_youtube_roundtrip_cursor_and_cache(self):
        channel = Channel(2, 'YT', 'url', 'https://youtube.com/playlist?list=x')
        a = Media('https://www.youtube.com/watch?v=a', 'a', 100, 1)
        b = Media('https://www.youtube.com/watch?v=b', 'b', 200, 2)
        cursor = YouTubeSessionCursor(2, (2, 1), 1, ResolvedItems(((1, a), (2, b))), 290)
        session = YouTubeSession(a, 10, 100, cursor)
        session.append((b,))
        data = snapshot({channel: session}, 120, 1000)
        restored = restore(data, [channel], 500, 1010, YouTubeSession)[channel]
        self.assertEqual(restored.cursor, cursor)
        self.assertEqual(restored.arrive(500), session.position(130))
        data['entries'][key(channel)]['order'] = [1, 1]
        self.assertEqual(restore(data, [channel], 500, 1010, YouTubeSession), {})

    def test_youtube_subset_cursor_roundtrip_and_validation(self):
        channel = Channel(2, 'YT', 'url', 'https://youtube.com/playlist?list=x')
        a = Media('https://www.youtube.com/watch?v=a', 'a', 100, 4)
        b = Media('https://www.youtube.com/watch?v=b', 'b', 200, 2)
        cursor = YouTubeSessionCursor(5, (4, 2), 1, ResolvedItems(((4, a), (2, b))), 290)
        session = YouTubeSession(a, 10, 100, cursor)
        session.append((b,))
        data = snapshot({channel: session}, 120, 1000)
        restored = restore(data, [channel], 500, 1010, YouTubeSession)[channel]
        self.assertEqual(restored.cursor, cursor)
        self.assertEqual(restored.arrive(500), session.position(130))
        for order, next_position in (([], 0), ([4, 4], 0), ([0], 0), ([6], 0),
                                     ([True], 0), ([4, 2], 2), ([4], -1), ([4], True)):
            with self.subTest(order=order, next_position=next_position):
                invalid = copy.deepcopy(data)
                invalid['entries'][key(channel)].update(order=order, next=next_position)
                self.assertEqual(restore(invalid, [channel], 500, 1010, YouTubeSession), {})
        invalid = copy.deepcopy(data)
        invalid['entries'][key(channel)]['resolved'][0][1]['source'] = 'https://example.com/'
        self.assertEqual(restore(invalid, [channel], 500, 1010, YouTubeSession), {})

    def test_unsafe_and_corrupt_data_are_ignored(self):
        channel = Channel(1, 'Folder', 'directory', '/videos')
        session = Session((Media('/videos/a', 'a', 10),))
        session.arrive(1)
        data = snapshot({channel: session}, 2, 100)
        data['entries'][key(channel)]['media'][0]['source'] = '/etc/passwd'
        self.assertEqual(restore(data, [channel], 3, 101, YouTubeSession), {})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'private' / 'sessions.json'
            save(path, data)
            self.assertEqual(load(path), data)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text('{broken')
            self.assertIsNone(load(path))


if __name__ == '__main__':
    unittest.main()
