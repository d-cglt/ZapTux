import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from typing import cast

from timeline import EPOCH, SHUFFLE_ALGORITHM, Entry, Timeline


class TimelineTests(unittest.TestCase):
    def test_shuffle_golden_vectors(self):
        timeline = Timeline([Entry(i, 1) for i in range(8)], 'station α', shuffle=True)
        self.assertEqual(SHUFFLE_ALGORITHM, 'sha256-rank-v1')
        self.assertEqual(timeline.order(-1), (1, 0, 2, 4, 5, 7, 3, 6))
        self.assertEqual(timeline.order(0), (5, 2, 3, 1, 0, 7, 4, 6))
        self.assertEqual(timeline.order(1), (2, 1, 7, 4, 6, 5, 0, 3))
        self.assertEqual(timeline.order(123), (1, 6, 0, 4, 3, 2, 7, 5))
        self.assertNotEqual(timeline.order(0), Timeline(timeline.entries, 'other', shuffle=True).order(0))

    def test_boundaries_and_negative_cycles(self):
        timeline = Timeline([Entry('a', 2), Entry('b', 3), Entry('c', 5)], 'seed', shuffle=True)
        for cycle in (-2, -1, 0, 1, 2):
            elapsed = cycle * timeline.duration
            for index in timeline.order(cycle):
                entry = timeline.entries[index]
                position = timeline.at(elapsed)
                self.assertEqual((position.index, position.cycle, position.offset), (index, cycle, 0))
                self.assertEqual(timeline.at(elapsed + entry.duration - Fraction(1, 1000)).index, index)
                elapsed += entry.duration
            self.assertEqual(timeline.at(elapsed).cycle, cycle + 1)
            self.assertEqual(timeline.at(elapsed).offset, 0)

    def test_exact_fractions_and_datetime(self):
        timeline = Timeline([Entry('x', Decimal('0.1')), Entry('y', Fraction(1, 5))], '', shuffle=True)
        self.assertEqual(timeline.duration, Fraction(3, 10))
        self.assertEqual(timeline.at(Fraction(3, 10)).cycle, 1)
        self.assertEqual(timeline.at(EPOCH), timeline.at(0))
        self.assertEqual(timeline.at(EPOCH - timedelta(microseconds=1)), timeline.at(Fraction(-1, 1000000)))
        self.assertEqual(timeline.at(datetime(2026, 1, 1, 1, tzinfo=timezone(timedelta(hours=1)))), timeline.at(0))
        with self.assertRaises(ValueError):
            timeline.at(datetime(2026, 1, 1))

    def test_duplicates_and_single_entry(self):
        entry = Entry('same', 2)
        timeline = Timeline([entry, entry, Entry('same', 2)], 'duplicates', shuffle=True)
        self.assertEqual(sorted(timeline.order(0)), [0, 1, 2])
        self.assertEqual({timeline.at(i * 2).index for i in range(3)}, {0, 1, 2})
        single = Timeline([entry], 'single', shuffle=True)
        self.assertEqual((single.at(-1).cycle, single.at(-1).offset), (-1, 1))
        self.assertEqual(single.at(2).index, 0)

    def test_sequential_default_and_explicit_false(self):
        entries = [Entry('a', 2), Entry('a', 3), Entry('b', 5)]
        for timeline in (Timeline(entries, 'seed'), Timeline(entries, 'other', shuffle=False)):
            for cycle in (-1, 0, 1):
                self.assertEqual(timeline.order(cycle), (0, 1, 2))
                start = cycle * 10
                for offset, index in ((0, 0), (2, 1), (5, 2)):
                    position = timeline.at(start + offset)
                    self.assertEqual((position.index, position.cycle, position.offset), (index, cycle, 0))
                self.assertEqual(timeline.at(start + 10).index, 0)

    def test_validation(self):
        for duration in (0, -1, float('inf'), float('-inf'), float('nan'), Decimal('NaN')):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                Entry('x', duration)
        for duration in (True, '1', None):
            with self.subTest(duration=duration), self.assertRaises(TypeError):
                Entry('x', duration)
        for entries in ([], [object()]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                Timeline(entries, 'x')
        with self.assertRaises(TypeError):
            Timeline([Entry('x', 1)], 3)
        for shuffle in (0, 1, None, 'yes'):
            with self.subTest(shuffle=shuffle), self.assertRaises(TypeError):
                Timeline([Entry('x', 1)], 'x', shuffle=cast(bool, shuffle))
        timeline = Timeline([Entry('x', 1)], 'x', shuffle=True)
        for value in (float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                timeline.at(value)
        for value in (True, '1'):
            with self.subTest(value=value), self.assertRaises(TypeError):
                timeline.at(value)
        with self.assertRaises(TypeError):
            timeline.order(True)



if __name__ == "__main__":
    unittest.main()
