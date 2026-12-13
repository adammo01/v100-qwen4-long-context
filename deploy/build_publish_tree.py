#!/usr/bin/env python3
"""从工作区构建一个干净的 GitHub 发布目录。

排除项：
  - .git（历史由本地仓库保留）
  - .tmp / .tmp_inspect（含 754MB 模型与 tar）
  - .workbuddy（工作记忆：内网细节、机器信息）
  - __pycache__ / .ruff_cache / .pytest_cache
  - *.pyc / *.db / *.db-shm / *.db-wal / *.mp4（体积，非方案必需）
只拷贝，不改源目录任何内容。
"""
import shutil
from pathlib import Path

SRC = Path(r"D:/28_DeepSeek_Harness/v100主机项目文件")
DST = Path(r"D:/_v100publish_20261213")

EXCLUDE_DIRS = {".git", ".tmp", ".tmp_inspect", ".workbuddy", "__pycache__",
                ".ruff_cache", ".pytest_cache", "node_modules", ".venv", "venv"}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".mp4", ".log"}


def main():
    if DST.exists():
        shutil.rmtree(DST)
    DST.mkdir(parents=True)
    copied = 0
    skipped = []
    for root, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        rp = Path(root)
        rel = rp.relative_to(SRC)
        target = DST / rel
        for f in files:
            p = rp / f
            if p.suffix.lower() in EXCLUDE_SUFFIX:
                skipped.append(str(p.relative_to(SRC)))
                continue
            if f.startswith(".") and f not in (".gitignore",):
                # 隐藏文件除 .gitignore 外一律跳过（.env 等）
                skipped.append(str(p.relative_to(SRC)))
                continue
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target / f)
            copied += 1
    total = sum(x.stat().st_size for x in DST.rglob("*") if x.is_file())
    print("copied files:", copied)
    print("skipped (rule):", len(skipped))
    print("total size: %.1f MB" % (total / 1048576))
    print("--- skipped samples ---")
    for s in skipped[:12]:
        print("  ", s)


if __name__ == "__main__":
    import os
    main()
