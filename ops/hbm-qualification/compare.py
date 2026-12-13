#!/usr/bin/env python3
"""Summarize saved engine measurements and exact-output parity across phases."""
import json
from pathlib import Path
import statistics
import sys


def summary(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    result = {'phase': data['phase'], 'status': data['status']}
    for group, field in [('cold-4000-', 'prefill'), ('cold-16000-', 'prefill'),
                         ('decode-', 'decode'), ('coding-', 'decode'), ('mixed-', 'decode')]:
        rows = [r for r in data['rows'] if r['label'].startswith(group)]
        result[group.rstrip('-')] = {
            'samples': len(rows),
            'median_tok_s': statistics.median(r[field] for r in rows) if rows else None,
            'median_client_seconds': statistics.median(r['client_seconds'] for r in rows) if rows else None,
        }
    return data, result


if __name__ == '__main__':
    original = None
    for path in sys.argv[1:]:
        data, result = summary(path)
        hashes = {r['label']: r['content_sha256'] for r in data['rows']}
        if original is None:
            original = hashes
        result['different_outputs_from_first'] = [label for label, value in hashes.items()
                                                  if label in original and original[label] != value]
        print(json.dumps(result, ensure_ascii=False, indent=2))
