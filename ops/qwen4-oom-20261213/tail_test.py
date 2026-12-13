"""Rehearse the incident length without production prompts or memory pressure."""

import json
import random
import time
import urllib.request
from rollout import svc, pane
from concurrent.futures import ThreadPoolExecutor
import subprocess


def query(url, body):
    request = urllib.request.Request(
        svc.API + url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=190) as response:
        return json.load(response)


def prepare():
    rng = random.Random(20261213125407)
    lines = [
        f"{i:04} item {rng.randrange(1000000)} route {rng.randrange(1000000)} status archived.\n"
        for i in range(16000)
    ]
    n = 10000
    for _ in range(8):
        table = lines[:n]
        expected = {
            key: f"{rng.randrange(100000, 999999)}"
            for key in ("ALPHA", "BETA", "GAMMA")
        }
        for i, (key, val) in enumerate(expected.items()):
            table[n * (1 + i * 5) // 12] = f"DESIGNATED FACT: {key} = {val}\n"
        body = dict(
            model="Qwen4-35B-A3B-NVFP4",
            messages=[
                dict(role="user", content="Read the records.\n" + "".join(table))
            ],
            chat_template_kwargs=dict(enable_thinking=True, reasoning_effort="high"),
        )
        end = "\nReturn all three DESIGNATED FACT values with keys ALPHA, BETA, GAMMA as JSON. Do not include anything else in your final answer."
        text = body["messages"][0]["content"]
        body["messages"][0]["content"] = text + end

        def count():
            return query("/tokenize", dict(**body, add_generation_prompt=True))["count"]

        tokens = count()
        if 257500 <= tokens <= 258050:
            padding = 258050 - tokens
            for _ in range(6):
                body["messages"][0]["content"] = text + " x" * padding + end
                size = count()
                if size == 258050:
                    break
                padding += 258050 - size
            assert size == 258050, (tokens, size, padding)
            return dict(**body, temperature=0, seed=125407, max_tokens=1024), expected
        n = int(n * 257900 / tokens)
    raise RuntimeError("could not match length")


def idle():
    for _ in range(120):
        if svc.idle()[0]:
            return
        time.sleep(2)
    raise RuntimeError("traffic")


def free():
    return [
        int(x)
        for x in subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True,
        ).splitlines()
    ]


def run():
    idle()
    pid = svc.process()
    assert pane() and pid and min(free()) > 1300
    body, expected = prepare()
    for i in range(3):
        idle()
        assert svc.process() == pid
        low = free()
        print("begin", i, low, flush=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(query, "/v1/chat/completions", body)
            while not future.done():
                low = list(map(min, low, free()))
                time.sleep(0.6)
            response = future.result()
        msg = response["choices"][0]["message"]
        u = response["usage"]
        ans = msg["content"].strip().removeprefix("```json").removesuffix("```").strip()
        try:
            good = {k: str(v) for k, v in json.loads(ans).items()} == expected
        except (ValueError, AttributeError):
            good = False
        record = dict(
            i=i,
            pid=svc.process(),
            prompt=u["prompt_tokens"],
            cached=u["prompt_tokens_details"]["cached_tokens"],
            out=u["completion_tokens"],
            prefill_s=u["timings"]["prefill_s"],
            thinking=bool(msg.get("reasoning_content") or msg.get("reasoning")),
            correct=good,
            low_mib=low,
        )
        print(json.dumps(record), flush=True)
        assert (
            pid == record["pid"]
            and record["prompt"] == 258050
            and record["thinking"]
            and good
        )
        svc.get("/health")
        time.sleep(1)


if __name__ == "__main__":
    run()
