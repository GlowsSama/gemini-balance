import unittest
from datetime import datetime, timedelta, timezone

from app.database.datetime_utils import as_utc_naive, utc_now_naive


class DatabaseDatetimeTest(unittest.TestCase):
    def test_utc_now_naive_has_no_timezone(self):
        value = utc_now_naive()

        self.assertIsNone(value.tzinfo)
        self.assertLess(abs(value - datetime.utcnow()), timedelta(seconds=2))

    def test_aware_datetime_is_normalized_to_utc(self):
        source = datetime(2026, 12, 10, 14, 30, tzinfo=timezone(timedelta(hours=8)))

        value = as_utc_naive(source)

        self.assertEqual(value, datetime(2026, 12, 10, 6, 30))
        self.assertIsNone(value.tzinfo)

    def test_naive_datetime_is_preserved(self):
        source = datetime(2026, 12, 10, 6, 30)

        self.assertEqual(as_utc_naive(source), source)
        self.assertIsNone(as_utc_naive(None))


if __name__ == "__main__":
    unittest.main()
