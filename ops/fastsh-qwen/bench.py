"""Local MCP A/B using generated text only. No model or user files needed."""

import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter
from reader import TOOL, SHA
import hashlib
import shutil

BASH = Path("C:/Program Files/Git/bin/bash.exe")
FILES = ["first.txt", "日志 文件.txt", "three.txt", "four.txt"]
Q = [
    {"file": FILES[0], "lines": 2},
    {"file": FILES[1], "find": "标记"},
    {"file": FILES[2], "tail": True, "lines": 1},
    {"file": FILES[3], "find": "checkpoint"},
]
COMMANDS = [
    "head -n 2 first.txt",
    "grep -nF '标记' '日志 文件.txt'",
    "tail -n 1 three.txt",
    "grep -nF checkpoint four.txt",
]


def main(exe):
    assert hashlib.sha256(exe.read_bytes()).hexdigest() == SHA
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copy2(exe, root / "fastsh.exe")
        shutil.copy2(Path(__file__).with_name("reader.py"), root / "reader.py")
        for i, name in enumerate(FILES):
            (root / name).write_text(
                "alpha\nbeta\n" + ("normal data\n" * 2000) + f"标记{i} checkpoint\n",
                encoding="utf-8",
            )
        start = perf_counter()
        p = subprocess.Popen(
            [sys.executable, "-I", "-X", "utf8", "reader.py"],
            cwd=root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )

        def ask(method, params):
            p.stdin.write(
                json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
                )
                + "\n"
            )
            p.stdin.flush()
            return json.loads(p.stdout.readline())["result"]

        def run(q):
            return ask(
                "tools/call", {"name": "read_batch", "arguments": {"queries": q}}
            )

        def read(q):
            res = run(q)
            assert not res["isError"], res
            return res["content"][0]["text"].rstrip()

        def bash(cmds):
            return subprocess.check_output(
                [BASH, "--noprofile", "--norc", "-c", " && ".join(cmds)],
                cwd=root,
                encoding="utf-8",
                timeout=15,
            ).rstrip()

        def ms(t):
            return round((perf_counter() - t) * 1000, 3)

        try:
            ask("initialize", {"protocolVersion": "2025-11-25"})
            assert ask("tools/list", {})["tools"] == [TOOL]
            first = read(Q)
            cold = ms(start)
            expected = [bash([c]) for c in COMMANDS]
            assert first == "\n".join(
                f"[{i + 1}]\n{x}" for i, x in enumerate(expected)
            ), first
            raw = "\n".join(expected)
            data = {"fastsh_batch": [], "bash_grouped": [], "bash_separate": []}
            for i in range(7):
                for method in list(data) if i % 2 else list(data)[::-1]:
                    t = perf_counter()
                    if method == "fastsh_batch":
                        assert read(Q) == first
                    elif method == "bash_grouped":
                        assert bash(COMMANDS) == raw
                    else:
                        assert [bash([cmd]) for cmd in COMMANDS] == expected
                    data[method].append(ms(t))
            assert "no matches" in read([{"file": FILES[0], "find": "absent"}])
            assert "no matches" in read([{"file": FILES[0], "find": "$(echo alpha)"}])
            for invalid in [
                {"file": "../not.txt"},
                {"file": str(root / FILES[0])},
                {"file": FILES[0], "lines": 101},
                {"file": FILES[0], "find": "foo' | cat"},
                {"file": FILES[0], "cmd": "pwd"},
                {"file": ".env"},
                {"file": FILES[0], "find": "hello\nworld"},
                {"file": "//server/share/x"},
            ]:
                assert run([invalid])["isError"]
            (root / FILES[1]).write_text("标记_CHANGED\n", encoding="utf-8")
            assert "1:标记_CHANGED" in read(Q)
            sys.path.insert(0, str(Path.home() / ".claude/agent-guard"))
            import agent_guard as g

            task = "mcp__fastsh__read_batch"
            args = {"queries": Q}

            def replay(outputs):
                hist = [
                    dict(
                        key=g.signature(task, args),
                        result=g.result_signature(out, False),
                        error=False,
                    )
                    for out in outputs
                ]
                return g.detect(hist, task, args)

            assert replay([first] * 3) == "same_call_same_result_3"
            assert not replay([first, first, read(Q)])
            print(
                json.dumps(
                    {
                        "cold_mcp_ms": cold,
                        "median_ms": {k: statistics.median(v) for k, v in data.items()},
                        "samples_ms": data,
                        "equivalent": True,
                        "guard": True,
                        "invalidation": True,
                        "rejects": 8,
                    },
                    indent=2,
                )
            )
        finally:
            p.stdin.close()
            p.wait(timeout=8)
            p.stdout.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
