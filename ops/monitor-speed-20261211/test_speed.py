import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location("speed_agent", Path(__file__).with_name("agent.py"))
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


class AggregateSpeed(unittest.TestCase):
    def test_concurrent_streaming_idle_and_reset(self):
        for state in (agent._vllm_prev, agent._vllm_hist, agent._vllm_ratio,
                      agent._vllm_acc, agent._vllm_ema, agent._vllm_done_at):
            state.clear()
        def metrics(generated, completed=0, seconds=0, active=2):
            return {"vllm:generation_tokens_total": generated,
                    "vllm:request_generation_tokens_sum": completed,
                    "vllm:request_decode_time_seconds_sum": seconds,
                    "vllm:num_requests_running": active}
        agent.vllm_meta = Mock(return_value=("test-model", 524288))
        agent.vllm_scrape = Mock(side_effect=[
            metrics(1000), metrics(1400, 400, 2), metrics(1900, 400, 2),
            metrics(1900, 400, 2, 0), metrics(20), metrics(120)])
        self.assertIsNone(agent.vllm_meter(8084, 0)["decode_aggregate"])
        first = agent.vllm_meter(8084, 1)
        self.assertEqual(first["decode_aggregate"], 400)
        self.assertEqual(first["decode_request"], 200)
        streaming = agent.vllm_meter(8084, 2)
        self.assertEqual(streaming["decode_aggregate"], 450)
        self.assertEqual(streaming["decode_request"], 200)
        self.assertEqual(agent.vllm_meter(8084, 7)["decode_aggregate"], 0)
        reset = agent.vllm_meter(8084, 8)
        self.assertIsNone(reset["decode_aggregate"])
        self.assertIsNone(reset["decode_request"])
        self.assertEqual(agent.vllm_meter(8084, 9)["decode_aggregate"], 100)


if __name__ == "__main__":
    unittest.main()
