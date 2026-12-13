import json,hashlib,pathlib,traceback,torch
from safetensors import safe_open
from vllm.lora.peft_helper import PEFTHelper
from vllm.lora.lora_model import LoRAModel
from vllm.lora.utils import parse_fine_tuned_lora_name
p=pathlib.Path('/home/ubuntu/models/Qwen4-OpenUncensored-LoRA-9ee1c4d4')
torch.set_num_threads(2)
m=json.loads((p/'verified-manifest.json').read_text())
for r in m['files']:assert hashlib.sha256((p/r['name']).read_bytes()).hexdigest()==r['sha256']
c=json.loads((p/'adapter_config.json').read_text());result={'hashes_verified':True,'rank':c['r'],'alpha':c['lora_alpha'],'target_modules':len(c['target_modules']),'target_parameters':len(c['target_parameters']),'tensor_count':0,'nonfinite':[],'parse_failures':[],'samples':[]}
with safe_open(p/'adapter_model.safetensors',framework='pt',device='cpu') as f:
 for k in f.keys():
  t=f.get_tensor(k);result['tensor_count']+=1
  if not torch.isfinite(t).all().item():result['nonfinite'].append(k)
  if len(result['samples'])<6:result['samples'].append({'key':k,'shape':list(t.shape),'dtype':str(t.dtype)})
  try:parse_fine_tuned_lora_name(k)
  except Exception as e:result['parse_failures'].append({'key':k,'error':str(e)})
h=PEFTHelper.from_local_dir(str(p),524288)
expected={'out_proj','o_proj','down_proj','experts','experts.down_proj'}
try:
 lora=LoRAModel.from_local_checkpoint(str(p),expected,h,device='cpu',dtype=torch.float16)
 result['loader_result']='loaded';result['loaded_modules']=len(lora.loras)
except Exception as e:result['loader_result']='failed';result['loader_error']=str(e);result['loader_traceback']=traceback.format_exc()
(p/'compatibility-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
