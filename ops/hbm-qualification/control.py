#!/usr/bin/env python3
"""Root-only qualification coordinator. No driver/ECC/persistent clock changes."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

ROOT = Path('/home/ubuntu/hbm-qualification-20261203')
TOOL = ROOT / 'source/target/x86_64-unknown-linux-musl/release/v100-unlock'
SERVICES = ('loopguard', 'ninfer-serve')
BDFS = ('0000:02:00.0', '0000:03:00.0')


def run(args, timeout=45, check=True):
    r = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f'{args[0]} rc={r.returncode}: {r.stderr[-1000:]} {r.stdout[-1000:]}')
    return r.stdout.strip()


def active(unit):
    return run(['systemctl', 'is-active', unit], check=False) == 'active'


def health():
    fields = ('ecc.errors.corrected.volatile.total', 'ecc.errors.uncorrected.volatile.total',
              'ecc.errors.corrected.aggregate.total', 'ecc.errors.uncorrected.aggregate.total',
              'retired_pages.single_bit_ecc.count', 'retired_pages.double_bit.count')
    raw = run(['nvidia-smi', '--query-gpu=' + ','.join(fields), '--format=csv,noheader,nounits'])
    return [dict(zip(fields, [int(value.strip()) for value in line.split(',')]))
            for line in raw.splitlines()]


def check_health():
    original = json.loads((ROOT / 'initial-health.json').read_text())
    current = health()
    if len(current) != len(original):
        raise RuntimeError('GPU count changed')
    increases = [(i, key, before[key], after[key])
                 for i, (before, after) in enumerate(zip(original, current))
                 for key in before if after[key] > before[key]]
    if increases:
        raise RuntimeError('New ECC or retired pages: ' + repr(increases))


def save_health():
    with (ROOT / 'initial-health.json').open('x') as stream:
        json.dump(health(), stream, indent=2)


def verify_config():
    changed = []
    checked = 0
    with tarfile.open(ROOT / 'production-config-before.tar.gz', 'r:gz') as archive:
        for item in archive.getmembers():
            if not item.isfile():
                continue
            original = archive.extractfile(item).read()
            path = Path('/') / item.name
            checked += 1
            if not path.exists() or hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(original).digest():
                changed.append(str(path))
    result = {'checked_config_files': checked, 'changed': changed}
    (ROOT / 'config-verification.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    if changed:
        raise RuntimeError('Configuration drift detected; do not blindly overwrite concurrent changes')


def record(label):
    folder = ROOT / 'evidence' / f'{time.time_ns()}-{label}'
    folder.mkdir(parents=True, mode=0o700)
    for name, args in {
        'gpu.txt': ['nvidia-smi', '-q'],
        'kernel.txt': ['journalctl', '-k', '-b', '--no-pager'],
        'services.txt': ['systemctl', 'show', *SERVICES, '-p', 'ExecStart', '-p', 'ActiveState'],
    }.items():
        (folder / name).write_text(run(args, check=False), encoding='utf-8')
    (folder / 'health.json').write_text(json.dumps(health(), indent=2))
    print(json.dumps({'evidence': str(folder)}), flush=True)
    return folder


def idle():
    pids = run(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'])
    if pids:
        raise RuntimeError('GPU compute processes still present: ' + pids)


def snapshot():
    state = ROOT / 'initial-services.json'
    if state.exists():
        raise RuntimeError('Initial snapshot already exists; refusing to overwrite')
    initial = {u: active(u) for u in SERVICES}
    state.write_text(json.dumps(initial, indent=2))
    (ROOT / 'initial-health.json').write_text(json.dumps(health(), indent=2))
    paths = [Path('/etc/systemd/system') / (u + '.service') for u in SERVICES]
    paths += [Path('/home/ubuntu/bin') / p for p in
              ('loopguard.py', 'think_router.py', 'think_gate.py', 'start-strata.sh',
               'restart-strata.sh', 'switch-model.sh')]
    paths += list(Path('/home/ubuntu/Strata').glob('strata-*.json'))
    archive = ROOT / 'production-config-before.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        for path in paths:
            if path.exists():
                tar.add(path, arcname=str(path).lstrip('/'), recursive=False)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (ROOT / 'production-config-before.sha256').write_text(digest + '  ' + archive.name + '\n')
    record('initial')
    print(json.dumps({'initial_services': initial, 'backup_sha256': digest}))


def stop():
    # Inference must be idle before stopping the ingress and the backend.
    log = Path('/home/ubuntu/ninfer/logs/systemd-ninfer.log')
    latest = next((l for l in reversed(log.read_text(errors='replace').splitlines())
                   if 'throughput interval=' in l), '')
    import re
    if any(int(x) for x in re.findall(r'(?:running|waiting)=(\d+)', latest)):
        raise RuntimeError('Refusing to interrupt in-flight inference')
    run(['systemctl', 'stop', 'loopguard'])
    # Check again after ingress is closed, in case a request raced the first check.
    time.sleep(2)
    latest = next((l for l in reversed(log.read_text(errors='replace').splitlines())
                   if 'throughput interval=' in l), '')
    if any(int(x) for x in re.findall(r'(?:running|waiting)=(\d+)', latest)):
        run(['systemctl', 'start', 'loopguard'])
        raise RuntimeError('A request arrived while draining; ingress restored')
    run(['systemctl', 'stop', 'ninfer-serve'])
    for _ in range(30):
        if not run(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader']):
            record('stopped')
            return
        time.sleep(1)
    raise RuntimeError('GPU did not become idle')


def apply(bdf, ndiv):
    if (ROOT / 'ABORTED').exists():
        raise RuntimeError('An earlier qualification failed; inspect ABORTED before any more writes')
    if bdf not in BDFS or ndiv not in (67, 70, 72, 74, 76, 78):
        raise RuntimeError('Card or clock outside qualification allowlist')
    if any(active(s) for s in SERVICES):
        raise RuntimeError('Stop production before writing clocks')
    idle()
    modes = run(['nvidia-smi', '--query-gpu=ecc.mode.current', '--format=csv,noheader'])
    if modes.splitlines() != ['Enabled', 'Enabled']:
        raise RuntimeError('ECC must remain enabled on both cards')
    check_health()
    arm()
    print(run([str(TOOL), 'apply', '--card', bdf, '--ndiv', str(ndiv)], timeout=30), flush=True)
    record(f'apply-{bdf.replace(":", "_")}-{ndiv}')
    check_health()


def arm():
    run(['systemctl', 'stop', 'hbm-qualification-rollback.timer'], check=False)
    run(['systemctl', 'reset-failed', 'hbm-qualification-rollback.service'], check=False)
    run(['systemd-run', '--unit=hbm-qualification-rollback', '--on-active=15min',
         '--timer-property=AccuracySec=1s', '/usr/bin/python3', str(ROOT / 'control.py'), 'recover'])
    if not active('hbm-qualification-rollback.timer'):
        raise RuntimeError('Rollback timer is not armed')


def stock():
    # If this fails or hangs, do not load production on an unknown clock.
    print(run([str(TOOL), 'restore'], timeout=30), flush=True)
    print(run([str(TOOL), 'status'], timeout=30), flush=True)
    record('stock-restored')


def start(ingress=True):
    initial = json.loads((ROOT / 'initial-services.json').read_text())
    if initial['ninfer-serve']:
        run(['systemctl', 'start', 'ninfer-serve'])
        import urllib.request
        ready = False
        for _ in range(120):
            try:
                with urllib.request.urlopen('http://127.0.0.1:8082/health', timeout=2) as r:
                    ready = r.status == 200
                if ready:
                    break
            except Exception:
                pass
            time.sleep(1)
        if not ready:
            raise RuntimeError('Backend not healthy; ingress left stopped')
    if ingress and initial['loopguard']:
        run(['systemctl', 'start', 'loopguard'])
    print(json.dumps({'services': {u: active(u) for u in SERVICES}}), flush=True)


def start_backend():
    start(ingress=False)


def recover():
    # Kill only this qualification's stress tool before restoring clocks.
    run(['pkill', '-TERM', '-f', '^' + str(ROOT / 'hbm_memtest')], check=False)
    run(['systemctl', 'stop', 'loopguard', 'ninfer-serve'])
    time.sleep(3)
    idle()
    stock()
    start()
    run(['systemctl', 'stop', 'hbm-qualification-rollback.timer'], check=False)


if __name__ == '__main__':
    if os.geteuid() != 0:
        sys.exit('Run through the existing sudo_do.py helper')
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True, mode=0o700)
    with (ROOT / 'coordinator.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        action = sys.argv[1]
        if action == 'apply':
            apply(sys.argv[2], int(sys.argv[3]))
        elif action in ('snapshot', 'stop', 'start', 'start_backend', 'recover', 'stock', 'arm', 'check_health', 'save_health', 'verify_config'):
            globals()[action]()
        elif action == 'record':
            record(sys.argv[2])
        else:
            sys.exit('Unknown action')
