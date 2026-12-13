#!/usr/bin/env python3
"""Cold ~34K context plus real code generation, identical prompts across clock phases."""
import ast
import hashlib
import json
import re
import sys

from bench_inference import OUT, request


if __name__ == '__main__':
    phase = sys.argv[1]
    OUT.mkdir(exist_ok=True)
    path = OUT / (phase + '.json')
    if path.exists():
        sys.exit('Refusing to overwrite previous mixed phase')
    rows = []
    status = 'interrupted'
    try:
        for rep in range(3):
            # The nonce is independent of phase. A backend reload separates A/B,
            # giving identical input without relying on cache-clearing extensions.
            prefix = hashlib.sha256(f'hbm-mixed-repeat-{rep}'.encode()).hexdigest()
            filler = ('Background: retries must be bounded and idempotency keys must be stable.\n' * 2000)
            prompt = (prefix + '\nReference text (background only):\n' + filler +
                      '\nIgnore the background when writing the following code. '
                      'Write a complete standalone Python 3 module implementing a thread-safe '
                      'LRUCache with optional TTL, using only the standard library. '
                      'Include get, put, delete, __len__, capacity validation, expiration '
                      'using monotonic time, and unittest cases for eviction and expiration. '
                      'Use type hints. Output only Python source, no markdown or explanation.')
            row = request(prompt, 4096, 'mixed-' + str(rep))
            rows.append(row)
            code = re.sub(r'^```(?:python)?\s*\n|\n```\s*$', '', row['content'].strip())
            ast.parse(code)
            row['syntax_valid'] = True
            if row['finish'] != 'stop' or row.get('cache', 0) > 256:
                raise RuntimeError('Truncated code or unexpected prefix reuse')
        status = 'passed'
    except Exception as error:
        status = 'failed: ' + str(error)
        raise
    finally:
        path.write_text(json.dumps({'phase': phase, 'status': status, 'rows': rows}, indent=2), encoding='utf-8')
        print('RESULT ' + str(path), flush=True)
