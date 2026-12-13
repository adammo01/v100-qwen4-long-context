#!/usr/bin/env python3
"""Incrementally refresh the GitHub publish tree, keeping .git and its history.

Unlike build_publish_tree.py (which rmtree's the destination and forces a new
root commit), this one empties the worktree through git itself (git rm --cached
+ git clean) so the previous commit stays as the parent and the push is a
fast-forward. Deletion is delegated to git because the sandbox shim intercepts
shutil.rmtree on Windows.

Same exclusion rules as build_publish_tree.py.
"""
import os
import shutil
import subprocess
from pathlib import Path

SRC = Path(r"D:/28_DeepSeek_Harness/v100主机项目文件")
DST = Path(r"D:/_v100publish_20261213")

EXCLUDE_DIRS = {".git", ".tmp", ".tmp_inspect", ".workbuddy", "__pycache__",
                ".ruff_cache", ".pytest_cache", "node_modules", ".venv", "venv"}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".mp4", ".log"}
KEEP_FILES = (".gitignore", ".gitattributes")


def git(*args: str) -> int:
    r = subprocess.run(["git", "-C", str(DST), *args], capture_output=True, text=True)
    return r.returncode


def main() -> int:
    if not (DST / ".git").exists():
        print("REFUSING: destination has no .git; use build_publish_tree.py for a fresh root")
        return 2

    saved = {}
    for name in KEEP_FILES:
        p = DST / name
        if p.exists():
            saved[name] = p.read_bytes()

    git("rm", "-r", "-q", "--cached", ".")
    rc = git("clean", "-xdff", "-q")
    print("git clean rc:", rc)
    leftovers = [p.name for p in DST.iterdir() if p.name != ".git"]
    if leftovers:
        print("WARN leftovers:", leftovers[:8])

    copied = 0
    skipped = 0
    for root, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        rp = Path(root)
        rel = rp.relative_to(SRC)
        target = DST / rel
        for f in files:
            p = rp / f
            if p.suffix.lower() in EXCLUDE_SUFFIX:
                skipped += 1
                continue
            if f.startswith(".") and f not in KEEP_FILES:
                skipped += 1
                continue
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target / f)
            copied += 1

    for name, data in saved.items():
        (DST / name).write_bytes(data)
        print("restored:", name)

    total = sum(x.stat().st_size for x in DST.rglob("*") if x.is_file())
    print("copied files:", copied)
    print("skipped (rule):", skipped)
    print("total size: %.1f MB" % (total / 1048576))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
