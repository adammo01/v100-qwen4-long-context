#!/usr/bin/env python3
"""Run the inference benchmark with ECC/Xid monitoring and stock recovery on failure."""
import os
import re
import subprocess
import sys
import time

import control


if __name__ == '__main__':
    phase = sys.argv[1]
    script = 'bench_mixed.py' if sys.argv[2:] == ['mixed'] else 'bench_inference.py'
    if sys.argv[2:] not in ([], ['mixed']):
        sys.exit('Unknown benchmark mode')
    if os.geteuid() != 0 or not re.fullmatch(r'[a-zA-Z0-9_-]+', phase):
        sys.exit('Root and a plain phase name required')
    control.check_health()
    cursor_text = control.run(['journalctl', '-k', '-b', '-n', '0', '--show-cursor', '--no-pager'])
    cursor = re.search(r'-- cursor: (.+)', cursor_text)
    if not cursor:
        sys.exit('No kernel journal cursor')
    with (control.ROOT / (phase + '.log')).open('x') as log, \
            (control.ROOT / (phase + '-telemetry.csv')).open('x') as telemetry:
        monitor = subprocess.Popen([
            'nvidia-smi', '--query-gpu=timestamp,index,clocks.current.sm,clocks.current.memory,'
            'temperature.gpu,power.draw,utilization.gpu', '--format=csv', '--loop=1'],
            stdout=telemetry, stderr=subprocess.STDOUT)
        proc = subprocess.Popen(['/usr/bin/python3', str(control.ROOT / script), phase],
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 600
            while True:
                control.check_health()
                journal = control.run(['journalctl', '-k', '-b', '--after-cursor=' + cursor[1], '--no-pager'])
                if re.search(r'NVRM:.*Xid', journal):
                    raise RuntimeError('New kernel Xid')
                if proc.poll() is not None:
                    if proc.returncode:
                        raise RuntimeError('Benchmark failed with rc=' + str(proc.returncode))
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError('Benchmark deadline exceeded')
                time.sleep(3)
        except BaseException as error:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            (control.ROOT / 'ABORTED').write_text(str(error))
            control.recover()
            raise
        finally:
            monitor.terminate()
            monitor.wait(timeout=10)
    control.record(phase)
    print('Benchmark passed: ' + phase, flush=True)
