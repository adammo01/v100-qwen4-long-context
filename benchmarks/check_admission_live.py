import os
"""Live HTTP checks; cancels held streams rather than generating large budgets."""
import json
import time
import urllib.request
import urllib.error
from pathlib import Path

BASE = os.getenv("VLLM_BASE_URL", "http://127.0.0.1:8084").rstrip("/")
MODEL = "Qwen4-35B-A3B-NVFP4"
results = {}


def call(output=32, stream=False, minimum=None):
    data = {"model": MODEL, "messages": [{"role": "user", "content":
        "Write a long numbered list of different animals and their habitats."}],
        "max_tokens": output, "stream": stream,
        "chat_template_kwargs": {"enable_thinking": False}}
    if minimum:
        data["min_tokens"] = minimum
    req = urllib.request.Request(BASE + "/v1/chat/completions",
        data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    try:
        response = urllib.request.urlopen(req, timeout=120)
        if stream:
            return response
        result = (response.status, json.load(response))
        response.close()
        return result
    except urllib.error.HTTPError as exc:
        return (exc.code, json.load(exc))


results["context"] = call(524287)
assert results["context"][0] == 400
held = call(400000, True, 1024)
assert not isinstance(held, tuple)
try:
    held.readline()
    results["token_budget"] = call(300000)
    assert results["token_budget"][0] == 429
finally:
    held.close()
time.sleep(2)
streams = []
try:
    for _ in range(4):
        response = call(1024, True, 1024)
        assert not isinstance(response, tuple), response
        streams.append(response)
    results["fifth_request"] = call()
    assert results["fifth_request"][0] == 429
finally:
    for response in streams:
        response.close()
time.sleep(2)
results["after_disconnect"] = call()
assert results["after_disconnect"][0] == 200
assert results["after_disconnect"][1]["choices"]
with urllib.request.urlopen(BASE + "/health", timeout=10) as response:
    results["health"] = response.status
assert results["health"] == 200
Path("admission-live-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
print(json.dumps({key: value[0] if isinstance(value, tuple) else value for key, value in results.items()}))
