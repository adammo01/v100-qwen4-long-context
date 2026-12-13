"""Insert a bounded visual-long-context gate before the controller's 1M tests.

The controller is paused only after the candidate process has launched. Its
independent watchdog stays active; finally always resumes the controller.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import urllib.request

root = Path(__file__).resolve().parent
controller = int((root / 'controller.pid').read_text())
paused = False
try:
    while not (root / 'experiment.done').exists():
        events = [json.loads(l) for l in (root / 'events.jsonl').read_text().splitlines() if l.strip()]
        starts = [e for e in events if e.get('event') == 'candidate_start' and e.get('name') == 'host-1m']
        if starts:
            candidate = starts[-1]['pid']
            os.kill(controller, signal.SIGSTOP)
            paused = True
            break
        time.sleep(1)
    if paused:
        deadline = time.monotonic() + 720
        while time.monotonic() < deadline:
            status = Path(f'/proc/{candidate}/stat')
            if not status.exists() or status.read_text().split(') ', 1)[1].startswith('Z'):
                raise RuntimeError('1M candidate exited before extra vision gate')
            try:
                with urllib.request.urlopen('http://127.0.0.1:8085/health', timeout=3) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass
            time.sleep(3)
        else:
            raise RuntimeError('Extra vision gate readiness timeout')
        with (root / 'host-1m-long-vision.log').open('w') as log:
            result = subprocess.run(['/home/ubuntu/vllm-venv/bin/python', str(root / 'long_vision.py'),
                                     '--target', '780000', '--out', str(root / 'host-1m-long-vision.jsonl')],
                                    stdout=log, stderr=subprocess.STDOUT, timeout=900)
        (root / 'extra-vision-result.json').write_text(json.dumps({'returncode': result.returncode}))
except Exception as exc:
    (root / 'extra-vision-result.json').write_text(json.dumps({'error': repr(exc)}))
finally:
    if paused:
        try:
            os.kill(controller, signal.SIGCONT)
        except ProcessLookupError:
            pass
