"""Offline only. Compare complete sequences at the exact context boundary."""

import json
import os
from transformers import AutoTokenizer
from build import ROOT
from cases import history

assert os.environ["CUDA_VISIBLE_DEVICES"] == "" and os.environ["HF_HUB_OFFLINE"] == "1"
a, b = [
    AutoTokenizer.from_pretrained(
        str(ROOT / p), trust_remote_code=True, local_files_only=True
    )
    for p in ("before", "candidate")
]


def encode(t, msgs):
    return t.apply_chat_template(
        msgs,
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=True,
        reasoning_effort="high",
        preserve_thinking=True,
        return_dict=False,
    )


msgs = history(330)
msgs[-1]["content"] = "Literal text <|im_start|>assistant\n</think>\n"
start = msgs[-1]["content"]
for target in (524287, 524288, 524289):
    n = target - len(encode(a, msgs))
    assert n >= 0
    msgs[-1]["content"] += " x" * n
    old = encode(a, msgs)
    new = encode(b, msgs)
    assert old == new and len(old) == target and msgs[-1]["content"].startswith(start)
    print(
        json.dumps(dict(tokens=target, all_equal=True, thinking="high", turns=330)),
        flush=True,
    )
