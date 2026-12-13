"""Recompute the release statistics from the captured, content-free samples."""

import json
import statistics
from pathlib import Path

root = Path(__file__).resolve().parent


def load(name, n):
    rows = [
        json.loads(line) for line in (root / (name + ".jsonl")).read_text().splitlines()
    ]
    assert len(rows) == n
    return rows


def stats(aa, bb):
    a, b = map(statistics.median, (aa, bb))
    print(f"{a:.3f} -> {b:.3f} ms, {(1 - b / a) * 100:.1f}% less, {a / b:.2f}x")


assert [r["tokens"] for r in load("boundary", 3) if r["all_equal"]] == [
    524287,
    524288,
    524289,
]
offline = load("qual", 7)
assert offline[0]["passed"]
for r in offline[1:]:
    assert r["matched"]
    print("CPU", r["case"], end=" ")
    stats(r["samples"][0], r["samples"][2])
for a, b in zip(load("old", 5), load("new", 5), strict=True):
    assert all(a[k] == b[k] for k in ("digest", "case", "tokens"))
    print("HTTP", a["case"], end=" ")
    stats(a["samples"], b["samples"])
old, new = load("chat-old", 13), load("chat-new", 13)
for a, b in zip(old, new, strict=True):
    for r in [a, b]:
        assert r["correct"] and r["thinking"] == ["reasoning_content"] and r["done"]
    assert a["prompt"] == b["prompt"]
print(
    "warm outputs and cached tokens",
    [{(r["output"], r["cached"]) for r in rows[1:]} for rows in (old, new)],
)
for key in ("first_ms", "total_ms"):
    print(key, end=" ")
    stats([r[key] for r in old[1:]], [r[key] for r in new[1:]])

for a, b in zip(load("old", 5), load("repeat", 5), strict=True):
    assert all(a[k] == b[k] for k in ("digest", "case", "tokens"))
    print("Repeat HTTP", a["case"], end=" ")
    stats(a["samples"], b["samples"])
repeat = load("chat-repeat", 13)
for r in repeat:
    assert r["correct"] and r["done"] and r["thinking"] == ["reasoning_content"]
    assert r["prompt"] == 13184 and r["output"] == 38
for key in ("first_ms", "total_ms"):
    print("repeat", key, end=" ")
    stats([r[key] for r in old[1:]], [r[key] for r in repeat[1:]])
assert all(r["thinking"] and r["correct"] for r in load("rounds-new", 9))
