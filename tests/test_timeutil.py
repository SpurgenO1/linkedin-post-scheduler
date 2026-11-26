import unittest
from datetime import datetime, timedelta

from linkedin_scheduler.timeutil import UTC, from_db, parse_when, to_db

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


class ParseWhenTests(unittest.TestCase):
    def test_relative_offsets(self):
        cases = {
            "+2h": timedelta(hours=2),
            "+30m": timedelta(minutes=30),
            "+1d": timedelta(days=1),
            "+90m": timedelta(minutes=90),
            "+1d2h30m": timedelta(days=1, hours=2, minutes=30),
            " +2H ": timedelta(hours=2),
        }
        for raw, delta in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_when(raw, now=NOW), NOW + delta)

    def test_absolute_naive_is_local_time(self):
        expected = datetime(2026, 11, 27, 9, 30).astimezone().astimezone(UTC)
        self.assertEqual(parse_when("2026-11-27 09:30", now=NOW), expected)

    def test_absolute_with_explicit_offset(self):
        self.assertEqual(
            parse_when("2026-11-27T09:30+05:30", now=NOW),
            datetime(2026, 11, 27, 4, 0, tzinfo=UTC),
        )

    def test_result_is_utc(self):
        self.assertEqual(parse_when("2026-11-27 09:30", now=NOW).tzinfo, UTC)

    def test_past_absolute_rejected(self):
        with self.assertRaisesRegex(ValueError, "in the past"):
            parse_when("2026-11-24 09:30+00:00", now=NOW)

    def test_garbage_rejected(self):
        for raw in ("tomorrow", "+2x", "+", "2h", "+h", "27/11/2026"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_when(raw, now=NOW)


class DbFormatTests(unittest.TestCase):
    def test_roundtrip(self):
        self.assertEqual(from_db(to_db(NOW)), NOW)

    def test_sorts_lexicographically(self):
        a, b = to_db(NOW), to_db(NOW + timedelta(seconds=1))
        self.assertLess(a, b)

    def test_naive_refused(self):
        with self.assertRaises(ValueError):
            to_db(datetime(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
