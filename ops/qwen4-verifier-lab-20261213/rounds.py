"""Measure accepted lengths on completed, checkable high-thinking requests."""

import json
import time
import re
import urllib.request

BASE = "http://127.0.0.1:8084"


def metrics():
    with urllib.request.urlopen(BASE + "/metrics", timeout=5) as f:
        s = f.read().decode()

    def total(k):
        values = re.findall(r"^vllm:" + k + r"\{[^\n]*\}\s+([0-9.eE+-]+)$", s, re.M)
        assert values, k
        return sum(map(float, values))

    assert not (total("num_requests_running") or total("num_requests_waiting"))
    return [
        total(k)
        for k in [
            "request_success_total",
            "spec_decode_num_drafts_total",
            "spec_decode_num_accepted_tokens_total",
            "num_preemptions_total",
        ]
    ]


def test(kind, seed):
    before = metrics()
    prompt = "Write a JSON array of the squares of integers 1 to 12. No other text."
    expected = [x * x for x in range(1, 13)]
    extra = {}
    if kind == "copy":
        expected = [f"source/lib/schemas/row_{i:03d}.py" for i in range(24)]
        prompt = (
            "Copy the following JSON array exactly as given, preserving order. Return JSON only.\n"
            + json.dumps(expected)
        )
    elif kind == "tool":
        prompt = (
            "Use lookup_ticket once for ticket INC-7391 and do not guess its status."
        )
        expected = {"ticket_id": "INC-7391"}
        extra = dict(
            tool_choice="auto",
            tools=[
                dict(
                    type="function",
                    function=dict(
                        name="lookup_ticket",
                        description="Look up a ticket.",
                        parameters=dict(
                            type="object",
                            properties=dict(ticket_id=dict(type="string")),
                            required=["ticket_id"],
                        ),
                    ),
                )
            ],
        )
    body = dict(
        model="Qwen4-35B-A3B-NVFP4",
        messages=[dict(role="user", content=prompt)],
        chat_template_kwargs=dict(enable_thinking=True, reasoning_effort="high"),
        seed=seed,
        temperature=1.0,
        top_p=0.95,
        top_k=20,
        max_tokens=1500,
        **extra,
    )
    req = urllib.request.Request(
        BASE + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    t = time.perf_counter()
    with urllib.request.urlopen(req, timeout=90) as f:
        r = json.load(f)
    wall = time.perf_counter() - t
    time.sleep(0.35)
    after = metrics()
    count, n, k, preempt = (b - a for a, b in zip(before, after))
    if count != 1 or n < 1 or preempt:
        raise RuntimeError("other traffic or unusable metrics")
    c = r["choices"][0]
    m = c["message"]
    passed = False
    try:
        if kind == "tool":
            calls = m["tool_calls"]
            f = calls[0]["function"]
            passed = (
                len(calls) == 1
                and f["name"] == "lookup_ticket"
                and json.loads(f["arguments"]) == expected
            )
        else:
            passed = (
                json.loads(
                    m["content"]
                    .strip()
                    .removeprefix("```json")
                    .removesuffix("```")
                    .strip()
                )
                == expected
            )
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        pass
    u = r["usage"]
    thinking = bool(m.get("reasoning_content") or m.get("reasoning"))
    elapsed = u["timings"]["decode_s"]
    record = dict(
        kind=kind,
        seed=seed,
        thinking=thinking,
        correct=passed,
        finish=c["finish_reason"],
        wall=round(wall, 4),
        timings=u["timings"],
        tokens=u["completion_tokens"],
        drafts=n,
        accepted=k,
        per_round=round(k / n, 3),
        ms_per_round=round(elapsed * 1000 / n, 3),
        decode_tps=round((u["completion_tokens"] - 1) / elapsed, 2),
    )
    print(json.dumps(record), flush=True)


if __name__ == "__main__":
    for i in range(3):
        for kind in ("math", "tool", "copy"):
            test(kind, 20261213 + i)
