#!/usr/bin/python3
"""Root-owned, integer-only GPU power setter; no shell evaluation."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile

CONFIG = Path('/etc/v100-power-limit-watts')


def run(*args):
    return subprocess.check_output(['/usr/bin/nvidia-smi', *args], text=True, timeout=20).strip()


def gpus():
    rows = run('--query-gpu=uuid,power.limit,power.min_limit,power.max_limit', '--format=csv,noheader,nounits')
    return [dict(zip(('uuid', 'limit', 'min', 'max'), [parts[0], *map(float, parts[1:])]))
            for line in rows.splitlines() if (parts := [p.strip() for p in line.split(',')])]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('watts', type=int, nargs='?')
    parser.add_argument('--persist', action='store_true')
    parser.add_argument('--restore', action='store_true')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    with open('/run/lock/v100-power-limit.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        watts = int(CONFIG.read_text().strip()) if args.restore else args.watts
        before = gpus()
        if not before or watts is None or not 150 <= watts <= 300 or any(not g['min'] <= watts <= g['max'] for g in before):
            raise ValueError('Requested watts are outside the supported GPU range')
        try:
            run('-pl', str(watts))
            after = gpus()
            if len(after) != len(before) or any(abs(g['limit'] - watts) > 0.5 for g in after):
                raise RuntimeError('GPU power readback mismatch')
            if args.persist:
                fd, temporary = tempfile.mkstemp(prefix='.v100-power-', dir='/etc')
                try:
                    with os.fdopen(fd, 'w') as stream:
                        stream.write(str(watts) + '\n')
                        stream.flush()
                        os.fsync(stream.fileno())
                        os.fchmod(stream.fileno(), 0o644)
                    os.replace(temporary, CONFIG)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
        except Exception:
            for gpu in before:
                run('-i', gpu['uuid'], '-pl', str(gpu['limit']))
            raise
        print(json.dumps({'ok': True, 'watts': watts, 'persisted': args.persist, 'gpus': after}))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}))
        raise SystemExit(1)
