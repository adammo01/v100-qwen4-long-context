"""Fetch the small official release-recommended draft, pinned to one revision."""
import hashlib
import json
import urllib.request
from pathlib import Path

repo = 'RadixArk/Qwen4-35B-A3B-Dflash2'
revision = '162f0a55c9d0649a91eaf7d4514df15f6c5c95c8'
root = Path('/home/ubuntu/models/Qwen4-35B-A3B-Dflash2-' + revision[:8])
root.mkdir(exist_ok=True)
info = json.load(urllib.request.urlopen(f'https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true', timeout=60))
assert info['sha'] == revision
files = {x['rfilename']: x for x in info['siblings']}
manifest = {'repo': repo, 'revision': revision, 'files': {}}
for name in ('config.json', 'model.safetensors', 'LICENSE', 'README.md'):
    meta = files[name]
    target = root / name
    expected = meta.get('lfs', {}).get('sha256')
    if target.exists():
        data = target.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        git_blob = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
        assert len(data) == meta['size'] and (
            digest == expected if expected else git_blob == meta['blobId']
        ), f'Existing {name} requires manual inspection'
    else:
        part = target.with_suffix(target.suffix + '.part')
        digestor = hashlib.sha256()
        count = 0
        with urllib.request.urlopen(f'https://huggingface.co/{repo}/resolve/{revision}/{name}', timeout=180) as response, part.open('wb') as out:
            while chunk := response.read(4 * 1024 * 1024):
                out.write(chunk)
                digestor.update(chunk)
                count += len(chunk)
        assert count == meta['size'], (name, count, meta['size'])
        digest = digestor.hexdigest()
        assert not expected or digest == expected, f'Hash mismatch for {name}'
        part.replace(target)
    manifest['files'][name] = {'size': target.stat().st_size, 'sha256': digest}
    print(name, manifest['files'][name], flush=True)
(root / 'download-manifest.json').write_text(json.dumps(manifest, indent=2))
