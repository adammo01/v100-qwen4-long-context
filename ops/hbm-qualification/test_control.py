import unittest
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import control


class GuardTest(unittest.TestCase):
    def test_outside_allowlist_never_runs_tool(self):
        for card, ndiv in [('0000:02:00.0', 82), ('0000:04:00.0', 67)]:
            with self.subTest(card=card, ndiv=ndiv), patch.object(control, 'run') as run:
                with self.assertRaises(RuntimeError):
                    control.apply(card, ndiv)
                run.assert_not_called()

    def test_live_production_blocks_apply(self):
        with patch.object(control, 'active', return_value=True), patch.object(control, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'Stop production'):
                control.apply(control.BDFS[0], 67)
            run.assert_not_called()

    def test_ecc_off_blocks_apply(self):
        with patch.object(control, 'active', return_value=False), \
                patch.object(control, 'idle'), \
                patch.object(control, 'run', return_value='Disabled\nEnabled') as run:
            with self.assertRaisesRegex(RuntimeError, 'ECC must remain'):
                control.apply(control.BDFS[0], 67)
            self.assertEqual(run.call_count, 1)

    def test_failed_restore_never_starts_production(self):
        with patch.object(control, 'run'), patch.object(control.time, 'sleep'), \
                patch.object(control, 'idle'), \
                patch.object(control, 'stock', side_effect=RuntimeError('unknown GPU state')), \
                patch.object(control, 'start') as start:
            with self.assertRaisesRegex(RuntimeError, 'unknown GPU state'):
                control.recover()
            start.assert_not_called()

    def test_existing_retirement_allowed_but_increment_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline = [{'ecc': 0, 'pages': 0}, {'ecc': 0, 'pages': 1}]
            Path(directory, 'initial-health.json').write_text(json.dumps(baseline))
            with patch.object(control, 'ROOT', Path(directory)), \
                    patch.object(control, 'health', return_value=baseline):
                control.check_health()
            changed = [{'ecc': 0, 'pages': 0}, {'ecc': 1, 'pages': 1}]
            with patch.object(control, 'ROOT', Path(directory)), \
                    patch.object(control, 'health', return_value=changed):
                with self.assertRaisesRegex(RuntimeError, 'New ECC'):
                    control.check_health()


if __name__ == '__main__':
    unittest.main()
