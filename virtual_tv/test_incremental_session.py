import unittest
from fractions import Fraction

from virtual_tv.discovery import Media
from virtual_tv.incremental_session import IncrementalSession
from virtual_tv.session import INACTIVITY_SECONDS, Position


class IncrementalSessionTests(unittest.TestCase):
    def setUp(self):
        self.a = Media('a', 'A', 10)
        self.b = Media('b', 'B', 20)

    def test_boundaries_duplicates_and_order(self):
        session = IncrementalSession(self.a, 4, 100)
        session.append([self.b, self.a, self.a])
        for now, expected in (
            (100, Position(self.a, 0, Fraction(4))),
            (106, Position(self.b, 1, Fraction(0))),
            (126, Position(self.a, 2, Fraction(0))),
            (136, Position(self.a, 3, Fraction(0))),
            (146, None),
            (200, None),
        ):
            with self.subTest(now=now):
                self.assertEqual(session.position(now), expected)
                if expected is not None:
                    position = session.position(now)
                    self.assertIsNotNone(position)
                    assert position is not None
                    self.assertEqual(position.cycle, 0)

    def test_append_after_buffer_exhaustion_preserves_anchor(self):
        session = IncrementalSession(self.a, 5, 0)
        self.assertEqual(session.coverage_seconds(8), 0)
        self.assertIsNone(session.position(8))
        session.append([self.b])
        self.assertEqual(session.position(8), Position(self.b, 1, Fraction(3)))
        self.assertEqual(session.coverage_seconds(8), 17)
        session.append([self.a])
        self.assertEqual(session.coverage_seconds(8), 27)
        self.assertIsNone(session.position(35))
        self.assertEqual(session.coverage_seconds(35), 0)

    def test_away_resumption_expiry_and_generation(self):
        session = IncrementalSession(Media('long', 'Long', 50000), 10, 0)
        self.assertEqual(session.generation, 1)
        session.depart(1)
        self.assertFalse(session.expired(1 + INACTIVITY_SECONDS - 1))
        position = session.arrive(1 + INACTIVITY_SECONDS - 1)
        self.assertIsNotNone(position)
        assert position is not None
        self.assertEqual(position.offset, 10 + INACTIVITY_SECONDS)
        self.assertEqual(session.generation, 1)
        session.depart(1 + INACTIVITY_SECONDS)
        threshold = 1 + 2 * INACTIVITY_SECONDS
        self.assertTrue(session.expired(threshold))
        with self.assertRaises(RuntimeError):
            session.arrive(threshold)
        self.assertTrue(session.expired(threshold))
        self.assertEqual(session.generation, 1)
        self.assertIsNotNone(session.position(threshold))

    def test_watching_does_not_expire_and_clock(self):
        now = [0]
        session = IncrementalSession(self.a, clock=lambda: now[0])
        now[0] = 2 * INACTIVITY_SECONDS
        self.assertFalse(session.expired())
        self.assertIsNone(session.arrive())
        session.depart()
        now[0] += 1
        self.assertFalse(session.expired())
        self.assertIsNone(session.arrive())

    def test_fractional_times_and_coverage(self):
        session = IncrementalSession(Media('a', 'A', Fraction(1, 2)), Fraction(1, 4), 0)  # type: ignore[arg-type]
        session.append([self.b])
        self.assertEqual(session.coverage_seconds(Fraction(1, 8)), Fraction(161, 8))
        self.assertEqual(session.position(Fraction(1, 4)), Position(self.b, 1, Fraction(0)))

    def test_validation_atomic_append_and_chronology(self):
        for first, offset in ((self.a, -1), (self.a, 10), (Media('x', 'X', 0), 0), ('x', 0),
                              (self.a, float('nan'))):
            with self.subTest(first=first, offset=offset), self.assertRaises((ValueError, TypeError)):
                IncrementalSession(first, offset, 0)  # type: ignore[arg-type]
        session = IncrementalSession(self.a, now=10)
        with self.assertRaises(ValueError):
            session.append([self.b, Media('bad', 'bad', -1)])
        self.assertEqual(session.coverage_seconds(10), 10)
        session.append([])
        with self.assertRaises(ValueError):
            session.position(9)
        with self.assertRaises(RuntimeError):
            session.depart(10)
            session.depart(10)
        with self.assertRaises(ValueError):
            session.expired(9)
        self.assertEqual(session.arrive(10), Position(self.a, 0, Fraction(0)))


if __name__ == '__main__':
    unittest.main()
