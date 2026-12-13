"""Promote only after functional/extended qualification and matched benchmarks."""
import json
import hashlib
import os
import shutil
import urllib.request
from pathlib import Path

s = Path('/home/ubuntu/upgrade-1cat-20261210')
manifest = json.loads((s / 'candidate-manifest.json').read_text())
package = Path('/home/ubuntu/vllm-161-venv/lib/python3.12/site-packages/vllm')
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(package / 'v1/worker/gpu_worker.py') == manifest['worker_patched_sha256']
guard = Path('/home/ubuntu/qwen4-longctx-qualification-20261205/admission_guard.py')
assert guard.read_bytes() == (s / 'admission_guard.before.py').read_bytes()
assert (s / 'QUALIFIED').exists() and (s / 'EXTENDED_QUALIFIED').exists()
summary = json.loads((s / 'summary.json').read_text())
assert summary['1.6.1']['high']['passed'] and summary['1.6.1']['high_c2']['passed']
assert summary['1.6.1']['high']['median_decode_tps'] > summary['1.6.0']['high']['median_decode_tps']
assert summary['1.6.1']['high_c2']['aggregate_tps'] > summary['1.6.0']['high_c2']['aggregate_tps']
assert urllib.request.urlopen('http://127.0.0.1:8084/health', timeout=10).status == 200
models = json.load(urllib.request.urlopen('http://127.0.0.1:8084/v1/models', timeout=10))
assert models['data'][0]['max_model_len'] == 524288
html = Path('/home/ubuntu/v100-monitor/index.html')
source = html.read_text()
needle = '<span>MTP 接受 <b>'
assert source.count(needle) == 1
live = Path('/home/ubuntu/serve_vllm_tp2.sh')
assert live.read_bytes() == (s / 'serve.before.sh').read_bytes(), 'Launcher changed outside this upgrade'
staged = live.with_name('serve_vllm_tp2.sh.upgrade-tmp')
staged.write_bytes((s / 'serve.candidate.sh').read_bytes())
staged.chmod(live.stat().st_mode)
os.replace(staged, live)

# The acceptance counters apply to both MTP and DFlash; avoid a misleading MTP label.
shutil.copy2(html, s / 'monitor-index.before.html')
new = html.with_name('index.html.upgrade-tmp')
new.write_text(source.replace(needle, '<span>投机接受 <b>'))
new.chmod(html.stat().st_mode)
os.replace(new, html)
manifest.update(launcher_sha256=sha(live), admission_sha256=sha(guard),
    protocol_sha256=sha(package / 'entrypoints/openai/engine/protocol.py'))
(s / 'candidate-manifest.json').write_text(json.dumps(manifest, indent=2))
(s / 'ACCEPTED').write_text('1.6.1 DFlash2-7 qualified and promoted; original 1.6.0 environment retained.\n')
print('Promoted default launcher and generic speculation label; rollback environments retained.')
