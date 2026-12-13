"""CPU-only checks using the exact production cache class and ASGI middleware."""

from __future__ import annotations
import ast
import asyncio
from collections import OrderedDict, namedtuple
import hashlib
import json
from pathlib import Path
import statistics
import time
import numpy as np

ROOT = Path(__file__).resolve().parent


def cache(folder):
    tree = ast.parse((ROOT / folder / "serving.py").read_text())
    cls = next(
        n
        for n in tree.body
        if isinstance(n, ast.ClassDef) and n.name == "_AssistantReasoningCache"
    )
    ns = dict(
        OrderedDict=OrderedDict, hashlib=hashlib, np=np, json=json, _token_list=list
    )
    exec(compile(ast.Module(body=[cls], type_ignores=[]), folder, "exec"), ns)
    return ns[cls.name]()


class Tokenizer:
    def get_vocab(self):
        return {"<|im_start|>": 100, "<|im_end|>": 101, "<think>": 102}

    def encode(self, *args, **kwargs):
        return [13]


def bench(turns, width, edits=True, variant="normal"):
    old, new = cache("before"), cache("candidate")
    messages, prompt, expected = [], [], []
    markers = []
    Range = namedtuple("Range", "offset length is_embed")
    for i in range(turns):
        messages.append(dict(role="user", content=str(i)))
        messages.append(
            dict(
                role="assistant",
                content=f"ok{i}",
                reasoning_content="r",
                tool_calls=[("print", {"line": i})],
            )
        )
    messages.append(dict(role="user", content="next"))
    contexts = old.prefix_digests(messages)
    for i in range(turns):
        user = [100, 11] + [200 + i] * width + [101, 13]
        prompt.extend(user)
        expected.extend(user)
        span = [100, 12, 102, 20, 21, 101, 13]
        orig = [100, 12, 102, 23] + [25] * (i % 3) + [101, 13] if edits else span
        msg = messages[2 * i + 1]
        key = (
            "ctx",
            "s",
            contexts[2 * i + 1],
            msg["content"],
            old._canonical_tool_calls(msg["tool_calls"]),
        )
        pos = len(expected)
        if variant == "backwards" and i == 1:
            pos = len(expected) + len(orig)
        elif variant == "backwards" and i == 2:
            pos = len(user)
        value = ("r", pos, old._token_digest(expected[:pos]), tuple(span))
        for obj in (old, new):
            obj._put_token_span(key, value)
        markers.append(Range(len(prompt) - 4, 1, None))
        prompt.extend(orig)
        expected.extend(span)
    if variant == "overlap":
        markers.append(Range(len(user) + 1, 1, None))
    if variant == "reasoning":
        messages[1]["reasoning_content"] = "different"
    if variant == "wrong":
        prompt[1] = 77
    if variant == "boundary":
        prompt[len(user) + 2] = 66

    def run(obj):
        mm = {"image": list(markers)}
        start = time.perf_counter()
        ids = obj.splice_prompt_tokens(
            messages,
            prompt,
            Tokenizer(),
            cache_salt="t" if variant == "salt" else "s",
            mm_placeholders=mm,
            max_model_len=len(prompt) if variant == "limit" else 524288,
        )
        return (time.perf_counter() - start) * 1000, ids, mm

    times = []
    for _ in range(3 if turns >= 32 else 1):
        a, x, m = run(old)
        b, y, n = run(new)
        assert x == y and m == n, variant
        if variant == "normal":
            assert x == expected
        if variant in ("salt", "wrong"):
            assert x == prompt
        times.append((a, b))
    if turns >= 32:
        a, b = map(statistics.median, zip(*times))
        print(
            json.dumps(
                dict(
                    turns=turns,
                    tokens=len(prompt),
                    edits=edits,
                    old_ms=round(a, 2),
                    new_ms=round(b, 2),
                    speedup=round(a / b, 2),
                )
            ),
            flush=True,
        )


async def check_guard():
    ns = {}
    exec((ROOT / "candidate/admission_guard.py").read_text(), ns)
    ns["normalize_image"] = lambda url: (url, 1024)
    errors = []

    async def app(scope, receive, send):
        body = json.loads((await receive())["body"])
        if scope["path"] == "/tokenize":
            await send(dict(type="http.response.start", status=200))
            await send(dict(type="http.response.body", body=b'{"count":42}'))
            return
        if "qwen.reserve_final" in scope:
            err = scope["qwen.reserve_final"](body["test_count"])
            if err:
                errors.append(err[0])
        if body.get("hold"):
            ready.set()
            await asyncio.Event().wait()
        await send(dict(type="http.response.start", status=200))
        await send(dict(type="http.response.body", body=b"{}"))

    g = ns["AdmissionGuard"](app)
    g.final_count = True

    async def call(count, out=10, hold=False, vision=False, legacy=False):
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/v1/completions" if legacy else "/v1/chat/completions",
            "headers": [],
        }
        content = (
            [{"type": "image_url", "image_url": {"url": "test"}}] if vision else "hi"
        )
        raw = json.dumps(
            dict(
                messages=[dict(role="user", content=content)],
                prompt="ok",
                test_count=count,
                max_tokens=out,
                hold=hold,
            )
        ).encode()

        async def recv():
            return dict(type="http.request", body=raw)

        events = []

        async def send(event):
            events.append(event)

        await g(scope, recv, send)
        assert len(events) == 2
        status = events[0]["status"]
        if status == 429:
            assert (b"retry-after", b"5") in events[0]["headers"]
            assert (
                json.loads(events[1]["body"])["error"]["code"]
                == "token_capacity_exceeded"
            )
        return status

    assert await call(524278) == 200
    assert await call(524279) == 400
    assert await call(None) == 503
    assert await call(500000, vision=True) == 429
    ready = asyncio.Event()
    task = asyncio.create_task(call(300000, hold=True, vision=True))
    await asyncio.wait_for(ready.wait(), 2)
    assert g.reserved == 439296 and g.active == g.vision_active == 1
    assert await call(200000) == 429
    assert await call(10000) == 200
    assert await call(0, out=200000, legacy=True) == 429
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert not (g.reserved or g.active or g.vision_active or g.vision_pixels)
    g.final_count = False
    assert await call(0, out=524250) == 400
    print(
        "ASGI: exact limit, bad count, mixed chat/completion, 429, cancel, vision, fallback PASS",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(check_guard())
    for v in (
        "normal",
        "wrong",
        "backwards",
        "limit",
        "overlap",
        "salt",
        "reasoning",
        "boundary",
    ):
        bench(7, 32, variant=v)
    print("cache differential: 8 cases PASS", flush=True)
    bench(64, 1024)
    bench(320, 1024, False)
    bench(320, 1024)
