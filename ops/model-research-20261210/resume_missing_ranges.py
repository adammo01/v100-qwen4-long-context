"""Recover interrupted HTTPS weight downloads with bounded range requests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import requests

ROOT = Path("D:/AI-Models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a")
manifest = json.loads((ROOT / "DOWNLOAD-VERIFICATION.json").read_text())

def recover(f):
    target = ROOT / f["path"]
    if target.is_file() or not f["path"].endswith(".safetensors"):
        return
    candidates = list((ROOT / ".cache/huggingface/download").glob(f"*.{f['sha256']}.incomplete"))
    if len(candidates) != 1:
        raise RuntimeError("Require exactly one existing sequential HTTPS partial")
    partial = candidates[0]
    while partial.stat().st_size < f["size"]:
        start = partial.stat().st_size
        end = min(f["size"] - 1, start + 128 * 1024**2 - 1)
        for attempt in range(8):
            try:
                url = (f"https://huggingface.co/{manifest['repo_id']}/resolve/"
                       f"{manifest['revision']}/{f['path']}?download=true&offset={start}")
                with requests.get(url, headers={"Range": f"bytes={start}-{end}"},
                                  stream=True, timeout=(15, 30)) as response:
                    if response.status_code != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{f['size']}":
                        raise RuntimeError(f"Invalid range response: {response.status_code}")
                    with partial.open("ab") as stream:
                        for chunk in response.iter_content(1024**2):
                            stream.write(chunk)
                if partial.stat().st_size != end + 1:
                    raise RuntimeError("Incomplete range response")
                print(f"{f['path']}: {end+1}/{f['size']}", flush=True)
                break
            except Exception as exc:
                with partial.open("r+b") as stream:
                    stream.truncate(start)
                print(f"Retry {attempt+1}: {type(exc).__name__}", flush=True)
                if attempt == 7:
                    raise
                time.sleep(2)
    h = hashlib.sha256()
    with partial.open("rb") as stream:
        while chunk := stream.read(8 * 1024**2):
            h.update(chunk)
    if h.hexdigest() != f["sha256"]:
        raise RuntimeError(f"Recovered shard hash mismatch: {f['path']}")
    partial.replace(target)
    print(f"Recovered and SHA256 verified: {f['path']}", flush=True)

with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(recover, manifest["files"]))
subprocess.run([sys.executable, "-u", str(Path(__file__).with_name("download_candidate.py"))], check=True)
