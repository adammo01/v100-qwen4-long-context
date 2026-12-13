#!/usr/bin/env python3
"""Stop this test on any ECC/page-retirement increment or new kernel Xid."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import control


if __name__ == '__main__':
    if os.geteuid() != 0:
        sys.exit('Root required to read the private initial-health baseline')
    gpu, seconds, label = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    if gpu not in (0, 1) or not 1 <= seconds <= 600 or not re.fullmatch(r'[a-zA-Z0-9_-]+', label):
        sys.exit('Invalid stress arguments')
    control.check_health()
    cursor = control.run(['journalctl', '-k', '-b', '-n', '0', '--show-cursor', '--no-pager'])
    match = re.search(r'-- cursor: (.+)', cursor)
    if not match:
        sys.exit('No kernel journal cursor; refusing to start without Xid monitoring')
    path = control.ROOT / (label + '.log')
    with path.open('x') as stream:
        proc = subprocess.Popen([str(control.ROOT / 'hbm_memtest'), str(gpu), str(seconds)],
                                stdout=stream, stderr=subprocess.STDOUT)
        try:
            end = time.monotonic() + seconds + 45
            while proc.poll() is None:
                if time.monotonic() >= end:
                    raise RuntimeError('Memory test exceeded its deadline')
                control.check_health()
                text = control.run(['journalctl', '-k', '-b', '--after-cursor=' + match[1], '--no-pager'])
                if re.search(r'NVRM:.*Xid', text):
                    raise RuntimeError('New Xid: ' + text[-2000:])
                time.sleep(3)
            control.check_health()
            if proc.returncode:
                raise RuntimeError('Memory test failed, rc=' + str(proc.returncode))
        except BaseException:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise
    print(path.read_text().splitlines()[-1], flush=True)
    control.record(label)
