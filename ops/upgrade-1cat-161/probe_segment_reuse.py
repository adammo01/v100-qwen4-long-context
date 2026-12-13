"""Offline synthetic segment reuse probe. Run with the server venv, HF_HUB_OFFLINE=1, CUDA_VISIBLE_DEVICES empty. No service changes."""
import time,statistics,functools
from transformers import AutoTokenizer
tok=AutoTokenizer.from_pretrained('/home/ubuntu/models/Qwen4-35B-A3B-NVFP4',trust_remote_code=True,local_files_only=True)
raw=tok.tokenize_segment
cached=functools.lru_cache(maxsize=2048)(raw)
def run(messages,func):
 tok.tokenize_segment=func
 t=time.perf_counter()
 ids=tok.apply_chat_template(messages,add_generation_prompt=True,tokenize=True,reasoning_effort='high',preserve_thinking=True,return_dict=False)
 return ids,round((time.perf_counter()-t)*1000,2)
for n in (35,110,200):
 hist=[{'role':'system','content':'Review the following source code carefully.'}]
 for i in range(n):
  hist.extend([{'role':'user','content':f'File {i}\n'+''.join(f'def update_{i}_{j}(cache, value):\n    return cache.get(value, {j}) + {i}\n' for j in range(54))},{'role':'assistant','content':f'Checked file {i}.','reasoning_content':f'File {i} reviewed.'}])
 cached.cache_clear()
 old,u=run(hist+[{'role':'user','content':'previous'}],cached)
 times=[];fast=[]
 for j in range(4):
  cur=hist+[{'role':'user','content':f'Now evaluate {j}: '+('检查未通过的原因。'*32)}]
  a,u=run(cur,raw);b,v=run(cur,cached);assert a==b
  times.append(u);fast.append(v)
 print(len(a),times,fast,round(statistics.median(times)/statistics.median(fast),2),cached.cache_info(),flush=True)
