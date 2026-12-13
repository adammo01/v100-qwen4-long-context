"""Maintenance-only host-KV A/B experiment; always restore the original server.

Run on the Linux inference host. No package or original launcher is modified.
"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
PYTHON = '/home/ubuntu/vllm-venv/bin/python'
ORIGINAL = Path('/home/ubuntu/serve_vllm_tp2.sh')
QUALIFIED = Path('/home/ubuntu/qwen4-longctx-qualification-20261205')
sys.path.insert(0, str(QUALIFIED))
import qualify as q


def note(event, **fields):
    item = dict(event=event, time=time.time(), **fields)
    with (ROOT / 'events.jsonl').open('a') as h:
        h.write(json.dumps(item) + '\n')
    print(json.dumps(item), flush=True)


def snapshot(label):
    memory = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key, value = line.split(':', 1)
        if key in ('MemTotal', 'MemAvailable', 'MemFree', 'Cached', 'SwapFree'):
            memory[key + '_kib'] = int(value.split()[0])
    gpu = subprocess.check_output(['nvidia-smi', '--query-gpu=index,memory.used,utilization.gpu,ecc.errors.uncorrected.volatile.total', '--format=csv,noheader,nounits'], text=True)
    row = dict(label=label, memory=memory, gpu=gpu)
    note('resources', **row)
    return row


def server_pids(port):
    found = []
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            args = path.read_bytes().decode(errors='replace').split('\0')
            if 'serve' in args and any(a.endswith('/vllm') for a in args):
                if '--port' in args and args[args.index('--port') + 1] == str(port):
                    found.append(int(path.parent.name))
        except (OSError, ValueError, IndexError):
            pass
    return found


def stop_server(port):
    for pid in server_pids(port):
        os.kill(pid, signal.SIGINT)
    deadline = time.monotonic() + 90
    while server_pids(port) and time.monotonic() < deadline:
        time.sleep(2)
    if server_pids(port):
        raise RuntimeError(f'Server {port} did not stop gracefully; inspect before further changes')
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        used = subprocess.check_output(['nvidia-smi', '--query-gpu=memory.used', '--format=csv,noheader,nounits'], text=True)
        if all(int(v) < 1000 for v in used.split()):
            return
        time.sleep(2)
    raise RuntimeError('GPU memory did not drain; do not launch a second engine')


def health(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def start_candidate(name, context):
    directory = ROOT / name
    directory.mkdir(exist_ok=True)
    guard = (QUALIFIED / 'admission_guard.py').read_text()
    if context != 524288:
        guard = guard.replace('self.context = 524288', f'self.context = {context}')
        guard = guard.replace('exceeds 524288 tokens.', f'exceeds {context} tokens.')
    (directory / 'admission_guard.py').write_text(guard)
    source = (ROOT / 'serve.original.sh').read_text()
    source = source.replace('export PYTHONPATH=', 'export PYTHONPATH=', 1)
    old = 'export PYTHONPATH="/home/ubuntu/qwen4-longctx-qualification-20261205:${PYTHONPATH:-}"'
    if old not in source:
        raise RuntimeError('Unexpected launcher PYTHONPATH')
    source = source.replace(old, f'export PYTHONPATH="{directory}:{QUALIFIED}:${{PYTHONPATH:-}}"')
    source = source.replace('--host 0.0.0.0', '--host 127.0.0.1')
    source = source.replace('if [[ "$ADMISSION_GUARD" == 1 ]]; then',
        'args+=(--kernel-config "$HOST_KV_CONFIG")\nif [[ "$ADMISSION_GUARD" == 1 ]]; then', 1)
    # Keep admission enabled on this isolated endpoint with a separate explicit
    # context/budget; never change the production guard or bypass its checks.
    source = source.replace('"$CTX" != 524288', f'"$CTX" != {context}')
    budget = 589824 if context == 524288 else 1310720
    source = source.replace('"$QWEN_ADMISSION_TOKENS" != 589824', f'"$QWEN_ADMISSION_TOKENS" != {budget}')
    script = directory / 'launch.sh'
    script.write_text(source)
    subprocess.run(['bash', '-n', str(script)], check=True)
    kernel = dict(qsa_host_kv=True, qsa_host_kv_dtype='int8_per_token_head',
                  qsa_host_kv_hot_tokens=int(os.getenv('HOST_KV_HOT_TOKENS', '16384')), qsa_host_kv_prefill_stage_tokens=context * 2,
                  qsa_host_kv_prefill_stage_slots=1, qsa_host_kv_state_blocks=64,
                  qsa_host_kv_history_blocks=1024)
    env = dict(os.environ, CTX=str(context), PORT='8085', QWEN_ADMISSION_TOKENS=str(budget), HOST_KV_CONFIG=json.dumps(kernel))
    log = (directory / 'engine.log').open('w')
    proc = subprocess.Popen(['bash', str(script)], stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    (ROOT / 'candidate.pid').write_text(str(proc.pid))
    note('candidate_start', name=name, pid=proc.pid, context=context, kernel=kernel, admission_budget=budget)
    deadline = time.monotonic() + 720
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f'{name} exited at startup: {proc.returncode}')
        if health(8085):
            snapshot(name + '-ready')
            return
        time.sleep(3)
    raise RuntimeError('Candidate readiness timeout')


def command(name, argv, timeout=360):
    note('test_start', name=name)
    with (ROOT / (name + '.log')).open('w') as h:
        result = subprocess.run([PYTHON, *argv], stdout=h, stderr=subprocess.STDOUT, timeout=timeout)
    note('test_done', name=name, returncode=result.returncode)
    if result.returncode:
        raise RuntimeError(f'Test failed: {name}; see log')
    snapshot(name + '-complete')


def retrieval(name, port, target, concurrency=1, timeout=360):
    output = ROOT / (name + '.jsonl')
    command(name, [str(QUALIFIED / 'qualify.py'), '--base', f'http://127.0.0.1:{port}',
                  '--targets', str(target), '--concurrency', str(concurrency), '--seed', '2026120609', '--out', str(output)], timeout)
    rows = [json.loads(l) for l in output.read_text().splitlines()]
    cases = [r for r in rows if 'label' in r]
    for r in cases:
        note('retrieval_result', name=name, result={k:r[k] for k in ('label','prompt_sha256','first_token_s','elapsed_s','passed','usage') if k in r})
    return max(r['first_token_s'] for r in cases)


def vision(name, port):
    # Import-safe copy from the public recipe (includes a main guard).
    import importlib.util
    spec = importlib.util.spec_from_file_location('native_vision', ROOT / 'check_native_vision.py')
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    v.BASE = f'http://127.0.0.1:{port}'
    image, expected = v.picture(0)
    result = v.call([image], 'Read the exact ALPHA, BETA and GAMMA codes. Return JSON only.')
    (ROOT / (name + '.json')).write_text(json.dumps(result))
    answer = result.get('body', {}).get('choices', [{}])[0].get('message', {}).get('content', '')
    passed = result.get('status') == 200 and all(x in answer for x in expected.values())
    note('vision_result', name=name, status=result.get('status'), seconds=result.get('seconds'), passed=passed)
    if not passed:
        raise RuntimeError('Native 2K vision regression failed')


def monitor(stop):
    while not stop.wait(5):
        try:
            snapshot('periodic')
        except Exception as exc:
            note('monitor_error', error=str(exc))


def restore():
    import fcntl
    with (ROOT / 'restore.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if health(8084):
            note('restore_already_healthy')
            return
        stop_server(8085)
        if server_pids(8084):
            raise RuntimeError('Original server exists but is unhealthy; avoid duplicate launch')
        if hashlib.sha256(ORIGINAL.read_bytes()).hexdigest() != (ROOT / 'original.sha256').read_text().strip():
            raise RuntimeError('Original launcher changed externally; refusing automatic restart')
        launch = f'bash {ORIGINAL} >> {ROOT}/restore-engine.log 2>&1'
        existing = subprocess.run(['tmux', 'has-session', '-t', 'vllm'], capture_output=True).returncode == 0
        command = (['tmux', 'new-window', '-d', '-t', 'vllm', '-n', 'memory-restored', launch]
                   if existing else ['tmux', 'new-session', '-d', '-s', 'vllm', launch])
        subprocess.run(command, check=True)
        note('restore_start')
        deadline = time.monotonic() + 720
        while time.monotonic() < deadline:
            if health(8084):
                snapshot('restored')
                note('restored', health=200)
                (ROOT / 'restored.ok').touch()
                return
            time.sleep(3)
        raise RuntimeError('Original service readiness timeout')


def main():
    if '--restore' in sys.argv:
        restore()
        return
    stop = threading.Event()
    threading.Thread(target=monitor, args=(stop,), daemon=True).start()
    try:
        q.BASE = 'http://127.0.0.1:8084'
        metrics = urllib.request.urlopen(q.BASE + '/metrics').read().decode()
        import re
        for metric in ('num_requests_running', 'num_requests_waiting'):
            values = re.findall(r'^vllm:' + metric + r'(?:\{[^\n]*\})?\s+([0-9.eE+-]+)$', metrics, re.M)
            if not values or any(float(v) for v in values):
                raise RuntimeError('Production is not idle; do not interrupt active work')
        snapshot('baseline')
        baseline16 = retrieval('baseline-16k', 8084, 16000)
        baseline64 = retrieval('baseline-64k', 8084, 64000)
        vision('baseline-vision', 8084)
        command('baseline-decode', [str(QUALIFIED / 'bench_decode.py'), '--base', 'http://127.0.0.1:8084', '--concurrency', '1', '2', '--tokens', '128', '--out', str(ROOT / 'baseline-decode.jsonl')], 180)
        metrics = urllib.request.urlopen(q.BASE + '/metrics').read().decode()
        for metric in ('num_requests_running', 'num_requests_waiting'):
            values = re.findall(r'^vllm:' + metric + r'(?:\{[^\n]*\})?\s+([0-9.eE+-]+)$', metrics, re.M)
            if not values or any(float(v) for v in values):
                raise RuntimeError('New production work arrived; postpone the maintenance test')
        stop_server(8084)
        note('production_stopped')
        start_candidate('host-512k', 524288)
        retrieval('host-16k', 8085, 16000, timeout=240)
        host64 = retrieval('host-64k', 8085, 64000, timeout=300)
        vision('host-vision', 8085)
        command('host-decode', [str(QUALIFIED / 'bench_decode.py'), '--base', 'http://127.0.0.1:8085', '--concurrency', '1', '2', '--tokens', '128', '--out', str(ROOT / 'host-decode.jsonl')], 180)
        if host64 > max(60, baseline64 * 3):
            note('capacity_path_too_slow', baseline64_s=baseline64, host64_s=host64)
            return
        retrieval('host-256k', 8085, 260000, timeout=480)
        retrieval('host-2x128k', 8085, 128000, concurrency=2, timeout=480)
        stop_server(8085)
        start_candidate('host-1m', 1048576)
        retrieval('host-1m-64k', 8085, 64000, timeout=300)
        retrieval('host-1m-768k', 8085, 780000, timeout=600)
        retrieval('host-1m-full', 8085, 1040000, timeout=900)
        vision('host-1m-vision', 8085)
        note('experiment_passed')
    except Exception as exc:
        note('experiment_failed', error=repr(exc))
    finally:
        try:
            restore()
        except Exception as exc:
            note('RESTORE_FAILED', error=repr(exc))
        stop.set()
        (ROOT / 'experiment.done').touch()


if __name__ == '__main__':
    main()
