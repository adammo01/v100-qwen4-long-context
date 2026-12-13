"""Second isolated trial: bound state pool, host history and a full-window hot cache."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import experiment as e


def main():
    e.ROOT = Path(__file__).resolve().parent / 'hot-cache-trial'
    if '--restore' in __import__('sys').argv:
        e.restore()
        return
    stop = threading.Event()
    threading.Thread(target=e.monitor, args=(stop,), daemon=True).start()
    try:
        if not e.health(8084):
            raise RuntimeError('Original service must be healthy before starting the next trial')
        import urllib.request,re
        metrics = urllib.request.urlopen('http://127.0.0.1:8084/metrics').read().decode()
        for name in ('num_requests_running', 'num_requests_waiting'):
            values = re.findall(r'^vllm:' + name + r'(?:\{[^\n]*\})?\s+([0-9.eE+-]+)$', metrics, re.M)
            if not values or any(float(v) for v in values):
                raise RuntimeError('Production is busy; postpone trial')
        e.snapshot('original-before-hot-trial')
        e.stop_server(8084)
        os.environ['HOST_KV_HOT_TOKENS'] = '1048576'
        os.environ['MAXBATCH'] = '2048'
        e.start_candidate('host-1m-hot', 1048576)
        e.retrieval('hot-16k', 8085, 16000, timeout=180)
        speed64 = e.retrieval('hot-64k', 8085, 64000, timeout=240)
        e.vision('hot-vision', 8085)
        e.command('hot-decode', [str(e.QUALIFIED / 'bench_decode.py'), '--base', 'http://127.0.0.1:8085', '--concurrency', '1', '2', '--tokens', '128', '--out', str(e.ROOT / 'hot-decode.jsonl')], 180)
        if speed64 > 30:
            e.note('hot_trial_not_fast_enough', ttft64=speed64)
            return
        e.retrieval('hot-256k', 8085, 260000, timeout=360)
        e.retrieval('hot-2x128k', 8085, 128000, concurrency=2, timeout=360)
        e.command('hot-768k-vision', [str(e.ROOT / 'long_vision.py'), '--target', '780000', '--out', str(e.ROOT / 'hot-768k-vision.jsonl')], 720)
        e.retrieval('hot-1m-full', 8085, 1040000, timeout=900)
        # Exercise a new short request after a full-window history.
        time.sleep(20)
        e.vision('hot-after-1m-vision', 8085)
        e.retrieval('hot-after-1m-16k', 8085, 16000, timeout=180)
        e.note('hot_experiment_passed')
    except Exception as exc:
        e.note('hot_experiment_failed', error=repr(exc))
    finally:
        try:
            e.restore()
        except Exception as exc:
            e.note('RESTORE_FAILED', error=repr(exc))
        stop.set()
        (e.ROOT / 'experiment.done').touch()


if __name__ == '__main__':
    main()
