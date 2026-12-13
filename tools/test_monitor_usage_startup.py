"""Regression for monitoring booting before its inference engine is ready."""
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

MODULE = Path(__file__).resolve().parents[1] / "deploy/v100-monitor-vllm/usage_db.py"
spec = importlib.util.spec_from_file_location("monitor_usage_startup", MODULE)
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


class StartupRecovery(unittest.TestCase):
    def test_boot_outage_then_completed_request(self):
        with tempfile.TemporaryDirectory() as directory:
            db = str(Path(directory) / "usage.db")
            usage.init_db(db)
            collector = usage.make_collector(db)
            self.assertIsInstance(collector, usage.VllmCollector)
            baseline = {key: 0.0 for key in collector.KEYS}
            baseline.update(done=10, computed_count=10, ptok=10000,
                            gtok=500, computed=2000)
            completed = dict(baseline, done=11, computed_count=11,
                             ptok=15000, gtok=537, computed=3000)
            collector._scrape = Mock(side_effect=[None, baseline, completed])
            collector.tick()
            self.assertIsNone(collector.prev)
            collector.tick()
            self.assertEqual(collector.stat["inserted"], 0)
            collector.tick()
            connection = sqlite3.connect(db)
            try:
                rows = connection.execute(
                    "SELECT prompt_tok,gen_tok,cached_tok,n_req FROM usage_event"
                ).fetchall()
            finally:
                connection.close()
            self.assertEqual(rows, [(5000, 37, 4000, 1)])
            self.assertIsNone(collector.stat["err"])

    def test_explicit_legacy_and_invalid_source(self):
        with tempfile.TemporaryDirectory() as directory:
            db = str(Path(directory) / "usage.db")
            usage.init_db(db)
            self.assertIsInstance(usage.make_collector(db, source="ninfer"), usage.Collector)
            with self.assertRaises(ValueError):
                usage.make_collector(db, source="typo")


if __name__ == "__main__":
    unittest.main()
