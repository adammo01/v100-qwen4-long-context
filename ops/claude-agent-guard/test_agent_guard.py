import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io

import agent_guard as g
import install


SETTINGS = {"env": {"ANTHROPIC_MODEL": "Qwen4-35B-A3B-NVFP4"}}


def call(i, command="check", result="unchanged", error=False, name="Bash"):
    return [
        {"type": "assistant", "message": {"model": "Qwen4-35B-A3B-NVFP4", "content": [
            {"type": "tool_use", "id": str(i), "name": name, "input": {"command": command}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": str(i), "content": result, "is_error": error}]}}
    ]


def pre(rows, command="check", settings=SETTINGS):
    return g.handle({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}, settings, rows)


class GuardTests(unittest.TestCase):
    def test_fourth_identical_stops(self):
        rows = sum((call(i) for i in range(3)), [])
        self.assertFalse(pre(rows)["continue"])
        self.assertEqual(pre(rows)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_two_are_allowed(self):
        self.assertEqual(pre(call(1) + call(2)), {})

    def test_changing_results_are_progress(self):
        self.assertEqual(pre(sum((call(i, result=str(i)) for i in range(5)), [])), {})

    def test_wall_clock_does_not_hide_static_query(self):
        rows = sum((call(i, result="pricing: 198110\r\nsites: 137015\r\n10:04:" + str(30+i)) for i in range(3)), [])
        self.assertFalse(pre(rows)["continue"])

    def test_real_counter_change_with_clock_allowed(self):
        rows = sum((call(i, result=f"pricing: {198110+i}\n10:04:{30+i}") for i in range(4)), [])
        self.assertEqual(pre(rows), {})

    def test_clock_only_is_not_stripped(self):
        self.assertNotEqual(g.result_signature("10:04:30", False), g.result_signature("10:04:31", False))

    def test_embedded_business_timestamp_preserved(self):
        self.assertNotEqual(g.result_signature("latest: 10:04:30", False), g.result_signature("latest: 10:04:31", False))

    def test_text_blocks_clock_normalized(self):
        self.assertEqual(g.result_signature([{"type":"text", "text":"rows: 10\n10:04:30"}], False),
                         g.result_signature([{"type":"text", "text":"rows: 10\n10:04:31"}], False))

    def test_interleaved_static_checks_stop(self):
        rows = call(1) + call(2, "other", "a") + call(3) + call(4, "other", "b") + call(5)
        self.assertIn("interleaved", pre(rows)["stopReason"])

    def test_interleaved_changed_check_allowed(self):
        rows = call(1) + call(2, "other") + call(3) + call(4, "other") + call(5, result="new")
        self.assertEqual(pre(rows), {})

    def test_description_cannot_evade(self):
        self.assertEqual(g.signature("Bash", {"command": "check", "description": "a"}),
                         g.signature("Bash", {"command": "check", "description": "b", "timeout": 10}))

    def test_edit_resets_for_retest(self):
        rows = sum((call(i) for i in range(3)), []) + call(10, name="Edit")
        self.assertEqual(pre(rows), {})

    def test_new_user_turn_resets(self):
        rows = sum((call(i) for i in range(3)), [])
        rows.append({"type": "user", "message": {"content": [{"type": "text", "text": "Please check again"}]}})
        self.assertEqual(pre(rows), {})

    def test_alternating_cycle_stops(self):
        rows = sum((call(i, command="A" if i % 2 == 0 else "B") for i in range(6)), [])
        self.assertIn("unchanged_cycle_2", pre(rows, "A")["stopReason"])

    def test_changing_cycle_allowed(self):
        rows = sum((call(i, command="A" if i % 2 == 0 else "B", result=str(i)) for i in range(6)), [])
        self.assertEqual(pre(rows, "A"), {})

    def test_error_cascade_stops_even_changed_commands(self):
        rows = sum((call(i, command=str(i), error=True) for i in range(8)), [])
        self.assertIn("eight_consecutive", pre(rows, "new")["stopReason"])

    def test_other_models_unaffected(self):
        rows = sum((call(i) for i in range(3)), [])
        rows[-2]["message"]["model"] = "claude-opus-4-6"
        self.assertEqual(pre(rows), {})

    def test_no_transcript_no_block(self):
        self.assertEqual(pre([]), {})

    def test_policy_only_for_qwen(self):
        payload = {"hook_event_name": "UserPromptSubmit"}
        self.assertIn("hookSpecificOutput", g.handle(payload, SETTINGS, []))
        self.assertEqual(g.handle(payload, {}, []), {})

    def test_cc_switch_alias_mapping(self):
        settings = {"env": {"ANTHROPIC_DEFAULT_SONNET_MODEL_NAME": "Qwen4-35B-A3B-NVFP4",
                            "ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-5"}}
        self.assertTrue(g.is_qwen([], settings))

    def test_cc_switch_response_keeps_alias(self):
        settings = {"env": {"ANTHROPIC_DEFAULT_SONNET_MODEL_NAME": "Qwen4-35B-A3B-NVFP4",
                            "ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-5"}}
        rows = sum((call(i) for i in range(3)), [])
        rows[-2]["message"]["model"] = "claude-sonnet-5"
        self.assertFalse(pre(rows, settings=settings)["continue"])

    def test_partial_transcript_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.jsonl"
            p.write_text(json.dumps(call(1)[0]) + '\n{"partial":', encoding="utf-8")
            self.assertEqual(len(g.read_rows(p)), 1)

    def test_failed_edit_does_not_reset(self):
        rows = sum((call(i, command=str(i), error=True) for i in range(7)), [])
        rows += call(9, name="Edit", error=True)
        self.assertIn("eight_consecutive", pre(rows)["stopReason"])

    def test_install_rollback_preserves_later_routing_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / ".claude").mkdir()
            path = root / ".claude/settings.json"
            original = {"env": {"ANTHROPIC_BASE_URL": "http://original"},
                        "hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "existing-hook"}]}]}}
            path.write_text(json.dumps(original), encoding="utf-8")
            with patch.object(Path, "home", return_value=root), contextlib.redirect_stdout(io.StringIO()):
                with patch("sys.argv", ["install.py"]):
                    install.main(); install.main()  # idempotent
                current = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(len(current["hooks"]["PreToolUse"]), 2)
                current["env"]["ANTHROPIC_BASE_URL"] = "http://new-cc-router"
                path.write_text(json.dumps(current), encoding="utf-8")
                with patch("sys.argv", ["install.py", "--rollback"]):
                    install.main()
                restored = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(restored["hooks"], original["hooks"])
                self.assertEqual(restored["env"]["ANTHROPIC_BASE_URL"], "http://new-cc-router")


if __name__ == "__main__":
    unittest.main()
