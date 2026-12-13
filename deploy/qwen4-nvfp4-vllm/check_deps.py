import re, subprocess, sys
from importlib import metadata

META = None
import glob, os
for p in glob.glob("/home/ubuntu/vllm-venv/lib/python3.12/site-packages/*.dist-info/METADATA"):
    base = os.path.basename(os.path.dirname(p)).lower()
    if base.startswith("1cat") or base.startswith("vllm"):
        META = p
        break
print("META:", META)

reqs = []
for line in open(META, encoding="utf-8", errors="replace"):
    if line.startswith("Requires-Dist:"):
        spec = line.split(":", 1)[1].strip()
        name = re.split(r"[\s;<>=!~\[]", spec, 1)[0]
        reqs.append((name, spec))

def ver(n):
    try:
        return metadata.version(n)
    except Exception:
        return None

missing = []
present = []
for name, spec in reqs:
    v = ver(name)
    if v is None:
        missing.append((name, spec))
    else:
        present.append((name, v, spec))

print("\n=== 已满足 (%d) ===" % len(present))
for n, v, s in present:
    print(f"  {n:34s} {v:20s} (need {s.split(';')[0][len(n):].strip() or 'any'})")

print("\n=== 缺失 (%d) ===" % len(missing))
for n, s in missing:
    print(f"  {n:34s} {s.split(';')[0]}")
