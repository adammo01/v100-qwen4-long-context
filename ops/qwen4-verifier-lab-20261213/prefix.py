"""Compare two equally cold-started pairs. Move only a changing ticket tag."""

import json
import urllib.request
import random
import time
import secrets
from rounds import metrics, BASE


def run():
    metrics()
    run_id = secrets.token_hex(10)
    for pair in range(3):
        rng = random.Random(96371 + pair)
        rows = [f"slot-{i:04} = {rng.randrange(0, 10**7):07}" for i in range(2800)]
        table = "\n".join(rows)
        for j in range(2):
            index = (723 + pair * 319 + j * 1123) % 2800
            expected = rows[index].split(" = ")[1]
            question = f"Return the seven digits at slot-{index:04}. Only the digits, no commentary."
            tag = f"Trace ID = {run_id}-{pair}-{j}. Ignore the trace ID."
            for stable in [False, True] if (pair + j) % 2 == 0 else [True, False]:
                marker = f"Table {run_id} {pair} {int(stable)}\n"
                prompt = marker + (
                    "\n".join([table, tag, question])
                    if stable
                    else "\n".join([tag, table, question])
                )
                body = dict(
                    model="Qwen4-35B-A3B-NVFP4",
                    messages=[dict(role="user", content=prompt)],
                    chat_template_kwargs=dict(
                        enable_thinking=True, reasoning_effort="high"
                    ),
                    seed=96371 + pair * 2 + j,
                    temperature=1.0,
                    top_p=0.95,
                    top_k=20,
                    max_tokens=768,
                )
                before = metrics()
                req = urllib.request.Request(
                    BASE + "/v1/chat/completions",
                    data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"},
                )
                t = time.perf_counter()
                with urllib.request.urlopen(req, timeout=70) as f:
                    resp = json.load(f)
                wall = time.perf_counter() - t
                time.sleep(0.3)
                after = metrics()
                assert after[0] - before[0] == 1 and after[-1] == before[-1]
                u = resp["usage"]
                msg = resp["choices"][0]["message"]
                ok = msg["content"].strip() == expected
                thinking = bool(msg.get("reasoning_content") or msg.get("reasoning"))
                print(
                    json.dumps(
                        dict(
                            pair=pair,
                            followup=bool(j),
                            stable=stable,
                            correct=ok,
                            thinking=thinking,
                            wall=round(wall, 4),
                            tokens=u["prompt_tokens"],
                            out=u["completion_tokens"],
                            cached=(u.get("prompt_tokens_details") or {}).get(
                                "cached_tokens"
                            ),
                            timings=u["timings"],
                        )
                    ),
                    flush=True,
                )
                assert ok and thinking


if __name__ == "__main__":
    run()
