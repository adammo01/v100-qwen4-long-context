import unittest
from unittest.mock import patch
import shared_batch as sb


class TestBatch(unittest.TestCase):
    @patch.object(sb, "ask")
    def test_unique(self, ask):
        for doc in ["ABC1 15", "ABC 1\nABC 2"]:
            with self.assertRaises(ValueError):
                list(sb.records(None, doc, [{"key": "ABC", "question": "value?"}]))
        ask.assert_not_called()

    @patch.object(sb, "ask", return_value={"answer": "**457**"})
    def test_source(self, ask):
        req = [{"key": "ABC", "question": "value?"}]
        r = list(sb.records(None, "Header\nABC 457", req))
        self.assertEqual((r[0]["field"], r[0]["line"]), ("457", 2))
        self.assertEqual(ask.call_args.args[1], "ABC 457")
        with self.assertRaises(ValueError):
            list(sb.records(None, "ABC 4577", req))

    @patch.object(sb, "ask")
    def test_whole_document(self, ask):
        ask.side_effect = lambda base, doc, q, *args: dict(prompt=510000, answer=q)
        qs = ["A", "B", "C"]
        rows = list(sb.batch(None, "all the data", qs))
        self.assertEqual([r["answer"] for r in rows], qs)
        self.assertTrue(all(c.args[1] == "all the data" for c in ask.call_args_list))


if __name__ == "__main__":
    unittest.main()
