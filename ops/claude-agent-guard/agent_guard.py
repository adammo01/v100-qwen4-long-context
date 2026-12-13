"""Qwen Claude Code hooks: stop observed no-progress loops, reinforce evidence use.

Standard library only. Reads the existing transcript; never executes tool inputs.
No third-party code is vendored. See README.md for reviewed upstream approaches.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import time

MAX_TAIL = 16 * 1024 * 1024
MUTATIONS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
POLICY = """Local Qwen reliability rules:
Use actual tool results as evidence. Distinguish verified facts, inference and unknowns.
Never claim tests passed, files changed, tasks completed, or a background job finished
without evidence from this task. A background job ID proves launch, not completion.
Keep a brief task ledger: completed with evidence / running with ID / remaining.
When tool output is unchanged, use the previous result; do not immediately poll again.
Prefer background completion notifications, or a bounded wait with a deadline.
After two identical no-progress checks, stop polling and report the pending state.
Do not reword commands to bypass a loop guard. On failure diagnose before retrying.
When the user says stop or points out repetition, stop the repeated tool activity.
"""


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def signature(name, args):
    # Descriptions/timeouts are presentation, not a different operation.
    args = dict(args) if isinstance(args, dict) else args
    if isinstance(args, dict):
        for key in ("description", "timeout"):
            args.pop(key, None)
        if isinstance(args.get("command"), str):
            args["command"] = args["command"].strip()
    return digest([name, args])


def result_signature(content, error):
    """Ignore standalone wall-clock noise only beside real result text.

    Keep dates, durations, counters and timestamps embedded in business data.
    A clock-only response is not enough evidence to infer unchanged work.
    """
    def normalize(value):
        if isinstance(value, str):
            lines = value.replace("\r\n", "\n").split("\n")
            clock = re.compile(r"^\s*(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d\s*$")
            meaningful = [s for s in lines if s.strip() and not clock.fullmatch(s)]
            if meaningful:
                return "\n".join(s for s in lines if not clock.fullmatch(s))
            return value
        if isinstance(value, list):
            return [normalize(v) for v in value]
        if isinstance(value, dict):
            return {k: normalize(v) if k == "text" else v for k, v in value.items()}
        return value
    return digest([normalize(content), error])


def read_rows(path):
    with Path(path).open("rb") as f:
        size = f.seek(0, 2)
        start = max(0, size - MAX_TAIL)
        f.seek(start)
        if start:
            f.readline()  # discard a partial record
        data = f.read(MAX_TAIL)
    rows = []
    for line in data.splitlines():
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append(item)
        except (ValueError, UnicodeError):
            pass  # includes a concurrently written, incomplete final line
    return rows


def is_qwen(rows, settings):
    env = settings.get("env", {})
    mapped_aliases = {str(env.get(k.removesuffix("_NAME"), "")).lower()
                      for k, v in env.items()
                      if k.startswith("ANTHROPIC_DEFAULT_") and k.endswith("_MODEL_NAME")
                      and "qwen" in str(v).lower()}
    mapped_aliases.discard("")
    for row in reversed(rows):
        if row.get("type") == "assistant":
            model = row.get("message", {}).get("model", "")
            if model and model != "<synthetic>":
                return "qwen" in model.lower() or model.lower() in mapped_aliases
    # CC Switch routes Claude aliases to a local model and removes ANTHROPIC_MODEL.
    candidates = [env.get("ANTHROPIC_MODEL", "")]
    candidates += [v for k, v in env.items() if k.startswith("ANTHROPIC_DEFAULT_") and k.endswith("_MODEL_NAME")]
    return any("qwen" in str(value).lower() for value in candidates)


def observations(rows):
    """Only completed calls, scoped to the latest real user turn/edit epoch."""
    pending, history, seen = {}, [], set()
    for row in rows:
        kind = row.get("type")
        if kind not in ("assistant", "user"):
            continue
        blocks = row.get("message", {}).get("content", [])
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        if not isinstance(blocks, list):
            continue
        if kind == "user" and not row.get("isMeta"):
            has_result = any(b.get("type") == "tool_result" for b in blocks)
            texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
            real_text = any(t.strip() and not t.startswith(("[Request interrupted", "<task-notification>", "<system-reminder>")) for t in texts)
            if real_text and not has_result:
                history.clear()
                pending.clear()
            # Claude can deliver user steering alongside a tool result.
            if any("The user sent a new message while you were working:" in t for t in texts):
                history.clear()
        for b in blocks:
            if b.get("type") == "tool_use":
                pending[b.get("id")] = (b.get("name", ""), b.get("input", {}))
            elif b.get("type") == "tool_result":
                call_id = b.get("tool_use_id")
                if call_id in seen or call_id not in pending:
                    continue
                seen.add(call_id)
                name, args = pending.pop(call_id)
                content = b.get("content", "")
                interrupted = "[Request interrupted" in str(content) or "this call was stopped while running" in str(content)
                if interrupted:
                    history.clear()
                    continue
                error = bool(b.get("is_error"))
                if name in MUTATIONS and not error:
                    history.clear()  # allow a fresh test/read after a file change
                history.append({"key": signature(name, args), "result": result_signature(content, error),
                                "tool": name, "error": error, "time": row.get("timestamp", "")})
    return history[-40:]


def detect(history, name, args):
    key = signature(name, args)
    if len(history) >= 3:
        last = history[-3:]
        if all(x["key"] == key and x["result"] == last[0]["result"] for x in last):
            return "same_call_same_result_3"
    # A/B or A/B/C/D cycles need three complete identical cycles, including results.
    for width in (2, 3, 4):
        if len(history) < width * 3:
            continue
        tail = history[-width * 3:]
        pairs = [(x["key"], x["result"]) for x in tail]
        if key == tail[0]["key"] and pairs[:width] == pairs[width:2*width] == pairs[2*width:]:
            return "unchanged_cycle_" + str(width)
    # Interleaved status checks must not evade detection. Only the most recent
    # observations for this exact operation count; a changed result resets it.
    recent = [x for x in history[-8:] if x["key"] == key]
    if len(recent) >= 3 and len({x["result"] for x in recent[-3:]}) == 1:
        return "interleaved_same_call_same_result_3"
    if len(history) >= 8 and all(x["error"] for x in history[-8:]):
        return "eight_consecutive_tool_errors"
    return None


def handle(payload, settings, rows):
    if not is_qwen(rows, settings):
        return {}
    event = payload.get("hook_event_name")
    if event == "UserPromptSubmit":
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": POLICY}}
    if event != "PreToolUse":
        return {}
    reason = detect(observations(rows), payload.get("tool_name", ""), payload.get("tool_input", {}))
    if not reason:
        return {}
    # Stop the turn instead of repeatedly returning a tool error to the model.
    message = ("Qwen agent guard: " + reason +
               ". Stopped repeated work with no new result. Review the last result/background task before continuing.")
    return {"continue": False, "stopReason": message,
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": message}}


def main():
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        payload = json.load(sys.stdin)
        settings_path = Path.home() / ".claude/settings.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
        transcript = payload.get("transcript_path")
        rows = read_rows(transcript) if transcript and Path(transcript).is_file() else []
        # Never attempt to diagnose a loop without transcript evidence.
        result = handle(payload, settings, rows)
        if result:
            print(json.dumps(result, ensure_ascii=False))
        if result:
            log = Path.home() / ".claude/agent-guard/events.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"time": time.time(), "session_hash": digest(payload.get("session_id", ""))[:16],
                                    "tool": payload.get("tool_name"), "event": payload.get("hook_event_name"),
                                    "reason": result.get("stopReason", "evidence_policy_injected")}) + "\n")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # A broken optional guard must not break unrelated client work.
        print("agent-guard unavailable: " + type(exc).__name__, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
