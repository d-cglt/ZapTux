import json
import random
import unittest
from fractions import Fraction

from virtual_tv.discovery import Media
from virtual_tv.session import (
    INACTIVITY_SECONDS,
    LocalDirectoryRecovery,
    Position,
    Session,
)


class ScriptedRandom:
    def __init__(self, indices, offsets, order=None):
        self.indices = iter(indices)
        self.offsets = iter(offsets)
        self.order = order
        self.shuffles = 0

    def randrange(self, stop):
        value = next(self.indices)
        assert 0 <= value < stop
        return value

    def random(self):
        return next(self.offsets)

    def shuffle(self, values):
        self.shuffles += 1
        values[:] = self.order


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.media = (Media('a', 'A', 10), Media('b', 'B', 20), Media('a', 'A', 10))

    def test_original_order_random_occurrence_offset_and_boundaries(self):
        session = Session(self.media, rng=ScriptedRandom([2], [0.5]))
        self.assertEqual(session.arrive(100), Position(self.media[2], 2, Fraction(5)))
        self.assertEqual(session.position(105), Position(self.media[0], 0, Fraction(0)))
        self.assertEqual(session.position(115), Position(self.media[1], 1, Fraction(0)))
        self.assertEqual(session.position(135), Position(self.media[2], 2, Fraction(0)))
        self.assertEqual(session.position(145), Position(self.media[0], 0, Fraction(0)))

    def test_shuffle_fixed_across_cycles_and_away(self):
        rng = ScriptedRandom([1], [0], [2, 0, 1])
        session = Session(self.media, shuffle=True, rng=rng)
        self.assertEqual(session.arrive(0).index, 1)
        session.depart(1)
        self.assertEqual(session.position(20).index, 2)
        self.assertEqual(session.arrive(30).index, 0)
        self.assertEqual(session.position(40).index, 1)
        self.assertEqual(session.position(80).index, 1)
        self.assertEqual(rng.shuffles, 1)

    def test_expiry_uses_last_departure_at_exact_threshold(self):
        rng = ScriptedRandom([0, 1], [0, 0.5])
        session = Session(self.media, rng=rng)
        session.arrive(0)
        session.depart(10)
        self.assertEqual(session.arrive(10 + INACTIVITY_SECONDS - 1).index, 0)
        session.depart(10 + INACTIVITY_SECONDS)
        result = session.arrive(10 + 2 * INACTIVITY_SECONDS)
        self.assertEqual(result, Position(self.media[1], 1, Fraction(10)))

    def test_watching_for_over_three_hours_does_not_expire(self):
        session = Session(self.media, rng=ScriptedRandom([0], [0]))
        session.arrive(0)
        self.assertEqual(session.arrive(INACTIVITY_SECONDS * 2), Position(self.media[0], 0, Fraction(0)))
        session.depart(INACTIVITY_SECONDS * 2 + 1)
        self.assertEqual(session.arrive(INACTIVITY_SECONDS * 2 + 2).offset, 2)

    def test_independent_channels_and_injected_clock(self):
        now = [0]
        one = Session(self.media, rng=ScriptedRandom([0], [0]), clock=lambda: now[0])
        two = Session(self.media, rng=ScriptedRandom([1], [0]), clock=lambda: now[0])
        one.arrive()
        two.arrive()
        one.depart()
        now[0] = 15
        self.assertEqual(one.arrive().index, 1)
        self.assertEqual(two.position(), Position(self.media[1], 1, Fraction(15)))

    def test_seeded_randomness_and_fractional_duration(self):
        media = (Media('a', 'A', json.loads('0.125', parse_float=Fraction)), Media('b', 'B', 1))
        first = Session(media, shuffle=True, rng=random.Random(44))
        second = Session(media, shuffle=True, rng=random.Random(44))
        for now in (0, Fraction(1, 3), 10, 100):
            self.assertEqual(first.arrive(now), second.arrive(now))

    def test_explicit_anchor_preserves_duplicate_occurrence_and_shuffle(self):
        rng = ScriptedRandom([], [], [2, 0, 1])
        session = Session(self.media, shuffle=True, rng=rng)
        self.assertEqual(session.arrive(100, anchor=(2, 5)), Position(self.media[2], 2, Fraction(5)))
        self.assertEqual(session.position(105), Position(self.media[0], 0, Fraction(0)))
        self.assertEqual(rng.shuffles, 1)
        with self.assertRaises(ValueError):
            session.arrive(105, anchor=(0, 0))
        for anchor in ((3, 0), (0, 10), (True, 0)):
            with self.subTest(anchor=anchor), self.assertRaises(ValueError):
                Session(self.media).arrive(0, anchor=anchor)

    def test_invalid_inputs_and_transitions(self):
        for media in ((), (Media('a', 'A', 0),), (Media('a', 'A', float('nan')),), ('a',)):
            with self.subTest(media=media), self.assertRaises((ValueError, TypeError)):
                Session(media)
        with self.assertRaises(TypeError):
            Session(self.media, shuffle=json.loads('1'))
        session = Session(self.media, rng=ScriptedRandom([0], [0]))
        with self.assertRaises(RuntimeError):
            session.position(0)
        with self.assertRaises(RuntimeError):
            session.depart(0)
        session.arrive(1)
        with self.assertRaises(ValueError):
            session.depart(0)
        session.depart(2)
        with self.assertRaises(RuntimeError):
            session.depart(3)
        with self.assertRaises(ValueError):
            session.arrive(1)
        with self.assertRaises(ValueError):
            Session(self.media, rng=ScriptedRandom([0], [1])).arrive(0)


class LocalDirectoryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.media = tuple(Media(name, name, 10) for name in ('a', 'b', 'c'))
        self.session = Session(self.media)
        self.session.arrive(0, anchor=(0, 3))
        self.recovery = LocalDirectoryRecovery(self.session)

    def test_refresh_preserves_current_and_defers_additions(self):
        added = Media('d', 'd', 10)
        result = self.recovery.refresh((self.media[0], self.media[2], added), 2)
        self.assertEqual(result, Position(self.media[0], 0, Fraction(5)))
        self.assertEqual(self.session.position(7).index, 2)
        self.assertEqual(self.session.position(17).index, 0)

    def test_missing_current_skips_in_fixed_shuffled_order(self):
        session = Session(self.media, shuffle=True, rng=ScriptedRandom([], [], [2, 0, 1]))
        session.arrive(0, anchor=(0, 5))
        recovery = LocalDirectoryRecovery(session)
        self.assertEqual(recovery.refresh((self.media[1], self.media[2]), 1),
                         Position(self.media[1], 1, Fraction(0)))
        self.assertEqual(session.position(11).index, 2)

    def test_restriction_cycles_only_advance_on_wrap(self):
        session = Session(self.media)
        session.arrive(0, anchor=(0, 0))
        recovery = LocalDirectoryRecovery(session)
        result = recovery.refresh((self.media[1], self.media[2]), 31)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual((result.index, result.offset, result.cycle), (1, 0, 1))
        result = recovery.refresh((self.media[1],), 41)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual((result.index, result.offset, result.cycle), (1, 0, 2))
        self.assertEqual((session.position(51).index, session.position(51).cycle), (1, 3))

    def test_failures_skip_sources_and_offline_only_on_third_attempt(self):
        result = self.recovery.failed(1, source='a')
        self.assertEqual(result, Position(self.media[1], 1, Fraction(0)))
        self.assertFalse(self.recovery.offline)
        result = self.recovery.failed(2, source='b')
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.index, 2)
        self.assertFalse(self.recovery.offline)
        self.assertIsNone(self.recovery.failed(3, source='c'))
        self.assertTrue(self.recovery.offline)

    def test_empty_snapshot_needs_three_attempts_and_success_resets_count(self):
        self.assertIsNone(self.recovery.refresh((), 1))
        self.assertIsNone(self.recovery.failed(2))
        self.recovery.succeeded()
        for now in (3, 4):
            self.assertIsNone(self.recovery.failed(now))
            self.assertFalse(self.recovery.offline)
        self.assertIsNone(self.recovery.failed(5))
        self.assertTrue(self.recovery.offline)

    def test_duplicate_sources_are_all_skipped(self):
        media = (self.media[0], self.media[1], self.media[0])
        session = Session(media)
        session.arrive(0, anchor=(2, 1))
        recovery = LocalDirectoryRecovery(session)
        result = recovery.failed(1, source='a')
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.index, 1)
        self.assertEqual(session.position(11).index, 1)


if __name__ == '__main__':
    unittest.main()
