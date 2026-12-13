"""Use real local model code only. Outputs timings and counts, never prompts or IDs."""

import argparse
import copy
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from transformers import AutoTokenizer
from segment import SegmentCache, RequestControls

assert os.environ["CUDA_VISIBLE_DEVICES"] == "" and os.environ["HF_HUB_OFFLINE"] == "1"
assert len(os.sched_getaffinity(0)) <= 2

path = "/home/ubuntu/models/Qwen4-35B-A3B-NVFP4"
tok = AutoTokenizer.from_pretrained(path, trust_remote_code=True, local_files_only=True)
raw = tok.tokenize_segment
vocab = tok.get_vocab()
args = argparse.ArgumentParser()
args.add_argument("--pairs", type=int, default=12)
args.add_argument(
    "--policy", choices=["all", "long", "special", "control"], default="special"
)
options = args.parse_args()
pairs = options.pairs


def make_cache():
    if options.policy == "control":
        return RequestControls(raw)
    return SegmentCache(raw, short_policy=options.policy)


def emit(**record):
    print(json.dumps(record), flush=True)


def encode(messages, tools=None):
    return tok.apply_chat_template(
        messages,
        tools=tools,
        enable_thinking=True,
        add_generation_prompt=True,
        tokenize=True,
        reasoning_effort="high",
        preserve_thinking=True,
        return_dict=False,
    )


def test():
    now = [0]
    cache = SegmentCache(raw, byte_limit=16384, entry_limit=16, clock=lambda: now[0])
    text = "Unit A <|im_start|>" * 20
    lit = raw(text, allow_special=False)
    sp = raw(text, allow_special=True)
    assert lit != sp
    for i, (session, salt) in enumerate(
        [("A", "a"), ("B", "a"), ("A", "b"), ("A", None), ("A", "")]
    ):
        with cache.request(session, salt):
            assert cache(text) == lit and cache.misses == 2 * i + 1
            assert cache(text, allow_special=True) == sp and cache.misses == 2 * i + 2
            cache(text).clear()
            assert cache(text) == lit
    hits = cache.hits
    with cache.request(None, "a"):
        assert cache(text) == lit
    assert cache(text) == lit and cache.hits == hits
    now[0] += 301
    with cache.request("A", "a"):
        assert cache(text) == lit and cache.hits == hits and len(cache.cache) == 1
        for i in range(500):
            x = f"{i}::" + ("item value " * 500)
            assert cache(x) == raw(x)
            assert (
                cache.retained_bytes <= cache.byte_limit
                and len(cache.cache) <= cache.entry_limit
            )
    assert cache.evicted > 0

    def threaded(session):
        with cache.request(session, "salt"):
            for i in range(50):
                assert cache(text, allow_special=bool(i % 2)) == (sp if i % 2 else lit)
        assert cache.scope.get() is None

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(threaded, ["A", "B"]))
    emit(
        case="cache",
        salt_session_special_bypass_mutation_expiry_threads=True,
        evicted=cache.evicted,
        retained=cache.retained_bytes,
        cap=cache.byte_limit,
    )

    tools = [
        dict(
            type="function",
            function=dict(
                name="lookup",
                description="check item " * 40,
                parameters=dict(
                    type="object", properties=dict(item=dict(type="string"))
                ),
            ),
        )
    ]
    img = dict(type="image_url", image_url={"url": "synthetic-only"})
    hist = [
        dict(
            role="user", content=[img, dict(type="text", text="inspect this " + text)]
        ),
        dict(
            role="assistant",
            content="",
            reasoning_content="Review first. " * 20,
            tool_calls=[
                dict(
                    type="function",
                    id="c1",
                    function=dict(name="lookup", arguments='{"item":"alpha"}'),
                )
            ],
        ),
        dict(role="tool", tool_call_id="c1", content="tool result " * 40),
        dict(role="user", content="request"),
    ]
    cache = make_cache()
    base = None
    for case in range(6):
        cur, opts = copy.deepcopy((hist, tools))
        if case == 1:
            cur[0]["content"][1]["text"] += "!"
        if case == 2:
            cur[0]["content"].append(img)
        if case == 3:
            cur[1]["reasoning_content"] += "MORE"
        if case == 4:
            cur[1]["tool_calls"][0]["function"]["arguments"] = '{"item":"beta"}'
        if case == 5:
            opts[0]["function"]["description"] += " changed"
        tok.tokenize_segment = raw
        expected = encode(cur, opts)
        if base is None:
            base = expected
        else:
            assert expected != base
        assert expected.count(vocab["<|image_pad|>"]) == (2 if case == 2 else 1)
        tok.tokenize_segment = cache
        with cache.request("A", "a"):
            assert expected == encode(cur, opts)
    emit(
        case="template",
        tool_images_reasoning_text_schema=True,
        hits=cache.hits,
        misses=cache.misses,
    )


def run(turns, layout="history"):
    hist = [dict(role="system", content="Review the following source code carefully.")]
    for i in range(turns):
        hist.extend(
            [
                dict(
                    role="user",
                    content=f"File {i}\n"
                    + "".join(
                        f"def update_{i}_{j}(cache, value):\n    return cache.get(value, {j}) + {i}\n"
                        for j in range(54)
                    ),
                ),
                dict(
                    role="assistant",
                    content=f"Checked file {i}.",
                    reasoning_content=f"File {i} reviewed.",
                ),
            ]
        )
    if layout == "single":
        hist = [
            hist[0],
            dict(role="user", content="".join(x["content"] for x in hist[1::2])),
            dict(role="assistant", content="Reviewed."),
        ]
    elif layout == "tools":
        seq = [hist[0], dict(role="user", content="Check the files.")]
        for i, content in enumerate(hist[1::2]):
            seq.append(
                dict(
                    role="assistant",
                    content="",
                    reasoning_content=f"Read file {i}",
                    tool_calls=[
                        dict(
                            type="function",
                            id=str(i),
                            function=dict(
                                name="read_file", arguments=json.dumps(dict(file=i))
                            ),
                        )
                    ],
                )
            )
            seq.append(
                dict(role="tool", tool_call_id=str(i), content=content["content"])
            )
        hist = seq + [dict(role="assistant", content="Done")]
    cache = make_cache()
    samples = [[], []]
    for pair in range(pairs + 1):
        tail = dict(
            role="user",
            content="Now evaluate " + str(pair) + ". " + ("检查未通过的原因。" * 32),
        )
        current = hist + [tail]
        ids = [None, None]
        for mode in [1, 0] if pair % 2 else [0, 1]:
            tok.tokenize_segment = cache if mode else raw
            t = time.perf_counter()
            if mode:
                with cache.request("A", "a"):
                    ids[mode] = encode(current)
            else:
                ids[mode] = encode(current)
            samples[mode].append(round(1000 * (time.perf_counter() - t), 3))
        assert ids[0] == ids[1]
    med = [statistics.median(s[1:]) for s in samples]
    emit(
        case="speed",
        layout=layout,
        policy=options.policy,
        pairs=pairs,
        turns=turns,
        tokens=len(ids[0]),
        cold_ms=[s[0] for s in samples],
        warm_median_ms=med,
        speedup=round(med[0] / med[1], 2),
        retained=cache.retained_bytes,
        control_peak=getattr(cache, "peak", None),
        cap=cache.byte_limit,
        entries=len(cache.cache),
        hits=cache.hits,
        misses=cache.misses,
        bypass=cache.bypass,
        all_equal=True,
        times_ms=samples,
    )


if __name__ == "__main__":
    test()
    for n in (12, 75, 200, 315):
        run(n)
