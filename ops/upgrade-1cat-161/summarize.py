"""Export aggregate qualification evidence without synthetic reasoning text."""
import json
import statistics
from pathlib import Path

root = Path('/home/ubuntu/upgrade-1cat-20261210')
summary = {'versions': ['1.6.0+cu128', '1.6.1+cu128'],
           'upstream_commit': '2e4c06054278d186401ebf841c6216bf25ef8444',
           'changed': 'engine environment and launcher; original checkpoint and admission retained'}
for version, name in [('1.6.0', 'baseline'), ('1.6.1', 'candidate')]:
    records = json.loads((root / f'{name}.json').read_text())
    values = {}
    for thinking in (False, True):
        rows = [r for r in records if r.get('thinking') is thinking]
        values['high' if thinking else 'nonthinking_probe'] = {
            'count': len(rows), 'passed': all(r['passed'] for r in rows),
            'median_decode_tps': statistics.median(r['decode_tps'] for r in rows),
            'median_ttft_s': statistics.median(r['ttft_s'] for r in rows),
            'median_elapsed_s': statistics.median(r['elapsed_s'] for r in rows)}
    pair = records[-1]
    values['high_c2'] = {'passed': all(r['passed'] for r in pair['results']),
        'aggregate_tps': 1024 / pair['wall_s'], 'wall_s': pair['wall_s']}
    rows = [json.loads(line) for line in (root / f'{name}-8k.jsonl').read_text().splitlines()]
    values['retrieval_8k'] = [{k: row[k] for k in ('label', 'passed', 'first_token_s',
        'tokenizer_count', 'elapsed_s') if k in row} for row in rows if 'passed' in row]
    summary[version] = values
summary['improvement_percent'] = {
    mode: 100 * (summary['1.6.1'][mode]['median_decode_tps'] /
                 summary['1.6.0'][mode]['median_decode_tps'] - 1)
    for mode in ('high', 'nonthinking_probe')}
summary['high_c2_improvement_percent'] = 100 * (
    summary['1.6.1']['high_c2']['aggregate_tps'] / summary['1.6.0']['high_c2']['aggregate_tps'] - 1)
for name in ('candidate-long', 'candidate-mixed'):
    rows = [json.loads(line) for line in (root / f'{name}.jsonl').read_text().splitlines()]
    keys = ('label', 'passed', 'first_token_s', 'first_content_s', 'elapsed_s',
            'tokenizer_count', 'usage', 'done')
    extracted = []
    for row in rows:
        if 'passed' in row:
            extracted.append({k: row[k] for k in keys if k in row})
        for field in ('long', 'short'):
            if field in row:
                extracted.append({k: row[field][k] for k in keys if k in row[field]})
    summary[name] = extracted
summary['functional_checks'] = {k: v[0] for k, v in json.loads((root / 'acceptance.json').read_text()).items()}
summary['profile'] = json.loads((root / 'candidate-manifest.json').read_text()).get('speculation', 'MTP4')
if (root / 'mtp/summary.json').exists():
    summary['1.6.1_mtp4_reference'] = json.loads((root / 'mtp/summary.json').read_text())['1.6.1']
if (root / 'candidate-long-high.json').exists():
    summary['long_high_512_output'] = [{k: v for k, v in row.items() if k != 'text'}
        for row in json.loads((root / 'candidate-long-high.json').read_text())]
if (root / 'candidate-independent.jsonl').exists():
    summary['independent_256k_c2'] = [{k: row[k] for k in (
        'label', 'passed', 'first_token_s', 'elapsed_s', 'tokenizer_count', 'usage') if k in row}
        for line in (root / 'candidate-independent.jsonl').read_text().splitlines()
        if 'passed' in (row := json.loads(line))]
for name in ('native-vision-results', 'admission-live-results'):
    if (root / f'{name}.json').exists():
        summary[name] = {key: (value.get('status') if isinstance(value, dict) else
            value[0] if isinstance(value, list) else value)
            for key, value in json.loads((root / f'{name}.json').read_text()).items()}
(root / 'summary.json').write_text(json.dumps(summary, indent=2))
print(json.dumps(summary, indent=2))
