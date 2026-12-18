import unittest

from mpv_handoff.live_race import Attempt, LiveRace


class LiveRaceTests(unittest.TestCase):
    def test_either_candidate_can_win_first(self):
        for winner in LiveRace.CANDIDATES:
            with self.subTest(winner=winner):
                race = LiveRace()
                direct = race.start('direct')
                streamlink = race.start('streamlink')
                attempts = {'direct': direct, 'streamlink': streamlink}
                self.assertTrue(race.ready(attempts[winner]))
                self.assertIs(race.winner, attempts[winner])
                self.assertEqual(race.state, 'won')
                self.assertFalse(race.ready(attempts['streamlink' if winner == 'direct' else 'direct']))
                self.assertFalse(race.fail(attempts[winner], 1))
                self.assertIsNone(race.start(winner))

    def test_one_failure_does_not_prevent_other_winning(self):
        for failed in LiveRace.CANDIDATES:
            with self.subTest(failed=failed):
                race = LiveRace()
                attempts = {name: race.start(name) for name in race.CANDIDATES}
                self.assertTrue(race.fail(attempts[failed], 10))
                self.assertEqual(race.state, 'active')
                self.assertFalse(race.ready(attempts[failed]))
                other = next(name for name in race.CANDIDATES if name != failed)
                self.assertTrue(race.ready(attempts[other]))

    def test_five_rounds_four_delays_and_bounded_starts(self):
        race = LiveRace()
        now = 0
        delays = 0
        for number in range(1, 6):
            self.assertEqual(race.round, number)
            for name in race.CANDIDATES:
                attempt = race.start(name)
                assert attempt is not None
                self.assertEqual((attempt.round, attempt.candidate), (number, name))
                self.assertIsNone(race.start(name))
                self.assertTrue(race.fail(attempt, now))
                self.assertIsNone(race.start(name))
            if number < 5:
                delays += 1
                self.assertEqual(race.state, 'waiting')
                self.assertEqual(race.retry_at, now + 3)
                self.assertFalse(race.advance(now + 2.999))
                self.assertIsNone(race.start('direct'))
                now += 3
                self.assertTrue(race.advance(now))
            else:
                self.assertEqual(race.state, 'exhausted')
                self.assertIsNone(race.retry_at)
                self.assertFalse(race.advance(now + 100))
                self.assertIsNone(race.start('streamlink'))
        self.assertEqual(delays, 4)

    def test_capacity_delayed_start_is_independent(self):
        race = LiveRace()
        first = race.start('direct')
        self.assertTrue(race.fail(first, 1))
        self.assertFalse(race.advance(100))
        self.assertEqual(race.state, 'active')
        second = race.start('streamlink')
        self.assertTrue(race.fail(second, 100))
        self.assertEqual(race.retry_at, 103)
        self.assertFalse(race.advance(102.9))
        self.assertTrue(race.advance(103))

    def test_stale_duplicate_and_foreign_events(self):
        race = LiveRace()
        direct = race.start('direct')
        streamlink = race.start('streamlink')
        self.assertFalse(race.ready(Attempt(1, 'direct')))
        self.assertFalse(race.ready(LiveRace().start('direct')))
        self.assertTrue(race.fail(direct, 0))
        self.assertFalse(race.fail(direct, 0))
        self.assertTrue(race.fail(streamlink, 0))
        self.assertFalse(race.ready(streamlink))
        self.assertTrue(race.advance(3))
        new_direct = race.start('direct')
        self.assertFalse(race.ready(direct))
        self.assertFalse(race.fail(streamlink, 4))
        self.assertTrue(race.ready(new_direct))

    def test_cancel_active_and_waiting(self):
        for waiting in (False, True):
            with self.subTest(waiting=waiting):
                race = LiveRace()
                direct = race.start('direct')
                streamlink = race.start('streamlink')
                if waiting:
                    race.fail(direct, 0)
                    race.fail(streamlink, 0)
                self.assertTrue(race.cancel())
                self.assertFalse(race.cancel())
                self.assertFalse(race.ready(direct))
                self.assertFalse(race.ready(streamlink))
                self.assertFalse(race.fail(direct, 10))
                self.assertFalse(race.advance(10))
                self.assertIsNone(race.start('direct'))
                self.assertIsNone(race.winner)
                self.assertIsNone(race.retry_at)
                self.assertEqual(race.state, 'cancelled')

    def test_time_validation_and_unknown_candidate(self):
        race = LiveRace()
        with self.assertRaises(ValueError):
            race.start('other')
        first = race.start('direct')
        second = race.start('streamlink')
        with self.assertRaises(ValueError):
            race.fail(first, float('nan'))
        self.assertTrue(race.fail(first, 10))
        with self.assertRaises(ValueError):
            race.fail(second, 9)
        self.assertTrue(race.fail(second, 10))
        with self.assertRaises(ValueError):
            race.advance(float('inf'))
        with self.assertRaises(ValueError):
            race.advance(9)
        self.assertTrue(race.advance(13))


if __name__ == '__main__':
    unittest.main()
