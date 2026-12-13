#!/usr/bin/env python3
"""Export reproducible evidence, excluding private production configuration archives."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import statistics
import tarfile

import control
from compare import summary


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('Root required for private evidence')
    control.check_health()
    control.verify_config()
    control.record('final')
    phases = ('stock-before-full', 'hbm-972', 'stock-after-full', 'mixed-stock', 'mixed-972')
    data, metrics = {}, {}
    for phase in phases:
        item, metric = summary(control.ROOT / 'results' / (phase + '.json'))
        if item['status'] != 'passed':
            raise RuntimeError('Incomplete phase: ' + phase)
        data[phase] = item
        metrics[phase] = {k: v for k, v in metric.items()
                          if not isinstance(v, dict) or v.get('samples', 0)}
    changes = {}
    for base, trial in [('stock-before-full', 'hbm-972'), ('stock-before-full', 'stock-after-full'),
                        ('mixed-stock', 'mixed-972')]:
        hashes = {r['label']: r['content_sha256'] for r in data[base]['rows']}
        changes[trial + '_vs_' + base] = [r['label'] for r in data[trial]['rows']
                                         if hashes[r['label']] != r['content_sha256']]
    stock = metrics['mixed-stock']['mixed']['median_client_seconds']
    oc = metrics['mixed-972']['mixed']['median_client_seconds']
    improvement = 100 * (stock - oc) / stock
    memory = []
    for path in sorted(control.ROOT.glob('mem-*.log')):
        text = path.read_text()
        match = re.search(r'PASS device=(\d+) verified_patterns=(\d+) mismatches=(\d+) triad_median_GBps=([\d.]+)', text)
        if match:
            memory.append({'log': path.name, 'gpu': int(match[1]), 'patterns': int(match[2]),
                           'mismatches': int(match[3]), 'triad_GBps': float(match[4])})
    initial_kernel = next((control.ROOT / 'evidence').glob('*-initial/kernel.txt')).read_text()
    final_kernel = control.run(['journalctl', '-k', '-b', '--no-pager'])
    xid = lambda text: [line for line in text.splitlines() if re.search(r'NVRM:.*Xid', line)]
    report = {
        'completed': datetime.datetime.now().astimezone().isoformat(),
        'decision': 'stock clocks retained; 972 MHz not adopted',
        'serving_latency_reduction_percent': improvement,
        'adoption_threshold_percent': 5,
        'metrics': metrics,
        'different_output_hashes': changes,
        'memory_tests': memory,
        'initial_health': json.loads((control.ROOT / 'initial-health.json').read_text()),
        'final_health': control.health(),
        'new_xid_lines': [line for line in xid(final_kernel) if line not in xid(initial_kernel)],
        'final_api': json.loads((control.ROOT / 'final-api.json').read_text()),
        'config_verification': json.loads((control.ROOT / 'config-verification.json').read_text()),
        'upstream_commit': '3cf45c25de06b7cce7c26722f906d30d786ad2ae',
        'agent_sha256': hashlib.sha256(control.TOOL.read_bytes()).hexdigest(),
        'cuda_test_sha256': hashlib.sha256((control.ROOT / 'hbm_memtest').read_bytes()).hexdigest(),
        'production_backup_sha256': hashlib.sha256((control.ROOT / 'production-config-before.tar.gz').read_bytes()).hexdigest(),
        'limitations': ['Short qualification, not a 24h stability certification.',
                        'Coder390/NInfer tested; Strata not switched or benchmarked.',
                        'Code syntax checked; generated unittest suites not executed.',
                        '262144 configured context unchanged; mixed benchmark uses about 34K tokens.'],
    }
    if improvement >= 5 or any(changes.values()) or report['new_xid_lines']:
        raise RuntimeError('Report decision requires manual review of unexpected results')
    stock_status = control.run([str(control.TOOL), 'status'])
    if stock_status.count('NDIV 65') != 2:
        raise RuntimeError('Final clocks are not stock')
    report['final_metered_clocks'] = stock_status
    if not all(control.active(unit) for unit in control.SERVICES):
        raise RuntimeError('Production not active')
    target = control.ROOT / 'summary.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    paths = [control.ROOT / name for name in ('evidence', 'results', 'initial-services.json',
             'initial-health.json', 'final-api.json', 'config-verification.json', 'summary.json',
             'fbr-reviewed-3cf45c2.tar.gz', 'hbm_memtest')]
    paths += list(control.ROOT.glob('*.log')) + list(control.ROOT.glob('*.csv'))
    paths += list(control.ROOT.glob('*.py')) + list(control.ROOT.glob('*.cu'))
    archive = control.ROOT / 'qualification-evidence.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        for path in paths:
            if path.exists():
                tar.add(path, arcname=path.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum = control.ROOT / 'qualification-evidence.sha256'
    checksum.write_text(digest + '  ' + archive.name + '\n')
    user = pwd.getpwnam('ubuntu')
    for path in (target, archive, checksum):
        os.chown(path, user.pw_uid, user.pw_gid)
        os.chmod(path, 0o600)
    print(json.dumps({'decision': report['decision'], 'latency_reduction_percent': improvement,
                      'evidence_sha256': digest, 'archive': str(archive)}, indent=2))
