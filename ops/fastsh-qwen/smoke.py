"""Claude Code, isolated synthetic task via the currently configured local route."""

import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from deploy import CONFIG, HOME

CLI = HOME / "AppData/Roaming/orca/agent-runtimes/claude/2.1.346/claude.exe"
NAME = "mcp__fastsh__read_batch"


def run(mode):
    with tempfile.TemporaryDirectory() as tmp:
        keys = [secrets.token_hex(4) for _ in range(2)]
        for fn, key in zip(["a.txt", "b.txt"], keys):
            (Path(tmp) / fn).write_text(key + "\n", encoding="utf-8")
        batch = mode != "native"
        instruction = (
            "Use the fastsh read_batch tool once with queries for both files."
            if batch
            else "Use Read for each file."
        )
        if mode in ("choice", "baseline"):
            instruction = ""
        prompt = f"Read the first line of a.txt and b.txt in your current directory. {instruction} Return only both values in order."
        cmd = [
            CLI,
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--max-turns",
            "4",
            "--permission-mode",
            "dontAsk",
            "--tools",
            "Read" if mode in ("choice", "baseline", "native") else "",
            "--allowedTools",
            "Read," + NAME
            if mode == "choice"
            else (NAME if batch and mode != "baseline" else "Read"),
        ]
        if mode != "live":
            cmd += [
                "--strict-mcp-config",
                "--mcp-config",
                json.dumps(
                    {
                        "mcpServers": {"fastsh": CONFIG["claude"]}
                        if batch and mode != "baseline"
                        else {}
                    }
                ),
            ]
        t = time.perf_counter()
        p = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=tmp,
            timeout=100,
        )
        report = {
            "mode": mode,
            "wall_s": round(time.perf_counter() - t, 3),
            "exit": p.returncode,
            "calls": [],
            "thinking": False,
            "correct": False,
        }
        for line in p.stdout.splitlines():
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("type") == "system" and o.get("subtype") == "init":
                report["listed"] = NAME in o.get("tools", [])
                report["connected"] = [
                    m["status"]
                    for m in o.get("mcp_servers", [])
                    if m.get("name") == "fastsh"
                ]
            if o.get("type") == "assistant":
                for b in o["message"]["content"]:
                    if b["type"] == "thinking":
                        report["thinking"] = True
                    if b["type"] == "tool_use":
                        report["calls"].append(b["name"])
            if o.get("type") == "result":
                answer = o.get("result", "")
                report["correct"] = all(k in answer for k in keys) and answer.index(
                    keys[0]
                ) < answer.index(keys[1])
                report["turns"] = o.get("num_turns")
                report["output"] = o.get("usage", {}).get("output_tokens")
                report["api_ms"] = o.get("duration_api_ms")
                if o.get("is_error"):
                    report["error"] = o["subtype"]
        if not report["correct"] and not report["calls"]:
            report["diagnostic"] = p.stderr[:120]
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    for mode in sys.argv[1:]:
        run(mode)
