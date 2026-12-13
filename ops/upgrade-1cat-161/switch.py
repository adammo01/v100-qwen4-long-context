"""Controlled TP2 switch with independent readiness rollback watchdog."""
import argparse
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

STATE = Path('/home/ubuntu/upgrade-1cat-20261210')


def stop_api():
    targets = []
    for p in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            argv = p.read_bytes().decode().split('\0')
            if ('serve' in argv and any(x in argv for x in (
                '/home/ubuntu/vllm-venv/bin/vllm',
                '/home/ubuntu/vllm-161-venv/bin/vllm'))):
                targets.append(int(p.parent.name))
        except OSError:
            pass
    for pid in targets:
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 90
    while any(Path(f'/proc/{pid}').exists() for pid in targets):
        if time.monotonic() > deadline:
            raise RuntimeError('API did not shut down gracefully; inspect before proceeding')
        time.sleep(1)


def launch(candidate):
    script = STATE / ('serve.candidate.sh' if candidate else 'serve.before.sh')
    log = STATE / ('candidate-engine.log' if candidate else 'rollback-engine.log')
    name = 'vllm-161' if candidate else 'vllm-rollback'
    subprocess.run(['tmux', 'new-session', '-d', '-s', name,
                    f'bash {script} > {log} 2>&1'], check=True)


def restore_launcher():
    live = Path('/home/ubuntu/serve_vllm_tp2.sh')
    current = live.read_bytes()
    before = (STATE / 'serve.before.sh').read_bytes()
    candidate = (STATE / 'serve.candidate.sh').read_bytes()
    assert current in (before, candidate), 'Launcher changed outside this upgrade; refusing overwrite'
    live.write_bytes(before)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--rollback', action='store_true')
    parser.add_argument('--watchdog', action='store_true')
    args = parser.parse_args()
    if args.watchdog:
        for _ in range(360):
            if (STATE / 'ACCEPTED').exists() or (STATE / 'ROLLED_BACK').exists():
                raise SystemExit(0)
            time.sleep(5)
        stop_api()
        restore_launcher()
        launch(False)
        (STATE / 'ROLLED_BACK').write_text('Automatic 30-minute acceptance deadline rollback\n')
    elif args.rollback:
        stop_api()
        restore_launcher()
        launch(False)
        (STATE / 'ROLLED_BACK').write_text('Manual rollback to untouched 1.6.0 environment\n')
    else:
        metrics = urllib.request.urlopen('http://127.0.0.1:8084/metrics', timeout=10).read().decode()
        import re
        assert all(float(x) == 0 for x in re.findall(
            r'^vllm:num_requests_(?:running|waiting)\{[^\n]*\}\s+([0-9.eE+-]+)$', metrics, re.M))
        stop_api()
        for p in Path('/proc').glob('[0-9]*/cmdline'):
            try:
                argv = p.read_bytes().decode().split('\0')
                if argv[:3] == ['/usr/bin/python3', str(Path(__file__)), '--watchdog']:
                    os.kill(int(p.parent.name), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass
        watchdog = subprocess.Popen(['/usr/bin/python3', str(Path(__file__)), '--watchdog'],
            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (STATE / 'watchdog.pid').write_text(str(watchdog.pid))
        launch(True)
        print('Candidate launched; original launcher/environment retained; rollback watchdog active.')
