#!/usr/bin/env python3
"""Direct-backend, serial inference checks; evidence comes from engine request logs."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import statistics
import time
import urllib.request

BASE = 'http://127.0.0.1:8082'
LOG = Path('/home/ubuntu/ninfer/logs/systemd-ninfer.log')
OUT = Path('/home/ubuntu/hbm-qualification-20261203/results')


def request(prompt, cap, label):
    offset = LOG.stat().st_size
    body = {'model': 'qwen3.8-27b', 'messages': [{'role': 'user', 'content': prompt}],
            'max_tokens': cap, 'temperature': 0, 'seed': 42, 'enable_thinking': False}
    req = urllib.request.Request(BASE + '/v1/chat/completions',
                                 data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    before = time.monotonic()
    with urllib.request.urlopen(req, timeout=600) as response:
        obj = json.load(response)
    elapsed = time.monotonic() - before
    message = obj['choices'][0]['message']
    content = message.get('content') or ''
    if not content or message.get('tool_calls') or 'nan' in content.lower():
        raise RuntimeError('Empty, unexpected tool, or NaN response')
    time.sleep(0.2)
    with LOG.open('rb') as stream:
        stream.seek(offset)
        lines = stream.read().decode(errors='replace').splitlines()
    done = [line for line in lines if re.search(r'\[req \d+\] done ', line)]
    if len(done) != 1:
        raise RuntimeError(f'Expected one completion, got {len(done)}; concurrent traffic?')
    row = {'label': label, 'client_seconds': elapsed, 'engine_line': done[0],
           'usage': obj.get('usage'), 'finish': obj['choices'][0]['finish_reason'],
           'content_sha256': hashlib.sha256(content.encode()).hexdigest(), 'content': content}
    for name in ('prompt', 'gen', 'cache', 'ttft', 'prefill', 'decode', 'wall'):
        found = re.search(r'\b' + name + r'=([\d.]+)', done[0])
        if found:
            row[name] = float(found.group(1))
    print(json.dumps({k: v for k, v in row.items() if k not in ('content', 'engine_line')}, ensure_ascii=False), flush=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('phase')
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    output = OUT / (args.phase + '.json')
    if output.exists():
        raise RuntimeError('Refusing to overwrite an earlier phase')
    rows = []
    try:
        checks = [('17 * 23. Answer only the integer.', '391'),
                  ('Sort the integers 9, -4, 0, 2. Return only a JSON array.', [-4, 0, 2, 9])]
        for index, (prompt, expected) in enumerate(checks):
            row = request(prompt, 128, 'correctness-' + str(index))
            content = row['content'].strip()
            actual = json.loads(content) if isinstance(expected, list) else content
            row['correct'] = actual == expected
            rows.append(row)
            if not row['correct']:
                raise RuntimeError('Correctness check failed')
        # Random prefixes prevent accidental reuse across phases. Real token counts
        # and cache hits are retained, so a cached run cannot masquerade as cold.
        for size in (4000, 16000):
            for rep in range(3):
                prefix = hashlib.sha256(f'{args.phase}-{size}-{rep}'.encode()).hexdigest()
                filler = ('Background: retries must be bounded and idempotency keys must be stable.\n' * (size // 16))
                prompt = prefix + '\n' + filler + '\nThe secret identifier is HBM-TEST-739182. Reply only with that identifier.'
                row = request(prompt, 32, f'cold-{size}-{rep}')
                row['correct'] = row['content'].strip() == 'HBM-TEST-739182'
                rows.append(row)
                if not row['correct'] or row.get('cache', 0) > 256:
                    raise RuntimeError('Needle incorrect or cold request was cached')
        prompt = 'Output the integers from 0 through 999, one per line, in order. No explanation or code.'
        for rep in range(3):
            row = request(prompt, 512, 'decode-' + str(rep))
            rows.append(row)
            if row.get('gen', 0) < 400:
                raise RuntimeError('Decode request ended too early')
        prompt = ('Write a complete standalone Python 3 module implementing a thread-safe '
                  'LRUCache with optional TTL, using only the standard library. '
                  'Include get, put, delete, __len__, capacity validation, expiration '
                  'using monotonic time, and unittest cases for eviction and expiration. '
                  'Use type hints. Output only Python source, no markdown or explanation.')
        for rep in range(3):
            row = request(prompt, 2048, 'coding-' + str(rep))
            rows.append(row)
            code = re.sub(r'^```(?:python)?\s*\n|\n```\s*$', '', row['content'].strip())
            ast.parse(code)
            row['syntax_valid'] = True
            if row['finish'] != 'stop':
                raise RuntimeError('Code response truncated')
        status = 'passed'
    except Exception as error:
        status = 'failed: ' + str(error)
        raise
    finally:
        output.write_text(json.dumps({'phase': args.phase, 'status': status, 'rows': rows}, indent=2, ensure_ascii=False), encoding='utf-8')
        print('RESULT ' + str(output), flush=True)


if __name__ == '__main__':
    main()
