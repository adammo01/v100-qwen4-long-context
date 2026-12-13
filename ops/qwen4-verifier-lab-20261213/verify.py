"""Recompute scope-specific results from this run, without a GPU or service."""

import json
from pathlib import Path
from statistics import median

root = Path(__file__).resolve().parent


def load(name, n):
    data = [
        json.loads(line) for line in (root / (name + ".jsonl")).read_text().splitlines()
    ]
    assert len(data) == n
    return data


def counter(name):
    lines = (root / "counters.prom").read_text().splitlines()
    return sum(
        float(line.rsplit(" ", 1)[1])
        for line in lines
        if line.startswith("vllm:" + name + "{")
    )


prefix = load("prefix", 12)
rounds = load("rounds", 9)
assert all(x["thinking"] and x["correct"] for x in prefix + rounds)
assert all(
    x["tokens"] == 44895
    and x["cached"] == (43008 if x["stable"] and x["followup"] else 0)
    for x in prefix
)
for follow in [False, True, None]:
    a, b = [
        sum(
            x["wall"]
            for x in prefix
            if x["stable"] == stable and (follow is None or x["followup"] == follow)
        )
        for stable in [False, True]
    ]
    print("followup", follow, "totals", a, b, "ratio", a / b)
for kind in ["math", "tool", "copy"]:
    data = [x for x in rounds if x["kind"] == kind]
    print(
        kind,
        median(x["wall"] for x in data),
        median(x["decode_tps"] for x in data),
        median(x["ms_per_round"] for x in data),
    )
for kind in ["gpu", "tuned"]:
    data = load(kind, 5 if kind == "gpu" else 9)
    if kind == "gpu":
        assert all(any(data[0]["differences"][s]) for s in ["2", "3"])
        continue
    assert all(not any(a) for x in data for a in x["differences"].values())
    for n in [1, 2, 4]:
        print(
            "GDN",
            n,
            [
                median(x["median_us"][c] for x in data if x["n"] == n)
                for c in ["1", "4", "5", "6"]
            ],
        )
moe = load("moe", 12)
assert all(
    (v == 0) == (k == str(x["base"]))
    for x in moe
    for k, v in x["changed_bytes"].items()
)
print(
    "down savings",
    [
        round(1 - x["median_us"]["4"] / x["median_us"]["8"], 4)
        for x in moe
        if x["projection"] == "down"
    ],
)
for x in load("overlap", 3):
    print("overlap", x["bytes"], x["median_us"])
drafts = counter("spec_decode_num_drafts_total")
accepted = counter("spec_decode_num_accepted_tokens_total")
assert drafts * 7 == counter(
    "spec_decode_num_draft_tokens_total"
) and accepted == counter("spec_decode_num_accepted_tokens_per_pos_total")
elapsed = counter("e2e_request_latency_seconds_sum")
print(
    "tokens per round, ceiling ratio",
    1 + accepted / drafts,
    8 / (1 + accepted / drafts),
)
print(
    "requests, latency budget, prefill, decode",
    counter("request_success_total"),
    elapsed / 5,
    counter("request_prefill_time_seconds_sum"),
    counter("request_decode_time_seconds_sum"),
)
