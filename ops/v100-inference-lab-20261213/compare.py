"""Compare three schedules for eight lookups. Run on the idle V100 host."""

import json
import random
import time
from pathlib import Path
import shared_batch as sb
import probe


def measure(rep, mode):
    rng = random.Random(20261213 + rep)
    data = [
        f"REG-{i:04d} stored result {rng.randrange(100000, 999999)} warehouse {rng.randrange(100, 999)} archived.\n"
        for i in range(1250)
    ]
    ids = [31, 194, 337, 488, 572, 792, 977, 1194]
    # A unique leading marker prevents the preceding benchmark from warming this run.
    doc = f"Archive {rep}-{mode}\n" + "".join(data)
    questions = [
        f"REG-{i:04d}: What is its stored result? Reply with the six digits only."
        for i in ids
    ]
    expected = [data[i].split()[3] for i in ids]
    first = mode == "query_first"
    width = 4 if mode == "parallel" else 1
    before = probe.require_idle()
    ecc = probe.ecc()
    started = time.monotonic()
    if mode == "records":
        keyed = [dict(key=f"REG-{i:04d}", question=q) for i, q in zip(ids, questions)]
        results = list(sb.records(sb.LOCAL, doc, keyed, 1024, 4))
    else:
        results = list(
            sb.batch(sb.LOCAL, doc, questions, 1024, width, question_first=first)
        )
    elapsed = time.monotonic() - started
    correct = sum(
        r["answer"].strip() == exp and r["thinking"]
        for r, exp in zip(results, expected)
    )
    after = probe.state()
    stats = dict(
        rep=rep,
        mode=mode,
        elapsed=round(elapsed, 4),
        correct=correct,
        values_correct=sum(
            r["thinking"] and r["answer"].strip() in (exp, "**" + exp + "**")
            for r, exp in zip(results, expected)
        ),
        cached=sum(r["cached"] for r in results),
        prompt=sum(r["prompt"] for r in results),
        generated=sum(r["completion"] for r in results),
        before=before,
        after=after,
        ecc_before=ecc,
        ecc_after=probe.ecc(),
        tasks=results,
        expected=expected,
    )
    with out.open("a") as f:
        print(json.dumps(stats), file=f)
    print(
        rep,
        mode,
        stats["elapsed"],
        correct,
        stats["cached"],
        stats["prompt"],
        stats["generated"],
        flush=True,
    )
    if (
        stats["ecc_after"] != ecc
        or before["num_preemptions_total"] != after["num_preemptions_total"]
    ):
        raise RuntimeError("Functional or stability check failed")
    time.sleep(1)


if __name__ == "__main__":
    probe.nv.nvmlInit()
    probe.handles = [probe.nv.nvmlDeviceGetHandleByIndex(i) for i in range(2)]
    import sys

    mode_arg = sys.argv[1] if len(sys.argv) > 1 else "paired"
    if mode_arg not in ("paired", "records"):
        raise ValueError("Expected paired or records")
    out = Path(mode_arg + ".jsonl")
    out.touch(exist_ok=False)
    for rep, order in enumerate(
        [
            ["doc_first", "parallel", "query_first"],
            ["parallel", "doc_first", "query_first"],
        ]
    ):
        for mode in ["records"] if mode_arg == "records" else order:
            measure(rep, mode)
    print("Completed", probe.q.health(), probe.ecc(), flush=True)
