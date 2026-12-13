"""Stage verified weights over SSH, reusing only hash-identical PLE shards."""
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
LOCAL = Path("D:/AI-Models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a")
HOST = "ubuntu@192.168.1.53"
REMOTE = "/home/ubuntu/models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a"
BASE = "/home/ubuntu/models/Qwen4-35B-A3B-NVFP4"
deadline = time.monotonic() + 7200
while True:
    try:
        manifest = json.loads((LOCAL / "DOWNLOAD-VERIFICATION.json").read_text())
    except json.JSONDecodeError:
        time.sleep(1)
        continue
    if manifest["status"] == "complete_verified" or "--wait" not in sys.argv:
        break
    if manifest["status"] == "download_failed" or time.monotonic() > deadline:
        raise RuntimeError("Local download failed or waiting deadline exceeded")
    time.sleep(5)
if manifest["status"] != "complete_verified":
    raise RuntimeError("Require completed local download and hash verification")
subprocess.run([sys.executable, str(HERE / "verify_layout.py")], check=True)
for f in manifest["files"]:
    p = PurePosixPath(f["path"])
    if p.is_absolute() or ".." in p.parts or '"' in f["path"] or "\n" in f["path"]:
        raise RuntimeError("Unsafe repository path")

def remote(code):
    result = subprocess.run(["ssh", "-oBatchMode=yes", HOST, "python3 -"],
                            input=code, encoding="utf-8", capture_output=True,
                            check=True)
    return json.loads(result.stdout)

prefix = "import json,hashlib,os,shutil\nfrom pathlib import Path\n"
prefix += f"m=json.loads({json.dumps(manifest)!r})\ndest=Path({REMOTE!r})\nbase=Path({BASE!r})\n"
prefix += """
def valid(p,f):
    if not p.is_file() or p.stat().st_size!=f['size']: return False
    h=hashlib.sha256() if f['sha256'] else hashlib.sha1()
    if not f['sha256']: h.update(('blob %s\\0'%f['size']).encode())
    with p.open('rb') as stream:
        while b:=stream.read(8*1024*1024): h.update(b)
    return h.hexdigest()==(f['sha256'] or f['git_blob_id'])
"""
plan = remote(prefix + """
if dest.exists() and not (dest/'STAGING-SOURCE.json').is_file():
    raise RuntimeError('Destination exists without task staging manifest')
shared=[]
for f in m['files']:
    if f['path'] in ['model-%05d-of-00011.safetensors'%n for n in range(1,6)]:
        if valid(base/f['path'],f): shared.append(f['path'])
required=0
for f in m['files']:
    if f['path'] in shared: continue
    p=dest/f['path'];part=p.with_name(p.name+'.part')
    have=p.stat().st_size if p.is_file() else (part.stat().st_size if part.is_file() else 0)
    required+=max(0,f['size']-have)
if shutil.disk_usage(dest.parent).free < required+15*1024**3:
    raise RuntimeError('Insufficient disk space after preserving 15 GiB reserve')
dest.mkdir(exist_ok=True)
(dest/'STAGING-SOURCE.json').write_text(json.dumps(dict(repo_id=m['repo_id'],revision=m['revision'],status='staging',shared_immutable_ple=shared),indent=2))
ready=[]
for f in m['files']:
    p=dest/f['path'];p.parent.mkdir(parents=True,exist_ok=True)
    if f['path'] in shared and not p.exists(): os.link(base/f['path'],p)
    if p.is_file() and p.stat().st_size==f['size']: ready.append(f['path'])
partials=[f['path'] for f in m['files'] if (dest/(f['path']+'.part')).is_file()]
print(json.dumps(dict(shared=shared,ready=ready,partials=partials,remaining_bytes=required)))
""")
print(json.dumps(plan), flush=True)
for f in manifest["files"]:
    name = f["path"]
    if name in plan["ready"]:
        continue
    source = (LOCAL / name).as_posix()
    target = REMOTE + "/" + name
    # OpenSSH reput requires an existing remote file; use put for a new one.
    verb = "reput" if name in plan["partials"] else "put"
    batch = f'{verb} "{source}" "{target}.part"\n'
    print(f"Transferring {name} ({f['size']} bytes)", flush=True)
    subprocess.run(["sftp", "-q", "-oBatchMode=yes", "-b", "-", HOST],
                   input=batch, encoding="utf-8", check=True)
    remote(prefix + f"""
p=Path({target!r});part=p.with_name(p.name+'.part')
if part.stat().st_size!={f['size']}: raise RuntimeError('Transfer size mismatch')
os.replace(part,p)
print(json.dumps(dict(renamed={name!r})))
""")
result = remote(prefix + """
bad=[f['path'] for f in m['files'] if not valid(dest/f['path'],f)]
if bad: raise RuntimeError('Hash mismatch: '+repr(bad))
state=json.loads((dest/'STAGING-SOURCE.json').read_text())
state.update(status='complete_verified',verified_files=len(m['files']),runtime_tested=False,free_bytes=shutil.disk_usage(dest).free)
(dest/'STAGING-SOURCE.json').write_text(json.dumps(state,indent=2))
(dest/'DOWNLOAD-VERIFICATION.json').write_text(json.dumps(m,indent=2))
print(json.dumps(state))
""")
(HERE / "server-staging-verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result), flush=True)
