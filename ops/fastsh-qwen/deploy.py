"""Local Windows installation, verify and selective rollback. No permission changes."""

from pathlib import Path
import json
import sys
import shutil
import hashlib
import os
import subprocess
import datetime
import tempfile
import yaml
from reader import SHA

HOME = Path.home()
APP = Path(os.environ["LOCALAPPDATA"]) / "qwen-fastsh" / "v1"
HERE = Path(__file__).resolve().parent
COMMAND = [sys.executable, "-I", "-B", "-X", "utf8", str(APP / "reader.py")]
PATHS = {
    "claude": ".claude.json",
    "workbuddy": ".workbuddy/mcp.json",
    "qwen": ".qwen/settings.json",
    "opencode": ".config/opencode/opencode.json",
    "desktop": ".dsh/profiles/desktop/cordis.patch.yml",
    "web": ".dsh/profiles/web/cordis.patch.yml",
}
BASE = {"command": COMMAND[0], "args": COMMAND[1:]}
CONFIG = {
    "claude": {"type": "stdio", **BASE},
    "workbuddy": {**BASE, "disabled": False},
    "qwen": {**BASE, "trust": False},
    "opencode": {"type": "local", "command": COMMAND, "enabled": True},
}
DSH = {"serverName": "fastsh", "transport": "stdio", **BASE}
BLOCK = (
    "# BEGIN qwen-fastsh v1\n"
    + yaml.safe_dump(
        [
            {
                "insert": [
                    {
                        "id": "mcp-fastsh",
                        "name": "@deepseek-ai/dsh-mcp-client",
                        "config": DSH,
                    }
                ]
            }
        ],
        sort_keys=False,
        allow_unicode=True,
    )
    + "# END qwen-fastsh v1\n"
)


def change(key, raw, action):
    text = raw.decode("utf-8-sig")
    if key not in CONFIG:
        before = yaml.safe_load(text)
        if not isinstance(before, list):
            raise ValueError("Unexpected DSH patch type")
        if BLOCK in text:
            if action != "rollback":
                return raw
            new = text.replace(BLOCK, "")
            assert yaml.safe_load(new) == [
                x for x in before if x != yaml.safe_load(BLOCK)[0]
            ]
        elif "mcp-fastsh" in text or "qwen-fastsh" in text:
            raise ValueError("Already configured differently")
        elif action == "apply":
            new = text.rstrip("\r\n") + "\n" + BLOCK
            assert yaml.safe_load(new) == before + yaml.safe_load(BLOCK)
        elif action == "check":
            raise ValueError("Missing configuration")
        else:
            return raw
    else:
        group = "mcp" if key == "opencode" else "mcpServers"
        obj = json.loads(text)
        entries = obj.setdefault(group, {})
        if "fastsh" in entries:
            if entries["fastsh"] != CONFIG[key]:
                raise ValueError("Existing fastsh entry differs, refusing to overwrite")
            if action != "rollback":
                return raw
            entries.pop("fastsh")
            if not entries and key in ("qwen", "opencode"):
                obj.pop(group)
        elif action == "apply":
            entries["fastsh"] = CONFIG[key]
        elif action == "check":
            raise ValueError("Missing configuration")
        else:
            return raw
        new = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    return new.encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")


def replace(path, old, new):
    with tempfile.NamedTemporaryFile(delete=False, dir=path.parent) as f:
        f.write(new)
        tmp = Path(f.name)
    try:
        if path.read_bytes() != old:
            raise ValueError("Config changed concurrently, retry")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def prepare(src):
    if hashlib.sha256(src.read_bytes()).hexdigest() != SHA:
        raise ValueError("Unexpected binary")
    APP.mkdir(exist_ok=True, parents=True)
    for f in [src, HERE / "reader.py"]:
        dest = APP / f.name
        if dest.exists():
            if f.read_bytes() != dest.read_bytes():
                raise ValueError("Release already present and different")
        else:
            shutil.copy2(f, dest)


def verify(cmd):
    req = [
        (
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "check", "version": "1"},
            },
        ),
        ("notifications/initialized", {}),
        ("tools/list", {}),
        (
            "tools/call",
            {
                "name": "read_batch",
                "arguments": {
                    "queries": [
                        {"file": "reader.py", "lines": 1},
                        {"file": "bench.py", "find": "def main("},
                    ]
                },
            },
        ),
    ]
    payload = "".join(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "method": method,
                "params": params,
                **({"id": i} if i != 1 else {}),
            }
        )
        + "\n"
        for i, (method, params) in enumerate(req)
    )
    r = subprocess.run(
        cmd,
        input=payload,
        encoding="utf-8",
        capture_output=True,
        cwd=HERE,
        timeout=20,
        check=True,
    )
    init, tools, call = [json.loads(s)["result"] for s in r.stdout.splitlines()]
    assert [t["name"] for t in tools["tools"]] == ["read_batch"]
    content = call["content"][0]["text"]
    assert (
        not call["isError"]
        and "Small stdio" in content
        and "def main(" in content
        and "ms ·" not in content
    )


def main(action, keys):
    backup = APP.parent / (
        "backup-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    )
    if action != "check":
        backup.mkdir(parents=True)
        print("backup", backup)
    for key in keys:
        path = HOME / PATHS[key]
        old = path.read_bytes()
        new = change(key, old, action)
        if new != old:
            (backup / (key + path.suffix)).write_bytes(old)
            replace(path, old, new)
        if action == "check":
            if key in CONFIG:
                conf = json.loads(old.decode("utf-8-sig"))[
                    "mcp" if key == "opencode" else "mcpServers"
                ]["fastsh"]
            else:
                conf = next(
                    c
                    for x in yaml.safe_load(old.decode("utf-8-sig"))
                    for c in x.get("insert", [])
                    if c.get("id") == "mcp-fastsh"
                )["config"]
            verify(
                conf["command"]
                if key == "opencode"
                else [conf["command"], *conf["args"]]
            )
        print(key, action, "OK", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "stage":
        prepare(Path(sys.argv[2]))
        verify(COMMAND)
    elif sys.argv[1] in ("check", "apply", "rollback"):
        main(sys.argv[1], sys.argv[2:] or list(PATHS))
    else:
        raise SystemExit("stage PATH_TO_FASTSH or check/apply/rollback [clients]")
