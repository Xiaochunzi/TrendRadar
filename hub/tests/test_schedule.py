from datetime import datetime, timezone
import unittest
from hub.schedule import next_slot,BEIJING


class ScheduleTests(unittest.TestCase):
    def check(self,at,expected):
        times=['07:00','13:00','19:00']
        self.assertEqual(datetime.fromtimestamp(next_slot(datetime.fromisoformat(at).timestamp(),times),BEIJING).isoformat(),expected)

    def test_before_morning(self):self.check('2026-12-28T06:59:59+08:00','2026-12-28T07:00:00+08:00')
    def test_exact_boundary_does_not_repeat(self):self.check('2026-12-28T07:00:00+08:00','2026-12-28T13:00:00+08:00')
    def test_afternoon(self):self.check('2026-12-28T13:05:00+08:00','2026-12-28T19:00:00+08:00')
    def test_overnight_twelve_hours(self):self.check('2026-12-28T19:00:00+08:00','2026-12-29T07:00:00+08:00')
    def test_utc_host_same_slot(self):self.check('2026-12-28T00:00:00+00:00','2026-12-28T13:00:00+08:00')
    def test_invalid(self):
        for times in [[],['25:00'],['7:00'],['07:61']]:
            with self.assertRaises(ValueError):next_slot(0,times)
