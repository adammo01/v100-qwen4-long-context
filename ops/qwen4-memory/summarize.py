"""Whitelist the measured A/B data; do not export model paths or API IDs."""
import argparse
import json
import re
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    result = {'limitations': [
        'The 256K requests were deliberately cancelled; neither completed successfully in these trials.',
        'No full 1M request or 768K-plus-image request was submitted after the safety gate stopped the trial.',
        'GPU memory.used includes allocator caches; the stop condition is conservative and is not evidence of actual OOM.',
        'Pool capacity reported by startup profiling is not an end-to-end context stability result.',
        'The large-hot-cache trial also reduced prefill batch from 4096 to 2048; timing cannot isolate the hot-cache effect.'
    ], 'trials': []}
    for folder in (args.directory, args.directory / 'hot-cache-trial'):
        if not folder.exists():
            continue
        trial = {'name': folder.name, 'retrieval': [], 'vision': [], 'decode': []}
        events = [json.loads(l) for l in (folder / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
        trial['state_changes'] = [{k:e[k] for k in ('event','time','name','context','kernel','admission_budget','health','ttft64') if k in e} for e in events if e['event'] in (
            'candidate_start', 'restored', 'restore_start', 'hot_trial_not_fast_enough',
            'experiment_failed', 'hot_experiment_failed', 'experiment_passed',
            'hot_experiment_passed', 'capacity_path_too_slow', 'RESTORE_FAILED')]
        trial['whole_run_peak_gpu_used_mib'] = [0, 0]
        for event in events:
            if event['event'] == 'retrieval_result':
                trial['retrieval'].append({'name': event['name'], **event['result']})
            if event['event'] == 'vision_result':
                trial['vision'].append({k: event[k] for k in ('name', 'status', 'seconds', 'passed')})
            if event['event'] == 'resources':
                for i, row in enumerate(event['gpu'].splitlines()):
                    trial['whole_run_peak_gpu_used_mib'][i] = max(trial['whole_run_peak_gpu_used_mib'][i], int(row.split(',')[1]))
        for file in folder.glob('*decode.jsonl'):
            for line in file.read_text(encoding='utf-8').splitlines():
                row = json.loads(line)
                trial['decode'].append({'name': file.stem, **{k:row[k] for k in ('concurrency','wall_s','request_aggregate_tps','health')},
                    'requests': [{k:r[k] for k in ('ttft_s','elapsed_s','decode_tps','passed') if k in r} for r in row['results']]})
        stop_reason = folder / 'stop-reason.txt'
        if stop_reason.exists():
            trial['intentional_stop_reason'] = stop_reason.read_text(encoding='utf-8')
        stop_reason = folder / 'safety-stop.json'
        if stop_reason.exists():
            trial['safety_stop'] = json.loads(stop_reason.read_text(encoding='utf-8'))
        trial['startup_profiles'] = []
        for engine in folder.glob('host-*/engine.log'):
            log = engine.read_text(encoding='utf-8', errors='replace')
            capacities = re.findall(r'GPU KV cache size:\s*([\d,]+) tokens', log)
            pools = re.findall(r'Host KV pinned pool: payload=(\d+) allocation=(\d+)', log)
            trial['startup_profiles'].append({
                'name': engine.parent.name,
                'reported_kv_tokens': sorted({int(v.replace(',', '')) for v in capacities}),
                'host_pool_bytes_per_worker': sorted({int(v[1]) for v in pools}),
                'oom_marker_present': bool(re.search(r'out of memory|EngineDeadError', log, re.I))
            })
        result['trials'].append(trial)
    restored = args.directory / 'restored-verification.json'
    if restored.exists():
        result['restored_verification'] = json.loads(restored.read_text(encoding='utf-8'))
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
