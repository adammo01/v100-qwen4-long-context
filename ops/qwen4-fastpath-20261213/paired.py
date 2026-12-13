"""Paired CPU preparation using the installed tokenizer, no engine submissions."""

import asyncio
import json
import statistics
import time
from types import SimpleNamespace
from transformers import AutoTokenizer
from before import serving as old, admission_guard as old_guard
from candidate import serving as new, admission_guard as new_guard

tokenizer = AutoTokenizer.from_pretrained(
    "/home/ubuntu/models/Qwen4-35B-A3B-NVFP4",
    trust_remote_code=True,
    local_files_only=True,
)
vocab = tokenizer.get_vocab()
start, end = vocab["<|im_start|>"], vocab["<|im_end|>"]
nl = tokenizer.encode("\n", add_special_tokens=False)


def encode(messages):
    return tokenizer.apply_chat_template(
        messages,
        add_generation_prompt=True,
        tokenize=True,
        reasoning_effort="high",
        preserve_thinking=True,
        return_dict=False,
    )


class Request(SimpleNamespace):
    def model_copy(self, update):
        return Request(**(vars(self) | update))


async def compare(turns, repeats):
    messages = [
        {"role": "system", "content": "Review the following source code carefully."}
    ]
    for i in range(turns):
        messages.extend(
            [
                {
                    "role": "user",
                    "content": f"File {i}\n"
                    + "".join(
                        f"def update_{i}_{j}(cache, value):\n    return cache.get(value, {j}) + {i}\n"
                        for j in range(54)
                    ),
                },
                {
                    "role": "assistant",
                    "content": f"Checked file {i}.",
                    "reasoning_content": f"File {i} reviewed.",
                },
            ]
        )
    messages.append({"role": "user", "content": "Now review the results."})
    expected = encode(messages)
    history = [
        {k: v for k, v in m.items() if k != "reasoning_content"} for m in messages
    ]
    raw = json.dumps(
        dict(model="Qwen4-35B-A3B-NVFP4", messages=history, max_tokens=1024)
    ).encode()
    starts = [i for i, x in enumerate(expected) if x == start]
    # The template can prepend a separate instruction block.
    starts = starts[-(len(messages) + 1) :]
    assert len(starts) == len(messages) + 1
    ctx = old._AssistantReasoningCache.prefix_digests(history)
    cache = old._AssistantReasoningCache()
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        key = ("ctx", "", ctx[i], m["content"], ())
        pos = starts[i]
        span = tuple(expected[pos : expected.index(end, pos) + 1] + nl)
        assert m["content"] in tokenizer.decode(list(span))
        cache._put(key, m["reasoning_content"])
        cache._put_token_span(
            key,
            (m["reasoning_content"], pos, cache._token_digest(expected[:pos]), span),
        )
    fresh = new._AssistantReasoningCache()
    fresh._entries = cache._entries.copy()
    fresh._token_spans = cache._token_spans.copy()
    cases = []
    for mod, guard, obj in [(old, old_guard, cache), (new, new_guard, fresh)]:

        class App:
            async def __call__(self, scope, receive, send):
                data = json.loads((await receive())["body"])
                if scope["path"] == "/tokenize":
                    ids = encode(data["messages"])
                    self.pre = len(ids)
                    await send(dict(type="http.response.start", status=200))
                    await send(
                        dict(
                            type="http.response.body",
                            body=json.dumps(dict(tokens=ids, count=len(ids))).encode(),
                        )
                    )
                    return
                request = Request(messages=data["messages"], cache_salt=None)
                req = (
                    self.mod.OpenAIServingChat._restore_historical_assistant_reasoning(
                        self, request
                    )
                )
                self.ids = self._assistant_reasoning_cache.splice_prompt_tokens(
                    req.messages, encode(req.messages), tokenizer, max_model_len=524288
                )
                if "qwen.reserve_final" in scope:
                    assert scope["qwen.reserve_final"](len(self.ids)) is None
                self.budget = self.guard.reserved
                await send(dict(type="http.response.start", status=200))
                await send(dict(type="http.response.body", body=b"{}"))

        app = App()
        app._assistant_reasoning_cache = obj
        app.mod = mod
        app.guard = guard.AdmissionGuard(app)
        if mod is new:
            app.guard.final_count = True
        cases.append(app)

    times = [[], []]

    async def receive():
        return {"type": "http.request", "body": raw}

    async def send(event):
        assert event.get("status", 200) == 200

    for trial in range(repeats + 1):
        for i in [1, 0] if trial % 2 else [0, 1]:
            app = cases[i]
            t = time.perf_counter()
            await app.guard(
                dict(
                    type="http", method="POST", path="/v1/chat/completions", headers=[]
                ),
                receive,
                send,
            )
            ms = (time.perf_counter() - t) * 1000
            assert app.ids == expected and app.budget > 0 and not app.guard.reserved
            if trial:
                times[i].append(round(ms, 1))
    print(
        json.dumps(
            dict(
                turns=turns,
                tokens=len(expected),
                old_preflight=cases[0].pre,
                budgets=[c.budget for c in cases],
                before_ms=times[0],
                after_ms=times[1],
                ratio=round(
                    statistics.median(times[0]) / statistics.median(times[1]), 2
                ),
            )
        ),
        flush=True,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    for turns in (12, 75, 200):
        asyncio.run(compare(turns, args.repeats))
