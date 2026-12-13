"""Build in a private directory. No live writes."""

import hashlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL = Path("/home/ubuntu/models/Qwen4-35B-A3B-NVFP4")
NAME = "tokenization_qwen4.py"
PREV = ROOT.parent / "qwen4-fastpath-20261213"
PIN = {
    NAME: "e0c51e62841fe03a8b064d8057f0af17e8645c4329398ac40698d9778de65e70",
    "encoding_qwen4.py": "87779bb0f88dae1a3be428138ca02ea7d4b827fcd41005f1c24a12eac927fd32",
    "tiktoken.model": "0962a705e31bbe4a227efd28017240ad97378a5aeb16ea0fa0b818048dda7315",
    "tokenizer_config.json": "905ca410d792e6ac350c8b3047f49ea51ab5e9a2e83f054226a68cf458112d15",
}
TESTS = {
    "acceptance.py": "ce991c9558bf1c86f16a5e0fd562f43c3a53edb7749815684cbca5320acbe601",
    "check_admission_live.py": "d51c69332c64f5ebbcccc3b8f98a374259ee89773b82f69871aea05bc19524c1",
    "stream_live.py": "53989df69d72ddeb8f177161b15c69f9ccf3808c6d724db4e7acebf94093bd78",
}
CONTROLS = (
    "<|im_start|>system\n",
    "<|im_start|>assistant\n",
    "<|im_start|>tool\n",
    "<|im_start|>user\n",
    "<|im_end|>",
    "<|im_end|>\n",
    "\n<|im_end|>\n",
    "\n",
    "\n\n",
    "<think>",
    "</think>",
    "<tool_call>\n",
    "</tool_call>",
    "<|vision_start|><|image_pad|><|vision_end|>",
    "<|vision_start|><|video_pad|><|vision_end|>",
)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def require(p, digest):
    if p.is_symlink() or sha(p) != digest:
        raise ValueError(f"Unexpected file {p}")


def patch(src, ordinary=True):
    init = "        self.all_special_ids_set = set(self.all_special_ids)"
    old = """        for segment in segments:
            if segment.text:
                token_ids.extend(
                    self.tokenize_segment(segment.text, allow_special=segment.allow_special)
                )"""
    new = """        controls = self._q4_static_controls
        for segment in segments:
            text = segment.text
            if not text:
                continue
            if type(text) is str:
                if segment.allow_special is True:
                    fixed = controls.get(text)
                    if fixed is not None:
                        token_ids.extend(fixed)
                        continue
"""
    if ordinary:
        new += """                elif segment.allow_special is False:
                    token_ids.extend(self.model.encode_ordinary(text))
                    continue
"""
    new += """            token_ids.extend(self.tokenize_segment(text, allow_special=segment.allow_special))"""
    if src.count(old) != 1 or src.count(init) != 1:
        raise ValueError("tokenizer source drift")
    table = (
        init
        + """
        # Q4 static controls. Only fixed template strings, never request contents.
        self._q4_static_controls = {
            text: tuple(self.tokenize_segment(text, allow_special=True))
            for text in (
"""
        + "".join("                " + repr(t) + ",\n" for t in CONTROLS)
        + """            )
        }"""
    )
    return src.replace(init, table).replace(old, new)


def build():
    for name, expected in PIN.items():
        require(MODEL / name, expected)
    for name, expected in TESTS.items():
        require(PREV / name, expected)
        shutil.copyfile(PREV / name, ROOT / name)
    for folder in ("before", "fixed", "candidate"):
        target = ROOT / folder
        target.mkdir(exist_ok=True)
        for name in (*PIN, "config.json", "test_tokenization_qwen4.py"):
            p = target / name
            if name == NAME and folder != "before":
                src = patch((MODEL / name).read_text(), folder == "candidate")
                compile(src, name, "exec")
                p.write_text(src)
            elif not p.exists():
                shutil.copyfile(MODEL / name, p)
            else:
                require(p, sha(MODEL / name))
        print(folder, sha(target / NAME))


if __name__ == "__main__":
    build()
