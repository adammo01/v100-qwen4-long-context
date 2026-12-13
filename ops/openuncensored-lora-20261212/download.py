import requests,json, pathlib,hashlib,os,time
repo='OpenUncensored/Qwen4-35B-A3B-Uncensored-LoRA'
rev='9ee1c4d4a1857b24a48693361224671d3b54e30c'
out=pathlib.Path('D:/AI-Models/Qwen4-OpenUncensored-LoRA-9ee1c4d4');out.mkdir(parents=True,exist_ok=True)
m=requests.get(f'https://huggingface.co/api/models/{repo}/revision/{rev}?blobs=true',timeout=60);m.raise_for_status();m=m.json()
records=[]
for f in m['siblings']:
 name=f['rfilename'];p=out/name;p.parent.mkdir(parents=True,exist_ok=True)
 expected=f.get('lfs',{}).get('sha256');size=f.get('size')
 if not p.exists() or p.stat().st_size!=size or (expected and hashlib.sha256(p.read_bytes()).hexdigest()!=expected):
  for attempt in range(3):
   try:
    with requests.get(f'https://huggingface.co/{repo}/resolve/{rev}/{name}',stream=True,timeout=(30,90)) as r:
     r.raise_for_status()
     with open(str(p)+'.partial','wb') as w:
      for chunk in r.iter_content(1024*1024):w.write(chunk)
    os.replace(str(p)+'.partial',p);break
   except Exception:
    if attempt==2:raise
    time.sleep(2)
 data=p.read_bytes();sha=hashlib.sha256(data).hexdigest()
 assert len(data)==size,(name,len(data),size)
 if expected:assert sha==expected,(name,sha,expected)
 else:assert hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()==f['blobId']
 records.append(dict(name=name,size=len(data),sha256=sha))
 print(name,len(data),sha,flush=True)
manifest=dict(repo=repo,revision=rev,files=records)
(out/'verified-manifest.json').write_text(json.dumps(manifest,indent=2))
pathlib.Path('ops/openuncensored-lora-20261212/verified-manifest.json').write_text(json.dumps(manifest,indent=2))
print('VERIFIED',out)
