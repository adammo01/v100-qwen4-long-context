import inspect,json
from vllm.model_executor.layers.quantization.nvfp4_sm70_moe import ModelOptNvFp4SM70MoEMethod as C
out={'mro':[c.__name__ for c in C.__mro__]}
for name in ['select_gemm_impl','supports_internal_mk']:
 owner=next((c for c in C.__mro__ if name in c.__dict__),None)
 out[name+'_owner']=owner.__name__ if owner else None
 if owner:
  try:out[name+'_source']=inspect.getsource(owner.__dict__[name])
  except:out[name+'_value']=str(owner.__dict__[name])
try:
 obj=object.__new__(C);obj.moe_kernel=None;out['supports_internal_mk']=obj.supports_internal_mk;obj.select_gemm_impl(None,None);out['select_result']='returned'
except Exception as e:out['select_error']=type(e).__name__+': '+str(e)
p='/home/ubuntu/models/Qwen4-OpenUncensored-LoRA-9ee1c4d4/nvfp4-runtime-probe.json'
open(p,'w').write(json.dumps(out,indent=2));print(json.dumps(out,indent=2))

