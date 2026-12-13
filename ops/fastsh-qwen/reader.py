"""Small stdio MCP facade over a persistent fastsh 1.4.3. No free-form shell input."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

SHA = "895a10763ae2c32b0e36aaf9a476a0842c38165e005158137a44ec35ace7c2f3"
EXE = Path(__file__).with_name("fastsh.exe")
ROOT = Path.cwd().resolve()
TOOL = {
    "name": "read_batch",
    "description": "Prefer one call for 2-8 independent local text lookups. Use workspace-relative files. Default first 30 lines, tail=true for last lines or find for numbered literal matches. For complete files or other operations use native tools.",
    "inputSchema": {
        "type": "object",
        "required": ["queries"],
        "additionalProperties": False,
        "properties": {
            "queries": {
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string"},
                        "find": {"type": "string"},
                        "tail": {"type": "boolean"},
                        "lines": {"type": "integer", "minimum": 1, "maximum": 100},
                    },
                },
            }
        },
    },
    "annotations": {
        "readOnlyHint": True,
        "openWorldHint": False,
        "destructiveHint": False,
    },
    "_meta": {"anthropic/alwaysLoad": True},
}


def quote(s):
    if (
        not isinstance(s, str)
        or not s
        or len(s) > 512
        or re.search(r"['\x00-\x1f\x7f]", s)
    ):
        raise ValueError("Invalid literal or filename")
    return "'" + s + "'"


def command(q):
    if not isinstance(q, dict) or set(q) - {"file", "lines", "find", "tail"}:
        raise ValueError("Invalid query fields")
    path = q.get("file")
    quote(path)
    if ROOT in (Path.home(), Path(ROOT.anchor)) or ROOT.name.lower() in (
        "system32",
        "windows",
        "appdata",
    ):
        raise ValueError("Open a project directory first")
    if (
        re.search(r"[:*?\"<>|]", path)
        or path.startswith(("/", "\\"))
        or ".." in Path(path).parts
    ):
        raise ValueError("Only relative workspace files")
    p = (ROOT / path).resolve(strict=True)
    rel = p.relative_to(ROOT)
    if any(i.startswith(".") for i in rel.parts) or p.suffix.lower() in (
        ".pem",
        ".key",
        ".pfx",
        ".p12",
        ".kdbx",
    ):
        raise ValueError("Use native tools for hidden files or keys")
    if not p.is_file() or p.stat().st_size > 32 * 1024**2:
        raise ValueError("Expected regular file up to 32 MiB")
    f = quote("./" + rel.as_posix())
    n = q.get("lines", 30)
    tail = q.get("tail", False)
    if (
        type(n) is not int
        or not 1 <= n <= 100
        or type(tail) is not bool
        or ("find" in q and tail)
    ):
        raise ValueError("Check lines, tail, find")
    if "find" in q:
        return f"rg -n -F -m {n} -- {quote(q['find'])} {f}"
    return f"{'tail' if tail else 'head'} -n {n} {f}"


def simplify(text, cmds):
    # Only consume the runner's own boundaries. Never filter timestamps in the data.
    original = text
    end = re.search(
        r"\n\n\[\d+ms · \d+ jobs · \d+ built-in(?: · \d+ failed)?\]\Z", text
    )
    if not end:
        return original
    text = text[: end.start()]
    parts = []
    for i in reversed(range(len(cmds))):
        header = f"=== [{i + 1}] {cmds[i]} ===\n"
        footer = re.search(r"(?:^|\n)\[\d+ms · built-in( · exit \d+)?\]\Z", text)
        if not footer or text.count(header) != 1:
            return original
        text, body = text[: footer.start() + 1].split(header, 1)
        body = body.removesuffix("\n")
        if i and not text.endswith("\n\n"):
            return original
        if not i and text:
            return original
        text = text[:-2]
        status = footer[1] or ""
        if status == " · exit 1" and cmds[i].startswith("rg ") and not body:
            status = " · no matches"
        parts.append(f"[{i + 1}{status}]\n{body}")
    return "\n".join(reversed(parts))


class Worker:
    p = None
    idx = 0

    def rpc(self, method, params, notify=False):
        self.idx += 1
        req = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            req["id"] = self.idx
        self.p.stdin.write(json.dumps(req) + "\n")
        self.p.stdin.flush()
        if notify:
            return
        for line in self.p.stdout:
            data = json.loads(line)
            if data.get("id") == self.idx:
                return data["result"]
        raise OSError("worker exited")

    def close(self):
        if self.p:
            self.p.stdin.close()
            try:
                self.p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
            self.p.stdout.close()
            self.p = None

    def run(self, args):
        if (
            not isinstance(args, dict)
            or set(args) != {"queries"}
            or not isinstance(args["queries"], list)
            or not 1 <= len(args["queries"]) <= 8
        ):
            raise ValueError("Expected 1-8 queries")
        cmds = [command(q) for q in args["queries"]]
        if self.p is None or self.p.poll() is not None:
            self.close()
            if hashlib.sha256(EXE.read_bytes()).hexdigest() != SHA:
                raise ValueError("Unexpected fastsh version")
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith("FASTSH_")
            }
            self.p = subprocess.Popen(
                [EXE, "mcp", "--root", ROOT],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                encoding="utf-8",
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.rpc(
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "qwen-reader", "version": "1"},
                },
            )
            self.rpc("notifications/initialized", {}, True)
        result = self.rpc(
            "tools/call",
            {
                "name": "run_batch",
                "arguments": {
                    "cmds": cmds,
                    "timeout_ms": 5000,
                    "max_concurrency": 4,
                    "max_output_bytes": 8192,
                },
            },
        )
        block = result["content"][0]
        block["text"] = simplify(block["text"].replace("\r\n", "\n"), cmds)
        if (
            result.get("isError")
            and " · no matches]" in block["text"]
            and " · exit " not in block["text"]
            and block["text"].startswith("[1")
        ):
            result["isError"] = False
        return result


def main():
    w = Worker()
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                if "id" not in req:
                    continue
                out = {"jsonrpc": "2.0", "id": req["id"]}
                method = req.get("method")
                params = req.get("params") or {}
                if method == "initialize":
                    v = params.get("protocolVersion")
                    out["result"] = {
                        "protocolVersion": v
                        if v in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
                        else "2025-11-25",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fastsh", "version": "1.0.0"},
                    }
                elif method == "ping":
                    out["result"] = {}
                elif method == "tools/list":
                    out["result"] = {"tools": [TOOL]}
                elif method == "tools/call" and params.get("name") == TOOL["name"]:
                    start = time.perf_counter()
                    try:
                        out["result"] = w.run(params["arguments"])
                    except (
                        OSError,
                        ValueError,
                        TypeError,
                        KeyError,
                        IndexError,
                        RuntimeError,
                    ):
                        out["result"] = {
                            "content": [
                                {
                                    "type": "text",
                                    "text": "Cannot query. Check workspace-relative paths and options, or use native tools.",
                                }
                            ],
                            "isError": True,
                        }
                    result = out["result"]
                    try:
                        with (
                            Path(__file__)
                            .with_name("usage.jsonl")
                            .open("a", encoding="utf-8") as f
                        ):
                            f.write(
                                json.dumps(
                                    {
                                        "t": int(time.time()),
                                        "ms": round(
                                            (time.perf_counter() - start) * 1000, 2
                                        ),
                                        "jobs": len(params["arguments"]["queries"]),
                                        "chars": len(result["content"][0]["text"]),
                                        "error": bool(result.get("isError")),
                                    }
                                )
                                + "\n"
                            )
                    except (OSError, TypeError, KeyError):
                        pass
                else:
                    out["error"] = {"code": -32601, "message": "Method unavailable"}
                print(json.dumps(out), flush=True)
            except (AttributeError, ValueError, TypeError):
                print(
                    '{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid request"}}',
                    flush=True,
                )
    finally:
        w.close()


if __name__ == "__main__":
    main()
