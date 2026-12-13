import io
import json
import unittest
from unittest.mock import patch
import power_control as control
import sys
if sys.platform != 'win32':
    import power_limit_root as root
else:
    root = None


class Handler:
    def __init__(self, body=None, headers=None, address='192.168.1.10'):
        raw = json.dumps(body or {}).encode()
        self.client_address = (address, 1)
        self.headers = {'Host': '192.168.1.53:8770', 'Origin': 'http://192.168.1.53:8770',
                        'X-Power-Token': control.TOKEN, 'Content-Type': 'application/json', 'Content-Length': str(len(raw))}
        self.headers.update(headers or {})
        self.rfile = io.BytesIO(raw)
    def _json(self, data, code=200):
        self.result, self.code = data, code


class PowerTest(unittest.TestCase):
    def test_public_and_cross_origin_rejected(self):
        for headers, addr in [({'CF-Ray':'test'}, '127.0.0.1'), ({}, '8.8.8.8'),
                              ({'Origin':'http://elsewhere.example'}, '192.168.1.10'),
                              ({'Host':'elsewhere.example','Origin':'http://elsewhere.example'}, '192.168.1.10'),
                              ({'X-Power-Token':'wrong'}, '192.168.1.10')]:
            h = Handler({'watts':220}, headers, addr)
            with patch.object(control.subprocess, 'run') as run:
                control.post(h)
                self.assertEqual(h.code, 403)
                run.assert_not_called()

    def test_invalid_values_and_command(self):
        for watts in (149, 301, '220', 220.5, True, '220;reboot'):
            h = Handler({'watts':watts})
            with patch.object(control.subprocess, 'run') as run:
                control.post(h)
                self.assertEqual(h.code, 400)
                run.assert_not_called()
        h = Handler({'watts':220,'persist':True})
        state = {'ok':True,'gpus':[{'watts':220},{'watts':220}],'boot_watts':220}
        with patch.object(control.subprocess,'run') as run, patch.object(control,'status',return_value=state):
            run.return_value.returncode = 0
            control.post(h)
            self.assertEqual(h.code, 200)
            self.assertEqual(run.call_args.args[0][-1], '/usr/local/sbin/v100-power-limit.py 220 --persist')

    def test_readback_failure(self):
        h = Handler({'watts':220})
        with patch.object(control.subprocess,'run') as run, patch.object(control,'status',return_value={
                'gpus':[{'watts':220},{'watts':185}],'boot_watts':220}):
            run.return_value.returncode = 0
            control.post(h)
            self.assertEqual(h.code, 503)
        if root:
            with patch.object(root,'run',return_value='GPU-a, 220.00, 150.00, 300.00\nGPU-b, 220, 150, 300'):
                self.assertEqual(root.gpus()[1]['min'],150)

    @unittest.skipIf(root is None, 'Linux root-helper test')
    def test_partial_failure_rolls_back_both_cards(self):
        before = [{'uuid':'GPU-a','limit':220,'min':150,'max':300},
                  {'uuid':'GPU-b','limit':220,'min':150,'max':300}]
        with patch.object(root.os,'geteuid',return_value=0), patch('builtins.open'), \
             patch.object(root.fcntl,'flock'), patch.object(sys,'argv',['power_limit_root','200']), \
             patch.object(root,'gpus',side_effect=[before,[{'limit':200},{'limit':220}]]), \
             patch.object(root,'run') as run:
            with self.assertRaises(RuntimeError):
                root.main()
            self.assertEqual(run.call_args_list[-2].args, ('-i','GPU-a','-pl','220'))
            self.assertEqual(run.call_args_list[-1].args, ('-i','GPU-b','-pl','220'))


if __name__ == '__main__':
    unittest.main()
