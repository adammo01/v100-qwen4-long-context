"""Check the same synthetic high-thinking history with SSE. Report no content."""

import json
import time
import urllib.request
from cases import history
from http_bench import check, base

for i in range(13):
    check()
    messages = history(240, "short")
    messages[-1]["content"] = (
        "New question. What is 47 times 19? Respond with just the integer."
    )
    body = dict(
        model="Qwen4-35B-A3B-NVFP4",
        messages=messages,
        stream=True,
        stream_options=dict(include_usage=True),
        temperature=0,
        seed=420,
        max_tokens=512,
        chat_template_kwargs=dict(
            enable_thinking=True, reasoning_effort="high", preserve_thinking=True
        ),
    )
    req = urllib.request.Request(
        base + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    first = None
    reason = set()
    answer = ""
    usage = {}
    done = False
    with urllib.request.urlopen(req, timeout=120) as res:
        for line in res:
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                done = True
                break
            event = json.loads(data)
            usage = event.get("usage") or usage
            for c in event["choices"]:
                delta = c["delta"]
                for key in ["reasoning", "reasoning_content"]:
                    if delta.get(key):
                        reason.add(key)
                answer += delta.get("content") or ""
                if first is None and (answer or reason):
                    first = time.perf_counter() - started
    ok = answer.strip() == "893"
    print(
        json.dumps(
            dict(
                i=i,
                prompt=usage["prompt_tokens"],
                cached=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                output=usage["completion_tokens"],
                correct=ok,
                thinking=list(reason),
                done=done,
                first_ms=round(1000 * first, 2),
                total_ms=round(1000 * (time.perf_counter() - started), 2),
            )
        ),
        flush=True,
    )
    assert done and ok and reason == {"reasoning_content"}
    time.sleep(0.25)
