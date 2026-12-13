"""Regression: prefill cache increments and completion counters have different timing."""
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[2] / 'deploy/v100-monitor-vllm/usage_db.py'
spec = importlib.util.spec_from_file_location('usage_db_under_test', SOURCE)
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)


def metrics(**values):
    result = {key: 0.0 for key in u.VllmCollector.KEYS}
    result.update(values)
    return result


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / 'usage.db')
        u.init_db(self.db)
        self.c = u.VllmCollector(self.db)
        self.clock = 1800000000

    def tearDown(self):
        self.tmp.cleanup()

    def tick(self, **values):
        self.c._scrape = lambda: metrics(**values)
        self.clock += 5
        with patch.object(u.time, 'time', return_value=self.clock):
            self.c.tick()

    def rows(self):
        with closing(u.connect(self.db, readonly=True)) as conn:
            return [dict(r) for r in conn.execute('select * from usage_event')]

    def test_prefill_before_completion_keeps_cache_credit(self):
        self.tick()
        self.tick(cached=9900, ttft=1, ttft_count=1)  # no completion yet
        self.tick(cached=9900, ttft=1, ttft_count=1, done=1,
                  computed_count=1, ptok=10000, computed=100, gtok=10)
        row = self.rows()[0]
        self.assertEqual(row['cached_tok'], 9900)
        self.assertIsNone(row['ttft_ms'])  # no first-token observation in this interval
        self.assertEqual(row['reuse'], 'completed-metrics-v2')

    def test_concurrent_future_prefill_not_billed_to_completed_request(self):
        self.tick()
        self.tick(cached=19800, done=1, computed_count=1, ptok=10000, computed=100)
        self.tick(cached=19800, done=2, computed_count=2, ptok=20000, computed=200)
        self.assertEqual([r['cached_tok'] for r in self.rows()], [9900, 9900])

    def test_reset_rebaselines_without_negative_rows(self):
        self.tick(cached=90000, done=10, computed_count=10, ptok=100000, computed=10000)
        self.tick()
        self.tick(done=1, computed_count=1, ptok=100, computed=100)
        self.assertEqual(self.rows()[0]['cached_tok'], 0)

    def test_misaligned_scrape_does_not_advance_baseline(self):
        self.tick()
        self.tick(done=1, computed_count=0, ptok=100)
        self.assertEqual(self.rows(), [])
        self.tick(done=1, computed_count=1, ptok=100, computed=10)
        self.assertEqual(self.rows()[0]['cached_tok'], 90)

    def test_snapshot_distinguishes_legacy_rows(self):
        self.tick()
        self.tick(done=1, computed_count=1, ptok=100, computed=10)
        with closing(u.connect(self.db)) as conn:
            conn.execute("update usage_event set reuse=null")
            conn.commit()
        with patch.object(u.time, 'time', return_value=self.clock):
            s = u.snapshot(self.db)['cache_accounting']
        self.assertEqual(s['legacy_today_batches'], 1)
        self.assertEqual(s['since_fix']['req'], 0)


if __name__ == '__main__':
    unittest.main()
