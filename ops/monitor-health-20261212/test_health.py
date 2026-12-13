import importlib.util
from pathlib import Path
from unittest.mock import Mock, patch
import tempfile, unittest
spec=importlib.util.spec_from_file_location('health_agent',Path(__file__).with_name('agent.py'))
a=importlib.util.module_from_spec(spec);spec.loader.exec_module(a)
class HealthTests(unittest.TestCase):
 def test_version_independent_pids(self):
  with tempfile.TemporaryDirectory() as root:
   rows={10:['/venv/bin/python','/home/ubuntu/vllm-161-venv/bin/vllm','serve','model'],11:['python','-m','vllm.entrypoints.openai.api_server'],12:['bash','-c','pgrep -f vllm serve'],13:['VLLM::Worker_TP0']}
   for pid,args in rows.items():
    d=Path(root)/str(pid);d.mkdir();(d/'cmdline').write_bytes(('\0'.join(args)+'\0').encode())
   self.assertEqual(a.svc_pids(root),[10,11])
 def test_empty_body_health_and_unhealthy(self):
  with patch.object(a.urllib.request,'urlopen') as u:
   u.return_value.__enter__.return_value.status=200
   self.assertTrue(a.vllm_health())
   u.side_effect=TimeoutError()
   self.assertFalse(a.vllm_health())
  with patch.object(a,'vllm_health',return_value=False):
   self.assertEqual(a.svc_state([10]),'degraded')
   self.assertEqual(a.svc_state([]),'unavailable')
  with patch.object(a,'vllm_health',return_value=True):self.assertEqual(a.svc_state([10]),'active')
 def test_missing_metrics_retains_identity_without_stale_speed(self):
  a._vllm_meta[a.VLLM_PORT]=(100,'test',524288)
  with patch.object(a,'vllm_meter',return_value=None),patch.object(a,'detect_engine') as legacy:
   f=a.engine_frame(101,[10]);legacy.assert_not_called()
  self.assertEqual(f['model'],'test');self.assertTrue(f['metrics_stale'])
  self.assertNotIn('decode_aggregate',f);self.assertNotIn('active',f)
 def test_timeout_does_not_reset_counter_baseline(self):
  for state in (a._vllm_prev,a._vllm_hist,a._vllm_ratio,a._vllm_acc,a._vllm_ema,a._vllm_done_at):state.clear()
  with patch.object(a,'vllm_meta',return_value=('test',524288)),patch.object(a,'vllm_scrape',side_effect=[{'vllm:generation_tokens_total':100},None,{'vllm:generation_tokens_total':300},{'vllm:generation_tokens_total':10}]):
   a.vllm_meter(8084,10);self.assertIsNone(a.vllm_meter(8084,11))
   self.assertEqual(a.vllm_meter(8084,12)['decode_aggregate'],100)
   self.assertIsNone(a.vllm_meter(8084,13)['decode_aggregate'])
if __name__=='__main__':unittest.main()
