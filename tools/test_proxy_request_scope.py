"""Verify ledger replay only touches parsed chat requests, without model calls."""
import json
import types
import unittest
from unittest.mock import patch

import loopguard as lg


class RequestScopeTest(unittest.TestCase):
    def run_request(self, path, raw=b"", method="POST"):
        handler = object.__new__(lg.Handler)
        handler.path = path
        handler._body = lambda: raw
        forwarded, events = [], []

        def forward(*args):
            forwarded.append(args)
            return None

        handler._forward = forward
        args = types.SimpleNamespace(think_level="off", override_client="off")
        with patch.object(lg, "ARGS", args), patch.object(lg, "log", events.append), \
                patch.object(lg, "check", return_value=("pass", None)):
            handler._handle(method)
        self.assertFalse(any(e.get("event", "").endswith("error") for e in events), events)
        self.assertEqual(len(forwarded), 1)
        return forwarded[0][1], events

    def test_non_chat_and_invalid_bodies_pass_unchanged(self):
        cases = [
            ("/health", b"", "GET"),
            ("/v1/models", b"", "GET"),
            ("/v1/chat/completions", b"{broken", "POST"),
            ("/v1/chat/completions", b"null", "POST"),
            ("/v1/chat/completions", b"[]", "POST"),
            ("/v1/responses", b'{"input":"hello"}', "POST"),
        ]
        for path, raw, method in cases:
            with self.subTest(path=path, raw=raw):
                result, events = self.run_request(path, raw, method)
                self.assertEqual(result, raw)
                self.assertEqual(events, [])

    def test_chat_replays_latest_ledger_once(self):
        ledger = "目标: verify\n已排除: old\n未验证: new\n下一步: test"
        body = {"messages": [
            {"role": "user", "content": "continue"},
            {"role": "assistant", "content": "```ledger\n" + ledger + "\n```"},
            lg.build_ledger_replay("obsolete"),
        ]}
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        result, events = self.run_request("/v1/chat/completions", raw)
        messages = json.loads(result)["messages"]
        replay = [m for m in messages if m.get("content", "").startswith(lg._REPLAY_TAG)]
        self.assertEqual(len(replay), 1)
        self.assertIn(ledger, replay[0]["content"])
        self.assertEqual(events[-1]["event"], "ledger_replay")


if __name__ == "__main__":
    unittest.main()
