"""Download a pinned research candidate; never import or execute model code."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "120")
# Avoid repeated Xet CDN TLS failures observed on this client network.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
from huggingface_hub import HfApi, snapshot_download

REPO = "nokeepai/Qwen4-35B-A3B-Unbound-NVFP4"
REVISION = "d1d4a69ad6098e41ed89793d7543860f09dcd5be"
DEST = Path("D:/AI-Models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a")
DEST.mkdir(parents=True, exist_ok=True)
api = HfApi()
info = api.model_info(REPO, revision=REVISION, files_metadata=True)
files = []
for f in info.siblings:
    files.append({"path": f.rfilename, "size": f.size,
                  "sha256": f.lfs.sha256 if f.lfs else None,
                  "git_blob_id": f.blob_id})
manifest = {"repo_id": REPO, "revision": info.sha, "files": files,
            "expected_bytes": sum(f["size"] or 0 for f in files),
            "status": "downloading", "model_code_executed": False}
manifest_path = DEST / "DOWNLOAD-VERIFICATION.json"
def save():
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
save()
remaining = sum(max(0, (f["size"] or 0) - ((DEST / f["path"]).stat().st_size
                if (DEST / f["path"]).is_file() else 0)) for f in files)
if shutil.disk_usage(DEST).free < remaining + 15 * 1024**3:
    raise RuntimeError("Insufficient free space, preserving 15 GiB headroom")
print(json.dumps({"repo": REPO, "revision": info.sha, "bytes": manifest["expected_bytes"],
                  "destination": str(DEST)}), flush=True)
for attempt in range(1, 6):
    try:
        snapshot_download(repo_id=REPO, revision=REVISION,
                          local_dir=str(DEST), max_workers=3)
        break
    except Exception as exc:
        print(f"Attempt {attempt} failed: {type(exc).__name__}: {exc}", flush=True)
        if attempt == 5:
            manifest["status"] = "download_failed"
            save()
            raise
        time.sleep(15)
manifest["status"] = "verifying"
save()
for f in files:
    p = DEST / f["path"]
    if not p.is_file() or p.stat().st_size != f["size"]:
        raise RuntimeError(f"Size mismatch: {f['path']}")
    h = hashlib.sha256() if f["sha256"] else hashlib.sha1()
    if not f["sha256"]:
        h.update(f"blob {f['size']}\0".encode())
    with p.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            h.update(chunk)
    expected = f["sha256"] or f["git_blob_id"]
    if h.hexdigest() != expected:
        raise RuntimeError(f"Hash mismatch: {f['path']}")
    f["verified"] = True
    print(f"Verified {f['path']}", flush=True)
    save()
manifest["status"] = "complete_verified"
save()
print("COMPLETE: all files match the pinned Hub revision; model not loaded.", flush=True)
