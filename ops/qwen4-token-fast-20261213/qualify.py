"""Run isolated HF copies through identical workloads. No model weights or user sessions."""

import os
import json
import statistics
import random
import time
import itertools
from concurrent.futures import ThreadPoolExecutor
from transformers import AutoTokenizer
from cases import history, single
from build import ROOT, NAME, sha, CONTROLS

assert os.environ["CUDA_VISIBLE_DEVICES"] == "" and os.environ["HF_HUB_OFFLINE"] == "1"
folders = ["before", "fixed", "candidate"]
toks = [
    AutoTokenizer.from_pretrained(
        str(ROOT / f), trust_remote_code=True, local_files_only=True
    )
    for f in folders
]


def emit(**kw):
    print(json.dumps(kw), flush=True)


def encode(t, msgs, **kw):
    return t.apply_chat_template(
        msgs,
        **dict(
            dict(
                tokenize=True,
                add_generation_prompt=True,
                enable_thinking=True,
                reasoning_effort="high",
                preserve_thinking=True,
                return_dict=False,
            ),
            **kw,
        ),
    )


def same(msgs, **kw):
    expected = encode(toks[0], msgs, **kw)
    for t in toks[1:]:
        assert expected == encode(t, msgs, **kw)


def equivalent():
    raw = toks[0]
    rng = random.Random(1482)
    from types import SimpleNamespace

    strings = (
        list(raw.special_tokens)
        + list(CONTROLS)
        + ["", "中文🙃", "🤖\ud800\x00", "e\u0301", "</think><think>"]
    )
    for _ in range(800):
        strings.append(
            "".join(rng.choices(strings[:295], k=3))
            + rng.choice(["\n", "0", "测试", "\udf00"])
        )
    for text in strings:
        for flag in [False, True]:
            parts = [SimpleNamespace(text=text, allow_special=flag)]
            expected = raw._encode_chat_segments(parts)
            for t in toks[1:]:
                assert expected == t._encode_chat_segments(parts)
    for t in toks[1:]:
        assert set(t._q4_static_controls) == set(CONTROLS)
        assert all(
            list(v) == raw.tokenize_segment(k, allow_special=True)
            for k, v in t._q4_static_controls.items()
        )
    tools = [
        dict(
            type="function",
            function=dict(
                name="read",
                description="Inspect <think>.",
                parameters=dict(
                    type="object", properties=dict(file=dict(type="string"))
                ),
            ),
        )
    ]
    compound = history(3, "tool")
    compound[-1]["content"] = [
        dict(type="image_url", image_url=dict(url="example"))
    ] * 8 + [dict(type="text", text="".join(strings[:295]))]
    for effort, preserve in itertools.product(
        ["off", "low", "high", "xhigh"], [False, True]
    ):
        same(
            compound,
            tools=tools,
            enable_thinking=effort != "off",
            reasoning_effort=effort,
            preserve_thinking=preserve,
        )
    same(
        [compound, history(1)],
        tools=tools,
        return_dict=True,
        padding=True,
        truncation=True,
        max_length=1500,
    )
    same(compound, tools=tools, tokenize=False)
    ref = encode(raw, compound, tools=tools)
    assert ref.count(raw.get_vocab()["<|image_pad|>"]) == 8

    def thread(i):
        t = toks[i % 2 + 1]
        ids = encode(t, compound, tools=tools)
        assert ids == ref
        ids.clear()
        assert encode(t, compound, tools=tools) == ref

    with ThreadPoolExecutor(max_workers=4) as e:
        list(e.map(thread, range(24)))
    emit(
        test="equivalence",
        segments=len(strings) * 2,
        templates=10,
        threads=4,
        passed=True,
        versions={f: sha(ROOT / f / NAME) for f in folders},
    )


def bench(layout, msgs, n):
    times = [[], [], []]
    orders = list(itertools.permutations(range(3)))
    for i in range(n + 1):
        ids = [None] * 3
        for mode in orders[i % 6]:
            start = time.perf_counter()
            ids[mode] = encode(toks[mode], msgs)
            dt = (time.perf_counter() - start) * 1000
            if i:
                times[mode].append(round(dt, 4))
        assert ids[0] == ids[1] == ids[2]
    emit(
        case=layout,
        tokens=len(ids[0]),
        median_ms=[statistics.median(x) for x in times],
        runs=n,
        matched=True,
        samples=times,
    )


equivalent()
for layout, msgs, n in [
    ("short", history(1, "short"), 96),
    ("code", history(75), 24),
    ("tool", history(75, "tool"), 24),
    ("single", single(), 24),
    ("large", history(300), 18),
    ("dense", history(1000, "short"), 12),
]:
    bench(layout, msgs, n)
