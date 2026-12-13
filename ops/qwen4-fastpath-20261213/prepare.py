"""Build a pinned candidate in staging. No writes to live files."""

from pathlib import Path
import hashlib
import textwrap

ROOT = Path(__file__).resolve().parent
LIVE = {
    "serving.py": Path(
        "/home/ubuntu/vllm-161-venv/lib/python3.12/site-packages/vllm/entrypoints/openai/chat_completion/serving.py"
    ),
    "admission_guard.py": Path(
        "/home/ubuntu/qwen4-longctx-qualification-20261205/admission_guard.py"
    ),
    "serve_vllm_tp2.sh": Path("/home/ubuntu/serve_vllm_tp2.sh"),
}
BASE = {
    "serving.py": "e6e6a280274650b43ede82359b9b809810504db09ab4cd8003d2f70960fe1fa6",
    "admission_guard.py": "872a864e97df8be0dc38d06060883443b9452eaa8d22d3dc396a0aea1dce944f",
    "serve_vllm_tp2.sh": "00fa847679f8acb85f95858ab7dd6f193fe25f44032a0219a6422b5831de170e",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError(old)
    return s.replace(old, new)


def serving(s):
    s = once(
        s,
        "        tokens = list(prompt_token_ids)\n        ctx_digests",
        """        tokens = list(prompt_token_ids)
        # All edits begin at or after verified_to. digest() is non-destructive.
        prefix_hash = hashlib.blake2b(digest_size=16)
        verified_to = 0
        ctx_digests""",
    )
    s = once(
        s,
        "            if self._token_digest(tokens[:prefix_len]) != prefix_digest:",
        """            if prefix_len < verified_to:
                prefix_hash = hashlib.blake2b(digest_size=16)
                verified_to = 0
            if prefix_len > verified_to:
                chunk = np.asarray(tokens[verified_to:prefix_len], dtype=np.int32)
                prefix_hash.update(chunk.tobytes())
                verified_to = prefix_len
            if prefix_hash.digest() != prefix_digest:""",
    )
    s = once(
        s,
        "tokens = tokens[:prefix_len] + span_list + tokens[after_msg:]",
        "tokens[prefix_len:after_msg] = span_list",
    )
    mark = "            # If we are creating sub requests for multiple prompts, ensure that they"
    s = once(
        s,
        mark,
        """            # Count the post-restore, post-splice prompt immediately before scheduling.
            if raw_request is not None:
                reserve = raw_request.scope.get("qwen.reserve_final")
                if reserve is not None:
                    count = self._extract_prompt_len(engine_input) if len(engine_inputs) == 1 else None
                    refusal = reserve(count)
                    if refusal:
                        return self.create_error_response(refusal[2])

"""
        + mark,
    )
    return s


def guard(s):
    s = once(
        s,
        "        self.app = app",
        """        self.app = app
        # An unpatched or upgraded server must keep the original preflight.
        try:
            from vllm.entrypoints.openai.chat_completion.serving import OpenAIServingChat
            handler = OpenAIServingChat._create_chat_completion
            self.final_count = "qwen.reserve_final" in handler.__code__.co_consts
        except (ImportError, AttributeError):
            self.final_count = False""",
    )
    s = once(
        s,
        "                token_body = json.dumps({k: data[k] for k in fields if k in data}).encode()",
        """                fast = self.final_count and path == "/v1/chat/completions"
                if not fast:
                    token_body = json.dumps({k: data[k] for k in fields if k in data}).encode()""",
    )
    a = s.index("            # Call the installed")
    b = s.index("            if count + output", a)
    c = s.index("            body = json.dumps(data)", b)
    s = (
        s[:a]
        + """            # No await between checking and reserving on the API event loop.
            refusal = None
            def reserve_final(count):
                nonlocal reservation, refusal
                if reservation or refusal or type(count) is not int or count < 1:
                    refusal = (503, "tokenizer_unavailable", "Could not verify token budget; request was not submitted.")
                elif count + output > self.context:
                    refusal = (400, "context_length_exceeded",
                               f"Input {count} + output {output} exceeds 524288 tokens.")
                else:
                    required = ((count + output + 1023) // 1024) * 1024 + 8192
                    if vision:
                        required += 131072
                    if self.reserved + required > self.limit:
                        refusal = (429, "token_capacity_exceeded",
                                   f"Busy: reserved {self.reserved}, request needs {required}, admission budget {self.limit}. Retry after another request finishes.")
                    else:
                        reservation = required
                        self.reserved += reservation
                return refusal

            if not fast:
"""
        + textwrap.indent(s[a:b], "    ")
        + """                if reserve_final(count):
                    return await self.error(send, *refusal)
"""
        + s[c:]
    )
    s = once(
        s,
        "            await self.app(scope, replay, send)",
        """            if not fast:
                return await self.app(scope, replay, send)
            scope["qwen.reserve_final"] = reserve_final

            async def guarded_send(event):
                # Preserve the guard's public error body and Retry-After on 429.
                if refusal:
                    if event["type"] == "http.response.start":
                        await self.error(send, *refusal)
                    return
                await send(event)
            await self.app(scope, replay, guarded_send)""",
    )
    return s


def prepare():
    out = ROOT / "candidate"
    out.mkdir(exist_ok=True)
    for name, expected in BASE.items():
        before = ROOT / "before" / name
        if sha(before) != expected:
            raise ValueError(name)
        if name.endswith(".py"):
            patched = (guard if name == "admission_guard.py" else serving)(
                before.read_text(encoding="utf8")
            )
            compile(patched, name, "exec")
            (out / name).write_bytes(patched.encode())
            print(name, sha(out / name))


if __name__ == "__main__":
    prepare()
