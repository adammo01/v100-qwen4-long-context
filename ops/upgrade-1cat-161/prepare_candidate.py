"""Patch only the isolated 1.6.1 environment; retain the live 1.6.0 tree."""
import hashlib
import json
import shutil
from pathlib import Path

STATE = Path('/home/ubuntu/upgrade-1cat-20261210')
ROOT = Path('/home/ubuntu/vllm-161-venv/lib/python3.12/site-packages/vllm')
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
worker = ROOT / 'v1/worker/gpu_worker.py'
source = worker.read_text()
anchor = '            self.requested_memory = request_memory(init_snapshot, self.cache_config)\n'
hook = ('            # Local safety reserve: prewarm paged QSA before KV profiling.\n'
        '            if os.environ.get("VLLM_QWEN4_QSA_RUNTIME_PREWARM") == "1":\n'
        '                from .qsa_runtime_prewarm import prewarm_qwen4_qsa\n'
        '                prewarm_qwen4_qsa(self.model_config, self.cache_config)\n')
assert source.count(anchor) == 1 and 'prewarm_qwen4_qsa(self.model_config' not in source
manifest = {'worker_upstream_sha256': sha(worker)}
shutil.copy2(worker, STATE / 'gpu_worker.161-upstream.py')
patched = source.replace(anchor, anchor + hook)
compile(patched, str(worker), 'exec')
worker.write_text(patched)
helper = worker.with_name('qsa_runtime_prewarm.py')
shutil.copy2('/home/ubuntu/qwen4-longctx-qualification-20261205/qsa_runtime_prewarm.py', helper)
manifest.update(worker_patched_sha256=sha(worker), helper_sha256=sha(helper))
manifest['version'] = '1.6.1+cu128'
manifest['wheel_sha256'] = sha(next(STATE.glob('*.whl')))
(STATE / 'candidate-manifest.json').write_text(json.dumps(manifest, indent=2))

launcher = Path('/home/ubuntu/serve_vllm_tp2.sh').read_text()
assert '/home/ubuntu/vllm-venv/bin/vllm' in launcher
launcher = launcher.replace('/home/ubuntu/vllm-venv/bin/vllm', '/home/ubuntu/vllm-161-venv/bin/vllm')
launcher = launcher.replace('/home/ubuntu/vllm-venv/lib/', '/home/ubuntu/vllm-161-venv/lib/')
launcher = launcher.replace('1Cat-vLLM 1.6.0', '1Cat-vLLM 1.6.1')
(STATE / 'serve.candidate.sh').write_text(launcher)
print(json.dumps(manifest))
