import json
import time
import urllib.request
import urllib.error
from pathlib import Path

base = "http://127.0.0.1:8084"
args = {
    "model": "Qwen4-35B-A3B-NVFP4",
    "chat_template_kwargs": {
        "reasoning_effort": "high",
        "enable_thinking": True,
        "preserve_thinking": True,
    },
}


def api(path, payload):
    req = urllib.request.Request(
        base + path,
        data=json.dumps({**args, **payload}).encode(),
        headers={"Content-Type": "application/json"},
    )
    return urllib.request.urlopen(req, timeout=150)


def run(messages, answer):
    t = time.monotonic()
    first = None
    reason = set()
    n = 0
    text = ""
    done = False
    usage = {}
    with api(
        "/v1/chat/completions",
        dict(
            messages=messages,
            temperature=0,
            max_tokens=2048,
            stream=True,
            stream_options={"include_usage": True},
        ),
    ) as r:
        for line in r:
            if not line.startswith(b"data:"):
                continue
            raw = line[5:].strip()
            if raw == b"[DONE]":
                done = True
                break
            ev = json.loads(raw)
            usage = ev.get("usage") or usage
            for c in ev.get("choices", []):
                d = c["delta"]
                for k in ["reasoning", "reasoning_content"]:
                    if d.get(k):
                        reason.add(k)
                        n += len(d[k])
                text += d.get("content") or ""
                if not first and (text or n):
                    first = time.monotonic() - t
    result = dict(
        reasoning_keys=list(reason),
        reasoning_chars=n,
        answer_ok=answer in text,
        done=done,
        prompt=usage.get("prompt_tokens"),
        out=usage.get("completion_tokens"),
        ttft_s=first,
        elapsed_s=round(time.monotonic() - t, 3),
    )
    print(result, flush=True)
    assert len(reason) == 1 and n > 0 and done and answer in text and result["out"]
    return text, result


messages = [
    dict(
        role="user",
        content="Compute 37 * 43. Return just the integer as your final answer.",
    )
]
reply, one = run(messages, "1591")
messages.extend(
    [
        dict(role="assistant", content=reply),
        dict(
            role="user",
            content="Add 12 to the previous answer. Return only the integer.",
        ),
    ]
)
with api("/tokenize", dict(messages=messages, add_generation_prompt=True)) as r:
    count = json.load(r)["count"]
_, two = run(messages, "1603")
print("without history reasoning", count, "after recovery", two["prompt"])
assert two["prompt"] > count
Path("stream-summary.json").write_text(
    json.dumps(dict(first=one, second=two, before_restore=count), indent=2)
)
