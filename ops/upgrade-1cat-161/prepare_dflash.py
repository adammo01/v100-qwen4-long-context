"""Keep the qualified MTP profile and prepare a bounded DFlash2-7 comparison."""
import hashlib
import json
import shutil
from pathlib import Path

state = Path('/home/ubuntu/upgrade-1cat-20261210')
draft = Path('/home/ubuntu/models/Qwen4-35B-A3B-Dflash2-162f0a55')
metadata = json.loads((draft / 'metadata.json').read_text(encoding='utf-8-sig'))
assert metadata['sha'] == '162f0a55c9d0649a91eaf7d4514df15f6c5c95c8'
expected = next(x for x in metadata['siblings'] if x['rfilename'] == 'model.safetensors')['lfs']['sha256']
assert hashlib.sha256((draft / 'model.safetensors').read_bytes()).hexdigest() == expected
assert (state / 'QUALIFIED').exists() and (state / 'summary.json').exists()
archive = state / 'mtp'
archive.mkdir(exist_ok=False)
for path in state.iterdir():
    if path.is_file() and (path.name.startswith('candidate') or path.name in (
        'summary.json', 'acceptance.json', 'acceptance.log', 'admission-live-results.json',
        'native-vision-results.json', 'native-vision.log', 'admission.log', 'QUALIFIED')):
        shutil.copy2(path, archive / path.name)
for name in ('candidate-8k.jsonl', 'candidate-long.jsonl', 'candidate-mixed.jsonl', 'candidate.json'):
    (state / name).unlink()
(state / 'QUALIFIED').unlink()
launcher = (state / 'serve.candidate.sh').read_text()
shutil.copy2(state / 'serve.candidate.sh', state / 'serve.mtp.sh')
assert launcher.count('MTP_TOKENS=${MTP_TOKENS:-4}') == 1
launcher = launcher.replace('MTP_TOKENS=${MTP_TOKENS:-4}', 'MTP_TOKENS=0 # Replaced by verified DFlash2-7 below.')
anchor = "printf 'Qwen4 launch:"
assert launcher.count(anchor) == 1
extra = ('if [[ ${MTP:-1} != 0 && ${SPECULATION:-1} != 0 ]]; then\n'
         + 'args+=(--speculative-config \'{"method":"dflash","model":"' + str(draft)
         + '","num_speculative_tokens":7}\')\n'
         + "printf 'Speculation: DFlash2-7, pinned draft 162f0a55\\n'\nfi\n")
launcher = launcher.replace(anchor, extra + anchor)
(state / 'serve.candidate.sh').write_text(launcher)
manifest = json.loads((state / 'candidate-manifest.json').read_text())
manifest.update(speculation='DFlash2-7', draft_revision=metadata['sha'], draft_sha256=expected)
(state / 'candidate-manifest.json').write_text(json.dumps(manifest, indent=2))
print('DFlash2 profile prepared; MTP qualification archived; no hardware budgets changed.')
