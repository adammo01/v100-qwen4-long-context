"""Install/rollback only our two hooks, retaining unrelated settings and CC routing."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    root = Path.home() / ".claude"
    settings_path = root / "settings.json"
    target = root / "agent-guard"
    target.mkdir(exist_ok=True)
    original = settings_path.read_bytes()
    settings = json.loads(original.decode("utf-8-sig"))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = target / ("settings-before-" + stamp + ".json")
    backup.write_bytes(original)
    hook_command = '"' + Path(sys.executable).as_posix() + '" -X utf8 "' + (target / "agent_guard.py").as_posix() + '"'
    hooks = settings.setdefault("hooks", {})
    for event in ("UserPromptSubmit", "PreToolUse"):
        entries = hooks.setdefault(event, [])
        retained = []
        for entry in entries:
            item = dict(entry)
            item["hooks"] = [h for h in entry.get("hooks", []) if "/agent-guard/agent_guard.py" not in h.get("command", "").replace("\\", "/")]
            if item["hooks"]:
                retained.append(item)
        if not args.rollback:
            entry = {"hooks": [{"type": "command", "command": hook_command, "timeout": 10}]}
            if event == "PreToolUse":
                entry["matcher"] = ".*"
            retained.append(entry)
        if retained:
            hooks[event] = retained
        else:
            hooks.pop(event, None)
    if not args.rollback:
        src = Path(__file__).with_name("agent_guard.py")
        dest = target / "agent_guard.py"
        if dest.exists():
            shutil.copy2(dest, target / ("agent_guard.before-" + stamp + ".py"))
        shutil.copy2(src, dest)
    if not hooks:
        settings.pop("hooks", None)
    # Refuse to overwrite settings changed concurrently by CC Switch.
    if settings_path.read_bytes() != original:
        raise RuntimeError("Settings changed concurrently; retry install after CC Switch saves")
    tmp = target / ("settings-new-" + stamp + ".json")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(settings_path)
    print(json.dumps({"action": "rollback" if args.rollback else "install", "backup": str(backup),
                      "script_sha256": hashlib.sha256((target / "agent_guard.py").read_bytes()).hexdigest()
                      if (target / "agent_guard.py").exists() else None}))


if __name__ == "__main__":
    main()
