import importlib.util,unittest
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('kv_agent',Path(__file__).with_name('agent.py'));a=importlib.util.module_from_spec(spec);spec.loader.exec_module(a)
class CapacityTest(unittest.TestCase):
 def test_session_bound_capacity(self):
  log='GPU KV cache size: 874,496 tokens\n(APIServer pid=20) startup\n(EngineCore pid=21) GPU KV cache size: 768,052 tokens'
  self.assertEqual(a.parse_reported_capacity(log,20),768052)
  self.assertIsNone(a.parse_reported_capacity(log,30))
 def test_no_physical_block_capacity_fallback(self):
  with patch.object(a,'vllm_scrape',return_value={'n_blocks':397,'physical_block_size':1024,'vllm:kv_cache_usage_perc':0.25}),patch.object(a,'reported_kv_capacity',return_value=768052),patch.object(a,'vllm_meta',return_value=('test',524288)):
   frame=a.vllm_meter(8084,1)
   self.assertEqual(frame['kv_cap'],768052);self.assertEqual(frame['kv'],25)
   self.assertIsNone(frame['kv_tok']);self.assertEqual(frame['ctx'],524288)
  with patch.object(a,'vllm_scrape',return_value={'n_blocks':397,'physical_block_size':1024}),patch.object(a,'reported_kv_capacity',return_value=None),patch.object(a,'vllm_meta',return_value=('test',524288)):
   self.assertIsNone(a.vllm_meter(8084,2)['kv_cap'])
if __name__=='__main__':unittest.main()
