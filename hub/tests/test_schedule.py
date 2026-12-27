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


@unittest.skipUnless(__import__('os').name=='posix','Mac legacy scheduler uses POSIX file locks')
class MacLegacyScheduleTests(unittest.TestCase):
    def test_latest_slot_before_first_catches_previous_evening(self):
        from hub.mac_legacy_schedule import latest_slot
        self.assertEqual(latest_slot(datetime.fromisoformat('2026-12-28T06:59:00+08:00')).isoformat(),'2026-12-27T19:00:00+08:00')

    def test_latest_slot_at_seven(self):
        from hub.mac_legacy_schedule import latest_slot
        self.assertEqual(latest_slot(datetime.fromisoformat('2026-12-28T07:00:00+08:00')).isoformat(),'2026-12-28T07:00:00+08:00')

    def test_latest_slot_after_sleep_coalesces(self):
        from hub.mac_legacy_schedule import latest_slot
        self.assertEqual(latest_slot(datetime.fromisoformat('2026-12-28T18:30:00+08:00')).isoformat(),'2026-12-28T13:00:00+08:00')


    def test_success_receipt_prevents_duplicate_collection(self):
        import tempfile,json,os
        from pathlib import Path
        from unittest.mock import patch,Mock
        from hub import mac_legacy_schedule as m
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'TRENDRADAR_ROOT':d}):
            root=Path(d);(root/'local').mkdir()
            def run(*args,**kwargs):
                (root/'local/collection-complete.json').write_text(json.dumps({'completed_at':'new-success','successful_sources':1}))
                return Mock(wait=Mock(return_value=0))
            with patch.object(m.subprocess,'Popen',side_effect=run) as spawn:
                m.main();m.main();self.assertEqual(spawn.call_count,1)
            records=json.loads((root/'local/schedule/state.json').read_text())
            self.assertEqual(next(iter(records.values()))['state'],'done')

    def test_zero_exit_without_new_receipt_is_failure_and_backs_off(self):
        import tempfile,json,os
        from pathlib import Path
        from unittest.mock import patch,Mock
        from hub import mac_legacy_schedule as m
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'TRENDRADAR_ROOT':d}):
            (Path(d)/'local').mkdir()
            with patch.object(m.subprocess,'Popen',return_value=Mock(wait=Mock(return_value=0))) as spawn:
                m.main();m.main();self.assertEqual(spawn.call_count,1)
            records=json.loads((Path(d)/'local/schedule/state.json').read_text())
            self.assertEqual(next(iter(records.values()))['state'],'failed')
